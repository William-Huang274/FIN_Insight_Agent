"""Exercise checkpoint boundaries without a provider or synthetic continuation message."""
import asyncio
from copy import deepcopy

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from apps.workbench.backend.application.conversation_context import context_messages, context_status
from sec_agent.agent_runtime.continuous_context_surface import prefix_fingerprint
from sec_agent.agent_runtime.conversation_agent import (
    ConversationDeliveryMiddleware, GrantedTool, build_conversation_agent,
)


def test_sdk_snapshot_keeps_typed_prefix_and_still_rejects_an_edited_interior():
    raw = [HumanMessage(content='question',id='q'),
           AIMessage(content='',id='a',usage_metadata=dict(input_tokens=21,output_tokens=3,total_tokens=24),
                     tool_calls=[dict(id='t',name='read',args={})]),
           ToolMessage(content='source',id='b',tool_call_id='t'),
           AIMessage(content='answer',id='c')]
    record = dict(prefix_end=3,first_original_id='q',last_original_id='b',count=1,
                  prefix_sha256=prefix_fingerprint(raw[:3]),
                  message=HumanMessage(content='summary').model_dump(mode='json'))
    state = dict(values=dict(messages=[m.model_dump(mode='json') for m in raw],request_summary=record))
    saved=deepcopy(state)
    assert context_messages(state)==raw
    assert context_status(state)['summary_status']=='active' and state==saved
    state['values']['messages'][1]['content']='changed'
    from sec_agent.agent_runtime.model_context import RequestSummaryMiddleware
    from apps.workbench.backend.application.conversation_context import checkpoint_index
    altered=deepcopy(state)
    status=context_status(state)
    assert status['summary_status']=='failed' and not status['summary_text']
    assert status['failure_notice']==status['notice'] and '原始消息' in status['notice']
    assert status['projected_message_count']==status['original_message_count']==4
    assert status['regions'] and checkpoint_index(context_messages(state))
    assert state==altered
    with pytest.raises(ValueError,match='request_summary_history_changed'):
        RequestSummaryMiddleware.projected_messages({**state['values'],'messages':context_messages(state)})
    with pytest.MonkeyPatch.context() as patch:
        def unexpected(state):
            raise ValueError('unrelated_failure')
        patch.setattr(RequestSummaryMiddleware,'projected_messages',staticmethod(unexpected))
        with pytest.raises(ValueError,match='unrelated_failure'):
            context_status(state)
    assert context_messages(dict(values=dict(messages=[dict(role='user',content='older')])))[0].content=='older'


class Script(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.parametrize(('models','tools'),[(2,8),(6,1)])
def test_rebuilt_chat_closes_tools_at_original_boundary_and_reopens_only_for_new_question(models,tools):
    seen=[]
    reads=[]

    @tool
    def inspect_record(key:str):
        """Read one record."""
        reads.append(key)
        return key

    class Delivery(ConversationDeliveryMiddleware):
        def request_for_delivery(self,request):
            view=super().request_for_delivery(request)
            seen.append(bool(view.tools))
            return view

    def call(key):
        return AIMessage(content='',tool_calls=[dict(name='inspect_record',args=dict(key=key),id=key)])

    cp=InMemorySaver()
    def graph(*responses):
        return build_conversation_agent(model=Script(responses=list(responses)),checkpointer=cp,
            permission_mode='request_standard',
            grants=[GrantedTool(inspect_record,'read','read a record')],model_calls=models,tool_calls=tools,
            middleware=[Delivery(models,tools)])

    async def run():
        cfg={'configurable':{'thread_id':'one'}}
        first=graph(call('before'))
        await first.ainvoke({'messages':[HumanMessage(content='first')]},cfg,interrupt_before=['tools'])
        assert (await first.aget_state(cfg)).next==('tools',)
        second=graph(AIMessage(content='done'),call('after'),AIMessage(content='new answer'))
        assert 'ModelCallLimitMiddleware.before_model' in second.nodes
        assert 'ToolCallLimitMiddleware.after_model' in second.nodes
        result=await second.ainvoke(None,cfg)
        assert [m.content for m in result['messages'] if isinstance(m,HumanMessage)]==['first']
        assert result['messages'][-1].content=='done'
        assert seen==[True,False] and reads==['before']
        await second.ainvoke({'messages':[HumanMessage(content='new question')]},cfg)
        assert seen==[True,False,True,False] and reads==['before','after']
    asyncio.run(run())


def test_parallel_tools_and_exhausted_turn_are_checked_against_saved_calls():
    from sec_agent.agent_runtime.conversation_agent import _TurnModelLimit, _TurnToolLimit
    from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError

    def call(*ids):
        return AIMessage(content='',tool_calls=[dict(name='lookup',args={},id=i) for i in ids])

    state=dict(messages=[HumanMessage(content='one'),call('a','b'),
                         ToolMessage(content='old',tool_call_id='a'),ToolMessage(content='old',tool_call_id='b'),
                         call('c','d')],thread_model_call_count=2,thread_tool_call_count={'__all__':2})
    with pytest.raises(ModelCallLimitExceededError):
        _TurnModelLimit(run_limit=2,exit_behavior='error').before_model(state,None)
    result=_TurnToolLimit(run_limit=3,exit_behavior='continue').after_model(state,None)
    assert result['thread_tool_call_count']['__all__']==3
    assert result['run_tool_call_count']['__all__']==4
    assert any(isinstance(m,ToolMessage) and m.tool_call_id=='d' for m in result['messages'])
