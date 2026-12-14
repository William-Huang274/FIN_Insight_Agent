import io
import zipfile
from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from apps.workbench.backend.application.report_delivery import export_report
from apps.workbench.backend.application.report_links import reader_markdown


ORIGIN = "https://research.example:8443"
LOCAL = "/workspace/assets?view=files&project=abc&asset=UPLOAD%3A%3Adef"
PUBLIC = "https://example.org/report?q=1&v=2#p3"
KEY = "SRC::" + "a" * 32


@pytest.fixture
def report(monkeypatch):
    monkeypatch.setenv("FINSIGHT_PUBLIC_ORIGIN", ORIGIN)
    return {"title": "阅读测试", "narrative_markdown":
            f"**判断：**现金。 [旧稿（第 1 版）]({LOCAL}) 和 [二季报，{KEY}]({PUBLIC})。\n\n"
            f"| 来源 |\n| --- |\n| [表内旧稿]({LOCAL}) |\n\n"
            f"\u0060**逐字：**原文\u0060\n\n[不可执行](//other.example/x)",
            "citations": {}, "charts": []}


def test_html_opens_safe_sources_separately_and_keeps_identity(report):
    original = deepcopy(report)
    html = export_report(report, "html")[0].decode()
    assert report == original
    assert "<strong>判断：</strong>现金" in html and "<code>**逐字：**原文</code>" in html
    assert html.count('target="_blank" rel="noopener noreferrer"') == 3
    assert (ORIGIN + LOCAL).replace("&", "&amp;") in html
    assert 'href="//other' not in html
    assert ">二季报</a>" in html and KEY in html.split('id="sources"')[1]


def test_word_preserves_paragraph_and_table_links(report):
    z = zipfile.ZipFile(io.BytesIO(export_report(report, "docx")[0]))
    rels = ET.fromstring(z.read("word/_rels/document.xml.rels"))
    targets = {r.get("Target") for r in rels if r.get("TargetMode") == "External"}
    assert targets == {ORIGIN + LOCAL, PUBLIC}
    body = ET.fromstring(z.read("word/document.xml"))
    assert ["".join(n.itertext()) for n in body.findall(".//{*}hyperlink")] == [
        "旧稿（第 1 版）", "二季报", "表内旧稿"]
    assert body.find(".//{*}b") is not None
    assert KEY in "".join(body.itertext())


def test_pdf_links_and_source_index(report):
    from pypdf import PdfReader
    pdf = PdfReader(io.BytesIO(export_report(report, "pdf")[0]))
    targets = {a.get_object()["/A"]["/URI"] for p in pdf.pages for a in p.get("/Annots", [])}
    assert targets == {ORIGIN + LOCAL, PUBLIC}
    assert KEY in pdf.pages[-1].extract_text()
    assert KEY not in pdf.pages[0].extract_text()


def test_markdown_is_editable_and_code_is_literal(report):
    report["narrative_markdown"] += f"\n\n~~~\n[示例]({LOCAL})\n~~~"
    text = export_report(report, "md")[0].decode()
    assert f"[旧稿（第 1 版）]({ORIGIN}{LOCAL})" in text
    assert f"[示例]({LOCAL})" in text and KEY in text


@pytest.mark.parametrize("origin", ["", "https://example.org/path", "https://me@example.org"])
def test_no_invented_origin_or_unsafe_navigation(monkeypatch, origin):
    monkeypatch.setenv("FINSIGHT_PUBLIC_ORIGIN", origin)
    html = reader_markdown({}).render(f"[甲]({LOCAL}) [乙](/auth/logout) [丙](https://user@example.org/a)")
    assert "href=" not in html
