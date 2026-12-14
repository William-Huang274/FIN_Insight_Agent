"""Locate publicly attributed wire copies without substituting publisher bytes."""
import re
from datetime import date, datetime
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field

# Search destinations only. Every hit must still pass the page identity check.
REUTERS_REPRINT_HOSTS = ("whtc.com", "wimz.com", "devdiscourse.com", "channelnewsasia.com", "theprint.in")


AP_REPRINT_HOSTS = ("ny1.com", "ksat.com", "local10.com")


class PublicNewsCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    publisher_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    attribution: str
    byline: str
    match_basis: Literal["observed_publisher_link", "matching_article_slug_and_wire_credit", "attributed_edition_for_dated_query", "publisher_headline_and_ap_credit",
                         "shared_wire_article_id", "publisher_archive_ap_dateline"]
    publication_day: date
    version_day: date
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def original_wire_reference(url):
    """Use a recognized article URL to seed a search, never as date evidence."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in {"www.reuters.com", "reuters.com"} or parsed.query:
        return None
    match = re.fullmatch(r"([a-z0-9]+(?:-[a-z0-9]+){5,})-(\d{4}-\d{2}-\d{2})",
                         parsed.path.rstrip("/").rsplit("/", 1)[-1])
    if match:
        try:
            return match[1], date.fromisoformat(match[2])
        except ValueError:
            return None
    return None


def matching_story_slug(original, copy):
    # Different publishers can remove prepositions or truncate the end of a
    # headline in a permalink. Require the same long ordered stem.
    excluded = {"a", "an", "as", "for", "of", "the", "to"}
    original_words = [word for word in original.split("-") if word not in excluded]
    copy_words = [word for word in re.sub(r"^\d+-", "", copy).split("-") if word not in excluded]
    if original_words == copy_words:
        return len(original_words) >= 6
    shorter, longer = sorted((original_words, copy_words), key=len)
    return len(shorter) >= 8 and len(longer) - len(shorter) == 1 and longer[:-1] == shorter


def story_locator_matches(slug, url):
    return matching_story_slug(slug, urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])


def comparison_text(value):
    # Publication HTML can mark line-breaking/joining positions with invisible
    # characters that the maintained text extractor removes. Keep source bytes.
    return " ".join(value.translate({0x200B: None, 0x200C: None, 0xFEFF: None}).split())


def dated_wire_query(query):
    if not re.match(r'^\s*(?:Reuters\b|路透社)', query, re.I):
        return None
    stamp, day = _dated_edition(query)
    if not stamp:
        return None
    excluding = {'reuters', 'today', 'global', 'market', 'markets', 'report', 'reporting',
                 'quote', 'article', 'latest', 'wrote', 'said', 'stocks', 'share', 'shares'}
    terms = set(re.findall(r'\b[a-z]{4,}\b', (query[:stamp.start()] + ' ' + query[stamp.end():]).casefold())) - excluding
    return (day, terms) if day and len(terms) >= 3 else None


def _dated_edition(query):
    stamp = re.search(r'\b(20\d\d-\d\d-\d\d|[A-Z][a-z]+\s+\d{1,2},?\s+20\d\d)\b', query, re.I)
    if not stamp:
        return None, None
    day = None
    for shape in ('%Y-%m-%d', '%B %d %Y', '%b %d %Y'):
        try:
            day = datetime.strptime(stamp[1].replace(',', ''), shape).date()
            break
        except ValueError:
            continue
    return stamp, day


_AP_NAME = re.compile(r'\bAP\b|(?i:\bAssociated Press\b)|美联社')


def ap_original_required(query):
    return bool(_AP_NAME.search(query) and re.search(
        r'原站|仅原刊|原刊正文|original\s+(?:AP\s+)?(?:website|article|URL)\s+only|'
        r'\bonly\s+(?:the\s+)?original\b|\bon\s+apnews\.com\b', query, re.I))


def ap_edition_day(query):
    if (not _AP_NAME.search(query)
            or re.search(r'\b(?:compare|versus|Reuters|Bloomberg)\b|比较|对比|路透|彭博', query, re.I)):
        return None
    return _dated_edition(query)[1]


def ap_archive_query(query):
    """Use the separately named subjects for the publisher's own search."""
    if not ap_edition_day(query):
        return None
    stamp, day = _dated_edition(query)
    topic = re.split(r'[;；]', query[stamp.end():], maxsplit=1)[0]
    topic = re.sub(r'^\s*[,:\-]?\s*(?:report(?:ing)?\s+)?(?:about|regarding|on)\s+',
                   '', topic, flags=re.I)
    topic = re.sub(r'\b(?:the|a|an)\s+', '', topic, flags=re.I)
    subjects = re.split(r'\s+(?:after|following|because|amid)\s+', topic, maxsplit=1, flags=re.I)[0]
    subjects = tuple(' '.join(re.findall(r"[\w'-]+", item)) for item in
                     re.split(r'\s*,\s*(?:and\s+)?|\s+and\s+', subjects, flags=re.I))
    topic = ' '.join(re.findall(r"[\w'-]+", topic))
    if not topic or not topic.isascii():
        return None
    if len(subjects) > 4 or not all(1 <= len(term.split()) <= 7 for term in subjects):
        return None
    topic_tokens = set(re.findall(r'[a-z0-9]+', topic.casefold())) - {
        'a', 'an', 'the', 'of', 'to', 'in', 'on', 'and', 'about', 'after', 'following', 'amid', 'because', 'for'}
    # Advisory/context phrases constrain the body, while the named subjects
    # must also occur in the title. Keep at least one explicit subject.
    names = tuple(s for s in subjects if not re.search(r'\b(?:warning|alert|advisory)\b', s, re.I))
    names = names or subjects
    subject_tokens = news_terms(' '.join(names)) & news_terms(' '.join(topic_tokens))
    topic_tokens = news_terms(' '.join(topic_tokens))
    subjects = names
    if len(topic_tokens) < 3 or len(subject_tokens) < 2:
        return None
    return day, tuple(sorted(subjects, key=len)), subject_tokens, topic_tokens


def the_week_wire_article(url, day):
    parsed = urlsplit(url)
    expected = day.strftime('%Y/%m/%d')
    return (parsed.scheme == 'https' and parsed.netloc == 'www.theweek.in' and not parsed.query
            and not parsed.fragment and bool(re.fullmatch(
                rf'/wire-updates/[a-z-]+/{expected}/[a-z0-9-]+\.html', parsed.path)))


def verify_ap_archive_edition(page, url, archive_query):
    from .external_sources import trafilatura_extract_text

    day, _, subjects, topics = archive_query
    if (page.final_url != url or not the_week_wire_article(url, day) or not page.html
            or page.extraction_method or page.extracted_text is not None):
        return None
    soup = BeautifulSoup(page.html, 'html.parser')
    articles = soup.select('.articlecontent')
    if len(articles) != 1:
        return None
    headings = articles[0].select('h1')
    if len(headings) != 1:
        return None
    title = headings[0].get_text(' ', strip=True)
    if not subjects <= news_terms(title):
        return None
    paragraphs = [p.get_text(' ', strip=True) for p in articles[0].select('p')]
    # The publisher labels the wire in both the dateline and the closing credit.
    lede = next((p for p in paragraphs[:9] if len(p) >= 100 and re.match(r'^.{0,70}\(AP\)', p)), None)
    if not lede or not any(re.search(r'\(AP\)(?:\s+[A-Z]{2,5})?$', p) for p in paragraphs[-7:]):
        return None
    text = trafilatura_extract_text(page.html)
    flat = comparison_text(text)
    if (comparison_text(lede) not in flat or
            sum(len(p) >= 90 and comparison_text(p) in flat for p in paragraphs) < 3
            or not topics <= news_terms(text)):
        return None
    return _ap_copy_record(page, None, day, title, text, 'publisher_archive_ap_dateline')


def ap_original_article(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname not in {'apnews.com', 'www.apnews.com'}:
        return None
    match = re.fullmatch(r'/article/(?:[a-z0-9-]+-)?([a-f0-9]{32})/?', parsed.path)
    return match[1] if match else None


def ap_id_copy_document(soup, url, wire_id):
    """Read Audacy's visibly attributed AP wire rendition with the exact ID."""
    parsed = urlsplit(url)
    matched = re.fullmatch(r'/[a-z0-9-]+/news/(?:[a-z0-9-]+/)*[a-z0-9-]+-([a-f0-9]{32})/?', parsed.path)
    if parsed.hostname not in {'audacy.com', 'www.audacy.com'} or not matched or matched[1] != wire_id:
        return None
    headings = soup.select('h1')
    bylines = soup.select('a.post-author__name')
    if (len(headings) != 1 or len(bylines) != 1
            or bylines[0].get_text(' ', strip=True).casefold() not in {'associated press', 'the associated press'}):
        return None
    return headings[0].get_text(' ', strip=True)


def verify_ap_news_copy(page, origin, day):
    from .external_sources import trafilatura_extract_text, _host_in_domains

    wire_id = ap_original_article(origin.canonical_url)
    if not wire_id or not page.html or page.extraction_method or page.extracted_text is not None:
        return None
    soup = BeautifulSoup(page.html, 'html.parser')
    id_title = ap_id_copy_document(soup, page.final_url, wire_id)
    if id_title:
        text = trafilatura_extract_text(page.html)
        substantial = [line.strip() for line in text.splitlines() if len(line.strip()) >= 100]
        if len(substantial) < 4 or not any(re.match(r'^.{0,70}\(AP\)', p) for p in substantial[:5]):
            return None
        return _ap_copy_record(page, origin, day, id_title, text, 'shared_wire_article_id')
    if not _host_in_domains(urlsplit(page.final_url).hostname or '', AP_REPRINT_HOSTS):
        return None
    headlines = soup.select('h1')
    articles = soup.select('article')
    if len(headlines) != 1 or len(articles) != 1:
        return None
    title = headlines[0].get_text(' ', strip=True)
    article = articles[0]
    linked = any(a['href'].rstrip('/') == origin.canonical_url.rstrip('/')
                 for a in article.select('a[href]'))
    original_title = re.sub(r'\s*\|\s*AP News\s*$', '', origin.title, flags=re.I).strip()
    words = re.findall(r'\w+', original_title.casefold())
    headline_words = re.findall(r'\w+', title.casefold())
    paragraphs = [p.get_text(' ', strip=True) for p in article.select('p')]
    dateline = any(re.match(r'^.{0,70}\(AP\)', p) and len(p) >= 90 for p in paragraphs[:5])
    # The wire and the affiliate can edit a headline's linking words. Keep
    # all topics, actions and values, and require an AP body dateline as well.
    linking_words = {'a', 'an', 'the', 'to', 'past'}
    origin_terms = [word for word in words if word not in linking_words]
    affiliate_terms = [word for word in headline_words if word not in linking_words]
    headline_match = (len(words) >= 6 and words == headline_words) or (
        dateline and len(origin_terms) >= 10 and origin_terms == affiliate_terms)
    if not (linked or headline_match):
        return None

    # A wire name mentioned in a paragraph or a generic footer is insufficient.
    credit = any(node.get_text(' ', strip=True).casefold() in {'associated press', 'the associated press'}
                 for node in article.select('[rel="author"], [itemprop="author"], .article-byline-reporter-list'))
    if not credit:
        return None
    text = trafilatura_extract_text(page.html)
    flat = comparison_text(re.sub(r'\[([^\]\n]+)\]\([^\n]+?\)', r'\1', text))
    if sum(len(p) >= 90 and comparison_text(p) in flat for p in paragraphs) < 2:
        return None
    return _ap_copy_record(page, origin, day, title, text,
        'observed_publisher_link' if linked else 'publisher_headline_and_ap_credit')


def _ap_copy_record(page, origin, day, title, text, match_basis):
    from .publication_metadata import extract_publication_metadata

    metadata = extract_publication_metadata(page.html, url=page.final_url, single_news_article_masthead=True)
    published = {item.day for item in metadata.evidence if item.kind == 'published'}
    modified = {item.day for item in metadata.evidence if item.kind == 'modified'}
    if len(published) != 1 or len(modified) > 1:
        return None
    publication_day = next(iter(published))
    version_day = max({publication_day, *modified})
    if (modified and min(modified) < publication_day) or version_day != day:
        return None
    return title[:512], PublicNewsCopy(publisher_url=origin.canonical_url if origin else None,
        attribution='Associated Press', byline='Associated Press', match_basis=match_basis,
        publication_day=publication_day, version_day=version_day, text_sha256=sha256(text.encode()).hexdigest())


def verify_attributed_wire_edition(page, candidate_url, day, terms):
    """Identify a named wire's dated public copy without inventing an original link."""
    from .external_sources import trafilatura_extract_text, _host_in_domains
    from .publication_metadata import extract_publication_metadata

    if (page.final_url != candidate_url or not page.html
            or page.extraction_method or page.extracted_text is not None
            or not _host_in_domains(urlsplit(page.final_url).hostname or '', REUTERS_REPRINT_HOSTS)):
        return None
    soup = BeautifulSoup(page.html, 'html.parser')
    headings = soup.select('h1')
    articles = soup.select('article')
    if len(headings) != 1 or len(articles) != 1:
        return None
    title = headings[0].get_text(' ', strip=True)
    if len(terms & set(re.findall(r'\b[a-z]{4,}\b', title.casefold()))) < 2:
        return None
    article = articles[0]
    words = list(article.stripped_strings)
    paragraphs = [' '.join(node.stripped_strings) for node in article.select('p')]
    credit = any(re.fullmatch(r'(?:Source:\s*)?(?:Thomson\s+)?Reuters', word, re.I)
                 for word in [*words[:26], *words[-12:]])
    if not credit and urlsplit(page.final_url).hostname == 'www.channelnewsasia.com':
        credits = soup.select('.source--with-label')
        credit = len(credits) == 1 and credits[0].get_text(' ', strip=True) == 'Source: Reuters'
    wire_dateline = any(re.match(r'^.{0,80}\(Reuters\)', paragraph, re.I) and len(paragraph) >= 100
                        for paragraph in paragraphs[:6])
    if not (credit or wire_dateline):
        return None
    metadata = extract_publication_metadata(page.html, url=page.final_url, single_news_article_masthead=True)
    published = {item.day for item in metadata.evidence if item.kind == 'published'}
    modified = {item.day for item in metadata.evidence if item.kind == 'modified'}
    if len(published) != 1 or len(modified) > 1:
        return None
    publication_day = next(iter(published))
    version_day = max({publication_day, *modified})
    if (modified and min(modified) < publication_day) or day not in {publication_day, version_day}:
        return None
    text = trafilatura_extract_text(page.html)
    flat = comparison_text(re.sub(r'\[([^\]\n]+)\]\([^\n]+?\)', r'\1', text))
    if sum(len(p) >= 90 and comparison_text(p) in flat for p in paragraphs) < 2:
        return None
    byline = next((m[1] for p in paragraphs[:5] if (m := re.fullmatch(r"By (.{2,100})", p, re.I))), "Reuters")
    return title[:512], PublicNewsCopy(publisher_url=None, attribution='Reuters', byline=byline,
        match_basis='attributed_edition_for_dated_query', publication_day=publication_day, version_day=version_day,
        text_sha256=sha256(text.encode()).hexdigest())


def verify_public_news_copy(page, candidate_url, publisher_url):
    from .external_sources import trafilatura_extract_text
    from .publication_metadata import extract_publication_metadata

    reference = original_wire_reference(publisher_url)
    original_host = urlsplit(publisher_url).hostname.removeprefix("www.")
    candidate_host = urlsplit(candidate_url).hostname.removeprefix("www.")
    if (not reference or page.final_url != candidate_url or original_host == candidate_host
            or page.extraction_method or page.extracted_text is not None or not page.html):
        return None
    slug, locator_day = reference
    soup = BeautifulSoup(page.html, "html.parser")
    headings = soup.select("h1")
    articles = soup.select("article")
    if len(headings) != 1 or len(articles) != 1:
        return None
    article = articles[0]
    linked = any(a.get("href", "").rstrip("/") == publisher_url.rstrip("/")
                 for a in article.select("a[href]"))
    if not (linked or story_locator_matches(slug, candidate_url)):
        return None
    paragraphs = [" ".join(p.stripped_strings) for p in article.select("p")]
    byline = next((m[1] for p in paragraphs[:5] if (m := re.fullmatch(r"By (.{2,100})", p, re.I))), "")
    dateline = any(re.match(r"^.{0,80}\(Reuters\)", p) and len(p) >= 100 for p in paragraphs[:7])
    meta_credit = {m['content'].strip().casefold() for m in soup.select(
        'head meta[name="author"][content], head meta[property="article:author"][content]')}
    masthead_credit = 'reuters' in meta_credit and any(
        a.get_text(' ', strip=True).casefold() == 'reuters'
        for a in article.select('a[href]') if a.find_previous('h1') == headings[0])
    if not (dateline and byline or masthead_credit):
        return None
    metadata = extract_publication_metadata(page.html, url=candidate_url, single_news_article_masthead=True)
    published = {item.day for item in metadata.evidence if item.kind == "published"}
    modified = {item.day for item in metadata.evidence if item.kind == "modified"}
    if len(published) != 1 or len(modified) > 1:
        return None
    publication_day = published.pop()
    if abs((publication_day - locator_day).days) > 1:
        return None
    text = trafilatura_extract_text(page.html)
    flat = comparison_text(text)
    if sum(len(p) >= 90 and comparison_text(p) in flat for p in paragraphs) < 2:
        return None
    return " ".join(headings[0].stripped_strings)[:512], PublicNewsCopy(
        publisher_url=publisher_url, attribution="Reuters", byline=byline or "Reuters",
        match_basis="observed_publisher_link" if linked else "matching_article_slug_and_wire_credit",
        publication_day=publication_day, version_day=max({publication_day, *modified}),
        text_sha256=sha256(text.encode()).hexdigest(),
    )

def news_terms(text):
    aliases = {'stocks':'shares', 'stock':'shares', 'share':'shares'}
    return {aliases.get(word,word) for word in re.findall(r'[a-z0-9]+', text.casefold())}
