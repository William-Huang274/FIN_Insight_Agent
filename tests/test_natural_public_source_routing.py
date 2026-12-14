import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from connectors.sec_edgar_connector import SecEdgarConnector, SecEdgarConnectorError
from sec_agent.research_foundation.company_disclosures import FilingSearch, WebsiteSearch, issuer_matches
from sec_agent.research_foundation.external_sources import ExternalSourceDiscovery, FetchedPage, ProviderHit
from sec_agent.research_foundation.official_publication_dates import verified_government_attachment
from sec_agent.research_foundation.official_reference_lookup import official_scope
from sec_agent.research_foundation.public_news_copies import ap_archive_query
from sec_agent.research_foundation.publisher_catalogs import CatalogSearch, PublisherCatalog
from sec_agent.research_foundation.sec_concept_observations import sec_concept_query, select_sec_observations
from test_public_source_recovery import request


def test_named_regulator_requires_material_and_keeps_explicit_venue():
    assert official_scope('Example Ltd 2025 annual report filed with SEDAR+') == ('sedarplus.ca',)
    assert official_scope('比较两季度巨潮资讯的年度报告') == ('cninfo.com.cn',)
    assert not official_scope('Compare annual filings in SEDAR+ and FCA NSM')
    assert not official_scope('What is the National Storage Mechanism?')


def test_explicit_venue_rejected_links_survive_in_trace():
    class Engine:
        provider_id = 'test_public_search'

        async def search(self, query):
            return [
                ProviderHit(url='http://www.afm.nl/example', title='Insecure example'),
                ProviderHit(url='https://www.sec.gov/example', title='Other regulator'),
                ProviderHit(url='https://www.afm.nl/report', title='Annual report'),
            ]

    scoped = request('example report').model_copy(update={'include_domains':('afm.nl',)})
    result = asyncio.run(ExternalSourceDiscovery(primary=WebsiteSearch(Engine(), ('afm.nl',), official=True)).search(scoped))
    assert [c.canonical_url for c in result.candidates] == ['https://www.afm.nl/report']
    [attempt] = result.attempted_providers
    assert attempt.returned_hits == 3 and attempt.accepted_hits == 1
    assert [entry['disposition'] for entry in attempt.candidate_trace] == [
        'invalid_public_url', 'outside_requested_domains', 'queued_for_verification',
    ]


def test_form_label_does_not_bind_ticker_and_holdings_precede_cover():
    ticker = {'title':'PORT', 'ticker':'PORT', 'cik_str':123}
    assert not issuer_matches([ticker], 'Find N-PORT filing for Example Index Fund')
    assert issuer_matches([ticker], 'Find ticker PORT filing')

    accession = '0000000123-25-000002'
    filed = date(2025,2,14)
    issuer = SimpleNamespace(ticker='ACME',error=None,data={'cik':'123'},history_failures=[],
        filings=lambda _: [('13F-HR',filed,date(2024,12,31),accession,'cover.xml')])

    class Sources:
        async def get(self, url):
            assert url.endswith(accession+'-index.htm')
            return (
                "<table class='tableFile'>"
                "<tr><td>1</td><td>Cover</td><td><a href='cover.xml'>Cover</a></td><td>13F-HR</td></tr>"
                "<tr><td>2</td><td>Holdings</td><td><a href='holdings.xml'>XML</a></td>"
                "<td>INFORMATION TABLE</td></tr></table>"
            )

    search = FilingSearch(issuer,Sources())
    table, cover = asyncio.run(search.search(request('ACME Form 13F-HR holdings information table')))
    assert table.url.endswith('/holdings.xml') and cover.url.endswith('/cover.xml')
    assert search.dates[table.url] == filed


def test_government_attachment_needs_exact_reference_and_publication_role():
    parent = 'https://agency.gov.cn/releases/2345.html'
    pdf = 'https://agency.gov.cn/releases/2345/report.pdf'
    text = ('<html><head><title>Annual Report</title></head><body><h1>Annual Report</h1>'
            '<p>发布日期：2025-02-12</p><a href="2345/report.pdf">Attachment</a></body></html>')
    assert verified_government_attachment(parent,text,pdf) == (date(2025,2,12),'Annual Report')
    assert verified_government_attachment(parent,text,pdf.replace('report','unrelated')) is None
    assert verified_government_attachment(parent,text.replace('发布日期','报告日'),pdf) is None


@pytest.mark.parametrize('agency',['国家发展改革委','国家发展和改革委员会','国家发改委'])
def test_order_catalog_matching_with_public_links(agency):
    req = request(f'{agency} 2025年 第42号令')
    catalog = PublisherCatalog.match(req)
    assert catalog.provider_id == 'ndrc_order_catalog'

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            text = (
                '<a href="202601/t20260101_9999.html">2026年第42号令</a>'
                '<a href="202511/t20251101_4321.html">《适用办法》2025年第42号令</a>'
                '<a href="https://unrelated.example/notice">2025年第42号令</a>'
            )
            return FetchedPage(final_url=url,html=text,status_code=200)

    [hit] = asyncio.run(CatalogSearch(catalog,Origin()).search(req))
    assert hit.url.endswith('t20251101_4321.html')


def test_ap_punctuation_and_source_instruction_do_not_hide_wire_catalog():
    original = 'What did AP report on May 8, 2026 about banking and bonds after the agency warning?'
    rephrased = 'Find AP May 8 2026 report on the agency warning, banking and bonds; original or credited copy.'
    old, new = ap_archive_query(original), ap_archive_query(rephrased)
    assert old and new and old[0] == new[0]
    assert old[2] == new[2] == {'banking','bonds'}
    assert 'warning' in new[3]
    assert ap_archive_query('Compare Reuters and AP May 8 2026 about banking and bonds') is None


def test_exact_sec_data_contract_keeps_source_identity_dates_and_revisions(monkeypatch):
    tag = 'RevenueFromContractWithCustomerExcludingAssessedTax'
    assert sec_concept_query(f'SEC Companyfacts CIK 123 {tag} June 30 2024') == (123,tag,date(2024,6,30))
    assert sec_concept_query('SEC company facts CIK 123 June 30 2024') is None
    example = {'end':'2024-06-30','filed':'2024-10-01','accn':'0000000123-24-000002','val':3}
    payload = {'cik':123,'tag':tag,'taxonomy':'us-gaap','units':{'USD':[example,dict(example,filed='2027-01-01')]}}
    assert select_sec_observations(payload,123,tag,date(2024,6,30),date(2025,1,1)) == [dict(example,unit='USD')]

    sec = SecEdgarConnector(user_agent='FinSight test test@example.com',rate_limit=0)
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self,*args): return None
        def iter_content(self, _): yield b'{}'
    calls=[]
    def get(url, **kwargs):
        calls.append((url,kwargs))
        return Response()
    monkeypatch.setattr(sec.session, 'get', get)
    url = f'https://data.sec.gov/api/xbrl/companyconcept/CIK0000000123/us-gaap/{tag}.json'
    assert sec.read_public_resource(url,timeout=1) == b'{}'
    for other in (url+'?x=1',url.replace('data.sec.gov','example.com'),url.replace('https:','http:')):
        with pytest.raises(SecEdgarConnectorError) as exc:
            sec.read_public_resource(other,timeout=1)
        assert exc.value.reason_code == 'sec_url_outside_contract'
    assert len(calls)==1 and calls[0][1]['allow_redirects'] is False



def test_brave_confirmation_reads_only_verified_public_link():
    import httpx

    from sec_agent.research_foundation.external_sources import resolve_brave_confirmation

    relative = '/go/v1/' + 'a' * 40
    target = 'https://agency.gov/report'
    html = (
        '<title>Check this link - Brave Search</title>'
        f'<a href="{target}">{target}</a>'
        f'<a href="{target}">Continue to this site</a>'
    )

    async def resolve():
        seen = []

        def respond(req):
            seen.append(str(req.url))
            body, status = responses.pop(0)
            return httpx.Response(status, content=body.encode(), headers={'location': target})

        unrelated = html.replace(f'<a href="{target}">Continue', '<a href="https://example.com/other">Continue')
        responses = [(html, 200), (unrelated, 200), (html, 302),
                     (html + 'a' * 128_000, 200)]
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=False) as client:
            assert await resolve_brave_confirmation(relative, client) == target
            for _ in range(3):
                assert await resolve_brave_confirmation(relative, client) is None
            assert await resolve_brave_confirmation('/other/path', client) is None
        assert seen == ['https://search.brave.com' + relative] * 4

    asyncio.run(resolve())


def test_exa_anonymous_retry_after_applies_across_searches(monkeypatch):
    from contextlib import asynccontextmanager

    import httpx

    from sec_agent.research_foundation import external_sources as sources

    attempted = []
    monkeypatch.setattr(sources, '_anonymous_exa_retry_at', 0.0)
    monkeypatch.setattr(sources.time, 'monotonic', lambda: 10.0)

    class Client:
        async def call_tool(self, _name, _arguments):
            response = httpx.Response(429, headers={'Retry-After': '64186'})
            raise httpx.HTTPStatusError('limited', request=httpx.Request('POST', 'https://mcp.exa.ai/mcp'),
                                       response=response)

    @asynccontextmanager
    async def open_client():
        attempted.append(True)
        yield Client()

    with pytest.raises(sources.ExternalSourceError, match='exa_mcp_rate_limited'):
        asyncio.run(sources._exa_call(open_client, 'web_search_exa', {}, None, anonymous_endpoint=True))
    assert sources._anonymous_exa_retry_at == 64196
    with pytest.raises(sources.ExternalSourceError, match='exa_skipped_during_provider_cooldown'):
        asyncio.run(sources._exa_call(open_client, 'web_search_exa', {}, None, anonymous_endpoint=True))
    assert attempted == [True]


def test_national_bulletin_catalog_binds_report_year():
    req = request('国家统计局 2023年国民经济和社会发展统计公报 2024年2月29日')
    catalog = PublisherCatalog.match(req)
    assert catalog.year == 2023
    assert official_scope(req.query) == ('stats.gov.cn',)
    elsewhere = req.model_copy(update={'include_domains': ('example.org',)})
    assert PublisherCatalog.match(elsewhere) is None

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            assert url == 'https://www.stats.gov.cn/sj/tjgb/ndtjgb/qgndtjgb/'
            html = '''
                <a href="/sj/zxfb/202402/t20240229_12.html">2023年</a>
                <a href="/sj/zxfb/202502/t20250228_34.html">2024年</a>
                <a href="https://elsewhere.example/sj/zxfb/202403/t20240301_56.html">2023年</a>
            '''
            return FetchedPage(final_url=url, html=html, status_code=200)

    [hit] = asyncio.run(CatalogSearch(catalog, Origin()).search(req))
    assert hit.url == 'https://www.stats.gov.cn/sj/zxfb/202402/t20240229_12.html'
    assert '2023年' in hit.title


def test_han_overlap_keeps_lexical_candidates_without_bypassing_exact_model_versions():
    from sec_agent.research_foundation.search_result_quality import has_query_overlap

    query = '找广州市越秀区人民政府的2025年工作年度报告，需要官方原文'
    assert has_query_overlap(query, '越秀区人民政府门户网站 - 2025年工作年度报告全文', '',
                             'https://example.gov.cn/3456.html')
    assert not has_query_overlap(query, '2025 年某地机构设置', '', 'https://example.gov.cn/3457.html')
    assert not has_query_overlap('Example-3-8B 2025 中文模型说明', 'Example-3-4B 中文模型说明', '',
                                 'https://huggingface.co/example/Example-3-4B')



def test_searx_auto_uses_configured_general_engines_and_preserves_original_query(monkeypatch):
    from types import SimpleNamespace

    import httpx

    from sec_agent.research_foundation.external_sources import _engine_http
    from sec_agent.research_foundation.regional_search import SearxNGProvider

    monkeypatch.setenv('FIN_SEARXNG_AUTO_ENGINES', ' yahoo,yandex,yahoo,naver ')
    monkeypatch.setenv('FIN_SEARCH_DISABLED_BACKENDS', ' yandex ')
    query = '找原始2024年年报'
    calls = []

    def answer(req):
        calls.append((req.url.params['q'], req.url.params['engines']))
        return httpx.Response(200,json={'results':[
            {'url':'https://publisher.example/document','title':'Annual report',
             'engines':['yahoo','unrequested']},
            {'url':'https://example.org/wrong','title':'Another page','engines':['yandex']},
        ],'unresponsive_engines':[['naver','unavailable']]})

    async def search(backend):
        telemetry = {}
        token = _engine_http.set(telemetry)
        try:
            provider = SearxNGProvider('http://searx.local',transport=httpx.MockTransport(answer))
            request = SimpleNamespace(query=query, search_backend=backend, max_results=5)
            return await provider.search(request), telemetry
        finally:
            _engine_http.reset(token)

    hits, telemetry = asyncio.run(search('auto'))
    assert [hit.url for hit in hits] == ['https://publisher.example/document']
    assert telemetry == {'searxng:naver':'unavailable', 'searxng:yahoo':'result_received'}
    from sec_agent.research_foundation.external_sources import ExternalSourceError
    with pytest.raises(ExternalSourceError, match='searxng_engines_unavailable'):
        asyncio.run(search('bing'))
    assert calls == [(query,'yahoo,naver'),(query,'bing')]


def test_searx_auto_rejects_non_web_engine_before_transport(monkeypatch):
    from sec_agent.research_foundation.external_sources import ExternalSourceError
    from sec_agent.research_foundation.regional_search import SearxNGProvider

    monkeypatch.setenv('FIN_SEARXNG_AUTO_ENGINES', 'github')
    with pytest.raises(ExternalSourceError, match='searxng_auto_engines_invalid'):
        asyncio.run(SearxNGProvider('http://searx.local').search(request()))



def test_searx_official_scope_filters_before_limit_without_rewriting_query(monkeypatch):
    import httpx

    from sec_agent.research_foundation.regional_search import SearxNGProvider

    monkeypatch.setenv('FIN_SEARXNG_AUTO_ENGINES','yahoo')
    req = request('找台灣公開資訊觀測站的年度報告').model_copy(update={'max_results':1})

    def answer(wire):
        assert wire.url.params['q'] == req.query
        assert wire.url.params['language'] == 'zh-TW'
        return httpx.Response(200, json={'results':[
            {'url':'https://wrong.example/report','title':'Annual report','engines':['yahoo']},
            {'url':'https://mops.twse.com.tw/original','title':'年度報告','engines':['yahoo']},
        ]})

    provider = SearxNGProvider('http://searx.local', transport=httpx.MockTransport(answer))
    search = WebsiteSearch(provider, ('mops.twse.com.tw',), official=True)
    [hit] = asyncio.run(search.search(req))
    assert hit.url == 'https://mops.twse.com.tw/original'



def test_nport_registry_resolves_distinct_series_and_ticker():
    from sec_agent.research_foundation.fund_filings import fund_series_records, nport_query, resolve_fund_series

    raw = (
        'CIK Number,Series ID,Series Name,Class ID,Class Ticker\n'
        '102,S000000001,Example Bond Index Fund,C000000001,EXB\n'
        '102,S000000002,Example Bond II Index Fund,C000000002,EXII\n'
    ).encode()
    records = fund_series_records(raw)
    day = 'reporting period ended December 31, 2024'
    assert nport_query(f'Find N-PORT filing for Example Bond Index Fund for the {day}, filed in February 28, 2025') == (
        date(2024,12,31),('NPORT-P','NPORT-P/A'),date(2025,2,28))
    assert nport_query(f'Find N-PORT for the {day}. The filing date is February 28, 2025.') == (
        date(2024,12,31),('NPORT-P','NPORT-P/A'),date(2025,2,28))
    assert nport_query(f'Find N-PORT/A for the {day}') == (date(2024,12,31),('NPORT-P/A',),None)
    assert nport_query('Find N-PORT filing filed on February 28, 2025') is None
    assert nport_query(f'Find NT NPORT-P for the {day}') is None
    assert resolve_fund_series(records, 'N-PORT Example Bond Index Fund').series_id == 'S000000001'
    assert resolve_fund_series(records, 'N-PORT Example Bond II Index Fund').series_id == 'S000000002'
    assert resolve_fund_series(records, 'N-PORT ticker EXB').series_id == 'S000000001'
    assert resolve_fund_series(records, 'N-PORT Example Bond II Index Fund ticker EXB') is None


def test_nport_search_reads_filing_index_and_rejects_sibling_series():
    from sec_agent.research_foundation.fund_filings import NPortSeriesSearch, nport_query

    req=request('Find SEC Form N-PORT for Example Bond Index Fund for the reporting period ended December 31, 2024, filed on February 28, 2025.')
    registry='/files/investment/data/other/investment-company-series-class-information/investment-company-series-class-2025.csv'
    raw=(
        'CIK Number,Series ID,Series Name,Class ID,Class Ticker\n'
        '102,S000000001,Example Bond Index Fund,C000000001,EXB\n'
        '102,S000000002,Example Bond II Index Fund,C000000002,EXII\n'
    ).encode()
    wrong='0000000102-25-000001'
    right='0000000102-25-000002'

    class Sec:
        def __init__(self):
            self.fund_registry={}
        async def get(self,url,timeout):
            assert url.endswith(registry)
            return raw
        async def submissions_for(self,cik):
            assert cik=='0000000102'
            return {'cik':cik,'filings':{'recent':dict(
                form=['NPORT-P']*4,reportDate=['2024-12-31','2024-12-31','2024-09-30','2024-12-31'],
                filingDate=['2025-02-28']*3+['2025-03-31'],
                accessionNumber=[wrong,right,'0000000102-25-000003','0000000102-25-000004'],
                primaryDocument=['primary_doc.xml']*4)}}
        async def load_history(self,issuer,request):
            pass

    class Origin:
        def __init__(self):
            self.indexes=[]
        async def fetch(self,url,*,timeout_seconds):
            if url.endswith('investment-company-series-class-information'):
                html=f'<td><a href="{registry}">2025</a> Updated 6/2/25</td>'
            else:
                accession=url.rsplit('/',1)[-1].removesuffix('-index.htm')
                self.indexes.append(accession)
                series='S000000001' if accession==right else 'S000000002'
                html=(f'<title>EDGAR Filing Documents for {accession}</title>'
                    'Form NPORT-P - holdings report'
                    '<div class="infoHead">Filing Date</div><div>2025-02-28</div>'
                    '<div class="infoHead">Period of Report</div><div>2024-12-31</div>'
                    f'<table><tr><td>Series {series}</td></tr></table>'
                    '<table class="tableFile"><tr><td><a href="primary_doc.xml">XML</a></td></tr></table>')
            return FetchedPage(final_url=url,html=html,status_code=200)

    origin=Origin()
    provider=NPortSeriesSearch(Sec(),origin,nport_query(req.query))
    [hit]=asyncio.run(provider.search(req))
    assert hit.url.endswith(right+'-index.htm')
    assert set(origin.indexes)=={right,wrong}
    navigation=provider.navigation()
    assert navigation['websites']==[]
    [record]=navigation['filing_indexes']
    assert record['url']==hit.url
    assert record['series_id']=='S000000001' and record['report_date']=='2024-12-31'
    assert record['filing_date']=='2025-02-28' and record['primary_xml_url'].endswith('/primary_doc.xml')
