"""Read the published PDF and filing cover at an exact EDINET viewer URL."""
from datetime import date
from hashlib import sha256
import re
from typing import Literal
from unicodedata import normalize
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


_EDINET_HOST = "disclosure2dl.edinet-fsa.go.jp"
_EDINET_PATH = re.compile(r"/searchdocument/pdf/(S[0-9A-Z]{7})\.pdf")
_DAY = r"([0-9]{4})年\s*([0-9]{1,2})月\s*([0-9]{1,2})日"
_PERIOD = re.compile(rf"[(]自\s*{_DAY}\s*至\s*{_DAY}\s*[)]")
_AMENDED = {"訂正有価証券報告書", "有価証券報告書の訂正報告書"}
_AMENDED_HALF_YEAR = {"訂正半期報告書", "半期報告書の訂正報告書"}


class EdinetFiling(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_number: str
    issuer_code: str
    issuer_name: str
    issuer_english_name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    filing_type: Literal["annual_securities_report", "amended_annual_securities_report",
                         "half_year_securities_report", "amended_half_year_securities_report"]
    filing_date: date
    report_period_start: date
    report_period_end: date


def edinet_document_number(url: str) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != _EDINET_HOST or parsed.query or parsed.fragment:
        return None
    match = _EDINET_PATH.fullmatch(parsed.path)
    return match[1] if match else None


def edinet_cover(cover: str, document_number: str) -> EdinetFiling | None:
    """Require a self-consistent filing cover and EDINET issuer footer."""
    cover = normalize("NFKC", cover)
    if not cover.lstrip().startswith("【表紙】"):
        return None
    top = re.split(r"(?m)^EDINET提出書類\s*$", cover, maxsplit=1)[0]
    parts = re.split(r"(?m)^[ \t]*【([^】\n]+)】[ \t]*", top)
    fields = dict(zip(parts[1::2], (value.strip() for value in parts[2::2]), strict=True))
    kind = fields.get("提出書類")
    half_year = kind == "半期報告書" or kind in _AMENDED_HALF_YEAR
    period_field = "中間会計期間" if half_year else "事業年度"
    expected_fields = {"提出書類", "提出日", period_field, "会社名"}
    if any(parts[1::2].count(field) != 1 for field in expected_fields):
        return None
    if kind == "有価証券報告書":
        filing_type = "annual_securities_report"
    elif kind in _AMENDED:
        filing_type = "amended_annual_securities_report"
    elif kind == "半期報告書":
        filing_type = "half_year_securities_report"
    elif kind in _AMENDED_HALF_YEAR:
        filing_type = "amended_half_year_securities_report"
    else:
        return None
    submitted = re.fullmatch(_DAY, fields["提出日"])
    period = _PERIOD.search(fields[period_field])
    issuer = fields["会社名"]
    footer = re.search(r"(?m)^EDINET提出書類\s*\n[ \t]*([^\n]+?)\((E[0-9]{5})\)\s*\n[ \t]*([^\n]+)", cover)
    if not submitted or not period or not issuer or not footer:
        return None
    if "".join(issuer.split()) != "".join(footer[1].split()):
        return None
    footer_kinds = _AMENDED if kind in _AMENDED else _AMENDED_HALF_YEAR if kind in _AMENDED_HALF_YEAR else {kind}
    if footer[3].strip() not in footer_kinds:
        return None
    try:
        filing_date = date(*map(int, submitted.groups()))
        start = date(*map(int, period.groups()[:3]))
        end = date(*map(int, period.groups()[3:]))
    except ValueError:
        return None
    if not start <= end <= filing_date:
        return None
    return EdinetFiling(document_number=document_number, issuer_code=footer[2], issuer_name=issuer,
        issuer_english_name=fields.get('英訳名'), filing_type=filing_type, filing_date=filing_date,
        report_period_start=start, report_period_end=end)


def read_edinet_pdf(body, final_url, status_code, document_number, maximum_characters, *, pdf_page=None, full_pages=None):
    import pypdfium2 as pdfium

    from .external_sources import ExternalSourceError, FetchedPage, PDFWindow
    from .pdfium_runtime import PDFIUM_LOCK

    def read_page(pdf, index, limit):
        page = pdf[index]
        try:
            text = page.get_textpage()
            try:
                if text.count_chars() > limit:
                    raise ExternalSourceError("capture_pdf_text_too_large")
                return text.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n")
            finally:
                text.close()
        finally:
            page.close()

    try:
        with PDFIUM_LOCK, pdfium.PdfDocument(bytes(body)) as pdf:
            count = len(pdf)
            if not 1 <= count <= 2000:
                raise ExternalSourceError("capture_pdf_page_tree_outside_limits")
            if pdf_page is not None and not 1 <= pdf_page <= count:
                raise ExternalSourceError("capture_pdf_page_outside_document")
            cover = read_page(pdf, 0, maximum_characters)
            filing = edinet_cover(cover, document_number)
            first, last = (pdf_page, pdf_page) if pdf_page is not None else (1, min(count, 3))
            parts = []
            remaining = maximum_characters
            for number in range(first, last + 1):
                text = cover if number == 1 else read_page(pdf, number - 1, remaining)
                remaining -= len(text)
                if remaining < 0:
                    raise ExternalSourceError("capture_pdf_text_too_large")
                parts.append(text)
            if full_pages is not None and pdf_page is None and filing is not None:
                full_pages.extend(parts)
                budget = 16_000_000-sum(map(len,parts))-2*count
                for number in range(last,count):
                    text=read_page(pdf,number,min(100_000,budget))
                    budget-=len(text)
                    if budget<0:
                        raise ExternalSourceError("capture_pdf_text_too_large")
                    full_pages.append(text)
    except pdfium.PdfiumError as exc:
        raise ExternalSourceError("capture_edinet_pdf_open_or_text_failed") from exc

    window = PDFWindow(first_page=first, last_page=last, page_count=count,
                       original_sha256=sha256(body).hexdigest(), edinet_filing=filing)
    return FetchedPage(final_url=final_url, status_code=status_code, content_type="application/pdf",
                       extraction_method="pdfium_edinet_public_pdf", extracted_text="\n\n".join(parts),
                       pdf_window=window)
