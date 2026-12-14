"""Multiple individually replayable calculations over already authorized observations."""

from __future__ import annotations

import ast
from datetime import timedelta
from decimal import Decimal
import json
import re

from .source_bound_calculator import (
    CalculationOperand,
    FormulaTable,
    SourceBoundCalculation,
    calculate_from_sources,
)

# Store public row coordinates inside the existing replayed, hashed rationale.
# This keeps old CALC identities and source handoffs intact, including nested inputs.
_PREFIX = "financial-row-v1 "
_SPANS = {
    "Q1": (0, 1),
    "Q2": (1, 2),
    "Q3": (2, 3),
    "Q4": (3, 4),
    "H1": (0, 2),
    "M9": (0, 3),
    "FY": (0, 4),
}
_DAY = timedelta(days=1)


def table_fields(row):
    raw = row.get("rationale")
    if not isinstance(raw, str) or not raw.startswith(_PREFIX):
        return None
    try:
        meta = json.loads(raw[len(_PREFIX) :])
        keys = {"label", "period", "kind", "scope", "basis"}
        if (
            not isinstance(meta, dict)
            or set(meta) != keys
            or any(not isinstance(v, str) or len(v) > 480 for v in meta.values())
        ):
            return None
        if meta["kind"] not in ("input", "derived", "change", "batch", "check"):
            return None
        meta["check"] = (
            ("matched" if Decimal(row["value_decimal"]) == 0 else "mismatch")
            if meta["kind"] == "check"
            else None
        )
        return meta
    except (ValueError, ArithmeticError, KeyError, TypeError, RecursionError):
        return None


def _ref(row):
    return CalculationOperand(source_id=row["calculation_id"])


class _Sheet:
    def __init__(self, request, lookup):
        self.request, self.lookup = request, lookup
        self.saved = {}
        self.warnings = []
        self.checks = []

    def source(self, key):
        return self.saved[key] if key in self.saved else self.lookup(key)

    def add(self, label, period, kind, expression, operands, unit=None):
        if len(self.saved) >= 384:
            raise ValueError("table_too_large_split_by_metric_or_year")
        meta = dict(
            label=label,
            period=period,
            kind=kind,
            scope=self.request.scope,
            basis=self.request.basis,
        )
        req = SourceBoundCalculation(
            expression=expression,
            operands=operands,
            result_unit=unit or self.request.unit,
            rationale=_PREFIX
            + json.dumps(meta, ensure_ascii=False, separators=(",", ":")),
        )
        row = calculate_from_sources(req, self.source, reject_packing=True)
        self.saved[row["calculation_id"]] = row
        return row

    def difference(self, label, period, left, right):
        return self.add(
            label,
            period,
            "change",
            "current-prior",
            dict(current=_ref(left), prior=_ref(right)),
        )

    def check(self, label, period, components, total):
        if not components:
            raise ValueError("empty_reconciliation")
        unit = total["result_unit"]
        if any(v["result_unit"] != unit for v in components):
            raise ValueError("incompatible_reconciliation_units")
        while len(components) > 15:
            partial = []
            for i in range(0, len(components), 15):
                ops = {
                    f"x{j + 1}": _ref(r) for j, r in enumerate(components[i : i + 15])
                }
                partial.append(
                    self.add(
                        f"{label} 分项小计 {i // 15 + 1}",
                        period,
                        "derived",
                        "+".join(ops),
                        ops,
                        unit,
                    )
                )
            components = partial
        ops = {f"x{j + 1}": _ref(r) for j, r in enumerate(components)}
        diff = self.add(
            label,
            period,
            "check",
            "+".join(ops) + "-total",
            dict(ops, total=_ref(total)),
            unit,
        )
        self.checks.append(
            dict(
                **table_fields(diff),
                difference=diff["value_decimal"],
                unit=unit,
                calculation_id=diff["calculation_id"],
            )
        )

    def result(self):
        mismatch = any(r["check"] == "mismatch" for r in self.checks)
        status = (
            "mismatch"
            if mismatch
            else "incomplete"
            if self.warnings
            else "matched"
            if self.checks
            else "not_checked"
        )
        return dict(
            result_state="calculation_table",
            operation=self.request.operation,
            items=list(self.saved.values()),
            checks=self.checks,
            reconciliation=status,
            warnings=self.warnings,
            financial_semantics_verified=False,
            numeric_fact_authority=False,
            notice="按各行 CALC 编号追溯。差额为分项合计减对照值。非零时停止沿用受影响结论，先核对来源、期间和口径。缺项不可按零处理。算术相符仍须核实财务含义。",
        )


def _formulas(sheet, req):
    available = dict(req.inputs)
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,30}", k) for k in available):
        raise ValueError("invalid_input_name")
    used, results, periods = set(), {}, {}
    for row in req.rows:
        if row.key in available:
            raise ValueError("duplicate_row_key")
        try:
            parsed = ast.parse(row.expression, mode="eval")
        except SyntaxError as exc:
            raise ValueError("invalid_row_expression") from exc
        names = sorted({n.id for n in ast.walk(parsed) if isinstance(n, ast.Name)})
        if not names or not set(names).issubset(available):
            raise ValueError(f"unknown_or_forward_input:{row.key}")
        used.update(names)
        value = sheet.add(
            f"{row.key} · {row.label}",
            row.period,
            "batch",
            row.expression,
            {k: available[k] for k in names},
            row.unit,
        )
        results[row.key] = value
        available[row.key] = _ref(value)
        periods[row.key] = row.period
    if set(req.inputs) - used:
        raise ValueError("unused_table_inputs")
    for total, keys in req.reconcile.items():
        if (
            not keys
            or len(keys) != len(set(keys))
            or total in keys
            or not {total, *keys}.issubset(results)
            or any(periods[k] != periods[total] for k in keys)
        ):
            raise ValueError("invalid_reconciliation_members_or_periods")
        sheet.check(
            total + " 对账差额",
            periods[total],
            [results[k] for k in keys],
            results[total],
        )


def _label(span):
    a, b = span
    if a // 4 == (b - 1) // 4:
        for name, ends in _SPANS.items():
            if ends == (a % 4, b - 4 * (a // 4)):
                return str(a // 4) + name
    return f"{(b - 1) // 4}Q{(b - 1) % 4 + 1} TTM"


def _calendar(req):
    dates, spans = {}, {}
    balance = req.measure == "balance"
    for key, window in req.windows.items():
        if not re.fullmatch(r"[1-9][0-9]{3}(Q[1-4]|H1|M9|FY)", key):
            raise ValueError("invalid_fiscal_label")
        a, b = (4 * int(key[:4]) + n for n in _SPANS[key[4:]])
        if balance:
            if window.start != window.end:
                raise ValueError("balance_requires_snapshot_date")
            a = b - 1
        spans[key] = (a, b)
        if abs(window.end.year - int(key[:4])) > 1:
            raise ValueError("fiscal_year_date_mismatch")
        for q, dt in (
            [(b, window.end)]
            if balance
            else [(a, window.start - _DAY), (b, window.end)]
        ):
            if dates.setdefault(q, dt) != dt:
                raise ValueError("inconsistent_fiscal_boundaries")
    indices = sorted(dates)
    for i, j in zip(indices, indices[1:]):
        days = (dates[j] - dates[i]).days
        if not 76 * (j - i) <= days <= 106 * (j - i):
            raise ValueError("irregular_or_incompatible_periods_split_and_explain")
    return dates, spans


def _periods(sheet, req):
    dates, spans = _calendar(req)
    balance = req.measure == "balance"
    if req.total is not None and (req.total not in req.series or len(req.series) < 2):
        raise ValueError("total_requires_separate_components")
    if set(req.windows) != {k for cells in req.series.values() for k in cells}:
        raise ValueError("windows_must_match_observed_periods")
    if sum(map(len, req.series.values())) > 120:
        raise ValueError("too_many_period_inputs_split_table")

    def period(span):
        a, b = span
        return _label(span) + (
            " " + str(dates[b]) if balance else f" {dates[a] + _DAY}/{dates[b]}"
        )

    tables = {}
    issuers = set()
    seen_inputs = set()
    for name, cells in req.series.items():
        if not name.strip() or len(name) > 100 or not cells:
            raise ValueError("invalid_or_empty_series")
        values = {}
        metric_ids = set()
        for key, cell in cells.items():
            span = spans[key]
            if span in values or not cell.source_id or cell.assumption_note:
                raise ValueError("require_one_observed_value_per_period")
            src = sheet.source(cell.source_id)
            pin = (src or {}).get("project_input") or {}
            converted = pin.get("kind") == "sec"
            if not src or (src.get("result_state") == "non_authoritative_metric" and not converted):
                raise ValueError("period_input_requires_original_observation")
            if converted:
                if (pin.get("unit") != req.unit or pin.get("end") != str(req.windows[key].end)
                    or (not balance and pin.get("start") != str(req.windows[key].start))
                    or (balance and pin.get("start")) or not pin.get("ticker") or not pin.get("concept")
                    or cell.sign != 1):
                    raise ValueError("project_disclosure_period_unit_or_sign_mismatch")
                issuers.add(pin["ticker"])
                metric_ids.add(pin["concept"])
            identity = src.get("entity_id") or src.get("issuer_id") or src.get("ticker")
            if identity:
                issuers.add(identity)
            if src.get("result_state") in ("numeric_fact","sec_observation"):
                if cell.sign != 1 or cell.observation_field:
                    raise ValueError("structured_input_use_original_sign")
                for field, expected in (
                    ("unit", req.unit),
                    ("period_end", str(req.windows[key].end)),
                    ("period_start", str(req.windows[key].start)),
                ):
                    known = src.get(field)
                    if field == "period_start" and balance and not known:
                        continue
                    if str(known or "") != expected:
                        raise ValueError("incompatible_or_missing_" + field)
                metric = src.get("concept") or src.get("metric_id")
                if metric:
                    metric_ids.add(metric)
            if req.total is not None:
                marker = (
                    span,
                    cell.source_id,
                    cell.quote,
                    cell.literal,
                    str(cell.observation_field),
                )
                if marker in seen_inputs:
                    raise ValueError(
                        "duplicate_reconciliation_input_check_column_and_source"
                    )
                seen_inputs.add(marker)
            literal = (cell.literal or "").strip()
            if (
                literal
                and cell.quote
                and re.search(
                    r"[\(（]\s*[$€£¥]?\s*" + re.escape(literal) + r"\s*[\)）]",
                    cell.quote,
                )
                and cell.sign != -1
            ):
                raise ValueError(
                    "parenthesized_amount_verify_sign_use_minus_one_or_batch_for_nonnegative"
                )
            if literal.startswith("-") and cell.sign == -1:
                raise ValueError("duplicate_negative_sign")
            operand = CalculationOperand.model_validate(
                cell.model_dump(exclude={"sign"})
            )
            values[span] = sheet.add(
                name,
                period(span),
                "input",
                "-v" if cell.sign == -1 else "v",
                {"v": operand},
            )
        if len(metric_ids) > 1 or len(issuers) > 1:
            raise ValueError("incompatible_issuer_or_series_identity")
        if not balance:
            # Only infer within the same fiscal year from additive, adjacent flows.
            for year in sorted({a // 4 for a, b in values}):
                start = year * 4
                for n in (2, 3, 4):
                    cum, prev, quarter = (
                        (start, start + n),
                        (start, start + n - 1),
                        (start + n - 1, start + n),
                    )
                    if prev in values and cum in values:
                        if quarter in values:
                            sheet.check(
                                name + " 累计核对",
                                period(cum),
                                [values[prev], values[quarter]],
                                values[cum],
                            )
                        else:
                            values[quarter] = sheet.add(
                                name,
                                period(quarter),
                                "derived",
                                "ytd-prior_ytd",
                                dict(
                                    ytd=_ref(values[cum]), prior_ytd=_ref(values[prev])
                                ),
                            )
                    elif cum in values and quarter in values:
                        # No independent check against our own difference.
                        values[prev] = sheet.add(
                            name,
                            period(prev),
                            "derived",
                            "ytd-quarter",
                            dict(ytd=_ref(values[cum]), quarter=_ref(values[quarter])),
                        )
                    elif prev in values and quarter in values:
                        values[cum] = sheet.add(
                            name,
                            period(cum),
                            "derived",
                            "prior_ytd+quarter",
                            dict(
                                prior_ytd=_ref(values[prev]),
                                quarter=_ref(values[quarter]),
                            ),
                        )
            for end in sorted(
                dates
            ):  # Rolling windows keep the actual fiscal boundaries.
                parts = [(i, i + 1) for i in range(end - 4, end)]
                if (end - 4, end) not in values and all(k in values for k in parts):
                    ops = {f"q{i + 1}": _ref(values[k]) for i, k in enumerate(parts)}
                    values[end - 4, end] = sheet.add(
                        name, period((end - 4, end)), "derived", "+".join(ops), ops
                    )
                start = (end - 1) // 4 * 4
                bridge = [(start - 4, start), (start - 4, end - 4), (start, end)]
                if end != start + 4 and all(k in values for k in bridge):
                    prior, old, now = (values[k] for k in bridge)
                    roll = (end - 4, end)
                    alt = sheet.add(
                        name + " 滚动累计法",
                        period(roll),
                        "derived",
                        "fy-old_ytd+new_ytd",
                        dict(fy=_ref(prior), old_ytd=_ref(old), new_ytd=_ref(now)),
                    )
                    if roll in values:
                        sheet.check(
                            name + " 滚动两种算法", period(roll), [values[roll]], alt
                        )
                    else:
                        values[roll] = alt
        tables[name] = {}
        for span, row in sorted(values.items()):
            a, b = span
            tables[name][span, ""] = row
            for offset, title in ((4, "同比差额"), (1, "环比差额")):
                if offset == 1 and b - a != 1:
                    continue
                prior = a - offset, b - offset
                if prior not in values:
                    continue
                tag = period(span) + " 对 " + period(prior)
                tables[name][span, title] = sheet.difference(
                    name + " " + title, tag, row, values[prior]
                )
        latest = max(b for a, b in values)
        for span in values:
            if span[1] == latest and (span, "同比差额") not in tables[name]:
                sheet.warnings.append(
                    name + " " + period(span) + " 缺同口径上年同期，未计算同比。"
                )
    keys = set().union(*(t.keys() for t in tables.values()))
    for span, title in sorted(keys):
        missing = [name for name, t in tables.items() if (span, title) not in t]
        if missing:
            sheet.warnings.append(f"{period(span)} {title} 缺少 " + "、".join(missing))
        elif req.total is not None:
            sheet.check(
                req.total + " " + title + " 对账差额",
                period(span),
                [t[span, title] for name, t in tables.items() if name != req.total],
                tables[req.total][span, title],
            )
    signals = []
    for name, t in tables.items():
        for ((a, b), title), row in t.items():
            if title != "同比差额" or b - a != 1 or a % 4 == 0:
                continue
            cum = (a - a % 4, b)
            prev = (cum[0], a)
            for other in (cum, prev):
                peer = t.get((other, title))
                if not peer:
                    continue
                product = Decimal(row["value_decimal"]) * Decimal(peer["value_decimal"])
                if product and (other == prev or product < 0):
                    meaning = (
                        "单季与累计同比反向"
                        if other == cum
                        else "此前累计与本季同比同向"
                        if product > 0
                        else "此前累计与本季同比反向"
                    )
                    signals.append(
                        dict(
                            label=name,
                            signal=meaning,
                            period=period((a, b)),
                            rows=[row["calculation_id"], peer["calculation_id"]],
                        )
                    )
    return signals


def calculate_table(request, lookup):
    sheet = _Sheet(request, lookup)
    try:
        if isinstance(request, FormulaTable):
            _formulas(sheet, request)
            signals = []
        else:
            signals = _periods(sheet, request)
    except KeyError as e:
        raise ValueError("source_not_observed_read_original_first") from e
    return dict(sheet.result(), signals=signals)


def compact_table(result):
    """A model-only index. Original receipts remain available by row and JSON pointer."""
    if result.get("result_state") != "calculation_table" or not result.get("items"):
        return result
    rows = []
    for i, row in enumerate(result["items"]):
        meta = table_fields(row)
        if not meta:
            return result
        fields = {
            k: row[k]
            for k in ("calculation_id", "expression", "value_decimal", "result_unit")
        }
        fields.update({k: meta[k] for k in ("label", "period", "kind", "check")})
        fields["inputs"] = "/items/" + str(i) + "/operands"
        fields["bindings"] = {
            k: v.get("source_id")
            or {"assumption": v.get("assumption_note"), "value": v["value_decimal"]}
            for k, v in row["operands"].items()
        }
        rows.append(fields)
    return {
        **result,
        "items": rows,
        "scope": meta["scope"],
        "basis": meta["basis"],
        "checks": [c["calculation_id"] for c in result.get("checks", [])],
        "readback": "逐行引用 CALC。用 read_saved_result 按 inputs 路径回读完整来源、数值与假设。",
    }


def public_summary(body):
    """Only aggregate labels and CALC links from server-produced calculation tables."""
    if body.get("operation") not in ("batch", "compare_periods") or body.get(
        "reconciliation"
    ) not in ("matched", "mismatch", "incomplete", "not_checked"):
        return {}
    return dict(
        operation=body["operation"],
        reconciliation=body["reconciliation"],
        warnings=[s[:500] for s in body.get("warnings", []) if isinstance(s, str)],
        signals=[
            dict(
                label=s["label"][:120],
                signal=s["signal"][:100],
                period=s["period"][:120],
                rows=s["rows"],
            )
            for s in body.get("signals", [])
            if isinstance(s, dict)
            and all(isinstance(s.get(k), str) for k in ("label", "signal", "period"))
            and isinstance(s.get("rows"), list)
            and len(s["rows"]) == 2
            and all(
                isinstance(v, str) and re.fullmatch(r"CALC::[a-f0-9]{24}", v)
                for v in s["rows"]
            )
        ],
    )
