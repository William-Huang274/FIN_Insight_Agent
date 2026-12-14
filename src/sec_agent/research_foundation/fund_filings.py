"""Resolve public N-PORT filings using the SEC series registry and EDGAR."""
import asyncio
import csv
from dataclasses import dataclass
from datetime import date, datetime
from io import StringIO
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from connectors.sec_edgar_connector import SecEdgarConnector

from .external_sources import ExternalSourceError, ProviderHit


_REGISTRY = ('https://www.sec.gov/data-research/sec-markets-data/'
             'investment-company-series-class-information')
_REGISTRY_CSV = re.compile(
    r'/files/investment/data/other/investment-company-series-(?:and-)?class-information/'
    r'investment-company-series-class-(20\d{2})\.csv')
_NPORT = re.compile(r'\b(?:N-PORT|NPORT-P)(/A)?\b', re.I)
_ISO_DAY = r'20\d{2}-\d{2}-\d{2}'
_EN_DAY = r'[A-Za-z]+ \d{1,2},? 20\d{2}'
_ZH_DAY = r'20\d{2}年\s*\d{1,2}月\s*\d{1,2}日'
_DAY = re.compile(rf'\b(?:{_ISO_DAY}|{_EN_DAY})\b|{_ZH_DAY}')
_REPORT_DATE = re.compile(
    rf'\b(?:reporting period|report period|period of report)\s*(?:end(?:ed|ing)?|as of|:)?\s*({_ISO_DAY}|{_EN_DAY})\b'
    rf'|(?:报告期|報告期)\s*(?:截至|为|為|：|:)?\s*({_ISO_DAY}|{_ZH_DAY})', re.I)
_FILING_DATE = re.compile(
    rf'\b(?:filed|filing date)\s*(?:on|in|is|:)?\s*({_ISO_DAY}|{_EN_DAY})\b'
    rf'|(?:申报日期|申報日期|提交日期)\s*(?:为|為|：|:)?\s*({_ISO_DAY}|{_ZH_DAY})', re.I)
_SERIES = re.compile(r'\bS\d{9}\b', re.I)
_CLASS = re.compile(r'\bC\d{9}\b', re.I)
_ACCESSION = re.compile(r'\d{10}-\d{2}-\d{6}')


def _date(text):
    text = re.sub(r'\s*([年月日])\s*', r'\1', text).replace(',', '')
    for shape in ('%Y-%m-%d', '%B %d %Y', '%b %d %Y', '%Y年%m月%d日'):
        try:
            return datetime.strptime(text, shape).date()
        except ValueError:
            continue
    return None


def nport_query(query):
    form = _NPORT.search(query)
    if not form or re.search(r'\bNT\s+NPORT-P\b', query, re.I):
        return None
    labelled = {next(x for x in m.groups() if x) for m in _REPORT_DATE.finditer(query)}
    filing_dates = {next(x for x in m.groups() if x) for m in _FILING_DATE.finditer(query)}
    dates = {_date(v) for v in (labelled or ({m[0] for m in _DAY.finditer(query)} - filing_dates))} - {None}
    if len(dates) != 1:
        return None
    filed_days = {_date(v) for v in filing_dates}
    if len(filed_days) > 1 or None in filed_days:
        return None
    wants_amendment = form[1] or re.search(r'\b(?:amended|amendment)\b|修订|修訂', query, re.I)
    wants_original = re.search(r'\boriginal\b|原始申报|原始申報', query, re.I)
    if wants_amendment and wants_original:
        return None
    forms = ('NPORT-P/A',) if wants_amendment else ('NPORT-P',) if wants_original else ('NPORT-P','NPORT-P/A')
    return next(iter(dates)), forms, next(iter(filed_days), None)


def _name(text):
    return ' '.join(re.findall(r'[a-z0-9]+', text.lower()))


@dataclass(frozen=True)
class FundSeries:
    cik: str
    series_id: str
    name: str
    classes: tuple[tuple[str, str], ...]


def registry_release(page, cutoff):
    if page.final_url != _REGISTRY or not page.html:
        raise ExternalSourceError('sec_fund_registry_directory_identity_unverified')
    releases = {}
    for anchor in BeautifulSoup(page.html, 'html.parser').select('a[href]'):
        url = urljoin(_REGISTRY, anchor['href'])
        target = urlsplit(url)
        if (target.scheme, target.netloc, target.query, target.fragment) != ('https', 'www.sec.gov', '', ''):
            continue
        if not (match := _REGISTRY_CSV.fullmatch(target.path)):
            continue
        stated = anchor.parent.get_text(' ', strip=True)
        update = re.search(r'Updated\s+(\d{1,2}/\d{1,2}/\d{2,4})', stated, re.I)
        if not update:
            continue
        try:
            day = datetime.strptime(update[1], '%m/%d/%Y' if len(update[1].rsplit('/',1)[-1]) == 4 else '%m/%d/%y').date()
        except ValueError:
            continue
        if day.year == int(match[1]) and day <= cutoff:
            releases.setdefault(day, set()).add(url)
    if not releases or len(releases[max(releases)]) != 1:
        raise ExternalSourceError('sec_fund_registry_release_unresolved')
    return next(iter(releases[max(releases)]))


def fund_series_records(raw):
    groups = {}
    try:
        rows = csv.DictReader(StringIO(raw.decode('utf-8-sig')))
        keys = {'CIK Number','Series ID','Series Name','Class ID','Class Ticker'}
        if not keys <= set(rows.fieldnames or ()):
            raise ValueError('registry columns')
        for row in rows:
            cik, series, name, cls, ticker = (row[k].strip() for k in (
                'CIK Number','Series ID','Series Name','Class ID','Class Ticker'))
            if not re.fullmatch(r'\d{1,10}', cik) or not _SERIES.fullmatch(series) or not _name(name):
                continue
            classes = groups.setdefault((cik.zfill(10),series.upper(),name), set())
            if _CLASS.fullmatch(cls):
                classes.add((cls.upper(),ticker.upper()))
    except (ValueError, AttributeError, csv.Error) as exc:
        raise ExternalSourceError('sec_fund_registry_invalid') from exc
    return tuple(FundSeries(*group,tuple(sorted(classes))) for group,classes in groups.items())


def resolve_fund_series(records, query):
    series_ids = {m[0].upper() for m in _SERIES.finditer(query)}
    class_ids = {m[0].upper() for m in _CLASS.finditer(query)}
    symbols = {next(value for value in m.groups() if value).upper() for m in re.finditer(
        r'\b(?:ticker|symbol)\s*[:=]?\s*([A-Z0-9.]{1,8})\b|(?:^|\s)\$([A-Z0-9.]{1,8})\b',
        query,re.I)}
    if max(map(len,(series_ids,class_ids,symbols))) > 1:
        return None
    identity = f' {_name(query)} '
    named = [(len(_name(item.name)),item) for item in records if f' {_name(item.name)} ' in identity]
    if named:
        strongest = max(score for score,_ in named)
        records = [item for score,item in named if score == strongest]
    elif not (series_ids or class_ids or symbols):
        return None
    candidates = {(item.cik,item.series_id):item for item in records
        if (not series_ids or item.series_id in series_ids)
        and (not class_ids or any(cls in class_ids for cls,_ in item.classes))
        and (not symbols or any(ticker in symbols for _,ticker in item.classes))}
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def nport_filing_record(html, index_url, series, form, filed, report, accession):
    """Only admit an original SEC index binding form, fund series and both dates."""
    soup = BeautifulSoup(html, 'html.parser')
    if not soup.title or accession not in soup.title.get_text(strip=True):
        return None
    expected = {'Filing Date':filed.isoformat(), 'Period of Report':report.isoformat()}
    for key, value in expected.items():
        seen = {node.find_next_sibling().get_text(strip=True)
                for node in soup.select('.infoHead') if node.get_text(strip=True) == key
                and node.find_next_sibling() is not None}
        if seen != {value}:
            return None
    text = ' '.join(soup.stripped_strings)
    if not re.search(r'\bForm\s+'+re.escape(form)+r'(?=\s|[:–-])',text,re.I):
        return None
    # EDGAR versions display the series label either as a link or plain text.
    series_rows = {sid.upper() for tr in soup.select('tr')
                   for sid in re.findall(r'\bSeries\s+(S\d{9})\b',tr.get_text(' ',strip=True),re.I)}
    if series_rows != {series.series_id}:
        return None
    root = index_url.rsplit('/',1)[0] + '/'
    xml = root + 'primary_doc.xml'
    if not any(urljoin(index_url, a['href']) == xml for a in soup.select('table.tableFile a[href]')):
        return None
    return {'cik':series.cik,'series_id':series.series_id,'series_name':series.name,'form':form,
            'report_date':report.isoformat(),'filing_date':filed.isoformat(),'accession_number':accession,
            'filing_index_url':index_url,'primary_xml_url':xml}


class NPortSeriesSearch:
    provider_id = 'sec_nport_series_filings'

    def __init__(self, sources, origin, selection):
        self.sources, self.origin = sources, origin
        self.period, self.forms, self.filed = selection
        self.registry = None
        self.records = {}
        self.series = None
        self.diagnostics = []

    async def search(self, request):
        from .company_disclosures import Issuer

        cutoff = request.run_scope.research_as_of.date()
        if self.period > cutoff:
            raise ExternalSourceError('sec_nport_report_after_cutoff')
        page = await self.origin.fetch(_REGISTRY, timeout_seconds=10)
        self.registry = registry_release(page, cutoff)
        cache = self.sources.fund_registry
        if self.registry not in cache:
            raw = await self.sources.get(self.registry, timeout=18)
            cache[self.registry] = fund_series_records(raw)
        self.series = resolve_fund_series(cache[self.registry],request.query)
        if not self.series:
            raise ExternalSourceError('sec_nport_series_unresolved_or_ambiguous')
        cik = self.series.cik
        issuer = Issuer('',await self.sources.submissions_for(cik),[],'',None)
        await self.sources.load_history(issuer,request)
        self.diagnostics.extend(issuer.history_failures)
        rows = [row for row in issuer.filings(request,required_forms=self.forms)
                if row[0] in self.forms and row[2] == self.period
                and (self.filed is None or row[1] == self.filed)
                and row[2] <= row[1] and _ACCESSION.fullmatch(row[3] or '')]
        if len(rows) > 48:
            raise ExternalSourceError('sec_nport_scope_needs_filing_date')
        gate = asyncio.Semaphore(4)
        async def inspect(row):
            form,filed,report,accession,_ = row
            base = f'{SecEdgarConnector.ARCHIVES_BASE_URL}/{int(cik)}/{accession.replace("-", "")}/'
            async with gate:
                url = base + accession + '-index.htm'
                try:
                    page = await self.origin.fetch(url,timeout_seconds=9)
                except ExternalSourceError as exc:
                    self.diagnostics.append({'accession_number':accession,'reason':exc.code})
                    return None
            if page.final_url != url or not page.html:
                self.diagnostics.append({'accession_number':accession,'reason':'sec_nport_index_identity_unverified'})
                return None
            return nport_filing_record(page.html,url,self.series,form,filed,report,accession)

        for record in await asyncio.gather(*(inspect(r) for r in rows)):
            if record:
                self.records[record['filing_index_url']] = record
        return [ProviderHit(url=url,title=f"{r['series_name']} · {r['form']} · {r['report_date']}",
                            published_at=r['filing_date']) for url,r in self.records.items()]

    def navigation(self):
        return {'registry_url':self.registry,'websites':[],'website_role':'navigation_only',
                'filing_indexes':[{'url':url, **record} for url,record in self.records.items()],
                'filing_attempts':self.diagnostics,
                **({'cik':self.series.cik,'series_id':self.series.series_id,'series_name':self.series.name}
                   if self.series else {})}
