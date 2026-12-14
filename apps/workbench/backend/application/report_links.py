"""Presentation-only Markdown rules for portable copies of saved research."""
import os
import re
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.rules_inline import emphasis


def web_url(value):
    if not isinstance(value, str) or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            return value
    except ValueError:
        pass
    return None


def workspace_origin():
    # A downloaded copy must never send a private project ID to a supplied Host.
    value = os.environ.get("FINSIGHT_PUBLIC_ORIGIN", "").rstrip("/")
    if web_url(value):
        parts = urlsplit(value)
        if not (parts.path or parts.query or parts.fragment):
            return value
    return ""


_page = re.compile(r"/workspace/(?:assets|projects|assistant|session|research|library)(?:[?#]|$)")
_suffix = re.compile(r"[\s,，·|｜、]*(SRC::[a-fA-F0-9]{32})\s*$")


def _emphasis(state, silent):
    start = state.pos
    if not emphasis.tokenize(state, silent):
        return False
    # CommonMark treats Chinese punctuation before ** followed immediately by
    # text as an opening delimiter. Adjust only parsed markers, never literal code.
    if (start and state.src[start:state.pos] == "**"
            and state.src[start-1] in "：。！？，；、）】》」”％"
            and state.src[state.pos:state.pos+1].isalnum()):
        for marker in state.delimiters[-2:]:
            marker.close, marker.open = True, False
    return True


def reader_markdown(identifiers):
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    md.inline.ruler.at("emphasis", _emphasis)
    origin = workspace_origin()

    def project(state):
        for block in state.tokens:
            children = block.children or []
            link = None
            for i, child in enumerate(children):
                if child.type == "link_open":
                    link = child
                    href = child.attrGet("href") or ""
                    if _page.match(href):
                        href = origin + href
                    if web_url(href):
                        child.attrSet("href", href)
                        child.attrSet("target", "_blank")
                        child.attrSet("rel", "noopener noreferrer")
                    elif not href.startswith("#"):
                        child.attrs.pop("href", None)
                elif child.type == "link_close" and link is not None:
                    last = children[i-1]
                    match = _suffix.search(last.content) if last.type == "text" else None
                    if match and last.content[:match.start()].strip():
                        last.content = last.content[:match.start()].rstrip()
                        key = match[1]
                        link.attrSet("title", " · ".join(filter(None, [link.attrGet("title"), key])))
                        identifiers.setdefault((last.content, key), None)
                    link = None

    md.core.ruler.after("inline", "reader_links", project)
    return md


def portable_markdown(text):
    """Keep Markdown source and identifiers. Relocate literal workspace links
    on prose lines only, skipping fenced/indented code and inline code spans."""
    origin = workspace_origin()
    if not origin or "/workspace/" not in text:
        return text
    lines = text.splitlines(keepends=True)
    eligible, literal = set(), set()
    for token in MarkdownIt("commonmark").enable("table").parse(text):
        if token.type != "inline" or not token.map:
            continue
        children = token.children or []
        if any(t.type == "code_inline" for t in children):
            literal.update(range(*token.map))
        if any(t.type == "link_open" and _page.match(t.attrGet("href") or "") for t in children):
            eligible.update(range(*token.map))
    for i in eligible - literal:
        lines[i] = re.sub(r"(\]\(\s*<?)(?=" + _page.pattern + ")",
                          lambda m: m[1] + origin, lines[i])
    return "".join(lines)


def _word_link(paragraph, url):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True))
    link.set(qn("w:tgtFrame"), "_blank")
    paragraph._p.append(link)
    return link


def word_reference(paragraph, text):
    """Reference entries are literal evidence. Only link whole URL lines."""
    for index, line in enumerate(text.split("\n")):
        if index:
            paragraph.add_run().add_break()
        run = paragraph.add_run(line)
        if web_url(line):
            run.underline = True
            _word_link(paragraph, line).append(run._r)


def word_inline(paragraph, token):
    from docx.shared import RGBColor

    if isinstance(token, str):
        paragraph.add_run(token)
        return
    bold = italic = 0
    link = None
    for child in token.children or []:
        kind = child.type
        if kind == "strong_open":
            bold += 1
        elif kind == "strong_close":
            bold -= 1
        elif kind == "em_open":
            italic += 1
        elif kind == "em_close":
            italic -= 1
        elif kind == "link_open":
            url = web_url(child.attrGet("href"))
            link = _word_link(paragraph, url) if url else None
        elif kind == "link_close":
            link = None
        elif kind in {"text", "code_inline", "hardbreak", "softbreak"}:
            run = paragraph.add_run("\n" if kind.endswith("break") else child.content)
            if bold:
                run.bold = True
            if italic:
                run.italic = True
            if link is not None:
                run.font.color.rgb = RGBColor(8, 96, 156)
                run.underline = True
                link.append(run._r)
