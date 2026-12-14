"""Publication dates and linked documents from official publisher originals."""
from datetime import date, datetime
import re
from urllib.parse import urljoin, urlsplit


def budget_draft_years(text):
    return set(re.findall(r'(20\d{2})\s*年(?:(?!20\d{2}\s*年).){0,18}预算草案', text))


def government_budget_release_navigation(url, html):
    """Recognize a public CMS release whose content consists of labeled files."""
    parsed = urlsplit(url)
    if (not html or not (parsed.hostname or '').endswith('.gov.cn')
            or not re.search(r'/content/post_\d+\.html$', parsed.path)):
        return False
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    stamps = {str(tag.get('content', '')).strip()[:10] for tag in soup.select('meta[name]')
              if tag.get('name', '').casefold() == 'pubdate'}
    if len(stamps) != 1:
        return False
    try:
        date.fromisoformat(stamps.pop())
    except ValueError:
        return False
    labels = [link.get_text(' ', strip=True) for link in soup.select('a.nfw-cms-attachment[href]')]
    years = {year for label in labels for year in budget_draft_years(label)}
    return len(years) == 1 and government_budget_attachment(url, html, f'{years.pop()}年预算草案') is not None


def government_budget_attachment(parent_url, html, query):
    """One same-publisher CMS attachment explicitly labeled as a budget release."""
    from bs4 import BeautifulSoup

    parent = urlsplit(parent_url)
    if (parent.scheme != 'https' or not (parent.hostname or '').endswith('.gov.cn')
            or '预算' not in query or not re.search(r'/content/post_\d+\.html$', parent.path)):
        return None
    soup = BeautifulSoup(html, 'html.parser')
    headings = {heading.get_text(' ', strip=True) for heading in soup.select('h1')}
    if not headings and soup.title:
        headings.add(soup.title.get_text(' ', strip=True))
    if len(headings) != 1 or '预算' not in next(iter(headings)):
        return None
    heading_years = set(re.findall(r'(20\d{2})\s*年', next(iter(headings))))
    if len(heading_years) != 1 or not heading_years <= set(re.findall(r'20\d{2}', query)):
        return None
    year = next(iter(heading_years))
    label_kind = next((kind for kind in ('预算草案', '预算报告') if kind in query), '政府预算公开')
    if label_kind == '预算草案' and (requested := budget_draft_years(query)) and requested != {year}:
        return None
    links = {}
    for link in soup.select('a.nfw-cms-attachment[href]'):
        label = ' '.join(link.stripped_strings)
        target = urljoin(parent_url, link['href'])
        parsed = urlsplit(target)
        label_year_matches = (budget_draft_years(label) == {year} if label_kind == '预算草案' else year in label)
        if (parsed.scheme == 'https' and parsed.netloc == parent.netloc and not parsed.query and not parsed.fragment
                and re.fullmatch(r'/attachment/(?:\d+/){1,5}\d+\.pdf', parsed.path)
                and label_year_matches and (label_kind in label
                    or label_kind == '预算报告' and '预算的报告' in label)):
            links[target] = label
    return next(iter(links.items())) if len(links) == 1 else None


def bls_archive_pdf_publication_day(url, text):
    """Verify the printed release day, not the period measured in the report."""
    address = urlsplit(url)
    match = re.fullmatch(r'/news\.release/archives/(cpi|ppi|empsit)_(\d{8})\.pdf', address.path)
    if (address.scheme != 'https' or address.netloc not in {'www.bls.gov','bls.gov'}
            or address.query or not match):
        return None
    header = ' '.join(text[:2200].split())
    title = {'cpi':'Consumer Price Index','ppi':'Producer Price Index','empsit':'Employment Situation'}[match[1]]
    printed = re.search(r'\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+'
                        r'([A-Za-z]+ \d{1,2}, 20\d{2})\b', header[:400])
    if (not printed or not re.search(r'\bembargoed until\b', header[:250], re.I)
            or not re.search(r'\bUSDL[-–]\d{2}[-–]\d{3,5}\b', header[:550], re.I)
            or not re.search(rf'\b{title}\s*[-–—]', header[:850], re.I)):
        return None
    try:
        day = datetime.strptime(printed[1], '%B %d, %Y').date()
    except ValueError:
        return None
    return day if day.strftime('%m%d%Y') == match[2] else None


def chinese_government_publication_day(url, text, *, gazette=False):
    """Read an explicitly labeled date from the original header or gazette."""
    host = urlsplit(url or '').hostname or ''
    if not host.endswith('.gov.cn'):
        return None
    if gazette:
        # The notice signature and the electronic gazette's publication day
        # may differ. Require an issue label and the explicitly printed day.
        header = text[:2400]
        if not re.search(r'(?m)^\s*20\d{2}\s*年第\s*\d+\s*期刊登\s*$', header):
            return None
        pattern = r'(?m)^[ \t]*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日电子公报发布[ \t]*$'
    else:
        header = text[:3500]
        pattern = (r'(?m)^[ \t]*(?:[【\[]发布日期[】\]]|(?:发布(?:日期|时间)|公开日期)[ ：:]+)'
                   r'\s*(20\d{2})[-年/](\d{1,2})[-月/](\d{1,2})(?:日)?'
                   r'(?:(?:[ T]\d{1,2}:\d{2})(?::\d{2})?)?[ \t]*$')
    try:
        stamps = {date(*map(int, parts)) for parts in re.findall(pattern, header)}
    except ValueError:
        return None
    return next(iter(stamps)) if len(stamps) == 1 else None

def government_attachment_release(url):
    """Derive only a sibling CMS release locator; the attachment must be independently linked."""
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.gov.cn') or parsed.query or parsed.fragment:
        return None
    match = re.fullmatch(r'(/(?:[^/]+/)*[0-9]+)/[^/]+\.pdf', parsed.path, re.I)
    return parsed._replace(path=match[1]+'.html').geturl() if match else None


def verified_government_attachment(parent, html, attachment):
    """Bind the date of a same-publisher release to its exact public attachment."""
    from bs4 import BeautifulSoup
    from .publication_metadata import extract_publication_metadata

    if government_attachment_release(attachment) != parent:
        return None
    soup = BeautifulSoup(html, 'html.parser')
    links = [link for link in soup.select('a[href]') if urljoin(parent, link['href']) == attachment]
    if not links:
        return None
    metadata = extract_publication_metadata(html, url=parent)
    days = {item.day for item in metadata.evidence if item.kind == 'published'}
    if not days:
        date_labels = re.findall(r'(?<![\w])(?:发布日期|发布时间|公开日期)[\s：:]*'
                                 r'(20\d{2}-\d{2}-\d{2})(?![\d-])',
                                 soup.get_text(' ', strip=True)[:3000])
        try:
            days = {date.fromisoformat(value) for value in date_labels}
        except ValueError:
            return None
    title = metadata.title or next((h.get_text(' ',strip=True) for h in soup.select('h1,h2')
                                    if h.get_text(strip=True)), '')
    return (next(iter(days)), title) if len(days) == 1 and title else None
