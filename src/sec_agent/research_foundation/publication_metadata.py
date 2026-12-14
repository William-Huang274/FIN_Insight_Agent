"""Native HTML metadata extraction with FIN publication/version attribution.

Candidates from htmldate are diagnostic, not proof of historical availability.
Never pass the research cutoff to a date extractor: doing so can hide an update.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from html import unescape
import re
from unicodedata import normalize
from urllib.parse import parse_qsl, urljoin, urlsplit

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class DateEvidence:
    kind: str
    day: date
    raw: str
    syntax: str
    field: str
    identity: str | None


@dataclass(frozen=True)
class PublicationMetadata:
    title: str | None
    candidate_day: str | None
    evidence: tuple[DateEvidence, ...]

    @property
    def version_day(self):
        return max((e.day for e in self.evidence), default=None)


# Masthead contracts for article paths lacking native structured publication
# metadata. The selector belongs to the article layout and never to its URL date.
PUBLICATION_MASTHEADS = {
    'www.caixin.com': (r'/\d{4}-\d{2}-\d{2}/\d+\.html', '#the_content #conTit',
                      'h1', ('#pubtime_baidu', '#artInfo')),
    'www.yicai.com': (r'/news/\d+\.html', '.m-text > .title', 'h1', ('p.f-cb > em.f-fl',)),
    'paper.cnstock.com': (r'/html/\d{4}-\d{2}/\d{2}/content_\d+\.htm', '.paper-list > .article-content',
                         'h1', ('.time-from > span:first-child',)),
    'm.cls.cn': (r'/detail/\d+', 'div.article', 'section.content-box > .content h1',
                 ('section.information-box .time',)),
}


def dated_masthead(soup, url):
    page = urlsplit(url or '')
    route = PUBLICATION_MASTHEADS.get(page.netloc)
    if page.scheme != 'https' or not route or not re.fullmatch(route[0],page.path):
        return ()
    _, box, title, selectors = route
    containers = [node for node in soup.select(box) if node.select_one(title)]
    if len(containers) != 1:
        return ()
    container, = containers
    values = []
    for selector in selectors:
        stamps = container.select(selector)
        if len(stamps) != 1:
            return ()
        raw = stamps[0].get_text(' ',strip=True)
        if selector == '#artInfo':
            # The visible Caixin dateline follows a separate byline node.
            raw = next(reversed(tuple(stamps[0].stripped_strings)), '')
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}|\d{4}年\d{1,2}月\d{1,2}日)'
                             r'(?:\s+(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)?'
                             r'(?:\s+星期[一二三四五六日天])?', raw)
        if not match or not explicit_day(match[1]):
            return ()
        values.append((match[1], selector))
    # Preserve both labelled observations so conflicting dates reach the
    # shared same-role conflict gate instead of silently falling back.
    return tuple(values)


def explicit_day(value):
    """Validate a publisher's complete, unambiguous local calendar day."""
    if not isinstance(value, str) or len(value) > 160:
        return None
    value = normalize('NFKC', value).strip()
    # Reject malformed ISO values before locale heuristics can swap month/day
    # or silently discard an invalid timestamp.
    if re.match(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:$|[Tt\s])', value):
        try:
            return datetime.fromisoformat(value.replace('t', 'T', 1)).date()
        except ValueError:
            return None
    numeric = re.fullmatch(r'([0-9]{1,4})([./-])([0-9]{1,2})\2([0-9]{1,4})', value)
    if numeric:
        first, _, middle, last = numeric.groups()
        if len(first) == 4 and len(last) <= 2:
            year, month, day = int(first), int(middle), int(last)
        elif len(last) == 4 and len(first) <= 2:
            a, b = int(first), int(middle)
            if a != b and max(a, b) <= 12:
                return None
            year, month, day = int(last), min(a, b), max(a, b)
        else:
            return None
        try:
            return date(year, month, day)
        except ValueError:
            return None
    if re.match(r'^[0-9]{1,2}([./-])[0-9]{1,2}\1[0-9]{2,4}(?=\s|T)', value):
        return None
    import dateparser
    parsed = dateparser.parse(value, settings={
        'STRICT_PARSING': True, 'REQUIRE_PARTS': ['year', 'month', 'day'],
        'PARSERS': ['absolute-time'], 'RETURN_AS_TIMEZONE_AWARE': False,
    })
    return parsed.date() if parsed else None


def extract_publication_metadata(html, *, url=None, identity_aliases=(), single_news_article_masthead=False):
    # Trafilatura uses htmldate natively. Its broad candidate is retained separately
    # from attributed evidence; no URL fetch is permitted through this interface.
    import extruct
    from lxml.html import document_fromstring, HTMLParser
    from trafilatura.metadata import extract_metadata
    # extruct's OpenGraph reader requires document.head. Valid body-only HTML
    # (including fragments returned by publishers) has no such element. Keep
    # JSON-LD/microdata extraction, but do not invent a head or a publication date.
    # HTTP decoding has already produced Unicode. Re-encode explicitly rather
    # than passing a Unicode XML declaration to lxml (which rejects it), or
    # letting a legacy in-document charset reinterpret the UTF-8 bytes.
    tree = document_fromstring(html.encode('utf-8'), parser=HTMLParser(encoding='utf-8'))
    # Trafilatura accepts a parsed tree. Avoid its module-level parser when
    # several publisher pages are date-checked on worker threads.
    native = extract_metadata(deepcopy(tree), default_url=url, extensive=False,
        date_config={'extensive_search': False, 'original_date': True})
    syntaxes = ['json-ld', 'microdata']
    if tree.head is not None:
        syntaxes.append('opengraph')
    structured = extruct.extract(tree, base_url=url or '', syntaxes=syntaxes, uniform=True)
    evidence = []

    def same_page(identity):
        return bool(url and isinstance(identity, str)
                    and urljoin(url, identity).split('#')[0] in {url.split('#')[0], *identity_aliases})

    def values(value):
        return value if isinstance(value, list) else [value]

    def add(kind, value, syntax, field, identity):
        for raw in values(value):
            day = explicit_day(unescape(raw) if isinstance(raw, str) else raw)
            if day:
                item = DateEvidence(kind, day, raw, syntax, field, identity)
                if item not in evidence:
                    evidence.append(item)

    def nodes(value):
        # extruct parses the syntax. Only graph members are peers; do not promote
        # dates from nested related articles, publishers or events to this page.
        for node in values(value):
            if isinstance(node, dict):
                yield node
                if '@graph' in node:
                    yield from nodes(node['@graph'])

    if single_news_article_masthead:
        # A distributed news page may declare its URL in the head and omit it
        # from its sole NewsArticle node. Bind that node to the visible masthead.
        soup = BeautifulSoup(html, 'html.parser')
        declared_urls = [tag['href'] for tag in soup.select('head link[rel="canonical"][href]')]
        og_urls = [tag['content'] for tag in soup.select('head meta[property="og:url"][content]')]
        articles = [node for node in nodes(structured.get('json-ld', []))
                    if 'NewsArticle' in values(node.get('@type'))]
        headings = soup.select('h1')
        # Some templates declare an HTTP canonical on the HTTPS response.
        # Require the same HTTPS OG identity before accepting that spelling.
        if len(articles) == len(declared_urls) == len(headings) == 1 and all(map(same_page, og_urls)):
            canonical = declared_urls[0]
            canonical_bound = same_page(canonical) or (
                og_urls and canonical.startswith('http://') and same_page('https://' + canonical[7:]))
            article = articles[0]
            headline = article.get('headline')
            if (canonical_bound and isinstance(headline, str)
                    and not (article.get('url') or article.get('mainEntityOfPage'))
                    and re.findall(r'\w+', headline.casefold()) ==
                    re.findall(r'\w+', headings[0].get_text(' ', strip=True).casefold())):
                add('published', article.get('datePublished'), 'json-ld', 'datePublished', url)
                add('modified', article.get('dateModified'), 'json-ld', 'dateModified', url)

    for syntax in ('json-ld', 'microdata'):
        for node in nodes(structured.get(syntax, [])):
            identities = values(node.get('mainEntityOfPage', node.get('url')))
            identities = [v.get('@id') if isinstance(v, dict) else v for v in identities]
            if not identities or not all(same_page(v) for v in identities):
                continue
            for field, kind in (('datePublished', 'published'), ('dateModified', 'modified')):
                add(kind, node.get(field), syntax, field, identities[0])

    for node in structured.get('opengraph', []):
        identities = values(node.get('og:url'))
        if url and node.get('og:url') and not all(same_page(v) for v in identities):
            continue
        for field, kind in (('article:published_time', 'published'), ('article:modified_time', 'modified')):
            add(kind, node.get(field), 'opengraph', field, url)

    # Explicit publisher header semantics absent from the three structured
    # formats. Generic dc.date / date / archival and event dates stay candidates.
    soup = BeautifulSoup(html, 'html.parser')
    og_urls = [t.get('content') for t in soup.select('head meta[property="og:url"]')]
    if not url or not og_urls or all(same_page(v) for v in og_urls):
        # Some structured readers reduce repeated properties to one value.
        # Preserve every declaration so the caller can detect conflicts.
        for field, kind in (('article:published_time', 'published'), ('article:modified_time', 'modified')):
            stamps = soup.select(f'head meta[property="{field}"][content]')
            if len(stamps) > 1:
                for stamp in stamps:
                    add(kind, stamp['content'], 'opengraph', field, url)
        fields = {'date.posted': 'published', 'datepublished': 'published',
                  'pubdate': 'published', 'publishdate': 'published',
                  'w_published_date': 'published',
                  'dcterms.issued': 'published', 'dc.date.issued': 'published',
                  'datemodified': 'modified', 'dcterms.modified': 'modified',
                  'dc.date.modified': 'modified'}
        for tag in soup.select('head meta[name][content]'):
            field = tag['name'].casefold()
            if field in fields:
                add(fields[field], tag['content'], 'meta', field, url)
        # Q4's Evergreen news-detail component uses h3, not the site's h1.
        # Bind its sibling dateline to the sole detail title and body. Related
        # news cards, body dates and arbitrary date classes are not metadata.
        items = soup.select('.evergreen-news-details .evergreen-news-details-item')
        if len(items) == 1:
            item = items[0]
            titles = item.select(':scope > .evergreen-news-headline .evergreen-news-title')
            stamps = item.select(':scope > .evergreen-news-date-time > .evergreen-news-date-text')
            bodies = item.select(':scope > .evergreen-news-body')
            if (len(titles) == len(stamps) == len(bodies) == 1
                    and native and native.title
                    and titles[0].get_text(' ', strip=True) == native.title
                    and not item.find_parent(['aside', 'nav', 'blockquote'])):
                add('published', stamps[0].get_text(' ', strip=True),
                    'q4-evergreen', 'news_detail.dateline', url)
        # HTML's explicit pubdate attribute belongs to the nearest article.
        # Require that article to contain the page's sole h1; recommendation
        # cards and ordinary event time elements cannot date the current page.
        headings = soup.find_all('h1')
        canonical = soup.select('head link[rel="canonical"][href]')
        if (urlsplit(url or '').hostname == 'www.channelnewsasia.com' and len(canonical) == 1
                and same_page(canonical[0]['href']) and len(soup.select('article h1')) == 1):
            for field, kind in (('cXenseParse:recs:publishtime', 'published'),
                                ('cXenseParse:recs:mdc-changedtime', 'modified')):
                for stamp in soup.select(f'head meta[name="{field}"][content]'):
                    add(kind, stamp['content'], 'cna-masthead', field, url)
        # The publisher's article-hero component binds a visible dateline to
        # its headline. Related-card <time> tags cannot date this article.
        hero = soup.select('h1[data-article-hero-copy-region="headline"]')
        if (len(headings) == len(hero) == 1 and len(canonical) == 1
                and same_page(canonical[0]['href'])
                and not hero[0].find_parent(['aside', 'nav', 'blockquote'])):
            container = hero[0].parent.parent
            meta = container.select(':scope > [data-article-hero-copy-region="meta"]')
            stamps = meta[0].select(':scope > p') if len(meta) == 1 else []
            if len(stamps) == 1 and explicit_day(stamps[0].get_text(' ', strip=True)):
                add('published', stamps[0].get_text(' ', strip=True),
                    'article-hero', 'hero.dateline', url)
                opening = hero[0].find_next('p')
                if opening and not opening.find_parent(['aside', 'nav', 'blockquote']):
                    update = re.match(r'^Update on ([A-Za-z]+ \d{1,2}, \d{4})\s*:',
                                      opening.get_text(' ', strip=True), re.I)
                    if update:
                        add('modified', update[1], 'article-hero', 'article.opening_update', url)
        # Responsive layouts may duplicate the same document masthead. Require
        # a canonical identity and matching labelled machine/visible dates in
        # every copy; neither URL dates nor dates in body prose are evidence.
        if (headings and len(canonical) == 1 and same_page(canonical[0]['href'])
                and len({h.get_text(' ', strip=True) for h in headings}) == 1):
            updates = []
            for heading in headings:
                header = heading.parent
                if (header.name != 'header' or not header.find_parent(['main', 'article'])
                        or header.find_parent(['aside', 'nav', 'blockquote'])):
                    break
                stamps = header.select('time[datetime]')
                if len(stamps) != 1:
                    break
                stamp = stamps[0]
                label = stamp.parent.get_text(' ', strip=True)
                match = re.fullmatch(r'Last updated\s*[:：]?\s*(.{6,60})', label, re.I)
                declared = explicit_day(stamp['datetime'])
                if (not match or not declared or explicit_day(match[1]) != declared
                        or explicit_day(stamp.get_text(' ', strip=True)) != declared):
                    break
                updates.append(stamp['datetime'])
            if len(updates) == len(headings) and len({explicit_day(v) for v in updates}) == 1:
                add('modified', updates[0], 'html', 'document_header.updated', url)
        # A consensus publication has a dated edition heading before its table.
        # This is snapshot/edition metadata, not a date in the forecast rows.
        # Do not borrow dates from arbitrary headings, related articles or events.
        if (len(headings) == 1 and re.fullmatch(r'(?:Analyst\s+)?Consensus|一致预期', headings[0].get_text(' ', strip=True), re.I)
                and all(same_page(t['href']) for t in canonical)):
            first = headings[0].find_next(['h2', 'table', 'article'])
            if first and first.name == 'h2':
                text = first.get_text(' ', strip=True)
                match = re.fullmatch(r'[^\n]{0,80}\bconsensus\s*[-–—:]\s*(.{8,40})', text, re.I)
                if match:
                    add('modified', match[1], 'html', 'consensus.edition_heading', url)
        if len(headings) == 1 and all(same_page(t['href']) for t in canonical):
            # Documentation footer's explicitly labelled update time. Attribute
            # only a short metadata container, never an event/body date or quote.
            for stamp in soup.select('time[datetime]'):
                parent = stamp.parent
                label = parent.get_text(' ', strip=True)
                if (not parent.find_parent(['blockquote', 'aside', 'nav'])
                        and any(re.match(r'(?i)^update[-_]?time(?:[-_]|$)', c)
                                for c in parent.get('class', []))
                        and len(label) < 100
                        and re.match(r'^(?:更新时间|最后更新|Last updated)\s*[:：]', label, re.I)
                        and len(parent.select('time')) == 1):
                    add('modified', stamp['datetime'], 'html', 'document_footer.updated', url)
            # A news-detail header labels DATE beside CATEGORY, separate from
            # the article prose. Require the publisher's news-index breadcrumb
            # and an explicit header container, not an arbitrary event date.
            header = headings[0].parent
            news_links = [a for a in header.select('nav a[href]')
                          if re.search(r'/(?:news|press)/?$', a['href'])]
            if (news_links and (header.name == 'header' or any(
                    re.search(r'(?:^|[-_])head(?:er)?$', c, re.I) for c in header.get('class', [])))
                    and len(header.get_text(' ', strip=True)) < 700):
                labels = header.find_all(string=re.compile(r'^\s*DATE\s*:\s*$', re.I))
                if len(labels) == 1:
                    stamp = labels[0].parent.find_next_sibling()
                    if stamp and not stamp.find(['a','p','div']):
                        add('published', stamp.get_text(' ', strip=True), 'html',
                            'news_header.labelled_date', url)
            # A labelled press-release title can have its publication dateline
            # immediately before it (common in Japanese publisher mastheads).
            # Attribute only that sibling, never another date in the article.
            heading = headings[0]
            previous = heading.find_previous_sibling()
            if (re.match(r'^(?:Press Release\s*[:：]|プレスリリース\s*[:：]|新闻稿\s*[:：])',
                         heading.get_text(' ', strip=True), re.I)
                    and previous is not None and previous.name in {'p', 'time'}
                    and any(re.search(r'(?:^|[-_])date$', c, re.I) for c in previous.get('class', []))
                    and not previous.find(['a', 'time', 'p'])):
                add('published', previous.get_text(' ', strip=True), 'html',
                    'press_release.preceding_dateline', url)
            article = headings[0].find_parent('article')
            # WordPress themes commonly expose a post-header byline rather than
            # structured date metadata. Require the current article's own sole
            # heading, post identity and author/date pair, never related cards.
            post_headers = soup.select('article.post.type-post > header.post-header')
            post_header = post_headers[0] if len(post_headers) == 1 else None
            post_article = post_header.find_parent('article') if post_header else None
            titles = post_header.select('.post-title') if post_header else []
            og_titles = soup.select('head meta[property="og:title"]')
            title_ok = (post_header and headings[0].find_parent('header') is post_header) or (
                len(titles) == len(og_titles) == 1
                and titles[0].get_text(' ', strip=True) == og_titles[0].get('content', '').split(' | ', 1)[0])
            if (post_article and title_ok
                    and not post_article.find_parent(['aside', 'nav', 'blockquote'])):
                bylines = post_header.select('.post-info')
                if len(bylines) == 1:
                    dates = bylines[0].select(':scope > li > .date')
                    authors = bylines[0].select(':scope > li > .author')
                    if (len(dates) == len(authors) == 1 and authors[0].get_text(strip=True)
                            and not dates[0].find(['a', 'p', 'time'])):
                        add('published', dates[0].get_text(' ', strip=True),
                            'wordpress', 'post_header.byline_date', url)
            stamps = [t for t in article.select('time[pubdate][datetime]')
                      if t.find_parent('article') is article] if article else []
            if len(stamps) == 1:
                add('published', stamps[0]['datetime'], 'html', 'time.pubdate', url)
        # VitePress owns this page-level lastUpdated component. Its empty time
        # element is populated in the browser; datetime is the native contract.
        # Do not infer publication from the site build timestamp or any time tag.
        generator = soup.select_one('head meta[name="generator"]')
        canonical = soup.select('head link[rel="canonical"][href]')
        if (generator and generator.get('content', '').startswith('VitePress ')
                and all(same_page(t['href']) for t in canonical)):
            stamps = soup.select('.VPDocFooter .VPLastUpdated time[datetime]')
            if len(stamps) == 1:
                add('modified', stamps[0]['datetime'], 'vitepress', 'lastUpdated', url)
    if url:
        page = urlsplit(url)
        releases = [v for k, v in parse_qsl(page.query) if k.casefold() == 'prid']
        if (page.scheme == 'https' and page.netloc == 'www.pib.gov.in'
                and page.path.casefold() in {'/pressreleasepage.aspx', '/pressreleaseiframepage.aspx'}
                and len(releases) == 1 and re.fullmatch(r'[0-9]+', releases[0])):
            times = soup.select('#PrDateTime.ReleaseDateSubHeaddateTime')
            if len(times) == 1:
                stamp = re.fullmatch(r'Posted On:\s*(\d{1,2} [A-Za-z]{3} \d{4})\s+'
                                     r'\d{1,2}:\d{2}\s*(?:AM|PM)\s+by PIB(?:\s+[^\d]+)?',
                                     ' '.join(times[0].stripped_strings), re.I)
                if stamp:
                    add('published', stamp[1], 'publisher-masthead', 'PIB.PrDateTime', url)
        declared_urls = [link['href'] for link in soup.select('head link[rel="canonical"][href]')]
        if all(same_page(v) for v in (*og_urls, *declared_urls)):
            for raw, selector in dated_masthead(soup, url):
                add('published', raw, 'publisher-masthead', selector, url)
            if (page.scheme == 'https' and page.netloc == 'www.bundesregierung.de'
                    and re.fullmatch(r'/breg-(?:de|en)/(?:[^/]+/)+[^/]+-\d+', page.path)):
                headers = soup.select('.bpa-article-header-inner')
                if len(headers) == 1 and len(headers[0].select('h1, h2.bpa-topline-title-wrapper')) == 1:
                    times = headers[0].select('p.bpa-article-header-date time[datetime]')
                    if len(times) == 1:
                        raw = times[0]['datetime']
                        printed = explicit_day(times[0].get_text(' ',strip=True))
                        if printed and explicit_day(raw) == printed:
                            add('published', raw, 'publisher-masthead', 'article.header.date', url)
    from .publisher_state_metadata import publication_fields
    for kind, raw, syntax, field in publication_fields(soup, url, identity_aliases):
        add(kind, raw, syntax, field, url)
    return PublicationMetadata(native.title if native else None,
                               native.date if native else None, tuple(evidence))
