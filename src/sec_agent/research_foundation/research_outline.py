"""Reconstruct an addressable outline from immutable public prose. No inferred claims."""

import hashlib
import re

HEAD = re.compile(r"^ {0,3}(?:#{1,6}\s+(.+)|\*\*([^*\n]{2,100})\*\*(?=\s|$|[：:]))")
REF = re.compile(
    r"(?<![A-Za-z0-9_])(?:CALC|SRC|PASSAGE|UPLOAD|TABLE|RECORD)::[A-Za-z0-9._-]+|\]\(((?:/workspace/|https?://)[^)\s]+)\)"
)
CATEGORIES = (
    ("复核条件", "改判|跟踪|待核|验证|反证|风险|未决|不确定"),
    ("假设与情景", "假设|情景|敏感|预测"),
    ("变化", "改变|变化|修订|分歧|沿用|调整"),
    ("计算", "计算|复算|对账|测算|算式"),
    ("依据", "依据|来源|原文|证据|披露|事实"),
    ("判断", "判断|结论|建议|决策"),
)


def outline(text):
    sections, fence, pos = [], None, 0
    for line in text.splitlines(keepends=True):
        start, pos = pos, pos + len(line)
        raw = line.lstrip()
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{%d,}" % len(fence), raw.strip()):
                fence = None
            continue
        code = re.match(r"([~]{3,}|`{3,})", raw)
        if code:
            fence = code[1]
            continue
        if not raw:
            continue
        heading = HEAD.match(line.rstrip())
        if heading or not sections:
            title = (heading[1] or heading[2]).strip()[:120] if heading else "正文"
            group = next(
                (k for k, pattern in CATEGORIES if re.search(pattern, title)), "原文"
            )
            if sections:
                sections[-1]["end"] = start
            sections.append(
                dict(title=title, group=group, start=start, end=len(text), refs=[])
            )
        refs = sections[-1]["refs"]
        for m in REF.finditer(line):
            key = (m[1] or m[0]).rstrip(".")
            if len(key) <= 512 and key not in refs:
                refs.append(key)
    return dict(
        schema="public-outline.v1",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        offsets="unicode",
        sections=sections,
    )


def present(result):
    # Only project the requested page. Never expand deferred messages in the index.
    from copy import copy

    if not isinstance(result, dict) or not result.get("messages"):
        return result
    result = copy(result)
    result["messages"] = [
        dict(m, research_outline=outline(m["content"]))
        if m.get("final_answer") and m.get("content")
        else m
        for m in result["messages"]
    ]
    return result
