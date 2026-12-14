import asyncio
from types import SimpleNamespace
from langchain_core.tools import ToolException
from sec_agent.research_foundation.period_calculations import table_fields
import json
import pytest
from langchain_core.messages import AIMessage,HumanMessage,ToolMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from sec_agent.agent_runtime.conversation_agent import build_conversation_agent,ConversationDeliveryMiddleware
from sec_agent.agent_runtime.conversation_tools import conversation_tools
from sec_agent.agent_runtime.financial_review import conversation_controls, checks, relevant
from sec_agent.agent_runtime.model_context import RequestSummaryMiddleware
from sec_agent.agent_runtime.statement_rows import StatementComparison,find_rows,expand
from sec_agent.research_foundation.source_bound_calculator import run_calculation


class Fake(FakeMessagesListChatModel):
    def bind_tools(self,*args,**kwargs):
        return self


def test_native_review_is_bounded_and_retains_draft():
    events=[]
    delivery=ConversationDeliveryMiddleware(6,8,answer_view=True)
    delivery.notify=events.append
    agent=build_conversation_agent(model=Fake(responses=[AIMessage(content="First draft"),AIMessage(content="Qualified conclusion")]),
        grants=conversation_tools(thread_id="test")+conversation_controls(),permission_mode="request_standard",
        middleware=[delivery], checkpointer=None,model_calls=6,tool_calls=8)
    out=asyncio.run(agent.ainvoke({"messages":[HumanMessage(content="Why did profit decline?")]}))
    assert len(out["messages"])==3
    assert "阶段判断" in out["messages"][1].text
    assert out["messages"][-1].text=="Qualified conclusion"
    assert len(events)==2


def test_scope():
    for text in ["翻译这句话","只改写这份现金流变化说明","列出去年收入","帮我排版"]:
        assert not relevant([HumanMessage(content=text)])
    assert relevant([HumanMessage(content="现金流为何背离盈利？")])


def test_review_can_resume_native_tools_and_end_with_answer():
    delivery=ConversationDeliveryMiddleware(6,8,answer_view=True)
    delivery.notify=lambda e:None
    call=dict(name="read_statement_rows",args={"terms":["sales"]},id="read")
    model=Fake(responses=[AIMessage(content="provisional"),AIMessage(content="",tool_calls=[call]),
                          AIMessage(content="No independent comparator here.")])
    agent=build_conversation_agent(model=model,grants=conversation_tools(thread_id="test"),
        permission_mode="request_standard",middleware=[delivery],checkpointer=None,model_calls=6,tool_calls=8)
    out=asyncio.run(agent.ainvoke({"messages":[HumanMessage(content="Compare revenue across quarters")]}))
    assert out["messages"][-2].status=="success"
    assert json.loads(out["messages"][-2].content)["total"]==0
    assert out["messages"][-1].text=="No independent comparator here."


def test_no_extra_pass_on_last_response_or_ordinary_lookup():
    for question,limit in [("Compare cash flow",1),("What is reported revenue?",6)]:
        delivery=ConversationDeliveryMiddleware(limit,8,answer_view=True)
        model=Fake(responses=[AIMessage(content="Bounded answer")])
        agent=build_conversation_agent(model=model,grants=conversation_tools(thread_id="test"),
            permission_mode="request_standard",middleware=[delivery],checkpointer=None,model_calls=limit,tool_calls=8)
        out=asyncio.run(agent.ainvoke({"messages":[HumanMessage(content=question)]}))
        assert len(out["messages"])==2


def test_rows():
    obs={"PASSAGE::a":dict(result_state="source_bound_passage",writer_citable=True,
        passage="Amounts in millions\nSales (12) 25 13\nCost 1 2 4")}
    items=find_rows(obs,["sales"])["items"]
    assert items[0]["numbers"]==["-12","25","13"]
    req=StatementComparison(operation="compare_rows",scope="A",basis="calendar",unit="USD million",measure="flow",
        windows={"2024H1":dict(start="2024-01-01",end="2024-06-30"),
                 "2024Q3":dict(start="2024-07-01",end="2024-09-30"),
                 "2024M9":dict(start="2024-01-01",end="2024-09-30")},
        rows=[dict(row=items[0]["row"],metric="Sales",columns=["2024H1","2024Q3","2024M9"])])
    result=run_calculation(expand(req,obs),obs.__getitem__)
    assert result["checks"][0]["difference"]=="0"
    assert checks([ToolMessage(content="ok",name="calculate_research_metric",tool_call_id="x",artifact=result)])["checks"]==1
    obs["PASSAGE::a"]["passage"]=obs["PASSAGE::a"]["passage"].replace(" 13"," 14")
    with pytest.raises(ValueError,match="unknown_row"):
        expand(req,obs)
    obs["PASSAGE::a"]["writer_citable"]=False
    assert not find_rows(obs,["Sales"])["items"]


def test_page_cap_returns_progress_instead_of_requiring_another_model_attempt():
    obs={"p":dict(result_state="source_bound_passage",writer_citable=True,
                  passage="\n".join(f"Sales {n}" for n in range(38)))}
    first=find_rows(obs,["sales"],limit=35)
    rest=find_rows(obs,["sales"],offset=first["next_offset"],limit=35)
    assert first["page_limit"]==30 and first["next_offset"]==30
    assert len({r["row"] for r in first["items"]+rest["items"]})==38
    assert rest["next_offset"] is None


class Recorder:
    calls=0
    async def ainvoke(self,*a,**kw):
        self.calls+=1
        return AIMessage(content="Prior work remains uncertain.")


def test_multiple_checkpoints_within_turn_and_restart():
    r=Recorder()
    def make():
        return RequestSummaryMiddleware(model=Fake(responses=[]),audited_model=r,trigger_tokens=1400,keep_tokens=90,
            max_summaries=3,per_user_turn=True,context_policy="continuous_surface")
    state=dict(messages=[HumanMessage(content="original",id="u")])
    for i in range(5):
        state["messages"].extend([AIMessage(id=f"a{i}",content="",tool_calls=[dict(id=str(i),name="x",args={})]),
            ToolMessage(id=f"t{i}",content="financial statement "*1800,tool_call_id=str(i),name="x"),
            AIMessage(id=f"b{i}",content="next step "*100)])
        state.update(asyncio.run(make().abefore_model(state,None)) or {})
        assert state["request_summary"]["turn_count"]==min(i+1,3)
        assert make().projected_messages(state)[0].id=="u"
    assert r.calls==3
    state["messages"].append(HumanMessage(content="continue",id="next"))
    state.update(asyncio.run(make().abefore_model(state,None)))
    assert state["request_summary"]["turn_count"]==1
    assert r.calls==4


def test_explicit_below_pressure():
    r=Recorder()
    m=RequestSummaryMiddleware(model=Fake(responses=[]),audited_model=r,trigger_tokens=90000,keep_tokens=15000,
        max_summaries=4,per_user_turn=True,context_policy="continuous_surface")
    state=dict(messages=[HumanMessage(id="a",content="first"),AIMessage(id="b",content="history "*1000),
                         HumanMessage(id="c",content="/compact continue")])
    state.update(asyncio.run(m.abefore_model(state,None)))
    assert state["summary_control"]["accepted"], (state.get("request_summary_failure"),r.calls)
    assert not asyncio.run(m.abefore_model(state,None))
    state["messages"].extend([AIMessage(id="d",content="record "*1000),
        AIMessage(id="e",content="",tool_calls=[dict(id="call",name="compact_context",args={})]),
        ToolMessage(id="f",name="compact_context",content="requested",tool_call_id="call")])
    state.update(asyncio.run(m.abefore_model(state,None)))
    assert r.calls==2 and state["request_summary"]["turn_count"]==2
    assert not asyncio.run(m.abefore_model(state,None))


def test_do_not_retire_unseen_batch_or_retry_failure():
    m=RequestSummaryMiddleware(model=Fake(responses=[]),audited_model=Recorder(),trigger_tokens=500,keep_tokens=50,
        max_summaries=4,per_user_turn=True,context_policy="continuous_surface")
    state=dict(messages=[HumanMessage(id="a",content="first"),
        AIMessage(id="e",content="",tool_calls=[dict(id="call",name="x",args={})]),
        ToolMessage(id="f",name="x",content="original "*3000,tool_call_id="call")])
    assert not asyncio.run(m.abefore_model(state,None))
    state.update(request_summary_failure={"reason":"unknown"})
    state["messages"].append(HumanMessage(id="b",content="/compact continue"))
    assert not asyncio.run(m.abefore_model(state,None))["summary_control"]["accepted"]


@pytest.mark.parametrize("operation,certificate,phase,attempts",[
    ("count",False,"start_tls",3),("count",True,"start_tls",1),
    ("responses",False,"start_tls",3),("count",False,"send_request_body",1),
    ("responses",True,"start_tls",1),("responses",False,"send_request_headers",1),
    ("responses",False,"send_request_body",1),("responses",False,"receive_response_headers",1)])
def test_reconnect_only_before_submission(monkeypatch,operation,certificate,phase,attempts):
    import httpx,ssl,time
    from sec_agent.agent_runtime import response_stream as wire
    sent=[]
    def transport(self,request):
        sent.append(1)
        request.extensions["trace"]("connection."+phase+".started",{})
        if len(sent)==3 and operation=="count":
            return httpx.Response(200,json={"input_tokens":77})
        cause=ssl.SSLCertVerificationError() if certificate else ssl.SSLEOFError()
        raise httpx.ConnectError("handshake") from cause
    monkeypatch.setattr(httpx.HTTPTransport,"handle_request",transport)
    monkeypatch.setattr(time,"sleep",lambda delay:None)
    url="https://example.invalid/responses"+("/input_tokens" if operation=="count" else "")
    if attempts==3 and operation=="count":
        assert wire.post(url,{},"offline",1)["input_tokens"]==77
    else:
        with pytest.raises(wire.ResponseFailure) as failure:
            wire.post(url,{},"offline",1)
        assert failure.value.attempt==attempts
        assert failure.value.rejected == (phase=="start_tls")
    assert len(sent)==attempts


def test_optional_count_outage_keeps_checkpoint_and_never_masks_generation_failure():
    from sec_agent.agent_runtime.response_stream import ResponseFailure
    m=RequestSummaryMiddleware(model=Fake(responses=[]),audited_model=Recorder(),trigger_tokens=500,keep_tokens=50,
        max_summaries=4,per_user_turn=True,context_policy="continuous_surface")
    state=dict(messages=[HumanMessage(id="a",content="first")])
    failure=ResponseFailure("tls","tls","count",rejected=True)
    failure.unsent_count_connection=True
    async def fail(*a,**kw):raise failure
    m._compact_once=fail
    state.update(asyncio.run(m.abefore_model(state,None)))
    assert state["summary_control"]["unsent_count_turn"]=="a"
    assert asyncio.run(m.abefore_model(state,None)) is None
    state["messages"].append(HumanMessage(id="b",content="next"))
    failure=ResponseFailure("tls","tls","responses")
    with pytest.raises(ResponseFailure):
        asyncio.run(m.abefore_model(state,None))


def _multi_period_source():
    return dict(passage_id="PASSAGE::test", result_state="source_bound_passage",
                writer_citable=True, numeric_fact_authority=False, passage=(
                    "| Three Months Ended June 30, | Six Months Ended June 30, | Twelve Months Ended June 30,\n"
                    "| 2022 | 2023 | 2022 | 2023 | 2022 | 2023\n"
                    "Revenue | 9 | 11 | 17 | 25 | 38 | 41\n"
                    "Costs | (3) | (5) | (8) | (12) | (16) | (23)"))


def test_observed_row_repair_through_registered_calculator():
    source = _multi_period_source()
    runtime = SimpleNamespace(state={"messages": [ToolMessage(
        name="read_company_library", tool_call_id="obs", content="ok",
        artifact={"operation": "read", "items": [source]})]})
    tools = {g.tool.name: g.tool for g in conversation_tools(thread_id="offline")}
    rows = json.loads(tools["read_statement_rows"].func(["Revenue", "Costs"], runtime))["items"]
    assert rows[0]["column_hints"][1::2] == ["3M@2023-06-30", "6M@2023-06-30", "12M@2023-06-30"]
    spec = dict(operation="compare_rows", scope="A", basis="x"*481, measure="flow", unit="USD",
                windows={"2023Q1": dict(start="2023-01-01", end="2023-03-31"),
                         "2023Q2": dict(start="2023-04-01", end="2023-06-30"),
                         "2023H1": dict(start="2023-01-01", end="2023-06-30")},
                rows=[dict(row=name, metric=name, columns=["2023Q1", "2023Q2", "2023H1"])
                      for name in ["Revenue", "Costs"]])

    def run():
        return tools["calculate_research_metric"].func(StatementComparison(**spec), runtime)[1]

    with pytest.raises(ToolException, match=r"items\[\].row.*481.*480"):
        run()
    for req, row in zip(spec["rows"], rows):
        req["row"] = row["row"]
    with pytest.raises(ToolException, match=r"numbers=6, columns=3.*windows.*481.*480") as exc:
        run()
    suggestion = json.JSONDecoder().raw_decode(str(exc.value).split("可用 columns=", 1)[1])[0]
    assert suggestion == [None, "2023Q2", None, "2023H1", None, None]
    for req in spec["rows"]:
        req["columns"] = suggestion
    with pytest.raises(ToolException, match="windows_must_match_observed_periods"):
        run()
    del spec["windows"]["2023Q1"]
    with pytest.raises(ToolException, match="481.*480"):
        run()
    spec["basis"] = "Calendar, printed signs"
    result = run()
    derived = {table_fields(i)["label"]: i["value_decimal"] for i in result["items"]
               if table_fields(i)["kind"] == "derived" and table_fields(i)["period"].startswith("2023Q1 ")}
    assert derived == {"Revenue": "14", "Costs": "-7"}
    assert not result["checks"]
    source["writer_citable"] = False
    with pytest.raises(ToolException, match="unknown_row"):
        run()


@pytest.mark.parametrize("change", [
    ("June 30", "June 31"), ("2022 | 2023", "2023 | 2023"),
    ("Three Months", "Selected Months"), ("| 38 |", "| — |"),
])
def test_ambiguous_headers_or_missing_cells_do_not_get_column_hints(change):
    source = _multi_period_source()
    source["passage"] = source["passage"].replace(*change, 1)
    row = find_rows({source["passage_id"]: source}, ["Revenue"])["items"][0]
    assert "column_hints" not in row


def test_rolling_year_never_suggested_as_fiscal_label():
    source = _multi_period_source()
    obs = {source["passage_id"]: source}
    row = find_rows(obs, ["Revenue"])["items"][0]
    spec = StatementComparison(operation="compare_rows", scope="A", unit="USD", basis="calendar",
        measure="flow", windows={"2023Q2": dict(start="2023-04-01", end="2023-06-30"),
                 "2023TTM": dict(start="2022-07-01", end="2023-06-30")},
        rows=[dict(row=row["row"], metric="Revenue", columns=["2023Q2", "2023TTM"])])
    with pytest.raises(ValueError, match=r'columns=\[null,"2023Q2",null,null,null,null\]'):
        expand(spec, obs)
    spec.rows[0].columns = [None, "2023Q2", None, None, None, "2023TTM"]
    with pytest.raises(ValueError, match="invalid_fiscal_label"):
        expand(spec, obs)


def test_single_filing_turn_blocks_new_report_and_derived_leaks():
    from sec_agent.agent_runtime.filing_scope import SingleFiling, scoped_inputs
    from sec_agent.agent_runtime.conversation_tools import calculator_observations
    from sec_agent.research_foundation.source_bound_calculator import source_items_from_tool
    def receipt(day):
        item = dict(_multi_period_source(), document_id="doc"+day, passage_id="p"+day,
                    source_url="https://www.sec.gov/Archives/edgar/data/1/2/example-"+day+".htm")
        return ToolMessage(name="read_company_library", content="ok", tool_call_id=day,
                           artifact={"operation":"read", "items":[item]})
    right, wrong = receipt("20240930"), receipt("20240630")
    user = HumanMessage(content="只看该公司截至 2024 年 9 月 30 日的那份季报，比较单季和前六个月。")
    msgs = [wrong, user]
    invoked = []
    async def handler(req):
        invoked.append(req.tool_call)
        return right
    def send(name, **args):
        req = SimpleNamespace(state={"messages": msgs}, tool_call=dict(id="call", name=name, args=args))
        return asyncio.run(SingleFiling().awrap_tool_call(req, handler))
    assert send("read_company_library", as_of="2024-09-30").status == "error"
    assert not invoked
    msgs.append(send("read_company_library", request={"operation":"read","document_id":"doc20240930"}))
    assert len(invoked) == 1
    assert send("read_public_source", operation="search", query="earlier quarter").status == "error"
    assert send("read_company_library", request={"document_id":"doc20240630"}).status == "error"
    assert send("query_financial_data").status == "error"
    assert len(invoked) == 1
    assert send("read_company_library", request={"document_id":"doc20240930"}).status == "success"
    assert set(calculator_observations(msgs)) == {"p20240930"}
    obs = source_items_from_tool("read_source_document", right.artifact)
    def calc(key):
        return {"result_state":"non_authoritative_metric","operands":{"n":{"source_id":key}}}
    obs.update(good=calc("p20240930"), bad=calc("p20240630"), indirect=calc("bad"))
    assert set(scoped_inputs(msgs, obs)) == {"p20240930","good"}
    msgs.append(HumanMessage(content="请把前一季度原件也一起比较。"))
    assert set(calculator_observations(msgs)) == {"p20240930","p20240630"}
    assert send("read_public_source", operation="search").status == "success"


@pytest.mark.parametrize("question", [
    "截至 2025-03-31 的季报，核对上期",
    "只看截至 2025-03-31 前发布的年报",
    "只看两家公司截至 2025-03-31 的季报",
    "只看截至 2025-03-31 和 2025-06-30 的季报",
    "只看截至 2025-02-30 的季报",
])
def test_do_not_guess_single_filing(question):
    from sec_agent.agent_runtime.filing_scope import requested_end
    assert requested_end(question) is None


def test_automatic_period_selection_and_exact_document_aliases():
    source = dict(_multi_period_source(), document_id="SRC::a", node_id="CHUNK::one")
    source["passage"] = source["passage"].replace("(5)", "( 5 | )")
    obs = {source["passage_id"]: source}
    for key in ("SRC::a", "CHUNK::one", source["passage_id"]):
        row, = find_rows(obs, ["Costs"], source_id=key)["items"]
        assert row["numbers"][1] == "-5"
    assert not find_rows(obs, ["Costs"], source_id="SRC::other")["items"]
    windows = {"2023Q2": dict(start="2023-04-01", end="2023-06-30"),
               "2023H1": dict(start="2023-01-01", end="2023-06-30")}
    spec = dict(operation="compare_rows", scope="A", basis="a"*339, unit="USD",
                measure="flow", windows=windows)
    for kw in ({}, {"columns":list(windows)}, {"columns":[None,"2023Q2",None,"2023H1",None,None]}):
        table = expand(StatementComparison(**spec, rows=[dict(row=row["row"], metric="Costs", **kw)]), obs)
        out = run_calculation(table, obs.__getitem__)
        assert [x["value_decimal"] for x in out["items"] if table_fields(x)["kind"]=="derived"] == ["-7"]
    for bad in (["2023Q2",None,None,"2023H1",None,None], ["2023Q2","2023Q2"]):
        with pytest.raises(ValueError):
            expand(StatementComparison(**spec, rows=[dict(row=row["row"], metric="Costs", columns=bad)]), obs)
    source["passage"] = source["passage"].replace("Six Months", "Unknown")
    row, = find_rows(obs, ["Costs"])["items"]
    with pytest.raises(ValueError):
        expand(StatementComparison(**spec, rows=[dict(row=row["row"],metric="Costs")]), obs)


def test_document_operand_requires_one_verified_match():
    from sec_agent.agent_runtime.statement_rows import resolve_references
    from sec_agent.research_foundation.source_bound_calculator import parse_calculation
    source = dict(_multi_period_source(), document_id="SRC::a")
    obs = {"PASSAGE::test":source}
    req = parse_calculation(dict(operation="batch", scope="test", basis="b"*339,
        inputs={"v":{"source_id":"SRC::a","literal":"11","quote":"Revenue | 9 | 11"}},
        rows=[dict(key="x",label="revenue",period="Q2",expression="v",unit="USD")]))
    resolved = resolve_references(req, obs)
    assert resolved.inputs["v"].source_id == "PASSAGE::test"
    assert req.inputs["v"].source_id == "SRC::a"
    assert run_calculation(resolved, obs.__getitem__)["items"][0]["value_decimal"]=="11"
    obs["PASSAGE::two"]=dict(source,passage_id="PASSAGE::two")
    with pytest.raises(ValueError,match="ambiguous"):
        resolve_references(req, obs)
    assert resolve_references(req, {}).inputs["v"].source_id == "SRC::a"


def test_repeat_windows_preserve_receipt_and_check_rights_each_time():
    from sec_agent.agent_runtime.filing_scope import SingleFiling
    def reply(node, text, snapshot="a"):
        item = dict(_multi_period_source(), node_id=node,passage=text, document_id="doc",passage_id=node,
                    source_char_start=0, parent_node_id="parent" if node=="child" else None)
        body=dict(operation="read",source_snapshot_sha256=snapshot,items=[item])
        return ToolMessage(name="read_company_library", content=json.dumps(body), artifact=body, tool_call_id=node)
    history = [HumanMessage(content="read"), reply("child","start")]
    called = []
    class Request:
        state={"messages":history}
        def __init__(self, tool_call):
            self.tool_call = tool_call
        def override(self, tool_call):
            return Request(tool_call)
    def read(response, **extra):
        async def handler(req):
            called.append(req.tool_call["args"]["request"].get("character_offset"))
            return response
        req = Request(dict(name="read_company_library",id="x",
                           args={"request":dict(operation="read",document_id="doc",node_id="parent",**extra)}))
        return asyncio.run(SingleFiling().awrap_tool_call(req,handler))
    full = reply("parent","start end")
    partial = read(full)
    assert json.loads(partial.content)["items"][0]["passage"] == " end"
    assert partial.artifact["items"][0]["passage"] == "start end"
    history.append(partial)
    assert json.loads(read(full).content)["items"][0]["read_status"] == "already_read"
    assert json.loads(read(full,character_offset=6).content)["items"][0]["passage"] == "end"
    assert called[-1] == 0
    assert read(full,character_offset=0).content == full.content
    assert json.loads(read(reply("parent","start end","b")).content)["items"][0]["passage"] == "start end"
    denied=ToolMessage(name="read_company_library",content="denied",status="error",tool_call_id="a")
    assert read(denied) is denied and len(called)==6
    full = reply("parent","start end")
    full.artifact["items"].append(dict(reply("next","evidence").artifact["items"][0],continues_node="parent"))
    result = json.loads(read(full,character_offset=500).content)["items"]
    assert result[0]["read_status"] == "end_of_node" and result[1]["passage"] == "evidence"


def test_row_lookup_only_after_admitted_read():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.financial_review import guide
    tools = [SimpleNamespace(name=name) for name in ("read_company_library","read_statement_rows")]
    messages = [HumanMessage(content="cash flow")]
    class Request:
        state = {"messages":messages}
        def override(self, **updates):
            return SimpleNamespace(**{**vars(self), "state":self.state, **updates})
    req = Request()
    req.tools = tools
    assert guide(req).tools == tools[:1]
    req.tool_choice = "auto"
    assert guide(req).tools == tools[:1]
    fallback = find_rows({}, ["Revenue"], source_id="SRC::a")
    assert fallback["state"] == "no_readable_passage" and fallback["next_request"]["operation"] == "read"
    original = _multi_period_source()
    messages.append(ToolMessage(name="read_company_library", tool_call_id="r", content="ok",
        artifact=dict(operation="read",items=[original])))
    assert guide(req).tools == tools


def test_inner_disclosure_cutoff_is_checked_before_reading():
    from sec_agent.agent_runtime.filing_scope import SingleFiling
    from types import SimpleNamespace
    seen = []
    async def handle(req):
        seen.append(req.tool_call["args"])
        return ToolMessage(content="ok", tool_call_id="r")
    def read(day, **args):
        def wrap(tool_call):
            return SimpleNamespace(state={"messages":[]},tool_call=tool_call,override=wrap)
        query=dict(operation="read",document_id="doc",as_of=day)
        req=wrap(dict(name="read_company_library",id="r",args=dict(request=query,**args)))
        return asyncio.run(SingleFiling().awrap_tool_call(req,handle))
    assert read("2025-07-01").status == "success"
    assert seen == [dict(as_of="2025-07-01",request=dict(operation="read",document_id="doc"))]
    assert read("2025-07-01",as_of="2025-07-02").status == "error" and len(seen)==1


def test_independent_final_view_preserves_rows_and_saved_draft():
    from langchain.agents.middleware import ModelRequest
    from sec_agent.agent_runtime.financial_review import guide, _overlapping_formulas
    def row(period, keys):
        return dict(operands=dict.fromkeys(keys), result_unit="USD", rationale="financial-row-v1 "+
                    json.dumps(dict(label="title",period=period,kind="batch",scope="sample",basis="USD")))
    receipt = ToolMessage(name="calculate_research_metric",content="observed",tool_call_id="a",
                          artifact=dict(result_state="calculation_table", operation="batch",
                            items=[row("Q1","abc"),row("Q1","ab"),row("Q2","abcd")]))
    state = dict(messages=[HumanMessage(content="只看当季季报，现金流变化？"),receipt,
                           AIMessage(content="unchecked",additional_kwargs=dict(financial_review_draft=True))])
    req = ModelRequest(model=Fake(responses=[]),state=state,messages=state["messages"],tools=[])
    assert _overlapping_formulas(state["messages"]) == [(2,1)]
    assert guide(req).messages == state["messages"][:2]
    assert state["messages"][-1].text == "unchecked"


def test_grouped_table_layout_preserves_source_and_rejects_column_join():
    import pytest
    from sec_agent.research_foundation.source_bound_calculator import CalculationOperand, _bind_operand
    def bind(value, text):
        op=CalculationOperand(literal=value,quote=text,source_id='PASSAGE::file:1')
        return _bind_operand('reported',op,lambda _:dict(writer_citable=True,result_state='source_bound_passage',passage=text))
    quote='Consolidated 1,2 34 3 ,765 ( 9 ) 3, 756'
    for number,fragment in [('1234','1,2 34'),('3,756','3, 756')]:
        value,trace=bind(number,quote)
        info=trace['runtime_compatibility_parse']
        assert quote[slice(*info['quote_span'])]==fragment and str(value)==number.replace(',','')
    for number,text in [('756',quote),('3756','Total 3 756'),('3756','Total 3,\n756'),
                        ('3756','Total -3, 756'),('3756','Total 3, 756.7'),('3756','3, 756 and 3, 756')]:
        with pytest.raises(ValueError):
            bind(number,text)


def test_batch_id_mismatch_keeps_error_recoverable():
    from sec_agent.agent_runtime.conversation_tools import operand_source_feedback
    from sec_agent.research_foundation.source_bound_calculator import FormulaTable,CalculationOperand,OperandSourceError
    op=CalculationOperand(literal='240',source_id='PASSAGE::WEB::TECH-sample:2:0',quote='Profit 240')
    req=FormulaTable.model_construct(inputs={'n':op})
    exc=OperandSourceError('source_id_not_observed','n',op)
    observed={'WEB::TECH-sample':dict(document_id='WEB::TECH-sample',writer_citable=True,
                       result_state='source_bound_passage',passage='Profit 240')}
    reply=operand_source_feedback(exc,[],req,observed)
    assert reply['observed_source_id']=='WEB::TECH-sample' and not reply['calculation_executed']
    assert 'observed_source_id' not in operand_source_feedback(exc,[],req,{})
    assert op.source_id=='PASSAGE::WEB::TECH-sample:2:0'


def test_mixed_printed_units_bind_only_whole_amount():
    import pytest
    from sec_agent.research_foundation.source_bound_calculator import CalculationOperand, _bind_operand
    def bind(literal,quote,passage=None):
        op=CalculationOperand(literal=literal,quote=quote,source_id='PASSAGE::source')
        return _bind_operand('amount',op,lambda _:dict(writer_citable=True,result_state='source_bound_passage',passage=passage or quote))
    for quote,full,tail,scale in [('売上は３兆\n2,041億円','32,041','2,041','億'),
                                  ('收入为12亿3200万元','123200','3200','万')]:
        with pytest.raises(ValueError,match='compound_amount_partial_literal'):
            bind(tail,quote)
        with pytest.raises(ValueError,match='compound_amount_partial_literal'):
            bind(tail,tail,quote)
        v,trace=bind(full,quote)
        assert str(v)==full.replace(',','')
        assert trace['runtime_compatibility_parse']['printed_scale']==scale
    assert bind('40','３兆2,041億円、上年比40億円減')[0]==40
    with pytest.raises(ValueError):
        bind('32041','△３兆2,041億円')


def test_flat_public_tool_contract_rejects_conflicts_before_any_io():
    from langchain_core.messages import ToolMessage
    from langchain_core.tools import tool
    from types import SimpleNamespace as NS
    from sec_agent.agent_runtime.filing_scope import _public_call

    @tool
    def read_public_source(operation:str,query:str,search_backend:str='auto',market:str=''):
        """Echo the selected source parameters."""
        return operation,query,search_backend,market

    def check(args):
        call=dict(name=read_public_source.name,id='t',args=args)
        return _public_call(NS(tool=read_public_source,tool_call=call,override=lambda **k:NS(**k)))
    args=dict(operation='search',query='official interim filing',market='jp',engine='auto')
    normalized=check({'request':args}).tool_call
    assert normalized['id']=='t'
    assert read_public_source.invoke(normalized['args'])==('search','official interim filing','auto','jp')
    for broken in [dict(request=args,market='us'),dict(request=dict(args,search_backend='other')),
                   dict(request=dict(args,another_scope='another')),dict(request=dict(args,runtime={} ))]:
        resp=check(broken)
        assert isinstance(resp,ToolMessage) and resp.status=='error' and 'top level' in resp.text


def test_citation_bound_calc_and_unlinked_operand():
    import json
    from langchain_core.messages import ToolMessage,HumanMessage,AIMessage
    from sec_agent.agent_runtime.financial_review import audit_answer
    from sec_agent.agent_runtime.reader_evidence import citation_index,chat_action,chat_links
    row=dict(calculation_id="CALC::xyz",value_decimal="-110",unit="£m",expression="a-b",
             operands=dict(a=dict(literal="5,132",quote="10兆5,132億円")))
    receipt=ToolMessage(tool_call_id='first',name="calculate_research_metric",
                        content=json.dumps(dict(items=[row])))
    marker=next(iter(citation_index([receipt])))
    for n,bad in [('-110',False),('-120',True)]:
        msg=AIMessage(id="answer",content=f"本年变动 {n} £m [{marker}]")
        audit_answer(msg,dict(messages=[HumanMessage(content="compare"),receipt]))
        flags=msg.additional_kwargs["receipt_review"]["discrepancies"]
        assert any('复合金额' in f for f in flags)
        assert any('同单位数字' in f for f in flags)==bad
        assert len(chat_links([receipt.model_dump(),msg.model_dump()],[chat_action(receipt.model_dump())]))==1
        assert not chat_links([msg.model_dump(),receipt.model_dump()],[chat_action(receipt.model_dump())])


def test_middleware_envelope_and_failure_boundary():
    from langchain_core.messages import ToolMessage,HumanMessage
    from types import SimpleNamespace as NS
    from pydantic import create_model
    from sec_agent.agent_runtime.native_tool_results import _shape, repeated_failures,_correct_receipt
    inner=create_model("ReadInput",query=(str,...))
    outer=create_model("Wrap",request=(inner,...))
    def call(name,args,schema):
        return _shape(NS(tool_call=dict(name=name,args=args),tool=NS(tool_call_schema=schema),
                         override=lambda **kw:NS(**kw))).tool_call["args"]
    assert call('read_a',{'query':'x'},outer)=={'request':{'query':'x'}}
    assert call('read_a',{'request':{'query':'x'}},inner)=={'query':'x'}
    for name,args in [('write_a',{'query':'x'}),('read_a',{'query':'x','unexpected':1})]:
        assert call(name,args,outer)==args
    key='abcdabcd-1234-1234-1234-123456789abc'
    bad=ToolMessage(tool_call_id='b',name='calculate_research_metric',status='error',
                    content='{"code":"source_id_not_observed","source_id":"'+key+'"}')
    ok=ToolMessage(tool_call_id='a',name='find_model_workbooks',content=key)
    assert repeated_failures([ok,bad,bad])=={bad.name}
    assert not repeated_failures([bad,ok,bad])
    assert not repeated_failures([bad,HumanMessage(content="new"),bad])
    assert 'workbook_reference_not_operand' in _correct_receipt(NS(state={'messages':[ok]}),bad).text

    failed=bad.model_copy(update=dict(content="unknown_or_forward_input:row"))
    req=NS(tool_call={"args":{"request":{"rows":[{"expression":"IF(x,ABS(y),0)"}]}}})
    feedback=_correct_receipt(req,failed)
    assert "ABS" in feedback.text and "IF" in feedback.text and "四则" in feedback.text
    assert repeated_failures([failed,feedback])=={bad.name}
