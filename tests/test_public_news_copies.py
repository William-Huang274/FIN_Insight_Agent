import asyncio
from uuid import uuid4

import pytest

from sec_agent.agent_runtime.conversation_web import public_web_tool
from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery, SearchReadOrigin
from sec_agent.research_foundation.external_sources import (
    ExternalSourceCapture, ExternalSourceDiscovery, ExternalSourceError, FetchedPage,
    ProviderHit, PublicURLGuard,
)
from sec_agent.research_foundation.source_capture_cache import ScopedSourceCaptureCache
from sec_agent.research_foundation.public_news_copies import verify_public_news_copy
from sec_agent.research_foundation.web_source_navigation import WebSourceReader


SLUG = 'wire-service-reports-public-agency-issued-new-infrastructure-rules'
ORIGINAL = f'https://www.reuters.com/world/{SLUG}-2026-11-30/'
COPY = f'https://whtc.com/public/2026/11/30/{SLUG}/'
OTHER = f'https://wimz.com/public/2026/11/30/{SLUG}/'
LEDE = ('WASHINGTON (Reuters) - The agency released national infrastructure rules on Monday. '
        'The release sets common reporting periods for the largest projects and describes a phased rollout.')
DETAIL = ('Projects will use the catalogue of equipment classes published on the same day, '
          'and the common form will bring the first set of local reports together.')


def page(url, *, lede=LEDE, version='2026-11-30'):
    return FetchedPage(final_url=url, status_code=200, content_type='text/html', html=f'''
        <html><head><link rel="canonical" href="{url}"/>
        <script type="application/ld+json">
        {{"@type":"NewsArticle","headline":"New infrastructure rules",
        "datePublished":"2026-11-30T05:28:29Z","dateModified":"{version}T06:29:32Z"}}
        </script></head><body><main><h1>New infrastructure rules</h1><article>
        <p>By Example Author</p><p>{lede}</p><p>{DETAIL}</p></article></main></body></html>''')


def test_similar_uncredited_report_is_citable_only_as_itself(tmp_path):
    url = 'https://news.example.org/2026/11/30/infrastructure-rules/'
    uncredited = page(url, lede=LEDE.replace('(Reuters)', '(staff report)'))
    uncredited = uncredited.model_copy(update={'html': uncredited.html.replace(
        '<head>', f'<head><meta property="og:url" content="{url}">'
        '<meta property="article:published_time" content="2026-11-30">')})
    tool = public_tool(tmp_path, [], {url: uncredited}, [url])

    async def read():
        _, result = await tool.coroutine(operation='search', query='New infrastructure rules')
        assert result['items'], result
        [candidate] = result['items']
        content, result = await tool.coroutine(operation='read', document_id=candidate['document_id'])
        [row] = result['items']
        assert row['writer_citable'] and row['source_url'] == url
        assert row['syndication_status'] == 'unverified'
        assert 'syndication_status' in content and 'do not establish a reprint' in content
        assert 'public_news_copy' not in row['source_locator']

    asyncio.run(read())


def public_tool(tmp_path, events, pages, candidates, *, cache_origin=True):
    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])

    class Search:
        provider_id = 'test_search_provider'

        async def search(self, request):
            events.append(('search', request.query))
            return [ProviderHit(url=url, title='New infrastructure rules') for url in candidates]

    class Origin:
        async def fetch(self, url, *, timeout_seconds):
            events.append(('fetch', url))
            result = pages[url]
            if isinstance(result, Exception):
                raise result
            return result

    origin = SearchReadOrigin(Origin()) if cache_origin else Origin()
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Search()), None,
                                  origin_fetcher=origin, guard=guard)
    thread_id = str(uuid4())
    capture = ScopedSourceCaptureCache(root=tmp_path, thread_id=thread_id, guard=guard,
                                      capture=ExternalSourceCapture(guard=guard, static_fetcher=origin))
    reader = WebSourceReader(discovery=discovery, capture=capture)
    return public_web_tool(thread_id=thread_id, run_id=str(uuid4()), method_digest='a' * 64,
                           cache_root=tmp_path, research_as_of='2026-12-01T00:00:00Z',
                           reader=reader).tool


@pytest.mark.parametrize('extra', ['no_attribution', 'newer_version', 'wrong_article'])
def test_reprint_requires_matching_article_attribution_and_version(tmp_path, extra):
    events = []
    bad_url = OTHER.replace(SLUG, 'unrelated-current-research') if extra == 'wrong_article' else OTHER
    bad = page(bad_url, lede=LEDE.replace('(Reuters)', '(Example Press)') if extra == 'no_attribution' else LEDE,
               version='2026-12-02' if extra == 'newer_version' else '2026-11-30')
    tool = public_tool(tmp_path, events, {ORIGINAL: ExternalSourceError('capture_browser_verification_required'),
        bad_url: bad, COPY: page(COPY)}, [ORIGINAL, bad_url, COPY])

    async def read():
        _, found = await tool.coroutine(operation='search', query=ORIGINAL, evidence_need='the rules')
        [candidate] = found['items']
        assert candidate['source_url'] == COPY and not candidate['writer_citable']
        assert candidate['publication_date'] == '2026-11-30'
        assert candidate['public_news_copy']['publisher_url'] == ORIGINAL
        assert any(a.get('unresolved_originals') for a in found['execution_receipt']['attempts'])
        _, read = await tool.coroutine(operation='read', document_id=candidate['document_id'],
                                      evidence_need='the rules')
        [item] = read['items']
        assert item['writer_citable'] and LEDE in item['passage']
        assert item['source_url'] == COPY and item['source_locator']['source_url'] == COPY
        assert item['access_scope'] == 'public_news_copy_body' and 'syndication_status' not in item
        assert item['source_locator']['public_news_copy']['publisher_url'] == ORIGINAL
        assert read['evidence_progress'][0]['status'] == 'public_news_copy_read'

    asyncio.run(read())
    rejected = [] if extra == 'wrong_article' else [('fetch', bad_url)]
    assert events == [('fetch', ORIGINAL), ('search', f'Reuters {SLUG.replace("-", " ")} 2026-11-30'),
                      *rejected, ('fetch', COPY)]


def test_paid_or_undated_copy_does_not_replace_blocked_publisher(tmp_path):
    events = []
    undated = page(OTHER)
    undated = undated.model_copy(update={'html': undated.html.replace('datePublished','eventDate')
                                       .replace('dateModified','listingDate')})
    tool = public_tool(tmp_path, events, {ORIGINAL: ExternalSourceError('capture_browser_verification_required'),
        COPY: ExternalSourceError('capture_http_status_402'), OTHER: undated}, [COPY, OTHER])
    _, found = asyncio.run(tool.coroutine(operation='search', query=ORIGINAL, evidence_need='the rules'))
    assert not found['items']
    assert found['public_source_recovery']['status'] == 'publisher_browser_verification_required'
    assert found['evidence_progress'][0]['status'] == 'locator_only'
    assert events.count(('fetch', ORIGINAL)) == 1


def test_http_canonical_needs_matching_https_metadata_before_dating_copy():
    observed = page(COPY)
    http_canonical = observed.html.replace(COPY, COPY.replace('https://', 'http://'))
    assert verify_public_news_copy(observed.model_copy(update={'html': http_canonical}), COPY, ORIGINAL) is None
    confirmed = http_canonical.replace('</head>', f'<meta property="og:url" content="{COPY}"/></head>')
    assert verify_public_news_copy(observed.model_copy(update={'html': confirmed}), COPY, ORIGINAL)[1].byline == 'Example Author'


def test_explicit_publisher_scope_does_not_add_reprint_search(tmp_path):
    events = []
    tool = public_tool(tmp_path, events,
        {ORIGINAL: ExternalSourceError('capture_browser_verification_required')}, [ORIGINAL])
    _, found = asyncio.run(tool.coroutine(operation='search', query='site:reuters.com new infrastructure rules'))
    assert found['items'] == []
    assert events == [('search', 'site:reuters.com new infrastructure rules'), ('fetch', ORIGINAL)]


def test_readable_original_uses_no_copy_search(tmp_path):
    events = []
    original = page(ORIGINAL)
    original = original.model_copy(update={'html': original.html.replace('</head>',
        '<meta property="article:published_time" content="2026-11-30T05:28:29Z"/></head>')})
    tool = public_tool(tmp_path, events, {ORIGINAL: original}, [])
    _, found = asyncio.run(tool.coroutine(operation='search', query=ORIGINAL))
    assert found['items'][0]['source_url'] == ORIGINAL
    assert not found['items'][0].get('public_news_copy')
    assert events == [('fetch', ORIGINAL)]


def test_changed_reprint_text_is_not_citable(tmp_path):
    events = []
    pages = {ORIGINAL: ExternalSourceError('capture_browser_verification_required'), COPY: page(COPY)}
    tool = public_tool(tmp_path, events, pages, [COPY], cache_origin=False)

    async def read():
        _, found = await tool.coroutine(operation='search', query=ORIGINAL)
        pages[COPY] = page(COPY, lede=LEDE.replace('on Monday', 'on Friday'))
        _, result = await tool.coroutine(operation='read', document_id=found['items'][0]['document_id'])
        assert not result['items']
        assert result['execution_receipt']['attempts'][0]['failure_code'] == 'public_news_copy_changed_since_discovery'

    asyncio.run(read())


@pytest.mark.parametrize('strict', [False, True])
def test_dated_ap_copy_uses_readable_attributed_edition_without_repeating_search(tmp_path, strict):
    original = 'https://apnews.com/article/official-infrastructure-1234567890abcdef1234567890abcdef'
    affiliate = 'https://ny1.com/example/infrastructure-report'
    neighboring = 'https://www.local10.com/example/previous-edition'
    headline = 'Agency sets new infrastructure reporting rules for local governments'
    good = page(affiliate)
    good = good.model_copy(update={'html': good.html.replace('New infrastructure rules', headline)
        .replace('By Example Author', '<span itemprop="author">Associated Press</span>')
        .replace('(Reuters)', '(AP)')})
    wrong = good.model_copy(update={'final_url': neighboring, 'html': good.html
        .replace(affiliate, neighboring).replace('2026-11-30', '2026-11-29')})
    events = []
    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])

    class Search:
        provider_id = 'test_provider'

        async def search(self, request):
            events.append(('search', request.query, request.include_domains))
            return [ProviderHit(url=url, title=headline) for url in (original, neighboring, affiliate)]

    class Static:
        async def fetch(self, url, *, timeout_seconds):
            events.append(('fetch', url))
            if url == original:
                raise ExternalSourceError('capture_http_status_403')
            return {affiliate: good, neighboring: wrong}[url]

    origin = SearchReadOrigin(Static())
    thread = str(uuid4())
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Search()), None,
                                  origin_fetcher=origin, guard=guard)
    capture = ScopedSourceCaptureCache(root=tmp_path, thread_id=thread, guard=guard,
        capture=ExternalSourceCapture(guard=guard,static_fetcher=origin))
    tool = public_web_tool(thread_id=thread, run_id=str(uuid4()), method_digest='a' * 64,
        cache_root=tmp_path, research_as_of='2026-12-01T00:00:00Z',
        reader=WebSourceReader(discovery=discovery,capture=capture)).tool
    args = {'operation': 'search', 'query': 'What did AP report on November 30, 2026 about local infrastructure?'}
    if strict:
        args['include_domains'] = ['apnews.com']

    async def lookup():
        _, search = await tool.coroutine(**args)
        if strict:
            assert not search['items']
            assert events[0][2] == ('apnews.com',)
            assert events[0][1].endswith('site:apnews.com')
            assert ('fetch', affiliate) not in events
        else:
            [candidate] = search['items']
            assert candidate['source_url'] == affiliate
            assert candidate['public_news_copy']['publisher_url'] == original
            assert candidate['public_news_copy']['attribution'] == 'Associated Press'
            _, result = await tool.coroutine(operation='read', document_id=candidate['document_id'])
            [item] = result['items']
            assert item['writer_citable'] and DETAIL in item['passage']
            assert item['source_locator']['source_url'] == affiliate
        assert sum(event[0] == 'search' for event in events) == 1
        assert events.count(('fetch', original)) == 1

    asyncio.run(lookup())


def test_ap_credit_and_dateline_allow_minor_copy_headline_edit():
    from datetime import date
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_news_copies import verify_ap_news_copy

    original_title = 'Asian shares fall after US stocks zigzag, while bitcoin tumbles to a 2-year low'
    origin = SimpleNamespace(canonical_url='https://apnews.com/article/1234567890abcdef1234567890abcdef',
                             title=original_title)
    article = page('https://ny1.com/example', lede=LEDE.replace('(Reuters)', '(AP)'))
    article = article.model_copy(update={'html':article.html
        .replace('New infrastructure rules', original_title.replace(' to a ', ' past a '))
        .replace('By Example Author', '<span itemprop="author">Associated Press</span>')})
    assert verify_ap_news_copy(article, origin, date(2026, 11, 30))
    mismatch = article.model_copy(update={'html':article.html.replace('2-year low', '3-year low')})
    assert verify_ap_news_copy(mismatch, origin, date(2026, 11, 30)) is None
    no_dateline = article.model_copy(update={'html':article.html.replace('(AP)', '(Example)')})
    assert verify_ap_news_copy(no_dateline, origin, date(2026, 11, 30)) is None


def test_ap_id_copy_requires_publisher_wire_id_explicit_credit_and_substantial_body(tmp_path):
    from datetime import date
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_news_copies import verify_ap_news_copy

    identity = '1234567890abcdef1234567890abcdef'
    origin = SimpleNamespace(canonical_url=f'https://apnews.com/article/{identity}', title='Old indexed headline')
    url = f'https://www.audacy.com/radio/news/business/full-report-{identity}'
    lede = LEDE.replace('(Reuters)', '(AP)')
    section = page(url, lede=lede).html.replace('By Example Author',
        '<a class="post-author__name">The Associated Press</a>')
    section = section.replace('</article>', '<p>Local officials expect the schedule to remain in place for the second half of the year '
        'and plan another public meeting after regional agencies have consulted residents.</p>'
        '<p>Documents published alongside the notice describe how infrastructure grants are paid in phases and which kinds '
        'of work are eligible for reimbursement under the annual program.</p></article>')
    wire = FetchedPage(final_url=url, html=section, status_code=200, content_type='text/html')
    result = verify_ap_news_copy(wire, origin, date(2026, 11, 30))
    assert result and result[1].match_basis == 'shared_wire_article_id'
    assert verify_ap_news_copy(wire.model_copy(update={'final_url': url[:-1]+'0'}), origin, date(2026, 11, 30)) is None
    assert verify_ap_news_copy(wire.model_copy(update={'html': section.replace('The Associated Press', 'Other Publisher')}),
                               origin, date(2026, 11, 30)) is None


    searches = []

    class Search:
        provider_id = 'recorded_provider'

        async def search(self, request):
            searches.append((request.query, request.include_domains))
            if request.include_domains == ('audacy.com',):
                return [ProviderHit(url=url, title='Only a search locator')]
            return [ProviderHit(url=origin.canonical_url, title=origin.title)]

    class Static:
        async def fetch(self, target, *, timeout_seconds):
            if target == origin.canonical_url:
                raise ExternalSourceError('capture_http_status_403')
            assert target == url
            return wire

    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])
    source = SearchReadOrigin(Static())
    thread = str(uuid4())
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=Search()), None,
        fallback_discovery=ExternalSourceDiscovery(primary=Search()), origin_fetcher=source, guard=guard)
    capture = ScopedSourceCaptureCache(root=tmp_path, thread_id=thread, guard=guard,
        capture=ExternalSourceCapture(guard=guard, static_fetcher=source))
    tool = public_web_tool(thread_id=thread, run_id=str(uuid4()), method_digest='a' * 64,
        cache_root=tmp_path, research_as_of='2026-12-01T00:00:00Z',
        reader=WebSourceReader(discovery=discovery,capture=capture)).tool

    async def search_then_read():
        _, found = await tool.coroutine(operation='search',
            query='What did AP report on November 30, 2026 about local infrastructure?')
        [hit] = found['items']
        assert hit['public_news_copy']['match_basis'] == 'shared_wire_article_id'
        _, read = await tool.coroutine(operation='read', document_id=hit['document_id'])
        [item] = read['items']
        assert item['writer_citable'] and item['source_url'] == url and DETAIL in item['passage']

    asyncio.run(search_then_read())
    assert len(searches) == 2 and searches[1] == (f'Associated Press "{identity}" site:audacy.com', ('audacy.com',))


def test_ap_publication_archive_uses_original_subjects_and_checks_the_live_body(tmp_path):
    from sec_agent.research_foundation.public_news_copies import ap_archive_query, verify_ap_archive_edition

    query = 'What did AP report on November 30, 2026 about local roads and Ports after the funding warning?'
    archive_url = 'https://www.theweek.in/searchresults.html?q=Ports'
    url = 'https://www.theweek.in/wire-updates/business/2026/11/30/funding-local-roads-and-ports.html'
    older = url.replace('/11/30/','/11/29/')
    title = 'Local roads and ports face a funding warning after prior changes'
    lede = ('Washington, Nov 30 (AP) Local roads and ports may lose funding after the agency issued a warning about its '
            'capacity to reimburse projects and will consult with local authorities.')
    detail = ('The revised public reporting rules spell out when the grant obligations are due. Officials expect '
              'to preserve a phased timeline for construction and maintenance projects.')
    ending = ('Officials said governments would receive the new eligibility tables in the coming week, and '
              'expected the existing mechanism to remain in place until publication. (AP) FHK')
    document = page(url).html.replace('New infrastructure rules', title).replace('<main><h1>', '<main><div class="articlecontent"><h1>')
    document = document[:document.index('<article>')] + f'<p>{lede}</p><p>{detail}</p><p>{ending}</p></div></main></body></html>'
    article = FetchedPage(final_url=url, html=document, status_code=200, content_type='text/html')
    locator = FetchedPage(final_url=archive_url, status_code=200, content_type='text/html',
        html=f'<a href="{older}">{title}</a><a href="{url}">{title}</a>')
    events = []
    guard = PublicURLGuard(resolver=lambda _: ['8.8.8.8'])

    class PublicPages:
        async def fetch(self, target, *, timeout_seconds):
            events.append(target)
            return {archive_url: locator, url:article}[target]

    class OrdinarySearch:
        provider_id = 'ordinary_search'

        async def search(self, request):
            pytest.fail('An admitted public archive edition ends discovery')

    origin = SearchReadOrigin(PublicPages())
    discovery = DatedWebDiscovery(ExternalSourceDiscovery(primary=OrdinarySearch()), None,
        origin_fetcher=origin, news_copy_fetcher=origin, guard=guard)
    thread = str(uuid4())
    capture = ScopedSourceCaptureCache(root=tmp_path, thread_id=thread, guard=guard,
        capture=ExternalSourceCapture(guard=guard,static_fetcher=origin))
    tool = public_web_tool(thread_id=thread, run_id=str(uuid4()), method_digest='a' * 64,
        cache_root=tmp_path, research_as_of='2026-12-01T00:00:00Z',
        reader=WebSourceReader(discovery=discovery,capture=capture)).tool

    async def search_then_read():
        _, found = await tool.coroutine(operation='search', query=query)
        [hit] = found['items']
        copy = hit['public_news_copy']
        assert copy['match_basis'] == 'publisher_archive_ap_dateline'
        assert copy['attribution'] == 'Associated Press' and 'publisher_url' not in copy
        _, opened = await tool.coroutine(operation='read', document_id=hit['document_id'])
        [item] = opened['items']
        assert item['writer_citable'] and item['source_url'] == url and detail in item['passage']

    asyncio.run(search_then_read())
    assert events == [archive_url, url]
    missing_credit = article.model_copy(update={'html': document.replace('(AP) FHK', '(Other) FHK')})
    wrong_date = article.model_copy(update={'html': document.replace('2026-11-30T', '2026-11-29T')})
    assert verify_ap_archive_edition(missing_credit, url, ap_archive_query(query)) is None
    assert verify_ap_archive_edition(wrong_date, url, ap_archive_query(query)) is None
