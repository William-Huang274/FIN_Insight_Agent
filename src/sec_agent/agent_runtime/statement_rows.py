"""Resolve unique row, date and source references within admitted originals."""
import hashlib
import json
import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sec_agent.research_foundation.source_bound_calculator import FiscalWindow, PeriodTable


_BASIS_LIMIT = PeriodTable.model_json_schema()["properties"]["basis"]["maxLength"]


class RowChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: str = Field(description="Copy the row ID from read_statement_rows.items[].row, never its text or source_id.")
    metric: str
    columns: list[str | None] | None = Field(default=None, min_length=1, max_length=48, description=(
        "Omit when the row's column_hints cover the requested windows. Otherwise supply the desired observed labels "
        "or one entry per printed number with null for skipped years, footnotes and rolling totals. "
        "Reuse metric across filings. Parenthesized amounts are negative. Verify headers and scale."))


class StatementComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["compare_rows"]
    scope: str = Field(min_length=1, max_length=120)
    # Advertise the downstream limit, but validate inside expand so the same
    # response can repair both column selection and an oversized basis.
    basis: str = Field(min_length=1, json_schema_extra={"maxLength": _BASIS_LIMIT},
                       description="Brief calendar, sign, scale and version basis. Do not repeat the evidence.")
    unit: str = Field(min_length=1, max_length=64)
    measure: Literal["flow", "balance"]
    windows: dict[str, FiscalWindow] = Field(min_length=1, max_length=48, description=(
        "Only periods selected in columns. Actual dates by fiscal label YYYYQ1..Q4, YYYYH1, YYYYM9 or YYYYFY. "
        "For additive flows H1 and Q2 derive Q1."))
    rows: list[RowChoice] = Field(min_length=1, max_length=120)
    total: str | None = None


_NUMBER = re.compile(r"(?<![\w.−–])(?:\(\s*[$€£¥]?\s*(?P<neg>\d+(?:,\d{3})*(?:\.\d+)?)(?:\s*\|)*\s*\)|(?P<num>-?\d+(?:,\d{3})*(?:\.\d+)?))(?!\w|,\d)")
_HEADER = re.compile(r"months? ended|years? ended|quarter ended|in (?:millions|thousands|billions)|\b20\d\d\b|截至|单位", re.I)

_MONTHS = "January February March April May June July August September October November December".lower().split()
_DURATIONS = {"three": 3, "six": 6, "nine": 9, "twelve": 12}
_FISCAL = re.compile(r"[1-9]\d{3}(Q[1-4]|H1|M9|FY)")


def _header_hints(headers, count):
    """Accept only complete repeated year grids under distinct duration headings."""
    if len(headers) < 2:
        return []
    groups, years = ([x.strip() for x in line.split("|") if x.strip()] for line in headers[-2:])
    if groups and re.fullmatch(r"\(in (?:millions|thousands|billions)[^)]*\)(?:\s*\(unaudited\))?", groups[0], re.I):
        groups = groups[1:]
    if not groups or len(years) != count or count % len(groups):
        return []
    width = count // len(groups)
    cycle = years[:width]
    if (years != cycle * len(groups) or len(set(cycle)) != width
            or not all(re.fullmatch(r"20\d{2}", y) for y in cycle)):
        return []
    hints = []
    for group in groups:
        match = re.fullmatch(r"(three|six|nine|twelve) months ended ([a-z]+) (\d{1,2}),?", group.lower())
        if not match or match[2] not in _MONTHS:
            return []
        for year in cycle:
            try:
                end = date(int(year), _MONTHS.index(match[2]) + 1, int(match[3]))
            except ValueError:
                return []
            hints.append(f"{_DURATIONS[match[1]]}M@{end}")
    return hints if len(set(hints)) == count else []


def _dates(request, row, source):
    hints = _header_hints(source["nearby"], len(source["values"]))
    selected = set(row.columns or request.windows)
    if hints and request.measure == "flow":
        labels = {}
        for key, window in request.windows.items():
            fiscal = _FISCAL.fullmatch(key)
            if not fiscal:
                continue
            # Offer a mapping only for exact whole calendar months.
            after = window.end + timedelta(days=1) if window.end < date.max else None
            if not after or after.day != 1 or window.start.day != 1:
                continue
            months = (after.year - window.start.year) * 12 + after.month - window.start.month
            if months != {"FY": 12, "M9": 9, "H1": 6}.get(fiscal[1], 3):
                continue
            hint = f"{months}M@{window.end}"
            if hint in labels:
                return []
            labels[hint] = key
        return [labels.get(h) if labels.get(h) in selected else None for h in hints]
    return []


def _column_error(request, row, source):
    detail = (f"supply_one_period_or_null_per_number:{row.row} "
              f"numbers={len(source['values'])}, columns={len(row.columns or [])}。核对原表期间，缺表头时按数字顺序逐列填，跳过的列填 null。")
    if any(not _FISCAL.fullmatch(label) for label in request.windows):
        detail += "invalid_fiscal_label。滚动十二个月 TTM 不是财年列，填 null 并从 windows 移除。单期加减用原始行的公式计算。"
    suggested = _dates(request, row, source)
    if any(suggested):
        detail += ("核对该行表头后可用 columns=" + json.dumps(suggested, separators=(",", ":"))
                   + "。同表同列按此顺序。windows 只保留各行实际选用期间。可加流量的 H1 减 Q2 自动推算 Q1。")
    return detail


def _aligned(request, row, source):
    suggested = _dates(request, row, source)
    labels = row.columns or list(request.windows)
    if row.columns is not None and len(labels) == len(source["values"]):
        if not any(labels):
            raise ValueError(_column_error(request, row, source))
        if suggested and any(name is not None and name != expected for name, expected in zip(labels, suggested)):
            raise ValueError(_column_error(request, row, source))
        return labels
    if (not suggested or None in labels or len(set(labels)) != len(labels)
            or set(labels) != set(suggested) - {None}):
        raise ValueError(_column_error(request, row, source))
    return suggested


def _aliases(key, item):
    return {v for v in (key, item.get("document_id"), item.get("node_id"), item.get("passage_id"))
            if isinstance(v, str) and v}


def resolve_references(request, observed):
    """Only an exact quotation in one admitted passage can turn a file ID into an operand."""
    def resolve(op):
        if not op.source_id or op.source_id in observed or not op.quote or not op.literal:
            return op
        matches = [key for key, item in observed.items()
                   if item.get("writer_citable") is True and item.get("result_state") == "source_bound_passage"
                   and op.source_id in _aliases(key, item) and op.quote in (item.get("passage") or "")]
        if len(matches) > 1:
            raise ValueError("ambiguous_document_operand: use a passage ID or a longer unique quote")
        return op.model_copy(update={"source_id": matches[0]}) if matches else op
    for field in ("operands", "inputs"):
        if hasattr(request, field):
            return request.model_copy(update={field:{k:resolve(op) for k,op in getattr(request,field).items()}})
    if hasattr(request, "series"):
        return request.model_copy(update={"series":{k:{p:resolve(v) for p,v in cells.items()}
                                                       for k,cells in request.series.items()}})
    return request


def lines(observed):
    for key, item in reversed(list(observed.items())):
        if item.get("writer_citable") is not True or item.get("result_state") not in ("reviewed_evidence", "source_bound_passage"):
            continue
        text = item.get("passage") or item.get("bounded_excerpt") or ""
        headers = list(item.get("statement_headers") or ())
        for offset, raw in enumerate(text.splitlines()):
            line = raw.strip()
            if len(line) > 800:
                headers = []
                continue
            if not line:
                continue
            if "|" not in line and not _HEADER.search(line):
                headers = []
            if _HEADER.search(line):
                headers.append(line[:240])
            values = [(m["neg"] or m["num"], -1 if m["neg"] else 1) for m in _NUMBER.finditer(line)]
            if not values or len(values) > 48:
                continue
            ref = hashlib.sha256(f"{key}\n{offset}\n{line}".encode()).hexdigest()[:20]
            yield ref, dict(source_id=key, quote=line, values=values, line=offset+1,
                            nearby=headers[-4:], url=item.get("source_url"), date=item.get("publication_date"))


def find_rows(observed, terms, offset=0, limit=18, source_id=None):
    if not 1 <= len(terms) <= 8 or any(not t.strip() or len(t)>120 for t in terms):
        raise ValueError("Supply 1 to 8 nonblank literal terms, each at most 120 characters.")
    if offset < 0 or limit < 1:
        raise ValueError("Use offset >= 0 and limit >= 1. Follow next_offset for later rows.")
    limit = min(limit,30)
    items = []
    if source_id and source_id.startswith("SRC::") and not any(
            source_id in _aliases(k, v) and v.get("writer_citable") is True
            and (v.get("passage") or v.get("bounded_excerpt"))
            for k, v in observed.items()):
        return dict(total=0, page_limit=limit, items=[], next_offset=None, state="no_readable_passage",
                    notice="当前可用证据中没有该文件的正文。请先用原披露截止日打开已选文件。目录和搜索摘要不能查行。",
                    next_request=dict(operation="read", source_space="library", document_id=source_id,
                                      query=" ".join(terms)[:240], limit=4))
    terms = [t.casefold().strip() for t in terms]
    for ref, data in lines(observed):
        if source_id and source_id not in _aliases(data["source_id"], observed[data["source_id"]]):
            continue
        if any(t in data["quote"].casefold() for t in terms):
            data["numbers"] = [("-" if sign < 0 else "") + value for value, sign in data.pop("values")]
            hints = _header_hints(data["nearby"], len(data["numbers"]))
            if hints:
                data["column_hints"] = hints
            items.append(dict(row=ref, **data))
    return dict(total=len(items), page_limit=limit, items=items[offset:offset+limit],
                next_offset=offset+limit if offset+limit<len(items) else None,
                notice="原件逐行定位。附近日期未必是表头，核实公司、表头、币种、单位和版本后再分列。"
                "row 复制行编号。column_hints 给出月数和截止日，匹配完整时省略 columns 自动对列。否则逐列填，跳过的填 null。"
                "windows 只填实际选用的期间，推算期不占列。缺项和横线不补零。"
                "同一指标各期沿用同一 metric。用 calculate_research_metric 的 compare_rows 一次提交多行。")


def expand(request, observed):
    wanted = {r.row for r in request.rows}
    index = {k: v for k, v in lines(observed) if k in wanted}
    series = {}
    used = set()
    length = len(request.basis.strip())
    basis_error = (f" basis 共 {length} 字符，请精简至 {_BASIS_LIMIT} 字符以内，只写口径。"
                   if length > _BASIS_LIMIT else "")
    for row in request.rows:
        if row.row not in index:
            raise ValueError("unknown_row_read_statement_rows_again: row 必须复制 read_statement_rows 返回的 "
                             "items[].row 行编号，不能填行名或来源编号。" + basis_error)
        source = index[row.row]
        try:
            columns = _aligned(request, row, source)
        except ValueError as exc:
            raise ValueError(str(exc) + basis_error) from exc
        for n, (period, (literal, sign)) in enumerate(zip(columns, source["values"])):
            if period is None:
                continue
            if sum(v.replace(",","")==literal.replace(",","") for v,_ in source["values"]) != 1:
                raise ValueError("ambiguous_repeated_amount_use_compare_periods_with_distinct_quotes")
            cells = series.setdefault(row.metric, {})
            if period in cells or (row.row, n) in used:
                raise ValueError("duplicate_cell_choose_one_revision")
            used.add((row.row,n))
            cells[period] = dict(source_id=source["source_id"], quote=source["quote"], literal=literal, sign=sign)
    selected = {label for cells in series.values() for label in cells}
    if any(not _FISCAL.fullmatch(label) for label in selected):
        raise ValueError("invalid_fiscal_label: 仅支持 YYYYQ1 至 Q4、YYYYH1、YYYYM9、YYYYFY。"
                         "滚动十二个月等其他列填 null 并移除对应 windows，或用原始行的公式计算。" + basis_error)
    if selected != set(request.windows):
        raise ValueError("windows_must_match_observed_periods: windows 只填各行非空列的期间，不含推算期。"
                         f"当前选用 {sorted(selected)}" + basis_error)
    if basis_error:
        raise ValueError(basis_error)
    return PeriodTable(operation="compare_periods", series=series, **request.model_dump(exclude={"operation","rows"}))
