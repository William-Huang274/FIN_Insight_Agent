"""Issuer discovery for dated financial research. Only a read origin can be cited."""

import asyncio
import calendar
from functools import lru_cache
import json
import os
import re
from html import escape
from io import BytesIO
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from connectors.sec_edgar_connector import SecEdgarConnector, SecEdgarConnectorError
from .external_sources import (
    ExternalSourceError,
    FetchedPage,
    ProviderHit,
    _host_in_domains,
)


def cninfo_announcement_id(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != 'static.cninfo.com.cn' or parsed.query:
        return None
    match = re.fullmatch(r'/finalpage/\d{4}-\d{2}-\d{2}/(\d{6,20})\.pdf', parsed.path, re.I)
    return match[1] if match else None


def cninfo_announcement_metadata(payload, pdf_url):
    """Require the publisher's announcement record to name the exact PDF."""
    identifier = cninfo_announcement_id(pdf_url)
    try:
        row = payload['announcement']
        published = row['announcementTime']
        title = row['announcementTitle'].strip()
        if (not identifier or str(row['announcementId']) != identifier
                or '/' + row['adjunctUrl'] != urlsplit(pdf_url).path
                or not title or '\ufffd' in title or type(published) is not int or published <= 0):
            raise ValueError('announcement identity')
        return datetime.fromtimestamp(published/1000, ZoneInfo('Asia/Shanghai')).date(), title
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError) as exc:
        raise ExternalSourceError('cninfo_announcement_identity_unconfirmed') from exc


async def cninfo_publication_for_pdf(pdf_url, guard):
    """Use the public viewer's read-only metadata request for an exact announcement ID."""
    import httpx
    from .public_network import http_options
    identifier = cninfo_announcement_id(pdf_url)
    endpoint = await asyncio.to_thread(guard.validate,
        'https://www.cninfo.com.cn/new/announcement/bulletin_detail')
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(timeout=8, **http_options()) as client:
            async with client.stream('POST', endpoint, params={'announceId':identifier,'flag':'true'},
                    follow_redirects=False, headers={'Origin':'https://www.cninfo.com.cn',
                    'Referer':'https://www.cninfo.com.cn/new/disclosure/detail?announcementId='+identifier}) as response:
                if response.status_code != 200 or 'application/json' not in response.headers.get('Content-Type',''):
                    raise ExternalSourceError('cninfo_announcement_metadata_unavailable')
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 128_000:
                        raise ExternalSourceError('cninfo_announcement_metadata_too_large')
        return cninfo_announcement_metadata(json.loads(data), pdf_url)
    except (TimeoutError, httpx.HTTPError, UnicodeError, ValueError) as exc:
        raise ExternalSourceError('cninfo_announcement_metadata_unavailable') from exc

# Navigation roots, not evidence. Keep dated releases and accession IDs out of this directory.
# Other issuers are resolved from the SEC ticker file and their submissions metadata.
_SITES = {
    "PHM": (
        "PulteGroup",
        "https://www.pultegroup.com/investor-relations/investor-overview/default.aspx",
        "pultegroupinc.com",
    ),
    "LEN": ("Lennar", "https://investors.lennar.com/", ""),
    "DHI": ("D.R. Horton", "https://investor.drhorton.com/", ""),
    "TOL": ("Toll Brothers", "https://investors.tollbrothers.com/", ""),
}
_DISCLOSURE = re.compile(
    r"earnings|results|quarter|\bQ[1-4]\b|\b\d{1,2}[- ]?[A-Z]\b|\b[SF]-\d\b|\b(?:DEF|SC)\s+\d|\bform\b|filing|investor relations|official website|gross margin|net orders|业绩|财报|季报|年报|申报|招股|官网|公司网站|投资者关系",
    re.I,
)
_WEB = re.compile(
    r"investor relations|official website|company website|transcript|earnings call|conference call|interview|官网|公司网站|投资者关系|电话会|实录|访谈",
    re.I,
)
_TICKER_SUBJECT = re.compile(
    r'^(?:\s+|(?=[\u3400-\u9fff]))(?:(?:fiscal\s+)?(?:FY\s*)?20\d{2}\s+)?'
    r'(?:earnings\b|quarter(?:ly)?\b|Q[1-4]\b|(?:10-[KQ]|20-F|40-F|[68]-K)\b|filing\b|'
    r'annual report\b|investor relations\b|official website\b|company website\b|revenue\b|margin\b|'
    r'stock\b|shares\b|财报|业绩|申报|季报|年报|官网|公司网站|收入|毛利|股票)', re.I)
_SUFFIX = re.compile(
    r"\s+(?:incorporated|inc|corp(?:oration)?|company|plc|ltd|pbc|holdings?)\b.*$", re.I
)
_ANNUAL = {"10-K", "10-KT", "20-F", "40-F"}
_PERIODIC = _ANNUAL | {"10-Q", "10-QT"}
_CURRENT = {"8-K", "6-K"}
_EARNINGS = re.compile(r"earnings|results|业绩|财报|净利润|收入", re.I)


def form_base(form):
    return form.removesuffix("/A")


def explicit_forms(query, available):
    """Match actual SEC form labels; retain amendments as separate documents."""
    known = set(available) | _PERIODIC | _CURRENT | {
        "S-1", "S-3", "S-4", "S-8", "F-1", "F-3", "F-4", "F-6",
        "DEF 14A", "DEFA14A", "SC 13D", "SC 13G", "13F-HR", "NPORT-P", "NPORT-NP", "424B4",
    }
    matched = ({'NPORT-P', 'NPORT-NP'} if re.search(r'\bN-PORT\b(?!/A)', query, re.I) else set())
    for form in known:
        if form_base(form).isdigit() and not re.search(r'\bform\s+' + re.escape(form) + r'(?![A-Za-z0-9/])', query, re.I):
            continue
        pattern = re.escape(form).replace(r"\ ", r"\s+")
        if re.search(r"(?<![A-Za-z0-9/-])" + pattern + r"(?![A-Za-z0-9/-])", query, re.I):
            matched.add(form)
    # An explicit amendment request must not fall back to the original.
    for form in list(known):
        if form_base(form).isdigit() and not re.search(r'\bform\s+' + re.escape(form_base(form)) + r'/A\b', query, re.I):
            continue
        if re.search(r"(?<![A-Za-z0-9/-])" + re.escape(form_base(form)) + r"/A(?![A-Za-z0-9/-])", query, re.I):
            matched.add(form_base(form) + "/A")
    return matched


def main_filing_selector(request):
    """Narrow to an explicit periodic main statement and one reporting period."""
    query = request.query
    if (_WEB.search(query) or re.search(r'\b(?:exhibits?|attachments?|appendix|filing index|filing date|filed)\b|'
            r'\bEX[- ]\d|(?:附件|附录|申报日期|提交日期)', query, re.I)
            or (request.include_domains and not _host_in_domains('www.sec.gov', request.include_domains))):
        return None
    forms = explicit_forms(query, ())
    if len(forms) != 1 or form_base(form := next(iter(forms))) not in _PERIODIC:
        return None
    years = set(re.findall(r'(?<!\d)(20\d{2})(?!\d)', query))
    dates = set(re.findall(r'(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)', query))
    if len(years) != 1 or len(dates) > 1 or (not dates and form_base(form) not in _ANNUAL):
        return None
    try:
        period = date.fromisoformat(next(iter(dates))) if dates else None
    except ValueError:
        return None
    return form, int(next(iter(years))), period


def words(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def issuer_words(text):
    # SEC and queries differ in punctuation/spacing of initials (US / U.S.).
    return re.sub(r'\b(?:[a-z] ){1,}[a-z]\b', lambda m: m[0].replace(' ', ''), words(text))


_JURISDICTIONS = set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.lower().split())


def issuer_names(title):
    name = _SUFFIX.sub('', issuer_words(title)).strip()
    names = {name}
    # The SEC ticker directory can flatten a trailing registration tag to
    # "NAME DE". Retain the original name too; never alter the row's CIK/title.
    parts = name.split()
    if len(parts) >= 3 and parts[-1] in _JURISDICTIONS:
        names.add(' '.join(parts[:-1]))
    return names


@lru_cache(maxsize=4)
def _cached_sec_issuer_rows(path, _version):
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(rows, dict):
        return {}
    listed = {}
    for row in rows.values():
        if not isinstance(row, dict):
            continue
        cik, ticker, name = str(row.get('cik_str', '')), row.get('ticker'), row.get('title')
        if (not cik.isascii() or not cik.isdecimal() or len(cik) > 10 or int(cik) <= 0 or
                not isinstance(ticker, str) or not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,11}', ticker) or
                not isinstance(name, str) or not name.strip()):
            continue
        listed.setdefault(str(int(cik)), set()).add((name, ticker))
    return listed


def cached_sec_issuer_names(cik):
    """Read the existing EDGAR directory cache without network or writes."""
    path = Path(os.getenv('FINSIGHT_SEC_CACHE_DIR', 'data/raw_private/sec')) / '_reference' / 'company_tickers.json'
    try:
        stat = path.stat()
    except OSError:
        return ()
    return tuple(sorted(_cached_sec_issuer_rows(path.resolve(), (stat.st_mtime_ns, stat.st_size)).get(cik, ())))


def issuer_matches(rows, query):
    # A bare ticker must immediately qualify a disclosure subject. Include
    # questions that start with a filing date, while excluding common acronyms.
    ticker_query = re.sub(r'\b(?:N-PORT|NPORT-P|NPORT-NP|13F-HR|13F-NT)(?:/A)?\b', ' ', query, flags=re.I)
    subject_tickers = {
        token[0] for token in re.finditer(r'(?<![A-Za-z0-9])[A-Z][A-Z0-9.]{1,9}(?![A-Za-z0-9.])', ticker_query)
        if _TICKER_SUBJECT.match(ticker_query[token.end():])
    } - {"IR", "SEC", "EPS", "FY", "US", "CEO", "CFO", "GAAP", "NYSE", "NASDAQ"}
    normalized = " " + issuer_words(ticker_query) + " "
    matches = []
    for row in rows:
        ticker = row["ticker"]
        # Verified issuer-directory aliases share the SEC ticker row's actual CIK.
        alias = issuer_words(_SITES[ticker][0]) if ticker in _SITES else ""
        matched = [m.span() for name in issuer_names(row['title']) | {alias} if len(name) >= 3
                   for m in re.finditer(r'(?<![a-z0-9])' + re.escape(name) + r'(?![a-z0-9])', normalized)]
        if matched:
            matches.extend((end-start, row, (start,end)) for start,end in matched)
        if (
            query.strip().upper() == ticker
            or re.search(r"\$" + re.escape(ticker) + r"(?![A-Za-z0-9])", query)
            or re.search(r"\b(?:NYSE|NASDAQ|ticker)\s*:?\s*" + re.escape(ticker) + r"(?![A-Za-z0-9])", query, re.I)
            or ticker in subject_tickers
        ):
            matches.append((len(ticker), row, None))
    # A short issuer name nested inside another complete matched name is not
    # a separate mention. Keep independent mentions and explicit ticker matches
    # ambiguous rather than selecting the longest company globally.
    matches = [hit for hit in matches if hit[2] is None or not any(
        other[2] is not None and other[2][0] <= hit[2][0] and hit[2][1] <= other[2][1]
        and other[0] > hit[0] for other in matches)]
    return [hit[1] for hit in sorted(matches, key=lambda hit: hit[0], reverse=True)]


def issuer_match(rows, query):
    matches = issuer_matches(rows, query)
    return matches[0] if len({row["cik_str"] for row in matches}) == 1 else None


def explicit_issuer_match(rows, identity, query):
    identity = identity.strip()
    cik = re.fullmatch(r'(?:CIK\s*:?\s*)?(\d{1,10})', identity, re.I)
    if cik:
        matches = [row for row in rows if int(row["cik_str"]) == int(cik[1])]
    else:
        matches = [row for row in rows if row["ticker"] == identity.lstrip('$').upper()]
        if not matches:
            key = issuer_words(identity)
            matches = [row for row in rows if key and issuer_words(row["title"]) == key]
            if not matches and len(key) >= 3:
                # Match the entire name without a trailing legal form. Do not
                # truncate e.g. "Acme Holdings Europe" to "Acme".
                for row in rows:
                    title = issuer_words(row['title'])
                    suffix = title.removeprefix(key + ' ').split()
                    if not title.startswith(key + ' '):
                        continue
                    if suffix and suffix[-1] in _JURISDICTIONS:
                        suffix.pop()
                    if suffix and all(s in {'incorporated','inc','corp','corporation','company',
                                             'plc','ltd','limited','pbc'} for s in suffix):
                        matches.append(row)
    if len({row["cik_str"] for row in matches}) != 1:
        raise ExternalSourceError('explicit_sec_issuer_unresolved')
    row = matches[0]
    if any(match["cik_str"] != row["cik_str"] for match in issuer_matches(rows, query)):
        raise ExternalSourceError('explicit_sec_issuer_conflicts_with_query')
    return row


def edgar_text(html):
    """SEC financial statements use tables and inline XBRL. Preserve rows and
    adjacent inline text, exclude hidden XBRL, scripts, and styling from quotes."""
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["head", "script", "style", "noscript", "ix:hidden", "ix:header"]):
        node.decompose()
    for node in soup.find_all(style=True):
        if re.search(
            r"(?:^|;)\s*display\s*:\s*none(?:\s*!important)?\s*(?:;|$)",
            (node.attrs or {}).get("style", ""),
            re.I,
        ):
            node.decompose()
    for cell in soup.find_all(["th", "td"]):
        cell.append(" ")
    for block in soup.find_all(["div", "p", "tr", "br", "li", "h1", "h2", "h3"]):
        block.append("\n")
    return "\n".join(
        line for raw in soup.get_text().splitlines() if (line := " ".join(raw.split()))
    )


class CompanySources:
    def __init__(self, user_agent, origin):
        if not user_agent:
            user_agent = os.getenv('SEC_USER_AGENT')
        if not user_agent and os.getenv('FINSIGHT_SEC_CONTACT_EMAIL'):
            from financial_facts.sec_snapshot import SecSnapshotError, sec_user_agent_from_environment
            try:
                user_agent = sec_user_agent_from_environment()
            except SecSnapshotError:
                pass
        self.sec = SecEdgarConnector(user_agent=user_agent) if user_agent else None
        self.origin = origin
        self.tickers = None
        self.submissions = {}
        self.fund_registry = {}
        self.disclosed_sites = {}
        self.annual_checked = set()
        self.history_pages = {}

    async def get(self, url, timeout=10):
        if self.sec is None:
            raise ExternalSourceError("sec_contact_not_configured")
        try:
            return await asyncio.to_thread(
                self.sec.read_public_resource, url, timeout=timeout
            )
        except SecEdgarConnectorError as exc:
            raise ExternalSourceError(exc.reason_code or "sec_transport_error") from exc

    async def submissions_for(self, cik):
        cik = str(cik).zfill(10)
        if cik not in self.submissions:
            raw = await self.get(SecEdgarConnector.SUBMISSIONS_URL_TEMPLATE.format(cik=cik))
            try:
                data = json.loads(raw)
                if int(data['cik']) != int(cik):
                    raise ExternalSourceError('sec_submissions_identity_mismatch')
                if not isinstance(data.get('filings'), dict):
                    raise ValueError('SEC filings')
            except (KeyError, ValueError, TypeError) as exc:
                raise ExternalSourceError('sec_submissions_invalid') from exc
            self.submissions[cik] = data
        return self.submissions[cik]

    async def registration_issuer(self, request):
        """Discover non-ticker registrants in SEC's index, then read submissions.

        Index excerpts are navigation only. Do not choose the issuer of a filing
        merely mentioning the requested company or invent a trading symbol.
        """
        form = re.search(r'\b(?:[SF]-[1348]|424B4)(?:/A)?\b', request.query, re.I)
        if not form:
            return None
        subject = re.sub(r'\bsite:\S+', '', request.query[:form.start()], flags=re.I)
        subject = re.sub(r'\b(?:SEC|EDGAR|form|registration|filing|20\d{2})\b', '', subject, flags=re.I).strip()
        if not subject or len(subject) > 100 or '://' in subject:
            return None
        cutoff = request.run_scope.research_as_of.date().isoformat()
        url = 'https://efts.sec.gov/LATEST/search-index?' + urlencode({
            'q': subject, 'forms': form.group().upper(), 'dateRange': 'custom',
            'startdt': '2001-01-01', 'enddt': cutoff, 'from': 0, 'size': 100})
        data = json.loads(await self.get(url, timeout=20))
        rows = {}
        for hit in data.get('hits', {}).get('hits', []):
            source = hit.get('_source', {})
            filed = source.get('file_date', '')
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', filed) or filed > cutoff:
                continue
            ciks, names = source.get('ciks', []), source.get('display_names', [])
            if len(ciks) != 1 or len(names) != 1 or not str(ciks[0]).isdigit():
                continue
            cik = str(ciks[0]).zfill(10)
            name = re.sub(r'\s*\(CIK\s+\d+\)\s*$', '', names[0]).strip()
            rows[(cik, name)] = dict(title=name, ticker='CIK:' + cik, cik_str=cik)
        return issuer_match(list(rows.values()), subject)

    async def fetch(self, url, *, timeout_seconds):
        if (
            urlsplit(url).netloc == "www.sec.gov"
            and urlsplit(url).path.startswith("/Archives/edgar/data/")
            and self.sec
        ):
            body = await self.get(url, timeout_seconds)
            if body.startswith(b"%PDF-"):
                from pypdf import PdfReader
                try:
                    reader = PdfReader(BytesIO(body))
                    if reader.is_encrypted or len(reader.pages) > 250:
                        raise ExternalSourceError("capture_pdf_not_readable_within_limits")
                    parts, characters = [], 0
                    for page in reader.pages:
                        part = page.extract_text() or ""
                        characters += len(part)
                        if characters > 16_000_000:
                            raise ExternalSourceError("capture_pdf_text_too_large")
                        parts.append(part)
                    text = "\n\n".join(parts)
                except ExternalSourceError:
                    raise
                except Exception as exc:
                    raise ExternalSourceError("sec_pdf_parse_failed") from exc
                if not text.strip():
                    raise ExternalSourceError("sec_pdf_text_unavailable")
                return FetchedPage(final_url=url, extracted_text=text,
                                   content_type="application/pdf", status_code=200)
            html = body.decode("utf-8-sig", errors="replace")
            if urlsplit(url).path.lower().endswith(".txt"):
                return FetchedPage(final_url=url, html="<pre>" + escape(html) + "</pre>",
                                   extracted_text=html, status_code=200, content_type="text/plain")
            return FetchedPage(
                final_url=url,
                html=html,
                extracted_text=edgar_text(html),
                extraction_method="sec_edgar_html",
                status_code=200,
                content_type="text/html",
            )
        return await self.origin.fetch(url, timeout_seconds=timeout_seconds)

    async def lookup(self, request):
        identity = getattr(request, 'issuer', None)
        if not (
            identity or _DISCLOSURE.search(request.query)
            or re.fullmatch(r"[A-Za-z0-9. -]{2,45}", request.query)
            and len(request.query.split()) <= 3
        ):
            return None
        error = None
        try:
            if self.tickers is None:
                self.tickers = list(
                    json.loads(
                        await self.get(SecEdgarConnector.COMPANY_TICKERS_URL)
                    ).values()
                )
        except (ExternalSourceError, ValueError) as exc:
            error = getattr(exc, "code", "sec_directory_invalid")
            if identity:
                raise ExternalSourceError('explicit_sec_issuer_directory_unavailable') from exc
        row = (explicit_issuer_match(self.tickers, identity, request.query) if identity
               else issuer_match(self.tickers or (), request.query))
        if not row:
            try:
                row = await self.registration_issuer(request)
            except (ExternalSourceError, ValueError, TypeError, KeyError) as exc:
                error = getattr(exc, 'code', 'sec_registration_index_invalid')
        if not row and (
            error or any(words(request.query) == words(v[0]) for v in _SITES.values())
        ):
            local = issuer_match(
                [dict(title=v[0], ticker=k, cik_str=k) for k, v in _SITES.items()],
                request.query,
            )
            if not local:
                return None
            row = dict(local, cik_str=None)
        if not row:
            return None
        ticker = row["ticker"]
        site = _SITES.get(ticker)
        data = {}
        if row["cik_str"]:
            cik = str(row["cik_str"]).zfill(10)
            try:
                data = await self.submissions_for(cik)
            except (ExternalSourceError, ValueError, KeyError) as exc:
                data = {}
                error = getattr(exc, "code", "sec_submissions_invalid")
        roots = [site[1]] if site else []
        for key in ("investorWebsite", "website"):
            u = data.get(key, "")
            if u and "://" not in u:
                u = "https://" + u
            if (
                u
                and urlsplit(u).scheme == "https"
                and urlsplit(u).hostname
                and not urlsplit(u).username
            ):
                roots.append("https://" + urlsplit(u).netloc + "/")
        evidence = {
            root: "host_issuer_directory"
            if site and root == site[1]
            else "sec_submissions_metadata"
            for root in roots
        }
        for root, filing in self.disclosed_sites.get(ticker, {}).items():
            roots.append(root)
            evidence[root] = filing
        issuer = Issuer(
            ticker, data, list(dict.fromkeys(roots)), site[2] if site else "", error
        )
        issuer.evidence = evidence
        await self.load_history(issuer, request)
        if not roots and data and ticker not in self.annual_checked and not main_filing_selector(request):
            # An issuer's dated 10-K often identifies its corporate and IR sites even
            # when the corresponding SEC submissions metadata fields are blank.
            recent = data.get("filings", {}).get("recent", {})
            cutoff = request.run_scope.research_as_of.date().isoformat()
            row = next(
                (
                    i
                    for i, form in enumerate(recent.get("form", []))
                    if form_base(form) in _ANNUAL and recent["filingDate"][i] <= cutoff
                ),
                None,
            )
            if row is not None:
                url = SecEdgarConnector._build_filing_url(
                    data["cik"],
                    recent["accessionNumber"][row],
                    recent["primaryDocument"][row],
                )
                try:
                    html = await self.get(url)
                    self.learn_websites(issuer, html, url)
                    self.annual_checked.add(ticker)
                except ExternalSourceError:
                    pass  # General web discovery still works without verified corporate domains.
        return issuer

    async def load_history(self, issuer, request):
        """Read only submission pages overlapping the requested publication window.

        SEC's recent array is not the full history. Pages remain cached once; an
        unavailable page is reported independently of successful recent records.
        """
        cutoff = request.run_scope.research_as_of.date()
        year = re.search(r"(?<!\d)(20\d{2})(?!\d)", request.query)
        start = request.start_published_date or date(int(year[1]) - 1 if year else cutoff.year - 1, 1, 1)
        end = min(request.end_published_date or cutoff, cutoff)
        for page in issuer.data.get("filings", {}).get("files", []):
            name = page.get("name", "")
            try:
                first, last = date.fromisoformat(page["filingFrom"]), date.fromisoformat(page["filingTo"])
            except (KeyError, ValueError):
                issuer.history_failures.append({"stage":"submissions_history", "reason":"sec_history_date_invalid"})
                continue
            if first > end or last < start:
                continue
            if not re.fullmatch(r"CIK" + str(issuer.data["cik"]).zfill(10) + r"-submissions-\d+\.json", name):
                issuer.history_failures.append({"stage":"submissions_history", "reason":"sec_history_identity_invalid"})
                continue
            url = SecEdgarConnector.SUBMISSIONS_FILE_URL_TEMPLATE.format(file_name=name)
            try:
                if name not in self.history_pages:
                    values = json.loads(await self.get(url))
                    keys = ("form", "filingDate", "accessionNumber", "primaryDocument")
                    if not all(isinstance(values.get(k), list) for k in keys) or len({len(values[k]) for k in keys}) != 1:
                        raise ExternalSourceError("sec_history_invalid")
                    self.history_pages[name] = values
                issuer.history.append(self.history_pages[name])
            except (ExternalSourceError, ValueError) as exc:
                issuer.history_failures.append({"stage":"submissions_history", "url":url,
                                               "reason":getattr(exc,"code","sec_history_invalid")})

    def learn_websites(self, issuer, html, filing_url):
        # Only an explicit self-identification in a dated SEC original counts.
        # Emails, suppliers, analysts and generic investor-hosting domains do not.
        text = " ".join(BeautifulSoup(html, "html.parser").stripped_strings)
        pattern = (
            r"(?:our|company['’]s|corporate|investor relations) (?:website|web site)(?: address)?"
            r"(?: (?:is at|at|is))?[,: ]+((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,})"
        )
        for value in re.findall(pattern, text, re.I):
            host = urlsplit(value if "://" in value else "https://" + value).hostname
            if not host or not re.fullmatch(
                r"[a-z0-9.-]+\.[a-z]{2,}", host.rstrip("."), re.I
            ):
                continue
            host = host.rstrip(".")
            root = "https://" + host + "/"
            if host.removeprefix("www.") not in issuer.domains:
                issuer.roots.append(root)
                issuer.domains += (host.removeprefix("www."),)
                issuer.evidence[root] = filing_url
                self.disclosed_sites.setdefault(issuer.ticker, {})[root] = filing_url


class Issuer:
    def __init__(self, ticker, data, roots, alias, error):
        self.ticker, self.data, self.roots, self.error = ticker, data, roots, error
        self.evidence = {}
        self.history = []
        self.history_failures = []
        self.domains = tuple(
            dict.fromkeys(
                [urlsplit(u).hostname.removeprefix("www.") for u in roots]
                + ([alias] if alias else [])
            )
        )

    def filings(self, request, *, required_forms=None):
        recent = self.data.get("filings", {}).get("recent", {})
        cutoff = request.run_scope.research_as_of.date()
        q = request.query
        quarter = re.search(
            r"\bQ([1-4])\b|\b(first|second|third|fourth)\s+(?:fiscal\s+)?quarter|([一二三四1234])季",
            q,
            re.I,
        )
        number = None
        if quarter:
            token = next(s for s in quarter.groups() if s).lower()
            number = {
                "first": 1,
                "second": 2,
                "third": 3,
                "fourth": 4,
                "一": 1,
                "二": 2,
                "三": 3,
                "四": 4,
            }.get(token)
            if number is None:
                number = int(token)
        year_match = re.search(r"(?<!\d)(20\d{2})(?!\d)", q)
        fiscal_years = set(re.findall(r'\b(?:FY\s*|fiscal\s+(?:year\s+)?)(20\d{2})\b', q, re.I))
        year = (int(next(iter(fiscal_years))) if len(fiscal_years) == 1
                else int(year_match[1]) if year_match else cutoff.year)
        end = self.data.get("fiscalYearEnd", "")
        period = None
        if number and re.fullmatch(r"\d{4}", end):
            month = int(end[:2])
            if 1 <= month <= 12:
                ordinal = year * 12 + month - 1 - (4 - number) * 3
                y, m = divmod(ordinal, 12)
                period = date(y, m + 1, calendar.monthrange(y, m + 1)[1])
        records = {}
        for chunk in [recent, *self.history]:
            for i, form in enumerate(chunk.get("form", [])):
                row = {k: v[i] for k, v in chunk.items() if isinstance(v, list) and i < len(v)}
                records.setdefault(row.get("accessionNumber"), row)
        if required_forms is None:
            required_forms = explicit_forms(q, [r["form"] for r in records.values()])
        rows = []
        for row in records.values():
            form = row["form"]
            base = form_base(form)
            allowed = (form in required_forms or base in required_forms) if required_forms else base in _PERIODIC | _CURRENT
            if not allowed:
                continue
            filed = date.fromisoformat(row["filingDate"])
            if filed > cutoff:
                continue
            report = date.fromisoformat(row["reportDate"]) if row.get("reportDate") else None
            if request.start_published_date and filed < request.start_published_date:
                continue
            if request.end_published_date and filed > request.end_published_date:
                continue
            if period:
                if base in _CURRENT and not period <= filed <= period + timedelta(
                    days=100
                ):
                    continue
                if base in _PERIODIC and (report is None or abs((report - period).days) > 8):
                    continue
            elif year_match and (report or filed).year != year and filed.year != year:
                continue
            if base == "8-K" and not required_forms and _EARNINGS.search(q) and "2.02" not in [
                item.strip() for item in row.get("items", "").split(",")
            ]:
                continue
            rows.append(
                (
                    form,
                    filed,
                    report,
                    row["accessionNumber"],
                    row["primaryDocument"],
                )
            )
        return sorted(rows, key=lambda r: (r[1], form_base(r[0]) in _CURRENT), reverse=True)


class FilingSearch:
    provider_id = "sec_edgar_filings"

    def __init__(self, issuer, sources, *, main_selection=None):
        self.issuer, self.sources = issuer, sources
        self.main_selection = main_selection
        self.dates = {}
        self.failures = list(issuer.history_failures)
        self.documents = []
        self.indexes = []
        self.exact_earnings_exhibits = False

    async def search(self, request):
        if self.issuer.error:
            raise ExternalSourceError(self.issuer.error)
        hits = []
        cik = str(int(self.issuer.data["cik"]))
        rows = self.issuer.filings(request)
        if self.main_selection:
            form, year, period = self.main_selection
            rows = [row for row in rows if row[0] == form and row[2] is not None
                    and row[2].year == year and (period is None or row[2] == period)]
        wants_holdings = bool(re.search(r'\b(?:information table|holdings|portfolio holdings)\b|持仓|持倉',
                                        request.query, re.I))
        exact = earnings_release_filing(request.query, rows)
        if exact:
            rows = [exact]
        if len(rows) > 8:
            self.failures.append({"stage":"filing_selection", "reason":"sec_candidates_windowed",
                                  "available":len(rows), "returned_filings":8,
                                  "next_step":"Narrow publication dates or request a specific SEC form; results are not exhaustive."})
        for form, filed, report, accession, doc in rows[:8]:
            if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not re.fullmatch(
                r"[\w.-]+(?:/[\w.-]+)*", doc
            ) or any(p in {".", ".."} for p in doc.split("/")):
                continue
            url = SecEdgarConnector._build_filing_url(cik, accession, doc)
            filing_root = f"{SecEdgarConnector.ARCHIVES_BASE_URL}/{cik}/{accession.replace('-', '')}/"

            def add(target, title):
                self.dates[target] = filed
                hits.append(
                    ProviderHit(
                        url=target,
                        title=f"{self.issuer.ticker} {title} · {filed}",
                        published_at=filed.isoformat(),
                    )
                )

            # Annual/registration reports carry the primary argument in their
            # main document. Certifications must not outrank the annual report.
            holdings = wants_holdings and form_base(form) == '13F-HR'
            if form_base(form) not in _CURRENT and not holdings:
                add(url, form + " · report date " + (report.isoformat() if report else "not provided"))
            if self.main_selection:
                continue
            if form_base(form) in _CURRENT | _ANNUAL or explicit_forms(request.query, [form]):
                index = urljoin(filing_root, accession + "-index.htm")
                try:
                    html = await self.sources.get(index)
                    soup = BeautifulSoup(html, "html.parser")
                    self.indexes.append({'url':index,'form':form,'accession':accession,
                                         'filed':filed.isoformat(),'role':'complete_filing_directory'})
                    for tr in soup.select("table.tableFile tr"):
                        cells = tr.find_all("td")
                        if len(cells) < 4:
                            continue
                        kind = cells[3].get_text(strip=True)
                        description = cells[1].get_text(" ",strip=True)
                        anchor = cells[2].find("a", href=True)
                        if anchor:
                            href = urljoin(index, anchor["href"])
                            if href.startswith(
                                filing_root
                            ) and not any(p in {".", ".."} for p in urlsplit(href).path.split("/")):
                                # Images and machine XBRL sidecars remain reachable
                                # via the complete index; don't flood each answer
                                # with their often hundreds of navigation entries.
                                information_table = form_base(form) == '13F-HR' and kind.upper() == 'INFORMATION TABLE'
                                if kind == form or information_table or (kind.startswith('EX-') and not kind.startswith('EX-101')):
                                    self.documents.append({'url':href, 'form':form, 'document_type':kind,
                                        'description':description, 'accession':accession,
                                        'filed':filed.isoformat(), 'index_url':index,
                                        'role':'navigation_only',
                                        'readable_format':href.lower().endswith(('.htm','.html','.txt','.pdf','.xml'))})
                                if holdings and information_table and href.lower().endswith(('.htm','.html','.xml')):
                                    add(href, f"{form} information table · report date {report or 'not provided'}")
                                if re.fullmatch(r"EX-(?:99|13)(?:\.\d+)?", kind, re.I) and href.lower().endswith(('.htm','.html','.txt','.pdf')):
                                    add(href, form + " " + kind + " · " + description[:200])
                except ExternalSourceError as exc:
                    self.failures.append(
                        {"stage": "filing_index", "url": index, "reason": exc.code}
                    )
            if exact and hits:
                self.exact_earnings_exhibits = True
                continue
            if form_base(form) in _CURRENT or holdings:
                add(url, form + " · report date " + (report.isoformat() if report else "not provided"))
        return hits


def earnings_release_filing(query, filings):
    """Use one quarterly 8-K only when the question identifies its release month."""
    if (_WEB.search(query) or explicit_forms(query, ())
            or not _EARNINGS.search(query) or not re.search(r'(?:\bFY\s*|\bfiscal\s+)(?:20\d{2})\b', query, re.I)
            or not re.search(r'\bQ[1-4]\b|\b(?:first|second|third|fourth)\s+(?:fiscal\s+)?quarter',
                             query, re.I)
            or re.search(r'\b(compare|versus|transcript|interview|call)\b|对比|同比比较', query, re.I)):
        return None
    months = {name.casefold(): number for number, name in enumerate(calendar.month_name) if number}
    stamps = {(int(year), months[name.casefold()])
              for name, year in re.findall(r'\b([A-Za-z]+)\s+(20\d{2})\b', query)
              if name.casefold() in months}
    if len(stamps) != 1:
        return None
    release_month = stamps.pop()
    selected = [row for row in filings if row[0] == '8-K' and (row[1].year, row[1].month) == release_month]
    return selected[0] if len(selected) == 1 else None


class WebsiteSearch:
    """Keep the provider's result order, but enforce the issuer domain locally."""

    def __init__(self, provider, domains, *, official=False):
        self.provider = provider
        self.domains = domains
        self.official = official
        self.provider_id = ("official_site_" if official else "issuer_site_") + provider.provider_id

    async def search(self, request):
        scoped = request.model_copy(update={"include_domains": self.domains})
        if (
            self.provider.provider_id != "exa_hosted_mcp_web_search"
            and not getattr(self.provider, "filters_discovery_domains", False)
            and "site:" not in request.query
        ):
            # Keep the query intact. Use the primary corporate domain for engines
            # which accept only text operators rather than a domain field.
            sites = [f"site:{domain}" for domain in self.domains
                     if not any(domain != parent and domain.endswith('.' + parent) for parent in self.domains)]
            constraint = " OR ".join(sites) if self.official else f"site:{self.domains[0]}"
            scoped = scoped.model_copy(update={"query": f"{request.query} ({constraint})"
                if self.official and len(sites) > 1 else f"{request.query} {constraint}"})
        hits = await self.provider.search(scoped)
        if self.official:
            # ExternalSourceDiscovery applies the original explicit domains
            # and retains each rejection in the execution receipt.
            return hits
        return [
            h
            for h in hits
            if _host_in_domains(urlsplit(h.url).hostname or "", self.domains)
        ]
