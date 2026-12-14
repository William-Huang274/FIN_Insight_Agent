"""Exact issuer and filing reads from SEC's structured data and filing indexes."""

from datetime import date
from decimal import Decimal, InvalidOperation
import json
import re
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from lxml import etree

from connectors.sec_edgar_connector import SecEdgarConnector
from .sec_concept_observations import select_sec_observations


SEC_FINANCIAL_SOURCES = {'sec_filings', 'sec_companyfacts', 'sec_13f', 'sec_nport'}
_ACCESSION = re.compile(r'\d{10}-\d{2}-\d{6}')
_CIK = re.compile(r'(?:CIK\s*)?(\d{1,10})', re.I)
_SERIES = re.compile(r'S\d{9}')
_SYMBOL = re.compile(r'[A-Z][A-Z0-9.-]{0,14}')
_FORM = re.compile(r'[A-Z0-9][A-Z0-9 /.-]{0,30}')
_PATH_COMPONENT = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]*')
_FUND_MAP = 'https://www.sec.gov/files/company_tickers_mf.json'
_THIRTEEN_F = 'http://www.sec.gov/edgar/document/thirteenf/informationtable'
_NPORT = 'http://www.sec.gov/edgar/nport'


class SecRecordError(RuntimeError):
    """The returned SEC payload does not prove the selected record."""


def _cik(value):
    match = _CIK.fullmatch(str(value))
    return match[1].zfill(10) if match and int(match[1]) else None


def _reported_day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise SecRecordError('Invalid day in SEC record')
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SecRecordError('Invalid day in SEC record') from exc


async def resolve_identity(fetch, identifier, *, cutoff=None, fund=False, series_id=''):
    identifier = identifier.upper()
    cik = _cik(identifier)
    if cik:
        if fund and not _SERIES.fullmatch(series_id):
            raise ValueError('Provide a fund series ID when selecting N-PORT by CIK')
        return cik, series_id
    if fund and _SERIES.fullmatch(identifier):
        if series_id and series_id != identifier:
            raise ValueError('Conflicting fund series IDs')
        series_id = identifier
    elif not _SYMBOL.fullmatch(identifier):
        if len(identifier) < 3 or not re.fullmatch(r"[A-Z0-9][A-Z0-9 ,.()&'/\-]+", identifier):
            raise ValueError('Provide an exact SEC CIK, ticker or issuer name')
        if fund:
            if cutoff is None:
                raise ValueError('An SEC cutoff is required to resolve a fund name')
            from .fund_filings import _REGISTRY, fund_series_records, registry_release, resolve_fund_series
            registry = await fetch(_REGISTRY)
            url = registry_release(SimpleNamespace(final_url=_REGISTRY, html=registry), cutoff)
            fund_sources = fund_series_records(await fetch(url, max_bytes=12_000_000))
            fund_row = resolve_fund_series(fund_sources, identifier)
            return (fund_row.cik, fund_row.series_id) if fund_row and (
                not series_id or fund_row.series_id == series_id) else None
        from .company_disclosures import issuer_match
        payload = json.loads(await fetch(SecEdgarConnector.COMPANY_TICKERS_URL, max_bytes=4_000_000))
        match = issuer_match(list(payload.values()), identifier)
        return (_cik(match['cik_str']), '') if match and _cik(match['cik_str']) else None
    if fund:
        payload = json.loads(await fetch(_FUND_MAP, max_bytes=8_000_000))
        if payload['fields'] != ['cik', 'seriesId', 'classId', 'symbol']:
            raise SecRecordError('SEC fund directory schema mismatch')
        pairs = {(_cik(row[0]), row[1]) for row in payload['data'] if len(row) == 4
                 and (row[1] == identifier or row[3] == identifier)
                 and (not series_id or row[1] == series_id)}
        pairs = {(c, s) for c, s in pairs if c and isinstance(s, str) and _SERIES.fullmatch(s)}
    else:
        payload = json.loads(await fetch(SecEdgarConnector.COMPANY_TICKERS_URL, max_bytes=4_000_000))
        pairs = {(_cik(row['cik_str']), '') for row in payload.values() if row['ticker'] == identifier}
        pairs.discard((None, ''))
    return next(iter(pairs)) if len(pairs) == 1 else None


def _filing_rows(columns, forms, period, accession, cutoff, filing_window=None):
    keys = ('accessionNumber', 'form', 'reportDate', 'filingDate', 'primaryDocument')
    if not all(isinstance(columns.get(key), list) for key in keys):
        raise SecRecordError('SEC submissions columns invalid')
    if len({len(columns[key]) for key in keys}) != 1:
        raise SecRecordError('SEC submissions columns have different lengths')
    for acc, form, report, filed, primary in zip(*(columns[key] for key in keys), strict=True):
        if (not _ACCESSION.fullmatch(acc) or (accession and acc != accession)
                or (forms and form not in forms) or (period and not (report == period or
                    len(period) == 4 and report.startswith(period + '-')))):
            continue
        filed_day = _reported_day(filed)
        if filed_day > cutoff or (filing_window and not filing_window[0] <= filed_day <= filing_window[1]):
            continue
        if report:
            _reported_day(report)
        if not primary or not all(_PATH_COMPONENT.fullmatch(part) for part in primary.split('/')):
            primary = None
        yield {'accession': acc, 'form': form, 'report_date': report or None,
               'filing_date': filed, 'primary_document': primary}


async def submissions(fetch, cik, forms, period, accession, cutoff, *, filing_window=None):
    url = SecEdgarConnector.SUBMISSIONS_URL_TEMPLATE.format(cik=cik)
    # Frequent issuers publish large directories. Bound decompressed bytes
    # across pages as well as per file, without discarding older amendments.
    remaining = 64_000_000

    async def directory(target):
        nonlocal remaining
        if remaining <= 0:
            raise SecRecordError("SEC submissions directory exceeds read budget")
        raw = await fetch(target, max_bytes=min(16_000_000, remaining))
        remaining -= len(raw)
        return json.loads(raw)

    data = await directory(url)
    if _cik(data.get('cik')) != cik:
        raise SecRecordError('SEC submissions CIK mismatch')
    blocks = data['filings']
    rows = list(_filing_rows(blocks['recent'], forms, period, accession, cutoff, filing_window))
    history = []
    for file in blocks.get('files', []):
        start = _reported_day(file['filingFrom'])
        end = _reported_day(file['filingTo'])
        name = file['name']
        if not re.fullmatch(rf'CIK{cik}-submissions-\d+\.json', name):
            raise SecRecordError('SEC submissions archive mismatch')
        in_window = not filing_window or (start <= filing_window[1] and end >= filing_window[0])
        if in_window and start <= cutoff and (not period or end.year >= int(period[:4])):
            history.append(name)
    if not (accession and rows):
        if len(history) > 12:
            return 'require_narrower_filing_scope', []
        for name in history:
            page = SecEdgarConnector.SUBMISSIONS_FILE_URL_TEMPLATE.format(file_name=name)
            rows.extend(_filing_rows(await directory(page),
                                     forms, period, accession, cutoff, filing_window))
            if accession and rows:
                break
    unique = {}
    for row in rows:
        old = unique.setdefault(row['accession'], row)
        if old != row:
            raise SecRecordError('Conflicting SEC submissions rows')
    ordered = sorted(unique.values(), key=lambda row: (row['filing_date'], row['accession']), reverse=True)
    return 'ok' if ordered else 'no_matching_returned_record', ordered


def _filing_index(raw, row, url):
    soup = BeautifulSoup(raw, 'html.parser')
    if not soup.title or soup.title.get_text(strip=True) != f"EDGAR Filing Documents for {row['accession']}":
        raise SecRecordError('SEC filing index accession mismatch')
    expected = {'Filing Date': row['filing_date'], 'Period of Report': row['report_date']}
    for label, value in expected.items():
        if value is None:
            continue
        seen = {node.find_next_sibling().get_text(strip=True) for node in soup.select('.infoHead')
                if node.get_text(strip=True) == label and node.find_next_sibling() is not None}
        if seen != {value}:
            raise SecRecordError('SEC filing index date mismatch')
    if not re.search(r'\bForm\s+' + re.escape(row['form']) + r'(?=\s|[:–-])',
                     ' '.join(soup.stripped_strings), re.I):
        raise SecRecordError('SEC filing index form mismatch')
    parent = url.rsplit('/', 1)[0] + '/'
    entries = []
    for table_row in soup.select('table.tableFile tr'):
        cells = table_row.find_all('td', recursive=False)
        anchor = cells[2].find('a', href=True) if len(cells) >= 4 else None
        if not anchor:
            continue
        path = urlsplit(anchor['href'])
        if path.path == '/ix' and path.query.startswith('doc=') and not path.netloc:
            target = urljoin(url, path.query[4:])
        else:
            target = urljoin(url, anchor['href'])
        if (not target.startswith(parent) or
                not all(_PATH_COMPONENT.fullmatch(part) for part in target[len(parent):].split('/'))):
            continue
        entries.append({'sequence': cells[0].get_text(strip=True), 'description': cells[1].get_text(' ', strip=True),
                        'document_type': cells[3].get_text(strip=True), 'source_url': target})
    fund_series = {m[1] for tr in soup.select('tr') for m in re.finditer(r'\bSeries\s+(S\d{9})\b', tr.get_text(' ', strip=True))}
    return entries, fund_series


async def filing_package(fetch, cik, row):
    accession = row['accession']
    build = SecEdgarConnector._build_filing_url
    index_url = build(cik, accession, accession + '-index.htm')
    entries, fund_series = _filing_index(await fetch(index_url), row, index_url)
    return {**row, 'cik': cik, 'source_url': index_url, 'filing_index_url': index_url,
            'primary_document_url': build(cik, accession, row['primary_document']) if row['primary_document'] else None,
            'documents': entries}, fund_series


def _source_xml(package, document_type):
    root = package['filing_index_url'].rsplit('/', 1)[0] + '/'
    candidates = {doc['source_url'] for doc in package['documents']
                  if doc['document_type'] == document_type and doc['source_url'].endswith('.xml')
                  and '/' not in doc['source_url'][len(root):]}
    if len(candidates) != 1:
        raise SecRecordError('SEC machine-readable attachment could not be selected uniquely')
    return next(iter(candidates))


def _number(value):
    try:
        number = Decimal(value) if value else None
    except InvalidOperation as exc:
        raise SecRecordError('Invalid number in SEC holdings') from exc
    if number is not None and (not number.is_finite() or abs(number.adjusted()) > 100):
        raise SecRecordError('Invalid number in SEC holdings')
    return number


def _holdings_page(raw, source, package, series, source_url, security_id, offset, limit):
    ns = _NPORT if source == 'sec_nport' else _THIRTEEN_F
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(raw, parser=parser)
    fields = {'s': ns}
    def text(node, path):
        return node.findtext('/'.join(f's:{part}' for part in path.split('/')), namespaces=fields)

    binding = {key: package[key] for key in ('cik', 'accession', 'form', 'report_date', 'filing_date',
                                            'filing_index_url')}
    binding['source_url'] = source_url
    if source == 'sec_nport':
        meta = root.find('s:formData/s:genInfo', fields)
        if (root.tag != f'{{{ns}}}edgarSubmission' or meta is None or
                _cik(text(meta, 'regCik')) != package['cik'] or text(meta, 'seriesId') != series
                or text(meta, 'repPdDate') != package['report_date']):
            raise SecRecordError('N-PORT original series, CIK or report date mismatch')
        binding.update(series_id=series, fund_name=text(meta, 'seriesName'))
        fund = root.find('s:formData/s:fundInfo', fields)
        if fund is not None:
            binding.update(fund_total_assets_usd=text(fund, 'totAssets'),
                           fund_total_liabilities_usd=text(fund, 'totLiabs'),
                           fund_net_assets_usd=text(fund, 'netAssets'))
        rows = root.iter(f'{{{ns}}}invstOrSec')
    else:
        if root.tag != f'{{{ns}}}informationTable':
            raise SecRecordError('13F information table XML not verified')
        rows = iter(root.findall('s:infoTable', fields))

    items = []
    total = 0
    # A 13F may split one holding across many managers. Summarize before
    # pagination only for a single issuer/class, unamended, shares-only filing.
    for row_number, row in enumerate(rows, 1):
        cusip = text(row, 'cusip')
        if security_id and cusip != security_id:
            continue
        total += 1
        if not offset < total <= offset + limit:
            continue
        if source == 'sec_nport':
            item = {'issuer_name': text(row, 'name'), 'security_title': text(row, 'title'),
                    'balance': text(row, 'balance'), 'balance_unit': text(row, 'units'),
                    'denomination_currency': text(row, 'curCd'), 'market_value_usd': text(row, 'valUSD'),
                    'net_asset_pct': text(row, 'pctVal'), 'asset_category': text(row, 'assetCat'),
                    'maturity_date': text(row, 'debtSec/maturityDt')}
        else:
            reported = text(row, 'value')
            value_scale = 1000 if package['filing_date'] < '2023-01-03' else 1
            amount = _number(reported)
            item = {'issuer_name': text(row, 'nameOfIssuer'), 'security_title': text(row, 'titleOfClass'),
                    'balance': text(row, 'shrsOrPrnAmt/sshPrnamt'),
                    'balance_unit': text(row, 'shrsOrPrnAmt/sshPrnamtType'), 'reported_market_value': reported,
                    'reported_value_scale': value_scale, 'market_value_usd': format(amount * value_scale, 'f')
                    if amount is not None else None, 'put_call': text(row, 'putCall'),
                    'investment_discretion': text(row, 'investmentDiscretion'),
                    'other_manager': text(row, 'otherManager'),
                    'voting_authority': {key.lower(): text(row, 'votingAuthority/' + key)
                                         for key in ('Sole', 'Shared', 'None')}}
        for key in ('balance', 'market_value_usd', 'net_asset_pct'):
            _number(item.get(key))
        items.append({**binding, **item, 'cusip': cusip, 'source_row': row_number,
                      'market_value_currency': 'USD'})
    if items and source == "sec_13f" and package["form"] == "13F-HR":
        # The caller may discover the CUSIP while paging. Re-scan only for
        # securities on this page, including earlier and later matching rows.
        first = {}
        for item in items:
            if re.fullmatch(r"[A-Z0-9*@#]{9}", item["cusip"] or ""):
                first.setdefault(item["cusip"], item)
        totals = {code: (0, 0, 0) for code in first}
        for row in root.iterfind('s:infoTable', fields):
            code = text(row, "cusip")
            if code not in totals:
                continue
            issuer, title = text(row, "nameOfIssuer"), text(row, "titleOfClass")
            count = text(row, "shrsOrPrnAmt/sshPrnamt") or ""
            value = text(row, "value") or ""
            if (not title or not issuer or text(row, "putCall")
                    or (issuer, title) != (first[code]["issuer_name"], first[code]["security_title"])
                    or text(row, "shrsOrPrnAmt/sshPrnamtType") != "SH"
                    or not re.fullmatch(r"[0-9]{1,24}", count)
                    or not re.fullmatch(r"[0-9]{1,24}", value)):
                del totals[code]
                continue
            n, shares, dollars = totals[code]
            totals[code] = n + 1, shares + int(count), dollars + int(value) * value_scale
        for code, (n, shares, dollars) in totals.items():
            first[code]["filing_security_total"] = {
                "accession": package["accession"], "cusip": code, "rows": n,
                "shares": str(shares), "market_value_usd": str(dollars),
                "scope": "All matching rows in this filing only. Not an additional position.",
            }
    return items, total


async def read_sec_records(fetch, source, identifier, query, period, cutoff, *, accession='', series_id='',
                           unit='', period_start=None, security_id='', offset=0, limit=10):
    if accession and not _ACCESSION.fullmatch(accession):
        raise ValueError('Provide an exact SEC accession number')
    if series_id and (source != 'sec_nport' or not _SERIES.fullmatch(series_id)):
        raise ValueError('series_id requires N-PORT and an exact SEC series ID')
    if security_id and (source not in {'sec_13f', 'sec_nport'} or not re.fullmatch(r'[A-Z0-9*@#]{9}', security_id)):
        raise ValueError('security_id requires holdings and an exact CUSIP')
    if (unit or period_start) and source != 'sec_companyfacts':
        raise ValueError('unit and period_start apply only to XBRL observations')
    year_only = source == 'sec_filings' and bool(re.fullmatch(r'(?:19|20)\d{2}', period))
    if not year_only and (period or source != 'sec_filings'):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', period):
            raise ValueError('Provide the exact period end as YYYY-MM-DD')
        if date.fromisoformat(period) > cutoff:
            return 'after_research_cutoff', [], 0
    if year_only and int(period) > cutoff.year:
        return 'after_research_cutoff', [], 0
    if not period and not accession:
        raise ValueError('Provide period or accession to bound SEC filings')
    if period_start and period_start > date.fromisoformat(period):
        raise ValueError('period_start is later than period end')
    identity = await resolve_identity(fetch, identifier, cutoff=cutoff, fund=source == 'sec_nport', series_id=series_id)
    if not identity:
        return 'sec_identity_unresolved_or_ambiguous', [], 0
    cik, series = identity
    if source == 'sec_companyfacts':
        match = re.fullmatch(r'(?:(us-gaap|ifrs-full|dei):)?([A-Za-z][A-Za-z0-9]{0,199})', query)
        if not match:
            raise ValueError('Provide an exact XBRL tag with an optional us-gaap, ifrs-full or dei prefix')
        taxonomy, tag = match[1] or 'us-gaap', match[2]
        url = f'https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/{taxonomy}/{tag}.json'
        payload = json.loads(await fetch(url, max_bytes=12_000_000))
        values = select_sec_observations(payload, int(cik), tag, date.fromisoformat(period), cutoff, taxonomy=taxonomy)
        values = [{**row, 'value': row['val'], 'cik':cik, 'concept': tag, 'taxonomy':taxonomy,'period_end': row['end'],
                   'period_start':row.get('start'), 'filing_date': row['filed'], 'accession': row['accn'],
                   'source_url': SecEdgarConnector._build_filing_url(cik, row['accn'], row['accn'] + '-index.htm'),
                   'data_url': url} for row in values if (not unit or row['unit'] == unit)
                  and (not period_start or row.get('start') == period_start.isoformat())
                  and (not accession or row['accn'] == accession)]
        return ('ok' if values else 'no_matching_returned_record'), values[offset:offset + limit], len(values)

    forms = {'sec_13f': {'13F-HR', '13F-HR/A'}, 'sec_nport': {'NPORT-P', 'NPORT-P/A'}}.get(source)
    if source == 'sec_filings':
        forms = {value.strip().upper() for value in query.split(',')} if query or not accession else set()
        if len(forms) > 8 or any(not _FORM.fullmatch(value) for value in forms):
            raise ValueError('Provide one or more exact SEC form types in query')
    elif query:
        raise ValueError('Use accession, series_id or security_id to filter exact holdings')
    status, rows = await submissions(fetch, cik, forms, period, accession, cutoff)
    if status != 'ok':
        return status, [], 0
    if source == 'sec_filings':
        records = [await filing_package(fetch, cik, row) for row in rows[offset:offset + limit]]
        return 'ok', [p for p, _ in records], len(rows)

    if len(rows) > 12:
        return 'require_exact_accession', [], len(rows)
    packages = [await filing_package(fetch, cik, row) for row in rows]
    packages = [pkg for pkg, ids in packages if source != 'sec_nport' or ids == {series}]
    if not packages:
        return 'no_matching_returned_record', [], 0
    if len(packages) > 1:
        return 'require_exact_accession', [{**pkg, 'series_id': series or None} for pkg in packages], len(packages)
    package = packages[0]
    document_type = 'INFORMATION TABLE' if source == 'sec_13f' else package['form']
    xml_url = _source_xml(package, document_type)
    raw = await fetch(xml_url, max_bytes=32_000_000)
    data, total = _holdings_page(raw, source, package, series, xml_url, security_id, offset, limit)
    return ('ok' if total else 'no_matching_returned_record'), data, total
