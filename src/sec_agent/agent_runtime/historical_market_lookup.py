"""Source-bound exact-date lookups for fund duration and Chinese bond references."""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from itertools import islice
from hashlib import sha256
import re
import unicodedata
from urllib.parse import urlsplit

from sec_agent.research_foundation.external_sources import (
    ExternalSourceError, FetchedPage, PDFWindow, PublicURLGuard, StaticHTTPPageFetcher,
)
from sec_agent.research_foundation.published_financial_records import _pdf_first_pages
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest


# Listing identities established from both official notices, independent of price dates.
# Other codes may be resolved from original listing notices by the same lookup.
_LISTINGS = {
    "2500001": ("25超长特别国债01", "019775",
        "https://www.chinamoney.org.cn/chinese/ltss1/20250428/3100455.html",
        "https://static.sse.com.cn/disclosure/bond/announcement/bookentry/c/new/2025-04-24/019775_20250424_9RYF.pdf"),
    "2500002": ("25超长特别国债02", "019776",
        "https://www.chinamoney.com.cn/chinese/ltss1/20250626/3140941.html",
        "https://static.sse.com.cn/disclosure/bond/announcement/bookentry/c/new/2025-04-24/019776_20250424_5AIL.pdf"),
}
_FUND_HOSTS = ("vanguard.com", "ishares.com", "blackrock.com", "naganosec.co.jp", "brightdirections.com", "cognisgrp.com")
_FUND_NAMES = {"BND": "Vanguard Total Bond Market ETF", "AGG": "iShares Core U.S. Aggregate Bond ETF",
               "IUSB": "iShares Core Universal USD Bond ETF"}
_PUBLISHER_FACTSHEETS = {
    "BND": "https://fund-docs.vanguard.com/FA0928_MX.pdf?product-type=ETF",
    "AGG": "https://www.ishares.com/us/literature/fact-sheet/agg-ishares-core-u-s-aggregate-bond-etf-fund-fact-sheet-en-us.pdf",
    "IUSB": "https://www.ishares.com/us/literature/fact-sheet/iusb-ishares-core-universal-usd-bond-etf-fund-fact-sheet-en-us.pdf",
}
# Public original-document locators. The values and observation dates are read
# and verified from the documents at request time.
_FUND_ARCHIVE = {
    ("BND", date(2025, 3, 31)): "https://brightdirections.com/wp-content/uploads/bnd-fact.pdf",
    ("BND", date(2025, 12, 31)): "https://naganosec.co.jp/wp/wp-content/themes/naganosec/pdf/etf-etn/bnd.pdf",
}
_CHINA_FUND_HOSTS = ("chinaamc.com", "huaan.com.cn", "dbfund.com.cn", "cninfo.com.cn")
_COLLATERAL_REPORTS = {
    date(2025, 6, 30): (
        "https://www.huaan.com.cn/upload2010/2025/08/29/164020597_96137456-a10c-3337-a547-632af07ee1a9.pdf",
    ),
}
_CFETS = ("chinamoney.com.cn", "chinamoney.org.cn")
_SSE = ("sse.com.cn",)
_DAY = r"(?:20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)"
_INTERBANK = re.compile(r"银行间|銀行間|\binterbank\b|\b[0-9]{6,12}\.IB\b", re.I)
_PRICE = re.compile(r"成交|估值|价格|收盘|\b(?:trades?|valuation|price|close)\b", re.I)
_DURATION = re.compile(r"\bduration\b|久期", re.I)
_DATE_WORD = r"[A-Za-z]+ \d{1,2},? 20\d{2}"
_TICKER = r"[A-Z]{2,5}"
_FUND_ACRONYMS = {"ETF", "FUND", "USD", "NAV", "SEC", "US", "THE", "AND", "AS", "ON", "OF", "FOR",
                  "WHAT", "WAS", "YRS", "YEARS", "AVERAGE"}
_MONEY = r"\d+(?:,\d{3})*(?:\.\d+)?"


def _one(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def _compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _flat(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _host_allowed(url, domains):
    target = urlsplit(url)
    host = target.hostname or ""
    return target.scheme == "https" and any(host == domain or host.endswith("." + domain) for domain in domains)


def _request(query, days):
    if len(days) != 1 or re.search(r"https?://|\bsite:", query, re.I):
        return None
    day, = days
    if _INTERBANK.search(query) and _PRICE.search(query):
        codes = set(re.findall(r"(?<!\d)\d{6,12}(?!\d)", query.replace(day.isoformat(), "")))
        if len(codes) == 1:
            return "interbank_bond_reference", codes.pop(), day
    if _DURATION.search(query):
        named = [symbol for symbol, name in _FUND_NAMES.items() if name.lower() in query.lower()]
        symbols = set(re.findall(rf"(?<![A-Za-z0-9]){_TICKER}(?![A-Za-z0-9])", query)) - _FUND_ACRONYMS
        symbol = _one(symbols | set(named))
        if symbol and (symbol in _FUND_NAMES or re.search(r"\b(?:ETF|fund)\b|基金", query, re.I)):
            return "fund_duration", symbol, day
    return None


class _FactSheetFetcher(StaticHTTPPageFetcher):
    @staticmethod
    def _decode(body, final_url, status_code, content_type, maximum_response_bytes, *, pdf_page=None):
        if pdf_page != 1 or not body.startswith(b"%PDF-"):
            return StaticHTTPPageFetcher._decode(body, final_url, status_code, content_type,
                                                 maximum_response_bytes, pdf_page=pdf_page)
        from pypdfium2 import PdfiumError

        try:
            pages, text = _pdf_first_pages(bytes(body), 1)
        except PdfiumError as exc:
            raise ExternalSourceError("capture_pdf_not_readable_within_limits") from exc
        if not 1 <= pages <= 2000 or len(text) > maximum_response_bytes:
            raise ExternalSourceError("capture_pdf_outside_limits")
        window = PDFWindow(first_page=1, last_page=1, page_count=pages,
                           original_sha256=sha256(body).hexdigest(), page_starts=(0,))
        return FetchedPage(final_url=final_url, extracted_text=text.strip(), status_code=status_code,
                           content_type="application/pdf", pdf_window=window)


class _Sources:
    def __init__(self, reader, scope):
        self.reader = reader
        self.scope = scope
        self.attempts = []

    async def get(self, operation, **params):
        try:
            async with asyncio.timeout(18):
                response = await self.reader(request=SourceDocumentRequest(
                    source_space="web", operation=operation, **params),
                    branch_id="conversation", run_scope=self.scope)
        except (ExternalSourceError, TimeoutError, ValueError) as exc:
            self.attempts.append({"operation": operation, "status": "tool_failure",
                                  "reason": getattr(exc, "code", type(exc).__name__)})
            return ()
        receipt = response.execution_receipt
        self.attempts.append({"operation": operation, "matches": response.total_matches,
                              "status": receipt.status if receipt else None,
                              "receipt_sha256": response.source_snapshot_sha256})
        return response.items

    async def search(self, query, domains=()):
        return await self.get("search", query=query, include_domains=domains, limit=7)

    async def read(self, candidate, *, page=None, chars=6000, offset=0):
        rows = await self.get("read", document_id=candidate["document_id"],
                              pdf_page=page, max_characters=chars, offset=offset)
        return next((row for row in rows if row.get("result_state") == "source_bound_passage"), None)

    async def original_pdf(self, url, domains, *, page=None):
        # A dated task may use its admitted reader. A newly observed static
        # copy without a verified issue date cannot extend a historical cutoff.
        if self.scope.research_as_of.date() < datetime.now(timezone.utc).date():
            return None
        if not _host_allowed(url, domains):
            return None
        fetcher = _FactSheetFetcher(guard=PublicURLGuard(), maximum_response_bytes=6_000_000)
        try:
            original = await fetcher.fetch(url, timeout_seconds=10, pdf_page=page)
        except (ExternalSourceError, ValueError, TimeoutError) as exc:
            self.attempts.append({"operation": "fetch_original_pdf", "status": "tool_failure",
                                  "source_url": url, "reason": getattr(exc, "code", type(exc).__name__)})
            return None
        if not original.pdf_window or not _host_allowed(original.final_url, domains):
            return None
        self.attempts.append({"operation": "fetch_original_pdf", "status": "ok",
                              "source_url": original.final_url,
                              "original_sha256": original.pdf_window.original_sha256})
        return original


def _copy_record(original, page, passage):
    return {"source_url": original.final_url, "source_locator": {
        "source_url": original.final_url, "pdf_page": page,
        "original_sha256": original.pdf_window.original_sha256,
        "content_sha256": sha256(passage.encode()).hexdigest()},
        "result_state": "verified_public_pdf_fields", "passage": passage,
        "publication_date": None, "pdf_page": page}


def _duration(passage, code, day, requested_kind):
    text = _flat(passage)
    # Publisher names and ticker must be bound on the fact sheet itself.
    vanguard_name = _FUND_NAMES["BND"]
    if code == "BND" and re.match(rf"(?:Vanguard[® ]*)?{re.escape(vanguard_name)}\s*\|?\s*BND\b", text, re.I):
        edition = re.search(rf"\bAs of ({_DATE_WORD})", text[:450], re.I)
        durations = re.findall(r"\bAverage duration(?:\s*5)?\s+(\d+\.\d+) years\s+(\d+\.\d+) years", text, re.I)
        if not edition or len(durations) != 1 or "Aggregate Float Adjusted Index" not in text:
            return None
        kind = "average_duration"
        value, benchmark = durations[0]
    else:
        if not re.match(rf"{re.escape(code)}\s+iShares\b", text, re.I):
            return None
        edition = re.search(rf"\bFact Sheet as of ({_DATE_WORD})", text[:450], re.I)
        durations = re.findall(r"\bEffective Duration\s*:\s*(\d+(?:\.\d+)?)\s+yrs\b", text, re.I)
        if not edition or len(durations) != 1:
            return None
        kind = "effective_duration"
        value, = durations
        benchmark = None
    try:
        observed = datetime.strptime(edition[1].replace(",", ""), "%B %d %Y").date()
    except ValueError:
        return None
    if observed != day or (requested_kind and requested_kind != kind):
        return None
    result = {"record_role": "fund_" + kind, "fund_symbol": code, "observation_date": day.isoformat(),
              "value": value, "unit": "years", "pdf_page": 1}
    if benchmark is not None:
        result["benchmark_average_duration_years"] = benchmark
    return result


async def _fund(sources, query, code, day):
    formatted = f"{day:%B} {day.day}, {day.year}"
    product = _FUND_NAMES.get(code, code)
    kind = ("effective_duration" if re.search(r"effective duration|有效久期", query, re.I)
            else "average_duration" if re.search(r"average duration|平均久期", query, re.I) else None)
    locator = _FUND_ARCHIVE.get((code, day)) or _PUBLISHER_FACTSHEETS.get(code)
    if locator:
        original = await sources.original_pdf(locator, _FUND_HOSTS, page=1)
        if original and (record := _duration(original.extracted_text, code, day, kind)):
            return {"status": "ok", "items": [{**_copy_record(original, 1, original.extracted_text), **record}]}

    candidates = await sources.search(f'{code} {product} fact sheet "As of {formatted}"')
    examined = set()
    async def read_candidates(rows):
        approved = [x for x in rows if x.get("document_id") not in examined and
                    _host_allowed(x.get("source_url", ""), _FUND_HOSTS) and
                    urlsplit(x["source_url"]).path.lower().endswith(".pdf")]
        for candidate in approved[:4]:
            examined.add(candidate["document_id"])
            original = await sources.read(candidate, page=1)
            if not original or not _host_allowed(original.get("source_url", ""), _FUND_HOSTS):
                continue
            if record := _duration(original["passage"], code, day, kind):
                return {**original, **record}
        return None

    record = await read_candidates(candidates)
    if record is None:
        # Source domains restrict the second search without relaxing ticker/date
        # verification. A rotating PDF can still be returned as the wrong edition.
        record = await read_candidates(await sources.search(
            f'{code} {product} fund fact sheet {formatted} duration', _FUND_HOSTS))
    return {"status": "ok" if record else "requested_snapshot_unavailable",
            "items": [record] if record else []}


async def _listing(sources, code):
    if code in _LISTINGS:
        name, symbol, cfets_url, sse_url = _LISTINGS[code]
        return {"bond_name": name, "exchange_security_code": symbol,
                "interbank_listing_url": cfets_url, "exchange_listing_url": sse_url}

    bank = await sources.search(f"{code} 债券上市流通公告 证券代码", _CFETS)
    for candidate in bank[:3]:
        original = await sources.read(candidate)
        if not original or not _host_allowed(original.get("source_url", ""), _CFETS):
            continue
        flattened = _flat(original["passage"])
        name = re.search(r"证券名称\s*[:：]?\s*(.{4,75}?)\s*证券简称", flattened)
        short_name = re.search(rf"证券简称\s*[:：]?\s*(\S+)\s+证券代码\s*[:：]?\s*{code}(?!\d)", flattened)
        if not (name and short_name and "上市流通" in flattened):
            continue
        exchange = await sources.search(f'{_compact(name[1])} 上市交易 通知 证券代码', _SSE)
        for row in exchange[:3]:
            if not urlsplit(row["source_url"]).path.lower().endswith(".pdf"):
                continue
            notice = await sources.read(row, page=1)
            if not notice or not _host_allowed(notice.get("source_url", ""), _SSE):
                continue
            text = _compact(notice["passage"])
            symbol = _one(re.findall(r"证券代码为?[“：:]?(\d{6})(?!\d)",text))
            if symbol and _compact(name[1]) in text and "上海证券交易所" in text and "上市交易" in text:
                return {"bond_name": short_name[1], "exchange_security_code": symbol,
                        "interbank_listing_url": original["source_url"], "exchange_listing_url": notice["source_url"]}
        return {"bond_name": short_name[1], "interbank_listing_url": original["source_url"]}
    return {}


async def _exchange_close(aktools, listing, day):
    if not (symbol := listing.get("exchange_security_code")):
        return {"status": "exchange_listing_unverified"}
    if aktools is None:
        return {"status": "provider_not_configured"}
    # Read the provider's date-ordered history in its existing bounded pages.
    for offset in range(0, 1000, 100):
        try:
            async with asyncio.timeout(16):
                _, receipt = await aktools.coroutine(operation="data", interface="bond_zh_hs_daily",
                    parameters={"symbol": f"sh{symbol}"}, offset=offset, limit=100)
        except TimeoutError:
            return {"status": "provider_timeout"}
        if receipt.get("status") != "ok":
            return {"status": receipt.get("status", "provider_error")}
        data = receipt.get("result") or {}
        rows = data.get("rows", ())
        dates = [str(row.get("date", ""))[:10] for row in rows]
        target = day.isoformat()
        matches = [row for row in rows if str(row.get("date", ""))[:10] == target]
        if matches:
            if len(matches) != 1 or matches[0].get("close") is None:
                return {"status": "ambiguous_provider_observation"}
            return {"status": "ok", "record_role": "exchange_close", "market": "SSE",
                    "security_code": symbol, "observation_date": target, "value": matches[0]["close"],
                    "unit": "provider_close_price", "provider": "AKTools/Sina",
                    "source_url": f"https://money.finance.sina.com.cn/bond/quotes/sh{symbol}.html",
                    "captured_at": receipt.get("captured_at")}
        if not rows or target < dates[0] or target <= dates[-1] or offset + len(rows) >= data.get("total_rows", offset + len(rows)):
            return {"status": "no_exact_observation"}
    return {"status": "provider_history_search_limit"}


def _collateral(passage, code, day):
    # Require the actual report-period and the bank-market repo table. The
    # intervening dates on data rows are repo maturities, not valuation dates.
    compact = _compact(passage)
    match = re.search(r"银行间市场债券正回购(.{0,450}?)期末估值单价", compact)
    digits = rf"{day.year}年0?{day.month}月0?{day.day}日"
    if not match or not re.search(digits, match[1]):
        return None
    tail = compact[match.end():].split("交易所市场债券正回购", 1)[0][:8500]
    # Whitespace from the PDF separates three numeric columns; keep it.
    flattened = _flat(passage)
    heading = re.search(r"期末估值单\s*价", flattened)
    start = heading.end() if heading else 0
    wanted = re.compile(
        rf"(?<!\d){code}(?!\d)\s+(.{{2,60}}?)\s+({_DAY})\s+({_MONEY})\s+({_MONEY})\s+({_MONEY})(?![\d,.])")
    matches = []
    for row in wanted.finditer(flattened[start:]):
        name, maturity, value, quantity, amount = row.groups()
        if code + _compact(name) + _compact(maturity) not in tail:
            continue
        price, size, total = (Decimal(part.replace(",", "")) for part in (value, quantity, amount))
        if size > 0 and abs(total / size - price) <= Decimal("0.01"):
            matches.append((name, value, quantity, amount))
    return _one(matches)


async def _fund_reference(sources, code, day, name):
    for url in _COLLATERAL_REPORTS.get(day, ()):
        original = await sources.original_pdf(url, _CHINA_FUND_HOSTS)
        if not original or not (values := _collateral(original.extracted_text, code, day)):
            continue
        bond_name, value, quantity, total = values
        text = original.extracted_text
        row = re.search(rf"(?<!\d){code}(?!\d)\s+{re.escape(bond_name[:2])}[^\d]{{0,50}}\d", text)
        if not row:
            continue
        window = original.pdf_window
        page = window.first_page + sum(offset <= row.start() for offset in window.page_starts) - 1
        quoted = text[max(0, row.start()-850):row.start()+340]
        return {**_copy_record(original, page, quoted), **_valuation(code, day, values)}

    query = f'{code} {name} {day.year}年 {day.month}月{day.day}日 银行间市场债券正回购 期末估值单价 基金报告'
    terms = await sources.search(query)
    eligible = (x for x in terms if _host_allowed(x["source_url"], _CHINA_FUND_HOSTS)
                and urlsplit(x["source_url"]).path.lower().endswith(".pdf"))
    for candidate in islice(eligible, 4):
        original = await sources.read(candidate, chars=80000)
        if (not original or not original.get("source_locator", {}).get("pdf_window") or
                not _host_allowed(original["source_url"], _CHINA_FUND_HOSTS)):
            continue
        if values := _collateral(original["passage"], code, day):
            bond_name, value, quantity, total = values
            quote = re.search(rf"(?<!\d){code}(?!\d)\s+{re.escape(bond_name[:2])}", original["passage"])
            if quote:
                focused = await sources.read(candidate, chars=4200, offset=max(0, quote.start()-850))
                if focused and focused["source_locator"]["capture_receipt_digest"] == original["source_locator"]["capture_receipt_digest"]:
                    original = focused
            core = {key: original[key] for key in ("title", "source_url", "document_id", "passage_id", "passage",
                "content_sha256", "source_locator", "writer_citable", "result_state") if key in original}
            return {**core, **_valuation(code, day, values)}
    return {"status": "no_verified_same_day_fund_disclosure"}


def _valuation(code, day, values):
    bond_name, value, quantity, total = values
    return {"status": "ok", "record_role": "fund_disclosed_collateral_valuation",
            "market": "interbank_repo_collateral", "observation_date": day.isoformat(),
            "security_code": code, "bond_name_in_report": bond_name, "value": value,
            "unit": "CNY_per_bond", "quantity_bonds": quantity, "valuation_total_cny": total}


async def _bond(sources, aktools, code, day):
    listing = await _listing(sources, code)
    exchange, disclosure = await asyncio.gather(
        _exchange_close(aktools, listing, day),
        _fund_reference(sources, code, day, listing.get("bond_name", "")),
    )
    return {"status": "partial_reference" if "ok" in (exchange["status"], disclosure["status"])
            else "requested_observation_unavailable",
            "security_code": code, "observation_date": day.isoformat(), "listing_identity": listing,
            "interbank_trade": {"status": "unavailable_in_configured_sources", "market": "interbank",
                                "record_role": "interbank_trade", "value": None},
            "official_chinabond_valuation": {"status": "unavailable_in_configured_sources",
                                            "record_role": "official_chinabond_valuation", "value": None},
            "exchange_close": exchange, "fund_disclosed_valuation": disclosure,
            "items": [row for row in (exchange, disclosure) if row["status"] == "ok"],
            "answer_scope": "Label each returned reference by market and measure. Do not use a reference as a bank-market trade or official ChinaBond valuation."}


async def lookup_historical_market(query, days, reader, scope, aktools):
    if request := _request(query, days):
        route, code, day = request
        if day > scope.research_as_of.date():
            return {"status": "observation_after_research_cutoff", "requested_data_route": route,
                    "observation_date": day.isoformat(), "items": [], "web_search_performed": False}
        sources = _Sources(reader, scope)
        if route == "fund_duration":
            result = await _fund(sources, query, code, day)
        else:
            result = await _bond(sources, aktools, code, day)
        return {**result, "requested_data_route": route,
                "web_search_performed": any(attempt["operation"] == "search" for attempt in sources.attempts),
                "source_attempts": sources.attempts}
