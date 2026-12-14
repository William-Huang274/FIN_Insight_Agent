import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from sec_agent.research_foundation.external_sources import FetchedPage
from sec_agent.research_foundation.official_publication_dates import government_budget_attachment
from sec_agent.research_foundation.official_reference_lookup import (
    has_treasury_maturity, official_scope, same_filing_issuer, sse_bond_code,
    sse_treasury_listing, treasury_maturity, treasury_result_day,
)
from sec_agent.research_foundation.public_evidence_focus import budget_revenue_evidence, numbered_pdf_evidence
from sec_agent.research_foundation.public_news_copies import dated_wire_query, verify_attributed_wire_edition


def test_numbered_pdf_focus_excludes_index_and_preserves_physical_offset():
    front = 'Contents\nArticle 45........75\nArticle 46........76\n'
    second = 'Article 45\nEntry into force\nThis measure applies from July.\n'
    third = 'Article 46\nTechnical annex\n'
    window = SimpleNamespace(first_page=12, page_starts=(0, len(front), len(front) + len(second)))
    text = front + second + third
    assert numbered_pdf_evidence(text, window, 'find Article 45 in Regulation 2025/1689') == (
        13, len(front), len(front) + len(second))
    assert numbered_pdf_evidence(text, window, 'compare Articles 45 and Article 46 and Article 45') is None
    assert numbered_pdf_evidence(front + second + third.replace('46', '45'), window, 'Article 45') is None


def test_resolution_does_not_use_other_dates_or_weaken_money_source():
    query = 'U.S. Treasury 10-year note new issue maturity November 15 2035 auction results'
    assert treasury_maturity(query) == date(2035, 11, 15)
    assert treasury_maturity(query.replace('Treasury', 'Corporate')) is None
    url = 'https://treasurydirect.gov/instit/annceresult/press/preanre/2025/R_20251112_2.pdf'
    text = 'For Immediate Release\nCONTACT: Treasury Auctions\nNovember 12, 2025\nTREASURY AUCTION RESULTS\nCUSIP'
    assert treasury_result_day(url, text) == date(2025, 11, 12)
    assert treasury_result_day(url, text.replace('2025\n', '2025 202-504-3550\n')) == date(2025, 11, 12)
    assert treasury_result_day(url, text.replace('November 12', 'November 13')) is None
    assert treasury_result_day(url.replace('treasurydirect.gov', 'other.gov'), text) is None
    assert official_scope('Reserve Bank of India policy repo rate') == ('rbi.org.in',)
    assert official_scope('financial market projections') == ()
    assert same_filing_issuer('EXAMPLE MOTOR CORPORATION', 'Example Motor Corp')
    assert not same_filing_issuer('EXAMPLE MOTOR FINANCE CORPORATION', 'Example Motor Corp')


def test_budget_attachment_requires_publisher_label_host_and_year():
    parent = 'https://finance.city.gov.cn/open/content/post_81230.html'
    anchor = '<a class="nfw-cms-attachment" href="/attachment/1/1234/87621.pdf">2025年市级政府预算公开.pdf</a>'
    html = '<h1>2025年市级财政预算</h1>' + anchor
    assert government_budget_attachment(parent, html, '2025年全市预算') == (
        'https://finance.city.gov.cn/attachment/1/1234/87621.pdf', '2025年市级政府预算公开.pdf')
    assert government_budget_attachment(parent, html, '2026年全市预算') is None
    assert government_budget_attachment(parent, html.replace('href="/attachment', 'href="https://other.gov.cn/attachment'),
                                        '2025年全市预算') is None
    assert government_budget_attachment(parent, html + anchor.replace('87621', '87622'), '2025年全市预算') is None


def test_budget_focus_uses_the_requested_draft_and_preserves_the_page():
    parent = 'https://finance.city.gov.cn/open/content/post_81230.html'
    html = ('<h1>2026年市级财政预算</h1><h1>2026年市级财政预算</h1>'
            '<a class="nfw-cms-attachment" href="/attachment/1/1234/87621.pdf">2026年政府预算公开</a>'
            '<a class="nfw-cms-attachment" href="/attachment/1/1234/88621.pdf">2026年市级预算草案</a>')
    query = '2025年预算执行 2026年预算草案 全市 一般公共预算 收入'
    assert government_budget_attachment(parent, html, query) == (
        'https://finance.city.gov.cn/attachment/1/1234/88621.pdf', '2026年市级预算草案')
    prior = '2025年全市一般公共预算收入1,200.2亿元。'
    target = '2026 年全市一般公共预算收入\n1,248.8 亿元。'
    window = SimpleNamespace(first_page=1, page_starts=(0, len(prior)))
    assert budget_revenue_evidence(prior + target, window, query) == (2, len(prior), len(prior + target))
    assert budget_revenue_evidence(prior + target, window, query.replace('全市', '市级')) is None


def test_complete_budget_release_link_is_readable_without_a_render(monkeypatch):
    from sec_agent.research_foundation.public_origin import PublicOriginFetcher

    url = 'https://finance.city.gov.cn/open/content/post_81230.html'
    html = ('<html><head><title>2026年市级财政预算</title>'
            '<meta name="PubDate" content="2026-02-10 11:20:35"></head><body>'
            '<a class="nfw-cms-attachment" href="/attachment/1/1234/88621.pdf">2026年市级预算草案</a>'
            '</body></html>')
    page = FetchedPage(final_url=url, html=html, content_type='text/html', status_code=200)
    class Static:
        async def fetch(self, url, *, timeout_seconds):
            return page
    class Browser:
        async def fetch(self, url, *, timeout_seconds):
            pytest.fail("A source with a verified budget attachment already exposes its document link")
    monkeypatch.setattr('sec_agent.research_foundation.public_origin.needs_render', lambda html: True)
    assert asyncio.run(PublicOriginFetcher(Static(), Browser()).fetch(url, timeout_seconds=10)) == page


def test_sse_issue_requires_exact_code_and_a_publisher_signed_notice():
    name = '2024年记账式附息（二十一期）国债'
    url = 'https://static.sse.com.cn/disclosure/bond/announcement/bookentry/c/new/2024-10-24/019758_20241024_N1JL.pdf'
    body = f'关于{name}上\n市交易的通知\n证券代码为“019758”。\n上海证券交易所\n二〇二四年十月二十四日'
    assert sse_bond_code('上交所019758国债 2026-11-30 收盘') == '019758'
    assert sse_bond_code('上交所019758和019759国债') is None
    assert sse_treasury_listing(url, body) == (date(2024, 10, 24), name)
    assert sse_treasury_listing(url, body.replace('019758', '019759')) is None
    assert sse_treasury_listing(url, body.replace('二十四日', '二十五日')) is None
    repayment = f'<p>记账式国债到期兑付</p><table><tr><td>{name}</td><td>10月25日</td></tr></table>'
    assert has_treasury_maturity(repayment, name)
    assert not has_treasury_maturity(repayment, name.replace('二十一', '二十'))


@pytest.mark.parametrize('article_date,credit,accepted', [
    ('2026-11-30', 'Reuters', True),
    ('2026-12-01', 'Reuters', False),
    ('2026-11-30', 'Example Press', False),
])
def test_named_wire_needs_page_credit_date_and_topic(article_date, credit, accepted):
    scope = dated_wire_query('Reuters November 30 2026 semiconductor supply advanced packaging company news')
    url = 'https://whtc.com/2026/11/30/semiconductor-packaging-supply/'
    title = 'Semiconductor company expands advanced packaging supply'
    lede = ('The semiconductor company announced a new supply agreement for advanced packaging on Monday, '
            'following a wider review of production and capacity in the region.')
    detail = ('Manufacturers described the new agreement in a public briefing, saying the equipment purchases '
              'will take place in phases and the first stage begins next spring.')
    html = f'''<html><head><link rel="canonical" href="{url}">
      <script type="application/ld+json">{{"@type":"NewsArticle", "headline":"{title}",
        "datePublished":"{article_date}T10:00:00Z"}}</script></head>
      <body><main><h1>{title}</h1><article><div>{credit}</div><p>{lede}</p><p>{detail}</p>
      </article></main></body></html>'''
    page = FetchedPage(final_url=url, html=html, content_type='text/html', status_code=200)
    result = verify_attributed_wire_edition(page, url, *scope)
    assert (result is not None) == accepted
    if result:
        assert result[1].publisher_url is None
        assert result[1].match_basis == 'attributed_edition_for_dated_query'


@pytest.mark.parametrize('query,expected', [
    ('BND Vanguard Total Bond Market ETF historical close November 30 2026 BND market price USD',
     ('BND', date(2026, 11, 30))),
    ('BND 2026 年 11 月 30 日未复权收盘价', ('BND', date(2026, 11, 30))),
    ('BND and AGG historical close November 30 2026', None),
    ('BND historical close November 30 2026 vs 2026-11-20', None),
    ('BND 2026-11-30 收盘净值', None),
    ('BND adjusted closing price 2026-11-30', None),
])
def test_daily_close_routes_only_an_exact_observation(query, expected):
    from sec_agent.agent_runtime.daily_market import daily_close_query

    assert daily_close_query(query) == expected


def test_web_entry_uses_bound_daily_observations_without_web_search(tmp_path):
    from uuid import uuid4
    from sec_agent.agent_runtime.conversation_web import public_web_tool

    async def no_web(**kwargs):
        pytest.fail('An exact daily close must use the authorized native market tool')

    async def daily(**kwargs):
        assert kwargs == dict(source_kind='provider_daily_close', symbol='BND',
                              start_date=date(2026, 11, 30), end_date=date(2026, 11, 30))
        return '', {'status':'ok', 'items':[{'source_url':'https://finance.yahoo.com/quote/BND/'}],
                    'observations':[{'value':'71.37','unit':'USD'}]}

    web = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest='e'*64,
                          cache_root=tmp_path, reader=no_web, daily_market=SimpleNamespace(coroutine=daily))
    _, result = asyncio.run(web.tool.coroutine(operation='search', query='BND closing price November 30 2026'))
    assert result['requested_data_route'] == 'read_daily_market_observations'
    assert result['observations'][0]['value'] == '71.37'


def test_company_sources_reuses_deployment_edgar_contact(monkeypatch):
    from sec_agent.research_foundation.company_disclosures import CompanySources, earnings_release_filing

    monkeypatch.delenv('SEC_USER_AGENT', raising=False)
    monkeypatch.setenv('FINSIGHT_SEC_CONTACT_EMAIL', 'set')
    monkeypatch.setattr('financial_facts.sec_snapshot.sec_user_agent_from_environment', lambda: 'FinSight test contact')
    companies = CompanySources(None, None)
    assert companies.sec.user_agent == 'FinSight test contact'
    feb = ('8-K', date(2026, 2, 9), date(2026, 2, 9), '0000000000-26-000001', 'example.htm')
    mar = ('8-K', date(2026, 3, 9), date(2026, 3, 9), '0000000000-26-000002', 'example.htm')
    raw = 'Example issuer fiscal 2026 fourth quarter earnings results February 2026'
    assert earnings_release_filing(raw, [mar, feb]) == feb
    assert earnings_release_filing(raw + ' compared February 2025', [mar, feb]) is None
    assert earnings_release_filing(raw + ' official website', [mar, feb]) is None


def test_official_scoped_backup_verifies_source_without_exa():
    from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery
    from sec_agent.research_foundation.external_sources import (
        ExternalSourceCapture, ExternalSourceDiscovery, ExternalSourceError, ProviderHit, PublicURLGuard,
    )
    from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest
    from sec_agent.research_foundation.web_source_navigation import WebSourceReader
    from test_public_source_recovery import request

    source = 'https://www.bls.gov/news.release/cpi.htm'

    class Exa:
        provider_id = 'exa_hosted_mcp_web_search'

        async def search(self, query):
            raise ExternalSourceError('exa_skipped_after_task_limit')

        async def fetch(self, *args, **kwargs):
            pytest.fail('Date verification must not dispatch a limited Exa fetch')

    class Regional:
        provider_id = 'fixture_regional'

        async def search(self, query):
            assert query.include_domains == ('bls.gov',)
            assert 'site:bls.gov' in query.query
            return [ProviderHit(url='https://news.example.com/cpi', title='Out of scope'),
                    ProviderHit(url=source, title='Consumer Price Index release')]

    class Origin:
        async def fetch(self, url, **kwargs):
            assert url == source
            return FetchedPage(final_url=url, status_code=200,
                html=f'<html><head><link rel="canonical" href="{source}">'
                '<meta property="article:published_time" content="2026-11-10T09:30:00Z"></head>'
                '<body><h1>Consumer Price Index Release</h1><p>Released November 10, 2026. '
                'This release reports the Consumer Price Index for the reference month. '
                'It describes the observed period, the units and the publication date. '
                'The complete published statement includes the official note.</p></body></html>')

    origin = Origin()
    service = DatedWebDiscovery(ExternalSourceDiscovery(primary=Exa()), Exa(), origin_fetcher=origin,
        regional_discovery=ExternalSourceDiscovery(primary=Regional()), exa_quota=SimpleNamespace(limited=True))
    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])
    reader = WebSourceReader(discovery=service, capture=ExternalSourceCapture(guard=guard,
        static_fetcher=origin, hosted_fetcher=Exa()))
    query = request('BLS October 2026 Consumer Price Index')

    async def exercise():
        scope = dict(run_scope=query.run_scope, branch_id=query.branch_id)
        found = await reader(request=SourceDocumentRequest(source_space='web', operation='search', query=query.query), **scope)
        [candidate] = found.items
        assert candidate['source_url'] == source
        read = await reader(request=SourceDocumentRequest(source_space='web', operation='read',
                             document_id=candidate['document_id']), **scope)
        [passage] = read.items
        assert passage['publication_date'] == '2026-11-10'
        assert 'observed period' in passage['passage']

    asyncio.run(exercise())


def test_budget_draft_year_is_bound_to_its_role_in_cross_year_labels():
    from sec_agent.research_foundation.official_publication_dates import government_budget_release_navigation

    parent = 'https://finance.city.gov.cn/open/content/post_81230.html'
    label = '2024年预算执行情况和2025年市级预算草案'
    html = ('<title>2025年市级财政预算</title><meta name="PubDate" content="2025-03-14">'
            f'<a class="nfw-cms-attachment" href="/attachment/1/1234/87621.pdf">{label}</a>')
    assert government_budget_release_navigation(parent, html)
    assert government_budget_attachment(parent, html, '2024年预算执行情况和2025年预算草案') == (
        'https://finance.city.gov.cn/attachment/1/1234/87621.pdf', label)
    assert government_budget_attachment(parent, html, '2024年预算草案和2025年预算执行情况') is None


def test_earnings_ticker_in_date_led_query_and_explicit_issuer_guard():
    from sec_agent.research_foundation.company_disclosures import issuer_match, explicit_issuer_match
    from sec_agent.research_foundation.external_sources import ExternalSourceError

    amd = {'ticker':'AMD', 'title':'ADVANCED MICRO DEVICES INC', 'cik_str':2488}
    other = {'ticker':'EX', 'title':'EXAMPLE MANUFACTURING CORP', 'cik_str':123}
    rows = [amd, other, {'ticker':'GAAP', 'title':'EXAMPLE ACCOUNTING', 'cik_str':321}]
    assert issuer_match(rows, 'In the February 2025 AMD earnings release, what was GAAP operating income?') == amd
    assert issuer_match(rows, 'AMD revenue and EX earnings') is None
    assert issuer_match(rows, 'What did GAAP earnings indicate?') is None
    assert explicit_issuer_match(rows, 'CIK:0000002488', 'Q4 operating income') == amd
    assert explicit_issuer_match(rows, 'AMD', 'Q4 operating income') == amd
    assert explicit_issuer_match(rows, 'Advanced Micro Devices', 'Q4 operating income') == amd
    more = rows + [dict(other, title='ADVANCED MICRO DEVICES LTD')]
    with pytest.raises(ExternalSourceError, match='unresolved'):
        explicit_issuer_match(more, 'Advanced Micro Devices', 'Q4 operating income')
    with pytest.raises(ExternalSourceError, match='unresolved'):
        explicit_issuer_match([dict(other, title='TEST HOLDINGS NORTH INC')], 'Test', '')
    with pytest.raises(ExternalSourceError, match='explicit_sec_issuer_conflicts_with_query'):
        explicit_issuer_match(rows, 'AMD', 'What was Example Manufacturing revenue?')


def test_disclosure_release_year_does_not_replace_explicit_fiscal_year():
    from datetime import date, datetime
    from sec_agent.research_foundation.company_disclosures import Issuer, earnings_release_filing

    filings = {'form':['8-K','8-K'], 'filingDate':['2026-02-03','2025-02-04'],
        'reportDate':['2026-02-03','2025-02-04'], 'items':['2.02','2.02'],
        'accessionNumber':['0000002488-26-000014','0000002488-25-000009'],
        'primaryDocument':['current.htm','prior.htm']}
    issuer = Issuer('AMD', {'cik':2488,'fiscalYearEnd':'1231','filings':{'recent':filings}}, [], '', None)
    query = 'In the February 2025 AMD earnings release, what was GAAP operating income in its fiscal 2024 fourth quarter?'
    request = SimpleNamespace(query=query, run_scope=SimpleNamespace(research_as_of=datetime(2026, 12, 1)),
                              start_published_date=None,end_published_date=None)
    [row] = issuer.filings(request)
    assert row[1] == date(2025, 2, 4)
    assert earnings_release_filing(query, [row]) == row


def test_undated_search_reports_inapplicable_issuer_scope():
    from sec_agent.research_foundation.external_sources import ExternalSourceError
    from sec_agent.research_foundation.regional_search import SelectedSearchDiscovery

    with pytest.raises(ExternalSourceError, match='explicit_sec_issuer_requires_dated_disclosure_search'):
        asyncio.run(SelectedSearchDiscovery(None, None).search(SimpleNamespace(issuer='AMD')))
