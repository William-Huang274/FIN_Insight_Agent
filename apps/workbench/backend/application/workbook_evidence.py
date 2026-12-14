"""Expose addresses of successful same-turn workbook reads, never tool-supplied URLs."""
from collections import Counter
from decimal import Decimal, InvalidOperation
import re
from uuid import UUID

from sec_agent.agent_runtime.reader_evidence import _payload, mapping

_READ = {"inspect_model_workbook", "diagnose_model_workbook", "backtest_model_copy"}
_CELL = re.compile(r"[A-Z]{1,3}[1-9]\d{0,3}")


def _number(x):
    try:
        return str(x) if len(str(x)) <= 64 and Decimal(str(x)).is_finite() else None
    except InvalidOperation:
        return None


def _reference(project, request, data):
    source = mapping(data.get("original"))
    key = str(UUID(source["id"]))
    rev = int(source["version"])
    sheet = request["sheet"]
    if (source.get("kind") != "entry" or request["id"] != key or request["revision"] != rev
            or rev < 1 or not isinstance(sheet, str) or not 1 <= len(sheet) <= 100
            or data.get("sheet", sheet) != sheet or not re.fullmatch("[0-9a-f]{64}", source["digest"])):
        return None
    return dict(project=project, id=key, revision=rev, digest=source["digest"], sheet=sheet,
                title=str(source.get("title") or "工作簿")[:200], segments=[])


def _segments(data, request):
    dx = mapping(data.get("diagnosis"))
    periods = dx.get("periods") or []
    for row in (dx.get("models") or [])[:16]:
        start, end = row["start"], row["end"]
        if not _CELL.fullmatch(start) or not _CELL.fullmatch(end):
            continue
        yield dict(start=start, end=end, label=str(row["label"])[:100],
                   metrics={k: v for k in ("mae", "rmse", "bias", "worst_error", "worst_forecast")
                            if (v := _number(row.get(k)))})
    for pair in (dx.get("paired_trials") or [])[:8]:
        worst = mapping(pair.get("worst_revised"))
        if (periods and worst.get("period") in periods and (value := _number(worst.get("increase")))
                and all(re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,3}–[A-Z]{1,3}[1-9]\d{0,3}", pair[k])
                        for k in ("original","revised"))):
            for k in ("original","revised"):
                start, end = pair[k].split("–")
                if _CELL.fullmatch(dx.get("actual","")):
                    yield dict(start=start, end=end, label=str(pair["name"])[:64]+(" · 原版" if k=="original" else " · 修改版"),
                               metrics={"increase":value}, period=str(worst["period"])[:40],
                               comparison=dict(original=pair["original"],revised=pair["revised"],
                                               index=periods.index(worst["period"]),actual=dx["actual"],
                                               vertical=dx["orientation"]=="down"))
    if periods and _CELL.fullmatch(dx.get("actual", "")):
        yield dict(start=dx["actual"], end=dx["actual"], label=str(dx.get("target","实际"))[:100],
                   count=min(96,len(periods)), vertical=dx.get("orientation")=="down", metrics={})
    for cell in (data.get("cells") or [])[:36]:
        at = cell.get("cell","")
        if _CELL.fullmatch(at):
            value = _number(cell.get("value"))
            yield dict(start=at, end=at, label=at, metrics={"value":value} if value else {})
    if "copy" in data and _CELL.fullmatch(request.get("start","")) and _CELL.fullmatch(request.get("end","")):
        yield dict(start=request["start"],end=request["end"],label="回测原版",metrics={})


def attach_workbooks(raw, messages, metadata, project):
    """Project access is checked by the conversation reader and again on opening the revision."""
    if (not project or metadata.get("exclude_research_history")
            or mapping(metadata.get("workbook_scope")).get("project") != project):
        return
    finals = {m["id"]:m for m in messages if m.get("id") and m.get("final_answer")}
    if not finals:
        return
    counts = Counter(call["id"] for m in raw if (m.get("type") or m.get("role")) in ("ai","assistant")
                     for call in m.get("tool_calls") or [] if isinstance(call,dict) and isinstance(call.get("id"),str))
    replies = Counter(m["tool_call_id"] for m in raw if (m.get("type") or m.get("role"))=="tool"
                      and isinstance(m.get("tool_call_id"),str))
    calls, books = {}, {}
    for m in raw:
        role = m.get("type") or m.get("role")
        if role in ("human","user"):
            calls, books = {}, {}
        elif role in ("ai","assistant"):
            for c in m.get("tool_calls") or []:
                if isinstance(c,dict) and c.get("name") in _READ and isinstance(c.get("id"),str) and c["id"] and counts[c["id"]] == replies[c["id"]] == 1:
                    calls[c["id"]] = c
            if m.get("id") in finals and books:
                finals[m["id"]]["workbooks"] = list(books.values())
        elif role=="tool":
            call = calls.pop(str(m.get("tool_call_id")),None)
            if not call or m.get("name") != call["name"] or m.get("status","success")!="success":
                continue
            try:
                data = mapping(_payload(m))
                request = mapping(mapping(call["args"]).get("request"))
                ref = _reference(project,request,data)
                if not ref:
                    continue
                key = (ref["id"],ref["revision"],ref["digest"],ref["sheet"])
                if key not in books and len(books)>=8:
                    continue
                parts = list(_segments(data,request))
                dest = books.setdefault(key,ref)["segments"]
                for part in parts:
                    if len(dest)<64 and part not in dest:
                        dest.append(part)
            except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
                continue
