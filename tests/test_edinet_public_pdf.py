import asyncio
from datetime import date
from io import BytesIO

from pypdf import PdfWriter
import pytest

from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery, PublicLocator
from sec_agent.research_foundation.edinet_public_pdf import edinet_cover, edinet_document_number
from sec_agent.research_foundation.external_sources import (
    ExternalCaptureRequest, ExternalSourceCapture, ExternalSourceDiscovery, ExternalSourceError,
    FetchedPage, PDFWindow, ProviderHit, PublicURLGuard, StaticHTTPPageFetcher,
)
from test_public_source_recovery import Provider, request


URL = "https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100T000.pdf"
COVER = """【表紙】
【提出書類】 有価証券報告書
【提出日】 2026年６月18日
【事業年度】 第12期（自　2025年４月１日　至　2026年３月31日）
【会社名】 株式会社例示
【英訳名】 Example, Inc.
EDINET提出書類
株式会社例示(E01001)
有価証券報告書
1/4
"""


def test_edinet_cover_keeps_filing_period_and_amendment_identity_separate():
    filing = edinet_cover(COVER, "S100T000")
    assert filing.filing_date == date(2026, 6, 18)
    assert (filing.report_period_start, filing.report_period_end) == (date(2025, 4, 1), date(2026, 3, 31))
    assert filing.issuer_code == "E01001"
    assert filing.filing_type == "annual_securities_report"
    amendment = COVER.replace("有価証券報告書", "有価証券報告書の訂正報告書", 1).replace(
        "(E01001)\n有価証券報告書", "(E01001)\n訂正有価証券報告書")
    assert edinet_cover(amendment, "S100T001").filing_type == "amended_annual_securities_report"

    for bad in (
        COVER.replace("【提出日】", "【更新日】"),
        COVER.replace("会社例示(E01001)", "会社別名(E01001)"),
        COVER.replace("2026年６月18日", "2026年２月18日"),
        COVER.replace("2026年６月18日", "2026年６月31日"),
        COVER.replace("【英訳名】", "【提出日】"),
        COVER.replace("(E01001)\n有価証券報告書", "(E01001)\n訂正有価証券報告書"),
    ):
        assert edinet_cover(bad, "S100T000") is None
    assert edinet_document_number(URL) == "S100T000"
    assert edinet_document_number(URL.replace("-fsa.go.jp", ".example.org")) is None
    assert edinet_document_number(URL.replace("https://", "https://user@")) is None
    assert edinet_document_number(URL + "?signature=omitted") is None


def test_genuinely_password_locked_pdf_remains_unreadable():
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("example-requires-password")
    with BytesIO() as output:
        writer.write(output)
        body = output.getvalue()
    with pytest.raises(ExternalSourceError, match="capture_edinet_pdf_open_or_text_failed"):
        StaticHTTPPageFetcher._decode(body, URL, 200, "application/pdf", 200_000)
    with pytest.raises(ExternalSourceError, match="capture_pdf_not_readable_within_limits"):
        StaticHTTPPageFetcher._decode(body, "https://example.org/report.pdf", 200, "application/pdf", 200_000)


def test_public_pdf_reads_the_bytearray_from_the_http_transport():
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt(user_password="", owner_password="example-owner")
    with BytesIO() as output:
        writer.write(output)
        body = bytearray(output.getvalue())
    result = StaticHTTPPageFetcher._decode(body, URL, 200, "application/pdf", 200_000)
    assert result.extraction_method == "pdfium_edinet_public_pdf"
    assert result.pdf_window.page_count == 1
    assert result.pdf_window.edinet_filing is None


@pytest.mark.parametrize("mode", ["exact", "after_cutoff", "date_range", "changed_pdf", "wrong_final_url", "hosted"])
def test_edinet_discovery_and_read_bind_exact_public_pdf(mode, monkeypatch):
    query = request(URL)
    if mode == "date_range":
        query = query.model_copy(update={"start_published_date": date(2026, 7, 1), "end_published_date": date(2026, 8, 1)})
    guard = PublicURLGuard(resolver=lambda _: ["8.8.8.8"])
    async def public_locator(self, search):
        return [ProviderHit(url=guard.validate(search.query), title=search.query)]
    monkeypatch.setattr(PublicLocator, "search", public_locator)
    filing = edinet_cover(COVER, "S100T000")
    if mode == "after_cutoff":
        filing = filing.model_copy(update={"filing_date": date(2027, 1, 1)})

    class Source:
        async def fetch(self, url, *, timeout_seconds, pdf_page=None):
            assert url == URL
            actual_url = URL.replace("S100T000", "S100T001") if mode == "wrong_final_url" else URL
            window = PDFWindow(first_page=pdf_page or 1, last_page=pdf_page or 1, page_count=4,
                original_sha256=("b" if mode == "changed_pdf" and pdf_page else "a") * 64,
                edinet_filing=filing)
            return FetchedPage(final_url=actual_url, extracted_text=COVER, status_code=200,
                content_type="application/pdf", pdf_window=window,
                extraction_method="deepseek_hosted_publication" if mode == "hosted" else "pdfium_edinet_public_pdf")

    class NeverHosted:
        async def fetch(self, *args, **kwargs):
            pytest.fail("An EDINET source identity failure must not be replaced with hosted content")

    async def execute():
        discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Provider([])), NeverHosted(),
                                      origin_fetcher=Source(), guard=guard)
        result = await discovery.search(query)
        if mode in {"after_cutoff", "date_range", "wrong_final_url", "hosted"}:
            assert not result.candidates
            return
        assert len(result.candidates) == 1
        candidate = result.candidates[0]
        assert candidate.original_pdf_sha256 == "a" * 64
        assert candidate.published_at == "2026-06-18"
        capture = ExternalSourceCapture(guard=guard, static_fetcher=Source(), pdf_fetcher=Source(),
                                        hosted_fetcher=NeverHosted())
        result = await capture.capture(ExternalCaptureRequest(
            discovery_receipt=result, candidate_id=candidate.candidate_id, branch_id=query.branch_id,
            run_scope=query.run_scope, pdf_page=4, minimum_useful_characters=1))
        if mode == "exact":
            assert result.capture_method == "pdfium_edinet_public_pdf"
            assert result.pdf_window.edinet_filing == filing
            assert result.pdf_window.first_page == result.pdf_window.last_page == 4
        else:
            assert result.status == "tool_failure"
            assert result.attempts[0].failure_code == "capture_public_pdf_changed_since_discovery"

    asyncio.run(execute())
