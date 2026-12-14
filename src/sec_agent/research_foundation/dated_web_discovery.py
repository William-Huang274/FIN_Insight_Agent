"""Resolve the publication day before handing any ranked hit to a dated task."""
import asyncio
from collections import Counter, OrderedDict
from contextvars import ContextVar
from datetime import date, datetime
import re
from time import perf_counter
from urllib.parse import urljoin, urlsplit, parse_qsl

from sec_agent.research.reviewed_evidence_pack import canonical_digest
from .publication_metadata import explicit_day
from .edinet_public_pdf import edinet_document_number
from .public_news_copies import (REUTERS_REPRINT_HOSTS, dated_wire_query, original_wire_reference,
                                story_locator_matches, verify_attributed_wire_edition, verify_public_news_copy,
                                AP_REPRINT_HOSTS, ap_edition_day, ap_original_article, ap_original_required,
                                ap_archive_query, verify_ap_archive_edition, verify_ap_news_copy)
from .external_sources import (DiscoveryReceipt, ExternalSourceDiscovery, ExternalSourceError,
                               ProviderHit, PublicURLGuard, WEB_DISPATCH_RECONCILIATION_CODES,
                               _host_in_domains, public_address_failure)


def is_url_query(query):
    return query.lower().startswith(('http://', 'https://')) and not any(c.isspace() for c in query)


def filtered_publication_catalog(url):
    """Drupal faceted collection queries identify a listing, not a dated release."""
    return any(re.fullmatch(r'f\[\d+\]', key) and re.match(r'facet_[a-z_]+:', value)
               for key,value in parse_qsl(urlsplit(url).query))


class PublicLocator:
    provider_id = 'direct_public_url'

    def __init__(self, guard=None):
        self.guard = guard or PublicURLGuard()

    async def search(self, request):
        url = await asyncio.to_thread(self.guard.validate, request.query)
        return (ProviderHit(url=url, title=url),)


async def census_publication_page(candidate, fetcher, domains):
    """Return the separately dated catalog page, only if it links to this exact file."""
    from bs4 import BeautifulSoup
    parsed = urlsplit(candidate.canonical_url)
    match = re.fullmatch(r'/library/publications/(\d{4}/[^/]+/[\w-]+)\.pdf', parsed.path)
    if (parsed.hostname != 'www2.census.gov' or not match or parsed.query
            or (domains and not _host_in_domains('www.census.gov', domains))):
        return None
    url = f'https://www.census.gov/library/publications/{match[1]}.html'
    try:
        page = await fetcher.fetch(url, timeout_seconds=15)
        if page.final_url != url or not page.html:
            return None
        soup = BeautifulSoup(page.html, 'html.parser')
        if not any(urljoin(url, a['href']) == candidate.canonical_url for a in soup.select('a[href]')):
            return None
        day = publisher_html_day(page.html)
        title = soup.find('h1')
        if day and title:
            return candidate.model_copy(update={'canonical_url':url, 'source_domain':'www.census.gov',
                'title':title.get_text(' ', strip=True)[:512],
                'candidate_id':canonical_digest({'file_candidate':candidate.candidate_id,'publication_page':url})}), day
    except (ExternalSourceError, TimeoutError, ValueError):
        pass
    return None


# Release series published in the Department of Labor's economic-data archive.
_DOL_SERIES = {
    'cpi': 'Consumer Price Index', 'realer': 'Real Earnings',
    'empsit': 'Employment Situation', 'ppi': 'Producer Price Index',
    'eci': 'Employment Cost Index', 'prod2': 'Productivity and Costs',
    'ximpim': 'Import and Export Price Indexes',
}
_BLS_EMBARGO = re.compile(
    r'Transmission of material in this (?:news )?release is embargoed until\s+'
    r'(?:USDL-\s*\d{2}-\d+\s+)?\d{1,2}:\d{2}\s*[ap]\.m\.\s*\(ET\)\s+'
    r'(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+'
    r'([A-Za-z]+ \d{1,2}, \d{4})', re.I)


async def dol_archive_copy(candidate, fetcher, domains):
    url = urlsplit(candidate.canonical_url)
    if url.hostname != 'www.bls.gov' or (domains and not _host_in_domains('www.dol.gov', domains)):
        return None
    match = re.fullmatch(r'/news\.release/archives/([a-z0-9]+)_(\d{8})\.(?:htm|pdf)', url.path)
    if not match or match[1] not in _DOL_SERIES:
        return None
    series, stamp = match.groups()
    mirror = f'https://www.dol.gov/newsroom/economicdata/{series}_{stamp}.pdf'
    try:
        page = await fetcher.fetch(mirror, timeout_seconds=15)
        text = page.extracted_text or ''
        masthead = ' '.join(text[:1400].split())
        release = _BLS_EMBARGO.search(masthead)
        if (page.final_url != mirror or page.content_type != 'application/pdf' or not release
                or _DOL_SERIES[series].casefold() not in masthead.casefold()
                or 'bls.gov' not in masthead.lower()):
            return None
        day = publisher_day(text)
        if datetime.strptime(release[1], '%B %d, %Y').strftime('%m%d%Y') != stamp or day is None:
            return None
    except (ExternalSourceError, TimeoutError, ValueError):
        return None
    # The mirror has its own locator. Bind all subsequent navigation to the file actually read.
    fields = {'canonical_url': mirror, 'source_domain': 'www.dol.gov', 'title': _DOL_SERIES[series],
              'candidate_id': canonical_digest({'discovered_candidate': candidate.candidate_id, 'official_copy': mirror})}
    return candidate.model_copy(update=fields), day


def filing_index(url):
    parsed = urlsplit(url)
    if parsed.hostname not in {'sec.gov', 'www.sec.gov'}:
        return None
    match = re.fullmatch(r'/Archives/edgar/data/(\d+)/(\d{10})(\d{2})(\d{6})/[^/]+', parsed.path, re.I)
    if match:
        cik, filer, year, sequence = match.groups()
        accession = f'{filer}-{year}-{sequence}'
        return f'https://www.sec.gov/Archives/edgar/data/{cik}/{filer}{year}{sequence}/{accession}-index.htm'
    return None


def publisher_day(text, index=False, *, pdf=False):
    # Skip the fetch provider's own URL/Published header. Reporting period,
    # copyright and arbitrary dates embedded in narrative are not release dates.
    body = text.partition('\n\n')[2] if text.startswith('#') and '\nURL:' in text.partition('\n\n')[0] else text
    if index:
        match = re.search(r'\bFiling Date\s+(\d{4}-\d{2}-\d{2})\s+Accepted\b',body)
        return date.fromisoformat(match[1]) if match else None
    dates = set()
    release_label = (r'(?im)^\s*(?:last update(?:d)?\s*:|release date\s*:|notice date\s*:|'
                     r'embargoed until release[^\n]{0,80}?\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),)'
                     r'\s*([A-Za-z]{3,9} \d{1,2}, \d{4})\b')
    masthead_dates = []
    if pdf:
        # Academic working-paper cover: distinguish the current revision from
        # first circulation. Require both labelled dates before the abstract;
        # dates quoted in findings or bibliography cannot date this version.
        cover = re.split(r'(?im)^\s*Abstract\s*$', body[:1800], maxsplit=1)
        if len(cover) == 2:
            current = re.findall(r'(?im)^\s*Current(?: version)?\s*:\s*([^\n]+)\s*$', cover[0])
            first = re.findall(r'(?im)^\s*First(?: version)?\s*:\s*([^\n]+)\s*$', cover[0])
            if len(current) == len(first) == 1:
                latest, initial = explicit_day(current[0].strip()), explicit_day(first[0].strip())
                if latest and initial and latest >= initial:
                    dates.add(latest)
        from .public_document_requirements import federal_pdf_stamp
        if stamp := federal_pdf_stamp(body):
            dates.add(stamp[2])
        # A monthly report label followed by a separate full dateline in the
        # masthead. Dates in data tables and the survey month alone do not qualify.
        masthead_dates = re.findall(
            r'(?im)^[ \t]*[A-Z][a-z]{2,8} 20\d{2} survey results[ \t]+'
            r'([A-Z][a-z]{2,8} \d{1,2}, 20\d{2})[ \t]*$', body[:600])
        # Document issue metadata in the cover/header, distinct from dates
        # mentioned in findings, effective dates or the observation period.
        masthead_dates += re.findall(
            r'(?im)^[ \t]*Date:[ \t]*([A-Z][a-z]{2,8} \d{1,2}, 20\d{2})[ \t]*$', body[:1200])
        if re.search(r'(?m)^FROM:',body[:1000]) and re.search(r'(?m)^SUBJECT:',body[:1000]):
            masthead_dates += re.findall(
                r'(?m)^[ \t]*([A-Z][a-z]{2,8} \d{1,2}, 20\d{2})[ \t]*\n[ \t]*MEMORANDUM (?:FOR|TO)\b', body[:1000])
        # Dated correspondence: the sole full dateline precedes the recipient
        # address and salutation, before any letter prose. Do not scan the body
        # for an effective date or a quoted historical event.
        salutation = re.search(r'(?m)^[ \t]*Dear [^\n]{1,100}:[ \t]*$', body[:1000])
        if salutation:
            header = body[:salutation.start()]
            stamps = list(re.finditer(r'(?m)^[ \t]*([A-Z][a-z]{2,8} \d{1,2}, 20\d{2})[ \t]*$', header))
            if len(stamps) == 1 and stamps[0].start() < 500:
                address = [s.strip() for s in header[stamps[0].end():].splitlines() if s.strip()]
                if 2 <= len(address) <= 10 and any(re.search(r'\b\d{5}(?:-\d{4})?\b',s) for s in address):
                    masthead_dates.append(stamps[0][1])
    for value in re.findall(release_label, body) + _BLS_EMBARGO.findall(body[:1400]) + masthead_dates:
        parsed = explicit_day(value)
        if parsed:
            dates.add(parsed)
    dateline = (r'^(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),[ \t]+'
                r'|(?i:Published|Updated)(?: on)?[: ]+|[A-Z][A-Z .,]{1,40}, )'
                r'([A-Z][a-z]{2,8} \d{1,2}, \d{4})(?=[ \t]*$|[ \t]+[–—|]|[ \t]+/PRNewswire)')
    for match in re.finditer(dateline, body[:3200], re.MULTILINE | re.ASCII):
        parsed = explicit_day(match[1])
        if parsed:
            dates.add(parsed)
    return max(dates,default=None)


def publisher_markdown_day(text):
    """Explicit transcription masthead, not a search date or narrative date."""
    day = publisher_day(text)
    envelope, separator, body = text.partition('\n\n')
    # Exa's envelope is search metadata. Only the transcribed article can
    # supply its masthead; the service's Published field is never evidence.
    if separator and envelope.startswith('# ') and '\nURL:' in envelope:
        text = body
    lines = [s.strip() for s in text[:1200].splitlines() if s.strip()]
    # Image placeholders carry no prose and may sit between a release heading
    # and its dateline in a hosted transcription. Never skip arbitrary text.
    lines = [s for s in lines if s != 'Image' and not re.fullmatch(r'!\[[^\]]*\]\([^\n]+\)', s)]
    if len(lines) < 2:
        return day
    # Allow a transcription to repeat the document title before the visible
    # h1. Never take an unlabelled date from lower headings or article prose.
    parsed = None
    if lines[0].startswith('# '):
        parsed = explicit_day(lines[1])
    elif lines[1].startswith('# '):
        parsed = explicit_day(lines[0])
        if not parsed and len(lines) > 2 and lines[0].startswith(lines[1][2:]):
            parsed = explicit_day(lines[2])
    return max(day, parsed) if day and parsed else parsed or day


def public_government_host(host):
    return any(host.endswith(suffix) for suffix in (
        '.gov', '.gov.cn', '.gov.uk', '.go.jp', '.gc.ca', '.gov.au',
        '.gouv.fr', '.gov.sg', '.gov.in', '.go.kr', '.gov.tw', '.gov.hk', '.europa.eu',
    ))


def public_source_recovery_query(url):
    """A failed DOI publisher read should also locate lawful repository copies."""
    from urllib.parse import unquote
    path = unquote(urlsplit(url).path)
    match = re.search(r'(10\.\d{4,9}/\S+)', path)
    if match:
        return '"' + match[1] + '"'
    return 'site:' + (urlsplit(url).hostname or '') + ' ' + path.rstrip('/').split('/')[-1]


def publisher_html_day(html, index=False, *, url=None, identity_aliases=(), roles=None):
    from bs4 import BeautifulSoup
    from .official_publication_dates import chinese_government_publication_day
    soup = BeautifulSoup(html, 'html.parser')
    visible = soup.get_text('\n',strip=True)
    day = publisher_day(visible, index)
    if index:
        return day
    dates = [day] if day else []
    if official_day := chinese_government_publication_day(url, visible):
        dates.append(official_day)
    # Explicit document modification metadata (e.g. Plone), not the copyright
    # year or a date mentioned by the article. Preserve the newer-version gate.
    for stamp in soup.select('.contentModifiedDate'):
        parent = stamp.parent
        if parent and re.fullmatch(r'Last Modified\s+\d{4}-\d{2}-\d{2}', parent.get_text(' ',strip=True), re.I):
            try:
                dates.append(date.fromisoformat(stamp.get_text(strip=True)))
            except ValueError:
                pass
    # A release masthead may follow a nested heading rather than be its sibling.
    # Require a single h1, a short labelled metadata element and no prose between.
    main = soup.find('main')
    if main and len(main.find_all('h1')) == 1:
        h1 = main.find('h1')
        stamp = h1.find_next(['p', 'time'])
        if stamp and stamp in main.descendants:
            value = ' '.join(stamp.stripped_strings)
            # Publisher-labelled publication time before the article body.
            # Exclude listing cards, event dates and unrelated footer times;
            # the visible date must agree with the machine-readable date.
            publication = stamp.find_parent(class_=re.compile(r'^(?:published|publication-date|published-date)$', re.I))
            if (stamp.name == 'time' and publication and publication in main.descendants
                    and len(main.select('time[datetime]')) == 1
                    and len(publication.get_text(' ', strip=True)) < 180):
                try:
                    declared = date.fromisoformat(stamp.get('datetime', '')[:10])
                    printed = explicit_day(value)
                    if declared == printed:
                        dates.append(declared)
                except ValueError:
                    pass
            if len(value) < 180 and re.search(r'\bPress Release\b', value, re.I):
                match = re.fullmatch(r'([A-Za-z]+ \d{1,2}, \d{4})\s*\|[^|]{1,60}\|\s*Press Release', value, re.I)
                if match:
                    parsed = explicit_day(match[1])
                    if parsed:
                        dates.append(parsed)
    # Native structured extraction owns JSON-LD, microdata and Open Graph.
    # FIN checks page identity / date semantics; it does not duplicate syntax parsing.
    from .publication_metadata import extract_publication_metadata
    metadata = extract_publication_metadata(html, url=url, identity_aliases=identity_aliases)
    for role in {item.kind for item in metadata.evidence}:
        if len({item.day for item in metadata.evidence if item.kind == role}) > 1:
            raise ExternalSourceError('publisher_date_conflict')
    dates.extend(item.day for item in metadata.evidence)
    if roles is not None:
        roles.update({item.kind: item.day for item in metadata.evidence})
    # A press-release label and its dateline in the same masthead, not a
    # timestamp from navigation, related articles or a search snippet.
    for label in soup.find_all(string=re.compile(r'^\s*press release\s*$', re.I)):
        masthead = label.parent.parent
        if not masthead or len(masthead.get_text(' ',strip=True)) > 220:
            continue
        headings_nearby = soup.find_all('h1')
        if len(headings_nearby) != 1 or masthead.find_next('h1') is not headings_nearby[0]:
            continue
        stamp = masthead.find(['time','span','div'],class_=re.compile(r'date',re.I))
        if stamp:
            parsed = explicit_day(stamp.get_text(' ', strip=True))
            if parsed:
                dates.append(parsed)
    headings = soup.find_all('h1')
    if len(headings) == 1:
        heading = headings[0]
        label = heading.find_previous(string=lambda s:s and s.strip())
        after = heading.find_next_sibling()
        while after and not after.get_text(' ',strip=True):
            after = after.find_next_sibling()
        if label and label.strip().lower() in {'press release','news release'} and after and label.parent in heading.parent.descendants:
            parsed = explicit_day(after.get_text(' ',strip=True))
            if parsed:
                dates.append(parsed)
    return max(dates,default=None)


def publisher_canonical_url(html, url):
    """Follow a publisher-declared query-free locator, never strip query fields by guess."""
    from bs4 import BeautifulSoup
    parsed = urlsplit(url)
    if not parsed.query:
        return None
    soup = BeautifulSoup(html, 'html.parser')
    links = soup.select('head link[rel="canonical"][href]')
    targets = {urljoin(url, link['href']) for link in links}
    # Some publisher templates echo the display URL as canonical but declare
    # the clean identity in OG. This is navigation only: the caller must fetch
    # that address and observe a round trip before treating them as aliases.
    if targets == {url}:
        targets = {urljoin(url, node['content']) for node in soup.select('head meta[property="og:url"][content]')}
    if len(targets) != 1:
        return None
    target = targets.pop()
    other = urlsplit(target)
    if (other.scheme == parsed.scheme == 'https' and other.netloc == parsed.netloc
            and other.path == parsed.path and not other.query and not other.fragment):
        return target
    return None


def identical_publisher_article(first, second):
    """Corroborate conflicting display/canonical declarations with fetched bodies."""
    from bs4 import BeautifulSoup
    a, b = urlsplit(first.final_url), urlsplit(second.final_url)
    if (a.scheme, a.netloc, a.path) != (b.scheme, b.netloc, b.path):
        return False
    bodies = []
    for page in (first, second):
        soup = BeautifulSoup(page.html, 'html.parser')
        articles = soup.select('article')
        if len(articles) != 1 or not articles[0].select('h1,h2'):
            return False
        for node in articles[0].select('script,style'):
            node.decompose()
        bodies.append(articles[0].get_text(' ', strip=True))
    return len(bodies[0]) >= 120 and bodies[0] == bodies[1]


def corroborated_dateline(markdown, html):
    """Require a hosted dateline to occur between the same heading and lede on the original."""
    from bs4 import BeautifulSoup
    heading = re.search(r'(?m)^# (.+)\n+([^\n]+)\n+([^\n]{32,})', markdown)
    if not heading:
        return None
    day = explicit_day(heading[2].strip())
    if not day:
        return None
    soup = BeautifulSoup(html, 'html.parser')
    label = ' '.join(heading[1].split())
    headings = soup.find_all('h1')
    if len(headings) != 1 or ' '.join(headings[0].stripped_strings) != label:
        return None
    start = ' '.join(heading[3].split())[:48]
    original = ' '.join(' '.join(soup.stripped_strings).split())
    return day if f'{label} {heading[2].strip()} {start}' in original else None


class SearchReadOrigin:
    """Keep a bounded window of exact successful origin GETs within this tool session.
    Discovery and capture see the same response; capture still validates and issues its own receipt."""
    def __init__(self, fetcher, *, max_bytes=8_000_000, max_entries=16):
        self.fetcher = fetcher
        self.max_bytes, self.max_entries = max_bytes, max_entries
        self.pages, self.used = OrderedDict(), 0
        self.pending = {}

    async def fetch(self, url, *, timeout_seconds):
        if url in self.pages:
            self.pages.move_to_end(url)
            return self.pages[url][0]
        key = (url, timeout_seconds)
        if key not in self.pending:
            task = asyncio.create_task(self._load(url, timeout_seconds))
            self.pending[key] = task
            def clear(completed):
                self.pending.pop(key, None)
                if not completed.cancelled():
                    completed.exception()  # Retrieve even when all waiters cancelled.
            task.add_done_callback(clear)
        return await asyncio.shield(self.pending[key])

    async def _load(self, url, timeout_seconds):
        page = await self.fetcher.fetch(url, timeout_seconds=timeout_seconds)
        size = sum(len((v or '').encode()) for v in (page.html, page.extracted_text))
        if page.final_url == url and size and size <= self.max_bytes:
            previous = self.pages.pop(url, None)
            self.used += size - (previous[1] if previous else 0)
            self.pages[url] = (page, size)
            while self.used > self.max_bytes or len(self.pages) > self.max_entries:
                _, (_, evicted) = self.pages.popitem(last=False)
                self.used -= evicted
        return page


class DatedWebDiscovery:
    """Only admitted locators enter navigation, receipts and model input."""
    def __init__(self, discovery, fetcher, *, fallback_discovery=None, origin_fetcher=None, search_backup=None,
                 companies=None, legislation=None, scholarly=None, regional_discovery=None, guard=None,
                 news_copy_fetcher=None, exa_quota=None):
        self.discovery = discovery
        self.fetcher = fetcher
        self.fallback_discovery = fallback_discovery
        self.origin_fetcher = origin_fetcher
        self.news_copy_fetcher = news_copy_fetcher or origin_fetcher
        self.news_copy_catalog_fetcher = news_copy_fetcher
        self.companies = companies
        self.scholarly = scholarly
        self.regional_discovery = regional_discovery
        self.search_backup = search_backup
        self.exa_quota = exa_quota
        self.verified = {}
        self.guard = guard or PublicURLGuard()
        from .legislation_discovery import LegislationDiscovery
        self.legislation = legislation or LegislationDiscovery()

    def restore_catalog_dates(self, receipt, cutoff):
        from .government_sources import bill_version_dates
        for attempt in receipt.attempted_providers:
            for catalog in (attempt.model_dump().get('legislation_navigation') or []):
                self.verified.update(bill_version_dates(catalog,cutoff))

    async def search(self, request):
        from .official_reference_lookup import official_scope
        cutoff = request.run_scope.research_as_of.date()
        direct = is_url_query(request.query)
        from .public_document_requirements import PublicDocumentRefinement, public_document_requirement
        document_requirement = public_document_requirement(request.query) if not direct else None
        # For one unambiguous positive site filter, enforce it locally even
        # when a fallback engine ignores the search operator. Leave Boolean
        # and quoted expressions to the provider, not our own query parser.
        sites = re.findall(r'(?i)(?:^|\s)site:([a-z0-9.-]+(?:/[^\s"()|]*)?)(?=\s|$)', request.query)
        site_path = None
        if (len(sites) == 1 and not request.include_domains and not direct
                and not re.search(r'(?i)\bOR\b|[()|]', request.query)):
            scope = urlsplit('https://' + sites[0])
            request = request.model_copy(update={'include_domains':(scope.hostname.strip('.').lower(),)})
            site_path = scope.path.rstrip('/') or None
        if not direct and not request.include_domains and ap_original_required(request.query):
            request = request.model_copy(update={'include_domains': ('apnews.com',)})
        official_domains = (official_scope(request.query) if not direct and request.search_backend == 'auto'
                            and not request.include_domains else ())
        if official_domains:
            if document_requirement and document_requirement.kind == 'japanese_business_guidelines':
                official_domains = (*official_domains, 'public-comment.e-gov.go.jp')
            request = request.model_copy(update={'include_domains':official_domains})

        filing_source = None
        from .company_disclosures import main_filing_selector
        primary_selection = main_filing_selector(request)
        if request.issuer and (direct or request.search_backend != 'auto' or not self.companies):
            raise ExternalSourceError('explicit_sec_issuer_requires_automatic_disclosure_search')
        use_sec_issuer = not request.include_domains or _host_in_domains('www.sec.gov', request.include_domains)
        from .fund_filings import NPortSeriesSearch, nport_query
        nport_selection = nport_query(request.query) if (
            not direct and request.search_backend == 'auto' and not request.issuer
            and self.companies and self.origin_fetcher and use_sec_issuer) else None
        nport_source = (NPortSeriesSearch(self.companies,self.origin_fetcher,nport_selection)
                        if nport_selection else None)
        issuer = (await self.companies.lookup(request)
                  if not direct and request.search_backend == 'auto' and self.companies
                  and (not (nport_source or document_requirement) or request.issuer)
                  and (use_sec_issuer or request.issuer) else None)
        from .official_reference_lookup import japanese_annual_filing_scope, same_filing_issuer
        edinet_scope = japanese_annual_filing_scope(request.query, issuer)
        legislation_navigation = {}
        publisher_navigation = {}
        fetched_pages = {}
        ap_day = ap_edition_day(request.query) if not direct and not request.include_domains else None
        ap_archive = (ap_archive_query(request.query) if ap_day and request.search_backend == 'auto'
                      and self.news_copy_catalog_fetcher and self.origin_fetcher else None)
        ap_origins = {}
        ap_lookup_attempted = False
        ap_capture_pages = {}
        blocked_originals = {}
        blocked_sec_hosts = {}
        verification_failures = {}
        stages = ContextVar('web_candidate_stage_timing', default=None)

        async def fetch(fetcher, stage, url, *, timeout_seconds):
            started = perf_counter()
            try:
                return await fetcher.fetch(url, timeout_seconds=timeout_seconds)
            finally:
                stages.get()[stage] += round((perf_counter()-started)*1000)

        def parse(parser, *args, **kwargs):
            started = perf_counter()
            try:
                return parser(*args, **kwargs)
            finally:
                stages.get()['date_parse'] += round((perf_counter()-started)*1000)

        def failed(candidate, stage, exc):
            counts = verification_failures.setdefault(candidate.provider_id, Counter())
            counts[stage + ':' + getattr(exc, 'code', type(exc).__name__)] += 1
        async def verify(candidate, visited=()):
            url = candidate.canonical_url
            roles = {}
            if candidate.provider_id == 'the_week_wire_archive':
                try:
                    page = await fetch(self.origin_fetcher, 'origin_fetch', url, timeout_seconds=12)
                    checked = parse(verify_ap_archive_edition, page, url, ap_archive)
                except (ExternalSourceError, TimeoutError) as exc:
                    failed(candidate, 'original_read', exc)
                    return getattr(exc, 'code', 'origin_unavailable')
                if not checked:
                    return 'ap_archive_identity_or_body_unverified'
                title, copy = checked
                if copy.version_day > cutoff or request.start_published_date and copy.publication_day < request.start_published_date or request.end_published_date and copy.version_day > request.end_published_date:
                    return 'outside_publication_range'
                return candidate.model_copy(update={
                    'candidate_id': canonical_digest({'copy_hit':candidate.candidate_id,
                        'public_news_copy':copy.model_dump(mode='json')}),
                    'title': title, 'published_at': copy.version_day.isoformat(), 'snippet':'',
                    'public_news_copy': copy})
            if (ap_day and not ap_original_article(url)
                    and not _host_in_domains(candidate.source_domain, AP_REPRINT_HOSTS)):
                return 'outside_named_wire_sources'
            if url in blocked_originals:
                code, reason = blocked_originals[url]
                failed(candidate, 'original_access_block_retained', ExternalSourceError(code))
                return reason
            parsed = urlsplit(url)
            if request.include_domains and not _host_in_domains(parsed.hostname or '', request.include_domains):
                return 'outside_requested_domains'
            if site_path and not (parsed.path == site_path or parsed.path.startswith(site_path+'/')):
                return 'outside_requested_path'
            if document_number := edinet_document_number(url):
                if self.origin_fetcher is None:
                    return 'edinet_filing_unverified'
                try:
                    page = await fetch(self.origin_fetcher, 'origin_fetch', url, timeout_seconds=50)
                    window = page.pdf_window
                    filing = window.edinet_filing if window else None
                    if (page.final_url != url or page.extraction_method != 'pdfium_edinet_public_pdf'
                            or not filing or filing.document_number != document_number):
                        raise ExternalSourceError('edinet_filing_cover_unverified')
                except (ExternalSourceError, TimeoutError) as exc:
                    failed(candidate, 'edinet_original_filing', exc)
                    return 'edinet_filing_unverified'
                day = filing.filing_date
                if candidate.provider_id.startswith('edinet_public_') and (
                        not edinet_scope or not same_filing_issuer(filing.issuer_english_name, edinet_scope[0])
                        or filing.report_period_end.year != edinet_scope[1]
                        or filing.filing_type != 'annual_securities_report'):
                    return 'edinet_requested_issuer_period_mismatch'
                if day > cutoff:
                    return 'after_cutoff'
                if ((request.start_published_date and day < request.start_published_date)
                        or (request.end_published_date and day > request.end_published_date)):
                    return 'outside_publication_range'
                form = '有価証券報告書' if filing.filing_type == 'annual_securities_report' else '訂正有価証券報告書'
                title = f'{filing.issuer_name} {form} ({filing.report_period_end.isoformat()})'
                return candidate.model_copy(update={'published_at': day.isoformat(), 'snippet': '',
                    'title': title, 'original_pdf_sha256': window.original_sha256})
            if (parsed.hostname in {'sec.gov','www.sec.gov'} and parsed.path.startswith('/Archives/edgar/data/')
                    and candidate.provider_id != 'direct_public_url'):
                # The trusted SEC connector fetches the archive during discovery.
                # Admit its result only under the same public-address policy as readback,
                # regardless of whether a secondary search found the URL.
                code = blocked_sec_hosts.get(parsed.hostname)
                if not code:
                    try:
                        await asyncio.to_thread(self.guard.validate, url)
                    except ExternalSourceError as exc:
                        code = exc.code
                        if code == 'capture_resolved_address_forbidden':
                            blocked_sec_hosts[parsed.hostname] = code
                if code:
                    failed(candidate, 'original_read', ExternalSourceError(code))
                    return code
            if self.scholarly:
                try:
                    scholarly = await self.scholarly.resolve(candidate, cutoff)
                    if scholarly is not None:
                        return scholarly
                except (ExternalSourceError, TimeoutError) as exc:
                    failed(candidate, 'scholarly_api', exc)
                    return 'scholarly_metadata_unavailable'
            if filtered_publication_catalog(url):
                return 'publisher_directory_not_dated_document'
            if url in visited or len(visited) >= 6:
                return 'publisher_navigation_cycle'
            visited = (*visited, url)
            navigation = await self.legislation.resolve(url, cutoff)
            if navigation is not None:
                if isinstance(navigation, dict):
                    legislation_navigation[url] = navigation
                    return 'official_api_navigation_available'
                return navigation
            if candidate.provider_id == 'deepseek_search':
                # An index title can change after the cutoff even for an old URL.
                candidate = candidate.model_copy(update={'title':url})
            if nport_source and candidate.provider_id == nport_source.provider_id:
                # The EDGAR index was read and matched against both the series
                # registry and the dated submissions row by the native provider.
                record = nport_source.records.get(url)
                return (candidate.model_copy(update={'published_at':record['filing_date'],'snippet':''})
                        if record else 'sec_nport_index_identity_unverified')
            if candidate.provider_id == 'sec_edgar_filings':
                # SEC submissions binds this accession to its public filing day;
                # the index binds exhibits to the exact accession directory.
                day = filing_source.dates[url]
                if day > cutoff:
                    return 'after_cutoff'
                try:
                    page = await self.origin_fetcher.fetch(url, timeout_seconds=12)
                except (ExternalSourceError, TimeoutError) as exc:
                    failed(candidate, 'original_read', exc)
                    code = getattr(exc, 'code', 'sec_origin_unavailable')
                    if public_address_failure(code) or code in {'sec_http_429','capture_http_status_429'}:
                        blocked_originals[url] = code, code
                    return code
                if page.final_url != url or not (page.extracted_text or page.html).strip():
                    return 'sec_original_unavailable'
                if (page.html and not primary_selection and ('EX-99' in candidate.title
                        or (not issuer.roots and any(f in candidate.title for f in ('10-K', '20-F', '40-F'))))):
                    self.companies.learn_websites(issuer,page.html,url)
                return candidate.model_copy(update={'published_at':day.isoformat(),'snippet':''})
            index = filing_index(url)
            from .government_publications import (
                bill_package, eu_official_journal_id, federal_register_number, govuk_publication_day,
                resolve_bill, resolve_eu_official_journal, resolve_federal_register,
            )
            if eu_official_journal_id(url) and self.origin_fetcher:
                try:
                    archive = await resolve_eu_official_journal(candidate, self.origin_fetcher, self.guard,
                        cutoff, admitted_domains=request.include_domains)
                    if archive is not None:
                        if not isinstance(archive,str):
                            publication = date.fromisoformat(archive.published_at)
                            if ((request.start_published_date and publication < request.start_published_date)
                                    or (request.end_published_date and publication > request.end_published_date)):
                                return 'outside_publication_range'
                        return archive
                except ExternalSourceError as exc:
                    failed(candidate, 'cellar_official_archive', exc)
            if federal_register_number(url) and self.origin_fetcher:
                try:
                    return await resolve_federal_register(candidate, self.origin_fetcher, cutoff,
                        admitted_domains=request.include_domains,
                        start_published_date=request.start_published_date,
                        end_published_date=request.end_published_date)
                except ExternalSourceError as exc:
                    failed(candidate, 'federal_register_official_archive', exc)
                    # A metadata or archive outage leaves the ordinary publisher route available.
            if bill_package(url) and self.origin_fetcher:
                try:
                    resolved, day = await resolve_bill(candidate, self.origin_fetcher)
                    return resolved if day <= cutoff else 'after_cutoff'
                except ExternalSourceError as exc:
                    return exc.code
            from .public_posts import post_locator
            if post_locator(url) and self.origin_fetcher:
                # The embed response binds the exact post ID, author and version.
                # Do not replace unavailable/late original text with hosted snippets.
                try:
                    page = await self.origin_fetcher.fetch(url, timeout_seconds=15)
                    if page.extraction_method != 'x_public_embed':
                        return 'x_original_not_verified'
                    # The body may discuss future dates; only adapter metadata
                    # identifies the publication/edit version of this exact post.
                    day = publisher_html_day(page.html.partition('</head>')[0] + '</head></html>', url=url)
                    if not day:
                        return 'date_unverified'
                    if day > cutoff:
                        return 'after_cutoff'
                    return candidate.model_copy(update={'published_at': day.isoformat(), 'snippet':'',
                                                       'title': url})
                except ExternalSourceError as exc:
                    return exc.code
            locator = index or url
            origin_failure = None
            origin_read = False
            try:
                if candidate.published_at:
                    try:
                        if date.fromisoformat(candidate.published_at[:10]) > cutoff:
                            return 'after_cutoff'
                    except ValueError:
                        pass  # Use the publisher lookup for an unusable provider date.
                if locator not in self.verified:
                    day = None
                    if self.origin_fetcher:
                        try:
                            # Large official tables can exceed a short search deadline.
                            # Give the original a bounded read before paying for hosted fetch.
                            original_timeout = 50 if urlsplit(locator).path.lower().endswith('.pdf') else 30
                            page = fetched_pages.pop(locator, None)
                            if page is None:
                                page = await fetch(self.origin_fetcher, 'origin_fetch', locator,
                                                   timeout_seconds=original_timeout)
                            if getattr(page,'origin_failure_code',None):
                                # A successful hosted transcription does not erase
                                # why direct origin access failed, especially when
                                # the transcription omits the publication date.
                                failed(candidate,'direct_original_read',ExternalSourceError(page.origin_failure_code))
                            if (ap_day and page.final_url == locator and
                                    _host_in_domains(candidate.source_domain, AP_REPRINT_HOSTS)):
                                ap_capture_pages[locator] = page
                            if page.final_url == locator:
                                canonical = publisher_canonical_url(page.html, locator) if page.html and not index else None
                                # Some publishers redirect their canonical URL to a
                                # parameterized rendering URL, whose HTML declares
                                # the original canonical identity. That observed
                                # round trip is not another document-navigation step.
                                canonical_round_trip = bool(canonical and len(visited) >= 2
                                                            and visited[-2] == canonical)
                                if canonical and not canonical_round_trip and canonical not in visited:
                                    declared_page = await fetch(self.origin_fetcher, 'origin_fetch', canonical,
                                                                timeout_seconds=30)
                                    fetched_pages[canonical] = declared_page
                                    canonical_round_trip = (declared_page.final_url == locator or
                                        identical_publisher_article(page, declared_page))
                                if canonical and not canonical_round_trip:
                                    # Fetch and date the declared page independently. Keep a
                                    # distinct candidate identity for its actual citation URL.
                                    return await verify(candidate.model_copy(update={
                                        'canonical_url':canonical,
                                        'candidate_id':canonical_digest({'original_candidate':candidate.candidate_id,
                                            'publisher_canonical_url':canonical})}), visited)
                                origin_read = True
                                if candidate.provider_id == 'deepseek_search' and not index and page.html:
                                    from bs4 import BeautifulSoup
                                    title = BeautifulSoup(page.html, 'html.parser').find('h1')
                                    if title and title.get_text(strip=True):
                                        candidate = candidate.model_copy(update={'title':title.get_text(' ',strip=True)[:512]})
                                from .spreadsheet_sources import XLSX_TYPE, spreadsheet_publication_day
                                day = (spreadsheet_publication_day(page.extracted_text) if page.content_type == XLSX_TYPE else
                                       parse(publisher_markdown_day, page.extracted_text) if getattr(page,'extraction_method',None)=='deepseek_hosted_publication' else
                                       parse(publisher_html_day, page.html, bool(index), url=locator, roles=roles,
                                           identity_aliases=(canonical,) if canonical_round_trip else ()) if page.html else
                                       parse(publisher_day, page.extracted_text, bool(index), pdf=getattr(page, 'content_type', None) == 'application/pdf') if getattr(page, 'extracted_text', None)
                                       else parse(publisher_html_day, page.html, bool(index), url=locator))
                                if document_requirement:
                                    if page.content_type != 'application/pdf' or not page.extracted_text or not page.pdf_window:
                                        return 'requested_pdf_not_found'
                                    day = parse(document_requirement.document_day, locator, page.extracted_text)
                                    if not day:
                                        return 'requested_document_identity_or_day_mismatch'
                                    candidate = candidate.model_copy(update={'original_pdf_sha256':page.pdf_window.original_sha256})
                                if page.content_type == 'application/pdf' and page.extracted_text:
                                    from .company_disclosures import cninfo_announcement_id, cninfo_publication_for_pdf
                                    if cninfo_announcement_id(locator):
                                        try:
                                            day, title = await cninfo_publication_for_pdf(locator, self.guard)
                                            candidate = candidate.model_copy(update={'title':title[:512]})
                                        except ExternalSourceError as exc:
                                            failed(candidate, 'cninfo_announcement_metadata', exc)
                                            return 'date_unverified'
                                if not day and page.content_type == 'application/pdf' and page.extracted_text:
                                    from .official_reference_lookup import sse_treasury_listing, treasury_result_day
                                    listing = parse(sse_treasury_listing, locator, page.extracted_text)
                                    day = listing[0] if listing else parse(treasury_result_day, locator, page.extracted_text)
                                if not day and page.content_type == 'application/pdf' and page.extracted_text:
                                    from .official_publication_dates import (
                                        bls_archive_pdf_publication_day, chinese_government_publication_day,
                                    )
                                    day = parse(bls_archive_pdf_publication_day, locator, page.extracted_text)
                                    if day and page.pdf_window:
                                        candidate = candidate.model_copy(update={'original_pdf_sha256':page.pdf_window.original_sha256})
                                    if day is None:
                                        day = parse(chinese_government_publication_day, locator, page.extracted_text, gazette=True)
                                    from .official_publication_dates import government_attachment_release, verified_government_attachment
                                    parent = government_attachment_release(locator)
                                    if day is None and parent:
                                        try:
                                            release = await fetch(self.origin_fetcher, 'official_attachment_release',
                                                                  parent, timeout_seconds=10)
                                            binding = (parse(verified_government_attachment, parent, release.html, locator)
                                                       if release.final_url == parent and release.html else None)
                                        except (ExternalSourceError, TimeoutError) as exc:
                                            failed(candidate, 'official_attachment_release', exc)
                                            binding = None
                                        if binding:
                                            day, title = binding
                                            candidate = candidate.model_copy(update={
                                                'title':title[:512], 'attachment_release_url':parent,
                                                'original_pdf_sha256':page.pdf_window.original_sha256 if page.pdf_window else None})
                                if not day and page.html and not index:
                                    try:
                                        dates = await govuk_publication_day(locator, self.origin_fetcher)
                                        if dates is not None:
                                            day = max(dates)
                                    except ExternalSourceError as exc:
                                        failed(candidate, 'govuk_content_metadata', exc)
                                if day and day <= cutoff and page.html and not index and not direct:
                                    from .official_publication_dates import government_budget_attachment
                                    attachment = government_budget_attachment(locator, page.html, request.query)
                                    if attachment:
                                        target, title = attachment
                                        try:
                                            pdf = await fetch(self.origin_fetcher, 'official_attachment', target, timeout_seconds=35)
                                            if (pdf.final_url == target and pdf.content_type == 'application/pdf'
                                                    and pdf.pdf_window and pdf.extracted_text):
                                                candidate = candidate.model_copy(update={
                                                    'canonical_url':target, 'title':title[:512],
                                                    'attachment_release_url':locator,
                                                    'original_pdf_sha256':pdf.pdf_window.original_sha256,
                                                    'candidate_id':canonical_digest({'candidate':candidate.candidate_id,
                                                        'release':locator,'attachment':target})})
                                                locator = target
                                        except (ExternalSourceError, TimeoutError) as exc:
                                            failed(candidate, 'official_attachment', exc)
                                if not day:
                                    from .public_origin import observed_navigation
                                    navigation = observed_navigation(page.html, page.final_url) if page.html else []
                                    # Preserve observed links through real redirects. The
                                    # receipt is indexed by the original search candidate.
                                    for observed in (*visited, url):
                                        publisher_navigation[observed] = navigation
                                    from .government_sources import dated_bill_catalog, bill_version_dates
                                    catalog = dated_bill_catalog(locator,page.extracted_text or page.html or '',cutoff)
                                    if catalog:
                                        legislation_navigation[url] = catalog
                                        self.verified.update(bill_version_dates(catalog,cutoff))
                                        return 'official_document_catalog_available'
                                if (not day and self.search_backup and candidate.provider_rank == 1
                                        and candidate.provider_id == 'deepseek_search' and page.html and not index):
                                    try:
                                        markdown = await self.search_backup.primary.fetch_markdown(locator)
                                        day = corroborated_dateline(markdown, page.html)
                                    except ExternalSourceError as exc:
                                        failed(candidate, 'deepseek_fetch', exc)
                            else:
                                # The guarded HTTP reader followed a real redirect. Date
                                # the resulting original under its own identity; retain
                                # explicit site scope instead of treating all redirects
                                # as unresolvable publication dates.
                                host = urlsplit(page.final_url).hostname or ''
                                if request.include_domains and not _host_in_domains(host, request.include_domains):
                                    return 'redirect_outside_requested_domains'
                                return await verify(candidate.model_copy(update={
                                    'canonical_url':page.final_url, 'source_domain':host,
                                    'candidate_id':canonical_digest({'original_candidate':candidate.candidate_id,
                                        'publisher_redirect_url':page.final_url})}), visited)
                        except (ExternalSourceError, TimeoutError) as exc:
                            failed(candidate, 'original_read', exc)
                            code = getattr(exc,'code','')
                            if code == 'capture_browser_verification_required':
                                blocked_originals[url] = code, 'origin_access_challenge'
                                return 'origin_access_challenge'
                            if public_address_failure(code) or code in {'sec_http_429','capture_http_status_429'}:
                                reason = code if public_address_failure(code) else 'origin_429'
                                blocked_originals[url] = code, reason
                                return reason
                            status = re.fullmatch(r'(?:capture_http_status_|sec_http_)(\d{3})', code.split(';', 1)[0])
                            if status and status[1] in {'401', '402'}:
                                reason = f'origin_{status[1]}'
                                blocked_originals[url] = code, reason
                                return reason
                            origin_failure = ('origin_access_challenge' if 'capture_access_challenge' in getattr(exc, 'code', '')
                                              else 'origin_render_failed' if ';browser:' in getattr(exc, 'code', '')
                                              else f'origin_{status[1]}' if status else 'origin_unavailable')
                            if origin_failure == 'origin_403':
                                copy = await dol_archive_copy(candidate, self.origin_fetcher, request.include_domains)
                                if copy:
                                    candidate, day = copy
                                    locator = candidate.canonical_url
                    if day is None and self.origin_fetcher:
                        publication = await census_publication_page(candidate, self.origin_fetcher, request.include_domains)
                        if publication:
                            candidate, day = publication
                            locator = candidate.canonical_url
                    public_agency = public_government_host(urlsplit(locator).hostname or '')
                    if day is None and (self.fetcher is None or (direct and not public_agency)
                                        or (self.exa_quota and self.exa_quota.limited)):
                        return origin_failure or 'date_unverified'
                    if day is None:
                        page = await fetch(self.fetcher, 'hosted_fetch', locator, timeout_seconds=15)
                        if page.final_url != locator:
                            return 'redirect'
                        if public_agency and not index:
                            day = parse(publisher_markdown_day, page.extracted_text or '')
                        else:
                            day = parse(publisher_day, page.extracted_text or '',bool(index))
                    if day:
                        self.verified[locator] = day
                day = self.verified.get(locator)
            except (ExternalSourceError, ValueError, TimeoutError) as exc:
                failed(candidate, 'date_verification', exc)
                if isinstance(exc, ExternalSourceError) and exc.code == 'publisher_date_conflict':
                    blocked_originals[url] = exc.code, exc.code
                    return exc.code
                return origin_failure or ('date_unverified' if origin_read else 'date_lookup_unavailable')
            if not day:
                return origin_failure or 'date_unverified'
            if day > cutoff:
                return 'after_cutoff'
            # Retain the latest version for cutoff enforcement. A publisher's
            # separate first-published day may qualify an article for discovery,
            # never a later version for an earlier research cutoff.
            first = roles.get('published')
            if not (first and first < day and roles.get('modified') == day
                    and candidate.canonical_url == url and not candidate.attachment_release_url
                    and not document_requirement):
                first = None
            match_day = first or day
            if ((request.start_published_date and match_day < request.start_published_date)
                    or (request.end_published_date and match_day > request.end_published_date)):
                return 'outside_publication_window'
            # The provider's search snippet may draw on other, newer content.
            return candidate.model_copy(update={'published_at':day.isoformat(),'snippet':'',
                                                'publisher_first_day':first})

        async def measure(candidate):
            timing = Counter()
            token = stages.set(timing)
            began = perf_counter()
            try:
                outcome = await verify(candidate)
                return outcome, {'rank':candidate.provider_rank,
                    'verification':round((perf_counter()-began)*1000),
                    'url':candidate.canonical_url,
                    'disposition':outcome if isinstance(outcome,str) else 'admitted',
                    **({'selected_url':outcome.canonical_url} if not isinstance(outcome,str)
                       and outcome.canonical_url != candidate.canonical_url else {}), **dict(timing)}
            finally:
                stages.reset(token)

        async def measure_exact(candidates):
            """Return the first original that proves this exact document identity."""
            async def indexed(index, candidate):
                return index, await measure(candidate)

            tasks = [asyncio.create_task(indexed(i,c)) for i,c in enumerate(candidates)]
            results = [None] * len(tasks)
            try:
                for completed in asyncio.as_completed(tasks):
                    index, result = await completed
                    results[index] = result
                    if not isinstance(result[0], str):
                        break
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
            disposition = 'verification_stopped_after_exact_match'
            return [result or (disposition,{'rank':candidate.provider_rank,
                    'url':candidate.canonical_url,'disposition':disposition})
                    for candidate,result in zip(candidates,results)]

        named_wire = dated_wire_query(request.query) if not direct else None

        async def recover_news_copy(publisher_url, original_receipt):
            slug, locator_day = original_wire_reference(publisher_url) if publisher_url else (None, named_wire[0])
            # Engine date filters can omit the entire final day. Use the day
            # as a discovery hint and enforce the requested bounds on the page.
            copy_request = request.model_copy(update={
                'query': f'Reuters {slug.replace("-", " ")} {locator_day.isoformat()}' if slug else request.query,
                'include_domains': REUTERS_REPRINT_HOSTS, 'start_published_date': None,
                'end_published_date': None, 'max_results': 6})
            primary_limited = (self.exa_quota and self.exa_quota.limited) or any(
                a.failure_code in {'exa_mcp_rate_limited', 'exa_skipped_after_task_limit'}
                for a in original_receipt.attempted_providers)
            independent = self.regional_discovery or self.fallback_discovery
            if primary_limited and independent:
                sites = ' OR '.join(f'site:{host}' for host in REUTERS_REPRINT_HOSTS)
                copy_request = copy_request.model_copy(update={'query': f'{copy_request.query} ({sites})'})
                copy_receipt = await independent.search(copy_request)
            else:
                copy_receipt = await self.discovery.search(copy_request)
            verification_started = perf_counter()
            outcomes = Counter()
            selected = None
            candidates = (sorted(copy_receipt.candidates, key=lambda hit: not story_locator_matches(slug, hit.canonical_url))
                          if slug else copy_receipt.candidates)
            for hit in candidates[:4]:
                try:
                    page = await self.news_copy_fetcher.fetch(hit.canonical_url, timeout_seconds=8)
                    checked = (verify_public_news_copy(page, hit.canonical_url, publisher_url) if publisher_url
                               else verify_attributed_wire_edition(page, hit.canonical_url, *named_wire))
                except (ExternalSourceError, TimeoutError, ValueError) as exc:
                    outcomes[getattr(exc, 'code', type(exc).__name__)] += 1
                    if isinstance(exc, ExternalSourceError) and exc.code in WEB_DISPATCH_RECONCILIATION_CODES:
                        break
                    continue
                if checked is None:
                    outcomes['copy_identity_unverified'] += 1
                    continue
                title, copy = checked
                if (copy.version_day > cutoff
                        or request.start_published_date and copy.publication_day < request.start_published_date
                        or request.end_published_date and copy.version_day > request.end_published_date):
                    outcomes['copy_outside_publication_range'] += 1
                    continue
                outcomes['copy_verified'] += 1
                selected = hit.model_copy(update={
                    'candidate_id': canonical_digest({'copy_hit': hit.candidate_id,
                        'original_query': original_receipt.query_digest,
                        'public_news_copy': copy.model_dump(mode='json')}),
                    'query_digest': original_receipt.query_digest,
                    'title': title, 'snippet': '', 'published_at': copy.version_day.isoformat(),
                    'public_news_copy': copy})
                break
            verification_ms = round((perf_counter() - verification_started)*1000)
            copy_attempts = [attempt.model_copy(update={'public_copy_for': publisher_url or 'Reuters',
                'date_filter_counts': dict(outcomes),
                'timing_ms': {**attempt.timing_ms, 'verification_wall': verification_ms}})
                for attempt in copy_receipt.attempted_providers]
            return selected, copy_attempts

        async def recover_by_ap_id(original, original_receipt):
            from .company_disclosures import WebsiteSearch

            engine = self.fallback_discovery or self.regional_discovery
            if not engine or not self.origin_fetcher:
                return None, ()
            identity = ap_original_article(original.canonical_url)
            copy_request = request.model_copy(update={
                'query': f'Associated Press "{identity}"',
                'include_domains': ('audacy.com',), 'max_results': 3,
                'start_published_date': None, 'end_published_date': None})
            scoped = ExternalSourceDiscovery(primary=WebsiteSearch(engine.primary, ('audacy.com',), official=True))
            copy_receipt = await scoped.search(copy_request)
            copy_attempts = [attempt.model_copy(update={'public_copy_for': original.canonical_url})
                             for attempt in copy_receipt.attempted_providers]
            for hit in copy_receipt.candidates:
                if not urlsplit(hit.canonical_url).path.rstrip('/').endswith('-' + identity):
                    continue
                try:
                    page = await self.origin_fetcher.fetch(hit.canonical_url, timeout_seconds=12)
                except (ExternalSourceError, TimeoutError) as exc:
                    if copy_attempts:
                        copy_attempts[-1] = copy_attempts[-1].model_copy(update={
                            'verification_failures': {'public_copy:' + getattr(exc, 'code', type(exc).__name__): 1}})
                    continue
                checked = verify_ap_news_copy(page, original, ap_day) if page.final_url == hit.canonical_url else None
                if not checked:
                    continue
                title, copy = checked
                if (copy.version_day > cutoff
                        or request.start_published_date and copy.publication_day < request.start_published_date
                        or request.end_published_date and copy.version_day > request.end_published_date):
                    continue
                if copy_attempts:
                    copy_attempts[-1] = copy_attempts[-1].model_copy(update={'date_filter_counts': {'ap_id_copy_verified': 1}})
                return hit.model_copy(update={
                    'candidate_id': canonical_digest({'copy_hit':hit.candidate_id,
                        'original_query':original_receipt.query_digest, 'public_news_copy':copy.model_dump(mode='json')}),
                    'query_digest': original_receipt.query_digest,
                    'title': title, 'snippet': '', 'published_at': copy.version_day.isoformat(), 'public_news_copy': copy}), copy_attempts
            return None, copy_attempts

        attempts = []
        copy_search_attempted = False
        providers = (ExternalSourceDiscovery(primary=PublicLocator(self.guard)),) if direct else (self.discovery, self.search_backup, self.regional_discovery, self.fallback_discovery)
        if not direct and request.search_backend != 'auto':
            from .regional_search import SearxNGProvider
            providers = (self.regional_discovery or ExternalSourceDiscovery(primary=SearxNGProvider()),)
        if not direct and request.include_domains and (official_domains or not sites):
            from .company_disclosures import WebsiteSearch
            providers = tuple(ExternalSourceDiscovery(primary=WebsiteSearch(
                provider.primary, request.include_domains, official=True))
                for provider in providers if provider is not None)
        if not direct and request.search_backend == 'auto' and not site_path and self.origin_fetcher:
            from .government_publications import FederalRegisterReference, federal_register_query_url
            reference = federal_register_query_url(request.query, request.include_domains)
            if reference:
                providers = (ExternalSourceDiscovery(primary=FederalRegisterReference(reference)), *providers)
        if not direct and request.search_backend == 'auto' and self.origin_fetcher:
            from .publisher_catalogs import CatalogSearch, PublisherCatalog
            catalog = PublisherCatalog.match(request)
            if catalog:
                providers = (ExternalSourceDiscovery(primary=CatalogSearch(catalog, self.origin_fetcher)), *providers)
        if not direct and request.search_backend == 'auto' and not request.include_domains and self.origin_fetcher:
            from .company_disclosures import WebsiteSearch
            from .official_reference_lookup import OfficialReferenceLookup, SseSovereignBondLookup, sse_bond_code
            if OfficialReferenceLookup.applicable(request):
                providers = (ExternalSourceDiscovery(primary=OfficialReferenceLookup(self.guard)), *providers)
            if sse_bond_code(request.query):
                engine = (self.regional_discovery or self.discovery).primary
                lookup = SseSovereignBondLookup(engine, self.origin_fetcher)
                providers = (ExternalSourceDiscovery(primary=lookup), *providers)
        sites = ()
        saved_filings = []
        web_requested = False
        if issuer:
            from .company_disclosures import FilingSearch, WebsiteSearch, _WEB
            web_requested = bool(_WEB.search(request.query))
            domains = issuer.domains
            if request.include_domains:
                domains = tuple(h for h in request.include_domains if _host_in_domains(h, issuer.domains))
            sites = tuple(ExternalSourceDiscovery(primary=WebsiteSearch(p.primary,domains))
                          for p in providers if p is not None and domains)
            filings = ()
            if not request.include_domains or _host_in_domains('www.sec.gov',request.include_domains):
                filing_source = FilingSearch(issuer,self.companies,main_selection=primary_selection)
                filings = (ExternalSourceDiscovery(primary=filing_source),)
            if request.issuer:
                # A verified issuer's site or accession records are eligible.
                providers = (*sites, *filings) if web_requested else (*filings, *sites)
                if not providers:
                    raise ExternalSourceError('explicit_sec_issuer_has_no_compatible_source_route')
            elif web_requested:
                # A website request must reach a web search even when EDGAR has a filing.
                providers = ((*sites, *filings, *providers) if sites else (*providers, *filings))
            else:
                providers = (*filings, *sites, *providers)
        if ap_archive:
            from .publisher_catalogs import TheWeekWireSearch
            archive = TheWeekWireSearch(self.news_copy_catalog_fetcher, ap_archive)
            providers = (ExternalSourceDiscovery(primary=archive), *providers)
        if edinet_scope and not request.include_domains and self.origin_fetcher:
            scoped = WebsiteSearch(self.discovery.primary, ('disclosure2dl.edinet-fsa.go.jp',))
            scoped.provider_id = 'edinet_public_' + self.discovery.primary.provider_id
            providers = (ExternalSourceDiscovery(primary=scoped), *providers)
        if document_requirement and request.search_backend == 'auto':
            search_engine = self.regional_discovery or self.discovery
            if search_engine:
                providers = (ExternalSourceDiscovery(primary=PublicDocumentRefinement(
                    search_engine.primary, document_requirement)), *providers)
        if nport_source:
            providers = (ExternalSourceDiscovery(primary=nport_source), *providers)
        for provider in providers:
            if saved_filings and provider not in sites and not web_requested:
                admitted = saved_filings
                break
            if provider is None:
                continue
            verification_failures.clear()
            receipt = await provider.search(request)
            verification_started = perf_counter()
            if isinstance(provider.primary,PublicDocumentRefinement):
                measured = await measure_exact(receipt.candidates)
            else:
                measured = await asyncio.gather(*(measure(c) for c in receipt.candidates))
            verification_ms = round((perf_counter()-verification_started)*1000)
            checked = [value for value, _ in measured]
            admitted = [row for row in checked if not isinstance(row, str)]
            admitted = list({row.canonical_url: row for row in admitted}.values())
            for attempt in receipt.attempted_providers:
                counts = Counter(result if isinstance(result,str) else 'admitted'
                                 for candidate,result in zip(receipt.candidates,checked)
                                 if candidate.provider_id == attempt.provider_id)
                update = {'timing_ms':{**attempt.timing_ms, 'verification_wall':verification_ms},
                          'candidate_timings':[timing for candidate, (_, timing) in zip(receipt.candidates, measured)
                                               if candidate.provider_id == attempt.provider_id]}
                if counts:
                    update['date_filter_counts'] = dict(counts)
                unresolved = [{'url':c.canonical_url, 'reason':out,
                    'writer_citable':False, 'content_withheld':True,
                    **({'observed_navigation':publisher_navigation[c.canonical_url]}
                       if publisher_navigation.get(c.canonical_url) else {}),
                    'publisher_search':{'tool':'read_public_source','arguments':{
                        'operation':'search','query':request.query
                            if not direct else public_source_recovery_query(c.canonical_url)}}}
                    for c,out in zip(receipt.candidates,checked)
                    if c.provider_id == attempt.provider_id and isinstance(out, str) and (public_address_failure(out) or out in (
                        'date_unverified','date_lookup_unavailable','publisher_date_conflict',
                        'origin_401','origin_402','origin_403','origin_404','origin_unavailable',
                        'origin_access_challenge','origin_render_failed','scholarly_metadata_unavailable',
                        'redirect_outside_requested_domains','publisher_navigation_cycle','publisher_directory_not_dated_document'))]
                for original in unresolved:
                    failure = blocked_originals.get(original['url'])
                    if failure and failure[0] == 'capture_browser_verification_required':
                        original.pop('publisher_search', None)
                if unresolved:
                    update['unresolved_originals'] = unresolved
                if verification_failures.get(attempt.provider_id):
                    update['verification_failures'] = dict(verification_failures[attempt.provider_id])
                navigation = [legislation_navigation[c.canonical_url] for c in receipt.candidates
                              if c.provider_id == attempt.provider_id and c.canonical_url in legislation_navigation]
                if navigation:
                    update['legislation_navigation'] = navigation
                if issuer:
                    update['issuer_navigation'] = {
                        'ticker':issuer.ticker, 'websites':list(issuer.roots),
                        **({'cik': str(issuer.data['cik']).zfill(10)} if issuer.data.get('cik') else {}),
                        'website_role':'navigation_only', 'website_provenance':dict(issuer.evidence), 'official_website_query':(request.query if _WEB.search(request.query) else request.query+' official website'),
                        'filing_attempts':(filing_source.failures if attempt.provider_id == 'sec_edgar_filings' else []),
                    }
                    # A strict issuer-site query stays strict. Expose a usable
                    # alternative query rather than silently ignoring its domain.
                    if request.include_domains and not _host_in_domains('www.sec.gov', request.include_domains):
                        update['issuer_navigation']['regulatory_readback'] = {
                            'tool':'read_public_source',
                            'arguments':{'operation':'search', 'query':issuer.ticker + ' ' + re.sub(r'(?i)(?:^|\s)site:[a-z0-9.-]+', '', request.query).strip()},
                            'meaning':'Separate company-disclosure search including SEC forms and exhibits; original website failure remains recorded.'}
                    if attempt.provider_id == 'sec_edgar_filings':
                        update['issuer_navigation']['filing_documents'] = filing_source.documents
                        update['issuer_navigation']['filing_indexes'] = filing_source.indexes
                        update['issuer_navigation']['filing_attempts'] = [
                            *filing_source.failures, *({'url':c.canonical_url,'stage':'filing_body','reason':out}
                            for c,out in zip(receipt.candidates,checked) if isinstance(out,str) and out != 'after_cutoff')]
                if nport_source and attempt.provider_id == nport_source.provider_id:
                    update['issuer_navigation'] = nport_source.navigation()
                attempts.append(attempt.model_copy(update=update) if update else attempt)
            if any(a.failure_code in WEB_DISPATCH_RECONCILIATION_CODES for a in receipt.attempted_providers) or any(
                    k.split(':', 1)[-1] in WEB_DISPATCH_RECONCILIATION_CODES
                    for failures in verification_failures.values() for k in failures):
                break
            if ap_day and not any(hit.public_news_copy or ap_original_article(hit.canonical_url) for hit in admitted):
                for hit, outcome in zip(receipt.candidates, checked):
                    if ap_original_article(hit.canonical_url) and outcome in {
                            'origin_401', 'origin_402', 'origin_403', 'origin_access_challenge',
                            'origin_render_failed', 'origin_unavailable'}:
                        ap_origins.setdefault(hit.canonical_url, hit)
                # Reuse the publisher HTML already fetched for date verification.
                selected = []
                for hit in receipt.candidates:
                    page = ap_capture_pages.get(hit.canonical_url)
                    if page is None:
                        continue
                    matches = [match for original in ap_origins.values()
                               if (match := verify_ap_news_copy(page, original, ap_day))]
                    if len(matches) != 1:
                        continue
                    title, copy = matches[0]
                    if (copy.version_day > cutoff
                            or request.start_published_date and copy.publication_day < request.start_published_date
                            or request.end_published_date and copy.version_day > request.end_published_date):
                        continue
                    selected.append(hit.model_copy(update={
                        'candidate_id': canonical_digest({'copy_hit': hit.candidate_id,
                            'public_news_copy': copy.model_dump(mode='json')}),
                        'title': title, 'snippet': '', 'published_at': copy.version_day.isoformat(),
                        'public_news_copy': copy}))
                admitted = selected
                origins_by_id = {ap_original_article(hit.canonical_url): hit for hit in ap_origins.values()}
                if (not selected and len(origins_by_id) == 1 and not ap_lookup_attempted
                        and request.search_backend == 'auto'):
                    ap_lookup_attempted = True
                    recovered, copy_attempts = await recover_by_ap_id(next(iter(origins_by_id.values())), receipt)
                    attempts.extend(copy_attempts)
                    if recovered:
                        admitted = [recovered]
                if selected:
                    for index, attempt in enumerate(attempts):
                        copies = [hit.public_news_copy for hit in selected if hit.provider_id == attempt.provider_id]
                        if copies:
                            attempts[index] = attempt.model_copy(update={
                                'public_copy_for': copies[0].publisher_url,
                                'date_filter_counts': {**attempt.date_filter_counts, 'ap_copy_verified': len(copies)}})
            named_needs_copy = named_wire and not any(
                _host_in_domains(hit.source_domain, ('reuters.com',)) for hit in admitted)
            if ((not admitted or named_needs_copy) and not saved_filings and not legislation_navigation and not copy_search_attempted
                    and request.search_backend == 'auto' and not request.include_domains and self.news_copy_fetcher):
                blocked_wire = next((url for url, (_, reason) in blocked_originals.items()
                    if reason in {'origin_access_challenge', 'origin_401', 'origin_402'}
                    and original_wire_reference(url)), None)
                if blocked_wire or named_wire:
                    copy_search_attempted = True
                    selected, copy_attempts = await recover_news_copy(blocked_wire, receipt)
                    attempts.extend(copy_attempts)
                    if selected:
                        admitted = [selected, *(hit for hit in admitted if hit.canonical_url != selected.canonical_url)]
                        admitted = admitted[:request.max_results]
                        break
                    if any(a.failure_code in WEB_DISPATCH_RECONCILIATION_CODES or any(
                            code in WEB_DISPATCH_RECONCILIATION_CODES for code in a.date_filter_counts)
                            for a in copy_attempts):
                        break
            if (admitted and issuer and provider.primary is filing_source
                    and (primary_selection or filing_source.exact_earnings_exhibits)):
                break
            if admitted and issuer and provider.primary is filing_source and (sites or web_requested):
                # Keep filings even if the IR site rejects the read. Try one active
                # domain search so a readable company release can sit alongside EDGAR.
                saved_filings = admitted
                continue
            if saved_filings and receipt.attempted_providers:
                if web_requested and not admitted:
                    continue
                combined = [saved_filings[0], *admitted[:1], *saved_filings[1:], *admitted[1:]]
                admitted = list({c.canonical_url:c for c in combined}.values())[:request.max_results]
                break
            if admitted or legislation_navigation:
                break
        if not admitted and saved_filings:
            admitted = saved_filings
        body = receipt.model_dump(mode='json',exclude={'receipt_digest'})
        body['attempted_providers'] = [row.model_dump(mode='json') for row in attempts]
        body['candidates'] = [row.model_dump(mode='json') for row in admitted]
        if admitted:
            body['status'] = 'ok'
        elif body['status'] == 'ok':
            body['status'] = 'zero_results'
        return DiscoveryReceipt(**body,receipt_digest=canonical_digest(body))
