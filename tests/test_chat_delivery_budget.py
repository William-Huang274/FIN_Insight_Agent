import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sec_agent.agent_runtime.conversation_delivery import fit_answer, receipt_visibility, dump_wire
from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware, research_system_prompt
from sec_agent.agent_runtime.openai_research import ResearchResponses
from sec_agent.research_foundation.research_methods import CROSS_PERIOD_GUIDANCE


class Request(SimpleNamespace):
    def override(self, **kw):
        return Request(**(vars(self) | kw))


@pytest.mark.parametrize('model', ['gpt-6.2-sol','gpt-6.2-astra','deepseek-v4-flash','deepseek-v4-pro','claude-opus',None])
@pytest.mark.parametrize('stage', ['research','authoring'])
def test_method_is_shared(model,stage):
    prompt = research_system_prompt(['calculate_research_metric'],model=model,stage=stage)
    assert prompt.count(CROSS_PERIOD_GUIDANCE)==1
    assert all(s in prompt for s in ('compare_periods','batch','单季','主管'))


def make(size=4000, candidate=False):
    row=dict(result_state='retrieval_candidate' if candidate else 'source_bound_passage',
             document_id='doc',passage_id='pid',title='report',source_url='https://example.org/doc')
    row['menu' if candidate else 'passage']='evidence'+('中'*size)
    m=ToolMessage(name='read_public_source',tool_call_id='x',content=json.dumps(
        dict(operation='search',items=[row],read_only=True,source_snapshot_sha256='version'),ensure_ascii=False))
    return m


def test_only_pure_navigation_can_be_replaced():
    m=make(candidate=True)
    from sec_agent.agent_runtime.model_context import project_tool_history
    def candidates(m):
        return project_tool_history([m],policy='continuous_surface',writing=True)[0]
    view=candidates(m)
    assert 'original_json_pointer' in view.content and 'doc' in view.content and len(view.content)<len(m.content)
    assert 'menu' in m.content
    for x in [make(),m.model_copy(update={'status':'error'}),
              m.model_copy(update={'content':json.dumps(dict(json.loads(m.content),question_history_lookup={'result':1}))})]:
        assert candidates(x) is x


def request(m):
    q=HumanMessage(content='keep THIS exact question',id='q')
    a=AIMessage(content='',tool_calls=[dict(name=m.name,id='x',args={})])
    msgs=[q,a,m]
    model=ResearchResponses(model_name='gpt-6.2-sol',api_key='offline',effort='high',
                            max_tokens=32768,timeout=1,editing={'policy':'continuous_surface'})
    return Request(state=dict(messages=msgs),messages=msgs,system_message=SystemMessage(content='rules'),
                   tools=[dict(type='function',function=dict(name='read_public_source',parameters={'type':'object'}))],
                   tool_choice=None,model=model)


def test_early_answer_and_bounded_read_are_distinct_from_full_delivery():
    req=request(make(30000))
    delivery=ConversationDeliveryMiddleware(12,20,answer_view=True)
    events=[]
    delivery.notify=events.append
    delivery.input_limit=5000
    view=delivery.request_for_delivery(req)
    assert not view.tools and events and req.tools
    msgs=[view.system_message,*view.messages]
    measure=lambda x:len(dump_wire(req.model,x,[]))
    fitted,n,mode=fit_answer(msgs,measure,5000)
    assert mode=='partial' and n==measure(fitted)<=5000
    assert fitted[-1].content==req.messages[0].content
    assert 'partial' in fitted[1].content and 'evidence' in fitted[1].content
    for chosen,expected in [(msgs,['pid']),(fitted,[])]:
        wire=req.model._get_request_payload(chosen,tools=[])
        assert receipt_visibility(req.state,wire,chosen)==[dict(call_id='x',passages=expected)]
    assert fit_answer(msgs,measure,10)[2]=='unfit'
    assert len(req.messages[-1].content)>30000
    with pytest.raises(ValueError,match='empty_delivery'):
        delivery.checked(view,SimpleNamespace(result=[AIMessage(content='')]))


@pytest.mark.parametrize('provider',['openai','deepseek'])
def test_exact_tool_output_only(provider):
    req=request(make())
    m=req.messages[-1]
    wire=({'input':[dict(type='function_call_output',call_id='x',output=m.content)]} if provider=='openai'
          else {'messages':[dict(role='tool',tool_call_id='x',content=m.content)]})
    assert receipt_visibility(req.state,wire,[])==[dict(call_id='x',passages=['pid'])]
    assert not receipt_visibility(req.state,{'input':[dict(role='user',content=m.content)]},[])
    assert not receipt_visibility(dict(messages=req.messages+[m]),wire,[])


def test_evidence_version_and_run_boundaries(tmp_path):
    from apps.workbench.backend.application.reader_evidence import attach_delivery
    tid,rid,other=map(str,(uuid4(),uuid4(),uuid4()))
    d=tmp_path/tid/rid
    d.mkdir(parents=True)
    e=dict(actor='conversation',event='outcome',status='success',receipt_visibility=[dict(call_id='x',passages=['pid'])])
    (d/'model-call-events.jsonl').write_text(json.dumps(e)+'\n{',encoding='utf8')
    groups=[(dict(run_id=k,call_id='x'),[dict(stage='read',source_id='pid'),dict(stage='candidate',source_id='pid')])
            for k in (rid,other)]
    attach_delivery(tmp_path,tid,groups)
    assert groups[0][0]['sent_passages']==1 and groups[0][1][0]['sent_passage']
    assert 'sent_passage' not in groups[0][1][1] and 'sent_passages' not in groups[1][0]


@pytest.mark.parametrize('model',['deepseek-v4-flash','deepseek-v4-pro','gpt-6.2-sol'])
def test_real_encoder_holds_question_and_recovers_explicit_passages(model):
    from sec_agent.agent_runtime.deepseek_structured_agents import ReasoningPreservingChatDeepSeek
    tool=make(1700)
    row=json.loads(tool.content)['items'][0]
    rows=[dict(row,passage_id=str(i),reading_guide='x'*3000) for i in range(16)]
    req=request(tool.model_copy(update={'content':json.dumps(dict(items=rows),ensure_ascii=False)}))
    if model.startswith('deepseek'):
        req.model=ReasoningPreservingChatDeepSeek(model=model,api_key='offline',max_retries=0,
            use_responses_api=False,extra_body={'thinking':{'type':'enabled'}})
    stage=ConversationDeliveryMiddleware(12,20,answer_view=True)
    stage.input_limit=17500
    stage.notify=lambda event:None
    view=stage.request_for_delivery(req)
    assert not view.tools
    fit,n,mode=fit_answer([view.system_message,*view.messages],
        lambda x:len(dump_wire(req.model,x,[])),17500)
    assert mode=='partial' and n<=17500 and fit[-1].content==req.messages[0].content
    wire=req.model._get_request_payload(fit,tools=[])
    visible=receipt_visibility(req.state,wire,fit)
    assert 0<len(visible[0]['passages'])<len(rows)


def test_character_pressure_uses_native_summary_once_then_reopens_exact_current_reads():
    import asyncio
    from sec_agent.agent_runtime.model_context import RequestSummaryMiddleware
    class Recorder:
        calls=0
        async def ainvoke(self,*args,**kw):
            self.calls+=1
            return AIMessage(content='working note')
    req=request(make())
    recorder=Recorder()
    summary=RequestSummaryMiddleware(model=req.model,audited_model=recorder,trigger_tokens=90000,
        keep_tokens=30,per_user_turn=True,context_policy='continuous_surface',navigation_trigger_tokens=100)
    summary.bind_context('rules',req.tools)
    req.state['messages']=[HumanMessage(id='first',content='original scope'),
        AIMessage(id='prior',content='history '*1100),*req.messages,AIMessage(id='last',content='last '*100)]
    for i,m in enumerate(req.state['messages']):
        if not m.id:m.id=str(i)
    assert asyncio.run(summary.abefore_model(req.state,None)) is None
    summary.character_budget=(req.model,11000)
    req.state.update(asyncio.run(summary.abefore_model(req.state,None)))
    assert req.state['request_summary']['context_policy']=='continuous_surface'
    assert asyncio.run(summary.abefore_model(req.state,None)) is None and recorder.calls==1
    projected=summary.projected_messages(req.state)
    assert not any(isinstance(m,ToolMessage) for m in projected)
    stage=ConversationDeliveryMiddleware(12,20,answer_view=True)
    stage.summary=summary
    view=stage.request_for_delivery(req.override(messages=projected),force=True)
    assert not view.tools and view.messages[-1].id=='q'
    wire=req.model._get_request_payload([view.system_message,*view.messages],tools=[])
    assert receipt_visibility(req.state,wire,view.messages)==[dict(call_id='x',passages=['pid'])]
    req.state['messages'][1].content='changed'
    with pytest.raises(ValueError,match='history_changed'):
        stage.request_for_delivery(req.override(messages=projected),force=True)


def test_soft_pressure_preserves_primary_work_before_writing():
    req=request(make(40))
    old=make(35000).model_copy(update={"tool_call_id":"previous"})
    prior=AIMessage(content="",tool_calls=[dict(name=old.name,id="previous",args={})])
    req.messages=[HumanMessage(content="原要求"),prior,old,AIMessage(content="已完成原研究"),*req.messages]
    req.state=dict(messages=req.messages)
    delivery=ConversationDeliveryMiddleware(12,20,answer_view=True)
    delivery.input_limit=5000
    delivery.notify=lambda event:None
    assert not delivery.request_for_delivery(req).tools
    delivery.pending_work=lambda state:True
    view=delivery.request_for_delivery(req)
    assert view.tools and any(isinstance(m,ToolMessage) and m.tool_call_id=="x" for m in view.messages)
    assert all(m is not old for m in view.messages)
    # Hard admission and writing limits take precedence.
    assert not delivery.request_for_delivery(req,force=True).tools
