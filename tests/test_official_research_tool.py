import asyncio
from uuid import uuid4

import httpx
import pytest

from sec_agent.agent_runtime.official_research import official_research_tool
from sec_agent.agent_runtime.source_toolkit import source_tools


def provider(handler, **kwargs):
    return official_research_tool(transport=httpx.MockTransport(handler), **kwargs).tool.coroutine


@pytest.mark.parametrize("case", ["range","restart","bad_offset","changed","corrupt","denied"])
def test_public_package_resume_checks_range_and_digest(tmp_path,case):
    import hashlib
    from sec_agent.research_foundation.public_report_downloads import acquire
    url="https://filings.xbrl.org/2138002P5RNKC5W2JZ46/2024-12-31/ESEF/SE/0/annual.zip"
    data=b"record-body"
    sha=hashlib.sha256(data).hexdigest()
    (tmp_path/(sha+".part")).write_bytes(data[:4])
    observed=[]
    def handler(req):
        observed.append(req.headers.get('Range'))
        if case=='denied':
            return httpx.Response(403)
        if case=='restart':
            return httpx.Response(200,stream=httpx.ByteStream(data))
        if case=='bad_offset':
            return httpx.Response(206,headers={'Content-Range':'bytes 2-10/11'},stream=httpx.ByteStream(data[2:]))
        return httpx.Response(206,headers={'Content-Range':'bytes 4-10/11'},
                              stream=httpx.ByteStream(b'wrong!!' if case=='corrupt' else data[4:]))
    def get(link=url):
        return asyncio.run(acquire(tmp_path,link,sha,wait_seconds=8,transport=httpx.MockTransport(handler)))
    with pytest.raises(ValueError):
        get(url.replace('filings.xbrl.org','example.org'))
    if case=='changed':
        (tmp_path/(sha+'.blob')).write_bytes(b'damaged')
    reply=get()
    assert observed==['bytes=4-']
    if case in ('bad_offset','corrupt','denied'):
        assert reply['status']==dict(bad_offset='invalid_range',corrupt='package_hash_conflict',denied='http_error')[case]
        assert not (tmp_path/(sha+'.blob')).exists()
        return
    assert reply['status']=='verified' and not reply['cache_hit']
    assert (tmp_path/(sha+'.blob')).read_bytes()==data
    assert get()['cache_hit'] and len(observed)==1


def test_public_package_shared_worker_outlives_waiter(tmp_path):
    import hashlib,threading
    from sec_agent.research_foundation.public_report_downloads import acquire
    url='https://filings.xbrl.org/2138002P5RNKC5W2JZ46/2024-12-31/ESEF/SE/0/annual.zip'
    sha=hashlib.sha256(b'abcdefgh').hexdigest()
    ready=threading.Event()
    calls=[]
    class Partial(httpx.SyncByteStream):
        def __iter__(self):
            yield b'abcd'
            assert ready.wait(6)
            raise httpx.ReadError('interrupted')
    def handler(request):
        calls.append(request.headers.get('range'))
        if len(calls)==1:
            return httpx.Response(200,headers={'ETag':'"r1"','Content-Length':'8'},stream=Partial())
        assert request.headers['If-Range']=='"r1"'
        return httpx.Response(206,headers={'Content-Range':'bytes 4-7/8','ETag':'"r1"'},
                              stream=httpx.ByteStream(b'efgh'))
    def get(timeout):
        return acquire(tmp_path,url,sha,wait_seconds=timeout,transport=httpx.MockTransport(handler))
    assert asyncio.run(get(.03))['status']=='download_pending'
    ready.set()
    async def finish():
        return await asyncio.gather(get(7),get(7))
    assert all(r['status']=='verified' for r in asyncio.run(finish()))
    assert calls==[None,'bytes=4-']


def test_esef_background_resume_binds_full_text_and_respects_grant(tmp_path,monkeypatch):
    import hashlib
    from io import BytesIO
    from zipfile import ZipFile
    from types import SimpleNamespace
    from sec_agent.agent_runtime.technical_sources import TechnicalLibrary
    from sec_agent.research_foundation import public_report_downloads as downloads
    lei='2138002P5RNKC5W2JZ46'
    period='2024-12-31'
    buf=BytesIO()
    with ZipFile(buf,'w') as z:
        z.writestr('reports/demo.xhtml',
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:x="http://www.xbrl.org/2003/instance">'
            '<head><x:context><x:entity><x:identifier scheme="http://standards.iso.org/iso/17442">'+lei+
            '</x:identifier></x:entity><x:period><x:endDate>'+period+'</x:endDate></x:period></x:context></head>'
            '<body>'+'Header '*1250+'<ix:nonFraction xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" '
            'name="ifrs-full:Assets">72</ix:nonFraction>Verified last section</body></html>')
        z.writestr('schema.xsd','schema')
    body=buf.getvalue()
    key=hashlib.sha256(body).hexdigest()
    def handler(req):
        assert req.url.path=='/api/filings'
        row=dict(type='filing',attributes=dict(period_end=period,country='FI',date_added='2025-03-01',
            fxo_id=f'{lei}-{period}-ESEF-FI-0',package_url=f'/{lei}/{period}/ESEF/FI/0/demo.zip',sha256=key),
            relationships={'entity':{'data':{'id':'1'}}})
        return httpx.Response(200,json={'data':[row],'included':[dict(type='entity',id='1',
                                                                   attributes=dict(identifier=lei,name='Demo'))]})
    calls=[]
    async def transfer(root,url,digest,*,wait_seconds):
        calls.append(wait_seconds)
        if len(calls)==1:
            return dict(status='download_pending',bytes=12)
        (root/(digest+'.blob')).write_bytes(body)
        return dict(status='verified',cache_hit=False,captured_at='2025-03-01T00:00:00Z',bytes=len(body))
    monkeypatch.setattr(downloads,'acquire',transfer)
    library=TechnicalLibrary(SimpleNamespace(run_scope_digest='f'*64))
    call=provider(handler,report_root=tmp_path,technical_library=library)
    args=dict(source='esef_reports',identifier=lei,country='FI',period=period)
    _,invalid=asyncio.run(call(**args,query='package_id'))
    assert invalid['status']=='invalid_parameters' and not calls
    _,start=asyncio.run(call(**args,query='ESEF'))
    assert start['status']=='download_pending' and 'original_excerpt' not in start['items'][0]
    _,result=asyncio.run(call(**start['next_request']))
    assert result['status']=='ok' and calls[0]<calls[1]
    assert result['receipts'][0]['reused_directory']
    item=result['items'][0]
    assert item['statement_read_offsets']=={'Assets':7350}
    assert '_text_for_reader' not in item and 'Verified last section' not in item['original_excerpt']
    passage=library.read(item['document_id'],0,1600,None,'Verified last section')['items'][0]
    assert 'Verified last section' in passage['passage'] and passage['source_locator']['original_sha256']==key
    other=TechnicalLibrary(SimpleNamespace(run_scope_digest='c'*64))
    assert not other.read(item['document_id'],0,1600,None,'')['items']
    _,past=asyncio.run(provider(handler,report_root=tmp_path,research_as_of='2025-06-01')(**args))
    assert past['status']=='historical_vintage_unverified' and len(calls)==2


def test_source_catalog_matches_bound_tools_and_wire_schemas(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.source_toolkit import CAPABILITIES
    settings = ("ALPHAVANTAGE_API_KEY", "HITHINK_FINANCE_API_KEY", "OPENDART_API_KEY",
                "OPENDART", "OpenDart", "DART_API_KEY", "FIN_AKTOOLS_MCP_URL")
    for enabled in (False, True):
        for key in settings:
            monkeypatch.delenv(key, raising=False)
            if enabled:
                monkeypatch.setenv(key, "https://example.invalid/mcp" if key.endswith("URL") else "test")
        grants = source_tools(thread_id=str(uuid4()), run_id=str(uuid4()),
                              method_digest="e"*64, cache_root=tmp_path)
        bound = {g.tool.name: g.tool for g in grants}
        assert len(bound) == len(grants)
        discover = bound.pop("discover_source_tools").coroutine
        _, catalog = asyncio.run(discover())
        assert {r["tool"] for r in catalog["tools"] if r["configured"]} == set(bound)
        assert (set(bound) == set(CAPABILITIES)) == enabled
        for name in CAPABILITIES:
            _, row = asyncio.run(discover(tool_name=name))
            if name not in bound:
                assert row["status"] == "unavailable_tool"
            else:
                assert row["input_schema"] == bound[name].tool_call_schema.model_json_schema()
                assert "runtime" not in row["input_schema"]["properties"]


def test_sponsored_public_scope_and_discovery(tmp_path, monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, HumanMessage
    from sec_agent.agent_runtime import conversation_runtime as runtime, official_research
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware, build_conversation_agent
    from sec_agent.agent_runtime.source_toolkit import CAPABILITIES
    for key in ('CONGRESS_API_KEY', 'OPENDART_API_KEY', 'ALPHAVANTAGE_API_KEY', 'HITHINK_FINANCE_API_KEY'):
        monkeypatch.setenv(key, 'unused')
    monkeypatch.setenv('FIN_AKTOOLS_MCP_URL', 'https://example.invalid/mcp')
    args = dict(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest='e'*64, cache_root=tmp_path)
    scope = dict(as_of='2024-02-15')
    grants = runtime._source_grants(args, scope, {})
    bound = {g.tool.name: g.tool for g in grants}
    assert all(g.effect == 'read' for g in grants)
    web = {'read_public_source', 'discover_source_tools'}
    assert set(bound) == web | {'read_daily_market_observations', 'read_market_prices',
        'read_public_meetings', 'read_regional_disclosures', 'read_bond_yield', 'query_official_research_data'}
    for auth in (scope, None):
        narrow = runtime.dialogue_and_public_tools(runtime._source_grants(args, auth, {}, restricted=True))
        assert {g.tool.name for g in narrow} == web
        _, catalog = asyncio.run(next(g for g in narrow if g.tool.name=='discover_source_tools').tool.coroutine())
        assert [r['tool'] for r in catalog['tools'] if r['configured']] == ['read_public_source']
    async def missing(*args, **kwargs):
        return official_research.MISSING_ARCHIVE, []
    monkeypatch.setattr(official_research, 'sedar_annual_reports', missing)
    monkeypatch.setattr(official_research, 'read_canadian_disclosure', lambda *a, **kw: pytest.fail('vendor'))
    _, result = asyncio.run(bound['query_official_research_data'].coroutine(
        source='sedar_plus_annual_reports', identifier='Example Inc', period='2023-12-31'))
    assert result['status'] == 'archive_miss_vendor_not_granted'
    assert result['research_as_of'] == scope['as_of']
    calls = []
    class Spy(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            calls.append({t.name for t in tools})
            return self
    def ask(name, **kw):
        return AIMessage(content='', tool_calls=[dict(id=str(uuid4()), name=name, args=kw)])
    model = Spy(responses=[ask('discover_source_tools', group='data'),
        ask('query_official_research_data', source='world_bank', identifier='SP.POP.TOTL',
            country='USA', period='2023'), AIMessage(content='done')])
    graph = build_conversation_agent(model=model, grants=grants, checkpointer=None,
        permission_mode='request_standard', middleware=[ConversationDeliveryMiddleware(8,12)])
    state = asyncio.run(graph.ainvoke(dict(messages=[HumanMessage(content='Historical population release')])))
    assert calls[0] == web
    assert calls[1] == web | {n for n in bound if n in CAPABILITIES and CAPABILITIES[n][0]=='data'}
    assert state['messages'][-2].artifact['status'] == 'historical_vintage_unverified'
    calls.clear()
    model.responses = [AIMessage(content='done')]
    asyncio.run(graph.ainvoke(dict(messages=[*state['messages'], HumanMessage(content='another question')])))
    assert calls == [web]
    calls.clear()
    asyncio.run(graph.ainvoke(dict(messages=[HumanMessage(content='只看截至2024年9月30日的那份季报。')])))
    assert calls == [{'read_public_source'}]


def test_official_tool_is_exposed_in_existing_catalog(tmp_path):
    grants = source_tools(thread_id=str(uuid4()),run_id=str(uuid4()),method_digest='e'*64,cache_root=tmp_path)
    tools = {grant.tool.name:grant.tool for grant in grants}
    _, result = asyncio.run(tools['discover_source_tools'].coroutine(tool_name='query_official_research_data'))
    assert result['status'] == 'ok'
    assert result['group'] == 'data'
    assert result['input_schema']['properties']['source']['enum'] == [
        'crossref','clinical_trials','world_bank','usaspending','treasury_auctions',
        'un_comtrade','eia_860m','sec_13f','sec_nport','github_public','bls_series',
        'sec_filings','sec_companyfacts','twse_annual_reports','cninfo_announcements',
        'afm_annual_reports','asx_annual_reports','nse_annual_reports','vanguard_fund_duration',
        'fca_nsm_annual_reports','edinet_public_annual_reports',
        'sedar_plus_annual_reports','sedar_plus_interim_reports','sedar_plus_annual_financial_statements',
        'asx_periodic_attachments','twse_financial_snapshot','afm_interim_reports','fca_nsm_half_year_reports',
        'edinet_public_half_year_reports','miso_queue','nyfed_empire','nbs_releases','miso_notices','ccgp_awards',
        'ccgp_tenders','ccgp_corrections','ccgp_terminations','github_comments','esef_reports']


@pytest.mark.parametrize('query, route, key, value', [
    ("Find Berkshire Hathaway's SEC Form 13F-HR information table for the reporting period ended December 31, 2024. It was filed in February 2025.",
     'official','source','sec_13f'),
    ("Find the SEC Form N-PORT filing for Vanguard Total Bond Market Index Fund for the reporting period ended December 31, 2024. Verify the fund series and the reporting date.",
     'official','identifier','Vanguard Total Bond Market Index Fund'),
    ('台灣證券交易所 公開資訊觀測站 台積電 2330 2024 年報 2024 annual report','official','period','2024'),
    ('比亚迪 002594 2024年年度报告 巨潮资讯 2025年3月 全文','cninfo','report_year','2024'),
    ('在中债收益率曲线官方来源找2025年3月31日十年期中国国债到期收益率，核对曲线类型和观察日。','bond','tenor','10y'),
    ('SEC CIK 1045810 Form 8-K accession 0001045810-25-000021 and its exhibit',
     'official','source','sec_filings'),
    ('Samsung Electronics 005930 2024 Annual Business Report original DART 사업보고서 2024 삼성전자 March 2025',
     'korean','annual_report_year',2024),
    ("Find Infosys Limited's FY2024-25 annual report filed with the National Stock Exchange of India.",
     'official','period','2024-2025'),
    ('查 ETF 511280 在 2025 年 12 月 1 日至 2025 年 12 月 4 日的单位净值',
     'etf_nav','parameters',{'fund':'511280','start_date':'20251201','end_date':'20251204'}),
    ('BND 基金 2025 年 12 月 31 日的组合平均久期是多少？','official','period','2025-12-31'),
    ("Find Tesco PLC's Annual Report and Financial Statements 2025 in the FCA National Storage Mechanism. Identify the filing for the financial year ended 22 February 2025.",
     'official','identifier','Tesco PLC'),
    ("Find the original Canadian SEDAR+ filing of Canadian National Railway's 2024 annual report for the year ended December 31, 2024.",
     'official','identifier','Canadian National Railway'),
    ("Find the Canadian filing of Example Railway's amended annual report for the year ended December 31, 2024.",
     'official','query','amended'),
    ("Find the original Canadian disclosure of Example Railway's annual report for the year ended December 31, 2024.",
     'official','identifier','Example Railway'),
    ("Find the Canadian disclosure for Example Railway's interim financial report for September 30, 2024.",
     'official','identifier','Example Railway'),
    ('查找 Example Railway Inc 截至 2024 年 12 月 31 日的加拿大年报原件',
     'official','identifier','Example Railway Inc'),
    ("Find the Canadian SEDAR+ filing of Example Railway's interim financial statements for September 30, 2024.",
     'official','source','sedar_plus_interim_reports'),
    ("Find Example Railway's audited annual financial statements filed in SEDAR+ for December 31, 2024.",
     'official','source','sedar_plus_annual_financial_statements'),
    ('Find ASX:ASX Appendix 4D published February 12, 2026.',
     'official','source','asx_periodic_attachments'),
    ('Find the OpenDART half-year report for stock 005930 filed August 14, 2025 and its attachments.',
     'korean','original_format','archive'),
    ("Find ASML Holding N.V.'s 2025 statutory interim report in AFM.",
     'official','source','afm_interim_reports'),
    ("Find Tesco PLC's half-year report for the period ended August 23, 2025 in FCA NSM.",
     'official','source','fca_nsm_half_year_reports'),
    ("Find Taiwan Semiconductor Manufacturing Company's SEC Form 6-K for the reporting period ending September 30, 2025.",
     'official','identifier','Taiwan Semiconductor Manufacturing Company'),
    ('EDINET E02144 の2025年9月中間期の半期報告書を探してください。',
     'official','period','2025-09'),
    ('日本のEDINETで、トヨタ自動車の2026年3月期の原本の有価証券報告書を探してください。訂正報告書とは区別してください。',
     'official','query','original'),
])
def test_explicit_financial_questions_choose_native_route(query, route, key, value):
    from sec_agent.agent_runtime.financial_query_routing import _financial_request
    selected, params = _financial_request(query)
    assert selected == route and params[key] == value


def test_fca_half_year_rns_uses_own_period_not_comparative():
    from datetime import date

    from sec_agent.research_foundation.regulatory_annual_reports import fca_nsm_half_year_reports

    class Session:
        async def json(self, *args, **kwargs):
            row = {'company':'Example PLC','lei':'01234567890123456789','disclosure_id':'1234',
                   'hist_seq':'1','type':'Half-year Financial Report','download_link':'NSM/RNS/1234.html',
                   'publication_date':'2025-10-01T06:00:00Z','headline':'Interim results'}
            return {'hits':{'total':{'value':1},'hits':[{'_source':row}]}}

        async def fetch(self, *args, **kwargs):
            return ('<html><body><h1>Example PLC</h1><p>26 weeks ended 30 August 2025</p>'
                    '<p>26 weeks ended 31 August 2024</p></body></html>').encode('utf-8')

    async def search(period):
        return await fca_nsm_half_year_reports(Session(), 'Example PLC', period, date(2025,10,2))

    status, records = asyncio.run(search('2025-08-30'))
    assert status == 'ok' and records[0]['period_evidence'] == '26 weeks ended 30 August 2025'
    assert asyncio.run(search('2024-08-31')) == ('report_period_unconfirmed', [])


@pytest.mark.parametrize('start,end,interim', [('2023-07-01','2024-06-30','2023-12-31'),
                                                ('2024-01-01','2024-12-31','2024-06-30')])
def test_interim_period_names_cover_and_year_without_guessing_fiscal_label(start,end,interim):
    from datetime import date
    from types import SimpleNamespace
    from sec_agent.research_foundation.edinet_public_directory import _interim_period
    row=dict(report_period_start=date.fromisoformat(start),report_period_end=date.fromisoformat(end))
    result=_interim_period(row,SimpleNamespace(report_period_start=row['report_period_start'],
                                               report_period_end=date.fromisoformat(interim)))
    citation=result['period_for_citation']
    assert citation.startswith(start+' 至 '+interim) and end in citation and 'FY' not in citation
    assert result['directory_fiscal_year_end']==end


def test_edinet_half_year_cover_has_interim_dates_distinct_from_directory_year():
    from sec_agent.research_foundation.edinet_public_directory import _row_filing
    from sec_agent.research_foundation.edinet_public_pdf import edinet_cover

    listing = ['2025/10/20 15:00','半期報告書－第9期(2025/04/01－2026/03/31)',
               'E12345','株式会社例','']
    cover = edinet_cover(
        '【表紙】\n【提出書類】 半期報告書\n【提出日】 2025年10月20日'
        '\n【中間会計期間】（自 2025年4月1日 至 2025年9月30日）'
        '\n【会社名】 株式会社例\nEDINET提出書類\n株式会社例(E12345)\n半期報告書\n1/20',
        'S100ABCD')
    record = _row_filing(listing,half_year=True)
    assert record['report_period_end'].isoformat() == '2026-03-31'
    assert cover.filing_type == 'half_year_securities_report'
    assert cover.report_period_end.isoformat() == '2025-09-30'
    assert _row_filing(listing) is None


def test_dart_delimiters_in_issuer_text_are_preserved_in_reading_copy():
    from lxml import etree

    from sec_agent.agent_runtime.korean_disclosures import _dart_xml

    raw = '<DOCUMENT><BODY>R&D &amp; &lt; 2 < 説明 > <이사 보수> <![CDATA[A&B < 5]]></BODY></DOCUMENT>'
    tree, escapes = _dart_xml(raw.encode())
    assert escapes == 3
    assert tree.findtext('BODY') == 'R&D & < 2 < 説明 > <이사 보수> A&B < 5'
    with pytest.raises(etree.XMLSyntaxError):
        _dart_xml('<DOCUMENT><韓国>R&D</韓国></WRONG>'.encode())


def test_dart_exact_receipt_retains_later_catalog_filing_date():
    from sec_agent.agent_runtime.korean_disclosures import korean_disclosure_tool

    def handler(request):
        assert request.url.params['bgn_de'] <= '20241118' <= request.url.params['end_de']
        filings = [{'corp_code':'00126380','stock_code':'005930','rcept_no':receipt,
                    'rcept_dt':'20241118','report_nm':'주요사항보고서'} for receipt in
                   ('20241115000375', '20241118000171')]
        return httpx.Response(200,json={'status':'000','total_page':1,'total_count':2,'list':filings})

    tool = korean_disclosure_tool(research_as_of='2024-11-20',transport=httpx.MockTransport(handler)).tool.coroutine
    _, result = asyncio.run(tool(stock_code='005930',receipt_number='20241115000375'))
    assert [(row['rcept_no'],row['filing_date']) for row in result['rows']] == [('20241115000375','2024-11-18')]


def test_automatic_financial_lookup_leaves_general_research_and_source_override_alone():
    from sec_agent.agent_runtime.financial_query_routing import _financial_request
    assert _financial_request('为什么这家公司上季收入下滑？') is None
    assert _financial_request('https://www.sec.gov/Archives/edgar/data/1/result.htm') is None
    assert _financial_request('在中债收益率曲线找2025年3月31日三十年期中国国债收益率')[1]['tenor'] == '30y'


def test_workbench_edinet_search_keeps_original_period_when_model_omits_month(tmp_path):
    from types import SimpleNamespace

    from langchain_core.messages import HumanMessage
    from langgraph.prebuilt import ToolRuntime
    from sec_agent.agent_runtime.conversation_web import public_web_tool
    from sec_agent.agent_runtime.financial_query_routing import financial_lookup

    calls = []

    async def official(**fields):
        calls.append(fields)
        return '', {'status':'ok','items':[]}

    lookup = financial_lookup(SimpleNamespace(name='query_official_research_data',coroutine=official),None,None)
    web = public_web_tool(thread_id=str(uuid4()),run_id=str(uuid4()),method_digest='e'*64,
                          cache_root=tmp_path,financial_source_lookup=lookup).tool.coroutine
    question = 'EDINET E02144 の2025年9月中間期の半期報告書を探してください。'
    runtime = ToolRuntime(state={'messages':[HumanMessage(content=question)]},context=None,config={},
                          stream_writer=lambda _:None,tool_call_id='edinet',store=None)
    query = 'EDINET E02144 半期報告書 2025'
    _, receipt = asyncio.run(web(operation='search',query=query,runtime=runtime))
    assert calls == [{'source':'edinet_public_half_year_reports','identifier':'E02144',
                      'period':'2025-09','query':'original'}]
    assert receipt['original_question_scope_reused'] is True and receipt['web_search_performed'] is False
    for bad_scope in (query.replace('E02144','E00008'),query.replace('2025','2024'),
                      query.replace('半期報告書','訂正半期報告書'),query+' S100AAAA'):
        _, blocked = asyncio.run(web(operation='search',query=bad_scope,runtime=runtime))
        assert blocked['status']=='edinet_search_scope_unconfirmed' and not blocked['web_search_performed']
    assert len(calls)==1


def test_normal_public_tool_receipt_identifies_native_financial_request(tmp_path):
    from sec_agent.agent_runtime.conversation_web import public_web_tool
    hits = []
    async def lookup(query, issuer):
        hits.append((query,issuer))
        return {'status':'ok','requested_data_route':'query_official_research_data',
                'items':[{'unit':'USD','value':321}]}
    public = public_web_tool(thread_id=str(uuid4()),run_id=str(uuid4()),method_digest='e'*64,
                             cache_root=tmp_path, financial_source_lookup=lookup)
    original = 'SEC Company Facts CIK 102 Revenue May 31 2024'
    _, receipt = asyncio.run(public.tool.coroutine(operation='search',query=original))
    assert hits == [(original,None)]
    assert receipt['items'][0]['unit'] == 'USD' and not receipt['web_search_performed']


def test_sedar_strict_request_reports_distribution_requirement_without_scraping(monkeypatch, tmp_path):
    monkeypatch.setenv('FIN_SEDAR_VERIFIED_REPORTS_DIR', str(tmp_path))
    monkeypatch.setenv('FIN_FINANCIALFILINGS_KEY_FILE', str(tmp_path / 'missing-key'))
    def unexpected_network(request):
        pytest.fail('The unlicensed SEDAR+ public website is not an automatic source')

    _, result = asyncio.run(provider(unexpected_network)(
        source='sedar_plus_annual_reports',identifier='Canadian National Railway',period='2024-12-31'))
    assert result['status']=='authorized_distribution_access_required'
    assert result['items'][0]['record_role']=='regulator_access_requirement'
    assert result['receipts']==[]


def test_financialfilings_confirms_source_version_pdf_and_snapshot(monkeypatch, tmp_path):
    from io import BytesIO

    from reportlab.pdfgen.canvas import Canvas

    key = tmp_path / 'test-key'
    key.write_text('financialfilings-test-key')
    monkeypatch.setenv('FIN_FINANCIALFILINGS_KEY_FILE', str(key))
    monkeypatch.setenv('FIN_SEDAR_VERIFIED_REPORTS_DIR', str(tmp_path))

    def pdf(text):
        buffer = BytesIO()
        doc = Canvas(buffer)
        doc.drawString(80, 720, text)
        doc.showPage()
        doc.drawString(80, 720, 'Business overview')
        doc.save()
        return buffer.getvalue()

    raw = pdf('Example Railway Inc. Annual Report, for the year ended December 31, 2024')
    wrong_period = pdf('Example Railway Inc. Annual Report, for the year ended December 31, 2023')
    record = {
        'id': 87, 'company': {'id': 52, 'name': 'Example Railway Inc.', 'country_code': 'CA'},
        'source': {'id': 138}, 'source_filing_id': 'supplier-record-id',
        'title': 'Annual report - English.pdf', 'period_ending_date': '2024-12-31',
        'release_datetime': '2025-02-14T10:00:00-05:00',
        'document': 'https://cdn.financialreports.eu/financialreports/media/filings/52/2025/RNS/annual.pdf',
    }
    pdf_response = raw
    catalog = [
        {**record, 'id': 86, 'source': {'id': 105}},
        {**record, 'id': 84, 'title': 'Annual report (amended) - English'},
        {**record, 'id': 85, 'title': 'Audited annual financial statements - English'},
        record,
    ]
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.host == 'cdn.financialreports.eu':
            assert 'X-API-Key' not in request.headers
            return httpx.Response(200, content=pdf_response)
        assert request.url.host == 'api.financialreports.eu'
        assert request.headers['X-API-Key'] == 'financialfilings-test-key'
        if request.url.path == '/companies/':
            return httpx.Response(200, json={'results': [record['company']]})
        if request.url.path == '/filings/':
            assert request.url.params['source'] == '138'
            return httpx.Response(200, json={'results': catalog})
        assert request.url.path == '/filings/87/'
        return httpx.Response(200, json=record)

    def direct(**changes):
        args = {'source': 'sedar_plus_annual_reports', 'identifier': 'Example Railway',
                'period': '2024-12-31', 'query': 'original'}
        return asyncio.run(provider(handler, research_as_of='2025-03-01')(**{**args, **changes}))[1]

    first = direct()
    assert first['status'] == 'ok'
    [item] = first['items']
    assert item['provider_filing_id'] == 87 and item['document_version'] == 'original_provider_catalog_type'
    assert item['official_public_document_id'] is None and item['filing_number'] is None
    assert item['writer_citable'] and not item['numeric_fact_authority'] and not item['revision_history_complete']
    readback = item['readback']['arguments']
    assert direct(**{**readback, 'page': 2})['items'][0]['passage'] == 'Business overview'
    assert direct(query='amended')['items'][0]['document_version'] == 'amended_provider_catalog_type'
    pdf_response = wrong_period
    assert direct(**readback)['status'] == 'filing_snapshot_changed'
    assert direct()['status'] == 'filing_pdf_period_unconfirmed'
    calls.clear()
    assert direct(query='latest')['status'] == 'filing_version_unconfirmed'
    assert calls == []
    catalog[:] = [record, {**record, 'id': 89}]
    assert direct()['status'] == 'filing_identity_ambiguous'


def test_sedar_archive_original_is_bound_to_official_document_and_pdf_page(monkeypatch, tmp_path):
    from hashlib import sha256
    from io import BytesIO
    import json

    from reportlab.pdfgen.canvas import Canvas

    monkeypatch.setenv('FIN_SEDAR_VERIFIED_REPORTS_DIR', str(tmp_path))
    document_id = 'a' * 64
    output = BytesIO()
    pdf = Canvas(output)
    pdf.drawString(80, 720, 'Annual report cover')
    pdf.showPage()
    pdf.drawString(80, 720, 'Example Railway for the year ended December 31, 2024')
    pdf.save()
    content = output.getvalue()
    report = {
        'document_id': document_id, 'issuer_name': 'Example Railway Company',
        'issuer_profile_number': '000000001', 'issuer_aliases': ['Example Railway'],
        'report_period_end': '2024-12-31', 'submitted_at': '2025-03-26T16:08:04-04:00',
        'verified_on': '2025-03-27', 'document_type': 'Annual report - English',
        'pdf_sha256': sha256(content).hexdigest(), 'evidence_page': 2,
    }
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'schema_version': 1, 'reports': [report]}))
    source = tmp_path / f'{document_id}.pdf'
    source.write_bytes(content)

    grants = source_tools(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest='e'*64,
                          cache_root=tmp_path, research_as_of='2025-03-27')
    tools = {grant.tool.name: grant.tool for grant in grants}
    question = "Find the original Canadian SEDAR+ filing of Example Railway's 2024 annual report for the year ended December 31, 2024."
    _, found = asyncio.run(tools['read_public_source'].coroutine(operation='search', query=question,
                                                                evidence_need=question))
    assert found['status'] == 'ok' and found['web_search_performed'] is False
    [item] = found['items']
    assert found['evidence_progress'][0]['status'] == 'original_read'
    assert item['official_public_document_id'] == document_id
    assert item['source_url'].endswith('/records/document.html?id=' + document_id)
    assert item['document_version'] == 'original_catalog_type' and not item['revision_history_complete']
    assert item['filing_number'] is None and item['filing_number_status'] == 'unverified'
    assert item['original_sha256'] == sha256(content).hexdigest()
    assert item['source_locator']['evidence_pdf_page'] == 2
    assert 'Example Railway for the year ended December 31, 2024' in item['passage']

    def direct(**changes):
        args = {**item['readback']['arguments'], **changes}
        return asyncio.run(tools['query_official_research_data'].coroutine(**args))[1]

    cover = direct(page=1)
    assert 'Annual report cover' in cover['items'][0]['passage']
    assert cover['items'][0]['passage_id'] != item['passage_id']
    assert direct(page=3)['status'] == 'verified_original_page_outside_document'
    assert direct(query='latest')['status'] == 'filing_version_unconfirmed'
    assert direct(query='amended')['status'] == 'authorized_distribution_access_required'
    assert direct(identifier='Different Railway')['status'] == 'authorized_distribution_access_required'
    assert direct(period='2024-12-30')['status'] == 'authorized_distribution_access_required'
    source.write_bytes(content + b'altered')
    assert direct()['status'] == 'verified_original_digest_mismatch'


def test_edinet_public_row_keeps_amendment_and_report_end_separate():
    from sec_agent.research_foundation.edinet_public_directory import _row_filing
    normal = ['2026/06/10 15:33','有価証券報告書－第122期(2025/04/01－2026/03/31)','E02144','トヨタ自動車株式会社','']
    original = _row_filing(normal)
    assert original['report_period_end'].isoformat()=='2026-03-31'
    assert original['filing_date'].isoformat()=='2026-06-10'
    assert original['amended'] is False
    normal[1] = '訂正'+normal[1]
    assert _row_filing(normal)['amended'] is True


@pytest.mark.parametrize('case,expected',[
    ('good','ok'),('conflict','package_hash_conflict'),('early','directory_date_conflict'),
    ('siblings','catalog_only'),('wrong','provider_response_invalid'),('tamper','provider_response_invalid'),
    ('bad_context','catalog_only'),('retry','ok'),('partial','catalog_only')])
def test_esef_index_keeps_version_date_and_package_separate(case,expected):
    from io import BytesIO
    from zipfile import ZipFile
    import hashlib
    lei='2138002P5RNKC5W2JZ46'
    end='2024-12-31'
    base='https://filings.xbrl.org'
    archive=BytesIO()
    with ZipFile(archive,'w') as out:
        out.writestr('reports/annual.xhtml',
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:x="http://www.xbrl.org/2003/instance">'
            '<head><x:context><x:entity><x:identifier scheme="http://standards.iso.org/iso/17442">'+lei+
            '</x:identifier></x:entity><x:period><x:endDate>'+('2023-12-31' if case=='bad_context' else end)+
            '</x:endDate></x:period></x:context></head><body>'+'Test report. '*60+'</body></html>')
        out.writestr('schema.xsd','schema')
    payload=archive.getvalue()
    requests=[]
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield payload[:100]
            raise httpx.RemoteProtocolError('connection ended')
    def handler(req):
        requests.append(str(req.url))
        if req.url.path=='/api/filings':
            assert req.url.params['filter[entity.identifier]']==lei
            assert req.url.params['filter[period_end]']==end
            rows=[]
            for i in range(2 if case=='siblings' else 1):
                entry=dict(period_end=end,country='FI',fxo_id=f'{lei}-{end}-ESEF-FI-{i}',
                    date_added='2024-01-01' if case=='early' else '2025-02-14',published=None,
                    package_url=f'/{lei}/{end}/ESEF/FI/{i}/'+('../evil.zip' if case=='tamper' else 'annual.xbri'),
                    sha256='f'*64 if case=='conflict' else hashlib.sha256(payload).hexdigest())
                rows.append(dict(type='filing',attributes=entry,relationships={'entity':{'data':{'id':'1'}}}))
            entity=dict(type='entity',id='1',attributes=dict(identifier='0'*20 if case=='wrong' else lei,name='Issuer'))
            return httpx.Response(200,json=dict(data=rows,included=[entity]))
        assert str(req.url).startswith(base+'/'+lei)
        if case=='retry' and len(requests)==2:
            raise httpx.RemoteProtocolError('no headers')
        if case=='partial':
            return httpx.Response(200,stream=Broken())
        return httpx.Response(200,content=payload)
    args=dict(source='esef_reports',identifier=lei,country='FI',period=end)
    _,a=asyncio.run(provider(handler)(**args))
    assert a['status']==expected
    if expected=='ok':
        assert a['items'][0]['national_filing_version']=='unverified'
        assert a['items'][0]['xbrl_reporting_context_matches']==1
        assert a['items'][0]['index_published'] is None
    else:
        assert all('original_excerpt' not in item for item in a['items'])
    assert len(requests)==(1 if case in {'wrong','early','siblings','tamper'} else 3 if case=='retry' else 2)
    if case=='siblings':
        _,group=asyncio.run(provider(handler)(**args,query='esef'))
        assert group['status']=='catalog_only' and len(group['items'])==2
        _,missing=asyncio.run(provider(handler)(**args,query=a['items'][1]['package_id']+'9'))
        assert missing['status']=='no_matching_returned_record'
        _,selected=asyncio.run(provider(handler)(**args,query=a['items'][1]['package_id']))
        assert selected['status']=='ok' and selected['items'][0]['package_id'].endswith('-1')
        _,past=asyncio.run(provider(handler,research_as_of='2025-04-03')(**args))
        assert past['status']=='historical_vintage_unverified'


@pytest.mark.parametrize('suffix', ['html','xhtml'])
def test_fca_original_requires_report_end_and_lei_in_the_same_context(suffix):
    from datetime import date
    from io import BytesIO
    from zipfile import ZipFile
    from sec_agent.research_foundation.regulatory_annual_reports import _fca_original

    lei='2138002P5RNKC5W2JZ46'
    context='<xbrli:context id="fiscal"><xbrli:entity><xbrli:identifier scheme="http://standards.iso.org/iso/17442">'
    context+=lei+'</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:endDate>2025-02-22</xbrli:endDate></xbrli:period></xbrli:context>'
    content = '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:xbrli="http://www.xbrl.org/2003/instance">'
    content += '<head>'+context+'</head><body><p>'+('Confirmed report excerpt. '*35)+'</p></body></html>'
    archive=BytesIO()
    with ZipFile(archive,'w') as out:
        out.writestr('reports/annual.'+suffix,content)
        out.writestr('fiscal.xsd','fixture taxonomy')
    assert _fca_original(archive.getvalue(),lei,date(2025,2,22))['xbrl_reporting_context_matches']==1
    with pytest.raises(TypeError,match='requested LEI and fiscal-period end'):
        _fca_original(archive.getvalue(),lei,date(2025,2,28))


def test_fund_lifecycle_enforced_before_transport():
    from sec_agent.agent_runtime.public_data import public_data_tool
    from sec_agent.research_foundation.aktools_financial_records import fund_nav_scope

    def unexpected_transport():
        pytest.fail('NAV provider must not be called outside a proven operating period')

    market = public_data_tool(research_as_of='2026-12-08',client_factory=unexpected_transport)
    _, result = asyncio.run(market.tool.coroutine(operation='data',interface='fund_etf_fund_info_em',
        parameters={'fund':'511280','start_date':'20251201','end_date':'20251204'}))
    assert result['status']=='outside_fund_lifecycle'
    assert result['provider_called'] is False and result['financial_records']==[]
    assert result['fund_lifecycle']['last_operating_date']=='2021-08-03'
    assert result['fund_lifecycle']['delisting_date']=='2021-10-22'
    _, bounded = fund_nav_scope('fund_etf_fund_info_em',{'fund':'511280','start_date':'20210802','end_date':'20210804'})
    assert bounded['end_date']=='20210803'
    assert fund_nav_scope('fund_etf_fund_info_em',{'fund':'510300','start_date':'20251201','end_date':'20251204'}) is None


def test_nse_report_archive_preserves_publisher_filing_time():
    from sec_agent.research_foundation.published_financial_records import NSE_ANNUAL, NSE_SYMBOLS
    original = 'https://nsearchives.nseindia.com/annual_reports/AR_26481_INFY_2024_2025_A_02062025153945.pdf'

    def handler(request):
        if str(request.url) == NSE_SYMBOLS:
            return httpx.Response(200,text='SYMBOL, NAME OF COMPANY, SERIES\nINFY,Infosys Limited,EQ\n')
        if str(request.url) == original:
            return httpx.Response(404)
        assert str(request.url).startswith(NSE_ANNUAL)
        assert request.url.params['symbol']=='INFY'
        return httpx.Response(200,json={'data':[{'companyName':'Infosys Limited','fromYr':'2024','toYr':'2025',
            'submission_type':'New','broadcast_dttm':'02-JUN-2025 15:39:45','fileName':original}]})

    _, result = asyncio.run(provider(handler,research_as_of='2025-06-03')(
        source='nse_annual_reports',identifier='Infosys Limited',period='2024-2025'))
    assert result['status']=='ok'
    [report] = result['items']
    assert report['source_url']==original and report['broadcast_at']=='2025-06-02T15:39:45+05:30'
    assert report['attachment_status']=='official_attachment_unavailable'


def test_opendart_filing_year_and_issuer_are_both_required(monkeypatch):
    from sec_agent.agent_runtime.korean_disclosures import korean_disclosure_tool
    monkeypatch.setenv('OPENDART_API_KEY','fixture-key')
    receipt='20250311001085'
    row={'corp_code':'00126380','stock_code':'005930','rcept_no':receipt,
         'rcept_dt':'20250311','report_nm':'사업보고서 (2024.12)'}

    def handler(request):
        assert request.url.params['pblntf_detail_ty']=='A001'
        assert request.url.params['corp_code']=='00126380'
        return httpx.Response(200,json={'status':'000','total_page':1,'list':[row,
            {**row,'report_nm':'사업보고서 (2023.12)'},{**row,'corp_code':'00000001'}]})

    tool = korean_disclosure_tool(research_as_of='2025-04-01',transport=httpx.MockTransport(handler)).tool
    _, result = asyncio.run(tool.coroutine(corporation_code='00126380',annual_report_year=2024))
    [filing] = result['rows']
    assert filing['rcept_no']==receipt and filing['report_period_end_month']=='2024-12'
    assert 'fixture-key' not in str(result)


def test_opendart_archive_enumerates_and_reopens_exact_attachment(monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile
    from sec_agent.agent_runtime.korean_disclosures import korean_disclosure_tool

    monkeypatch.setenv('OPENDART_API_KEY','fixture-key')
    receipt = '20250814003156'
    part = receipt + '_1.xml'
    filing = {'corp_code':'00126380','stock_code':'005930','rcept_no':receipt,
              'rcept_dt':'20250814','report_nm':'반기보고서 (2025.06)'}
    buf = BytesIO()
    with ZipFile(buf, 'w') as archive:
        archive.writestr(receipt+'.xml', '<DOCUMENT><COMPANY-NAME AREGCIK="00126380">Issuer</COMPANY-NAME>'
            '<BODY><TABLE><TR><TD>Annual amounts</TD></TR></TABLE></BODY></DOCUMENT>')
        archive.writestr(part, '<DOCUMENT><BODY><P>Auditor attachment</P></BODY></DOCUMENT>')

    calls = []

    def handler(request):
        calls.append(request.url.path)
        if len(calls)>2:
            raise httpx.ConnectError('directory offline')
        if request.url.path.endswith('/list.json'):
            return httpx.Response(200, json={'status':'000','total_page':1,'list':[filing]})
        assert request.url.path.endswith('/document.xml') and request.url.params['rcept_no']==receipt
        return httpx.Response(200,content=buf.getvalue())

    tool = korean_disclosure_tool(research_as_of='2025-09-01',transport=httpx.MockTransport(handler)).tool
    _, out = asyncio.run(tool.coroutine(stock_code='005930',receipt_number=receipt,
                                       include_original=True,original_format='archive'))
    original = out['original']
    assert original['package_complete'] and original['attachment_count']==1
    assert original['original_text_excerpt']=='Annual amounts'
    args = {**original['readback']['arguments'], 'member':part}
    _, part_result = asyncio.run(tool.coroutine(**args))
    assert part_result['original']['original_text_excerpt']=='Auditor attachment'
    assert part_result['original']['network_route']=='verified_archive_cache'
    assert part_result['directory_readback']=='verified_archive_cache'
    assert calls==['/api/list.json','/api/document.xml']
    assert 'fixture-key' not in str(part_result)
    _, changed = asyncio.run(tool.coroutine(**{**args,'expected_archive_sha256':'0'*64}))
    assert changed['status']=='provider_unavailable' and 'original' not in changed
    _, mismatched = asyncio.run(tool.coroutine(**{**args,'corporation_code':'00000001'}))
    assert mismatched['status']=='provider_unavailable' and 'original' not in mismatched


def test_opendart_numbers_keep_scope_values_and_cutoff(monkeypatch):
    from sec_agent.agent_runtime.korean_disclosures import korean_financial_tool

    monkeypatch.setenv('OPENDART_API_KEY','fixture-key')
    fields = {'corp_code':'00126380','bsns_year':'2025','reprt_code':'11012',
              'rcept_no':'20250814003156','sj_div':'IS','account_id':'ifrs-full_Revenue','currency':'KRW',
              'thstrm_amount':'0','thstrm_add_amount':'123','frmtrm_amount':''}

    def handler(request):
        assert request.url.params['fs_div']=='CFS' and request.url.params['reprt_code']=='11012'
        return httpx.Response(200,json={'status':'000','list':[fields]})

    def read(cutoff):
        tool = korean_financial_tool(research_as_of=cutoff,transport=httpx.MockTransport(handler)).tool
        return asyncio.run(tool.coroutine(fiscal_year=2025,report='half_year',scope='CFS',
                                         stock_code='005930',account_id='ifrs-full_Revenue'))[1]

    result = read('2025-08-14')
    [fact] = result['items']
    assert (fact['thstrm_amount'],fact['thstrm_add_amount'],fact['frmtrm_amount'])==('0','123','')
    assert fact['statement_scope']=='CFS' and fact['source_url'].endswith(fields['rcept_no'])
    assert read('2025-08-13')['status']=='after_research_cutoff'
    assert 'fixture-key' not in str(result)


def test_opendart_uses_verified_hynix_company_code_and_reports_unknown_directory_timeout(monkeypatch):
    from sec_agent.agent_runtime.korean_disclosures import korean_financial_tool

    monkeypatch.setenv('OPENDART_API_KEY','fixture-key')
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith('/corpCode.xml'):
            raise httpx.ReadTimeout('directory download timed out')
        corp = request.url.params['corp_code']
        assert corp=='00164779'
        return httpx.Response(200,json={'status':'000','list':[{
            'corp_code':corp,'bsns_year':'2024','reprt_code':'11011','rcept_no':'20250319000665',
            'sj_div':'BS','account_id':'ifrs-full_Assets','thstrm_amount':'119855209000000','currency':'KRW'}]})

    async def run(stock):
        tool=korean_financial_tool(research_as_of='2026-12-10',transport=httpx.MockTransport(handler)).tool
        return (await tool.coroutine(stock_code=stock,fiscal_year=2024,report='annual',scope='CFS'))[1]

    proven = asyncio.run(run('000660'))
    assert proven['items'][0]['corp_code']=='00164779' and seen==['/api/fnlttSinglAcntAll.json']
    failed = asyncio.run(run('003550'))
    assert failed['status']=='provider_unavailable' and failed['failed_stage']=='issuer_directory'
    assert failed['error_type']=='ReadTimeout' and 'fixture-key' not in str(failed)


def test_twse_financial_snapshot_does_not_substitute_period_or_vintage():
    row = {'出表日期':'1151210','年度':'115','季別':'3','公司代號':'2330','公司名稱':'台積電','營業收入':'100.00'}

    def handler(request):
        assert request.url.path.endswith('t187ap06_L_ci')
        return httpx.Response(200, json=[{**row,'公司代號':'1000'}, row])

    def read(cutoff, period):
        return asyncio.run(provider(handler,research_as_of=cutoff)(
            source='twse_financial_snapshot',identifier='2330',period=period,query='income'))[1]

    assert read('2026-12-10','2026-Q3')['items'][0]['raw_provider_fields']['營業收入']=='100.00'
    unavailable = read('2026-12-10','2026-Q2')
    assert unavailable['status']=='requested_snapshot_unavailable'
    assert 'raw_provider_fields' not in unavailable['items'][0]
    assert read('2026-12-09','2026-Q3')['status']=='historical_vintage_unverified'


def _sec_submissions(form, accession='0000000102-24-000001', report='2024-03-31',
                     filed='2024-05-15', primary='main.htm'):
    recent = {key: [value] for key, value in zip(
        ('accessionNumber', 'form', 'reportDate', 'filingDate', 'primaryDocument'),
        (accession, form, report, filed, primary), strict=True)}
    return httpx.Response(200, json={'cik': 102, 'filings': {'recent': recent, 'files': []}})


def _sec_index(form, body='', accession='0000000102-24-000001', report='2024-03-31', filed='2024-05-15'):
    return httpx.Response(200, html=(
        f'<title>EDGAR Filing Documents for {accession}</title>Form {form} - Filing '
        f'<div class="infoHead">Filing Date</div><div>{filed}</div>'
        f'<div class="infoHead">Period of Report</div><div>{report}</div>'
        '<table class="tableFile">' + body + '</table>'))


def _sec_file(filename, kind):
    return f'<tr><td>2</td><td>description</td><td><a href="{filename}">FILE</a></td><td>{kind}</td></tr>'


def test_sedar_miss_keeps_sec_pdf_and_requested_jurisdiction_distinct(monkeypatch, tmp_path):
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from sec_agent.agent_runtime.financial_query_routing import _financial_request
    from sec_agent.agent_runtime.source_evidence_progress import source_need_status

    key = tmp_path / 'test-key'
    key.write_text('financialfilings-test-key')
    monkeypatch.setenv('FIN_FINANCIALFILINGS_KEY_FILE', str(key))
    monkeypatch.setenv('FIN_SEDAR_VERIFIED_REPORTS_DIR', str(tmp_path))
    buffer = BytesIO()
    pdf = Canvas(buffer)
    pdf.drawString(70, 720, 'Example Canadian Bank Annual Report 2024')
    pdf.showPage()
    pdf.drawString(70, 720, "Management's Discussion and Analysis")
    pdf.drawString(70, 700, 'For the year ended December 31, 2024')
    pdf.save()

    filing = '0000000102-25-000001'
    exhibit = '0000000102-25-000002'
    amendment = '0000000102-25-000003'
    old = '0000000102-24-000004'
    company = {'id': 89, 'name': 'Example Canadian Bank', 'country_code': 'CA'}
    sec_calls = []
    data = {
        'accessionNumber': [filing, exhibit, amendment, old], 'form': ['40-F', '6-K', '40-F/A', '6-K'],
        'reportDate': ['2024-12-31', '2025-03-01', '2024-12-31', '2024-03-01'],
        'filingDate': ['2025-03-01', '2025-03-01', '2025-03-02', '2024-03-01'],
        'primaryDocument': ['main.htm'] * 4,
    }

    def upstream(request):
        path = request.url.path
        if request.url.host == 'api.financialreports.eu':
            assert request.headers['X-API-Key'] == 'financialfilings-test-key'
            return httpx.Response(200, json={'results': [company] if path == '/companies/' else []})
        sec_calls.append(path)
        assert 'X-API-Key' not in request.headers
        if path == '/files/company_tickers.json':
            return httpx.Response(200, json={'0': {'title': 'EXAMPLE CANADIAN BANK /CAN/', 'cik_str': 102}})
        if path == '/submissions/CIK0000000102.json':
            return httpx.Response(200, json={'cik': 102, 'filings': {'recent': data, 'files': []}})
        if path.endswith(f'{exhibit}-index.htm'):
            return _sec_index('6-K', _sec_file('report.pdf', 'EX-99.1'), exhibit, '2025-03-01', '2025-03-01')
        assert path.endswith('/report.pdf')
        return httpx.Response(200, content=buffer.getvalue())

    question = "Find Example Canadian Bank's original annual report in SEDAR+ for the year ended December 31, 2024."
    read = provider(upstream, sec_user_agent='FinSight fixture', research_as_of='2025-03-03')
    args = _financial_request(question)[1]
    _, result = asyncio.run(read(**args))
    assert result['status'] == 'official_alternative_read' and result['source'] == 'sec_edgar'
    assert result['requested_source_status'] == 'no_matching_sedar_filing_from_provider'
    assert source_need_status(result)['status'] == 'official_alternative_read'
    [report] = result['items']
    assert report['page'] == 2 and report['sec_exhibit_accession'] == exhibit
    assert report['sec_40f_amendments_observed'][0]['sec_accession'] == amendment
    assert report['official_public_document_id'] is None and report['writer_citable']
    args_readback = {**report['readback']['arguments'], 'page': 1}
    _, readback = asyncio.run(read(**args_readback))
    assert readback['items'][0]['original_sha256'] == report['original_sha256']
    assert readback['items'][0]['page'] == 1

    sec_calls.clear()
    strict = _financial_request(question.replace('in SEDAR+', 'in SEDAR+ only'))[1]
    _, withheld = asyncio.run(read(**strict))
    assert withheld['status'] == 'no_matching_sedar_filing_from_provider' and not sec_calls
    monkeypatch.setenv('FIN_FINANCIALFILINGS_KEY_FILE', str(tmp_path / 'missing'))
    _, blocked = asyncio.run(read(**strict))
    assert blocked['status'] == 'authorized_distribution_access_required' and not sec_calls
    _, allowed = asyncio.run(read(**args))
    assert allowed['status'] == 'official_alternative_read'
    assert allowed['requested_source_status'] == 'authorized_distribution_access_required'


def test_large_issuer_submission_directory_is_not_an_empty_filing():
    from datetime import date
    from sec_agent.research_foundation.sec_financial_records import submissions
    async def fetch(url, max_bytes):
        data = _sec_submissions('8-K').content + b' ' * 4_000_000
        assert len(data) <= max_bytes <= 16_000_000
        return data
    status, rows = asyncio.run(submissions(fetch, "0000000102", {"8-K"}, "2024", "", date(2025, 1, 1)))
    assert rows and rows[0]["form"] == "8-K"


def test_sec_filing_index_binds_primary_and_exhibits_to_accession():
    def upstream(request):
        if request.url.host == 'data.sec.gov':
            assert request.url.path == '/submissions/CIK0000000102.json'
            return _sec_submissions('8-K')
        assert request.url.path.endswith('0000000102-24-000001-index.htm')
        return _sec_index('8-K', _sec_file('event.htm', 'EX-99.1')
                          + _sec_file('https://unrelated.example/wrong.htm', 'EX-99.2'))
    _, result = asyncio.run(provider(upstream,sec_user_agent='FinSight fixture')(
        source='sec_filings', identifier='102', query='8-K', period='2024-03-31'))
    [filing] = result['items']
    assert filing['report_date'] == '2024-03-31' and filing['filing_date'] == '2024-05-15'
    assert filing['primary_document_url'].endswith('/000000010224000001/main.htm')
    assert [doc['document_type'] for doc in filing['documents']] == ['EX-99.1']
    assert all(receipt.get('sha256') for receipt in result['receipts'])


def test_sec_financial_tag_preserves_unit_and_exact_duration():
    from datetime import date

    old = {'end':'2024-03-31', 'start':'2024-01-01', 'val':9, 'accn':'0000000102-24-000001',
           'filed':'2024-05-15', 'form':'10-Q'}
    def upstream(request):
        assert request.url.path.endswith('/CIK0000000102/us-gaap/Revenue.json')
        return httpx.Response(200, json={'cik':102,'tag':'Revenue','taxonomy':'us-gaap',
            'units':{'USD':[old, {**old,'start':'2023-01-01','val':23}, {**old,'filed':'2025-01-01','val':1}],
                     'CAD':[old]}})
    _, result = asyncio.run(provider(upstream,sec_user_agent='FinSight fixture',research_as_of='2024-08-01')(
        source='sec_companyfacts',identifier='102',query='Revenue',period='2024-03-31',
        period_start=date(2024,1,1),unit='USD'))
    [item] = result['items']
    assert (item['value'], item['unit'], item['period_start'], item['period_end']) == (9,'USD','2024-01-01','2024-03-31')
    assert item['source_url'].endswith('/0000000102-24-000001-index.htm')


def test_sec_13f_reads_raw_information_table_and_filters_cusip():
    def upstream(request):
        if 'submissions' in request.url.path:
            return _sec_submissions('13F-HR')
        if request.url.path.endswith('-index.htm'):
            return _sec_index('13F-HR', _sec_file('xsl/test.xml', 'INFORMATION TABLE')
                              + _sec_file('test.xml', 'INFORMATION TABLE'))
        assert request.url.path.endswith('/000000010224000001/test.xml')
        return httpx.Response(200, text="""<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
        <infoTable><nameOfIssuer>Test A</nameOfIssuer><cusip>123456789</cusip><value>12</value>
        <shrsOrPrnAmt><sshPrnamt>2</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
        <infoTable><nameOfIssuer>Test B</nameOfIssuer><cusip>000000001</cusip><value>34</value></infoTable></informationTable>""")
    call = provider(upstream,sec_user_agent='FinSight fixture')
    _, directory = asyncio.run(call(source='sec_filings',identifier='102',period='2024-03-31',query='13F-HR'))
    request = directory['items'][0]['positions_request']
    assert request['accession'] == directory['items'][0]['accession']
    _, result = asyncio.run(call(**request,security_id='000000001'))
    [item] = result['items']
    assert (item['cusip'], item['market_value_usd'], item['reported_value_scale'], item['source_row']) == (
        '000000001', '34', 1, 2)


def test_sec_ifrs_preserves_requested_taxonomy_and_currency():
    def upstream(request):
        assert request.url.path.endswith('/ifrs-full/Revenue.json')
        return httpx.Response(200,json={'cik':102,'tag':'Revenue','taxonomy':'ifrs-full',
            'units':{'TWD':[{'end':'2024-03-31','val':27,'accn':'0000000102-24-000001','filed':'2024-05-15'}]}})
    _, result = asyncio.run(provider(upstream,sec_user_agent='FinSight fixture')(
        source='sec_companyfacts',identifier='102',query='ifrs-full:Revenue',period='2024-03-31',unit='TWD'))
    assert [(r['value'],r['taxonomy'],r['unit']) for r in result['items']] == [(27,'ifrs-full','TWD')]


def test_sec_nport_selects_exact_series_and_keeps_balance_unit_separate():
    def upstream(request):
        if request.url.path.endswith('company_tickers_mf.json'):
            return httpx.Response(200,json={'fields':['cik','seriesId','classId','symbol'],
                'data':[[102,'S000000001','C000000001','EXB']]})
        if 'submissions' in request.url.path:
            return _sec_submissions('NPORT-P', primary='primary_doc.xml')
        if request.url.path.endswith('-index.htm'):
            return _sec_index('NPORT-P', _sec_file('primary_doc.xml','NPORT-P') + '<tr><td>Series S000000001</td></tr>')
        return httpx.Response(200,text="""<edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><formData>
        <genInfo><regCik>102</regCik><seriesId>S000000001</seriesId><repPdDate>2024-03-31</repPdDate></genInfo>
        <fundInfo><netAssets>901.45</netAssets></fundInfo>
        <invstOrSecs><invstOrSec><name>Example</name><cusip>000000001</cusip><balance>55.00</balance>
        <units>PA</units><curCd>EUR</curCd><valUSD>65.005</valUSD><pctVal>5.5</pctVal></invstOrSec></invstOrSecs>
        </formData></edgarSubmission>""")
    run = provider(upstream,sec_user_agent='FinSight fixture')
    _, result = asyncio.run(run(source='sec_nport',identifier='EXB',period='2024-03-31'))
    [item] = result['items']
    assert (item['series_id'], item['denomination_currency'], item['balance_unit'],
            item['market_value_usd'], item['net_asset_pct'], item['fund_net_assets_usd']) == (
            'S000000001', 'EUR', 'PA', '65.005', '5.5', '901.45')
    _, mismatch = asyncio.run(run(source='sec_nport',identifier='102',series_id='S000000002',period='2024-03-31'))
    assert mismatch['status'] == 'no_matching_returned_record' and not mismatch['items']


@pytest.mark.parametrize("code,language", [("F11", "zh"), ("FE6", "en")])
def test_mops_edition_and_cutoff(code, language):
    from datetime import date
    from sec_agent.research_foundation.twse_annual_reports import annual_report_rows, MopsResponseError
    label = ("英文版-" if language == "en" else "") + "股東會年報(股東會後修訂本)"
    f = f"2024_1234_20250505{code}.pdf"
    link = f"""<a href='javascript:readfile2("F","1234","{f}");'>{f}</a>"""
    row = ("1234", "113 年", "", "", "", label, "", link, "1", "114/08/09 00:00:00")
    html = '<table><tr><td>證券代號 資料年度 電子檔案 上傳日期</td></tr><tr>' + ''.join(
        f'<td>{value}</td>' for value in row) + '</tr></table>'
    assert not annual_report_rows(html.encode("big5"), "1234", 2024, date(2025, 8, 8))
    item, = annual_report_rows(html.encode("big5"), "1234", 2024, date(2025, 8, 9))
    assert item["edition"] == "post_meeting_revision" and item["language"] == language
    with pytest.raises(MopsResponseError):
        annual_report_rows(html.replace(label, "股東會年報").encode("big5"), "1234", 2024, date(2025, 9, 1))


def test_mops_report_year_and_filing_timestamp_are_separate():
    filename = '2024_2330_20250603F04.pdf'
    def upstream(request):
        assert request.url.host == 'doc.twse.com.tw'
        if request.url.params['step'] == '1':
            assert request.url.params['year'] == '114'
            values = ('2330','113 年','股東會相關資料','','常會','股東會年報','','', '1400','114/05/15 15:50:24')
            cells = [f'<td>{value}</td>' for value in values]
            cells[7] = f"""<td><a href='javascript:readfile2("F","2330","{filename}");'>{filename}</a></td>"""
            body = '<table><tr><td>證券代號 資料年度 電子檔案 上傳日期</td></tr><tr>' + ''.join(cells) + '</tr></table>'
            return httpx.Response(200, content=body.encode('big5'))
        assert request.url.params['filename'] == filename
        return httpx.Response(200, html='<a href="/pdf/2024_2330_20250603F04_20261209_160000.pdf">download</a>')
    _, result = asyncio.run(provider(upstream,research_as_of='2026-06-01')(
        source='twse_annual_reports',identifier='2330',period='2024',query='zh'))
    [item] = result['items']
    assert item['report_year'] == 2024 and item['meeting_year'] == 2025
    assert item['published_at'] == '2025-05-15T15:50:24+08:00'
    assert item['temporary_pdf_url'] and item['source_url'].endswith('_20261209_160000.pdf')


def test_aktools_dated_cninfo_is_publisher_navigation_by_exact_issuer():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.public_data import public_data_tool

    class Sidecar:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def call_tool(self, name, args):
            assert name == 'get_data' and args['params']['symbol'] == '002594'
            return SimpleNamespace(is_error=False, structured_content={'rows': [
                {'代码':'002594', '简称':'比亚迪', '公告标题':'年度报告', '公告时间':'2025-03-25T00:00:00',
                 '公告链接':'http://www.cninfo.com.cn/new/disclosure/detail?stockCode=002594&announcementId=1222881496&announcementTime=2025-03-25'}]})

    tool = public_data_tool(research_as_of='2025-05-01', client_factory=Sidecar).tool.coroutine
    req = {'operation':'data','interface':'stock_zh_a_disclosure_report_cninfo'}
    args = {'symbol':'002594','market':'沪深京','start_date':'20250301','end_date':'20250401','category':'年报'}
    _, result = asyncio.run(tool(**req, parameters=args))
    [record] = result['financial_records']
    assert record['source_url'].startswith('https://www.cninfo.com.cn/new/disclosure/detail?')
    assert record['announcement_id'] == '1222881496' and record['filing_date'] == '2025-03-25'
    assert result['result']['role'] == 'dated_disclosure_locators' and result['writer_citable'] is False
    _, result = asyncio.run(tool(**req, parameters={**args,'end_date':'20250502'}))
    assert result['status'] == 'historical_vintage_unverified'


def test_aktools_distinguishes_fund_nav_and_exchange_bond_ohlcv():
    from sec_agent.research_foundation.aktools_financial_records import normalized_aktools_records

    [nav] = normalized_aktools_records('fund_open_fund_info_em', {'symbol':'000001','indicator':'单位净值走势'},
                                      {'rows':[{'净值日期':'2024-03-31T00:00:00','单位净值':1.2501}]})
    [bond] = normalized_aktools_records('bond_zh_hs_cov_daily', {'symbol':'sh113052'}, {'rows':[
        {'date':'2024-03-31','open':100,'high':102,'low':99,'close':101,'volume':8}]})
    assert nav['unit_nav'] == '1.2501' and 'close' not in nav
    assert bond['record_role'] == 'exchange_bond_daily_bar' and bond['market'] == 'XSHG'
    assert bond['close'] == '101' and bond['volume_unit'] is None


def test_cninfo_exact_announcement_uses_publisher_attachment():
    def upstream(request):
        assert request.method == 'POST' and request.url.host == 'www.cninfo.com.cn'
        assert request.url.params['announceId'] == '1222881496'
        return httpx.Response(200, json={'announcement': {
            'announcementId':'1222881496','announcementTitle':'2024年年度报告',
            'secCode':'002594','adjunctUrl':'finalpage/2025-03-25/1222881496.PDF',
            'announcementTime':1742832000000}})
    run = provider(upstream, research_as_of='2025-05-01')
    _, result = asyncio.run(run(source='cninfo_announcements',identifier='1222881496',query='002594',period='2025-03-25'))
    [record] = result['items']
    assert record['source_url'] == 'https://static.cninfo.com.cn/finalpage/2025-03-25/1222881496.PDF'
    assert record['issuer_code'] == '002594'
    _, mismatch = asyncio.run(run(source='cninfo_announcements',identifier='1222881496',query='000001'))
    assert mismatch['status'] == 'provider_response_invalid' and not mismatch['items']


@pytest.mark.parametrize('value,expected',[
    ({"date-parts":[[2020,1,1]]}, 'ok'),
    ({"date-parts":[[2020]]},'publication_cutoff_unverified'),
    ({"date-parts":[[2020,1,3]]},'publication_cutoff_unverified'),
    ({"date-parts":[[2019,2,30]]},'publication_cutoff_unverified'),
])
def test_crossref_preserves_publication_precision(value, expected):
    def upstream(request):
        assert str(request.url)=='https://api.crossref.org/works/10.1234/paper'
        return httpx.Response(200,json={'message':{'DOI':'10.1234/paper','title':['Paper'],'published':value}})
    _, response = asyncio.run(provider(upstream,research_as_of='2020-01-02')(source='crossref',identifier='10.1234/paper'))
    assert response['status']==expected
    assert response['writer_citable'] is False
    assert len(response['receipts'][0]['sha256'])==64


@pytest.mark.parametrize('name', ['world_bank','treasury_auctions','un_comtrade','usaspending','eia_860m','bls_series'])
def test_future_vintage_does_not_dispatch(name):
    def upstream(_):
        pytest.fail('Historical point-in-time guard dispatched a current snapshot')
    _, response=asyncio.run(provider(upstream,research_as_of='2020-01-01')(source=name,identifier='1'))
    assert response['status']=='historical_vintage_unverified'
    assert not response['items'] and not response['receipts']


def test_trial_updates_after_cutoff_are_not_exposed():
    def upstream(_):
        return httpx.Response(200,json={'protocolSection':{
            'identificationModule':{'nctId':'NCT03574597','briefTitle':'New title'},
            'statusModule':{'studyFirstPostDateStruct':{'date':'2018-05-29'},
                         'lastUpdatePostDateStruct':{'date':'2021-01-01'},'overallStatus':'COMPLETED'}}})
    _, response=asyncio.run(provider(upstream,research_as_of='2020-01-01')(source='clinical_trials',identifier='NCT03574597'))
    assert response['status']=='historical_vintage_unverified'
    assert response['items']==[{'nct_id':'NCT03574597','source_url':'https://clinicaltrials.gov/study/NCT03574597',
                                'first_posted':'2018-05-29','last_update_posted':'2021-01-01'}]


def test_auction_reopenings_page_by_auction_date():
    records = [dict(cusip='91282CJL6', auction_date=day, issue_date='2024-01-03')
               for day in ('2024-01-02','2023-12-29','2023-11-27')]
    def get(period='', offset=0, count=3):
        def upstream(request):
            assert int(request.url.params['page[size]']) > 2
            return httpx.Response(200,json=dict(data=records,meta={'total-count':count}))
        return asyncio.run(provider(upstream)(source='treasury_auctions',identifier='91282CJL6',
                                             period=period,limit=2,offset=offset))[1]
    first = get()
    assert first['total_matches']==3 and first['next_offset']==2
    last = get(offset=first['next_offset'])
    assert first['items']+last['items']==records and last['next_offset'] is None
    assert get('2023')['items']==records[1:]
    assert get('2023-12-29')['items']==records[1:2]
    assert get('2024-01-03')['total_matches']==0
    assert get('2023-02-29')['status']=='invalid_parameters'
    assert get(offset=3)['status']=='offset_out_of_range'
    assert get(count=4)['status']=='provider_response_invalid'


def test_treasury_does_not_accept_a_different_cusip():
    def upstream(request):
        assert 'cusip:eq:91282CJL6' in request.url.params['filter']
        return httpx.Response(200,json={'data':[{'cusip':'91282CXX3','auction_date':'2020-01-01'}]})
    _, response=asyncio.run(provider(upstream)(source='treasury_auctions',identifier='91282CJL6'))
    assert response['status']=='provider_response_invalid'
    assert not response['items']


def test_provider_date_failure_is_not_a_parameter_error():
    def upstream(_):
        return httpx.Response(200, json={'data':[{'cusip':'91282CJL6','auction_date':'2023-02-30'}]})
    _, response = asyncio.run(provider(upstream)(source='treasury_auctions', identifier='91282CJL6'))
    assert response['status'] == 'provider_response_invalid'


def test_world_bank_binds_country_series_year_and_revision():
    def upstream(request):
        assert request.url.host == 'api.worldbank.org'
        assert request.url.path.endswith('/country/USA/indicator/NY.GDP.MKTP.CD')
        assert request.url.params['date'] == '2024'
        return httpx.Response(200, json=[{'total':1, 'lastupdated':'2025-06-01'}, [
            {'countryiso3code':'USA', 'indicator':{'id':'NY.GDP.MKTP.CD'}, 'date':'2024', 'value':123},
        ]])
    _, response = asyncio.run(provider(upstream)(
        source='world_bank', country='USA', identifier='NY.GDP.MKTP.CD', period='2024'))
    assert response['status'] == 'ok'
    assert response['items'][0]['provider_last_updated'] == '2025-06-01'
    assert response['items'][0]['value'] == 123
    assert response['numeric_fact_authority'] is False


def test_github_exact_release_and_no_edited_historical_body():
    def upstream(request):
        assert request.url.path == '/repos/pytorch/pytorch/releases/tags/v2.6.0'
        return httpx.Response(200,json={'id':42,'tag_name':'v2.6.0','draft':False,'body':'Release notes',
            'created_at':'2025-01-15T00:00:00Z','published_at':'2025-01-26T00:00:00Z',
            'url':'https://api.github.com/repos/pytorch/pytorch/releases/42',
            'html_url':'https://github.com/pytorch/pytorch/releases/tag/v2.6.0'})
    args = {'source':'github_public','query':'pytorch/pytorch','identifier':'v2.6.0'}
    _, current = asyncio.run(provider(upstream)(**args))
    _, past = asyncio.run(provider(upstream,research_as_of='2025-02-01')(**args))
    assert current['status'] == 'ok' and current['items'][0]['body'] == 'Release notes'
    assert past['status'] == 'historical_vintage_unverified' and 'body' not in past['items'][0]


def test_github_rate_limit_uses_exact_public_release():
    def upstream(request):
        if request.url.host == 'api.github.com':
            return httpx.Response(403, headers={'X-RateLimit-Remaining':'0'})
        assert str(request.url) == 'https://github.com/pytorch/pytorch/releases/tag/v2.6.0'
        return httpx.Response(200, html="""<html>
            <meta property="og:url" content="/pytorch/pytorch/releases/tag/v2.6.0">
            <meta property="og:title" content="PyTorch 2.6.0">
            <relative-time datetime="2025-01-29T17:18:54Z"></relative-time>
            <div class="markdown-body">Conda distribution policy</div>
        </html>""")
    _, result = asyncio.run(provider(upstream)(
        source='github_public',query='pytorch/pytorch',identifier='v2.6.0'))
    assert result['status'] == 'ok' and result['receipts'][0]['rate_limited'] is True
    assert result['items'][0]['read_method'] == 'official_public_page'
    assert result['items'][0]['body'] == 'Conda distribution policy'


def test_bls_page_boundary_retains_earliest_months():
    def upstream(request):
        return httpx.Response(200, json={'status':'REQUEST_SUCCEEDED','Results':{'series':[{
            'seriesID':'LNS14000000','data':[dict(year='2024', period=f'M{n:02}', value=str(n))
                                            for n in range(12, 0, -1)]}]}})
    args = dict(source='bls_series',identifier='LNS14000000',period='2024')
    _, first = asyncio.run(provider(upstream)(**args))
    assert first['total_matches'] == 12 and first['next_offset'] == len(first['items']) == 10
    _, second = asyncio.run(provider(upstream)(**args, offset=first['next_offset']))
    assert second['next_offset'] is None and [i['period'] for i in second['items']] == ['M02','M01']
    _, out = asyncio.run(provider(upstream)(**args, offset=12))
    assert out['status'] == 'offset_out_of_range' and out['total_matches'] == 12


def test_github_shared_number_is_not_user_feedback():
    row = dict(id=7, number=12, title='Change', created_at='2024-01-01T00:00:00Z',
               url='https://api.github.com/repos/org/lib/issues/12',
               html_url='https://github.com/org/lib/pull/12', pull_request={'merged_at': None})
    def get():
        _, data = asyncio.run(provider(lambda _:httpx.Response(200,json=row))(
            source='github_public',query='org/lib',identifier='#12'))
        return data
    assert get()['items'][0]['record_type'] == 'pull_request'
    row['html_url'] = 'https://github.com/org/lib/issues/12'
    assert get()['status'] == 'provider_response_invalid'
    del row['pull_request']
    assert get()['items'][0]['record_type'] == 'issue'


def test_rate_limited_issue_only_follows_verified_same_repo_pull():
    location = '/org/lib/pull/12'
    def upstream(request):
        if request.url.host == 'api.github.com':
            return httpx.Response(403, headers={'x-ratelimit-remaining':'0'})
        if request.url.path == '/org/lib/issues/12':
            return httpx.Response(302, headers={'location':location})
        assert str(request.url) == 'https://github.com/org/lib/pull/12'
        return httpx.Response(200,text="""<html><head>
        <meta property="og:url" content="https://github.com/org/lib/pull/12"></head>
        <script data-target="react-app.embeddedData">{"payload":{"pullRequestsLayoutRoute":{
          "pullRequest":{"number":12,"id":22,"title":"Proposal","state":"CLOSED",
          "createdTime":"2024-05-02","mergedTime":null}}}}</script>
        <div id="pullrequest-22"><div class="comment-body">Initial text</div></div>
        <div class="comment-body">Different comment</div></html>""")
    def get():
        return asyncio.run(provider(upstream)(source='github_public',query='org/lib',identifier='#12'))[1]
    item, = get()['items']
    assert item['record_type'] == 'pull_request' and item['body'] == 'Initial text'
    location = 'https://example.org/org/lib/pull/12'
    assert get()['status'] == 'provider_unavailable'


def test_github_closure_requires_an_event_or_native_timestamp():
    from datetime import date
    from sec_agent.agent_runtime.official_research import _closure
    cutoff = date(2025,1,2)
    row = dict(state='CLOSED',updatedAt='2024-12-31T00:00:00Z')
    assert 'closed_at' not in _closure(row,cutoff)
    closed = '2024-04-01T00:00:00Z'
    edges = [dict(node=dict(__typename='ClosedEvent',createdAt=closed,stateReason='COMPLETED')),
             dict(node=dict(__typename='ReferencedEvent',createdAt=row['updatedAt']))]
    row.update(timelineItems=dict(pageInfo=dict(hasNextPage=True),edges=edges))
    assert 'closed_at' not in _closure(row,cutoff)
    row['timelineItems']['pageInfo']['hasNextPage']=False
    assert _closure(row,cutoff)['closed_at']==closed
    edges.append(dict(node=dict(__typename='ReopenedEvent')))
    assert 'closed_at' not in _closure(row,cutoff)
    for field in ['closedAt','closed_at','closedTime']:
        assert _closure({**row,field:closed},cutoff)['closed_at']==closed
        assert 'closed_at' not in _closure({**row,field:closed},date(2024,3,30))
        assert not _closure({**row,field:closed,'state':'OPEN'},cutoff)


def test_award_totals_label_scope_and_preserve_zero():
    key = 'CONT_AWARD_67890'
    row = dict(generated_unique_award_id=key, total_obligation=0, total_outlay=None)
    _, data = asyncio.run(provider(lambda _:httpx.Response(200,json=row))(source='usaspending',identifier=key))
    item = data['items'][0]
    assert item['total_obligation'] == 0 and item['total_outlay'] is None
    assert item['currency'] == 'USD' and 'cumulative' in item['amount_scope']


def test_manager_and_held_issuer_have_distinct_roles():
    from sec_agent.agent_runtime.financial_query_routing import _financial_request
    for manager, stock, date in [('Pacific Partners','Test Inc','2023-03-31'),
                                 ('Example Trust','Tech PLC','2025-06-30')]:
        _, args = _financial_request(f'{manager} 13F-HR {date} {stock} shares', manager)
        assert args == dict(source='sec_filings', identifier=manager, period=date, query='13F-HR,13F-HR/A')
    for query in ('Other Manager 13F-HR 2024-12-31 Test shares',
                  'Pacific 13F-HR filed 2024-12-31 Test shares',
                  'Pacific 13F-HR 2024-12-31 and 2023-12-31 Test shares'):
        assert _financial_request(query, 'Pacific') is None


def test_public_reads_only_retry_pre_response_connections():
    from sec_agent.agent_runtime.conversation_web import public_web_request_feedback
    url = 'https://example.org/doc.xml'
    feedback = public_web_request_feedback(dict(operation='read',query=url))
    assert feedback['read_options'] == [dict(tool='read_public_source',operation='search',query=url)]
    assert not feedback['request_dispatched']
    calls = []
    def upstream(request):
        calls.append(str(request.url))
        if len(calls)==1:
            raise httpx.ConnectError('connection test', request=request)
        return httpx.Response(404)
    _, actual = asyncio.run(provider(upstream,sec_user_agent='FinSight fixture')(
        source='sec_companyfacts',identifier='102',period='2024-03-31',query='GrossProfit'))
    assert calls == [calls[0]] * 2
    assert actual['status']=='concept_endpoint_not_found'
    assert actual['receipts'][0]['connection_failure']=='ConnectError'


def test_catalog_offset_reaches_every_archive():
    links = ''.join(f'<a href="/files/dera/data/form-n-port-data-sets/{q}_nport.zip">{q}</a>'
                    for q in ['2025q3','2025q2','2025q1'])
    def upstream(_):
        return httpx.Response(200, html=links)
    call = provider(upstream, sec_user_agent='FinSight Research test@example.org')
    a = asyncio.run(call(source='sec_nport', limit=2))[1]
    b = asyncio.run(call(source='sec_nport', offset=2, limit=2))[1]
    assert (a['total_matches'], a['next_offset'], b['next_offset']) == (3, 2, None)
    assert [r['title'] for r in a['items']+b['items']] == ['2025q3','2025q2','2025q1']


def test_search_cursor_consumes_filtered_rows_and_checks_native_page():
    import json
    def upstream(request):
        if request.method == 'POST':
            page = json.loads(request.content)['page']
            return httpx.Response(200, json={'page_metadata':{'page':page, 'hasNext':page==1},
                'results':[{'generated_internal_id':f'CONT_AWARD_123{page}'}]})
        assert request.url.params['sort']=='score' and request.url.params['cursor']=='*'
        return httpx.Response(200,json={'message':{'total-results':2,'items':[
            {'DOI':'10.1111/undated'},{'DOI':'10.1111/paper','published':{'date-parts':[[2021,2,3]]}}]}})
    call = provider(upstream)
    first = asyncio.run(call(source='crossref',query='papers',limit=1))[1]
    assert first['items']==[] and first['next_offset']==1 and first['status']=='page_filtered'
    assert first['provider_total']==2 and first['filtered_out']==1
    assert asyncio.run(call(source='crossref',query='papers',offset=1,limit=1))[1]['next_offset'] is None
    args = dict(source='usaspending',query='A',period='2024-01-01/2024-12-31',limit=1)
    a = asyncio.run(call(**args))[1]
    b = asyncio.run(call(**args,offset=1))[1]
    assert a['next_offset']==1 and b['next_offset'] is None and a['items']!=b['items']
    assert asyncio.run(call(**{**args,'limit':2},offset=1))[1]['status']=='invalid_parameters'


def test_public_bls_decade_and_monthly_trade_reporting_scope():
    def upstream(request):
        if 'bls.gov' in request.url.host:
            return httpx.Response(200,json={'status':'REQUEST_SUCCEEDED','Results':{'series':[{
                'seriesID':'LNS14000000','data':[dict(year=str(y),period='M02',value='3') for y in range(2015,2025)]}]}})
        assert '/C/M/HS' in request.url.path
        return httpx.Response(200,json={'count':1,'data':[dict(period='202405',reporterCode=156,
            partnerCode=0,cmdCode='8542',flowCode='X',partner2Code=0,customsCode='C00',motCode=0,
            freqCode='M',isQtyEstimated=True,classificationCode='H6',primaryValue=4)]})
    call=provider(upstream)
    args=dict(source='bls_series',identifier='LNS14000000')
    assert asyncio.run(call(**args,period='2015:2024'))[1]['total_matches']==10
    assert asyncio.run(call(**args,period='2014:2024'))[1]['status']=='invalid_parameters'
    args=dict(source='un_comtrade',identifier='8542',country='156',flow='X')
    r=asyncio.run(call(**args,period='2024-05'))[1]
    assert r['items'][0]['isQtyEstimated'] and r['items'][0]['freqCode']=='M'
    assert asyncio.run(call(**args,period='2024-06'))[1]['status']=='provider_response_invalid'
    assert asyncio.run(call(**args,period='2024-13'))[1]['status']=='invalid_parameters'


def test_aktools_menu_can_continue_and_distinguishes_upstream_cap():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.public_data import public_data_tool
    class Sidecar:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def call_tool(self,name,args):
            return SimpleNamespace(is_error=False,structured_content={'total':int(args['keyword']),
                'items':[{'name':str(i)} for i in range(3)]})
    call=public_data_tool(client_factory=Sidecar).tool.coroutine
    def read(q,off):
        return asyncio.run(call(operation='search',query=q,limit=2,offset=off))[1]
    assert read('3',0)['next_offset']==2
    last=read('3',2)
    assert last['result']['items']==[{'name':'2'}] and last['next_offset'] is None
    assert read('3',4)['status']=='offset_out_of_range'
    assert read('4',2)['upstream_truncated'] is True and read('4',2)['next_offset'] is None
    hits=[]
    class Native(Sidecar):
        async def call_tool(self,name,args):
            hits.append(name)
            if name=='search_interfaces':
                return await super().call_tool(name,args)
            assert args['name']=='search'
            return SimpleNamespace(is_error=False,structured_content=dict(name='search',total_rows=4,
                truncated=False,offset=0,rows=[{'接口名':'item'+str(i)} for i in range(4)]))
    class Aligned(Native):
        async def call_tool(self,name,args):
            result=await super().call_tool(name,args)
            if name=='search_interfaces':
                result.structured_content['items']=[{'name':'item'+str(i)} for i in range(3)]
            return result
    call=public_data_tool(client_factory=Native).tool.coroutine
    assert read('4',0)['upstream_truncated']
    hits.clear()
    call=public_data_tool(client_factory=Aligned).tool.coroutine
    assert read('4',0)['available_rows']==4
    assert read('4',2)['result']['items'][-1]['name']=='item3'
    assert hits==['search_interfaces','get_data']


def test_bls_snapshot_is_grant_and_period_bound():
    calls=[]
    def upstream(request):
        calls.append(1)
        year = request.url.params['startyear']
        return httpx.Response(200,json={'status':'REQUEST_SUCCEEDED','Results':{'series':[{
            'seriesID':'LNS14000000','data':[dict(year=year,period='M01',value='3'),
                                             dict(year=year,period='M02',value=str(len(calls)))]}]}})
    call = provider(upstream)
    a=dict(source='bls_series',identifier='LNS14000000',period='2024',limit=1)
    first=asyncio.run(call(**a))[1]
    second=asyncio.run(call(**a,offset=1))[1]
    assert second['reused_snapshot'] and first['receipts']==second['receipts'] and len(calls)==1
    assert not asyncio.run(call(**{**a,'period':'2023'},offset=1))[1]['reused_snapshot']
    assert not asyncio.run(provider(upstream)(**a,offset=1))[1]['reused_snapshot']
    assert len(calls)==3
    asyncio.run(call(**a))
    assert asyncio.run(call(**a,offset=1))[1]['items'][0]['value']=='4'


def test_mops_paging_does_not_open_unselected_versions(monkeypatch):
    from sec_agent.research_foundation import twse_annual_reports as tw
    monkeypatch.setattr(tw, 'annual_report_rows',lambda *args:[
        dict(filename=name, language='zh', published_at='2025-08-01') for name in ['a','b']])
    monkeypatch.setattr(tw, 'pdf_download_url',lambda raw,name:'https://example.org/'+name)
    opened=[]
    def upstream(request):
        if request.url.params['step']=='9':
            opened.append(request.url.params['filename'])
        return httpx.Response(200,content=b'page')
    call=provider(upstream)
    a=dict(source='twse_annual_reports',identifier='2330',period='2024',limit=1)
    assert asyncio.run(call(**a))[1]['next_offset']==1 and opened==['b']
    assert asyncio.run(call(**a,offset=1))[1]['next_offset'] is None and opened==['b','a']


def test_treasury_extended_tenors_and_china_scope():
    from types import SimpleNamespace
    from datetime import date
    from sec_agent.agent_runtime.bond_yields import bond_yield_tool
    class Source:
        async def fetch(self,url,*,timeout_seconds):
            assert '/2025/all?' in url
            return SimpleNamespace(final_url=url,html='Date,10 Yr,1.5 Month,20 Yr\n02/03/2025,4.00,4.10,4.20\n')
    call=bond_yield_tool(fetcher=Source()).tool.coroutine
    def get(tenor,curve='us_treasury',day=3):
        return asyncio.run(call(curve=curve,observation_date=date(2025,2,day),tenor=tenor))[1]
    assert get('1.5m')['yield_pct']=='4.10' and get('20y')['yield_pct']=='4.20'
    assert get('20y',day=2)['status']=='no_observation_on_requested_day'
    assert get('2m')['status']=='tenor_not_in_annual_table'
    assert get('20y','china_government')['status']=='tenor_not_supported_for_curve'


def test_bls_preserves_series_period_and_reported_value():
    def upstream(request):
        assert request.url.path.endswith('/CUUR0000SA0') and request.url.params['startyear'] == '2025'
        return httpx.Response(200,json={'status':'REQUEST_SUCCEEDED','Results':{'series':[{
            'seriesID':'CUUR0000SA0','data':[{'year':'2025','period':'M01','value':'317.671','footnotes':[]}],
        }]}})
    _, actual = asyncio.run(provider(upstream)(source='bls_series',identifier='CUUR0000SA0',period='2025'))
    assert actual['status'] == 'ok'
    assert actual['items'][0]['value'] == '317.671' and actual['items'][0]['period'] == 'M01'
    assert 'publication_date' not in actual['items'][0]


def test_auction_field_types_and_comtrade_type_guard():
    def upstream(request):
        assert request.url.host=='api.fiscaldata.treasury.gov'
        return httpx.Response(200,json={'data':[{'cusip':'91282CJL6','auction_date':'2023-11-27','high_yield':'4.887'}]})
    _, result=asyncio.run(provider(upstream)(source='treasury_auctions',identifier='91282CJL6'))
    assert result['items'][0]['high_yield']=='4.887'
    assert result['numeric_fact_authority'] is False
    _, bad=asyncio.run(provider(upstream)(source='un_comtrade',identifier='8542',period='2024',country='USA'))
    assert bad['status']=='invalid_parameters' and not bad['receipts']


def test_sec_holdings_does_not_fetch_zip_or_include_wrong_host():
    sample=b'''<body>
    <a href="/files/dera/data/form-n-port-data-sets/2025q4_nport.zip">2025 Q4</a>
    <a href="https://invalid.example/form-n-port-data-sets/fake_nport.zip">2025 Q4</a>
    <a href="/files/dera/data/form-n-port-data-sets/2025q3_nport.zip">2025 Q3</a></body>'''
    def upstream(request):
        assert request.url.path.endswith('/form-n-port-data-sets')
        assert request.headers['User-Agent']=='FinSight Research test@example.org'
        return httpx.Response(200,content=sample)
    _, result=asyncio.run(provider(upstream,sec_user_agent='FinSight Research test@example.org')(
        source='sec_nport',query='2025q4'))
    assert result['status']=='catalog_only' and len(result['receipts'])==1
    assert result['items']==[{'title':'2025 Q4',
        'source_url':'https://www.sec.gov/files/dera/data/form-n-port-data-sets/2025q4_nport.zip',
        'archive_name':'2025q4_nport.zip'}]


def test_operating_totals_require_same_edition_and_complete_columns():
    from sec_agent.research_foundation.eia_generator_inventory import operating_totals
    mw, summer = 'Nameplate Capacity (MW)', 'Net Summer Capacity (MW)'
    a = {'sheet':'Operating','edition':'2024-01','Plant ID':'12','source_url':'https://www.eia.gov/a',
         'Generator ID':'A', mw:'21.3', summer:'0'}
    b = {**a, 'Generator ID':'B', summer:' '}
    assert operating_totals([a,b])['calculated_sums'] == {mw:'42.6'}
    assert operating_totals([a,{**b, summer:'8.2'}])['calculated_sums'][summer] == '8.2'
    for key, value in [('sheet','Planned'),('Plant ID','3'),('edition','2025-02'),('Generator ID','a')]:
        assert operating_totals([a, {**b, key:value}]) is None


def test_eia_uses_verified_link_and_returns_requested_sheet_row():
    from io import BytesIO
    from zipfile import ZipFile
    spreadsheet = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    path = '/electricity/data/eia860m/archive/xls/january_generator2026.xlsx'
    buffer = BytesIO()
    with ZipFile(buffer,'w') as z:
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{spreadsheet}" xmlns:r="{rel}"><sheets><sheet name="Planned" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        def symbols(i, values):
            cells=''.join(f'<c r="{c}{i}" t="inlineStr"><is><t>{v}</t></is></c>' for c,v in zip('ABCD',values))
            return f'<row r="{i}">{cells}</row>'
        z.writestr('xl/worksheets/sheet1.xml',
            f'<worksheet xmlns="{spreadsheet}"><sheetData>'+
            symbols(3,['Plant ID','Generator ID','Status','Nameplate Capacity (MW)'])+
            symbols(4,['67867','LIB2','Not yet in commercial operation','65'])+
            symbols(5,['32','OTHER','Other plant','10'])+'</sheetData></worksheet>')
    def upstream(request):
        assert request.url.host=='www.eia.gov'
        if request.url.path.endswith('/eia860m/'):
            return httpx.Response(200,text=f'<html><a href="{path}">January 2026</a><a href="https://evil.invalid{path}">fake</a></html>')
        assert request.url.path==path
        return httpx.Response(200,content=buffer.getvalue())
    _, result=asyncio.run(provider(upstream)(source='eia_860m',period='2026-01',identifier='67867',query='Planned'))
    item=result['items'][0]
    assert result['status']=='ok' and len(result['receipts'])==2
    assert (item['workbook_row'],item['Generator ID'],item['Nameplate Capacity (MW)'])==(4,'LIB2','65')
    assert item['sheet']=='Planned' and item['Status']=='Not yet in commercial operation'


@pytest.mark.parametrize('case',['resume','changed','damaged','length','unknown','blocked','revision'])
def test_regulator_file_rechecks_identity_and_bytes(tmp_path,case):
    import hashlib
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_report_downloads import RegulatorFiles,TransferStop
    url='https://data.fca.org.uk/artefacts/NSM/Portal/NI-000123456/x.zip'
    seen=[]
    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            yield b'abc'
            raise httpx.ReadError('test')
    def handler(r):
        seen.append((r.method,r.headers.get('range')))
        if r.method=='HEAD':
            return httpx.Response(200,headers={'Content-Length':'6','ETag':'"a"'})
        assert r.headers['If-Match']=='"a"'
        h={'Content-Length':'6','ETag':'"a"'}
        if case=='blocked':
            return httpx.Response(403)
        if case in {'changed','resume'}:
            if not r.headers.get('range'):
                return httpx.Response(200,headers=h,stream=Interrupted())
            assert r.headers['Range']=='bytes=3-'
            h.update({'Content-Length':'3','Content-Range':'bytes 3-5/6'})
            if case=='changed':
                h['ETag']='"b"'
            return httpx.Response(206,headers=h,stream=httpx.ByteStream(b'def'))
        if case=='length':
            h['Content-Length']='9'
        return httpx.Response(200,headers=h,stream=httpx.ByteStream(b'abcdef'))
    async def run():
        transport=httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            s=SimpleNamespace(receipts=[],client=client,report_root=tmp_path,pending_reports={})
            async def call(identity):
                obj=RegulatorFiles(s,{'source':'fca_nsm_annual_reports'},None,transport)
                obj.continuation=True
                return await obj.fetch(url if case!='unknown' else url+'?x',identity)
            if case=='unknown':
                with pytest.raises(ValueError):
                    await call('v1')
                assert not seen
            elif case in {'changed','blocked','length'}:
                with pytest.raises(TransferStop) as err:
                    await call('v1')
                assert err.value.args[0]['status']==('http_error' if case=='blocked' else 'revision_changed')
                assert not list(tmp_path.glob('*.blob'))
            else:
                assert await call('v1')==b'abcdef'
                if case=='damaged':
                    next(tmp_path.glob('*.blob')).write_bytes(b'broken')
                assert await call('v2' if case=='revision' else 'v1')==b'abcdef'
                assert s.receipts[-1]['cache_hit']==(case=='resume')
                assert s.receipts[-1]['sha256']==hashlib.sha256(b'abcdef').hexdigest()
                assert [m for m,_ in seen].count('HEAD')==2
                assert [m for m,_ in seen].count('GET')==2
    asyncio.run(run())


def test_regulator_pending_restores_exact_grant_and_exposes_no_unverified_text(tmp_path,monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from sec_agent.research_foundation import public_report_downloads as files, regulatory_annual_reports as reports
    from sec_agent.agent_runtime.technical_sources import TechnicalLibrary
    url='https://data.fca.org.uk/artefacts/NSM/DirectUpload/NI-000123456/annual.zip'
    calls=[]
    async def directory(session,identifier,period,cutoff,version):
        calls.append(identifier)
        return 'ok',[dict(lei='X'*20,disclosure_id='NI-000123456',version_sequence=2,source_url=url)]
    async def worker(root,url,key,seconds,transport,revision):
        if seconds<5:
            return dict(status='download_pending',bytes=2)
        (root/(key+'.blob')).write_bytes(b'abcd')
        return dict(status='verified',bytes=4,sha256=hashlib.sha256(b'abcd').hexdigest(),
                    captured_at='2026-01-02T00:00:00Z',cache_hit=False)
    def handler(req):
        assert req.method=='HEAD'
        return httpx.Response(200,headers={'ETag':'"one"','Content-Length':'4'})
    monkeypatch.setattr(reports,'_fca_edition',directory)
    monkeypatch.setattr(files,'_wait',worker)
    monkeypatch.setattr(reports,'_fca_original',lambda *a,**kw:{'_text_for_reader':'A'*6500+'final line'})
    library=TechnicalLibrary(SimpleNamespace(run_scope_digest='f'*64))
    call=provider(handler,report_root=tmp_path,technical_library=library)
    args=dict(source='fca_nsm_annual_reports',identifier='One',period='2025-01-01',query='original')
    _,receipt=asyncio.run(call(**args))
    assert receipt['next_request']==args and not receipt['items'] and receipt['status']=='download_pending'
    _,alt=asyncio.run(call(**dict(args,query='latest')))
    assert alt['status']=='download_pending' and len(calls)==2
    _,other=asyncio.run(provider(handler,report_root=tmp_path)(**args))
    assert other['status']=='download_pending' and len(calls)==3
    _,ready=asyncio.run(call(**receipt['next_request']))
    assert ready['status']=='ok' and len(calls)==3
    row=ready['items'][0]
    assert '_text_for_reader' not in row and row['body_length']==6510
    assert library.read(row['document_id'],6500,1600,None,'')['items'][0]['passage']=='final line'


def test_edinet_link_cache_requires_live_row_and_version(tmp_path,monkeypatch):
    from sec_agent.research_foundation import edinet_public_directory as ed
    row=dict(issuer_code='E00001',issuer_name='Example',filing_date='2025-05-01',title='annual',
             report_period_start='2024-01-01',report_period_end='2024-12-31',amended=False)
    action="Weee0030PdfClick('opaque')"
    path=ed._edition_path(tmp_path,row,action)
    assert not ed._mapped_url(path) and ed._edition_path(tmp_path,row,None) is None
    url='https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100ABCD.pdf'
    ed._remember(dict(row,source_url=url,_edition_path=path))
    assert ed._mapped_url(path)==url and 'opaque' not in path.read_text()
    for key,value in [('amended',True),('issuer_code','E00002'),('report_period_end','2025-01-01'),
                      ('title','other'),('filing_date','2025-06-01')]:
        assert not ed._mapped_url(ed._edition_path(tmp_path,{**row,key:value},action))
    assert not ed._mapped_url(ed._edition_path(tmp_path,row,action+'2'))
    now=ed.time.time()
    monkeypatch.setattr(ed.time,'time',lambda:now+86401)
    assert not ed._mapped_url(path)


def test_public_report_route_failover_resumes_and_does_not_store_url(tmp_path,monkeypatch):
    import hashlib,sqlite3
    from sec_agent.research_foundation import public_report_downloads as mod
    calls=[]
    url="https://filings.xbrl.org/2138002P5RNKC5W2JZ46/2024-12-31/ESEF/SE/0/secret-name.zip"
    class Interrupted(httpx.SyncByteStream):
        def __iter__(self):
            yield b'abc'
            raise httpx.ReadError("interrupted")
    def fail(r):
        calls.append("direct")
        return httpx.Response(200,headers={"Content-Length":"6"},stream=Interrupted())
    def alternate(r):
        calls.append("fallback")
        assert r.headers["Range"]=="bytes=3-"
        return httpx.Response(206,headers={"Content-Range":"bytes 3-5/6"},stream=httpx.ByteStream(b"def"))
    monkeypatch.setattr(mod,"_routes",lambda *_:[("default_network",dict(transport=httpx.MockTransport(fail))),
                                               ("operator_fallback",dict(transport=httpx.MockTransport(alternate)))])
    result=asyncio.run(mod.acquire(tmp_path,url,hashlib.sha256(b"abcdef").hexdigest(),wait_seconds=6))
    assert result["status"]=="verified" and calls==["direct","fallback"]
    with sqlite3.connect(tmp_path/"performance.sqlite3") as db:
        rows=db.execute("SELECT * FROM samples ORDER BY rowid").fetchall()
    assert len(rows)==2 and "secret-name" not in str(rows) and rows[0][3]=="transient" and rows[1][3]=="complete"


@pytest.mark.parametrize("head",[404,403,429])
def test_public_attachment_checks_method_without_retrying_denial(tmp_path,head):
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_report_downloads import RegulatorFiles
    calls=[]
    def handler(r):
        calls.append((r.method,r.headers.get('range')))
        if r.method=="HEAD":
            return httpx.Response(head)
        headers={"ETag":'"sha256:'+'0'*64+'"',"Content-Length":"4"}
        if r.headers.get("range"):
            return httpx.Response(206,headers=dict(headers,**{"Content-Range":"bytes 0-0/4","Content-Length":"1"}))
        return httpx.Response(200,headers=headers,stream=httpx.ByteStream(b"data"))
    async def run():
        transport=httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            s=SimpleNamespace(receipts=[],client=client,report_root=tmp_path,pending_reports={})
            files=RegulatorFiles(s,{'source':'technical_pdf'},None,transport)
            url="https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.999.pdf"
            return await files.fetch(url,["fips","999"])
    if head==404:
        assert asyncio.run(run())==b"data"
        assert calls==[("HEAD",None),("GET","bytes=0-0"),("GET",None)]
    else:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(run())
        assert calls==[("HEAD",None)]


def test_report_progress_and_operator_catalog_recovery(tmp_path,monkeypatch):
    import threading, hashlib
    from sec_agent.research_foundation import public_report_downloads as mod
    from sec_agent.agent_runtime.official_research import OfficialSession
    target="https://filings.xbrl.org/api/filings"
    monkeypatch.delenv('FIN_REPORT_FALLBACK_PROXY',raising=False)
    monkeypatch.setenv('FIN_PUBLIC_HTTPS_PROXY','http://localhost:3212')
    assert mod.report_proxy(target) and not mod.report_proxy('https://elsewhere.com/data')
    real=httpx.AsyncClient
    events=[]
    def fake(**opts):
        def handle(req):
            events.append(bool(opts.get('proxy')))
            if len(events)==1:
                raise httpx.ConnectTimeout('test')
            return httpx.Response(200,json={'data':[]})
        return real(transport=httpx.MockTransport(handle))
    async def run():
        monkeypatch.setattr(httpx,'AsyncClient',fake)
        session=OfficialSession(None)
        assert await session.json(target)=={'data':[]}
        assert events==[False,True] and session.receipts[-1]['route']=='operator_fallback'
        def deny(**opts):
            events.append(True)
            return real(transport=httpx.MockTransport(lambda r:httpx.Response(403)))
        monkeypatch.setattr(httpx,'AsyncClient',deny)
        with pytest.raises(httpx.HTTPStatusError):
            await session.json(target)
        assert len(events)==3
        release=threading.Event()
        requests=[]
        def slow(r):
            requests.append(1)
            assert release.wait(5)
            return httpx.Response(200,stream=httpx.ByteStream(b"body"))
        async def get(timeout):
            return await mod.acquire(tmp_path,"https://filings.xbrl.org/2138002P5RNKC5W2JZ46/2024-12-31/ESEF/SE/0/doc.zip",
                    hashlib.sha256(b"body").hexdigest(), wait_seconds=timeout,transport=httpx.MockTransport(slow))
        try:
            for _ in range(2):
                pending=await get(.04)
                assert pending['background'] and pending['next_check_seconds']<=15
            assert not release.is_set()
        finally:
            release.set()
        assert (await get(3))['status']=='verified' and len(requests)==1
    asyncio.run(run())


def test_running_agent_resumes_same_future_once(monkeypatch,tmp_path):
    import asyncio
    from concurrent.futures import Future
    from sec_agent.research_foundation import public_report_downloads as dl
    async def run():
        work=Future()
        called=[]
        def submit(*args):
            called.append(True)
            return work
        monkeypatch.setattr(dl,'_submit',submit)
        token=dl.agent_transfer.set(True)
        try:
            wait=asyncio.wait
            async def complete_on_subscription(tasks,timeout):
                if timeout<1:
                    return set(),set(tasks)
                work.set_result(dict(status='verified'))
                return await wait(tasks,timeout=timeout)
            monkeypatch.setattr(asyncio,'wait',complete_on_subscription)
            answer=await dl._wait(tmp_path,'https://example.org/','0'*64,0)
            assert answer==dict(status='verified',resumed_by='running_tool') and called==[True]
        finally:
            dl.agent_transfer.reset(token)
    asyncio.run(run())


def test_public_report_routes_exact_hosts_only():
    from sec_agent.research_foundation.public_report_downloads import public_report_url
    url='https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S1234567.pdf'
    assert public_report_url(url) and public_report_url('https://api.data.fca.org.uk/search')
    assert not public_report_url(url+'?token=private')
    assert not public_report_url(url.replace('.jp/','.jp.example/'))


def test_public_directory_transient_switch_preserves_post_and_denials(monkeypatch):
    import asyncio
    import httpx
    import pytest
    from sec_agent.agent_runtime.official_research import OfficialSession
    from sec_agent.research_foundation import public_report_downloads as dl

    original=httpx.AsyncClient
    monkeypatch.setattr(dl,'report_proxy',lambda url:'http://operator.test')
    async def run(code):
        seen=[]
        def create(**kwargs):
            def send(req):
                seen.append((kwargs.get('proxy'),req.method,req.content))
                return httpx.Response(200 if len(seen)>1 else code,content=b'{}')
            return original(transport=httpx.MockTransport(send))
        monkeypatch.setattr(httpx,'AsyncClient',create)
        s=OfficialSession(None)
        async def read():
            return await s.json('https://api.data.fca.org.uk/search',
                                params={'index':'nsm-search'},post={'size':1})
        if code==503:
            assert await read()=={}
            assert len(seen)==2 and seen[0][1:]==seen[1][1:]
            assert seen[1][0]=='http://operator.test' and seen[0][0] is None
        else:
            with pytest.raises(httpx.HTTPStatusError):
                await read()
            assert len(seen)==1
    for status in (503,403,429):
        asyncio.run(run(status))
