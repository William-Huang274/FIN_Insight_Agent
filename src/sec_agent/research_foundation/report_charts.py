"""Small source-bound chart contract; plotting belongs to the renderer."""
from decimal import Decimal
from copy import deepcopy
import json
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .source_bound_calculator import CalculationOperand, SourceBoundCalculation, calculate_from_sources


class ChartPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=90)
    series: str = Field(default="", max_length=80)
    source: CalculationOperand


class ReportChart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=160)
    kind: Literal["bar", "line"] = "bar"
    unit: str = Field(min_length=1, max_length=80)
    scale_divisor: Literal[1, 1000, 1000000, 1000000000] = 1
    after_heading: str = Field(default="", max_length=250,
        description="Optional exact Markdown heading text (without #). Place chart at the end of that section, near its discussion. Empty preserves legacy appendix placement.")
    points: list[ChartPoint] = Field(min_length=2, max_length=36)
    interpretation: str = Field(min_length=10, max_length=1200,
        description="Explain the relationship, comparison periods and relevant caveat; no unsupported causal claim.")


class ReportChartBindingError(ValueError):
    """Return every failed point so a local repair does not guess the location."""
    def __init__(self, issues):
        self.issues = issues
        super().__init__('; '.join(f"{i['path']}: {i['message']}" for i in issues))


def bind_report_charts(charts, source_lookup):
    bound, issues = [], []
    for chart_index, chart in enumerate(charts):
        if len({(p.label, p.series) for p in chart.points}) != len(chart.points):
            issues.append({'path': f'charts.{chart_index}.points',
                'message': 'chart_duplicate_label_series_would_hide_values'})
            continue
        points = []
        for point_index, point in enumerate(chart.points):
            try:
                if not point.source.source_id or point.source.assumption_note:
                    raise ValueError("chart_points_require_observed_sources_not_unsourced_values")
                item = source_lookup(point.source.source_id)
                if item.get('result_state') in {'source_bound_passage', 'reviewed_evidence'} and (
                        not point.source.quote or point.source.literal is None):
                    raise ValueError('prose_chart_point_requires_literal_and_exact_quote; '
                        'source_id alone suffices only for a structured numeric fact or saved calculation')
                if item.get("project_input") and item["project_input"]["unit"] != chart.unit:
                    raise ValueError("chart_unit_differs_from_project_input_use_scale_divisor")
                if item.get("result_state") in ("numeric_fact","sec_observation") and item.get("unit") != chart.unit:
                    raise ValueError("chart_unit_differs_from_numeric_fact_use_scale_divisor")
                if item.get("arithmetic_verified") is True and item.get("result_state") == "non_authoritative_metric":
                    value = Decimal(item["value_decimal"])
                    provenance = {"calculation": item}
                else:
                    result = calculate_from_sources(SourceBoundCalculation(expression="v", operands={"v": point.source},
                        result_unit=chart.unit, rationale="Read source value for chart; labels and comparability require independent review"), source_lookup)
                    value = Decimal(result["value_decimal"])
                    provenance = result["operands"]["v"]
            except ValueError as exc:
                issues.append({'path': f'charts.{chart_index}.points.{point_index}.source',
                    'source_id': point.source.source_id, 'label': point.label, 'message': str(exc)})
                continue
            points.append({"label": point.label, "series": point.series, "value": float(value / chart.scale_divisor),
                "source_id": point.source.source_id, "provenance": provenance})
        bound.append({**chart.model_dump(mode="json", exclude={"points"}), "points": points,
            "numeric_fact_authority": False, "notice": "图示依据已观察来源，缩放和算术不代表财务可比性已获独立验证。"})
    if issues:
        raise ReportChartBindingError(issues)
    return bound


def chart_submission_view(chart):
    """Recover the existing input schema from host-bound output, not new values."""
    return {**{k: chart[k] for k in ("title", "kind", "unit", "interpretation")},
        "scale_divisor": chart.get("scale_divisor", 1), "after_heading": chart.get("after_heading", ""),
        "points": [{"label": p["label"], "series": p.get("series", ""),
            "source": {"source_id": p["source_id"], **{k: p.get("provenance", {})[k]
                for k in ("literal", "quote") if k in p.get("provenance", {})}}} for p in chart["points"]]}


def chart_calculation_sources(*reports):
    """Reuse immutable arithmetic already bound by the host in this session.

    These are server artifacts, never caller-supplied model chart values. Keep
    the original operands and non-authoritative status; no new source admission.
    """
    sources = {}
    for report in reports:
        for chart in report.get("charts", []):
            for point in chart.get("points", []):
                calculation = point.get("provenance", {}).get("calculation")
                if calculation is None:
                    continue
                ref = point["source_id"]
                if (calculation.get("calculation_id") != ref or calculation.get("result_state") != "non_authoritative_metric"
                        or calculation.get("arithmetic_verified") is not True or calculation.get("numeric_fact_authority") is not False):
                    raise ValueError("saved_chart_calculation_binding_invalid:" + ref)
                if ref in sources and sources[ref] != calculation:
                    raise ValueError("saved_chart_calculation_conflict:" + ref)
                sources[ref] = deepcopy(calculation)
    return sources


def chart_source_records(report):
    """Project saved chart operands for inspection, not new source admission."""
    grouped = {}
    for chart in report.get("charts", []):
        for point in chart.get("points", []):
            ref, provenance = point["source_id"], point.get("provenance", {})
            if not provenance:
                continue
            source = deepcopy(provenance.get("source_provenance", {}))
            row = grouped.setdefault(ref, {**source, "source_id": ref,
                "title": source.get("title", "图表已保存的来源与取数依据"),
                "numeric_fact_authority": source.get("numeric_fact_authority", False), "bindings": []})
            row["bindings"].append({"chart": chart["title"], "label": point["label"],
                "series": point.get("series", ""), "provenance": deepcopy(provenance)})
    for row in grouped.values():
        row["text"] = json.dumps({"chart_source_bindings": row.pop("bindings")}, ensure_ascii=False, indent=2)
        row["usage"] = "Saved source-bound chart operands/exact quotes; not the full original document or independent semantic verification."
    return grouped
