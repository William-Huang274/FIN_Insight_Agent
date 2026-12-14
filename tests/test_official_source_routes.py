from datetime import date
from types import SimpleNamespace
import asyncio
import json

import pytest

from sec_agent.agent_runtime.bond_yields import bond_yield_tool, observed_yield
from sec_agent.agent_runtime.public_meetings import public_meeting_tool
from sec_agent.research_foundation.external_sources import ExternalSourceError
from sec_agent.research_foundation.government_publications import (
    federal_register_number, federal_register_query_url, resolve_federal_register,
)
from sec_agent.research_foundation.official_publication_dates import chinese_government_publication_day


def test_gov_publisher_dates_require_official_host_and_explicit_label():
    published = '【发布日期】\n2023-10-08\n实施时间\n2023-10-20'
    assert chinese_government_publication_day('https://policy.mofcom.gov.cn/document', published) == date(2023,10,8)
    assert chinese_government_publication_day('https://gov.cn.example.org/document', published) is None
    assert chinese_government_publication_day('https://example.gov.cn/document', '落款\n2023-10-08') is None
    assert chinese_government_publication_day('https://example.gov.cn/document',
        published+'\n发布时间：2023年10月9日') is None


def test_electronic_gazette_uses_publication_instead_of_signature():
    text = '机关落款\n2025 年 3 月 9 日\n2025年第7期刊登\n2025年3月10日电子公报发布'
    assert chinese_government_publication_day('https://www.gd.gov.cn/notice.pdf', text, gazette=True) == date(2025,3,10)
    assert chinese_government_publication_day('https://www.gd.gov.cn/notice.pdf',
        text.replace('2025年第7期刊登',''), gazette=True) is None


def test_federal_register_binds_same_document_and_only_reads_allowed_archive():
    publisher = 'https://www.federalregister.gov/d/2025-00636'
    archive = 'https://www.govinfo.gov/content/pkg/FR-2025-01-15/pdf/2025-00636.pdf'
    api = 'https://www.federalregister.gov/api/v1/documents/2025-00636.json'
    assert federal_register_number(publisher) == '2025-00636'
    assert federal_register_number(publisher.replace('federalregister.gov', 'federalregister.gov.example.com')) is None
    candidate = SimpleNamespace(canonical_url=publisher, candidate_id='first',
                                model_copy=lambda *, update: update)
    assert federal_register_query_url('Find Federal Register 2025-00636') == publisher
    assert federal_register_query_url('查联邦公报 2025-00636 的原件') == publisher
    assert federal_register_query_url('查联邦公报2025-00636的原件') == publisher
    assert federal_register_query_url('Company filing 2025-00636') is None
    assert federal_register_query_url('Federal Register 2025-00636 vs 2025-00637') is None
    assert federal_register_query_url('Federal Register 2025-00636', ('sec.gov',)) is None
    original = {'document_number':'2025-00636', 'publication_date':'2025-01-15',
                'title':'Rule issuance', 'pdf_url':archive}
    calls = []

    class Pages:
        async def fetch(self, url, *, timeout_seconds):
            calls.append(url)
            if url == api:
                return SimpleNamespace(final_url=api,html=json.dumps(original))
            assert url == archive
            return SimpleNamespace(final_url=archive,content_type='application/pdf',extracted_text='Rule issuance')

    async def exercise():
        pages = Pages()
        assert await resolve_federal_register(candidate,pages,date(2025,1,14)) == 'after_cutoff'
        assert await resolve_federal_register(candidate,pages,date(2025,1,16),
            start_published_date=date(2025,1,16)) == 'outside_publication_range'
        assert await resolve_federal_register(candidate,pages,date(2025,1,15),
            admitted_domains=('federalregister.gov',)) == 'federal_register_archive_outside_requested_domains'
        assert calls == [api, api, api]
        result = await resolve_federal_register(candidate,pages,date(2025,1,15))
        assert calls[-2:] == [api, archive]
        assert result['canonical_url'] == archive and result['source_domain'] == 'www.govinfo.gov'
        assert result['published_at'] == '2025-01-15' and result['snippet'] == ''
        original['pdf_url'] = archive.replace('2025-00636','2025-00635')
        with pytest.raises(ExternalSourceError,match='federal_register_archive_identity_mismatch'):
            await resolve_federal_register(candidate,pages,date(2025,1,15))
        assert calls[-1] == api

    asyncio.run(exercise())


def test_bond_values_keep_day_series_and_empty_values():
    text = 'observation_date,DGS10\n2025-11-19,4.26\n2025-11-21,4.06\n'
    assert observed_yield(text, curve='us_treasury',tenor='10y',day='2025-11-21') == '4.06'
    assert observed_yield(text, curve='us_treasury',tenor='10y',day='2025-11-20') is None
    with pytest.raises(ValueError, match='series_mismatch'):
        observed_yield(text, curve='us_treasury',tenor='7y',day='2025-11-21')
    html = '<table><tr><th>2025-11-21(%)</th><th>10 年</th></tr><tr><td>中债国债收益率曲线</td><td>1.8166</td></tr></table>'
    assert observed_yield(html, curve='china_government',tenor='10y',day='2025-11-21') == '1.8166'
    with pytest.raises(ValueError, match='day_mismatch'):
        observed_yield(html, curve='china_government',tenor='10y',day='2025-11-20')
    local = '{"flag":"0","heList":[{"workTime":"2025-11-21","tenYear":"1.96"}]}'
    assert observed_yield(local,curve='china_local_government',tenor='10y',day='2025-11-21') == '1.96'
    with pytest.raises(ValueError, match='day_mismatch'):
        observed_yield(local,curve='china_local_government',tenor='10y',day='2025-11-20')


def test_bond_and_meeting_tools_hold_scope_and_source_labels():
    requests = []

    class Source:
        async def fetch(self, url, *, timeout_seconds):
            requests.append(url)
            if 'fred' in url:
                html = 'observation_date,DGS10\n2025-11-21,4.06\n'
            else:
                html = json.dumps([{'EventId':1203,'EventDate':'2025-06-12T00:00:00',
                    'EventBodyName':'Commissioners Court','EventMinutesStatusName':'Draft'}])
            return SimpleNamespace(html=html,final_url=url)

    async def run():
        source = Source()
        bond = bond_yield_tool(research_as_of='2025-11-21',fetcher=source).tool
        _, rejected = await bond.coroutine(curve='us_treasury',observation_date=date(2025,11,22),tenor='10y')
        assert rejected['status']=='after_research_cutoff' and not requests
        _, data = await bond.coroutine(curve='us_treasury',observation_date=date(2025,11,21),tenor='10y')
        assert data['yield_pct']=='4.06' and data['items'][0]['numeric_fact_authority'] is False
        meeting = public_meeting_tool(research_as_of='2025-11-21',fetcher=source).tool
        _, result = await meeting.coroutine(operation='list_events',start_date=date(2025,6,1),end_date=date(2025,6,30))
        assert result['rows'][0]['EventMinutesStatusName']=='Draft' and result['writer_citable'] is False

    asyncio.run(run())
