"""Read dated financial records from their public publisher endpoints."""

import asyncio
import csv
from datetime import datetime, date
import hashlib
from io import BytesIO
import re
import unicodedata
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

import httpx
from lxml import etree, html

NSE_ANNUAL = 'https://www.nseindia.in/api/annual-reports'
NSE_ARCHIVES = {'nsearchives.nseindia.com', 'nsearchives.nseindia.in'}
NSE_SYMBOLS = 'https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv'
AFM_REGISTER = 'https://www.afm.nl/nl-nl/sector/registers/meldingenregisters/financiele-verslaggeving'
AFM_EXPORT = 'https://www.afm.nl/export.aspx'
AFM_FINANCIAL_REPORTING = 'e8825b05-4004-4301-b736-651e8c61053d'
ASX_ANNOUNCEMENTS = 'https://www.asx.com.au/asx/v2/statistics/announcements.do'
ASX_FORMS = {'4D': r'\bAppendix\s*4D\b', '4C': r'\bAppendix\s*4C\b', '5B': r'\bAppendix\s*5B\b'}
TWSE_STATEMENTS = {'income': 't187ap06_L', 'balance_sheet': 't187ap07_L'}
TWSE_SECTORS = {'general': 'ci', 'financial': 'basi', 'holding': 'fh', 'broker': 'bd', 'insurance': 'ins'}
VANGUARD_FACTSHEETS = {
    'BND': 'https://fund-docs.vanguard.com/FA0928_MX.pdf?product-type=ETF',
}


def _issuer_name(value):
    return re.sub(r'[^\w]+', '', unicodedata.normalize('NFKC', value).casefold())


async def afm_annual_reports(session, identifier, period, cutoff, *, esef_only=False, interim=False):
    if not identifier or not re.fullmatch(r'20\d{2}', period) or int(period) > cutoff.year:
        raise ValueError('Use the exact AFM issuer name and fiscal year, or the exact register ID and year.')
    raw = await session.fetch(AFM_EXPORT, params={'type':AFM_FINANCIAL_REPORTING,'format':'xml'},
                              max_bytes=6_000_000)
    root = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if root.tag != 'register' or root.get('name') != 'financiele-verslaggeving':
        raise TypeError('Unexpected AFM financial reporting register')
    items = []
    code = identifier.upper() if re.fullmatch(r'A\d{4}-\d{5}', identifier, re.I) else None
    register_type = 'Half-yearly financial report' if interim else 'Annual financial report'
    for row in root.findall('vermelding'):
        if row.findtext('boekjaar') != period or row.findtext('objecttype_eng') != register_type:
            continue
        name, register_id = row.findtext('uitgevende-instelling'), row.findtext('id')
        if (register_id != code if code else _issuer_name(name or '') != _issuer_name(identifier)):
            continue
        if not re.fullmatch(r'A\d{4}-\d{5}', register_id or ''):
            raise TypeError('Unexpected AFM register ID')
        timestamp = datetime.strptime(row.findtext('datum'), '%m/%d/%Y %I:%M:%S %p')
        if timestamp.date() > cutoff:
            continue
        filename = row.findtext('filename') or ''
        if esef_only and not filename.lower().endswith('.zip'):
            continue
        role = 'official_interim_report_locator' if interim else 'official_annual_report_locator'
        items.append({'record_role':role, 'register_id':register_id,
                      'issuer_name':name, 'fiscal_year':int(period), 'filing_date':timestamp.date().isoformat(),
                      'filed_at_local':timestamp.isoformat(), 'filename':filename,
                      'is_esef_package':filename.lower().endswith('.zip'),
                      'source_url':f'{AFM_REGISTER}/details?id={register_id}'})
    status = 'catalog_only' if items else 'no_matching_returned_record'
    if (esef_only or interim) and len(items) == 1:
        [record] = items
        record['attachment_status'] = 'official_attachment_unavailable'
        try:
            document = html.fromstring(await session.fetch(record['source_url']))
            links = {urljoin(record['source_url'], element.get('href')) for element in document.xpath('//a[@href]')
                     if element.text_content().strip().casefold() == record['filename'].casefold()}
            if len(links) == 1:
                [attachment] = links
                addr = urlsplit(attachment)
                if addr.scheme == 'https' and addr.netloc == 'www.afm.nl' and addr.path == '/downloadregisterfile.aspx':
                    record['attachment_url'] = attachment
                    if interim and record['filename'].lower().endswith('.pdf'):
                        await _attach_pdf_excerpt(session, record, attachment)
                        if record['attachment_status'] == 'official_pdf_excerpt_read':
                            status = 'ok'
                    elif esef_only:
                        body = await session.fetch(attachment, max_bytes=64_000_000)
                        package = await asyncio.to_thread(_esef_members, body)
                        record.update(attachment_status='official_archive_verified',
                                      attachment_sha256=hashlib.sha256(body).hexdigest(), package_files=package)
                        status = 'ok'
        except (BadZipFile, etree.ParserError, httpx.HTTPError, ValueError):
            pass
    return status, sorted(items, key=lambda row: row['filed_at_local'], reverse=True)


def _esef_members(body):
    with ZipFile(BytesIO(body)) as archive:
        names = archive.namelist()
    reports = [name for name in names if re.search(r'\.(?:xhtml|html)$',name,re.I)]
    if not reports or not any(name.lower().endswith('.xsd') for name in names):
        raise ValueError('AFM attachment does not contain an ESEF report and taxonomy')
    return {'file_count':len(names), 'report_members':reports[:20]}


def _pdf_first_pages(body, count):
    import pypdfium2
    from .pdfium_runtime import PDFIUM_LOCK

    text = []
    with PDFIUM_LOCK, pypdfium2.PdfDocument(body) as document:
        total = len(document)
        for index in range(min(count, total)):
            page = document[index]
            try:
                text_page = page.get_textpage()
                try:
                    text.append(text_page.get_text_bounded())
                finally:
                    text_page.close()
            finally:
                page.close()
    return total, '\n\n'.join(text)


async def _attach_pdf_excerpt(session, record, url):
    import pypdfium2
    record['attachment_status'] = 'official_attachment_unavailable'
    try:
        body = await session.fetch(url, max_bytes=24_000_000)
        pages, text = await asyncio.to_thread(_pdf_first_pages, body, 3)
        if text.strip():
            record.update(attachment_status='official_pdf_excerpt_read', attachment_sha256=hashlib.sha256(body).hexdigest(),
                          original_bytes=len(body), page_count=pages, pdf_excerpt=text[:7000], pages_checked=min(3,pages))
    except (httpx.HTTPError, pypdfium2.PdfiumError, ValueError):
        pass


def _asx_company_directory(document, identifier):
    expected = rf'^Search results: Company announcements for .+ \({identifier}\) Released between '
    return any(re.match(expected, ' '.join(h.text_content().split()))
               for h in document.xpath('//h2'))


async def asx_annual_reports(session, identifier, period, cutoff):
    if not re.fullmatch(r'[A-Z0-9]{3}', identifier) or not re.fullmatch(r'20\d{2}', period) or int(period)>cutoff.year:
        raise ValueError('Use an ASX issuer code and the annual report year.')
    payload = await session.fetch(ASX_ANNOUNCEMENTS, params={'by':'asxCode','asxCode':identifier,
                                 'timeframe':'Y','year':period}, max_bytes=3_000_000)
    document = html.fromstring(payload)
    company_directory = _asx_company_directory(document, identifier)
    reports = []
    for link in document.xpath('//a[contains(@href,"displayAnnouncement.do")]'):
        title = ' '.join(link.text_content().split())
        if not re.search(r'\bannual report\b',title,re.I) or not re.search(rf'\b{period}\b',title):
            continue
        if re.search(r'\b(?:US Annual Report|20-F|notice of|presentation)\b',title,re.I):
            continue
        [row] = link.xpath('ancestor::tr[1]')
        values = row.text_content().split()
        filed = datetime.strptime(values[0], '%d/%m/%Y').date()
        match = re.fullmatch(r'/asx/v2/statistics/displayAnnouncement\.do\?display=pdf&idsId=(\d{8})',
                             link.get('href'))
        if not match or filed > cutoff or (not company_directory and (len(values) < 4 or values[3] != identifier)):
            continue
        locator = urljoin(ASX_ANNOUNCEMENTS, link.get('href'))
        reports.append({'record_role':'official_annual_report_locator','issuer_code':identifier,
                        'report_year':int(period),'filing_date':filed.isoformat(),'market':'XASX',
                        'announcement_id':match[1],'document_title':title,'source_url':locator})
    if len(reports) == 1:
        [record] = reports
        landing = html.fromstring(await session.fetch(record['source_url']))
        files = set(landing.xpath('//input[@name="pdfURL"]/@value'))
        if len(files) == 1:
            [file] = files
            if re.fullmatch(r'https://announcements\.asx\.com\.au/asxpdf/\d{8}/pdf/[a-z0-9]+\.pdf',file):
                record['attachment_url'] = file
                await _attach_pdf_excerpt(session, record, file)
    page_read = len(reports)==1 and reports[0].get('attachment_status')=='official_pdf_excerpt_read'
    return ('ok' if page_read else 'catalog_only' if reports else 'no_matching_returned_record'), reports


async def asx_periodic_attachments(session, identifier, period, cutoff, *, form):
    filed_on = date.fromisoformat(period)
    if filed_on > cutoff or form not in ASX_FORMS or not re.fullmatch(r'[A-Z0-9]{3}', identifier):
        raise ValueError('Use an ASX code, an exact announcement date and Appendix 4D, 4C or 5B.')
    raw = await session.fetch(ASX_ANNOUNCEMENTS, params={'by':'asxCode','asxCode':identifier,
        'timeframe':'Y','year':str(filed_on.year)}, max_bytes=3_000_000)
    root = html.fromstring(raw)
    if not _asx_company_directory(root, identifier):
        return 'issuer_identity_unconfirmed', []
    reports = {}
    for link in root.xpath('//a[contains(@href,"displayAnnouncement.do")]'):
        title = ' '.join((link.text or '').split())
        if not re.search(ASX_FORMS[form], title, re.I):
            continue
        parent = link.xpath('ancestor::tr[1]')
        values = parent[0].text_content().split() if parent else []
        if not values or values[0] != filed_on.strftime('%d/%m/%Y'):
            continue
        path = link.get('href')
        match = re.fullmatch(r'/asx/v2/statistics/displayAnnouncement\.do\?display=pdf&idsId=(\d{8})', path or '')
        if match:
            reports[match[1]] = {'source_url':urljoin(ASX_ANNOUNCEMENTS,path),'document_title':title}
    if len(reports) != 1:
        return ('filing_identity_ambiguous' if reports else 'no_matching_returned_record'), list(reports.values())
    [(announcement_id, record)] = reports.items()
    landing = html.fromstring(await session.fetch(record['source_url']))
    files = set(landing.xpath('//input[@name="pdfURL"]/@value'))
    if len(files) != 1:
        return 'catalog_only', [record]
    [file] = files
    if not re.fullmatch(r'https://announcements\.asx\.com\.au/asxpdf/\d{8}/pdf/[a-z0-9]+\.pdf',file):
        return 'catalog_only', [record]
    record.update(record_role='official_asx_periodic_filing', market='XASX', issuer_code=identifier,
                  appendix=form, filing_date=filed_on.isoformat(), announcement_id=announcement_id,
                  attachment_url=file)
    await _attach_pdf_excerpt(session, record, file)
    if record.get('attachment_status') != 'official_pdf_excerpt_read':
        return 'catalog_only', [record]
    if not re.search(ASX_FORMS[form], record['pdf_excerpt'], re.I):
        return 'attachment_form_unconfirmed', [record]
    return 'ok', [record]


def _roc_day(value):
    if not re.fullmatch(r'\d{7}', str(value)):
        raise ValueError('TWSE snapshot date is unavailable')
    return date(int(value[:3])+1911, int(value[3:5]), int(value[5:7]))


async def twse_financial_snapshot(session, identifier, period, cutoff, *, statement, sector):
    if not re.fullmatch(r'\d{4,6}', identifier) or not re.fullmatch(r'20\d{2}-Q[1-4]', period):
        raise ValueError('Use a listed issuer code and exact period YYYY-Q1 to YYYY-Q4.')
    if statement not in TWSE_STATEMENTS or sector not in TWSE_SECTORS:
        raise ValueError('Select a statement and its table sector.')
    source_url = f'https://openapi.twse.com.tw/v1/opendata/{TWSE_STATEMENTS[statement]}_{TWSE_SECTORS[sector]}'
    entries = await session.json(source_url, max_bytes=4_000_000)
    if not isinstance(entries, list) or any(not isinstance(row, dict) for row in entries):
        raise TypeError('Unexpected TWSE financial snapshot schema')
    company = [row for row in entries if row.get('公司代號') == identifier]
    if len(company) != 1:
        return ('issuer_identity_unconfirmed', [])
    [record] = company
    exported_on = _roc_day(record.get('出表日期'))
    observed_period = f"{int(record['年度'])+1911}-Q{int(record['季別'])}"
    context = {'source_url': source_url, 'issuer_code': identifier, 'issuer_name': record.get('公司名稱'),
        'observed_period': observed_period, 'snapshot_date': exported_on.isoformat(), 'statement': statement,
        'statement_scope': 'consolidated', 'revision_history_complete':False}
    if exported_on > cutoff:
        return 'historical_vintage_unverified', [context]
    if observed_period != period:
        return 'requested_snapshot_unavailable', [context]
    return 'ok', [{**context, 'raw_provider_fields':record,
                  'numeric_fact_authority':False, 'scale_and_duration_status':'not_bound_to_filing'}]


async def nse_annual_reports(session, identifier, period, cutoff):
    if not identifier or not re.fullmatch(r'20\d{2}-20\d{2}', period):
        raise ValueError('Use an NSE equity symbol or exact listed issuer name and an annual report year pair.')
    first, last = period.split('-')
    if int(last) != int(first) + 1 or int(last) > cutoff.year:
        raise ValueError('Use consecutive report years through the research cutoff.')
    exact_name = None
    if not re.fullmatch(r'[A-Z][A-Z0-9&-]{0,19}', identifier):
        symbols = csv.DictReader((await session.fetch(NSE_SYMBOLS)).decode('utf-8-sig').splitlines(),
                                 skipinitialspace=True)
        matches = {r['SYMBOL'] for r in symbols if r['SERIES'] == 'EQ'
                   and _issuer_name(r['NAME OF COMPANY']) == _issuer_name(identifier)}
        if len(matches) != 1:
            return 'issuer_identity_unconfirmed', []
        exact_name = identifier
        [identifier] = matches
        if not re.fullmatch(r'[A-Z][A-Z0-9&-]{0,19}', identifier):
            raise TypeError('Invalid NSE symbol returned by publisher directory')
    payload = await session.json(NSE_ANNUAL, params={'index':'equities','symbol':identifier})
    rows = payload['data']
    if not isinstance(rows, list):
        raise TypeError('NSE annual reports must be a list')
    items = []
    for row in rows:
        if (row['fromYr'], row['toYr']) != (first, last):
            continue
        if exact_name and _issuer_name(row['companyName']) != _issuer_name(exact_name):
            raise TypeError('NSE report issuer differs from the listed company')
        broadcast = datetime.strptime(row['broadcast_dttm'], '%d-%b-%Y %H:%M:%S')
        if broadcast.date() > cutoff:
            continue
        original = urlsplit(row['fileName'])
        path = rf'/annual_reports/AR_\d+_{re.escape(identifier)}_{first}_{last}_[A-Za-z0-9_]+\.pdf'
        if (original.scheme != 'https' or original.netloc not in NSE_ARCHIVES or original.query
                or original.fragment or not re.fullmatch(path, original.path, re.I)):
            raise TypeError('NSE attachment identity does not match requested symbol and report years')
        items.append({'record_role':'official_annual_report_locator', 'market':'XNSE',
                      'issuer_code':identifier, 'issuer_name':row['companyName'], 'report_year_from':int(first),
                      'report_year_to':int(last), 'broadcast_at':broadcast.isoformat()+'+05:30',
                      'filing_date':broadcast.date().isoformat(), 'submission_type':row['submission_type'],
                      'source_url':original.geturl()})
    if len(items) == 1:
        [record] = items
        await _attach_pdf_excerpt(session, record, record['source_url'])
    return 'ok', sorted(items, key=lambda row: row['broadcast_at'], reverse=True)


def _duration_record(body, identifier, requested_date):
    _, text = _pdf_first_pages(body, 1)
    flat = ' '.join(text.split())
    if not re.search(rf'\bVanguard Total Bond Market ETF\s*\|?\s*{identifier}\b', flat, re.I):
        raise TypeError('Vanguard fact sheet does not identify the requested fund')
    stamp = re.search(r'\bAs of ([A-Za-z]+ \d{1,2}, \d{4})\b', flat[:600], re.I)
    if not stamp:
        raise TypeError('Vanguard fact sheet date unavailable')
    actual = datetime.strptime(stamp[1], '%B %d, %Y').date()
    if actual != requested_date:
        return 'requested_snapshot_unavailable', [{'record_role':'available_snapshot_locator',
            'fund_symbol':identifier, 'observation_date':actual.isoformat()}]
    durations = re.findall(r'\bAverage duration\s*(?:[5⁵]\s*)?(\d+\.\d+) years\s+(\d+\.\d+) years', flat, re.I)
    if len(durations) != 1 or 'Total Bond Market ETF' not in flat or 'Aggregate Float Adjusted Index' not in flat:
        raise TypeError('Vanguard average duration columns could not be bound')
    [(fund, benchmark)] = durations
    return 'ok', [{'record_role':'fund_average_duration', 'fund_symbol':identifier,
                   'observation_date':actual.isoformat(), 'value':fund, 'unit':'years',
                   'benchmark_average_duration_years':benchmark, 'publication_date':None}]


async def vanguard_fund_duration(session, identifier, period, cutoff):
    if identifier not in VANGUARD_FACTSHEETS:
        raise ValueError('A publisher fact-sheet path is currently registered for BND.')
    requested = date.fromisoformat(period)
    if requested > cutoff:
        raise ValueError('Requested observation is after the research cutoff.')
    url = VANGUARD_FACTSHEETS[identifier]
    body = await session.fetch(url, max_bytes=2_000_000)
    status, items = await asyncio.to_thread(_duration_record, body, identifier, requested)
    return status, [{**item, 'source_url':url, 'pdf_page':1} for item in items]
