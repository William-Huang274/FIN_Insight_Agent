import asyncio
from datetime import date, datetime, timezone
from io import BytesIO

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from sec_agent.agent_runtime.daily_market import daily_closes, daily_market_tool
from sec_agent.research_foundation.company_disclosures import cninfo_announcement_metadata
from sec_agent.research_foundation.external_sources import ExternalSourceError, FetchedPage, StaticHTTPPageFetcher
from sec_agent.research_foundation.publication_metadata import extract_publication_metadata
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest


def test_long_pdf_keeps_exact_page_and_rejects_invalid_page():
    writer = PdfWriter()
    for index in range(252):
        page = writer.add_blank_page(100,100)
        if index not in (0, 251):
            continue
        font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),
                                 NameObject('/Subtype'):NameObject('/Type1'),
                                 NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 10 50 Td (Physical page {index+1}) Tj ET'.encode())
        page.replace_contents(stream)
    buffer = BytesIO()
    writer.write(buffer)
    args = (buffer.getvalue(), 'https://publisher.example/file.pdf', 200, 'application/pdf', 3_000_000)
    head = StaticHTTPPageFetcher._decode(*args)
    tail = StaticHTTPPageFetcher._decode(*args, pdf_page=252)
    assert (head.pdf_window.first_page, head.pdf_window.last_page, head.pdf_window.page_count) == (1, 3, 252)
    assert 'Physical page 252' not in head.extracted_text
    assert tail.extracted_text == 'Physical page 252'
    assert head.pdf_window.original_sha256 == tail.pdf_window.original_sha256
    with pytest.raises(ExternalSourceError, match='capture_pdf_page_outside_document'):
        StaticHTTPPageFetcher._decode(*args, pdf_page=253)
    with pytest.raises(ExternalSourceError, match='not_an_original_pdf'):
        StaticHTTPPageFetcher._decode(b'<html>replacement</html>', *args[1:], pdf_page=1)
    with pytest.raises(ValueError, match='pdf_page_requires_exact_public_document_read'):
        SourceDocumentRequest(source_space='library', operation='read', document_id='DOC::1', pdf_page=2)


def test_german_government_date_rejects_machine_visible_mismatch():
    url = 'https://www.bundesregierung.de/breg-de/aktuelles/example-12345'
    text = """<main><div class="bpa-article-header-inner"><h2 class="bpa-topline-title-wrapper">Title</h2>
    <p class="bpa-article-header-date"><time datetime="2025-10-29T07:00:00Z">
    Mittwoch, 29. Oktober 2025</time></p></div></main>"""
    result = extract_publication_metadata(text,url=url)
    assert [(x.kind,x.day) for x in result.evidence] == [('published',date(2025,10,29))]
    assert not extract_publication_metadata(text.replace('Mittwoch, 29.', 'Donnerstag, 30.'),url=url).evidence
    assert not extract_publication_metadata(text,url=url.replace('www.bundesregierung.de','www.example.com')).evidence


def test_cninfo_catalog_binds_observed_attachment_and_shanghai_publication_day():
    url = 'https://static.cninfo.com.cn/finalpage/2026-03-28/1225045351.PDF'
    row = {'announcementId':'1225045351', 'announcementTime':1774627200000,
           'adjunctUrl':'finalpage/2026-03-28/1225045351.PDF', 'announcementTitle':'年度报告'}
    assert cninfo_announcement_metadata({'announcement':row},url) == (date(2026,3,28),'年度报告')
    row['adjunctUrl'] = 'finalpage/2026-03-28/1225045350.PDF'
    with pytest.raises(ExternalSourceError, match='cninfo_announcement_identity_unconfirmed'):
        cninfo_announcement_metadata({'announcement':row},url)


def test_h10_quotes_keep_reported_direction_and_verified_units():
    from sec_agent.agent_runtime.daily_market import h10_observations, _H10_SYMBOLS
    assert {pair for pair, (country, _) in _H10_SYMBOLS.items() if country.startswith('*')} == {
        'AUD/USD', 'NZD/USD', 'EUR/USD', 'GBP/USD'}
    assert all(pair.endswith('/USD') == row[0].startswith('*') for pair,row in _H10_SYMBOLS.items())
    source = """<div class="dates">Release Date: January 5, 2026</div>
    <table class="statistics"><tr><th>COUNTRY</th><th>CURRENCY</th><th>Dec. 31</th><th>Jan. 1</th></tr>
    <tr><th>*EMU MEMBERS</th><td>EURO</td><td>1.1730</td><td>ND</td></tr></table>"""
    with pytest.raises(ValueError, match='direction'):
        h10_observations(source,date(2026,1,5),'EUR/USD')
    source += '* U.S. dollars per currency unit.'
    assert h10_observations(source,date(2026,1,5),'EUR/USD') == [
        dict(value='1.1730',observation_date='2025-12-31',published_on='2026-01-05',unit='USD per EUR')]
    with pytest.raises(ValueError, match='series'):
        h10_observations(source.replace('*EMU','EMU'),date(2026,1,5),'EUR/USD')
    with pytest.raises(ValueError, match='denomination'):
        h10_observations(source.replace('2026','2020').replace('*EMU MEMBERS','VENEZUELA')
                         .replace('EURO','BOLIVAR'), date(2020,1,5),'USD/VES')


def test_h10_calendar_requires_one_eligible_release():
    import json
    calls = []
    class Calendar:
        async def fetch(self,url,*,timeout_seconds):
            calls.append(url)
            if url.endswith('releaseDates.json'):
                text = json.dumps([{'Months':[{'Dates':['20250106','20250107','20250113']}]}])
            else:
                text = """<div class="dates">Release Date: January 6, 2025</div>
                <table class="statistics"><tr><th>COUNTRY</th><th>CURRENCY</th><th>Dec. 31</th></tr>
                <tr><th>JAPAN</th><td>YEN</td><td>157.2</td></tr></table>"""
            return FetchedPage(final_url=url,html=text)
    def get(cutoff):
        tool=daily_market_tool(research_as_of=cutoff,fetcher=Calendar(),
            clock=lambda:datetime(2025,2,20,tzinfo=timezone.utc)).tool
        return asyncio.run(tool.coroutine(source_kind='fed_h10',symbol='USD/JPY',
            start_date=date(2024,12,31),end_date=date(2024,12,31)))[1]
    assert get('2025-01-05')['status']=='release_after_research_cutoff_or_not_confirmed'
    assert not calls
    assert get('2025-01-06')['observations'][0]['published_on']=='2025-01-06'
    assert get('2025-01-09')['release_candidates']==['2025-01-06','2025-01-07']
    assert len(calls)==3


def test_h10_checks_release_cutoff_before_transport_and_keeps_date_roles():
    source = """<div class="dates">Release Date: November 23, 2026</div>
    <table class="statistics"><tr><th>COUNTRY</th><th>CURRENCY</th><th>Nov. 20</th></tr>
    <tr><th>CHINA, P.R.</th><td>YUAN</td><td>6.6700</td></tr></table>"""
    calls = []
    class Endpoint:
        async def fetch(self, url, *, timeout_seconds):
            calls.append(url)
            return FetchedPage(final_url=url,html=source)
    args = dict(source_kind='fed_h10',symbol='USD/CNY',start_date=date(2026,11,20),
                end_date=date(2026,11,20),release_date=date(2026,11,23))
    clock = lambda:datetime(2026,11,24,15,tzinfo=timezone.utc)
    early = daily_market_tool(research_as_of='2026-11-22',fetcher=Endpoint(),clock=clock).tool
    assert asyncio.run(early.coroutine(**args))[1]['status'] == 'release_after_research_cutoff_or_not_confirmed'
    assert not calls
    after = daily_market_tool(research_as_of='2026-11-23',fetcher=Endpoint(),clock=clock).tool
    result = asyncio.run(after.coroutine(**args))[1]
    assert result['observations'] == [{'observation_date':'2026-11-20','value':'6.6700',
                                      'unit':'CNY per USD','published_on':'2026-11-23'}]
    assert result['items'][0]['source_locator']['capture_receipt_digest']


def test_fund_daily_uses_exchange_day_and_keeps_nav_and_publication_unverified():
    result = {'meta':{'symbol':'VFIAX','instrumentType':'MUTUALFUND','currency':'USD',
                      'exchangeTimezoneName':'America/New_York','dataGranularity':'1d'},
              'timestamp':[int(datetime(2026,11,21,2,tzinfo=timezone.utc).timestamp())],
              'indicators':{'quote':[{'close':[600.0]}],'adjclose':[{'adjclose':[599.0]}]}}
    fixture = {'chart':{'result':[result]}}
    day = date(2026,11,20)
    rows, identity = daily_closes(fixture,'VFIAX',day,day,datetime(2026,11,22,tzinfo=timezone.utc))
    assert rows == [{'observation_date':'2026-11-20','value':'600.0','unit':'USD','published_on':None}]
    assert identity['instrument_type'] == 'MUTUALFUND'
    result['meta']['dataGranularity'] = '1h'
    with pytest.raises(ValueError, match='daily_provider_identity_or_interval_mismatch'):
        daily_closes(fixture,'VFIAX',day,day,datetime(2026,11,22,tzinfo=timezone.utc))
