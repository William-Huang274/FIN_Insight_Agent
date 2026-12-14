import json
from types import SimpleNamespace

import pytest
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import ToolException

from sec_agent.agent_runtime.organization_work_session import (
    FILING_SEARCH, filing_completion_request, filing_source_tool, focused_filing_question, verified_filing_answer,
)
from sec_agent.research_foundation.source_bound_calculator import sources_from_receipts


QUESTION = '甲公司 2025 财年年报里，Microsoft Cloud 毛利率是多少？公司将其归因于什么？'
FILING = 'https://www.sec.gov/Archives/edgar/data/1234/000000123426000001/report.htm'
QUOTE = 'Cloud gross margin percentage decreased to 66% driven by growing AI product usage, offset by efficiency gains.'


def passage():
    return {'result_state': 'source_bound_passage', 'writer_citable': True, 'numeric_fact_authority': False,
            'passage_id': 'passage-1', 'passage': QUOTE, 'original_source': {'source_url': FILING}}


def receipt(items=None, *, filings=(FILING,), name=FILING_SEARCH, status='success'):
    return ToolMessage(name=name, content='receipt', tool_call_id='one', status=status,
                       artifact={'operation': 'search', 'items': [passage()] if items is None else items,
                                 'organization_report_scope': {'status': 'verified', 'basis': 'admitted_task_question',
                                                               'filings': [{'original_filing_key': f} for f in filings]}})


class Request(SimpleNamespace):
    def override(self, **updates):
        return Request(**{**vars(self), **updates})


def request(*messages):
    return Request(state={'messages': [HumanMessage(content=QUESTION), *messages]},
                   tools=[SimpleNamespace(name=name) for name in (FILING_SEARCH, 'read_source_document', 'browse_context')],
                   system_message=None)


def test_search_then_delivery_uses_only_one_bounded_gap_and_preserves_incomplete_filing_scope():
    assert focused_filing_question(QUESTION)
    assert not focused_filing_question('结合 10-K 做收入预测并给出估值')
    initial, context = filing_completion_request(request(), QUESTION)
    assert [t.name for t in initial.tools] == [FILING_SEARCH]
    assert context is None
    searched = receipt()
    draw, context = filing_completion_request(request(searched), QUESTION)
    assert [t.name for t in draw.tools] == [FILING_SEARCH]
    assert list(context[1]) == ['passage-1']
    finish, final_sources = filing_completion_request(request(searched, receipt([], status='error')), QUESTION)
    assert finish.tools == []
    assert final_sources == context
    other = FILING.replace('26000001', '25000001')
    incomplete = request(receipt(filings=(FILING, other)))
    assert filing_completion_request(incomplete, QUESTION) == (incomplete, None)
    assert sources_from_receipts([searched.model_dump(mode='json')]) == {'passage-1': passage()}


@pytest.mark.parametrize('translated', [
    '云毛利率为 66%，因为推理的使用成本。',
    '毛利率金额为 66%。',
    '云毛利率为 66%，量增为主、价升为辅。',
    '云毛利率为 69%。',
    '云毛利率下降 66 个百分点。',
])
def test_rejects_unfounded_localization_but_preserves_the_exact_original(translated):
    payload = {'answers': [{'passage_id': 'passage-1', 'quote': QUOTE, 'answer': translated}]}
    response = ModelResponse(result=[AIMessage(content=json.dumps(payload, ensure_ascii=False))])
    final = verified_filing_answer(response, ((FILING,), {'passage-1': passage()}), QUESTION).result[-1].text
    assert translated not in final
    assert QUOTE in final and FILING in final


def test_preserves_one_requested_translation_and_does_not_accept_invented_quotes():
    translated = '云毛利率降至 66%，受 AI 产品使用量增长影响，效率改善部分抵消。'
    payload = {'answers': [{'passage_id': 'passage-1', 'quote': QUOTE, 'answer': translated},
                           {'passage_id': 'passage-1', 'quote': QUOTE.replace('66%', '69%'), 'answer': '伪造数字'}]}
    response = ModelResponse(result=[AIMessage(content=json.dumps(payload, ensure_ascii=False))])
    final = verified_filing_answer(response, ((FILING,), {'passage-1': passage()}), QUESTION).result[-1].text
    assert translated in final and QUOTE in final
    assert '69%' not in final and '伪造数字' not in final


def test_optional_followup_and_second_attempt_cannot_navigate():
    entered = []
    base = SimpleNamespace(func=lambda req, rt: (entered.append(req.query) or 'success', {}))
    tool = filing_source_tool(base, QUESTION)
    assert set(tool.tool_call_schema.model_json_schema()['properties']) == {'query', 'requested_gap'}
    runtime = SimpleNamespace(state=request(receipt()).state)
    with pytest.raises(ToolException):
        tool.func('recent segment operating income', runtime, '补充利润数据')
    with pytest.raises(ToolException):
        tool.func('Cloud gross margin percentage', runtime, 'Microsoft Cloud 毛利率是多少')
    assert not entered
    view, result = tool.func('report methodology for stated efficiency gains', runtime, '公司将其归因于什么')
    assert view == 'success' and result['requested_gap'] == '公司将其归因于什么'
    runtime.state['messages'].append(receipt([]))
    with pytest.raises(ToolException):
        tool.func('deferred revenue', runtime, '公司将其归因于什么')


def test_native_agent_resolves_filing_then_submits_markdown_without_an_extra_tool():
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from sec_agent.agent_runtime.organization_work_session import OrganizationAnswerTurn

    class ToolCapableFake(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    calls = []

    def return_original(req, runtime):
        calls.append(req.query)
        return json.dumps(receipt().artifact), receipt().artifact

    native = filing_source_tool(SimpleNamespace(func=return_original), QUESTION)
    proposed = {'answers': [{'passage_id': 'passage-1', 'quote': QUOTE, 'answer': '云毛利率降至 66%。'}]}
    model = ToolCapableFake(responses=[
        AIMessage(content='', tool_calls=[{'id': 'initial', 'name': FILING_SEARCH, 'args': {'query': 'cloud margin'}}]),
        AIMessage(content=json.dumps(proposed, ensure_ascii=False)),
    ])
    app = create_agent(model=model, tools=[native], middleware=[OrganizationAnswerTurn(8, QUESTION)])
    result = app.invoke({'messages': [HumanMessage(content=QUESTION)]})
    assert calls == ['cloud margin']
    assert result['messages'][-1].text.startswith('云毛利率降至 66%。')
    assert FILING in result['messages'][-1].text
