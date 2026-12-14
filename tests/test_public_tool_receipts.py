import json
from types import SimpleNamespace
import pytest
from sec_agent.agent_runtime.reader_evidence import chat_action


def test_projection_matches_recorded_inputs_without_leaking_tool_extras():
    call = dict(name="backtest_model_copy",args={"request":dict(sheet="Amazon",replacement="=A3+B3",
        start="C4",end="G4",password="sentinel",reason="sentinel",query="https://bad.test/sentinel")})
    def project(content, status):
        return chat_action(dict(name=call["name"], content=content, status=status),call)
    row = project("未保存副本，请核对：C4 引用了当期或未来值 D3", "error")
    assert row["parameters"]["首期替代公式"]=="=A3+B3" and "D3" in row["result_fields"]["未保存副本"]
    assert "sentinel" not in str(row)
    assert not project("traceback sentinel","error")["result_fields"]
    result = project(json.dumps(dict(periods=5,baseline=dict(mae=12),proposed=dict(mae=8),private="sentinel")), "success")
    assert result["result_fields"]["候选 MAE"]=="8" and "sentinel" not in str(result)
    call["name"]="run_isolated_python"
    assert "parameters" not in project("sentinel","error")


def test_invalid_parallel_call_never_dispatches_valid_sibling_and_only_public_intent_is_emitted():
    from langchain_core.messages import AIMessage
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware
    gate=ConversationDeliveryMiddleware(6)
    events=[]
    gate.notify=events.append
    view=SimpleNamespace(tool_choice=None,tools=["read"])
    def run(content,**kw):
        m=AIMessage(content=content,tool_calls=[dict(name="read",args={},id="abc")],**kw)
        gate.checked(view,SimpleNamespace(result=[m]))
    with pytest.raises(ValueError,match="invalid_tool_delivery"):
        run("",invalid_tool_calls=[dict(name="read",args="{",id="def",error="invalid")])
    run("下一步：我会核对购建付款和折旧。")
    run("hidden thoughts")
    assert [e["objective"] for e in events]==["下一步：我会核对购建付款和折旧。"]

def test_display_schema_stays_outside_execution_and_handles_financial_punctuation():
    from langchain_core.messages import AIMessage
    from langchain_core.tools import tool
    from langchain_core.utils.function_calling import convert_to_openai_tool
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware

    @tool
    def source(ticker: str):
        """Read a filing."""
        return ticker

    gate=ConversationDeliveryMiddleware(6)
    gate.update_schemas=True
    events=[]
    gate.notify=events.append
    base=SimpleNamespace(tool_choice=None,tools=[source],override=lambda **values: SimpleNamespace(tool_choice=None,**values))
    view=gate.public_view(base)
    assert "research_update" in convert_to_openai_tool(view.tools[0])["function"]["parameters"]["properties"]
    assert "research_update" not in convert_to_openai_tool(source)["function"]["parameters"]["properties"]
    sentence="Amazon 上季度的差异超过 10.5%，我会把付款和交付时间分开核对。"
    for text in (sentence,sentence,"<think>Private</think>","api_key=sentinel"):
        m=AIMessage(content="",tool_calls=[dict(name="source",args={"research_update":text,"ticker":"AMZN"},id="x")])
        gate.checked(view,SimpleNamespace(result=[m]))
        assert m.tool_calls[0]["args"]=={"ticker":"AMZN"}
    assert [e["objective"] for e in events]==[sentence]

def test_stalled_calculation_requires_distinct_failed_batches():
    from langchain_core.messages import AIMessage, ToolMessage, HumanMessage
    from sec_agent.agent_runtime.conversation_agent import calculation_stalled
    failed = ToolMessage(name="calculate_research_metric", status="error", tool_call_id="t", content="failed")
    batch = [AIMessage(content=""),failed,failed,failed]
    assert not calculation_stalled(batch)
    assert calculation_stalled(batch*3)
    assert not calculation_stalled(batch*3 + [HumanMessage(content="new")] + batch)
    assert not calculation_stalled(batch*3 + [failed.model_copy(update={"status":"success"})])

def test_milestone_guidance_changes_on_evidence_and_failure_without_replaying():
    from langchain_core.messages import AIMessage,ToolMessage,SystemMessage
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware
    gate=ConversationDeliveryMiddleware(12)
    gate.public_commentary=True
    state=dict(messages=[])
    view=SimpleNamespace(state=state,tools=['lookup'],tool_choice=None,system_message=SystemMessage(content="base"),override=lambda **kw:kw)
    def receipt(status="success"):
        state['messages'].extend([AIMessage(content="",tool_calls=[dict(id="a",name="lookup",args={})]),
                                  ToolMessage(content="raw-private-input",tool_call_id="a",status=status)])
    receipt()
    assert gate.progress_view(view) is view
    receipt("error")
    msg=gate.progress_view(view)["system_message"].content[-1]
    assert msg["fin_request_only"] and "不能确认" in msg["text"] and "raw-private-input" not in msg["text"]
    gate.last_report_count=2
    assert gate.progress_view(view) is view
    for _ in range(3):
        receipt()
    assert "细节" in gate.progress_view(view)["system_message"].content[-1]["text"]
    view.tool_choice="none"
    assert gate.progress_view(view) is view
