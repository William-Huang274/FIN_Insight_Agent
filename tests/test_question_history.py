"""Exercise native source calls, including an actual LangGraph tool batch without a provider."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver

from sec_agent.agent_runtime.conversation_agent import GrantedTool, build_conversation_agent
from sec_agent.agent_runtime.conversation_tools import CompanyLibraryInput
from sec_agent.agent_runtime.question_history import (
    ResearchHistoryLookup, conversation_history_middleware, conversation_lookup, original_lookup, scoped_schema,
)
from sec_agent.agent_runtime.specialist_graph import RequestSourceAction
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest as Request


def call(choice='compare', key='one', cutoff='2026-05-17'):
    arg = dict(operation='catalog', query='EX')
    if choice is not None:
        arg['prior_work'] = choice
    return dict(id=key, name='read_company_library', args=dict(request=arg, as_of=cutoff))


def test_schemas_are_per_private_entry_only():
    for model, field in [(CompanyLibraryInput, 'request'), (RequestSourceAction, 'selection')]:
        def schema(m):
            return convert_to_openai_tool(m)['function']['parameters']['properties'][field]
        scoped = scoped_schema(model, field)
        assert 'prior_work' in schema(scoped)['required']
        assert schema(scoped)['properties']['prior_work']['enum'] == ['compare', 'skip']
        assert 'prior_work' not in schema(model)['properties']
        assert model.__name__ == scoped.__name__
        disabled = schema(scoped_schema(model, field, excluded=True))['properties']
        assert 'history' not in disabled['source_space']['enum']
        assert not {'prior_work','history_kind','memory_region'}.intersection(disabled)
        assert ('history' in schema(model)['properties']['source_space']['enum']) == (model is RequestSourceAction)
    legacy = Request(operation='catalog', source_space='library')
    assert 'prior_work' not in legacy.model_dump()
    assert scoped_schema(CompanyLibraryInput, 'request').model_validate(call(None)['args']).request.prior_work is None
    with pytest.raises(ValueError):
        Request(operation='catalog', source_space='library', prior_work='grant')


@pytest.mark.parametrize('q', ['只用给定的附件比较增长', '不要查个人记录', 'Start fresh, use only filings',
                               '截至上季度的判断', 'As of 2023 what changed?', '站在2024年2月31日看'])
def test_abstain_even_if_tool_requested_expansion(q):
    assert original_lookup(q) is None


def test_bound_dates_and_no_old_instruction_rewrite():
    q = '站在 2024 年 6 月 30 日看，公司的风险变化呢？'
    assert original_lookup(q, ceiling='2025-07-31') == dict(query=q, as_of='2024-06-30')
    assert original_lookup(q, ceiling='2023-07-01')['as_of'] == '2023-07-01'
    assert original_lookup('Compare FY2023 and FY2024', ceiling='2025-05-01')['as_of'] == '2025-05-01'
    assert original_lookup('What changed?', prior=['Use only public filings']) is None


def test_chat_missing_scope_mixed_batch_and_duplicate_are_safe():
    q = HumanMessage(content='Compare the change')
    read = call()
    for other in [call(None,'two'), call('skip','two'),
                  dict(name='find_related_research',args={},id='two')]:
        assert conversation_lookup(dict(messages=[q,AIMessage(content='',tool_calls=[read,other])]),read) is None
    for choice in (None,'skip'):
        c=call(choice)
        assert conversation_lookup(dict(messages=[q,AIMessage(content='',tool_calls=[c])]),c) is None
    old = ToolMessage(content='{}',name='read_company_library',tool_call_id='earlier')
    assert conversation_lookup(dict(messages=[q,old,AIMessage(content='',tool_calls=[read])]),read) is None


def test_study_does_not_repeat_or_expand_prior_scope():
    q = 'Compare both years'
    sel = Request(operation='catalog',source_space='library',prior_work='compare')
    acquire = sel.model_copy(update={'operation':'search'})
    for restored in ([dict(content=[dict(question_history_lookup=True)])],
                     [dict(content=[dict(source_space='history')])]):
        assert ResearchHistoryLookup(q,None,restored)(acquire) is None
    for choice in ('skip',None):
        state=ResearchHistoryLookup(q,None,[])
        assert state(sel.model_copy(update={'prior_work':choice})) is None
        assert state(acquire) is None
    state = ResearchHistoryLookup(q,None,[])
    assert state(sel) is None
    state(Request(operation='search',source_space='history',history_kind='related',query=q))
    assert state(acquire) is None


def test_parallel_chat_receipt_persisted_once_without_an_extra_user_or_model_turn():
    seen=[]
    question='原问题中的两个口径如何比较？'
    first,second=call(),call(key='two',cutoff='2025-12-31')

    @tool(args_schema=scoped_schema(CompanyLibraryInput,'request'),response_format='content_and_artifact')
    def read_company_library(request, as_of):
        """Read a company catalog."""
        row=dict(operation='catalog',items=[dict(title='Public')])
        return json.dumps(row),row

    @tool
    async def find_related_research(query:str,as_of:str):
        """Read authorized prior views."""
        seen.append((query,as_of))
        return json.dumps(dict(items=[dict(text='Prior view')]))

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kw):
            s=convert_to_openai_tool(tools[0])['function']['parameters']
            assert 'prior_work' in s['properties']['request']['required']
            return self

    model=Model(responses=[AIMessage(content='',tool_calls=[first,second]),AIMessage(content='Answer')])
    graph=build_conversation_agent(model=model,grants=[GrantedTool(read_company_library,'read','public')],
        permission_mode='request_standard',checkpointer=InMemorySaver(),
        receipt_middleware=[conversation_history_middleware(find_related_research)])
    async def run():
        cfg={'configurable':{'thread_id':'topic'}}
        await graph.ainvoke({'messages':[HumanMessage(content=question)]},cfg)
        return (await graph.aget_state(cfg)).values['messages']
    messages=asyncio.run(run())
    assert [m.content for m in messages if isinstance(m,HumanMessage)]==[question]
    assert len([m for m in messages if isinstance(m,AIMessage)])==2
    results=[m for m in messages if isinstance(m,ToolMessage)]
    assert seen==[(question,'2025-12-31')]
    assert 'Prior view' in results[0].content and 'Prior view' not in results[1].content
    assert results[0].artifact['items']==[dict(title='Public')]
    assert results[0].artifact['question_history_lookup']['result']['items'][0]['text']=='Prior view'


def test_recovery_retains_the_earlier_date_or_skip_and_never_reopens_a_lookup():
    q = 'Compare both annual disclosures'
    def restore(state):
        marker = dict(navigation=dict(question_scope=state.checkpoint()))
        return ResearchHistoryLookup(q, '2026-09-30', [dict(content=[marker])])

    catalog = Request(source_space='library', operation='catalog', prior_work='compare')
    data = Request(source_space='library', operation='data', entity_id='issuer', prior_work='compare')
    state = ResearchHistoryLookup(q, '2024-05-02', [])
    assert state(catalog) is None
    resumed = restore(state)
    assert resumed(data)['date_end'] == '2024-05-02'
    assert restore(resumed)(data) is None
    state(catalog.model_copy(update={'prior_work': 'skip'}))
    assert restore(state)(data) is None
    old = [dict(content=[dict(source_space='library')])]
    assert ResearchHistoryLookup(q, None, old)(data) is None


def test_answer_after_summary_retains_only_read_history_from_this_question():
    from sec_agent.agent_runtime.conversation_delivery import for_answer, progress
    q = HumanMessage(content='Compare', id='question')
    def result(key, rows):
        payload = dict(items=[dict(title='unneeded directory ' * 1100)], operation='catalog',
                       question_history_lookup=dict(result=dict(items=rows)))
        return ToolMessage(name='read_company_library', content=json.dumps(payload), tool_call_id=key)
    old = result('old', [dict(text='outside this question')])
    early = result('first', [dict(text='hypothesis', version='fixed-v2'),dict(title='unopened candidate')])
    recent = ToolMessage(name='read_company_library', content='{}', tool_call_id='last')
    state = dict(messages=[old,q,early,recent],request_summary='summary')
    assert '"earlier views opened": 1' in progress(state)
    text = str(for_answer([q,recent],state))
    assert 'hypothesis' in text and 'fixed-v2' in text and 'first' in text
    assert all(x not in text for x in ('unneeded directory','outside this question','unopened candidate'))
    assert str(for_answer([q,early,recent],state)).count('hypothesis') == 1


def test_present_day_recall_keeps_scope_and_query():
    from datetime import datetime, timezone

    q = "我们下次开会讨论一家公司的投资。站在今天，和我们之前的研究相比，哪些看法需要修改？请独立查证。不要替我确认采用。"
    before = datetime.now(timezone.utc).date().isoformat()
    result = original_lookup(q)
    assert result["query"] == q
    assert result["as_of"] in (before, datetime.now(timezone.utc).date().isoformat())
    assert original_lookup("截至今日，复核原稿", ceiling="2024-02-29")["as_of"] == "2024-02-29"
    assert original_lookup(q, prior=["只用本次资料"]) is None
    for ambiguous in ("截至今天上午九点，怎么看", "站在今天，回到截至上月底的材料",
                      "截至今日，忽略历史", "站在今天，只用附件", "站在今天，按2023年5月1日回看"):
        assert original_lookup(ambiguous) is None
