from datetime import date
import asyncio
import json

import pytest
from sec_agent.agent_runtime.conversation_web import public_source_recovery

from sec_agent.research_foundation.dated_web_discovery import publisher_markdown_day
from sec_agent.research_foundation.external_sources import ExternalSourceError, FetchedPage
from sec_agent.research_foundation.government_publications import (
    cellar_notice_day, eu_official_journal_id, govuk_publication_day,
)
from sec_agent.research_foundation.publication_metadata import explicit_day, dated_masthead


def test_exact_publisher_access_restriction_is_terminal_for_that_locator():
    result = {'execution_receipt': {'status': 'zero_results', 'attempts': [
        {'date_filter_counts': {'origin_401': 1}},
    ]}}
    recovery = public_source_recovery(result, {'query':'https://publisher.example/report'})
    assert recovery['status'] == 'publisher_access_restricted'
    assert 'next_call' not in recovery
    assert public_source_recovery(result, {'query':'find recent reports'}) is None


def test_cellar_requires_identity_and_uses_publication_not_adoption():
    text = """<NOTICE><WORK>
    <RESOURCE_LEGAL_ID_CELEX><VALUE>32024R1689</VALUE></RESOURCE_LEGAL_ID_CELEX>
    <RESOURCE_LEGAL_ELI><VALUE>http://data.europa.eu/eli/reg/2024/1689/oj</VALUE></RESOURCE_LEGAL_ELI>
    <OFFICIAL-JOURNAL-ACT_DATE_PUBLICATION><VALUE>2024-07-12</VALUE></OFFICIAL-JOURNAL-ACT_DATE_PUBLICATION>
    <WORK_DATE_DOCUMENT><VALUE>2024-06-13</VALUE></WORK_DATE_DOCUMENT>
    </WORK></NOTICE>"""
    premise = 'https://eur-lex.europa.eu/eli/reg/2024/1689/oj/eng/pdf'
    celex, eli, language = eu_official_journal_id(premise)
    assert language == 'eng' and cellar_notice_day(text, celex, eli) == date(2024, 7, 12)
    assert eu_official_journal_id(premise.replace('/oj/', '/2026-02-01/')) is None
    with pytest.raises(ExternalSourceError, match='cellar_official_metadata_unverified'):
        cellar_notice_day(text, '32022R2065', eli)
    old_issue = """<RESOURCE_LEGAL_PUBLISHED_IN_OFFICIAL-JOURNAL><EMBEDDED_NOTICE><WORK>
    <WORK_HAS_RESOURCE-TYPE><OP-CODE>OJ</OP-CODE></WORK_HAS_RESOURCE-TYPE>
    <WORK_DATE_DOCUMENT><VALUE>2024-07-12</VALUE></WORK_DATE_DOCUMENT>
    </WORK></EMBEDDED_NOTICE></RESOURCE_LEGAL_PUBLISHED_IN_OFFICIAL-JOURNAL>"""
    assert cellar_notice_day(text.split('<OFFICIAL-JOURNAL-ACT')[0] + old_issue + '</WORK></NOTICE>',
                             celex, eli) == date(2024, 7, 12)


@pytest.mark.parametrize('raw, expected', [
    ('2024-04-19T23:45:00-07:00', date(2024, 4, 19)),
    ('２０２４／０４／１９', date(2024, 4, 19)),
    ('2024年4月19日', date(2024, 4, 19)),
    ('19 avril 2024', date(2024, 4, 19)),
    ('19/04/2024', date(2024, 4, 19)),
    ('04/05/2024', None),
    ('04/05/2024 08:30', None),
    ('2024-13-02', None),
    ('2024-02-30', None),
    ('2024-04-19T28:00', None),
    ('April 2024', None),
    ('Yesterday', None),
])
def test_complete_explicit_publisher_dates(raw, expected):
    assert explicit_day(raw) == expected


def test_publisher_masthead_ignores_related_dated_item_and_invalid_clock():
    from bs4 import BeautifulSoup
    url = 'https://www.yicai.com/news/103444404.html'
    html = '''<div class="m-text"><div class="title"><h1>Headline</h1>
    <p class="f-cb"><em class="f-fl">2026-11-18 08:39:02</em></p></div></div>
    <aside><em class="f-fl">2026-11-19 23:30:00</em></aside>'''
    assert dated_masthead(BeautifulSoup(html,'html.parser'), url) == (('2026-11-18', 'p.f-cb > em.f-fl'),)
    assert not dated_masthead(BeautifulSoup(html.replace('08:39','38:39'),'html.parser'), url)
    assert not dated_masthead(BeautifulSoup(html,'html.parser'), url.replace('/news/', '/brief/'))


def test_hosted_date_uses_visible_dateline_not_provider_envelope():
    envelope = '# Wrapped title\nURL: https://agency.gov/release\nPublished: 2025-07-20\n\n'
    body = 'Guidelines update / Agency\n\n# Guidelines update\n\nApr 19, 2024\n\nJoint press release'
    assert publisher_markdown_day(envelope + body) == date(2024, 4, 19)
    assert publisher_markdown_day(envelope + body.replace('Apr 19, 2024', 'The project covers 2024')) is None
    assert publisher_markdown_day(envelope + body.replace('Guidelines update / Agency', 'Related articles')) is None


@pytest.mark.parametrize('same_identity', [True, False])
def test_govuk_content_api_must_name_the_read_publication(same_identity):
    path = '/government/news/example'

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            assert url == 'https://www.gov.uk/api/content' + path
            return FetchedPage(final_url=url, html=json.dumps({
                'base_path': path if same_identity else '/government/news/other',
                'content_id': 'example',
                'first_published_at': '2024-04-19T10:00:00Z',
                'public_updated_at': '2024-05-01T08:00:00Z',
            }), status_code=200)

    if same_identity:
        assert asyncio.run(govuk_publication_day('https://www.gov.uk' + path, Origin())) == (
            date(2024, 4, 19), date(2024, 5, 1))
    else:
        with pytest.raises(ExternalSourceError, match='govuk_content_metadata_invalid'):
            asyncio.run(govuk_publication_day('https://www.gov.uk' + path, Origin()))


def test_bls_archive_date_needs_printed_release_header_and_consistent_filename():
    from datetime import date
    from sec_agent.research_foundation.official_publication_dates import bls_archive_pdf_publication_day

    url = 'https://www.bls.gov/news.release/archives/cpi_04102024.pdf'
    header = ('Transmission of material in this release is embargoed until   USDL-24-0653\n'
              '8:30 a.m. (ET) Wednesday, April 10, 2024\n'
              'CONSUMER PRICE INDEX – MARCH 2024\n'
              'The index rose 3.5 percent over the last 12 months.')
    assert bls_archive_pdf_publication_day(url, header) == date(2024, 4, 10)
    assert bls_archive_pdf_publication_day(url, header.replace('April 10', 'April 11')) is None
    assert bls_archive_pdf_publication_day(url, header.replace('embargoed until', 'unrelated calendar dates')) is None
    assert bls_archive_pdf_publication_day(url.replace('www.bls.gov', 'example.gov'), header) is None



def test_federal_opinion_binds_case_filing_kind_and_requested_day():
    from sec_agent.research_foundation.dated_web_discovery import publisher_day
    from sec_agent.research_foundation.public_document_requirements import public_document_requirement

    query = "Find the U.S. federal court's original June 3, 2024 opinion in the Example case, No. 21-cv-3210."
    req = public_document_requirement(query)
    assert req and req.search_query.startswith('21-cv-3210 June 3 2024 Example')
    stamp = 'Case 1:21-cv-03210-ABC   Document 18   Filed 06/03/24   Page 1 of 286'
    caption = 'UNITED STATES DISTRICT COURT\nMEMORANDUM OPINION\n'
    text = caption + stamp
    source = 'https://courts.example.gov/opinion.pdf'
    assert publisher_day(text,pdf=True) == date(2024,6,3)
    assert req.document_day(source,text) == date(2024,6,3)
    assert req.document_day(source,text.replace('06/03/24','07/03/24')) is None
    assert req.document_day(source,text.replace('03210','03211')) is None
    assert req.document_day(source,text.replace('MEMORANDUM OPINION','PROPOSED JUDGMENT')) is None
    assert req.document_day(source,text+'\n'+stamp.replace('Document 18','Document 19')) is None
    assert req.document_day('https://commentary.example/opinion.pdf',text) is None


def test_japanese_government_pdf_requires_final_cover_and_issuing_ministries():
    from sec_agent.research_foundation.public_document_requirements import public_document_requirement

    query='METI Japan AI Guidelines for Business Version 2.1 July 3 2025 original publication PDF'
    req=public_document_requirement(query)
    release='https://public-comment.e-gov.go.jp/pcm/download?seqNo=0000000001'
    cover='AI 事業者ガイドライン\n（第 2.1 版）\n令和 7 年 7 月 3 日\n総務省 経済産業省'
    assert req.document_day(release,cover)==date(2025,7,3)
    assert req.document_day(release,cover.replace('ガイドライン','ガイドライン案')) is None
    assert req.document_day(release,cover.replace('（第','別添（第')) is None
    assert req.document_day(release,cover.replace('2.1','2.0')) is None
    assert req.document_day(release,cover.replace('7 年','6 年')) is None
    assert req.document_day(release,cover.replace('経済産業省','')) is None
    assert req.document_day('https://example.go.jp/fake.pdf',cover) is None
