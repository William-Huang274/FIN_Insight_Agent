"""Resolve explicit public references through publication catalogs."""
from datetime import date, datetime
import re
from urllib.parse import urldefrag, urlsplit

from .external_sources import (
    ExternalSourceError, ProviderHit, WEB_DISPATCH_RECONCILIATION_CODES, _host_in_domains,
)

_EU = re.compile(r'\b(regulation|directive|decision)\s*(?:\(EU\)|EU)?\s*((?:19|20)\d\d)/(\d{1,4})\b', re.I)
_US_TREASURY_PDF = re.compile(r'/instit/annceresult/press/preanre/(20\d\d)/R_(20\d{6})_\d+\.pdf')
_MATURITY = re.compile(
    r'\b(?:matur(?:ity|ing|es)|due)\s*(?:date\s*:?|on\s+)?\s*'
    r'(\d{4}-\d\d-\d\d|[a-z]+\s+\d{1,2},?\s+\d{4})\b', re.I)
_TREASURY_DIRECTORY = 'https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query'
_SSE_NOTICE = re.compile(
    r'/disclosure/bond/announcement/bookentry/c/new/(20\d{2}-\d\d-\d\d)/(\d{6})_(20\d{6})_[A-Z0-9]+\.pdf')
_SOVEREIGN_NAME = re.compile(r'20\d{2}年记账式(?:附息|贴现)（[一二三四五六七八九十百零〇]+期）国债')


# A requested disclosure venue is part of the material's identity.
_DISCLOSURE_VENUES = (
    (r'\bSEDAR\+?(?=\W|$)', ('sedarplus.ca',)),
    (r'\bNational Storage Mechanism\b|\bFCA\s+NSM\b', ('fca.org.uk',)),
    (r'\b(?:Netherlands|Dutch)\s+AFM\b|\bAFM\b.*\bESEF\b|\bESEF\b.*\bAFM\b', ('afm.nl',)),
    (r'巨潮资讯|巨潮資訊|\bCNINFO\b', ('cninfo.com.cn',)),
    (r'公開資訊觀測站|公开资讯观测站|\bMOPS\b', ('mops.twse.com.tw', 'mopsov.twse.com.tw')),
    (r'\b(?:Korean\s+)?(?:OpenDART|DART)\b|전자공시시스템', ('dart.fss.or.kr',)),
    (r'\bNational Stock Exchange of India\b|\bNSE India\b', ('nseindia.com',)),
    (r'中国政府采购网|中國政府採購網', ('ccgp.gov.cn',)),
)

def official_scope(query):
    """Only sources explicitly identified by jurisdiction and task."""
    material = re.search(r'\b(?:filing|filed|report|disclosure|procurement|tender)\b'
                         r'|年[报報]|年度[报報]告|申报|披露|사업보고서|採購|采购|中标', query, re.I)
    if material:
        matches = [domains for pattern, domains in _DISCLOSURE_VENUES if re.search(pattern, query, re.I)]
        if len(matches) == 1:
            return matches[0]
    for pattern, domains in (
        (r'\bBLS\b.*\bCPI\b|\bBLS\b.*consumer price index', ('bls.gov',)),
        (r'国家统计局.*统计公报|统计公报.*国家统计局', ('stats.gov.cn',)),
        (r'\bMETI\s+Japan\b.*\b(?:guidelines?|publication|report)\b|経済産業省.*(?:ガイドライン|報告書)', ('meti.go.jp',)),
        (r'广州(?:市)?.*(?:预算|财政)', ('czj.gz.gov.cn', 'gz.gov.cn', 'gzrd.gov.cn')),
        (r'\b(?:new york city|nyc)\b.*\blocal law\b', ('nyc.gov',)),
        (r'\b(?:reserve bank of india|RBI)\b.*\b(?:repo rate|monetary policy)\b', ('rbi.org.in',)),
    ):
        if re.search(pattern, query, re.I):
            return domains
    return ()


def treasury_maturity(query):
    if not re.search(r'\b(?:u\.?s\.?|united states)\s+treasury\b', query, re.I):
        return None
    if not re.search(r'\b(?:auction|initial issue|new issue)\b', query, re.I):
        return None
    match = _MATURITY.search(query)
    if not match:
        return None
    value = match[1].replace(',', '')
    for shape in ('%Y-%m-%d', '%B %d %Y', '%b %d %Y'):
        try:
            return datetime.strptime(value, shape).date()
        except ValueError:
            continue
    return None


def japanese_annual_filing_scope(query, issuer):
    """A foreign listing is another route to identifying a Japanese issuer."""
    if not issuer or not re.search(r'\bannual report\b|有価証券報告書|年报', query, re.I):
        return None
    countries = {str(v.get('stateOrCountryDescription', '')).casefold()
                 for v in issuer.data.get('addresses', {}).values() if isinstance(v, dict)}
    if 'japan' not in countries:
        return None
    years = {int(y) for y in re.findall(r'\b(?:FY\s*)?(20\d\d)\b', query, re.I)}
    name = issuer.data.get('name')
    if len(years) == 1 and isinstance(name, str) and name:
        return name, years.pop()
    return None


def same_filing_issuer(english_name, official_name):
    def name(value):
        value = re.sub(r'[^a-z0-9 ]+', ' ', value.casefold())
        return ' '.join(word for word in value.split()
                        if word not in {'corp', 'corporation', 'co', 'company', 'ltd', 'limited', 'inc'})
    return bool(english_name) and name(english_name) == name(official_name)


def treasury_result_day(url, text):
    parsed = urlsplit(url)
    match = _US_TREASURY_PDF.fullmatch(parsed.path)
    if parsed.scheme != 'https' or parsed.hostname not in ('treasurydirect.gov', 'www.treasurydirect.gov') or not match:
        return None
    if match[1] != match[2][:4]:
        return None
    prefix = text[:1500]
    stamp = re.search(r'(?m)^(?:For Immediate Release[ \t]+)?[ \t]*([A-Z][a-z]+ \d{1,2}, 20\d{2})'
                      r'(?:[ \t]+\d{3}-\d{3}-\d{4})?[ \t]*$', prefix)
    if not stamp or not re.search(r'TREASURY\s+AUCTION\s+RESULTS', prefix, re.I):
        return None
    try:
        day = datetime.strptime(stamp[1], '%B %d, %Y').date()
    except ValueError:
        return None
    return day if day.strftime('%Y%m%d') == match[2] else None


def sse_bond_code(query):
    if not re.search(r'上交所|上海证券交易所', query) or '国债' not in query:
        return None
    codes = set(re.findall(r'(?<!\d)\d{6}(?!\d)', query))
    return next(iter(codes)) if len(codes) == 1 else None


def sse_treasury_listing(url, text):
    """Bind a written SSE issue name to the exact code and stamped listing notice."""
    parsed = urlsplit(url)
    match = _SSE_NOTICE.fullmatch(parsed.path)
    if (parsed.scheme != 'https' or parsed.hostname not in ('www.sse.com.cn', 'static.sse.com.cn')
            or not match or match[1].replace('-', '') != match[3]):
        return None
    try:
        day = date.fromisoformat(match[1])
    except ValueError:
        return None
    compact = re.sub(r'\s+', '', text).replace('(', '（').replace(')', '）')
    names = set(_SOVEREIGN_NAME.findall(compact[:850]))
    digits = '〇一二三四五六七八九'
    def chinese(number):
        quotient, remainder = divmod(number, 10)
        return (digits[quotient] if quotient > 1 else '') + '十' + (
            digits[remainder] if remainder else '') if quotient else digits[remainder]
    year = ''.join(digits[int(d)] for d in str(day.year))
    signature = f'上海证券交易所{year}年{chinese(day.month)}月{chinese(day.day)}日'
    if (len(names) != 1 or '上市交易的通知' not in compact[:160]
            or not re.search(rf'证券代码为[“"]?{match[2]}(?!\d)', compact)
            or not compact.endswith(signature)):
        return None
    return day, names.pop()


class SseSovereignBondLookup:
    provider_id = 'sse_sovereign_bond_notices'

    def __init__(self, provider, fetcher):
        self.provider = provider
        self.fetcher = fetcher

    async def search(self, request):
        from .company_disclosures import WebsiteSearch

        code = sse_bond_code(request.query)
        listing = request.model_copy(update={'query': f'"{code}" 国债 上市交易的通知',
            'start_published_date': None, 'end_published_date': None, 'max_results': 4})
        listings = await WebsiteSearch(self.provider, ('sse.com.cn',)).search(listing)
        for hit in listings[:4]:
            url = urldefrag(hit.url).url
            path = _SSE_NOTICE.fullmatch(urlsplit(url).path)
            if not path or path[2] != code:
                continue
            try:
                page = await self.fetcher.fetch(url, timeout_seconds=8)
            except (ExternalSourceError, TimeoutError):
                continue
            identity = sse_treasury_listing(page.final_url, page.extracted_text or '')
            if (not identity or urlsplit(page.final_url).path != urlsplit(url).path
                    or identity[0] > request.run_scope.research_as_of.date()):
                continue
            evidence = ProviderHit(title=f'{identity[1]}（{code}）上市交易通知', url=page.final_url)
            maturity = listing.model_copy(update={'query': f'"{identity[1]}" 到期兑付 偿还本金'})
            try:
                maturities = await WebsiteSearch(self.provider, ('mof.gov.cn',)).search(maturity)
            except ExternalSourceError as exc:
                if exc.code in WEB_DISPATCH_RECONCILIATION_CODES:
                    raise
                # Keep verified security identity even when discovery for the other item fails.
                return [evidence]
            results = [evidence]
            for candidate in maturities[:3]:
                try:
                    publication = await self.fetcher.fetch(candidate.url, timeout_seconds=8)
                except (ExternalSourceError, TimeoutError):
                    continue
                host = urlsplit(publication.final_url).hostname or ''
                if _host_in_domains(host, ('mof.gov.cn',)) and has_treasury_maturity(
                    publication.html or '', identity[1],
                ):
                    results.append(candidate)
                    break
            return results
        return []


def has_treasury_maturity(html, name):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    content = re.sub(r'\s+', '', soup.get_text())
    if not ('记账式国债' in content and ('到期兑付' in content or '还本付息' in content)):
        return False
    for cells in soup.select('table tr'):
        values = [re.sub(r'\s+', '', td.get_text()) for td in cells.find_all('td', recursive=False)]
        if (len(values) >= 2 and values[0].replace('(', '（').replace(')', '）') == name
                and re.fullmatch(r'(?:20\d{2}年)?\d{1,2}月\d{1,2}日', values[1])):
            return True
    return False


class OfficialReferenceLookup:
    """Return only an original rendition selected by a government record."""

    def __init__(self, guard):
        self.guard = guard
        self.provider_id = 'official_reference_catalog'

    @staticmethod
    def applicable(request):
        return bool(_EU.search(request.query) or treasury_maturity(request.query))

    async def search(self, request):
        if match := _EU.search(request.query):
            if len(_EU.findall(request.query)) != 1:
                return []
            kind, year, number = match.groups()
            host = 'eur-lex.europa.eu'
            if request.include_domains and not _host_in_domains(host, request.include_domains):
                return []
            if request.search_language and not request.search_language.startswith('en'):
                return []
            act = {'regulation':'reg', 'directive':'dir', 'decision':'dec'}[kind.casefold()]
            return [ProviderHit(title=f'{kind} (EU) {year}/{number}', url=f'https://{host}/eli/{act}/{year}/{number}/oj/eng')]

        import asyncio
        import httpx
        from .public_network import http_options

        maturity = treasury_maturity(request.query)
        if not maturity:
            return []
        host = 'treasurydirect.gov'
        if request.include_domains and not _host_in_domains(host, request.include_domains):
            return []
        t = re.search(r'\b(\d{1,2})[- ]year\s+(note|bond)\b', request.query, re.I)
        kind = t[2].title() if t else None
        is_initial = bool(re.search(r'\b(?:first|initial|original|new issue)\b', request.query, re.I))
        filters = [f'maturity_date:eq:{maturity.isoformat()}']
        if kind:
            filters.append(f'security_type:eq:{kind}')
        if is_initial:
            filters.append('reopening:eq:No')
        params = {
            'filter': ','.join(filters),
            'fields': 'cusip,security_type,security_term,auction_date,maturity_date,pdf_filenm_comp_results,reopening',
            'page[size]': 16,
        }
        address = await asyncio.to_thread(self.guard.validate, _TREASURY_DIRECTORY)
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False, **http_options()) as client:
                response = await client.get(address, params=params)
                response.raise_for_status()
                envelope = response.json()
            rows = envelope['data']
            if (not isinstance(rows, list) or len(rows) > 16
                    or envelope['meta']['total-count'] != len(rows)):
                return []
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise ExternalSourceError('treasury_auction_catalog_unavailable') from exc

        results = []
        for row in rows:
            try:
                day = date.fromisoformat(row['auction_date'])
                filename = row['pdf_filenm_comp_results']
                cusip = row['cusip']
                if (row['maturity_date'] != maturity.isoformat() or day > request.run_scope.research_as_of.date()
                        or (kind and (row['security_type'] != kind or row['security_term'] != f'{t[1]}-Year'))
                        or (is_initial and row['reopening'] != 'No')
                        or not re.fullmatch(r'[0-9A-Z]{9}', cusip)
                        or not re.fullmatch(rf'R_{day:%Y%m%d}_\d+\.pdf', filename)):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            url = f'https://{host}/instit/annceresult/press/preanre/{day.year}/{filename}'
            results.append(ProviderHit(url=url,title=f'US Treasury auction result {cusip} {day}'))
        return results
