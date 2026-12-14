import asyncio
import json
from types import SimpleNamespace as NS

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_to_dict
from langgraph.checkpoint.memory import InMemorySaver

from sec_agent.agent_runtime import conversation_progress as p
from sec_agent.agent_runtime.conversation_agent import build_conversation_agent, ConversationDeliveryMiddleware
from sec_agent.agent_runtime.openai_research import decode, transcript, ResearchResponses
from sec_agent.research_foundation.project_work_sources import public_messages

args = dict(findings="暂时看不到同比改善。", evidence="表 A，2024 年，元。", remaining="复核重述。")
call = dict(name=p.SAVE,args=args,id="save")
draft = AIMessage(content="",tool_calls=[call])


class Fake(FakeMessagesListChatModel):
    def bind_tools(self,*args,**kwargs):
        return self

    async def _agenerate(self,messages,**kwargs):
        if self.i==1 and len(self.responses)==2:
            raise RuntimeError("connection_lost")
        return await super()._agenerate(messages,**kwargs)


def graph(saver,replies):
    delivery=ConversationDeliveryMiddleware(32,64,answer_view=True)
    return build_conversation_agent(model=Fake(responses=replies),grants=[p.grant()],
        permission_mode="request_standard",middleware=[delivery],checkpointer=saver,
        model_calls=32,tool_calls=64)


def test_real_checkpoint_after_loss_and_new_prompt():
    async def run():
        saver=InMemorySaver()
        g=graph(saver,[draft,AIMessage(content="never")])
        cfg=dict(configurable=dict(thread_id="one"))
        with pytest.raises(RuntimeError,match="connection_lost"):
            await g.ainvoke(dict(messages=[HumanMessage(content="研究")]),cfg)
        ms=(await g.aget_state(cfg)).values["messages"]
        assert ms[-1].status=="success"
        public=public_messages(dict(values=dict(messages=[x["data"] for x in messages_to_dict(ms)])))
        assert args["findings"] in public[-1]["content"] and not public[-1]["final_answer"]
        assert not (await g.aget_state(dict(configurable=dict(thread_id="two")))).values
        g=graph(saver,[AIMessage(content="独立结论")])
        out=await g.ainvoke(dict(messages=[HumanMessage(content="/resume 继续")]),cfg)
        assert out["messages"][-1].text=="独立结论"
        assert p.index(p.resumed(out))["last_draft"].startswith("**阶段底稿")
        assert sum(isinstance(m,ToolMessage) for m in out["messages"])==1
    asyncio.run(run())


def test_original_wire_and_invalid_notes():
    items=[dict(type="reasoning",id="r",encrypted_content="opaque",summary=[]),
           dict(type="function_call",name=p.SAVE,arguments=json.dumps(args),call_id="s")]
    msg=decode(dict(id="ok",status="completed",output=items),"gpt-6.2-sol").generations[0].message
    shown=p.show_draft(msg)
    assert args["remaining"] in shown.text and "opaque" not in shown.text
    assert transcript([p.original(shown)])==items
    assert p.original(shown.model_copy(update={"content":"changed"})).text=="changed"
    for bad in ("","<think>","<||DSML","x"*2801):
        invalid=AIMessage(content="",tool_calls=[dict(call,args=dict(args,findings=bad))])
        assert not p.show_draft(invalid).text


def test_restart_and_summary_orientation():
    from langchain.agents.middleware import ModelRequest
    model=ResearchResponses(model_name="gpt-6.2-sol",api_key="offline",effort="high",max_tokens=32768,timeout=10)
    first=HumanMessage(id="one",content="old")
    second=HumanMessage(id="two",content="【仅用本对话和公开资料】/resume 继续")
    old=ToolMessage(content="ok",name="read",tool_call_id="first")
    req=ModelRequest(model=model,messages=[second],state={"messages":[first,old,second]},tools=[p.grant().tool])
    d=ConversationDeliveryMiddleware(32,64,answer_view=True)
    d.progress_enabled=True
    v=d.request_for_delivery(req)
    assert v.messages[-1]==second and "first" in v.messages[-2].text
    assert model._get_request_payload(v.messages,tools=v.tools,tool_choice=v.tool_choice)["tool_choice"]["name"]==p.SAVE
    d.near_margin=lambda: True
    assert not d.request_for_delivery(req).tools
    state=dict(messages=[first,old,HumanMessage(content="a different subject")])
    assert not p.resumed(state)
    assert not p.ready([second,p.show_draft(draft),old],[])
    assert p.ready([second,p.show_draft(draft)]+[old]*7,[])


def test_authorized_override_only_and_margin(monkeypatch):
    from sec_agent.adapters import model_controls
    old=dict(model_calls=12,tool_calls=20)
    spec=dict(extended_conversation=dict(owner_id="me",projects=["a"],previous=old))
    assert p.operating_limits(spec,dict(owner_id="me",project_id="a"),old)["tool_calls"]==64
    assert p.operating_limits(spec,dict(owner_id="me",project_id="a"),old,model="gpt-6.2-sol")==dict(
        model_calls=48,tool_calls=96,max_input_characters=480000)
    assert p.operating_limits(spec,dict(owner_id="me",project_id="b"),old,model="gpt-6.2-sol")==old
    for who,project in (("me","b"),("you","a")):
        assert p.operating_limits(spec,dict(owner_id=who,project_id=project),old)==old
    assert p.operating_limits(spec,dict(owner_id="me",project_id="a"),{})=={}
    guard=NS(store=None,owner="",budget="",delivery=False,sponsored_usage=dict(member="me",thread="one"),
             prices=NS(model="gpt-6.2-sol"),reserved=340000)
    funds=2000000
    monkeypatch.setattr(model_controls,"snapshot",lambda *a:NS(scope=lambda **kw:dict(available_micros=funds)))
    assert not p.writing_margin(guard)
    funds=900000
    assert p.writing_margin(guard)


def test_real_agent_binds_named_choice_once_then_restores_freedom(monkeypatch):
    payloads=[]
    def generate(self,messages,stop=None,run_manager=None,**kwargs):
        payloads.append(self._get_request_payload(messages,**kwargs))
        if len(payloads)==1:
            item=dict(type="function_call",name=p.SAVE,arguments=json.dumps(args),call_id="saved")
        else:
            item=dict(type="message",content=[dict(text="finished")])
        return decode(dict(status="completed",id="r",output=[item]),self.model_name)
    monkeypatch.setattr(ResearchResponses,"_generate",generate)
    model=ResearchResponses(model_name="gpt-6.2-sol",api_key="offline",effort="high",max_tokens=32768,timeout=10)
    delivery=ConversationDeliveryMiddleware(32,64,answer_view=True)
    g=build_conversation_agent(model=model,grants=[p.grant()],permission_mode="request_standard",
        middleware=[delivery],checkpointer=None,model_calls=32,tool_calls=64)
    old=AIMessage(content="",tool_calls=[dict(name="read",args={},id="old")])
    ms=[HumanMessage(content="earlier"),old,ToolMessage(content="ok",name="read",tool_call_id="old"),
        HumanMessage(content="/resume continue")]
    out=asyncio.run(g.ainvoke(dict(messages=ms)))
    assert out["messages"][-1].text=="finished"
    assert [v["tool_choice"] for v in payloads]==[dict(type="function",name=p.SAVE),"auto"]
    assert args["evidence"] in out["messages"][-3].text


def test_six_resumptions_keep_only_current_research():
    from langchain_core.messages import HumanMessage
    from sec_agent.agent_runtime.conversation_progress import resumed
    msgs=[HumanMessage(content=s) for s in ["unrelated","original"]+["/resume"]*7]
    assert resumed(dict(messages=msgs))==msgs[1:-1]


def test_repeated_summary_with_retired_question_keeps_pins():
    from langchain.agents.middleware import ModelRequest
    model=ResearchResponses(model_name="gpt-6.2-sol",api_key="offline",effort="high",max_tokens=32768,timeout=10)
    first=HumanMessage(id="original",content="original company question")
    review=AIMessage(content="open issue from financial review",additional_kwargs={"financial_review_draft":True})
    state={"messages":[first,draft,review]+[HumanMessage(id=str(i),content="/resume") for i in range(7)]}
    for i in range(3):
        req=ModelRequest(model=model,messages=[HumanMessage(id="summary",content=str(i))],state=state,tools=[])
        v=p.orient(req)
        assert "original company question" in v.messages[0].text
        assert "open issue from financial review" in v.messages[0].text
        assert "仍待核对" in v.messages[0].text
        assert len(p.orient(v).messages)==2


def test_pending_deliverable_keeps_current_tool_pairs():
    from langchain_core.messages import HumanMessage,AIMessage,ToolMessage
    from sec_agent.agent_runtime.conversation_delivery import pending_work_view
    def pair(cid):
        return [AIMessage(content="",tool_calls=[dict(name="ReadWorkingNote",id=cid,args={})]),
                ToolMessage(content="authorized data",tool_call_id=cid)]
    old=HumanMessage(content="旧约束",id="old")
    current=HumanMessage(content="开放研究",id="current")
    answer=AIMessage(content="前次判断")
    active=pair("current-read")
    messages=[old,*pair("prior-read"),answer,current,*active]
    assert pending_work_view(messages,dict(messages=messages))==[old,answer,current,*active]
    assert pending_work_view(messages[:4],dict(messages=messages))==messages[:4]


def test_funded_sol_capacity_builds_native_graph():
    import pytest
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from sec_agent.agent_runtime.conversation_agent import build_conversation_agent
    grant=dict(owner_id="owner",project_id="project")
    original=dict(model_calls=12,tool_calls=20)
    spec=dict(extended_conversation=dict(owner_id="owner",projects=["project"],previous=original))
    settings=p.operating_limits(spec,grant,original,model="gpt-6.2-sol")
    assert settings.pop("max_input_characters")==480000
    def build(**limits):
        return build_conversation_agent(model=FakeMessagesListChatModel(responses=[]),grants=[],
            permission_mode="request_standard",checkpointer=None,**limits)
    assert build(**settings)
    for invalid in [dict(settings,model_calls=49),dict(settings,tool_calls=97)]:
        with pytest.raises(ValueError,match="conversation_run_limit_invalid"):
            build(**invalid)


def test_evidence_step_uses_remaining_grants_reserves_answer_and_resets(monkeypatch):
    from sec_agent.agent_runtime import deepseek_structured_agents as ds
    class DS:
        max_tokens=32768
    monkeypatch.setattr(ds,'ReasoningPreservingChatDeepSeek',DS)
    msgs=[HumanMessage('compare'),ToolMessage('{}',name='search_project_assets',tool_call_id='t',
                                           artifact={'saved_originals':[{'key':'a'}]})]
    class Request(NS):
        def override(self,**changes):
            return Request(**{**vars(self),**changes})
    request=Request(state={'messages':msgs},model=DS(),model_settings={},
                    tools=[NS(name='read_research_archive'),NS(name='calculate_research_metric'),NS(name='other')])
    def price(req,available=17):
        return p.DeliveryPlan(available,12 if req.model_settings else 20,'CNY')
    step=p.evidence_step(request,price)
    assert len(step.tools)==2 and step.model_settings['max_tokens']==8192
    assert not p.evidence_step(request,lambda req:price(req,15))
    msgs.append(HumanMessage('different task'))
    assert not p.evidence_step(request,price)
