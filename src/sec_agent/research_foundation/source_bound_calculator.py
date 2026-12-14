"""Small FIN provenance adapter over simpleeval + decimal, never Python eval.

The mature evaluator parses arithmetic. FIN binds operands to source observations
or explicit assumptions. Arithmetic correctness does not validate financial
comparability, source reliability, units, extraction meaning or causality.
"""
from __future__ import annotations

import ast
from copy import deepcopy
from decimal import Decimal, localcontext
import operator
from datetime import date
from typing import Literal
import re
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, model_validator
from simpleeval import SimpleEval

from .organization_source_request import READ_SOURCE_PASSAGES
from .source_quotes import resolve_quote

from sec_agent.agent_runtime.research_graph_contracts import canonical_sha256


# Han prose does not delimit printed Arabic numbers with spaces. Keep other
# Unicode word characters as identifier boundaries (e.g. FP8 and é8), while
# allowing the exact number in Chinese sentences. This does not infer units.
_NUMERIC_IDENTIFIER_CHAR = r"[^\W\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]"
_NUMERIC_START = rf"(?<!{_NUMERIC_IDENTIFIER_CHAR})(?<![.,])"
_NUMERIC_END = rf"(?!{_NUMERIC_IDENTIFIER_CHAR}|[.,]\d)"


# Narrow layout repair. Only an explicit thousands comma provides a
# grouping anchor. Never join space-separated columns or cross line breaks.
_GROUP_SPACE = r"[ \t\u00a0\u2009\u202f]{0,3}"
_GROUPED = re.compile(_NUMERIC_START + r"-?[0-9]{1,3}(?:" + _GROUP_SPACE +
                      "," + _GROUP_SPACE + ("[0-9]" + _GROUP_SPACE) * 2 +
                      r"[0-9])+(?:\.[0-9]+)?" + _NUMERIC_END)


def _layout_number(quote, literal):
    def digits(value):
        return re.sub(r"[, \t\u00a0\u2009\u202f]", "", value)

    spans = [m for m in _GROUPED.finditer(quote)
             if not re.search(r"[\d][,.][^\S\r\n]*$|[-−][^\S\r\n]*$", quote[:m.start()])
             and not re.match(r"[^\S\r\n]*[.,][^\S\r\n]*\d", quote[m.end():])]
    matches = [m for m in spans if digits(m.group()) == digits(literal)]
    return matches[0] if len(matches) == 1 else None


# East Asian reports often express one amount in consecutive powers of
# 10,000. Never authorize an isolated component as the entire amount.
_SCALES = {"兆": 12, "億": 8, "亿": 8, "万": 4, "萬": 4}
_COMPONENT = r"(?:\d{1,3}(?:[,，]\d{3}){1,5}|\d{1,18})"
_COMPOUND = re.compile(r"(?<![\d.,，])(?:" + _COMPONENT + r"\s*[兆億亿万萬]\s*){2,}")
_PART = re.compile("(" + _COMPONENT + r")\s*([兆億亿万萬])")


def _compound_binding(text, quote, literal):
    if not any(c in text for c in _SCALES):
        return
    number = literal.replace(",","")
    possible = []
    for found in _COMPOUND.finditer(text):
        token = found.group().rstrip()
        parts = _PART.findall(token)
        digits = [str(int(n.replace(",","").replace("，",""))) for n,_ in parts]
        if number in digits and (token in quote or quote in token or any(
            n in quote and str(int(n.replace(",","").replace("，",""))) == number for n,_ in parts)):
            raise ValueError("compound_amount_partial_literal: never use an isolated component. "
                             "Keep the complete quoted amount and cite disclosed changes directly.")
        if token not in quote or quote.count(token)!=1:
            continue
        scales = [_SCALES[u] for _,u in parts]
        if any(a-b!=4 for a,b in zip(scales,scales[1:])) or any(int(n)>=10000 for n in digits[1:]):
            continue
        if re.search(r"[-−△(（]\s*$",text[:found.start()]) or re.match(r"\s*\d", text[found.end():]):
            continue
        full = sum(int(n)*10**(scale-scales[-1]) for n,scale in zip(digits,scales))
        if str(full)==number:
            possible.append((re.search(re.escape(token),quote),parts[-1][1]))
    if len(possible)==1:
        return possible[0]


class ObservationField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    start_utc: str
    end_utc: str
    field: str = Field(description="Exact observed market field: open, high, low, close or volume. A bar close is not necessarily a daily close.")


class CalculationOperand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    based_on: str | None = Field(default=None, min_length=1, max_length=500,
        description="For a revised scenario supply the observed project source ID, new literal and assumption_note explaining the change. For unchanged reuse use source_id instead.")
    independent: bool = Field(default=False, description="Set only for an independently justified assumption even if a project value happens to match. Explain in assumption_note.")
    source_id: str | None = Field(default=None, min_length=1, max_length=500,
        description="Copy the passage_id from an actually read source, an observed SQL/Evidence ID, or a saved CALC ID. A CHUNK/node_id, UPLOAD/document_id, WEB/document_id or SOURCELOC candidate_id is a navigation locator, NOT a calculator source ID; read it and use the returned PASSAGE ID. For S2 or a saved calculation only source_id is needed; the host reads the number. A calculation never becomes S2 authority.")
    literal: str | None = Field(default=None, min_length=1, max_length=64,
        description="For prose copy the decimal numeric substring printed in the quote, including commas: quote 'Revenue $2,225 million' uses literal '2,225', not '2225' or '$2,225 million'. Exclude percent symbols, currency symbols, units and parentheses; no exponent notation. Do not put a derived difference/ratio here: bind originals and calculate in expression. For S2/saved CALC omit this. Parentheses/sign interpretation belongs explicitly in expression and rationale.")
    quote: str | None = Field(default=None, min_length=1, max_length=4000,
        description="Contiguous source quote containing the literal; no paraphrase or ellipsis. Unique whitespace/table empty-cell layout differences can be restored with an original-input receipt; numbers, signs and nonempty cells must match. The author must check column and period meaning.")
    assumption_note: str | None = Field(default=None, min_length=1, max_length=1000,
        description="Required for an unsourced scenario/scale/day-count input. It will remain an explicit assumption, never source truth.")
    observation_field: ObservationField | None = Field(default=None,
        description="For an observed market passage, select exact start_utc, end_utc and field; omit quote and literal. Runtime reads the original value, never the display-rounded number.")


class SourceBoundCalculation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    expression: str = Field(min_length=1, max_length=1000,
        description="Arithmetic using the operand KEYS, parentheses and + - * /. Example: expression '(a-b)-(c-d)' with operands a,b,c,d bound to original source numbers. Every declared operand key must occur; never substitute raw source numbers into the formula and leave their bindings unused. Small integer scale constants allowed; decimals use operands. No functions, attributes, powers or code.")
    operands: dict[str, CalculationOperand] = Field(min_length=1, max_length=16,
        description="Operand keys are case-sensitive ASCII identifiers: a letter followed by up to 31 letters, digits or underscores. Use exactly the same names in expression.")
    result_unit: str = Field(min_length=1, max_length=256,
        description="Your declared result unit, preferably a short unit label; put explanation in rationale. Preserved verbatim, not normalized or a proof of dimensional or financial comparability.")
    rationale: str = Field(min_length=1, max_length=2000,
        description="State the question this calculation answers and its period/unit choices. For a ratio explain the economic numerator, denominator and adjustments actually applied. Use this existing field, not an additional plan or form. Arithmetic verification does not validate that interpretation.")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class FormulaRow(_Strict):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,30}$")
    label: str = Field(min_length=1, max_length=120)
    period: str = Field(min_length=1, max_length=80)
    expression: str = Field(min_length=1, max_length=1000, description="Use inputs or previous row keys. One independently meaningful result per row.")
    unit: str = Field(min_length=1, max_length=64)


class FormulaTable(_Strict):
    operation: Literal["batch"]
    scope: str = Field(min_length=1, max_length=120)
    basis: str = Field(min_length=1, max_length=480, description="One short statement of comparability, signs, scaling and assumptions. Put interpretation in the answer.")
    inputs: dict[str, CalculationOperand] = Field(min_length=1, max_length=96)
    rows: list[FormulaRow] = Field(min_length=1, max_length=48)
    reconcile: dict[str, list[str]] = Field(default_factory=dict, description="Optional total row key -> distinct component row keys. Same unit and period. Returns sum minus total.")

    @model_validator(mode="before")
    @classmethod
    def bind_printed_signs(cls, raw):
        """Express explicit period-style signs in the replayable batch expression."""
        if not isinstance(raw, dict) or not isinstance(raw.get("inputs"), dict):
            return raw
        inputs, negatives = dict(raw["inputs"]), set()
        for key, op in inputs.items():
            if not isinstance(op, dict) or "sign" not in op:
                continue
            sign = op["sign"]
            if type(sign) is not int or sign not in (1,-1):
                raise ValueError("invalid_batch_sign")
            if sign < 0:
                value, quote = op.get("literal"), op.get("quote")
                if (not op.get("source_id") or not isinstance(quote,str)
                        or not isinstance(value,str) or not re.fullmatch(r"\d[\d,]*(?:\.\d+)?",value)
                        or len(re.findall(r"(?<![\d.,])"+re.escape(value)+r"(?![\d.,])",quote)) != 1
                        or not re.search(r"[(（][\s|$€£¥]*"+re.escape(value)+r"[\s|]*[)）]",quote)):
                    raise ValueError("batch_sign_requires_unique_parenthesized_source_amount")
                negatives.add(key)
            inputs[key] = {k:v for k,v in op.items() if k != "sign"}
        if not negatives:
            return {**raw,"inputs":inputs}
        if not isinstance(raw.get("rows"),list) or not all(isinstance(r,dict) for r in raw["rows"]):
            raise ValueError("batch_sign_requires_explicit_formula_rows")
        rows = []
        for row in raw["rows"]:
            if isinstance(row,dict) and isinstance(row.get("expression"),str):
                expr = re.sub(r"\b[A-Za-z_]\w*\b",
                              lambda m: "(-"+m[0]+")" if m[0] in negatives else m[0], row["expression"])
                row = {**row,"expression":expr}
            rows.append(row)
        return {**raw, "inputs":inputs, "rows":rows}


class FiscalWindow(_Strict):
    start: date
    end: date


class PeriodCell(CalculationOperand):
    sign: Literal[1, -1] = Field(default=1, description="Use -1 for parenthesized unsigned printed amounts. Keep signed source values as printed.")


class PeriodTable(_Strict):
    operation: Literal["compare_periods"]
    scope: str = Field(min_length=1, max_length=120, description="One issuer and reporting perimeter.")
    basis: str = Field(min_length=1, max_length=480, description="State fiscal calendar, consistent revisions, sign and scale briefly. Split incompatible versions.")
    unit: str = Field(min_length=1, max_length=64, description="One common source unit including scale. Do not mix currencies or multipliers.")
    measure: Literal["flow", "balance"] = Field(description="Only additive flows. Balances compare ending snapshots without differencing YTD into quarters. Never sum ratios or per-share data.")
    windows: dict[str, FiscalWindow] = Field(min_length=1, max_length=48, description="Fiscal labels such as 2025Q1, 2025Q2, 2025Q3, 2025Q4, 2025H1, 2025M9, 2025FY -> actual inclusive dates. Balance start=end.")
    series: dict[str, dict[str, PeriodCell]] = Field(min_length=1, max_length=40, description="Metric label -> fiscal label -> observed operand. Omit missing values. Compare like periods, derive quarters from cumulative flows and compute rolling four quarters when possible.")
    total: str | None = Field(default=None, description="When set, reconcile all other series against this reported total for every comparable window.")


CalculationRequest = SourceBoundCalculation | FormulaTable | PeriodTable


def parse_calculation(raw):
    from pydantic import TypeAdapter
    return TypeAdapter(CalculationRequest).validate_python(raw)


def calculation_rows(body):
    if body.get("result_state") == "calculation_table":
        rows = body.get("items")
        if not isinstance(rows, list) or not rows or any(
            not isinstance(row, dict) or row.get("result_state") != "non_authoritative_metric"
            or row.get("arithmetic_verified") is not True or row.get("numeric_fact_authority") is not False
            or not row.get("calculation_id") for row in rows
        ):
            raise ValueError("invalid_calculation_table")
        return rows
    return [body]


def run_calculation(request, lookup):
    if isinstance(request, SourceBoundCalculation):
        if request.rationale.startswith("financial-row-v1 "):
            raise ValueError("reserved_table_metadata_use_batch")
        return calculate_from_sources(request, lookup, reject_packing=True)
    from .period_calculations import calculate_table
    return calculate_table(request, lookup)


def _number(literal: str) -> Decimal:
    # Preserve decimal arithmetic; literal matching is separate from source meaning.
    if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", literal):
        raise ValueError("numeric_literal_requires_plain_decimal_no_percent_or_exponent")
    value = Decimal(literal.replace(",", ""))
    if not value.is_finite() or abs(value) > Decimal("1e36"):
        raise ValueError("numeric_operand_out_of_range")
    return value


def source_items_from_tool(tool_name: str, body: dict) -> dict[str, dict]:
    """Normalize successful MCP data responses, never model text or previews.

    Callers own their native messages/composition lifetime. This is a projection,
    not another source store or evidence-admission system.
    """
    if tool_name in {"query_official_research_data","read_sec_facts"}:
        return deepcopy(body.get("verified_sec_inputs",{}))
    if tool_name in {"read_project_asset","read_research_archive"} and body.get("operation") == "read":
        # Only trusted successful tool artifacts enter this adapter. Text, directory
        # hits and copied reference strings cannot register a calculation.
        return deepcopy(body.get("source_items", {}))
    if tool_name in {'read_public_source', 'read_market_prices', 'read_market_expectations', 'search_filing_disclosure', READ_SOURCE_PASSAGES}:
        tool_name = 'read_source_document'
    if tool_name == 'query_public_data' and body.get('status') == 'ok':
        # Only exact, acquired original passages can enter the calculator. The
        # normalized third-party table is deliberately not promoted here.
        return {p['passage_id']: dict(p) for p in body.get('items', [])
                if p.get('result_state') == 'source_bound_passage' and p.get('writer_citable') is True
                and p.get('numeric_fact_authority') is False
                and p.get('source_kind') == 'forecast_original' and p.get('passage_id') and p.get('passage')}
    if tool_name == "query_company_financial_facts" and body.get("authority_state") == "s2_numeric_fact_query_result":
        return {f["numeric_fact_id"]: {**f, "result_state": "numeric_fact"}
                for row in body.get("results", []) if row.get("status") == "resolved"
                for f in row.get("facts", []) if f.get("numeric_fact_authority") is True}
    if tool_name == "read_source_document" and body.get("operation") in {"read", "search"}:
        return {p["passage_id"]: dict(p) for p in body.get("items", [])
                if p.get("result_state") == "source_bound_passage" and p.get("writer_citable") is True
                and p.get("numeric_fact_authority") is False and p.get("passage_id") and p.get("passage")}
    if tool_name == "read_reviewed_evidence" and body.get("authority_state") == "reviewed_evidence_read":
        return {p["evidence_id"]: {**p, "result_state": "reviewed_evidence", "numeric_fact_authority": False}
                for p in body.get("evidence", []) if p.get("writer_citable") is True}
    if tool_name == "calculate_research_metric" and body.get("result_state") == "calculation_table":
        return {x["calculation_id"]: deepcopy(x) for x in calculation_rows(body)}
    if (tool_name == "calculate_research_metric" and body.get("result_state") == "non_authoritative_metric"
            and body.get("arithmetic_verified") is True and body.get("numeric_fact_authority") is False):
        return {body["calculation_id"]: deepcopy(body)}
    return {}


def source_observation_identity(item):
    """Compare evidence identity independently of equivalent read navigation.

    Full original receipts remain unchanged. For market pages the requested
    page capacity is not evidence: different limits can return identical bars.
    Content, capture, window, symbol, interval and actual offsets still match.
    """
    from datetime import datetime, timezone
    value = deepcopy(item)
    for key in ('operand_source_aliases', 'fact_request_id', 'mcp_receipt_chain', 'table_summary',
                'source_tool_lane_receipt_id'):
        value.pop(key, None)
    if value.get('source_kind') == 'market_observations':
        locator = value.get('source_locator', {})
        locator.pop('limit', None)
        readback = value.get('readback', {})
        args = readback.get('arguments', {})
        if readback.get('tool') == 'read_market_prices':
            args.pop('limit', None)
            for key in ('start', 'end'):
                try:
                    instant = datetime.fromisoformat(args[key])
                    if instant.tzinfo is not None:
                        args[key] = instant.astimezone(timezone.utc).isoformat()
                except (KeyError, TypeError, ValueError):
                    pass  # Invalid or missing navigation does not become equivalent.
    return value


def sources_from_receipts(receipts) -> dict[str, dict]:
    """Project trusted successful tool receipts without a framework transcript.

    Callers authenticate this stream; this is not an ingress for model/browser
    objects. Restored sources still go through the existing authorized reader.
    """
    names = {"query_financial_data": "query_company_financial_facts",
             "read_task_material": "read_source_document", "read_handoff_material": "read_source_document",
             "read_company_library": "read_source_document"}
    result = {}
    for receipt in receipts:
        body = receipt.get("artifact")
        if receipt.get("status") != "success" or receipt.get("failure") or not isinstance(body, dict):
            continue
        name = receipt.get("name")
        if name in {"read_handoff_evidence", "read_delegated_evidence", "read_saved_knowledge"}:
            result.update(deepcopy(body.get("source_items", {})))
        else:
            result.update(source_items_from_tool(names.get(name, name), body))
    return result


def source_items_from_observations(observations) -> dict[str, dict]:
    """Restore a trusted native notebook's calculator inputs, never model notes.

    Called by host composition, not exposed as an MCP tool. Existing source
    adapters retain their authority checks; failed results and navigation cannot
    acquire calculation authority merely by being present in a saved notebook.
    """
    sources = {}
    for observation in observations:
        if observation.get("status") != "success" or observation.get("failure"):
            continue
        for item in observation.get("content", []):
            if not isinstance(item, dict):
                continue
            if item.get("result_state") == "numeric_fact":
                sources.update(source_items_from_tool("query_company_financial_facts", {
                    "authority_state": "s2_numeric_fact_query_result", "results": [{"status": "resolved", "facts": [item]}]}))
            elif item.get("result_state") == "source_bound_passage":
                sources.update(source_items_from_tool("read_source_document", {"operation": "read", "items": [item]}))
            elif item.get("result_state") == "reviewed_evidence":
                sources.update(source_items_from_tool("read_reviewed_evidence", {"authority_state": "reviewed_evidence_read", "evidence": [item]}))
            elif item.get("result_state") == "non_authoritative_metric":
                sources.update(source_items_from_tool("calculate_research_metric", item))
    return deepcopy(sources)


class ObservedSourceRegistry:
    """One composition's sources, shared by readers and trusted task handoffs.

    This is a projection of original receipts, not a new evidence store. Only
    host code restores observations; no model-facing registration tool exists.
    """

    def __init__(self, observations=()):
        self._sources = source_items_from_observations(observations)

    def restore(self, observations):
        self._sources.update(source_items_from_observations(observations))

    def remember(self, tool_name, body):
        self._sources.update(source_items_from_tool(tool_name, body))

    def get(self, source_id):
        item = self._sources.get(source_id)
        return deepcopy(item) if item is not None else None

    def snapshot(self):
        """Host-only copy for navigation over the same successful originals."""
        return deepcopy(self._sources)


def operand_binding_feedback(parsed, operands):
    """Compare identifiers only; the author owns the formula and all bindings."""
    used = {node.id for node in ast.walk(parsed) if isinstance(node, ast.Name)}
    missing = sorted(used.difference(operands))
    unused = sorted(set(operands).difference(used))
    if missing or unused:
        return ("formula_names_must_match_operands_no_unused_source_binding: "
                f"missing_bindings={missing!r}, unused_bindings={unused!r}. "
                "Check the intended expression. Supply a source binding for each missing sourced term "
                "or revise the expression; supply only operands the expression uses.")
    return None


class OperandSourceError(ValueError):
    def __init__(self, code, name, operand, *, observed_text=None, observed_item=None):
        super().__init__(code)
        self.code, self.name, self.operand = code, name, operand
        self.observed_text = observed_text
        self.observed_item = observed_item


def _bind_operand(name, operand, source_lookup):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", name):
        raise ValueError("operand_name_must_be_ascii_identifier")
    if operand.source_id is None:
        if operand.observation_field is not None:
            raise ValueError("observation_field_requires_observed_source")
        if not operand.assumption_note or operand.literal is None or operand.quote is not None:
            raise ValueError("unsourced_operand_requires_literal_and_explicit_assumption")
        value = _number(operand.literal)
        binding = {"assumption_note": operand.assumption_note, "authority": "assumption"}
        if operand.based_on:
            old = source_lookup(operand.based_on)
            if not old.get("project_input") or operand.independent:
                raise ValueError("revision_requires_one_observed_project_input")
            binding.update(based_on=operand.based_on, project_input=old["project_input"],
                           original_value=old["value_decimal"], relationship="revised")
        elif operand.independent:
            binding["relationship"] = "independent"
    else:
        if operand.based_on or operand.independent:
            raise ValueError("reuse_source_id_or_revise_with_based_on_not_both")
        try:
            item = source_lookup(operand.source_id)
        except KeyError as exc:
            if exc.args != (operand.source_id,):
                raise
            raise OperandSourceError("source_id_not_observed", name, operand) from exc
        if operand.assumption_note is not None:
            raise ValueError("source_operand_cannot_be_relabelled_assumption")
        if operand.observation_field is not None:
            from .structured_observations import market_fields
            selector = operand.observation_field.model_dump()
            matches = [v for v in market_fields(item) if v['selector'] == selector]
            if len(matches) != 1 or operand.quote is not None or operand.literal is not None:
                raise OperandSourceError('observation_field_requires_unique_selection_without_literal_or_quote', name, operand, observed_item=item)
            selected = matches[0]
            value = _number(selected['value_decimal'])
            binding = {'source_id': operand.source_id, 'authority': 'non_authoritative_source_reported',
                       'observation_field': selector, 'observation_context': selected['context'],
                       'literal': selected['value_decimal'], 'extraction_meaning_verified': False}
        elif item.get("result_state")=="sec_observation":
            if operand.quote or operand.observation_field:
                raise ValueError("use_structured_sec_source_id")
            value=_number(item["value_decimal"])
            if operand.literal is not None and _number(operand.literal)!=value:
                raise ValueError("operand_value_differs_from_sec_observation")
            binding=dict(source_id=operand.source_id,authority="sec_observation",metric_id=item["metric_id"],
                         accession=item["accession"],unit=item["unit"])
        elif item.get("result_state") == "numeric_fact" and item.get("numeric_fact_authority") is True:
            value = _number(str(item["value_decimal"]))
            if operand.literal is not None and _number(operand.literal) != value:
                raise ValueError("operand_value_differs_from_observed_s2_fact")
            binding = {"source_id": operand.source_id, "authority": "s2_input", **{
                key: item[key] for key in ("ticker", "metric_id", "period_start", "period_end", "unit", "fiscal_period",
                                          "formula_trace", "source_observation_ids", "citation_urls", "research_as_of") if key in item}}
        elif (item.get("result_state") == "non_authoritative_metric" and item.get("arithmetic_verified") is True
                and item.get("numeric_fact_authority") is False and item.get("financial_semantics_verified") is False):
            if operand.source_id.startswith("CALC::") and operand.source_id != item.get("calculation_id"):
                raise ValueError("calculation_source_id_mismatch")
            value = Decimal(str(item["value_decimal"]))
            if not value.is_finite() or abs(value) > Decimal("1e100"):
                raise ValueError("saved_calculation_value_out_of_range")
            if operand.literal is not None and _number(operand.literal) != value:
                raise ValueError("operand_value_differs_from_observed_calculation")
            if operand.quote is not None:
                raise ValueError("calculated_operand_uses_saved_result_not_a_source_quote")
            binding = {"source_id": operand.source_id, "authority": "non_authoritative_calculation",
                "source_calculation": {key: item[key] for key in ("calculation_id", "expression", "result_unit", "authority_note")}}
        elif item.get("result_state") in {"reviewed_evidence", "source_bound_passage"} and item.get("writer_citable") is True:
            text = str(item.get("passage") or item.get("bounded_excerpt") or "")
            quote, quote_recovery = resolve_quote(text, operand.quote or "")
            if not quote or quote not in text or operand.literal is None:
                raise OperandSourceError("operand_quote_not_in_observed_source", name, operand, observed_text=text, observed_item=item)
            # A detached thousands group cannot serve as a smaller cell.
            # Keep the original spans for citation and audit.
            folded = _GROUPED.sub(lambda m: re.sub(r"\s+", "", m.group()), quote)
            literal_pattern = _NUMERIC_START + re.escape(operand.literal)
            # A comma or period followed by prose is punctuation, whereas
            # one followed by a digit continues the numeric token.
            numeric_end = _NUMERIC_END
            literal_match = re.search(literal_pattern + numeric_end, quote)
            if folded != quote and literal_match and not re.search(literal_pattern + numeric_end, folded):
                raise ValueError("numeric_literal_not_in_exact_source_quote: operand=" + name)
            quantity_match = None
            quantity_rule = "numeric_quantity_x_suffix_v1"
            compound = _compound_binding(text, quote, operand.literal)
            if compound and literal_match is None:
                quantity_match, scale = compound
                quantity_rule = "compound_printed_scale_v1"
            elif literal_match is None:
                # Product specifications commonly write counts as "8x GPU".
                # Keep exact quote/literal binding; do not accept identifiers,
                # longer numbers or arbitrary unit suffixes by dropping \w.
                quantity_match = re.search(literal_pattern + r"[xX]" + numeric_end, quote)
                if quantity_match is None:
                    # Exact SI/IEC specification suffixes, case-sensitive.
                    # This recognizes a token boundary, not a unit conversion
                    # or proof that the chosen table cell has the right meaning.
                    quantity_match = re.search(literal_pattern +
                        r"(?:[kMGTPE]?B(?:/s)?|[KMGTPE]iB(?:/s)?|[kMGT]?W|"
                        r"[kMGTPE]?FLOPS|[kMGTPE]?FLOPs|[kMGTPE]?OPS)(?![\w/])",
                        quote)
                    quantity_rule = "numeric_specification_unit_suffix_v1"
                if quantity_match is None:
                    # Financial publishers attach scale abbreviations directly
                    # to amounts (e.g. $2.4bn). Recognize the numeric boundary;
                    # do not convert scale or infer a currency/comparison basis.
                    quantity_match = re.search(literal_pattern +
                        r"(?:bn|mn|tn|trn)(?!\w)", quote, flags=re.IGNORECASE)
                    quantity_rule = "numeric_financial_scale_suffix_v1"
                if quantity_match is None:
                    # Only thousands-group punctuation may differ. Require
                    # a unique complete token in the already exact quote;
                    # never round, change sign/scale or match identifiers.
                    matches = [m for m in re.finditer(
                        _NUMERIC_START + r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?" + numeric_end,
                        quote)
                        if m.group().replace(',', '') == operand.literal.replace(',', '')]
                    if len(matches) == 1:
                        quantity_match = matches[0]
                        quantity_rule = "numeric_thousands_grouping_v1"
                if quantity_match is None:
                    quantity_match = _layout_number(quote, operand.literal)
                    quantity_rule = "numeric_grouped_layout_v1"
                if quantity_match is None:
                    raise ValueError("numeric_literal_not_in_exact_source_quote: operand=" + name)
            value = _number(operand.literal)
            binding = {"source_id": operand.source_id, "quote": quote,
                "literal": operand.literal, "authority": "non_authoritative_source_reported",
                "extraction_meaning_verified": False}
            if quote_recovery is not None:
                binding["quote_layout_recovery"] = quote_recovery
            if quantity_match is not None:
                binding["runtime_compatibility_parse"] = {
                    "rule": quantity_rule,
                    "matched_text": quantity_match.group(),
                    "quote_span": [quantity_match.start(), quantity_match.end()],
                    "original_literal_preserved": True,
                    "semantic_inference": False,
                }
                if quantity_rule == "compound_printed_scale_v1":
                    binding["runtime_compatibility_parse"]["printed_scale"] = scale
        else:
            raise ValueError("operand_requires_observed_citable_source_or_s2_fact")
        if item.get("project_input"):
            binding.update(project_input=item["project_input"], relationship="reuse")
        binding["source_provenance"] = {key: item[key] for key in (
            "source_url", "citation_urls", "source_locator", "title", "ticker", "company", "issuer_id",
            "publication_date", "publication_date_status", "period_start", "period_end", "fiscal_period",
            "source_reporting_period_end", "unit", "numeric_fact_authority", "authority_note",
            "source_type", "source_tier", "source_role", "source_observation_ids", "content_sha256",
            "organization_source", "organization_execution") if key in item}
    return value, {**binding, "value_decimal": str(value)}


def validate_operand_sources(request, source_lookup):
    values, bindings = {}, {}
    for name, operand in request.operands.items():
        try:
            values[name], bindings[name] = _bind_operand(name, operand, source_lookup)
        except OperandSourceError:
            raise
        except ValueError as exc:
            raise OperandSourceError(str(exc), name, operand) from exc
    return values, bindings


def calculate_from_sources(request: SourceBoundCalculation, source_lookup: Callable[[str], dict], *, reject_packing=False) -> dict:
    values, bindings = validate_operand_sources(request, source_lookup)
    evaluator = SimpleEval(names=values, functions={}, operators={
        ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos})
    # Configure the library's supported nodes, not a second expression parser.
    evaluator.nodes = {key: evaluator.nodes[key] for key in (ast.Expr, ast.Name, ast.BinOp, ast.UnaryOp)}

    def integer_constant(node):
        if type(node.value) is not int or abs(node.value) > 10**12:
            raise ValueError("constant_must_be_small_integer_use_operand_for_decimal")
        return Decimal(node.value)

    evaluator.nodes[ast.Constant] = integer_constant
    try:
        with localcontext() as context:
            context.prec = 34
            parsed = ast.parse(request.expression, mode="eval").body
            # Repeated positional packing loses individual signs, sources and carry.
            # Retain ordinary unit conversions and historical single-value replay.
            if reject_packing:
                shifts = [n for n in ast.walk(parsed) if isinstance(n, ast.BinOp)
                          and isinstance(n.op, ast.Mult)
                          and any(isinstance(t, ast.Constant) and type(t.value) is int
                                  and t.value >= 10000 and re.fullmatch("10+", str(t.value))
                                  for t in (n.left, n.right))]
                if any(any(other is not n and other in ast.walk(n) for other in shifts) for n in shifts):
                    raise ValueError("possible_digit_packing_use_batch_individual_rows_or_stage_unit_conversions")
            feedback = operand_binding_feedback(parsed, values)
            if feedback:
                raise ValueError(feedback)
            value = evaluator.eval(request.expression, previously_parsed=parsed)
            if not isinstance(value, Decimal) or not value.is_finite() or abs(value) > Decimal("1e100"):
                raise ValueError("calculation_result_not_finite_or_out_of_range")
    except Exception as exc:
        raise ValueError(f"calculation_rejected:{type(exc).__name__}:{exc}") from None
    body = {"expression": request.expression, "operands": bindings, "value_decimal": str(value),
        "result_unit": request.result_unit, "rationale": request.rationale,
        "result_state": "non_authoritative_metric", "numeric_fact_authority": False,
        "arithmetic_verified": True, "financial_semantics_verified": False,
        "authority_note": "Locally calculated from bound inputs and explicit assumptions; NOT an S2 NumericFact or issuer-reported measure. "
            "Disclose non-authoritative inputs and assumptions wherever the result or its inference is used. "
            "Check units, periods, business scope and denominator meaning in financial review."}
    if any(name != name.lower() for name in values):
        body["runtime_compatibility_parse"] = {
            "rule": "case_sensitive_ascii_operand_names_v1",
            "original_expression_and_names_preserved": True,
            "semantic_inference": False,
        }
    return {"calculation_id": "CALC::" + canonical_sha256(body)[:24], **body}


def register_source_calculator_tool(server, source_lookup, *, on_result=None):
    @server.tool(name="calculate_research_metric", structured_output=True)
    def calculate(request: CalculationRequest) -> dict[str, Any]:
        """Evaluate arithmetic using observed archive/PASSAGE/Evidence/SQL or saved CALC IDs. Use operation=batch for named rows or compare_periods for fiscal windows and reconciliation. Never pack independent results into digits. Search previews cannot be operands. No shell/code or S2 write; output remains non-authoritative. financial_semantics_verified=false means not verified, not a failed financial review."""
        try:
            result = run_calculation(request, source_lookup)
            if on_result is not None:
                on_result(result)
            return result
        except ValueError as exc:
            from mcp.server.mcpserver.exceptions import ToolError
            detail = (" The source was found, but the supplied quote could not be bound exactly or through a unique layout-only match. Read that source and copy the contiguous text; check repeated matches, row labels and all nonempty cells. Do not change numbers to force a match."
                if str(exc) == "operand_quote_not_in_observed_source" else "")
            raise ToolError(str(exc) + detail + ". For S2 or a saved CALC use {source_id: observed ID}; for prose use an observed PASSAGE/evidence/archive ID plus exact quote and literal. Re-query SQL or read the original passage if this tool session has not observed the ID. Do not remove source binding or relabel sourced numbers as assumptions.") from None
