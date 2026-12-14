"""Offline tool delivery checks. Read only what the next model turn can see."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from sec_agent.agent_runtime.model_context import project_tool_history
from sec_agent.agent_runtime.official_research import official_research_tool

pytestmark = pytest.mark.fast_contract
DATE = "2024-03-31"
CUSIP = "123456789"


def visible_call(tool, args, history, policy="continuous_surface"):
    call = dict(type="tool_call", name=tool.name, id=f"call-{len(history)}", args=args)
    result = asyncio.run(tool.ainvoke(call))
    history.extend([AIMessage(content="", tool_calls=[call]), result])
    projected = project_tool_history(history, policy=policy, trigger_tokens=1, saved_result_reader=True)
    message = projected[-1]
    assert isinstance(message, ToolMessage) and message.tool_call_id == call["id"]
    return json.loads(message.content)


def test_pdf_without_extractable_text_keeps_an_explicit_failure_reason():
    from io import BytesIO
    from pypdf import PdfWriter
    from sec_agent.research_foundation.external_sources import ExternalSourceError, StaticHTTPPageFetcher
    pdf=PdfWriter()
    pdf.add_blank_page(width=160,height=100)
    raw=BytesIO()
    pdf.write(raw)
    with pytest.raises(ExternalSourceError,match='capture_pdf_window_no_text_check_ocr'):
        StaticHTTPPageFetcher._decode(raw.getvalue(),'https://example.org/notice.pdf',
                                      200,'application/pdf',1_000_000)


def test_undated_public_url_never_turns_into_keyword_search(monkeypatch, tmp_path):
    from uuid import uuid4
    from sec_agent.agent_runtime.conversation_web import public_web_tool
    from sec_agent.research_foundation import external_sources as ext
    monkeypatch.setattr(ext, '_resolve_host', lambda host: ['8.8.8.8'])
    tool = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()),
                          method_digest='f'*64,cache_root=tmp_path).tool
    url = 'https://static.cninfo.com.cn/finalpage/2025-03-31/1234567890.PDF'
    args = dict(operation='search',query=url)
    _,ok = asyncio.run(tool.coroutine(**args))
    assert [c['source_url'] for c in ok['items']]==[url]
    assert not ok['items'][0]['writer_citable']
    _,miss = asyncio.run(tool.coroutine(**args,include_domains=['other.example']))
    assert not miss['items']


def test_cninfo_repeated_stock_code_is_rejected_before_dispatch():
    tool=official_research_tool(transport=httpx.MockTransport(lambda _:pytest.fail())).tool
    r=visible_call(tool,dict(source='cninfo_announcements',identifier='920002',query='920002'),[])
    assert r['status']=='invalid_parameters'
    assert 'stock_zh_a_disclosure_report_cninfo' in r['detail']


def test_beijing_renumbering_binds_both_codes_to_the_publisher_record():
    from sec_agent.research_foundation.cninfo_codes import current_disclosures
    directory = [dict(code=k,orgId='example',category='A股',zwjc='示例') for k in ['920002','830123']]
    row = {'代码':'830123','简称':'示例','公告标题':'年度报告','公告时间':'2025-03-01',
           '公告链接':'https://www.cninfo.com.cn/new/disclosure/detail?stockCode=830123&announcementId=1234567890&orgId=example&announcementTime=2025-03-01'}
    request=dict(symbol='920002',market='沪深京',start_date='20250201',end_date='20250401')
    def check(record, roster):
        return asyncio.run(current_disclosures(request,dict(rows=[record]),dict(roster=(roster,'a'*64))))
    result,=check(row,directory)
    assert result['issuer_code']=='830123' and result['requested_code']=='920002'
    assert result['announcement_id']=='1234567890'
    for bad in [dict(代码='830111'),dict(简称='另一个机构'),dict(公告时间='2025-01-01'),
                dict(公告链接=row['公告链接'].replace('orgId=example','orgId=other'))]:
        with pytest.raises(ValueError):
            check({**row,**bad},directory)
    with pytest.raises(ValueError):
        check(row,directory+[directory[0]])
    with pytest.raises(ValueError):
        check(row,[directory[0],dict(directory[1],orgId='another')])


def test_latest_index_navigation_cannot_become_evidence_on_a_title_miss():
    pub='<ul><li><a href="./202511/t20251130_12.html" title="工业调查">公报</a><span>2025-11-30</span></li></ul>'
    tool=official_research_tool(transport=httpx.MockTransport(lambda _:httpx.Response(200,text=pub))).tool
    args=dict(source='nbs_releases',query='工业调查新订单',period='2025-11')
    miss = visible_call(tool,args,[])
    assert not miss['items'] and miss['title_options'][0]['identifier']=='12'
    assert 'title_options' not in visible_call(tool,dict(args,identifier='567'),[])


@pytest.mark.parametrize('old,new', [
    ('ccgp_tenders','gkzb'), ('ccgp_corrections','gzgg'),
    ('ccgp_terminations','fblbgg'), ('ccgp_awards','zbgg')])
def test_procurement_directory_pagination_and_notice_types(old,new):
    seen=[]
    def handler(request):
        p=request.url.path
        seen.append(p)
        assert '/'+new+'/' in p
        if 'index' in p:
            n=1 if '_1.' in p else 0
            entries=''.join(f'<li><a title="采购项目{i}" href="./202502/t20250203_{i}.htm">公开</a><em>2025-02-03</em></li>'
                            for i in range(10001+n*10,10004+n*10))
            return httpx.Response(200,text='<script>Pager({size:25, current:'+str(n)+', prefix:"index"});</script>'+entries)
        return httpx.Response(200,text='<meta name="PubDate" content="2025-02-03"><h2>采购项目10012</h2>'
            '<div class="vF_detail_content"><p>'+'核对标包及项目编号。'*8+'</p><table><tr><th>型号</th><th>单位</th></tr>'
            '<tr><td>一号</td><td>元</td></tr></table></div>')
    call=official_research_tool(transport=httpx.MockTransport(handler)).tool.coroutine
    def run(**args):
        return asyncio.run(call(source=old,period='2025-02',limit=2,**args))[1]
    first=run(query='项目',page=1)
    second=run(query='项目',page=first['next_directory_page'])
    assert first['items'][0]['identifier']=='10001'
    assert second['items'][0]['identifier']=='10011'
    following=run(query='项目',page=1,offset=first['next_offset'])
    assert following['reused_snapshot'] and following['items'][0]['identifier']=='10003'
    assert len(seen)==4
    result=run(query='项目10012',page=2)
    assert result['status']=='catalog_only'  # two sections must remain distinct
    assert run(query='项目',page=26)['status']=='invalid_parameters'
    assert run(query='采购  10012',page=2)['status']=='catalog_only'
    assert run(query='采购 10012 其他',page=2)['status']=='no_match_in_latest_index'


@pytest.mark.parametrize('title,detail,expected', [
    ('采购中标结果','评审专家（单一来源采购人员）名单','not_established'),
    ('设备竞争性磋商结果','评审专家（单一来源采购人员）名单','check_package'),
    ('设备采购','采购方式：单一来源采购。','check_package'),
    ('设备公开招标结果','采购方式：竞争性磋商。','check_multiple_methods')])
def test_award_template_is_not_a_procurement_method(title,detail,expected):
    from sec_agent.research_foundation.public_series import _award_basis
    assert _award_basis(title,detail)['method_evidence']['status']==expected


@pytest.mark.parametrize('case,expected',[
    ('complete','ok'), ('partial','discussion_page_incomplete'),
    ('forbidden','provider_unavailable'),('wrong_repo','provider_response_invalid')])
def test_public_issue_discussion_only_follows_verified_rate_limit(case,expected):
    link='https://github.com/org/lib/issues/12'
    def handler(request):
        if request.url.host=='api.github.com':
            return httpx.Response(403,headers={'x-ratelimit-remaining':'1' if case=='forbidden' else '0'})
        assert case!='forbidden' and str(request.url)==link
        comment=dict(__typename='IssueComment',databaseId=10,url=link+'#issuecomment-10',
                     createdAt='2026-01-10T10:00:00Z',isHidden=False,isMinimized=False,body='verified')
        timeline=dict(pageInfo=dict(hasNextPage=case=='partial',hasPreviousPage=False),
                      edges=[dict(node=comment),dict(node=dict(comment,isMinimized=True,body='SKIP'))])
        issue=dict(number=12,url=link if case!='wrong_repo' else 'https://github.com/other/lib/issues/12',
                   timelineItems=timeline)
        data=dict(payload=dict(issueViewerRoute=dict(data=dict(repository=dict(issue=issue)))))
        return httpx.Response(200,text=f'<meta property="og:url" content="{link}">'
            '<script data-target="react-app.embeddedData">'+json.dumps(data)+'</script>')
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    r=visible_call(tool,dict(source='github_comments',query='org/lib',identifier='#12'),[])
    assert r['status']==expected and 'SKIP' not in str(r)
    if case=='complete':
        assert r['omitted_replies'] and r['items'][0]['updated_at'] is None
        assert len(r['items'])==1 and r['items'][0]['comment_id']==10
    else:
        assert not r['items']


def test_discussion_pages_verify_parent_identity_and_reuse_same_snapshot():
    seen=[]
    def handler(request):
        assert request.url.path=='/repos/owner/project/issues/21/comments'
        page=int(request.url.params['page'])
        seen.append(page)
        rows=[dict(id=i,issue_url='https://api.github.com/repos/owner/project/issues/21',
                   html_url=f'https://github.com/owner/project/issues/21#issuecomment-{i}',
                   created_at='2024-01-01T00:00:00Z',updated_at='2024-02-01T00:00:00Z',
                   body='comment',user={'login':'reader'},author_association='CONTRIBUTOR')
              for i in range(1,21)]
        if page==2:
            return httpx.Response(200,json=[])
        if page==3:
            rows[-1]['issue_url']='https://api.github.com/repos/other/project/issues/21'
        if page==4:
            rows[-1]=rows[0]
        return httpx.Response(200,json=rows)
    transport=httpx.MockTransport(handler)
    tool=official_research_tool(transport=transport).tool
    args=dict(source='github_comments',query='owner/project',identifier='#21',page=1,limit=10)
    first=visible_call(tool,args,[])
    assert first['next_thread_page']==2 and first['next_offset']==10
    more=visible_call(tool,dict(args,offset=first['next_offset']),[])
    assert more['items'][-1]['comment_id']==20 and more['reused_snapshot'] and seen==[1]
    assert visible_call(tool,dict(args,page=2),[])['status']=='empty_discussion_page'
    for page in (3,4):
        conflict=visible_call(tool,dict(args,page=page),[])
        assert conflict['status']=='provider_response_invalid' and not conflict['items']
    old=official_research_tool(transport=transport,research_as_of='2023-03-11').tool
    assert visible_call(old,args,[])['status']=='historical_vintage_unverified'
    assert visible_call(tool,dict(args,identifier='v1.0'),[])['status']=='invalid_parameters'
    assert seen==[1,2,3,4]


def test_award_evidence_separates_fee_allocation_from_payment_and_ranking():
    from sec_agent.research_foundation.public_series import _award_basis
    body = '代理服务费由中标人支付。推荐理由为报价最低。评审专家（单一来源采购人员）名单。'
    limits = _award_basis('设备中标公告',body)['evidence_fields']
    assert limits['fee_payer']==['代理服务费由中标人支付']
    assert not limits['fee_in_bid'] and not limits['bidder_count']
    explicit = '代理服务费不得计入投标报价。共有三家投标人递交了投标文件。'
    limits = _award_basis('设备采购结果',explicit)['evidence_fields']
    assert limits['fee_in_bid']==['代理服务费不得计入投标报价']
    assert limits['bidder_count']==['共有三家投标人递交了投标文件']
    assert not limits['fee_payer']


def test_notice_directory_scope_deduplicates_parallel_queries_without_freezing_failures():
    calls=[]
    async def handler(request):
        p=request.url.path
        calls.append(p)
        await asyncio.sleep(.01)
        if '/dfgg/' in p and calls.count(p)==1:
            return httpx.Response(503)
        return httpx.Response(200,text='<li><a title="工程公告" href="./202503/t20250312_10001.htm">公告</a><em>2025-03-12</em></li>')
    def make():
        return official_research_tool(transport=httpx.MockTransport(handler)).tool.coroutine
    async def run():
        call=make()
        a,b=await asyncio.gather(*(call(source='ccgp_awards',query=q) for q in ['机房','计算机']))
        assert len(calls)==3
        assert sorted([a[1]['status'],b[1]['status']])==['directory_incomplete','no_match_in_latest_index']
        c=(await call(source='ccgp_awards',query='工程'))[1]
        assert len(calls)==3 and c['status']=='catalog_only'
        assert len(c['receipts'])==2 and all(r.get('reused_directory') for r in c['receipts'])
        await make()(source='ccgp_awards',query='工程')
        assert len(calls)==5
    asyncio.run(run())


def test_procurement_visibility_respects_turn_scope_and_grants(monkeypatch):
    from types import SimpleNamespace
    from langchain_core.messages import SystemMessage
    from sec_agent.agent_runtime.source_toolkit import visible_source_tools
    from sec_agent.agent_runtime import filing_scope
    name = 'query_official_research_data'
    def view(messages, allow=True):
        tools = ['discover_source_tools', 'read_public_source', 'read_legislation']
        if allow:
            tools.append(name)
        req = SimpleNamespace(tools=[SimpleNamespace(name=t) for t in tools],
            system_message=SystemMessage(content='base'), state=dict(messages=messages))
        req.override = lambda **kw: SimpleNamespace(**{**vars(req), **kw})
        result = visible_source_tools(req)
        return [t.name for t in result.tools], result.system_message.text
    query = HumanMessage(content='测试A的项目招标公告')
    tools, text = view([query])
    assert name in tools and 'read_legislation' not in tools
    assert '采购核验' in text and '测试A' not in text
    assert name not in view([query],False)[0]
    assert name not in view([query,HumanMessage(content='别的项目')])[0]
    monkeypatch.setattr(filing_scope,'single_filing',lambda ms: True)
    assert view([query])==(['read_public_source'],'base')


def test_unverified_award_claim_triggers_one_in_turn_review_without_reopening_tools():
    from types import SimpleNamespace
    from langchain_core.messages import SystemMessage
    from sec_agent.agent_runtime.source_toolkit import AwardReview, visible_source_tools
    name = 'query_official_research_data'
    receipt = ToolMessage(name=name, content='receipt', tool_call_id='q', artifact={
        'source':'ccgp_awards','status':'ok','items':[{'original_excerpt':'由供应商支付代理费。',
        'method_evidence':{'status':'not_established'},'evidence_fields':{'fee_in_bid':[]}}]})
    question = HumanMessage(content='核对中标公告和价格')
    claim = AIMessage(content='该项目代理费不包含在最终报价内。')
    review = AwardReview(SimpleNamespace(limit=6,tool_limit=8))
    state = dict(messages=[question, receipt, claim])
    result = review.after_model(state,None)
    assert result['jump_to']=='model'
    draft = result['messages'][0]
    assert draft.additional_kwargs['award_review']
    req = SimpleNamespace(tools=[SimpleNamespace(name=t) for t in ('discover_source_tools', name)],
                          messages=[question,receipt,draft],system_message=SystemMessage(content='base'))
    req.state = dict(messages=req.messages)
    def request(**kwargs):
        copy=SimpleNamespace(**{**vars(req),**kwargs})
        copy.override=lambda **updates:request(**{**kwargs,**updates})
        return copy
    checked = visible_source_tools(request())
    assert not checked.tools and checked.messages==[question,receipt]
    assert claim.text not in checked.system_message.text
    assert review.after_model(dict(messages=[question,receipt,draft,claim]),None) is None
    assert review.after_model(dict(messages=[question,receipt,HumanMessage(content='继续'),claim]),None) is None
    assert review.after_model(dict(messages=[question,receipt,AIMessage(content='由供应商支付代理费。')]),None) is None
    assert review.after_model(dict(state,run_model_call_count=5),None) is None
    assert review.after_model(dict(messages=[question,receipt,AIMessage(content=claim.text,additional_kwargs={'delivery_final':True})]),None) is None


def test_long_procurement_body_continues_in_run_without_refetch():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.technical_sources import TechnicalLibrary
    reader=TechnicalLibrary(SimpleNamespace(run_scope_digest='c'*64))
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        if 'index' in request.url.path:
            title = '采购项目' if '/zygg/' in request.url.path else '其他'
            return httpx.Response(200,text=f'<li><a title="{title}" href="./202503/t20250312_10001.htm">公开</a><em>2025-03-12</em></li>')
        return httpx.Response(200,text='<meta name="PubDate" content="2025-03-12"><h2>采购项目</h2>'
            '<div class="vF_detail_content"><style>无关</style><script>无关</script>序言<p>'+'正文'*3100+
            '</p><table><tr><th colspan="2">本包金额</th></tr><tr><td>尾行</td><td>五元</td></tr></table></div>')
    tool=official_research_tool(transport=httpx.MockTransport(handler),technical_library=reader).tool
    result=asyncio.run(tool.coroutine(source='ccgp_tenders',query='采购项目'))[1]
    item=result['items'][0]
    assert '无关' not in item['original_excerpt'] and item['original_excerpt'].startswith('序言')
    assert 'original_body' not in item and result['excerpt_only'] and result['table_layout_note']
    assert item['table_rows'][0][-1]==['尾行','五元']
    assert item['readback']['offset']==6000
    more=reader.read(item['document_id'],6000,1600,None,'')['items'][0]
    assert more['passage'].endswith('尾行 五元') and len(calls)==3
    assert more['source_locator']['original_sha256']==result['receipts'][-1]['sha256']


def test_daily_gap_keeps_partial_series_and_compares_entire_replacement():
    from types import SimpleNamespace
    from sec_agent.research_foundation.daily_prices import daily_prices
    class Client:
        disagree=False
        async def call_tool(self,name,args):
            route=args['name']
            dates=['2024-05-06','2024-05-07','2024-05-08']
            if route=='stock_zh_a_hist':
                dates.pop(1)
            if route=='tool_trade_date_hist_sina':
                rows=[dict(trade_date=d) for d in dates]
            else:
                close=3 if self.disagree and route=='stock_zh_a_hist_tx' else 2
                rows=[dict(date=d,open=2,high=3,low=1,close=close) for d in dates]
            return SimpleNamespace(is_error=False,structured_content=dict(name=route,total_rows=len(rows),rows=rows))
    c=Client()
    def run():
        return asyncio.run(daily_prices(c,'CN_A',dict(symbol='sh600519',start_date='20240506',end_date='20240508'),{},lambda:1))
    full=run()
    assert full['interface']=='stock_zh_a_hist_tx' and full['returned_rows']==3
    c.disagree=True
    partial=run()
    assert partial['status']=='partial_observations' and partial['overlap_disagrees']
    assert partial['coverage']['missing_dates']==['2024-05-07'] and len(partial['items'])==2


@pytest.mark.parametrize('code,expected', [('600123','matches_listed_sessions'), ('600124','missing_observations')])
def test_listing_requires_same_security(code,expected):
    from types import SimpleNamespace
    from sec_agent.research_foundation.daily_prices import _explain_listing
    class Client:
        async def call_tool(self,name,args):
            return SimpleNamespace(is_error=False, structured_content=dict(name=args['name'],total_rows=1,
                rows=[{'股票代码':code,'上市日期':'2025-03-07'}]))
    r=asyncio.run(_explain_listing(Client(),'sh600123',{'2025-03-07'},
        dict(status='missing_observations',missing_dates=['2025-03-06'])))
    assert r['status']==expected


def test_terminated_etf_does_not_query_market_or_substitute_nav():
    from sec_agent.research_foundation.daily_prices import daily_prices
    result=asyncio.run(daily_prices(None,'CN_ETF',
        dict(symbol='sh511280',start_date='20250501',end_date='20250506'),{},lambda:1))
    assert result['status']=='outside_listing_period' and not result['provider_called']


def test_daily_prices_rate_limit_and_unchanged_price_basis():
    from sec_agent.research_foundation.daily_prices import daily_prices
    from types import SimpleNamespace
    called=[]
    class Client:
        async def call_tool(self, name, args):
            called.append(args['name'])
            if args['name']=='stock_hk_hist':
                return SimpleNamespace(is_error=True,content=[SimpleNamespace(text='429')])
            return SimpleNamespace(is_error=False,structured_content=dict(name=args['name'],total_rows=1,
                rows=[dict(date='2024-04-03',open=2,high=4,low=1,close=3,volume=800)]))
    cooldown={}
    for i in range(2):
        data=asyncio.run(daily_prices(Client(),'HK',dict(symbol='00700',start_date='20240403',
            end_date='20240403'),cooldown,lambda:1))
        assert data['items']==[dict(date='2024-04-03',open=2,high=4,low=1,close=3)]
        assert data['attempts'][0]['status']==('cooldown' if i else 'rate_limited')
    assert called==['stock_hk_hist','stock_hk_daily','stock_hk_daily']


def test_daily_prices_search_older_windows_without_splicing():
    from datetime import date,timedelta
    from types import SimpleNamespace
    from sec_agent.research_foundation.daily_prices import daily_prices
    class Client:
        async def call_tool(self,name,args):
            i=args['offset'] if args['offset']>=0 else 4000
            rows=[dict(date=(date(2001,1,1)+timedelta(days=j)).isoformat(),
                       high=3,low=1,open=2,close=2) for j in range(i,i+1000)]
            return SimpleNamespace(is_error=False,structured_content=dict(
                name=args['name'],total_rows=5000,offset=i,rows=rows))
    data=asyncio.run(daily_prices(Client(),'US',dict(symbol='ABC',start_date='20010301',
            end_date='20010310'),{},lambda:1))
    assert len(data['items'])==10 and data['attempts'][0]['requests']<=6


@pytest.mark.parametrize('change', [dict(symbol='sz600519'),dict(adjust='qfq'),
                                    dict(end_date='20990101'),dict(start_date='20201201')])
def test_daily_prices_reject_mismatched_exchange_adjustment_or_time(change):
    from sec_agent.research_foundation.daily_prices import daily_prices
    p=dict(symbol='sh600519',start_date='20240301',end_date='20240306')
    with pytest.raises(ValueError):
        asyncio.run(daily_prices(None,'CN_A',{**p,**change},{},lambda:1))


@pytest.mark.parametrize('conflict',[False,True])
def test_ccgp_preserves_original_notice_identity_and_missing_index(conflict):
    def handler(req):
        if '/dfgg/' in req.url.path:
            return httpx.Response(403)
        if req.url.path.endswith('index.htm'):
            return httpx.Response(200,text='<li><a title="测试货物中标公告" href="./202503/t20250301_112233.htm">公告</a><em>2025-03-01 16:27</em></li>')
        title='另一份公告' if conflict else '测试货物中标公告'
        return httpx.Response(200,text='<meta name="PubDate" content="2025-03-01 16:27"><h2>'+title+'</h2>'
                              '<div class="vF_detail_content"><p>'+'采购内容和实际单位。'*10+'</p></div>')
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    data=visible_call(tool,dict(source='ccgp_awards',query='测试货物',period='2025-03'),[])
    assert len(data['incomplete_indexes'])==1
    if conflict:
        assert data['status']=='publication_identity_conflict' and not data['items']
    else:
        assert data['items'][0]['identifier']=='112233' and data['items'][0]['original_excerpt']


def test_ferc_docket_is_bounded_by_project_and_document(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_series import _notice_entries
    text=('Federal Register / Vol. 90 / Tuesday, June 10, 2025 / Notices '
          'Docket Numbers: ER25-023-000. Applicants: Midcontinent Independent System Operator. '
          'Description: J110. Filed Date: 6/4/25. Accession Number: 20250604-0003. '
          'FR Doc. 2025-11111 Filed. '
          'Docket Numbers: ER25-021-000. Applicants: Midcontinent Independent System Operator. '
          'Description: J1101. Filed Date: 6/5/25. Accession Number: 20250605-0012. '
          'Docket Numbers: ER25-022-000. Applicants: Midcontinent Independent System Operator. '
          'Description: J110. Filed Date: 6/6/25. Accession Number: 20250606-0100. FR Doc. 2025-11112 Filed.')
    monkeypatch.setattr('pypdf.PdfReader',lambda _:SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda:text)]))
    rows=_notice_entries(b'','2025-11112',date(2025,6,10),'J110')
    assert [r['accession'] for r in rows]==['20250606-0100']
    assert 'J1101' not in rows[0]['excerpt']


def test_ferc_empty_index_does_not_imply_no_regulatory_record():
    tool=official_research_tool(transport=httpx.MockTransport(lambda _:httpx.Response(200,json={'count':0}))).tool
    assert visible_call(tool,dict(source='miso_notices',identifier='J123'),[])['status']=='notice_evidence_unconfirmed'


def test_queue_keeps_duplicate_numbers_and_distinct_record_ids():
    hits = []
    def handler(request):
        hits.append(request)
        return httpx.Response(200, json=[
            dict(projectNumber='J9', id=i, applicationStatus='Active', state=state, queueDate='2024-03-01')
            for i, state in enumerate(['IA', ''], 1)])
    tool = official_research_tool(transport=httpx.MockTransport(handler)).tool
    args = dict(source='miso_queue', identifier='j9', limit=1)
    first = visible_call(tool, args, [])
    second = visible_call(tool, dict(args, offset=first['next_offset']), [])
    assert first['items'][0]['id'] == 1 and second['items'][0]['id'] == 2
    assert len(hits) == 1 and second['reused_snapshot'] and first['source_missing_state'] == 1
    filtered = visible_call(tool, dict(args,query='IA',period='2024'), [])
    assert filtered['total_matches'] == 1
    assert visible_call(tool, dict(args, period='2024-13'), [])['status']=='invalid_parameters'


def test_survey_missing_is_not_zero_and_adjustment_cannot_change():
    def handler(request):
        return httpx.Response(200, text="surveyDate,GACDISA,ASCDISA\n2023-03-31,0,ND\n")
    tool = official_research_tool(transport=httpx.MockTransport(handler)).tool
    args = dict(source='nyfed_empire', query='SA', period='2023-03')
    assert visible_call(tool, args, [])['items'][0]['diffusion_indices']==dict(GACDISA=0, ASCDISA=None)
    assert visible_call(tool, dict(args,query='NSA'), [])['status']=='provider_response_invalid'
    assert visible_call(tool, dict(args,identifier='GACDINA'), [])['status']=='invalid_parameters'


@pytest.mark.parametrize("conflict", [False, True])
def test_release_uses_masthead_and_index_even_when_url_date_differs(conflict):
    def handler(request):
        if request.url.path.endswith('/'):
            li='<li><a href="./202511/t20251129_51.html" title="工业生产">公告</a><span>2025-11-30</span></li>'
            return httpx.Response(200, text='<ul>'+li*3+'</ul>')
        day='29' if conflict else '30'
        return httpx.Response(200, text=(
            '<meta name="PubDate" content="2025/11/'+day+' 09:30"><meta name="ArticleTitle" content="工业生产">'
            '<div class="txt-content"><p>上月生产</p><table><tr><td colspan="2">单位</td></tr></table></div>'))
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    args=dict(source='nbs_releases', query='工业', period='2025-11')
    r=visible_call(tool,args,[])
    assert r['index_size']==1
    if conflict:
        assert r['status']=='publication_identity_conflict' and not r['items']
    else:
        assert r['publication']['published']=='2025-11-30'
        assert r['items'][1]['cells'][0]==dict(text='单位',colspan=2)
    assert visible_call(tool,dict(args,period='2024'),[])['status']=='no_match_in_latest_index'


@pytest.mark.parametrize('source', ['nbs_releases','miso_queue','nyfed_empire'])
def test_current_only_sources_do_not_backfill_vintages(source):
    tool=official_research_tool(research_as_of='2020-01-01',transport=httpx.MockTransport(lambda _: pytest.fail())).tool
    assert visible_call(tool,dict(source=source),[])['status']=='historical_vintage_unverified'


def test_filtered_search_keeps_recovery_visible_to_the_model():
    def handler(request):
        if request.url.params['cursor']=='*':
            return httpx.Response(200,json={'message':{'total-results':2,'next-cursor':'batch2',
                'items':[{'DOI':'10.1234/undated'}]}})
        return httpx.Response(429,headers={'Retry-After':'15'})
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    history=[HumanMessage(content='Find the papers')]
    args=dict(source='crossref',query='topic',limit=1)
    first=visible_call(tool,args,history)
    assert first['status']=='page_filtered' and first['next_offset']==1
    second=visible_call(tool,{**args,'offset':first['next_offset']},history)
    assert second['failure_reason']=='rate_limited'
    assert second['receipts'][0]['retry_after_seconds']==15 and second['next_step']


def test_paper_pages_reuse_relevance_order_and_reject_overlap():
    calls=[]
    def handler(request):
        assert request.url.params['sort']=='score' and request.url.params['order']=='desc'
        calls.append(request.url.params['cursor'])
        first=calls[-1]=='*'
        rows=[{'DOI':f'10.1234/{i}','published':{'date-parts':[[2020]]}} for i in ([1,2,3] if first else [3,4])]
        return httpx.Response(200,json={'message':{'total-results':5,'items':rows,'next-cursor':'batch2'}})
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    history=[HumanMessage(content='Find the papers')]
    args=dict(source='crossref',query='topic',limit=2)
    a=visible_call(tool,args,history)
    b=visible_call(tool,{**args,'offset':a['next_offset']},history)
    assert b['reused_snapshot'] and b['next_offset']==3 and calls==['*']
    assert [r['DOI'] for r in a['items']+b['items']]==['10.1234/1','10.1234/2','10.1234/3']
    c=visible_call(tool,{**args,'offset':3},history)
    assert c['status']=='search_results_changed' and not c['items'] and calls==['*','batch2','*']
    other=official_research_tool(transport=httpx.MockTransport(handler)).tool
    assert visible_call(other,{**args,'offset':2},history)['status']=='search_window_unavailable'


@pytest.mark.parametrize('mode',['same','missing','shifted','duplicated'])
def test_paper_overlap_requires_verified_full_prefix(mode):
    calls=[]
    def handler(request):
        calls.append(request.url.params['cursor'])
        refreshed={'same':[2,1,3,4],'missing':[2,9,3,4],
                   'shifted':[3,1,2,4],'duplicated':[2,1,2,4]}
        ids = ([1,2],[2,3],refreshed[mode])[len(calls)-1]
        rows=[{'DOI':f'10.1234/{i}','published':{'date-parts':[[2020]]}} for i in ids]
        return httpx.Response(200,json={'message':{'total-results':4,'items':rows,'next-cursor':'more'}})
    tool=official_research_tool(transport=httpx.MockTransport(handler)).tool
    args=dict(source='crossref',query='topic',limit=2)
    history=[HumanMessage(content='Find papers')]
    a=visible_call(tool,args,history)
    b=visible_call(tool,{**args,'offset':a['next_offset']},history)
    assert calls==['*','more','*']
    if mode in ('same','shifted'):
        assert bool(b.get('ranking_changed'))==(mode=='shifted')
        assert b['rechecked_prefix']==2 and b['next_offset'] is None
        assert [r['DOI'] for r in b['items']]==['10.1234/3','10.1234/4']
    else:
        assert b['status']=='search_results_changed' and not b['items']


def test_aktools_data_pages_match_captured_table_and_respect_scope():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.public_data import public_data_tool
    calls=[]
    class Native:
        async def __aenter__(self):
            return self
        async def __aexit__(self,*args):
            pass
        async def call_tool(self,name,args):
            calls.append(args)
            start=min(args['offset'],7)
            rows=[{'symbol':'a','value':i} for i in range(start,7)]
            payload=dict(name=args['name'],total_rows=7,rows=rows,offset=start,returned_rows=len(rows))
            return SimpleNamespace(is_error=False,structured_content=payload)
    tool=public_data_tool(client_factory=Native).tool
    history=[HumanMessage(content='Check each row')]
    base=dict(operation='data',interface='stock_zh_a_hist_tx',parameters={'symbol':'test'},limit=3)
    pages=[visible_call(tool,{**base,'offset':i},history) for i in (0,3,6)]
    assert [r['next_offset'] for r in pages]==[3,6,None]
    assert [r['value'] for page in pages for r in page['result']['rows']]==list(range(7))
    assert len(calls)==1 and len({p['window_sha256'] for p in pages})==1
    assert visible_call(tool,{**base,'offset':7},history)['status']=='offset_out_of_range'
    assert not visible_call(tool,{**base,'offset':3,'parameters':{'symbol':'other'}},history)['reused_snapshot']
    other=public_data_tool(client_factory=Native).tool
    assert not visible_call(other,{**base,'offset':3},history)['reused_snapshot']
    assert len(calls)==4


def test_aktools_bad_page_or_control_is_not_a_financial_result():
    from sec_agent.agent_runtime.public_data import public_data_tool, _page, interface_scope
    tool=public_data_tool(client_factory=lambda:pytest.fail('control must not dispatch')).tool
    for name in ['get_token','set_timeout','pro_api']:
        result=asyncio.run(tool.coroutine(operation='data',interface=name))[1]
        assert not result['provider_called'] and 'result' not in result
    with pytest.raises(ValueError):
        _page({'total_rows':12,'rows':[]},'fund',0,5,requested_start=0)
    with pytest.raises(ValueError):
        _page({'total_rows':3,'rows':[{}],'offset':1},'fund',0,5,requested_start=0)
    assert interface_scope(dict(name='fund',params=[dict(name='period')]))['time_filter'].startswith('period_')


def test_exchange_day_is_not_a_margin_table_or_zero_settlement():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.public_data import public_data_tool
    class Native:
        async def __aenter__(self):
            return self
        async def __aexit__(self,*args):
            pass
        async def call_tool(self,name,args):
            assert args['name']=='futures_hist_daily_cffex'
            rows=[dict(symbol='IF2401',date='20240102',close=100,settle=0,pre_settle=99),
                  dict(symbol='IF2402',date='20240102',close=110,settle=111,pre_settle=109)]
            return SimpleNamespace(is_error=False,structured_content=dict(
                name=args['name'],rows=rows,total_rows=2,returned_rows=2,offset=0))
    call=public_data_tool(client_factory=Native).tool.coroutine
    def get(key,day='20240102'):
        return asyncio.run(call(operation='data',interface='futures_daily_cffex',
                                parameters={'date':day},contract=key))[1]
    assert get('IF2401')['settlement_unverified']
    assert get('IF2402')['result']['rows'][0]['settle']==111
    assert get('IF2402','20240103')['status']=='provider_page_unconfirmed'
    assert get('IF2403')['status']=='no_matching_returned_record'
    assert get('IF0')['status']=='invalid_parameters'


def test_trade_admission_coalesces_public_calls_without_mixing_flows(tmp_path):
    from sec_agent.agent_runtime.official_research import OfficialSession,_trade_batch
    from sec_agent.research_foundation.public_provider_cache import PublicProviderCache
    calls=[]
    def handler(request):
        flow=request.url.params['flowCode']
        calls.append(flow)
        if flow=='X':
            return httpx.Response(429,headers={'Retry-After':'11'})
        return httpx.Response(200,json={'data':[{'freqCode':'M','flowCode':flow}],'count':1})
    async def send(flow):
        store=PublicProviderCache(tmp_path,provider='trade',spacing=0,daily_limit=None,ttl=60)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            s=OfficialSession(client,supplied_transport=True)
            meta={}
            status,rows=await _trade_batch(s,'https://example.org',dict(flowCode=flow),
                                          dict(flowCode=flow),'M',meta,cache=store)
            return status,meta,rows
    async def check():
        a,b=await asyncio.gather(send('M'),send('M'))
        assert a[2]==b[2] and {a[1]['cache_hit'],b[1]['cache_hit']}=={True,False}
        assert (await send('X'))[0]=='provider_rate_limited'
        again=await send('X')
        assert again[0]=='provider_cooldown' and 0<again[1]['retry_after_seconds']<=12
        assert not again[1]['request_dispatched']
        assert (await send('M'))[1]['cache_hit']
        assert calls==['M','X']
    asyncio.run(check())


def test_current_table_tail_verifies_dates_and_provider_offset():
    from types import SimpleNamespace
    from sec_agent.agent_runtime.public_data import public_data_tool
    class Native:
        async def __aenter__(self):
            return self
        async def __aexit__(self,*args):
            pass
        async def call_tool(self,name,args):
            assert args['offset']==-2
            return SimpleNamespace(is_error=False,structured_content=dict(
                name=args['name'],total_rows=8,returned_rows=2,offset=6,
                rows=[{'日期':'2025-01-02'},{'日期':'2025-01-01'}]))
    call=public_data_tool(client_factory=Native).tool.coroutine
    args=dict(operation='data',interface='currency_boc_safe',limit=1)
    first=asyncio.run(call(**args,offset=-2))[1]
    assert first['offset']==6 and first['next_offset']==7
    assert first['observed_dates']['last']=='2025-01-02'
    assert not first['observed_dates']['full_table']
    last=asyncio.run(call(**args,offset=7))[1]
    assert last['reused_snapshot'] and last['next_offset'] is None


def collect_pages(read, expected_ids, key):
    """Use the returned cursor. Compare with independent source IDs, including order."""
    offset, seen, pages = 0, [], []
    while True:
        page = read(offset)
        assert page["offset"] == offset and page["total_matches"] == len(expected_ids)
        assert page["status"] == ("ok" if expected_ids else "no_matching_returned_record")
        batch = [key(row) for row in page["items"]]
        assert batch or not expected_ids
        seen.extend(batch)
        assert seen == expected_ids[:len(seen)]
        pages.append(page)
        cursor = page["next_offset"]
        if cursor is None:
            assert seen == expected_ids
            return pages
        assert offset < cursor == len(seen) < len(expected_ids)
        offset = cursor


def accession(i):
    return f"0000000102-24-{i:06d}"


def fixture(source, count, *, mixed=False, amended=False, unavailable=False):
    nport = source == "sec_nport"
    form = "NPORT-P" if nport else "10-K" if source == "sec_filings" else "13F-HR"
    forms = {accession(i): form for i in range(1, (count if source == "sec_filings" else 1) + 1)}
    if amended:
        forms[accession(2)] = form + "/A"

    def respond(req):
        if unavailable:
            return httpx.Response(503)
        path = req.url.path
        if "companyconcept" in path:
            values = [dict(end=DATE, val=i, filed="2024-05-15", accn=accession(i))
                      for i in range(1, count + 1)]
            return httpx.Response(200, json=dict(cik=102, tag="Assets", taxonomy="us-gaap", units={"USD": values}))
        if "submissions" in path:
            recent = dict(accessionNumber=list(forms), form=list(forms.values()), reportDate=[DATE]*len(forms),
                          filingDate=["2024-05-15"]*len(forms), primaryDocument=["main.xml"]*len(forms))
            return httpx.Response(200, json=dict(cik=102, filings=dict(recent=recent, files=[])))
        if path.endswith("-index.htm"):
            acc = path.split("/")[-1].removesuffix("-index.htm")
            kind = forms[acc] if source != "sec_13f" else "INFORMATION TABLE"
            series = "<tr><td>Series S000000001</td></tr>" if nport else ""
            return httpx.Response(200, html=f"""
                <title>EDGAR Filing Documents for {acc}</title>Form {forms[acc]} - Filing
                <div class="infoHead">Filing Date</div><div>2024-05-15</div>
                <div class="infoHead">Period of Report</div><div>{DATE}</div>
                <table class="tableFile"><tr><td>1</td><td>description</td><td>
                <a href="main.xml">FILE</a></td><td>{kind}</td></tr>{series}</table>""")
        assert path.endswith("/main.xml") and source in {"sec_13f", "sec_nport"}
        if nport:
            records = "".join(f"""<invstOrSec><name>Fund holding</name><cusip>{CUSIP}</cusip>
                <balance>{i}</balance><units>PA</units><curCd>EUR</curCd><valUSD>{i*2}</valUSD>
                </invstOrSec>""" for i in range(1, count + 1))
            return httpx.Response(200, text=f"""<edgarSubmission xmlns="http://www.sec.gov/edgar/nport">
                <formData><genInfo><regCik>102</regCik><seriesId>S000000001</seriesId>
                <repPdDate>{DATE}</repPdDate></genInfo><fundInfo><netAssets>900</netAssets></fundInfo>
                <invstOrSecs>{records}</invstOrSecs></formData></edgarSubmission>""")
        # One unrelated row checks that the cursor counts matches, while citations use XML row numbers.
        records = "".join(f"""<infoTable><nameOfIssuer>Issuer</nameOfIssuer><titleOfClass>COM</titleOfClass>
            <cusip>{CUSIP if i else '000000001'}</cusip><value>{i*2}</value>
            <shrsOrPrnAmt><sshPrnamt>{i}</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
            {'<putCall>Call</putCall>' if mixed and i == count else ''}</infoTable>""" for i in range(count + 1))
        return httpx.Response(200, text=f"""<informationTable
            xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">{records}</informationTable>""")

    selectors = {"sec_13f": dict(security_id=CUSIP), "sec_nport": dict(series_id="S000000001"),
                 "sec_filings": dict(query=form), "sec_companyfacts": dict(query="Assets", unit="USD")}
    tool = official_research_tool(transport=httpx.MockTransport(respond), sec_user_agent="FinSight fixture").tool
    return tool, dict(source=source, identifier="102", period=DATE, **selectors[source])


@pytest.mark.parametrize("count,limit", [(0, 4), (1, 1), (3, 4), (4, 4), (5, 4), (12, 4),
                                         (12, None), (25, 25), (26, 25)])
def test_13f_visible_delivery(count, limit):
    tool, args = fixture("sec_13f", count)
    if limit:
        args["limit"] = limit
    history = [HumanMessage(content="Check a holding")]
    pages = collect_pages(lambda offset: visible_call(tool, dict(args, offset=offset), history),
                          list(range(2, count + 2)), lambda row: row["source_row"])
    assert len(pages) == max(1, (count + (limit or 10) - 1) // (limit or 10))
    if count:
        summary = pages[0]["items"][0]["filing_security_total"]
        assert (summary["shares"], summary["market_value_usd"], summary["rows"]) == (
            str(count*(count+1)//2), str(count*(count+1)), count)
        assert summary["accession"] == accession(1) and summary["cusip"] == CUSIP
    for page in pages:
        for row in page["items"]:
            assert (row["accession"], row["report_date"], row["cusip"]) == (accession(1), DATE, CUSIP)
            assert row["source_url"].endswith("/main.xml") and row["balance_unit"] == "SH"
            assert row["market_value_currency"] == "USD" and int(row["balance"]) == row["source_row"]-1


@pytest.mark.parametrize("policy", ["continuous_surface", "task_boundary", "legacy_window"])
@pytest.mark.parametrize("source", ["sec_filings", "sec_nport", "sec_companyfacts", "sec_13f"])
def test_exact_records_survive_context_projection(source, policy):
    tool, args = fixture(source, 5, mixed=True)
    history = [HumanMessage(content="Check the records")]
    holdings = source in ("sec_nport", "sec_13f")
    start = 2 if source == "sec_13f" else 1
    expected = list(range(start, start+5)) if holdings else [accession(i) for i in range(5, 0, -1)]
    if source == "sec_companyfacts":
        expected.reverse()  # XBRL observations are in chronological order, then accession ascending.
    pages = collect_pages(lambda offset: visible_call(tool, dict(args, offset=offset, limit=2), history, policy),
                          expected, lambda row: row["source_row" if holdings else "accession"])
    for page in pages:
        for row in page["items"]:
            assert "filing_security_total" not in row  # Option in the last row invalidates page-one totals.
            if source == "sec_nport":
                assert (row["series_id"], row["denomination_currency"], row["balance_unit"]) == (
                    "S000000001", "EUR", "PA")
            if source == "sec_companyfacts":
                assert (row["unit"], row["period_end"], row["concept"]) == ("USD", DATE, "Assets")


@pytest.mark.parametrize("source", ["sec_filings", "sec_nport", "sec_companyfacts", "sec_13f"])
def test_offset_past_end_does_not_report_missing_data(source):
    tool, args = fixture(source, 2)
    page = visible_call(tool, dict(args, offset=2), [HumanMessage(content="More")])
    assert page["total_matches"] == 2 and page["items"] == [] and page["next_offset"] is None
    assert page["status"] == "offset_out_of_range"


def test_amendment_candidates_can_be_paged_without_treating_them_as_positions():
    tool, args = fixture("sec_13f", 2, amended=True)
    history = [HumanMessage(content="Check versions")]
    for offset in (0, 1):
        page = visible_call(tool, dict(args, offset=offset, limit=1), history)
        assert page["status"] == "require_exact_accession"
        assert page["next_offset"] == (1 if offset == 0 else None)
        assert page["items"][0]["accession"] == accession(2-offset)
        assert "balance" not in page["items"][0]


def test_optional_mcp_catalog_follows_each_injected_port():
    from mcp import Client
    from sec_agent.research_foundation.mcp_server import (
        ResearchDataMCPDependencies, build_research_data_mcp_server,
    )
    ports = {
        "local_knowledge_reader": "search_local_knowledge",
        "reviewed_evidence_search_reader": "search_reviewed_evidence",
        "reviewed_evidence_reader": "read_reviewed_evidence",
        "financial_fact_reader": "query_company_financial_facts",
        "external_discovery": "search_external_sources",
        "external_capture": "capture_external_source",
    }

    def never_called(**kwargs):
        raise AssertionError("listing must not read data")

    async def check():
        for selected in [None, *ports]:
            readers = {selected: never_called} if selected else {}
            server = build_research_data_mcp_server(ResearchDataMCPDependencies(
                method_reader=never_called, **readers))
            async with Client(server) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                assert names.intersection(ports.values()) == ({ports[selected]} if selected else set())

    asyncio.run(check())


def test_outage_cannot_be_reported_as_an_empty_holding():
    tool, args = fixture("sec_13f", 2, unavailable=True)
    page = visible_call(tool, args, [HumanMessage(content="Check holdings")])
    assert page["status"] == "provider_unavailable" and page["items"] == []


def replay_holding(entry, raw):
    """Original information table with synthetic EDGAR discovery, never a live lookup."""
    row, expected = entry["filing"], entry["expected"]

    def respond(req):
        if "submissions" in req.url.path:
            recent = dict(accessionNumber=[row["accession"]], form=[row["form"]],
                          reportDate=[row["report_date"]], filingDate=[row["filing_date"]],
                          primaryDocument=["main.htm"])
            return httpx.Response(200, json=dict(cik=int(row["cik"]), filings=dict(recent=recent, files=[])))
        if str(req.url) == row["filing_index_url"]:
            return httpx.Response(200, html=f"""
                <title>EDGAR Filing Documents for {row['accession']}</title>Form {row['form']} - Filing
                <div class="infoHead">Filing Date</div><div>{row['filing_date']}</div>
                <div class="infoHead">Period of Report</div><div>{row['report_date']}</div>
                <table class="tableFile"><tr><td>2</td><td>description</td><td>
                <a href="{entry['url'].split('/')[-1]}">FILE</a></td><td>INFORMATION TABLE</td></tr></table>""")
        assert str(req.url) == entry["url"]
        return httpx.Response(200, content=raw)

    tool = official_research_tool(transport=httpx.MockTransport(respond), sec_user_agent="FinSight fixture").tool
    for limit in (None, 4):
        args = dict(source="sec_13f", identifier=str(int(row["cik"])),
                    period=row["report_date"], security_id=row["cusip"])
        if limit:
            args["limit"] = limit
        history = [HumanMessage(content="Check this position")]
        rows = []
        while True:
            result = visible_call(tool, dict(args, offset=len(rows)), history)
            assert result["status"] == "ok" and result["total_matches"] == expected["rows"]
            assert result["offset"] == len(rows) and result["items"]
            rows.extend(result["items"])
            if result["next_offset"] is None:
                break
            assert result["next_offset"] == len(rows) < expected["rows"]
        total = rows[0]["filing_security_total"]
        assert total["accession"] == row["accession"] and total["cusip"] == row["cusip"]
        assert len(rows) == len({r["source_row"] for r in rows}) == expected["rows"] == total["rows"]
        for field, key in (("balance", "shares"), ("market_value_usd", "value")):
            assert sum(int(r[field]) for r in rows) == expected[key] == int(total["shares" if key == "shares" else field])


if os.environ.get("FIN_REPLAY_ROOT"):
    import hashlib
    import re
    import sqlite3
    import zlib
    from contextlib import closing

    root = Path(os.environ["FIN_REPLAY_ROOT"]).resolve()
    examples = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    if not examples:
        raise ValueError("Empty replay manifest")

    def test_replay_store_integrity():
        with closing(sqlite3.connect((root / "sources.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            assert not db.execute("SELECT 1 FROM provenance LEFT JOIN originals USING(sha) "
                                  "WHERE compressed IS NULL OR url='' OR session='' OR observed=''").fetchone()
            for sha, data in db.execute("SELECT sha, compressed FROM originals"):
                assert hashlib.sha256(zlib.decompress(data)).hexdigest() == sha
                assert db.execute("SELECT 1 FROM provenance WHERE sha=?", (sha,)).fetchone()

    @pytest.mark.parametrize("entry", examples, ids=lambda e: e["kind"] + "-" + e["sha"][:12])
    def test_original_replay(entry):
        from sec_agent.agent_runtime.technical_endpoints import Endpoint, decode

        with closing(sqlite3.connect((root / "sources.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            blob = db.execute("SELECT compressed FROM originals JOIN provenance USING(sha) "
                              "WHERE sha=? AND url=? AND session=?",
                              (entry["sha"], entry["url"], entry["session"])).fetchone()
            assert blob
            raw = zlib.decompress(blob[0])
        assert hashlib.sha256(raw).hexdigest() == entry["sha"]
        if entry["kind"] == "sec_13f":
            return replay_holding(entry, raw)
        mime = {"pdf": "application/pdf", "html": "text/html"}[entry["kind"]]
        endpoint = Endpoint("original", (entry["terms"][0],), entry["url"], entry["kind"])
        text = " ".join(decode(endpoint, raw, mime))
        def normalize(value):
            return re.sub(r"[\s,]+", "", value.casefold())
        body = normalize(text)
        missing = [word for word in entry["terms"] if normalize(word) not in body]
        assert not missing, missing
