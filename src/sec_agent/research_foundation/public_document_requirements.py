"""Check exact editions of public decisions and published government guidance."""
from dataclasses import dataclass
from datetime import date, datetime
import re
from urllib.parse import urlsplit


_CIVIL_CASE = re.compile(r'\b(\d{2})\s*-\s*cv\s*-\s*0*(\d{1,6})\b', re.I)
_DOCKET_STAMP = re.compile(
    r'(?im)^\s*Case(?: No\.)?[ \t]+([\w:.-]+)[ \t]+Document[ \t]+(\d+(?:-\d+)?)[ \t]+'
    r'Filed[ \t]+(\d{2}/\d{2}/\d{2}(?:\d{2})?)[ \t]+(?:USDC\b|Page[ \t]+\d+[ \t]+of[ \t]+\d+\b)'
)
_MONTH_DAY = re.compile(r'\b([A-Za-z]+ \d{1,2}),? (20\d{2})\b')
_E_GOV = 'public-comment.e-gov.go.jp'


def federal_pdf_stamp(text):
    """Use a repeated or single matching ECF stamp, not dates cited in prose."""
    rows = set()
    for case, document, value in _DOCKET_STAMP.findall(text):
        try:
            day = datetime.strptime(value, '%m/%d/%Y' if len(value) == 10 else '%m/%d/%y').date()
        except ValueError:
            return None
        rows.add((case.casefold(), document, day))
    return next(iter(rows)) if len(rows) == 1 else None


def _requested_day(query):
    found = set()
    for stamp in _MONTH_DAY.finditer(query):
        value = ' '.join(stamp.groups())
        for format in ('%B %d %Y', '%b %d %Y'):
            try:
                found.add(datetime.strptime(value, format).date())
                break
            except ValueError:
                continue
    return next(iter(found)) if len(found) == 1 else None


@dataclass(frozen=True)
class PublicDocumentRequirement:
    kind: str
    day: date
    key: str
    search_query: str

    def document_day(self, url, text):
        host = urlsplit(url).hostname or ''
        if self.kind == 'federal_court_opinion':
            stamp = federal_pdf_stamp(text)
            case = _CIVIL_CASE.search(stamp[0]) if stamp else None
            header = ' '.join(text[:2600].split())
            if (host.endswith('.gov') and stamp and case and _case_key(case) == self.key
                    and stamp[2] == self.day and re.search(r'\b(?:DISTRICT|APPEALS) COURT\b', header)
                    and re.search(r'\b(?:MEMORANDUM |REDACTED )*OPINION\b', header)):
                return stamp[2]
            return None
        if host != _E_GOV and not (host == 'meti.go.jp' or host.endswith('.meti.go.jp')):
            return None
        cover = ' '.join(text[:600].split())
        issuer = ('総務省' in cover and '経済産業省' in cover
                  or 'Ministry of Internal Affairs and Communications' in cover
                  and 'Ministry of Economy, Trade and Industry' in cover)
        title = re.search(r'AI\s*事業者ガイドライン|AI Guidelines for Business', cover, re.I)
        version = re.search(r'(?:第\s*|Ver(?:sion)?\.?\s*)(\d+(?:\.\d+)+)', cover, re.I)
        if not issuer or not title or not version or version[1] != self.key:
            return None
        if re.search(r'ガイドライン\s*案|\b(?:draft|appendix|outline)\b|別添', cover[:180], re.I):
            return None
        dates = set()
        for y, m, d in re.findall(r'令和\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日', cover[:210]):
            try:
                dates.add(date(2018 + (1 if y == '元' else int(y)), int(m), int(d)))
            except ValueError:
                return None
        if printed := _requested_day(cover[:210]):
            dates.add(printed)
        return self.day if dates == {self.day} else None


def _case_key(case):
    return f'{case[1]}-cv-{int(case[2])}'


def public_document_requirement(query):
    """Derive retrieval hints from an explicit date, case or named edition."""
    day = _requested_day(query)
    if not day:
        return None
    if (case := _CIVIL_CASE.search(query)) and re.search(r'\bfederal court\b.*\bopinion\b', query, re.I):
        key = _case_key(case)
        topic = re.search(r'\bopinion in (?:the )?([^,]{2,90}?)\s+case\b', query, re.I)
        subject = topic[1] + ' ' if topic else ''
        typed = f'{key} {day:%B} {day.day} {day.year} {subject}memorandum opinion'
        sites = '(site:govinfo.gov OR site:uscourts.gov OR site:justice.gov OR site:gov)'
        return PublicDocumentRequirement('federal_court_opinion', day, key, f'{typed} {sites}')
    if re.search(r'\bMETI\b.*\bAI Guidelines for Business\b', query, re.I) and re.search(r'\bPDF\b', query, re.I):
        version = re.search(r'\bVer(?:sion)?\.?\s*(\d+(?:\.\d+)+)', query, re.I)
        if version and not re.search(r'\b(?:draft|appendix|outline)\b', query, re.I):
            hint = f'METI Japan AI Guidelines for Business Version {version[1]} {day:%B} {day.day} {day.year}'
            return PublicDocumentRequirement('japanese_business_guidelines', day, version[1], f'{hint} site:{_E_GOV}')
    return None


class PublicDocumentRefinement:
    """Search first for an exact official document when its identity is explicit."""
    provider_id = 'public_document_refinement'

    def __init__(self, provider, requirement):
        self.provider = provider
        self.requirement = requirement

    async def search(self, request):
        language = request.search_language
        if not language:
            language = 'ja-JP' if self.requirement.kind == 'japanese_business_guidelines' else 'en-US'
        refined = request.model_copy(update={'query':self.requirement.search_query,
                                            'search_language':language})
        hits = await self.provider.search(refined)
        if self.requirement.kind == 'japanese_business_guidelines':
            return sorted(hits,key=lambda hit: urlsplit(hit.url).path != '/pcm/download')
        return hits
