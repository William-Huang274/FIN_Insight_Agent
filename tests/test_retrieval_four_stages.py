import asyncio
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from sec_agent.agent_runtime.conversation_web import public_source_recovery
from sec_agent.agent_runtime.organization_work_session import (
    _source_filter, organization_source_actions, prior_filing_reference,
)
from sec_agent.agent_runtime.source_evidence_progress import evidence_progress, source_need_status
from sec_agent.research_foundation.external_sources import (
    ExternalSourceDiscovery, ExternalSourceError, ProviderHit, PublicURLGuard, StaticHTTPPageFetcher,
)
from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery, PublicLocator
from sec_agent.research_foundation.source_verification_cache import SourceVerificationCache
from test_public_source_recovery import Provider, request


@pytest.mark.parametrize(('headers','expected'), [
    ({'x-datadome':'challenge'}, 'capture_browser_verification_required'),
    ({'www-authenticate':'Basic'}, 'capture_http_status_401'),
])
def test_error_diagnostics_leave_login_and_browser_protection_distinct(headers, expected, monkeypatch):
    calls = []
    url = 'https://publisher.example/report'
    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])
    def response(req):
        calls.append(str(req.url))
        html = '<script src="https://ct.captcha-delivery.com/c.js"></script><p>Please enable JS</p>'
        return httpx.Response(401, text=html, headers={'content-type':'text/html',**headers})
    fetcher = StaticHTTPPageFetcher(guard=guard, session_factory=lambda:
        httpx.AsyncClient(transport=httpx.MockTransport(response)))
    with pytest.raises(ExternalSourceError, match=expected):
        asyncio.run(fetcher.fetch(url, timeout_seconds=3))
    assert calls == [url]
    if 'x-datadome' not in headers:
        return

    class Unused:
        async def fetch(self, *args, **kwargs):
            pytest.fail('Publisher verification must stop fallback fetches for the same address')

    async def locate(self, request):
        return (ProviderHit(url=url, title='Example report'),)

    monkeypatch.setattr(PublicLocator, 'search', locate)
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Provider([])), Unused(),
                                   origin_fetcher=fetcher, guard=guard)
    result = asyncio.run(discovery.search(request(url)))
    assert not result.candidates
    data = {'execution_receipt':{'status':'zero_results',
             'attempts':[r.model_dump() for r in result.attempted_providers]}}
    recovery = public_source_recovery(data, {'operation':'search','query':url})
    assert recovery['status']=='publisher_browser_verification_required' and 'next_call' not in recovery
    assert calls == [url, url]


def test_scope_reuses_a_previously_opened_filing_and_keeps_exact_fields():
    period = date(2026, 3, 31)
    assert _source_filter('CIK: 0000000078', period, '10-Q/A') == {
        'issuer_id':'0000000078', 'period_end':period, 'form':'10-Q/A'}
    assert _source_filter('COMPANY::example', None, None) == {'issuer_id':'COMPANY::example'}
    source = {'result_state':'source_bound_passage','document_id':'Q2','writer_citable':True}
    history = [HumanMessage('查上一份财报'), ToolMessage(content='', tool_call_id='read',
        artifact={'source_snapshot_sha256':'release-A','items':[source]}),
        HumanMessage('这份季报里的下一财季指引是多少？')]
    assert prior_filing_reference(history[-1].content, history, 'release-A') == 'Q2'
    assert prior_filing_reference(history[-1].content, history, 'release-B') is None
    assert prior_filing_reference('下一财季指引是多少？', history, 'release-A') is None
    assert prior_filing_reference('这份季报里的下一财季指引是多少？', [
        *history[:-1], ToolMessage(content='', tool_call_id='another',
        artifact={'source_snapshot_sha256':'release-A','items':[{**source,'document_id':'Q3'}]}),
        history[-1]], 'release-A') is None

    class Navigation:
        execution_scope = {'manifest_digest':'sha256:release-A'}
        def navigate(self, *args, **kwargs):
            pytest.fail('An unanchored relative quarter must not trigger a broad query')

    _, search, _ = organization_source_actions(Navigation(), lambda:None)
    runtime = SimpleNamespace(state={'messages':[HumanMessage('美光下一财季的毛利率指引是多少？')]},
                              tool_call_id='q')
    _, response = search.func(query='gross margin guidance', runtime=runtime)
    assert response['scope_resolution']['status']=='fiscal_anchor_required'


def test_compound_progress_keeps_success_and_exposes_missing_and_locator_only():
    read = {'need':'经营结果',**source_need_status({'items':[
        {'writer_citable':True,'passage_id':'PASSAGE::1','passage':'Operating results.'}]})}
    missing = {'need':'更正附件',**source_need_status({'items':[]})}
    link = {'need':'立法日期',**source_need_status({'unresolved_originals':[{'url':'https://example.org/act'}]})}
    assert read['status']=='original_read' and link['status']=='locator_only'
    history = [HumanMessage('经营结果、更正附件和立法日期'),
        ToolMessage(content='',tool_call_id='read',artifact={'evidence_progress':[read]})]
    assert evidence_progress(history, [missing,link,{**missing,'need':'经营结果'}]) == [missing,link,read]
    assert evidence_progress([*history,HumanMessage('只看更正附件')],[missing]) == [missing]


def test_grouped_proof_reads_keep_order_misses_round_trip_and_corruption(tmp_path):
    import sqlite3
    cache = SourceVerificationCache(tmp_path)
    entries = [(f'k{i}',{'position':i}) for i in range(70)]
    cache.put_many(entries)
    keys = ['k67',None,'missing',*reversed([k for k,_ in entries]),'k67']
    expected = [(k,dict(entries).get(k)) for k in keys]
    assert list(cache.iter_get(keys)) == expected
    with sqlite3.connect(cache.path) as db:
        db.execute('UPDATE receipts SET digest=? WHERE key=?',('corrupted','k67'))
    with pytest.raises(ValueError,match='organization_source_receipt_corrupt'):
        list(cache.iter_get(keys))
