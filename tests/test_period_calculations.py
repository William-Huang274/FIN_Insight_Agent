"""Synthetic arithmetic, transport and review tests. No model, network or private data."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from sec_agent.research_foundation.source_bound_calculator import (
    ObservedSourceRegistry,
    parse_calculation,
    run_calculation,
    source_items_from_observations,
    register_source_calculator_tool,
)
from sec_agent.research_foundation.period_calculations import (
    table_fields,
    compact_table,
)
from sec_agent.agent_runtime.reader_evidence import chat_action, observation


def run(spec, store):
    return run_calculation(parse_calculation(spec), store.__getitem__)


def test_explicit_batch_sign_keeps_exact_source_and_replay():
    op = dict(source_id="PASSAGE::a",literal="123",quote="Cost | ( 123 | )",sign=-1)
    spec=dict(operation="batch",scope="a",basis="USD",inputs={"cost":op},
              rows=[dict(key="sum",label="sum",expression="cost",period="2025Q1",unit="USD")])
    parsed=parse_calculation(spec)
    assert parsed.rows[0].expression == "(-cost)" and spec["rows"][0]["expression"]=="cost"
    assert parse_calculation(parsed.model_dump()) == parsed
    for invalid in ("Cost | 123", "Cost | (123) | 123", "Cost | (1234)"):
        with pytest.raises(ValueError,match="batch_sign_requires"):
            parse_calculation({**spec,"inputs":{"cost":{**op,"quote":invalid}}})


def periods(points, *, total=None, measure="flow"):
    windows, series, store = {}, {}, {}
    for name, cells in points.items():
        series[name] = {}
        for key, value in cells.items():
            y, p = key[:4], key[4:]
            start, end = {
                "Q1": ("01-01", "03-31"),
                "Q2": ("04-01", "06-30"),
                "Q3": ("07-01", "09-30"),
                "Q4": ("10-01", "12-31"),
                "H1": ("01-01", "06-30"),
                "M9": ("01-01", "09-30"),
                "FY": ("01-01", "12-31"),
            }[p]
            w = windows[key] = dict(
                start=y + "-" + (end if measure == "balance" else start),
                end=y + "-" + end,
            )
            ident = f"SQL::{len(store)}"
            series[name][key] = dict(source_id=ident)
            store[ident] = dict(
                numeric_fact_id=ident,
                result_state="numeric_fact",
                numeric_fact_authority=True,
                ticker="X",
                unit="USD",
                metric_id=name,
                value_decimal=str(value),
                period_start=w["start"],
                period_end=w["end"],
            )
    return dict(
        operation="compare_periods",
        scope="X",
        basis="same series",
        unit="USD",
        windows=windows,
        series=series,
        measure=measure,
        total=total,
    ), store


def result(out, label, period):
    rows = [
        r
        for r in out["items"]
        if table_fields(r)["label"] == label
        and table_fields(r)["period"].startswith(period)
    ]
    assert len(rows) == 1
    return rows[0]["value_decimal"]


@pytest.mark.parametrize("cum,quarter,prior", [("H1", "Q2", "Q1"), ("M9", "Q3", "H1"), ("FY", "Q4", "M9")])
def test_prior_cumulative_flow_from_current_quarter(cum, quarter, prior):
    spec, store = periods({"A": {"2024" + cum: 19, "2024" + quarter: 6}})
    out = run(spec, store)
    assert result(out, "A", "2024" + prior) == "13"
    assert not out["checks"]
    spec, store = periods({"A": {"2024" + cum: 19, "2025" + quarter: 6}}, measure="balance")
    out = run(spec, store)
    assert all(table_fields(item)["kind"] != "derived" for item in out["items"])


def test_windows_roll_forward_direction_and_independent_controls():
    spec, store = periods(
        dict(
            A=dict(
                **{
                    "2024H1": 10,
                    "2024M9": 18,
                    "2024FY": 26,
                    "2025H1": 20,
                    "2025Q3": 4,
                    "2025M9": 24,
                }
            )
        )
    )
    out = run(spec, store)
    assert result(out, "A", "2024Q3") == "8"
    assert result(out, "A 同比差额", "2025Q3") == "-4"
    assert result(out, "A 同比差额", "2025M9") == "6"
    assert result(out, "A 滚动累计法", "2025Q3 TTM") == "32"
    assert any(s["signal"] == "单季与累计同比反向" for s in out["signals"])
    assert (
        all(c["check"] == "matched" for c in out["checks"])
        and not out["financial_semantics_verified"]
    )
    store["SQL::4"]["value_decimal"] = "5"
    wrong = run(spec, store)
    assert wrong["reconciliation"] == "mismatch"
    assert "1" in {s["difference"] for s in wrong["checks"]}
    assert not wrong["numeric_fact_authority"]


def test_components_missing_not_zero_and_balances_never_accumulate():
    spec, store = periods(
        dict(
            A={"2024Q1": 3, "2025Q1": 0}, B={"2024Q1": -1}, C={"2024Q1": 2, "2025Q1": 0}
        ),
        total="C",
    )
    out = run(spec, store)
    assert out["reconciliation"] == "incomplete" and len(out["checks"]) == 1
    spec, store = periods(dict(A={"2024H1": 3, "2024M9": 6}), measure="balance")
    out = run(spec, store)
    assert result(out, "A 环比差额", "2024Q3") == "3"
    assert all(table_fields(r)["kind"] != "derived" for r in out["items"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit", "EUR"),
        ("period_end", "2025-03-31"),
        ("ticker", "Y"),
        ("metric_id", "B"),
    ],
)
def test_incompatible(field, value):
    spec, store = periods(dict(A={"2024Q1": 1, "2024Q2": 2}))
    store["SQL::0"][field] = value
    with pytest.raises(ValueError, match="incompatible"):
        run(spec, store)


def batch():
    def row(k, e):
        return dict(key=k, label=k, expression=e, unit="USD", period="FY")

    return dict(
        operation="batch",
        scope="X",
        basis="illustrative",
        inputs={
            "p": dict(source_id="PASSAGE::a", quote="cash 12", literal="12"),
            "q": dict(literal="4", assumption_note="illustrative cost"),
        },
        rows=[row("a", "p-q"), row("b", "q"), row("c", "p"), row("d", "a-b")],
        reconcile={"c": ["a", "b"]},
    )


def passage():
    return dict(
        passage_id="PASSAGE::a",
        passage="cash 12",
        writer_citable=True,
        result_state="source_bound_passage",
        numeric_fact_authority=False,
    )


def test_each_row_reusable_and_public_inputs_preserved():
    from langchain_core.messages import ToolMessage
    from sec_agent.agent_runtime.conversation_runtime import library_message_view
    from sec_agent.agent_runtime.conversation_tools import calculator_observations

    out = run(batch(), {"PASSAGE::a": passage()})
    ids = [r["calculation_id"] for r in out["items"]]
    assert len(set(ids)) == 5 and out["reconciliation"] == "matched"
    m = ToolMessage(
        content=json.dumps(out),
        artifact=out,
        name="calculate_research_metric",
        tool_call_id="x",
    )
    view = library_message_view(m)
    assert (
        json.loads(view.content)["items"][0]["bindings"]["q"]["assumption"]
        == "illustrative cost"
    )
    assert json.loads(m.content) == view.artifact == out
    observed = calculator_observations([m])
    assert set(observed) == set(ids)
    assert (
        run(
            dict(
                expression="d",
                operands=dict(d=dict(source_id=ids[3])),
                result_unit="USD",
                rationale="again",
            ),
            observed,
        )["value_decimal"]
        == "4"
    )
    action = chat_action(m.model_dump())
    assert action["reconciliation"] == "matched" and len(action["items"]) == 5
    assert "illustrative cost" in action["items"][0]["_text"]
    assert ids[0] in action["items"][3]["_text"]
    assert table_fields(out["items"][-1])["check"] == "matched"


def test_no_candidate_forward_reference_packing_or_mixed_period_control():
    with pytest.raises(ValueError):
        run(
            batch(), {"PASSAGE::a": dict(passage(), result_state="retrieval_candidate")}
        )
    for bad in ("z-p", "(p*10000+q)*10000+p"):
        spec = batch()
        spec["rows"][0]["expression"] = bad
        with pytest.raises(ValueError):
            run(spec, {"PASSAGE::a": passage()})
    spec = batch()
    spec["rows"][0]["period"] = "Q1"
    with pytest.raises(ValueError, match="period"):
        run(spec, {"PASSAGE::a": passage()})


def test_real_mcp_input_schema_and_replay():
    from mcp import Client
    from mcp.server import MCPServer
    from sec_agent.agent_runtime.research_mcp_tools import MCPToolLaneAdapter

    async def invoke():
        server = MCPServer("arithmetic")
        registry = ObservedSourceRegistry()
        registry.remember(
            "read_source_document", dict(operation="read", items=[passage()])
        )
        register_source_calculator_tool(
            server,
            registry.get,
            on_result=lambda r: registry.remember("calculate_research_metric", r),
        )
        async with Client(server, raise_exceptions=False) as client:
            response = await client.call_tool(
                "calculate_research_metric", {"request": batch()}
            )
            assert not response.is_error, str(response.content)[:300]
            body = response.structured_content
            assert registry.get(body["items"][1]["calculation_id"])
            return body

    body = asyncio.run(invoke())
    adapter = SimpleNamespace(
        _call=lambda name, args: SimpleNamespace(content=body, error=None, receipt={})
    )
    task = SimpleNamespace(
        task=SimpleNamespace(fact_requests=[dict(calculation=batch())])
    )
    items = []
    MCPToolLaneAdapter._finance(
        adapter, task, None, items=items, states=set(), calls=[]
    )
    obs = dict(status="success", content=items)
    assert len(source_items_from_observations([obs])) == 5
    assert observation(obs)["reconciliation"] == "matched"


def test_method_reaches_analysis_and_review():
    from sec_agent.research_foundation.research_methods import (
        BASIC_RESEARCH_GUIDANCE,
        get_research_method,
    )

    assert "compare_periods" in BASIC_RESEARCH_GUIDANCE
    assert "单季" in get_research_method("cross_period")["content"]


def test_chat_tool_receipt_and_research_view_match_without_losing_original():
    from langchain_core.messages import ToolMessage
    from langgraph.prebuilt.tool_node import ToolRuntime
    from sec_agent.agent_runtime.conversation_tools import conversation_tools
    from sec_agent.agent_runtime.conversation_agent import research_system_prompt
    from sec_agent.agent_runtime.source_result_view import source_message_views

    name = "calculate_research_metric"
    assert "compare_periods" in research_system_prompt([name])
    tool = next(
        g.tool for g in conversation_tools(thread_id="local") if g.tool.name == name
    )
    assert "compare_periods" in json.dumps(tool.tool_call_schema.model_json_schema())
    msg = ToolMessage(
        name="read_public_source",
        content="read",
        tool_call_id="read",
        artifact=dict(operation="read", items=[passage()]),
    )
    runtime = ToolRuntime(
        state=dict(messages=[msg]),
        context=None,
        config={},
        stream_writer=lambda _: None,
        tool_call_id="calc",
        store=None,
    )
    answer = tool.invoke(
        dict(
            type="tool_call",
            id="calc",
            name=name,
            args=dict(request=batch(), runtime=runtime),
        )
    )
    assert answer.status == "success"
    projected = source_message_views([answer])
    assert json.loads(projected[0].content) == compact_table(answer.artifact)
    assert source_message_views(projected) == projected
    assert json.loads(answer.content) == answer.artifact


def test_signed_original_and_dates_fail_closed():
    spec, store = periods(dict(A={"2025Q1": 1, "2025Q2": 2}))
    spec["windows"]["2025Q2"]["start"] = "2025-03-31"
    with pytest.raises(ValueError, match="boundaries"):
        run(spec, store)
    spec["windows"]["2025Q2"]["start"] = "2025-04-01"
    cell = spec["series"]["A"]["2025Q2"] = dict(
        source_id="PASSAGE::a", quote="cost (12)", literal="12"
    )
    store["PASSAGE::a"] = dict(passage(), passage="cost (12)")
    with pytest.raises(ValueError, match="sign"):
        run(spec, store)
    cell["sign"] = -1
    assert result(run(spec, store), "A", "2025H1") == "-11"


def test_old_packed_receipt_replays_but_new_dispatch_requires_rows():
    from sec_agent.research_foundation.source_bound_calculator import (
        calculate_from_sources,
    )

    spec = parse_calculation(
        dict(
            expression="((a-b)*100000+(b-c))*100000+(c-a)",
            operands={
                k: dict(assumption_note="test", literal=str(v))
                for k, v in zip("abc", [3, 1, 2])
            },
            result_unit="legacy",
            rationale="legacy",
        )
    )
    assert calculate_from_sources(spec, lambda _: None)["arithmetic_verified"]
    with pytest.raises(ValueError, match="digit_packing"):
        run(spec, {})
