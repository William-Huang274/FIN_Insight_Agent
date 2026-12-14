"""Locate named survey editions in their publisher's public catalog.
Catalog HTML may contain newer releases. Only original, date-checked documents
are exposed to the caller. No release dates, document IDs or conclusions are configured.
"""
import asyncio
import calendar
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .external_sources import ExternalSourceError, ProviderHit, _host_in_domains
from .official_publication_dates import budget_draft_years


_MONTHS = {calendar.month_name[n].lower(): n for n in range(1, 13)}
_MONTH_PATTERN = '|'.join(_MONTHS)
_SCF = r'(?:survey of consumer finances|消费者财务调查|家庭财务调查|\bscf\b)'
_GUANGZHOU_BUDGET_INDEX = '/zwgk/zfxxgkml/czyjs/czyjs/mindex.html'
_NDRC_ORDERS_INDEX = '/xxgk/zcfb/fzggwl/'
_NATIONAL_BULLETIN_INDEX = '/sj/tjgb/ndtjgb/qgndtjgb/'


@dataclass(frozen=True)
class PublisherCatalog:
    provider_id: str
    host: str
    year: int
    month: int = 0
    stage: str = ''

    @classmethod
    def match(cls, request):
        query = request.query.casefold()
        cutoff = request.run_scope.research_as_of.date()
        if '广州' in query and '预算' in query and '部门预算' not in query:
            years = set(re.findall(r'(20\d{2})\s*年', query))
            draft_years = budget_draft_years(query)
            years = draft_years or years
            if len(years) != 1:
                return None
            route = cls('municipal_budget_catalog', 'czj.gz.gov.cn', int(years.pop()))
        elif '国家统计局' in query and re.search(r'国民经济和社会发展统计公报|全国年度统计公报', query):
            years = set(re.findall(r'(20\d{2})\s*年(?=\s*(?:国民经济|全国|年度统计公报))',query))
            if not years:
                years = set(re.findall(r'(20\d{2})\s*年',query))
            if len(years) != 1:
                return None
            route = cls('nbs_annual_bulletin_catalog','www.stats.gov.cn',int(years.pop()))
        elif re.search(r'国家(?:发展(?:和)?改革|发改)委|\bndrc\b', query) and re.search(r'第\s*\d+\s*号(?:令)?', query):
            years = set(re.findall(r'(20\d{2})\s*年', query))
            orders = set(re.findall(r'第\s*(\d{1,4})\s*号(?:令)?', query))
            if len(years) != 1 or len(orders) != 1:
                return None
            route = cls('ndrc_order_catalog', 'www.ndrc.gov.cn', int(years.pop()), stage=orders.pop())
        elif ('michigan' in query or '密歇根' in query) and re.search(
                r'consumer sentiment|surveys? of consumers|消费者信心|消费者调查', query):
            en = re.findall(rf'\b({_MONTH_PATTERN})\s+(20\d{{2}})\b', query)
            zh = re.findall(r'(20\d{2})\s*年\s*(1[0-2]|0?[1-9])\s*月', query)
            periods = {(int(y), _MONTHS[m]) for m, y in en} | {(int(y), int(m)) for y, m in zh}
            if len(periods) != 1:
                return None
            year, month = periods.pop()
            prelim = bool(re.search(r'prelim|初值', query))
            final = bool(re.search(r'final|终值', query))
            # Don't silently select one version when a comparison is requested.
            if prelim and final:
                return None
            route = cls('michigan_survey_catalog', 'data.sca.isr.umich.edu', year, month, 'Preliminary' if prelim else 'Final' if final else '')
        elif ('federal reserve' in query or '美联储' in query) and re.search(_SCF, query):
            # Bind the requested survey edition, not the year it might be released.
            match = re.search(rf'{_SCF}\s*[(（]?\s*(20\d{{2}})\b', query) or re.search(
                rf'(20\d{{2}})\s*(?:年|edition of the)?\s*{_SCF}', query)
            if not match:
                return None
            route = cls('fed_scf_release_catalog', 'www.federalreserve.gov', int(match[1]))
        else:
            return None
        if route.year > cutoff.year or (request.include_domains and not _host_in_domains(route.host, request.include_domains)):
            return None
        return route


class CatalogSearch:
    def __init__(self, catalog, origin):
        self.catalog = catalog
        self.provider_id = catalog.provider_id
        self.origin = origin

    async def _index(self, url):
        page = await self.origin.fetch(url, timeout_seconds=15)
        if page.final_url != url or not page.html:
            raise ExternalSourceError('publisher_catalog_identity_unverified')
        return BeautifulSoup(page.html, 'html.parser')

    async def _ndrc_order(self):
        cat = self.catalog
        catalog = f'https://{cat.host}{_NDRC_ORDERS_INDEX}'
        label = re.compile(rf'(?<!\d){cat.year}\s*年?\s*第\s*{int(cat.stage)}\s*号(?:令)?(?:】|\s|$)')
        for index in range(5):
            url = catalog if index == 0 else urljoin(catalog, f'index_{index}.html')
            soup = await self._index(url)
            matches = {}
            for anchor in soup.select('a[href]'):
                title = ' '.join(anchor.stripped_strings)
                target = urljoin(url, anchor['href'])
                parsed = urlsplit(target)
                if (parsed.scheme == 'https' and parsed.netloc == cat.host
                        and not parsed.query and not parsed.fragment
                        and re.fullmatch(_NDRC_ORDERS_INDEX+r'\d{6}/t\d{8}_\d+\.html', parsed.path)
                        and label.search(title)):
                    matches[target] = title
            if matches:
                return [ProviderHit(url=target,title=title) for target,title in matches.items()] if len(matches)==1 else []
        return []

    async def search(self, request):
        cat = self.catalog
        if cat.provider_id == 'municipal_budget_catalog':
            index = f'https://{cat.host}{_GUANGZHOU_BUDGET_INDEX}'
            soup = await self._index(index)
            title = f'{cat.year}年广州市级财政预算'
            pages = {}
            for link in soup.select('a[href]'):
                label = ' '.join(link.stripped_strings)
                address = urljoin(index, link['href'])
                parsed = urlsplit(address)
                if (label == title and parsed.scheme == 'https' and parsed.netloc == cat.host
                        and re.fullmatch(r'/zwgk/zfxxgkml/czyjs/czyjs/content/post_\d+\.html', parsed.path)
                        and not parsed.query and not parsed.fragment):
                    pages[address] = ProviderHit(title=title, url=address)
            return list(pages.values()) if len(pages) == 1 else []
        if cat.provider_id == 'ndrc_order_catalog':
            return await self._ndrc_order()
        if cat.provider_id == 'nbs_annual_bulletin_catalog':
            url=f'https://{cat.host}{_NATIONAL_BULLETIN_INDEX}'
            soup=await self._index(url)
            hits={}
            labels={f'{cat.year}年',f'中华人民共和国{cat.year}年国民经济和社会发展统计公报'}
            for link in soup.select('a[href]'):
                label=' '.join(link.stripped_strings)
                target=urljoin(url,link['href'])
                parsed=urlsplit(target)
                if (label in labels and parsed.scheme=='https' and parsed.netloc==cat.host
                        and not parsed.query and not parsed.fragment
                        and re.fullmatch(r'/sj/zxfb/\d{6}/t\d{8}_\d+\.html',parsed.path)):
                    hits[target]=ProviderHit(url=target,title=f'中华人民共和国{cat.year}年国民经济和社会发展统计公报')
            return list(hits.values()) if len(hits)==1 else []
        if cat.month:
            url = f'https://{cat.host}/reports.php?year={cat.year}'
            soup = await self._index(url)
            if not soup.find(string=re.compile(rf'^\s*{cat.year} Reports\s*$')):
                raise ExternalSourceError('publisher_catalog_edition_unverified')
            month = calendar.month_name[cat.month]
            labels = [f'{month} {stage} Results' for stage in ((cat.stage,) if cat.stage else ('Final','Preliminary'))]
            hits = []
            for link in soup.select('a[href]'):
                label = ' '.join(link.stripped_strings)
                if label not in labels:
                    continue
                target = urljoin(url, link['href'])
                parsed = urlsplit(target)
                if (parsed.hostname == cat.host and parsed.path == '/fetchdoc.php'
                        and re.fullmatch(r'docid=\d+', parsed.query)):
                    hits.append(ProviderHit(url=target, title=f'{label} ({cat.year})'))
            return sorted(hits,key=lambda hit: 'Final Results' not in hit.title)

        cutoff = request.run_scope.research_as_of.date()
        # The survey launch and results can be published in different years.
        # SCF is triennial; inspect the edition year and subsequent year.
        years = range(cat.year, min(cat.year + 1, cutoff.year) + 1)
        async def year_hits(year):
            url = f'https://{cat.host}/newsevents/pressreleases/{year}-press.htm'
            soup = await self._index(url)
            hits = []
            for link in soup.select('.eventlist__event a[href]'):
                title = ' '.join(link.stripped_strings)
                if not re.search(rf'\b{cat.year} Survey of Consumer Finances\b', title, re.I):
                    continue
                row = link.find_parent('div', class_='row')
                stamp = row.find('time') if row else None
                if not stamp:
                    continue
                try:
                    day = datetime.strptime(stamp.get_text(strip=True), '%m/%d/%Y').date()
                except ValueError:
                    continue
                target = urljoin(url, link['href'])
                if day <= cutoff and urlsplit(target).hostname == cat.host:
                    hits.append(ProviderHit(title=title,url=target,published_at=day.isoformat()))
            return hits
        pages = await asyncio.gather(*(year_hits(y) for y in years),return_exceptions=True)
        hits = [h for page in pages if isinstance(page,list) for h in page]
        if any(isinstance(page,Exception) for page in pages):
            raise ExternalSourceError('publisher_catalog_lookup_incomplete')
        return sorted(hits, key=lambda h:h.published_at, reverse=True)



class TheWeekWireSearch:
    """Read the publisher's public search index for a dated wire-news request."""

    provider_id = 'the_week_wire_archive'

    def __init__(self, fetcher, archive_query):
        self.fetcher = fetcher
        self.archive_query = archive_query

    async def search(self, request):
        from urllib.parse import urlencode
        from .public_news_copies import news_terms, the_week_wire_article

        day, queries, subjects, topics = self.archive_query
        hits = {}
        failure = None
        for query in queries:
            directory = 'https://www.theweek.in/searchresults.html?' + urlencode({'q':query})
            try:
                page = await self.fetcher.fetch(directory, timeout_seconds=15)
            except (ExternalSourceError, TimeoutError) as exc:
                failure = exc
                continue
            if page.final_url != directory or not page.html:
                continue
            soup = BeautifulSoup(page.html, 'html.parser')
            if soup.title and soup.title.get_text(strip=True).casefold() == 'access denied':
                raise ExternalSourceError('publisher_catalog_access_denied')
            for anchor in soup.select('a[href*="/wire-updates/"]'):
                url = urljoin(directory, anchor['href'])
                if not the_week_wire_article(url, day):
                    continue
                title = anchor.get_text(' ', strip=True)
                terms = news_terms(title)
                if subjects <= terms:
                    hits[url] = (len(topics & terms), ProviderHit(url=url, title=title))
            if hits:
                break
        if not hits and failure:
            raise failure
        ranked = sorted(hits.values(), key=lambda row: -row[0])
        return [hit for _, hit in ranked[:min(request.max_results, 3)]]
