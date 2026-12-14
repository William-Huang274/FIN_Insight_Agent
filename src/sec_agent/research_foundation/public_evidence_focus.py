"""Exact numbered references in captured, physically paged PDF text."""
from bisect import bisect_right
import re
from urllib.parse import urlsplit


_REFERENCE = re.compile(r"\b(article|section)\s+(\d{1,4}[a-z]?)\b", re.I)


def numbered_pdf_evidence(text, window, query):
    """Return a physical page only when one non-contents heading matches."""
    references = {(kind.lower(), number.lower()) for kind, number in _REFERENCE.findall(query)}
    if len(references) != 1 or not window or not window.page_starts:
        return None
    kind, number = references.pop()
    label = re.compile(rf"(?im)^[ \t]*{kind}[ \t]+{number}(?=[ \t.:\n]|$)([^\n]*)$")
    matches = []
    for m in label.finditer(text):
        if re.search(r"\.{3,}\s*\d+\s*$|[\t ]{5,}\d+\s*$", m[1]):
            continue
        index = bisect_right(window.page_starts, m.start()) - 1
        matches.append((index, m.start()))
    if len(matches) != 1:
        return None
    index, hit = matches[0]
    end = window.page_starts[index + 1] if index + 1 < len(window.page_starts) else len(text)
    return window.first_page + index, hit, min(end, len(text))


def government_budget_intro(url, first_page):
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and (parsed.hostname or '').endswith('.gov.cn')
            and re.fullmatch(r'/attachment/(?:\d+/){1,5}\d+\.pdf', parsed.path)
            and all(term in re.sub(r'\s+', '', first_page) for term in ('预算草案', '一般公共预算')))


def budget_revenue_evidence(text, window, query):
    """Find a uniquely stated draft citywide or city-level revenue total."""
    compact = re.sub(r'\s+', '', query)
    from .official_publication_dates import budget_draft_years
    years = budget_draft_years(compact)
    locality = {label for label in ('全市', '市级') if label in compact}
    if (not window or len(years) != 1 or len(locality) != 1
            or not re.search(r'一般公共预算.{0,10}收入', compact)):
        return None
    pattern = re.compile(rf'{years.pop()}年{locality.pop()}一般公共预算收入[：:为]?[\d,.]+亿元')
    matches = []
    for index, start in enumerate(window.page_starts):
        end = window.page_starts[index + 1] if index + 1 < len(window.page_starts) else len(text)
        if pattern.search(re.sub(r'\s+', '', text[start:end])):
            matches.append((window.first_page + index, start, end))
    return matches[0] if len(matches) == 1 else None
