import asyncio
from datetime import date
import json
from uuid import uuid4

import httpx
import pytest

from sec_agent.agent_runtime.conversation_web import public_source_recovery, public_web_tool
from sec_agent.research_foundation.company_disclosures import CompanySources, Issuer, main_filing_selector
from sec_agent.research_foundation.contracts import canonical_sha256
from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery, SearchReadOrigin, publisher_html_day
from sec_agent.research_foundation.external_sources import (
    ConversationSourceScope, ExternalCaptureRequest, ExternalSearchRequest, ExternalSourceCapture,
    ExternalSourceDiscovery, ExternalSourceError, FetchedPage, ProviderHit, PublicURLGuard,
    StaticHTTPPageFetcher,
)
from sec_agent.research_foundation.web_source_navigation import WebSourceReader


PRIMARY = 'https://www.sec.gov/Archives/edgar/data/789019/000000000026000001/msft.htm'
ALTERNATE = 'https://www.microsoft.com/investor/reports/ar26/'


def request(query='Microsoft 2026 Form 10-K annual report'):
    body = dict(schema_version='fin_ia_conversation_source_scope_v1_0', case_id=str(uuid4()),
        research_as_of='2026-12-01T00:00:00Z', data_snapshot_id='dated-public-sources-v2',
        method_sha256='a' * 64, selected_branch_ids=['conversation'], execution_attempt_id=str(uuid4()),
        source_policy='public_web_locator_only')
    scope = ConversationSourceScope(**body, run_scope_digest=canonical_sha256(body))
    return ExternalSearchRequest(query=query, branch_id='conversation', run_scope=scope,
                                 purpose='Test verified public original')


class Provider:
    provider_id = 'test_search_provider'

    def __init__(self, events, failure=None):
        self.events = events
        self.failure = failure

    async def search(self, query):
        self.events.append('alternate')
        if self.failure:
            raise ExternalSourceError(self.failure)
        return [ProviderHit(url=ALTERNATE, title='Microsoft 2026 annual report')]


@pytest.mark.parametrize('query, expected', [
    ('Microsoft FY2026 10-K', ('10-K', 2026, None)),
    ('Microsoft 10-Q report end 2026-03-31', ('10-Q', 2026, date(2026, 3, 31))),
    ('Microsoft 2026 Form 10-K/A', ('10-K/A', 2026, None)),
    ('Microsoft 2026 Form 10-K Exhibit 21', None),
    ('Microsoft 2026 Form 10-K official website', None),
    ('Microsoft 2025 and 2026 Form 10-K', None),
    ('Microsoft Form 10-K filed 2026', None),
    ('Microsoft 2026 Form 10-Q', None),
])
def test_exact_scope_selector_keeps_broad_and_attachment_requests_eligible(query, expected):
    assert main_filing_selector(request(query)) == expected


@pytest.mark.parametrize('blocked', [False, True])
def test_verified_main_filing_avoids_extra_discovery_and_keeps_fallback(blocked):
    events = []
    issuer = Issuer('MSFT', {'cik': '789019', 'filings': {'recent': {
        'form': ['10-K', '10-K/A', '10-K'],
        'filingDate': ['2026-07-29', '2026-08-08', '2026-09-08'],
        'reportDate': ['2026-06-30', '2026-06-30', '2025-06-30'],
        'accessionNumber': ['0000000000-26-000001', '0000000000-26-000002', '0000000000-26-000003'],
        'primaryDocument': ['msft.htm', 'amended.htm', 'previous.htm'],
    }}}, [] if blocked else ['https://www.microsoft.com/'], '', None)

    class Companies:
        async def lookup(self, query):
            return issuer

        async def get(self, url):
            pytest.fail('Main statement request must not open the attachment index')

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            events.append(url)
            return FetchedPage(final_url=url, extracted_text='Official filed financial report', status_code=200)

    class Search(Provider):
        async def search(self, query):
            hits = await super().search(query)
            return [ProviderHit(url=PRIMARY + '?.com=', title='Microsoft 2026 10-K'), *hits]

    guard = PublicURLGuard(resolver=lambda host: ['198.18.0.2'] if blocked else ['8.8.8.8'])
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Search(events)), None,
        origin_fetcher=Origin(), companies=Companies(), guard=guard)
    # The date was already checked on this official alternate in the fixture.
    discovery.verified[ALTERNATE] = date(2026, 7, 29)
    result = asyncio.run(discovery.search(request()))
    assert result.status == 'ok'
    if blocked:
        assert events == ['alternate']
        assert result.candidates[0].canonical_url == ALTERNATE
        [blocked_original] = result.attempted_providers[0].unresolved_originals
        assert blocked_original['reason'] == 'capture_resolved_address_forbidden'
        assert result.attempted_providers[-1].date_filter_counts['capture_resolved_address_forbidden'] == 1
    else:
        assert events == [PRIMARY]
        assert result.candidates[0].canonical_url == PRIMARY
        assert result.candidates[0].published_at == '2026-07-29'


def test_unconfirmed_dispatch_stops_before_more_providers():
    events = []
    primary = Provider(events, 'deepseek_web_response_unconfirmed')
    fallback = Provider(events)
    provider = DatedWebDiscovery(ExternalSourceDiscovery(primary=primary), None,
                                 fallback_discovery=ExternalSourceDiscovery(primary=fallback))
    receipt = asyncio.run(provider.search(request('test topic discovery')))
    assert events == ['alternate']
    assert receipt.attempted_providers[0].failure_code == 'deepseek_web_response_unconfirmed'


def test_exact_lookup_defers_website_inference_until_other_queries_need_it():
    observed = []

    class Companies(CompanySources):
        async def get(self, url, timeout=10):
            observed.append(url)
            if url.endswith('company_tickers.json'):
                return json.dumps({'0':{'ticker':'MSFT','title':'Microsoft Corporation','cik_str':789019}}).encode()
            if url.endswith('CIK0000789019.json'):
                return json.dumps({'cik':'789019','filings':{'recent':{'form':['10-K'],
                    'filingDate':['2026-07-29'],'accessionNumber':['0000000000-26-000001'],
                    'primaryDocument':['msft.htm']}}}).encode()
            return b'<p>Our website is at https://www.microsoft.com/.</p>'

    async def exercise():
        companies = Companies(None, None)
        assert (await companies.lookup(request())).ticker == 'MSFT'
        exact = list(observed)
        assert len(exact) == 2 and all(url.endswith('.json') for url in exact)
        assert (await companies.lookup(request('Microsoft official website'))).ticker == 'MSFT'
        assert observed == [*exact, PRIMARY]

    asyncio.run(exercise())


@pytest.mark.parametrize('failure, count, recovery', [
    ('connection', 2, True), ('tls', 1, False), ('429', 1, False),
])
def test_static_retries_one_transport_interruption_under_same_get(failure, count, recovery):
    observed = []

    def respond(request):
        observed.append((request.method, str(request.url)))
        if len(observed) == 1:
            if failure == 'connection':
                raise httpx.ConnectError('connection reset', request=request)
            if failure == 'tls':
                raise httpx.ConnectError('certificate verify failed', request=request)
            return httpx.Response(429)
        return httpx.Response(200, text='<p>Public financial original</p>')

    transport = httpx.MockTransport(respond)
    fetcher = StaticHTTPPageFetcher(guard=PublicURLGuard(resolver=lambda _: ['8.8.8.8']),
                                    session_factory=lambda: httpx.AsyncClient(transport=transport))
    if recovery:
        page = asyncio.run(fetcher.fetch(ALTERNATE, timeout_seconds=2))
        assert page.origin_failure_code.endswith('single_retry_succeeded')
    else:
        with pytest.raises(ExternalSourceError):
            asyncio.run(fetcher.fetch(ALTERNATE, timeout_seconds=2))
    assert observed == [('GET', ALTERNATE)] * count


def test_origin_rate_limit_does_not_reopen_same_url_through_hosted_capture():
    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            raise ExternalSourceError('capture_http_status_429')

    class Hosted:
        async def fetch(self, url, *, timeout_seconds):
            pytest.fail('A 429 must stop same-source capture fallbacks')

    query = request()
    discovery = asyncio.run(ExternalSourceDiscovery(primary=Provider([])).search(query))
    capture = ExternalSourceCapture(guard=PublicURLGuard(resolver=lambda _: ['8.8.8.8']),
                                    static_fetcher=Origin(), hosted_fetcher=Hosted())
    result = asyncio.run(capture.capture(ExternalCaptureRequest(discovery_receipt=discovery,
        candidate_id=discovery.candidates[0].candidate_id, branch_id=query.branch_id, run_scope=query.run_scope)))
    assert [a.failure_code for a in result.attempts] == ['capture_http_status_429']


def test_dated_search_does_not_revisit_same_rate_limited_original_on_fallback():
    fetched = []

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            fetched.append(url)
            raise ExternalSourceError('capture_http_status_429')

    class Hosted:
        async def fetch(self, *args, **kwargs):
            pytest.fail('Rate-limited original must not be fetched through another mode')

    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Provider([])), Hosted(),
        origin_fetcher=Origin(), fallback_discovery=ExternalSourceDiscovery(primary=Provider([])))
    result = asyncio.run(discovery.search(request('Microsoft tax statements')))
    assert fetched == [ALTERNATE]
    assert not result.candidates
    assert [row.date_filter_counts for row in result.attempted_providers] == [{'origin_429': 1}] * 2


def test_public_recovery_keeps_scope_and_returns_a_concrete_alternate_call():
    failure = {'execution_receipt': {'attempts': [{'failure_code': 'searxng_not_configured'}]}, 'items': []}
    parameters = {'operation': 'search', 'query': 'site:microsoft.com report', 'search_backend': 'bing',
                  'search_language': 'en-US', 'start_published_date': '2025-06-30'}
    recovery = public_source_recovery(failure, parameters)
    assert recovery['next_call'] == {'tool': 'read_public_source', 'arguments': {
        k: v for k, v in parameters.items() if k != 'search_backend'}}
    assert public_source_recovery({**failure, 'items': [{'passage': 'already read'}]}, parameters) is None


@pytest.mark.parametrize('http_status', [401, 402])
def test_auth_restricted_original_preserves_locator_without_hosted_body(http_status):
    fetched = []

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            fetched.append(url)
            raise ExternalSourceError(f'capture_http_status_{http_status}')

    class Hosted:
        async def fetch(self, *args, **kwargs):
            pytest.fail('Access-restricted body must not be fetched through a hosted reader')

    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Provider([])), Hosted(),
        origin_fetcher=Origin(), fallback_discovery=ExternalSourceDiscovery(primary=Provider([])))
    result = asyncio.run(discovery.search(request('Microsoft tax statements')))
    assert fetched == [ALTERNATE]
    assert not result.candidates
    for attempt in result.attempted_providers:
        row, = attempt.model_dump()['unresolved_originals']
        assert row['url'] == ALTERNATE and row['reason'] == f'origin_{http_status}'
        assert row['content_withheld'] is True and row['writer_citable'] is False


def test_external_search_compacts_dispatch_and_records_candidate_stages():
    class Search:
        provider_id = 'exa_hosted_mcp_web_search'

        async def search(self, projected):
            assert projected.query == 'site:microsoft.com Microsoft FY2026 "annual report"'
            return [ProviderHit(url=ALTERNATE, title='Microsoft FY2026 annual report'),
                    ProviderHit(url=ALTERNATE, title='Same source')]

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            html = '<html><head><meta property="article:published_time" content="2026-07-29"></head><body>Report</body></html>'
            return FetchedPage(final_url=url, html=html, status_code=200)

    query = request('Please find site:microsoft.com Microsoft FY2026 "annual report". When was this version published?')
    reader = DatedWebDiscovery(ExternalSourceDiscovery(primary=Search()), None, origin_fetcher=Origin())
    result = asyncio.run(reader.search(query))
    [attempt] = result.attempted_providers
    assert attempt.query_form == 'compact' and attempt.accepted_hits == 1
    assert attempt.timing_ms.keys() == {'engine','candidate_filter','verification_wall'}
    [sample] = attempt.candidate_timings
    assert set(sample) == {'rank','verification','origin_fetch','date_parse','url','disposition'}
    assert sample['url'] == ALTERNATE and sample['disposition'] == 'admitted'
    assert result.candidates[0].query_digest == result.query_digest


def test_exact_origin_download_shared_by_concurrent_reads():
    calls = []

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            calls.append(url)
            await asyncio.sleep(0)
            return FetchedPage(final_url=url, html='<p>same original</p>', status_code=200)

    async def exercise():
        cache = SearchReadOrigin(Origin())
        results = await asyncio.gather(cache.fetch(ALTERNATE,timeout_seconds=4),
                                       cache.fetch(ALTERNATE,timeout_seconds=4))
        assert await cache.fetch(ALTERNATE,timeout_seconds=8) is results[0] is results[1]

    asyncio.run(exercise())
    assert calls == [ALTERNATE]


def test_model_navigation_deduplicates_only_identical_links_preserving_artifact():
    from sec_agent.agent_runtime.conversation_web import _navigation_once
    link = {'url':ALTERNATE, 'writer_citable':False}
    other = dict(link, publication_date_inherited=False)
    rows = [{'url':'first','observed_navigation':[link]},
            {'url':'second','observed_navigation':[other,dict(link)]}]
    result = _navigation_once(rows)
    assert result[1]['observed_navigation'] == [other]
    assert result[1]['also_observed_navigation'] == [{'from_url':'first','zero_based_indices':[0]}]
    assert rows[1]['observed_navigation'] == [other, link]


def test_updated_story_search_uses_first_day_but_retains_version_cutoff():
    class Origin:
        modified = '2026-01-04'
        async def fetch(self, url, *, timeout_seconds):
            html = (f'<html><head><meta property="og:url" content="{url}">'
                    '<meta property="article:published_time" content="2026-01-02">'
                    f'<meta property="article:modified_time" content="{self.modified}">'
                    '</head><body>Story</body></html>')
            return FetchedPage(final_url=url, html=html, status_code=200)
    def find(day):
        query = request("Company outlook").model_copy(update={
            "start_published_date":day, "end_published_date":day})
        reader = DatedWebDiscovery(ExternalSourceDiscovery(primary=Provider([])), None, origin_fetcher=Origin())
        return asyncio.run(reader.search(query)).candidates
    hit, = find(date(2026,1,2))
    assert hit.publisher_first_day == date(2026,1,2) and hit.published_at == '2026-01-04'
    assert not find(date(2026,1,4))
    Origin.modified = '2026-12-02'
    assert not find(date(2026,1,2))


def test_metadata_versions_distinguish_published_modified_and_conflict():
    published = '<meta property="article:published_time" content="2026-01-02">'
    updated = '<meta property="article:modified_time" content="2026-01-04">'
    twice = '<meta property="article:published_time" content="2026-01-03">'
    def page(fields):
        return f'<html><head><meta property="og:url" content="{ALTERNATE}">{fields}</head><body>Document</body></html>'
    roles = {}
    assert publisher_html_day(page(published+updated),url=ALTERNATE,roles=roles) == date(2026,1,4)
    assert roles == {'published':date(2026,1,2),'modified':date(2026,1,4)}
    with pytest.raises(ExternalSourceError,match='publisher_date_conflict'):
        publisher_html_day(page(published+updated+twice),url=ALTERNATE)


def test_blocked_read_becomes_one_source_failure_and_keeps_discovered_locator(tmp_path):
    class Capture:
        async def capture(self, request):
            raise ExternalSourceError('capture_resolved_address_forbidden')

    async def exercise():
        reader = WebSourceReader(discovery=ExternalSourceDiscovery(primary=Provider([])), capture=Capture())
        public = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest='a' * 64,
                                 cache_root=tmp_path, reader=reader).tool
        first, _ = await public.coroutine(operation='search', query='Microsoft annual report')
        [item] = json.loads(first)['items']
        response, artifact = await public.coroutine(operation='read', document_id=item['document_id'])
        visible = json.loads(response)
        assert visible['public_source_recovery']['status'] == 'host_network_repair'
        assert 'next_call' not in visible['public_source_recovery']
        assert visible['execution_receipt']['document_id'] == item['document_id']
        assert visible['execution_receipt']['status'] == 'tool_failure'
        assert 'execution_stop' not in artifact
        assert artifact['web_navigation_receipts'][0]['candidates'][0]['canonical_url'] == ALTERNATE

    asyncio.run(exercise())


@pytest.mark.parametrize('address,outcome', [('23.217.64.78', None), ('198.18.0.130', 'capture_resolved_address_forbidden'),
                                             ('127.0.0.1', 'capture_resolved_address_forbidden')])
def test_configured_public_dns_checks_both_families_and_keeps_address_guard(monkeypatch, address, outcome):
    from sec_agent.research_foundation import public_network

    requested = []
    proxy = 'http://host.docker.internal:6696'
    monkeypatch.setenv('FIN_PUBLIC_DNS_MODE', 'google_doh')
    monkeypatch.setenv('FIN_PUBLIC_HTTPS_PROXY', proxy)
    monkeypatch.setattr(public_network, '_dns_cache', public_network.OrderedDict())
    client = httpx.Client

    def answer(request):
        assert request.url.host == 'dns.google'
        name, kind = request.url.params['name'], int(request.url.params['type'])
        requested.append((name, kind))
        records = [{'name':name+'.', 'type':kind, 'data':address, 'TTL':60}] if kind == 1 else []
        return httpx.Response(200, json={'Status':0,'TC':False,'Answer':records,
                                        'Question':[{'name':name+'.','type':kind}]})

    def client_factory(**kwargs):
        assert kwargs.pop('proxy') == proxy
        assert kwargs['trust_env'] is False and kwargs['follow_redirects'] is False
        return client(transport=httpx.MockTransport(answer), **kwargs)

    monkeypatch.setattr(httpx, 'Client', client_factory)
    guard = PublicURLGuard()
    if outcome:
        with pytest.raises(ExternalSourceError, match=outcome):
            guard.validate(ALTERNATE)
    else:
        assert guard.validate(ALTERNATE) == guard.validate(ALTERNATE)
        with pytest.raises(ExternalSourceError, match='capture_resolved_address_forbidden'):
            guard.validate('https://127.0.0.1/')
    assert requested == [('www.microsoft.com', 1), ('www.microsoft.com', 28)]


def test_public_dns_mode_requires_explicit_proxy_and_never_falls_back(monkeypatch):
    from sec_agent.research_foundation.public_network import public_dns_proxy

    monkeypatch.setenv('FIN_PUBLIC_DNS_MODE', 'google_doh')
    monkeypatch.delenv('FIN_PUBLIC_HTTPS_PROXY', raising=False)
    with pytest.raises(ValueError, match='public_dns_mode_requires_configured_proxy'):
        public_dns_proxy()


def test_question_annotations_do_not_block_public_lookup_or_grant_coverage(tmp_path):
    from types import SimpleNamespace
    from langchain_core.messages import HumanMessage
    from sec_agent.research_foundation.source_document_navigation import SourceDocumentResult

    calls = []
    async def read(*, request, branch_id, run_scope):
        calls.append((request.query, run_scope.research_as_of.date().isoformat()))
        return SourceDocumentResult(operation="search", items=(), next_offset=None, total_matches=0,
            notice="No original.", source_snapshot_sha256="a" * 64)

    async def exercise():
        tool = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest="a" * 64,
                               cache_root=tmp_path, reader=read, research_as_of="2025-03-28")
        rt = SimpleNamespace(state={"messages": [HumanMessage(content="Earlier wording"),
                              HumanMessage(content="How has cash changed?")]})
        for label in ("Paraphrase", "Earlier wording", None, "cash changed"):
            visible, artifact = await tool.tool.coroutine(operation="search", query="public filings",
                                                        runtime=rt, evidence_need=label)
            if label == "cash changed":
                assert artifact["evidence_need"] == label
                assert artifact["evidence_progress"][0]["need"] == label
            else:
                assert "evidence_need" not in artifact and "evidence_progress" not in artifact
                assert ("question_binding" in artifact) == bool(label)
                if label:
                    assert label not in visible
        assert calls == [("public filings", "2025-03-28")] * 4
    asyncio.run(exercise())


def test_public_wire_route_uses_standard_http_client_without_scope_leak():
    import httpx

    recorded = []
    def respond(request):
        recorded.append((request.url.host, request.headers['User-Agent'], request.headers['Accept']))
        if request.url.host == 'www.theweek.in':
            return httpx.Response(302, headers={'Location': 'https://example.com/other.html'})
        return httpx.Response(200, text='<html><head><title>Example</title></head><body>public</body></html>')

    fetcher = StaticHTTPPageFetcher(guard=PublicURLGuard(resolver=lambda _: ['8.8.8.8']),
        session_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    page = asyncio.run(fetcher.fetch('https://www.theweek.in/searchresults.html?q=ports', timeout_seconds=2))
    assert page.final_url == 'https://example.com/other.html'
    assert recorded[0][1].startswith('python-httpx/') and recorded[0][2] == 'text/html,application/xhtml+xml'
    assert recorded[1][1] == 'FinSight/0.1 (public-source-reader)' and 'application/pdf' in recorded[1][2]
