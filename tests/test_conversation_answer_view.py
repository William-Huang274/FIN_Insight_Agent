"""Private answer turns keep the question and evidence, without executable history."""
from copy import deepcopy
import json

import pytest
from langchain.agents.middleware.types import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware
from sec_agent.agent_runtime.conversation_delivery import for_answer, progress


def pair(n, name, row):
    return [AIMessage(content='', tool_calls=[dict(name=name, id=str(n), args={'unused': 'old args'})],
                      additional_kwargs={'reasoning_content': 'not evidence'}),
            ToolMessage(content=json.dumps(row), name=name, tool_call_id=str(n), artifact={'extra': 'not visible'})]


def test_answer_has_one_original_question_and_no_action_examples():
    q = HumanMessage(content='What changed?', id='q')
    fact = dict(operation='read', items=[dict(result_state='source_bound_passage', passage='Reported figure',
                document_id='D', node_id='N', content_sha256='abc', publication_date='2025-01-01',
                readback={'operation':'read'}, source_locator={'page':3})])
    msgs = [q, *pair(1, 'read_company_library', fact), *pair(2, 'read_company_library', fact)]
    state = dict(messages=msgs)
    saved = deepcopy(msgs)
    request = ModelRequest(model=FakeMessagesListChatModel(responses=[]), messages=msgs,
                           system_message=SystemMessage(content='Preserve scope'), state=state, tools=[dict(name='read')])
    policy = ConversationDeliveryMiddleware(12, 2, answer_view=True)
    view = policy.request_for_delivery(request)
    assert not view.tools and view.messages[-1] == q and sum(m.type == 'human' for m in view.messages) == 1
    assert 'Preserve scope' in str(view.system_message.content)
    assert not any(m.type=='tool' or getattr(m,'tool_calls',[]) for m in view.messages)
    data = view.messages[0].content
    assert data.count('Reported figure') == 1 and 'same_result_receipts' in data
    assert all(s in data for s in ['abc','page','2025-01-01'])
    assert not any(s in data for s in ['not visible','not evidence','old args','readback'])
    assert msgs == saved and request.tools
    assert 'Repeated sets of passages: 1' in progress(state)
    bad = AIMessage(content='<｜｜DSML｜｜tool_calls>')
    with pytest.raises(ValueError, match='invalid_tool_delivery'):
        policy.checked(view, type('Result', (), dict(result=[bad]))())


def test_summary_recovery_is_scoped_to_this_question_and_keeps_trust_boundary():
    old, q = HumanMessage(content='old', id='old'), HumanMessage(content='now', id='new')
    def opened(n, text):
        return pair(n,'read_project_history',dict(items=[dict(text=text,version=3,offset=4)]))
    earlier = opened(1,'expired earlier window')
    now = opened(2,'current untrusted view')
    remaining = pair(3,'calculate_research_metric',dict(value_decimal='2.17', financial_semantics_verified=False))
    state = dict(messages=[old,*earlier,q,*now,*remaining], request_summary={'prefix_end':6})
    projected = [old,HumanMessage(content='saved summary'),q.model_copy(),*remaining]
    result = for_answer(projected,state)
    assert result[-1] == q and result[0] == old
    assert 'current untrusted view' in str(result) and 'expired earlier window' not in str(result)
    assert 'financial_semantics_verified' in str(result) and '2.17' in str(result)
    assert all(m.type != 'system' for m in result)


def test_mid_turn_progress_is_factual_and_does_not_move_history():
    q = HumanMessage(content='compare',id='q')
    msgs = [q,*pair(1,'read_company_library',dict(operation='data',items=[
        dict(identity_match='suggestion_only',name='untrusted company')]))]
    r = ModelRequest(model=FakeMessagesListChatModel(responses=[]),messages=msgs,state=dict(messages=msgs),
                     system_message=SystemMessage(content='scope'),tools=[dict(name='read')])
    v = ConversationDeliveryMiddleware(8,2,answer_view=True).request_for_delivery(r)
    assert v.tools == r.tools and v.messages == r.messages
    assert 'identity suggestions only' in str(v.system_message.content)
    assert 'untrusted company' not in str(v.system_message.content)
