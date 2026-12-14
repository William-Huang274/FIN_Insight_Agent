import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from sec_agent.agent_runtime import technical_sources as ts
from sec_agent.agent_runtime.conversation_web import public_web_tool
from sec_agent.agent_runtime.technical_requests import market_for, technical_lookup
from sec_agent.agent_runtime.technical_endpoints import resolve, structured


def test_pull_page_requires_canonical_identity_and_body():
    from sec_agent.agent_runtime.technical_endpoints import Endpoint, decode
    target = "https://github.com/demo/app/pull/15"
    spec = Endpoint("github_pull_html", ("demo/app","15"), target, "html")
    raw = (f'<meta property="og:url" content="{target}"><script data-target="react-app.embeddedData">'
           '{"payload":{"pullRequestsLayoutRoute":{"pullRequest":{"number":15,"id":9,"createdTime":'
           '"2020-04-01T01:00:00Z","title":"Sample","state":"CLOSED","mergedTime":null}}}}</script>'
           '<div id="pullrequest-9"><div class="comment-body">Description</div></div>').encode()
    assert "Description" in decode(spec,bytearray(raw),"text/html")[0]
    for wrong in (raw.replace(b'/demo/',b'/other/'),raw.replace(b':15',b':16'),raw.replace(b'-9',b'-8')):
        with pytest.raises(ValueError):
            decode(spec,wrong,"text/html")


@pytest.mark.parametrize('pull', [True,False])
def test_github_shared_number_preserves_record_type_and_repository(pull):
    from sec_agent.agent_runtime.conversation_web import _exact_repository_request
    for backend in ('github', 'github_issues'):
        assert _exact_repository_request('tech: github example/project issue 125', backend)
        assert _exact_repository_request('tech: github example/project release v2.1', backend)
        assert not _exact_repository_request('repo:example/project search issue', backend)
        assert not _exact_repository_request('tech: github example/project issue ABC', backend)
    assert not _exact_repository_request('tech: github example/project issue 125', 'arxiv')
    spec = resolve('github example/project issue 125')
    path = 'pull' if pull else 'issues'
    item = dict(number=125, url=spec.url, record_type='overridden',
                html_url=f'https://github.com/example/project/{path}/125')
    if pull:
        item['pull_request'] = {'merged_at':None}
    checked = structured(spec, item)
    assert checked['record_type'] == ('pull_request' if pull else 'issue')
    assert structured(spec, checked) == checked
    for url in [item['html_url'].replace('example','other'), item['html_url']+'1']:
        with pytest.raises(ValueError):
            structured(spec, {**item,'html_url':url})


def library(day="2024-01-01", scope="one"):
    return ts.TechnicalLibrary(
        SimpleNamespace(
            run_scope_digest=scope,
            research_as_of=datetime.fromisoformat(day).replace(tzinfo=timezone.utc),
        )
    )


@pytest.mark.parametrize(
    "term",
    [
        "pypi ../other 1.0",
        "github me/app compare dev",
        "github http://localhost/xx release v3",
        "arxiv 1706.03762",
        "NCT00123456 later",
        "azure x/east eastus",
        "doi:10.1016/../x",
        "fda K123456 label",
        "mlperf v4.1 5.0-0009",
    ],
)
def test_unsafe_or_incomplete_identifiers(term):
    assert resolve(term) is None


@pytest.mark.parametrize(
    ("term", "key"),
    [
        ("npm express@4.21.2", "npm"),
        ("PyPI urllib3 1.26.0", "pypi"),
        ("NCT12345678 results", "trial"),
        ("NCT12345678 SAP", "trial_attachment"),
        ("fda BLA123456 label", "fda"),
        ("azure Standard_D2s_v5 eastus", "azure"),
        ("OSV GHSA-j8r2-6x86-q33q", "osv"),
        ("doi:10.1016/S0140-6736(10)60175-4", "crossref"),
        ("FIPS 204", "fips"),
        ("MLPerf v4.1 4.1-0050", "mlperf"),
        ("TED 12345-2024", "ted"),
    ],
)
def test_endpoint_coordinates(term, key):
    assert resolve(term).kind == key


def test_trial_protocol_is_not_results():
    doc = {"protocolSection": {"identificationModule": {"nctId": "NCT12345678"}}}
    with pytest.raises(ValueError):
        structured(resolve("NCT12345678 results"), doc)
    with pytest.raises(ValueError):
        structured(resolve("NCT22345678"), doc)


def test_same_market_and_document_identity():
    rows = [
        {
            "identity": "Samsung S25 Ultra " + market,
            "title": "S25 Ultra",
            "url": "https://example.org/",
        }
        for market in ("CN", "DE")
    ]
    assert ts.locate("三星 S25 Ultra 中国版", rows) == rows[:1]
    assert len(ts.locate("三星 S25 Ultra", rows)) == 2
    assert not ts.locate("三星 S25 Ultra US", rows)


def test_cannot_upgrade_issuer_or_version():
    with pytest.raises(ValueError):
        structured(resolve("pypi pkg 1.0"), {"info": {"name": "pkg", "version": "2.0"}})
    with pytest.raises(ValueError):
        structured(resolve("FDA K123456"), {"results": [{"k_number": "K123457"}]})
    with pytest.raises(ValueError):
        structured(
            resolve("azure Standard_D2s_v5 eastus"),
            {
                "Items": [
                    {"armSkuName": "Standard_D2s_v5", "armRegionName": "westeurope"}
                ]
            },
        )


def test_snapshot_integrity_and_dated_lookup(tmp_path, monkeypatch):
    raw = json.dumps(["first page", "N C T 1 2 3 4 5 6 7 8 text"]).encode()
    nd = ts.digest(raw)
    path = tmp_path / (nd + ".gz")
    path.write_bytes(ts.gzip.compress(raw))
    row = {
        "title": "record",
        "url": "https://example.org/test",
        "identity": "unit manual",
        "format": "pdf",
        "captured": "2024-01-01T00:00:00+00:00",
        "sha256": "a" * 64,
        "rendering": nd,
    }
    monkeypatch.setattr(ts, "ROOT", tmp_path)
    monkeypatch.setattr(ts, "registry", lambda: [row])
    assert (
        asyncio.run(library("2023-12-31").search("tech: unit manual", 600))["items"]
        == []
    )
    lib = library()
    r = asyncio.run(lib.search("tech: unit manual", 600))
    item = r["items"][0]
    assert (
        item["publication_date"] is None
        and item["source_read_method"] == "public_snapshot"
    )
    doc = item["document_id"]
    assert not library(scope="two").read(doc, 0, 600, None, "")["items"]
    assert not lib.read(doc, 0, 600, 3, "")["items"]
    assert "N C T" in lib.read(doc, 0, 600, 2, "NCT12345678")["items"][0]["passage"]
    path.write_bytes(ts.gzip.compress(b'["bad"]'))
    assert not asyncio.run(library().search("tech: unit manual", 600))["items"]


def test_attachment_requires_unique_catalog_selection(monkeypatch):
    calls = []

    async def request(spec):
        calls.append(spec.url)
        return [
            json.dumps(
                {
                    "documentSection": {
                        "largeDocumentModule": {
                            "largeDocs": [
                                {"filename": "SAP_001.pdf"},
                                {"filename": "SAP_002.pdf"},
                            ]
                        }
                    }
                }
            )
        ], "7" * 64

    monkeypatch.setattr(ts, "fetch", request)
    result = asyncio.run(library("2099-01-01").search("tech: NCT00123456 SAP", 400))
    assert len(calls) == 1 and result["technical_status"] == "no_unique_attachment"


def test_no_query_hijacking():
    assert asyncio.run(library().search("How much was BND on 2025-12-31?", 600)) is None
    assert asyncio.run(library().search("https://example.org/abc", 600)) is None


def test_openreview_only_matching_public_active_notes():
    spec = resolve("OpenReview abCdE123 reviews")
    valid = {
        "forum": "abCdE123",
        "readers": ["everyone"],
        "invitations": ["ICLR.cc/Conf/Submission1/-/Official_Review"],
    }
    invalid = [
        {**valid, **x}
        for x in (
            {"forum": "other"},
            {"readers": ["team"]},
            {"ddate": 100},
            {"invitations": ["Conf/-/Decision"]},
        )
    ]
    assert structured(spec, {"notes": invalid + [valid]})["notes"] == [valid]
    with pytest.raises(ValueError):
        structured(spec, {"notes": invalid})


def grant(tmp_path, discover):
    return public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()),
                           method_digest="a"*64, cache_root=tmp_path, technical_discovery=discover).tool


def test_terminal_window_retains_scope_and_allows_other_searches():
    from sec_agent.agent_runtime.technical_requests import visible_receipt
    lib = library()
    row = dict(url='https://example.org/manual.pdf', format='pdf', title='Manual',
               captured='2023-12-01T00:00:00Z', sha256='a'*64)
    result = lib.bind(row, ['a'*833, ' '*175+'appendix marker'], 'publisher_live', 1200, [])
    doc = result['items'][0]['document_id']
    page = json.loads(visible_receipt(lib.read(doc,0,1200,1,'')))
    assert page['stop_reading_forward'] and page['window_scope']=='page'
    assert not page['items'][0]['truncated'] and page['next_offset'] is None
    for limit in (100, 6000, 8000):
        done = lib.read(doc,833,limit,1,'')
        assert done['technical_status']=='end_of_page' and done['window_length']==833
        assert done['stop_reading_forward'] and done['items']==[] and done['next_offset'] is None
    assert lib.read(doc,0,100,2,'')['items'][0]['passage']=='appendix marker'
    missed = lib.read(doc,0,100,1,'appendix')
    assert missed['technical_status']=='no_exact_passage' and missed['window_scope']=='page'
    assert 'appendix' in lib.read(doc,0,1200,None,'appendix')['items'][0]['passage']
    assert lib.read('unknown',833,100,None,'')['technical_status']=='search_again_in_this_session'


@pytest.mark.parametrize('html', [False, True])
def test_native_release_preview_hands_full_body_to_authorized_reader(tmp_path,monkeypatch,html):
    import httpx
    from sec_agent.agent_runtime import official_research as api
    from sec_agent.agent_runtime.source_toolkit import source_tools
    url='https://github.com/sample/app/releases/tag/v1.5'
    body='x'*10990+' marker past preview'
    seen=[]
    def upstream(request):
        seen.append(str(request.url))
        if html:
            if request.url.host=='api.github.com':
                return httpx.Response(403,headers={'X-RateLimit-Remaining':'0'})
            return httpx.Response(200,html=f'<meta property="og:url" content="{url}">'
                f'<meta property="og:title" content="tag"><relative-time datetime="2024-01-01T00:00:00Z">'
                f'</relative-time><div class="markdown-body">{body}</div>')
        return httpx.Response(200,json=dict(url='https://api.github.com/repos/sample/app/releases/1',
            html_url=url,id=1,tag_name='v1.5',name='tag',draft=False,created_at='2024-01-01T00:00:00Z',
            published_at='2024-01-01T00:00:00Z',body=body))
    factory=api.official_research_tool
    monkeypatch.setattr(api,'official_research_tool',lambda **kw:factory(**kw,transport=httpx.MockTransport(upstream)))
    def tools(cutoff=None):
        return {g.tool.name:g.tool.coroutine for g in source_tools(thread_id=str(uuid4()),run_id=str(uuid4()),
            method_digest='a'*64,cache_root=tmp_path,research_as_of=cutoff,public_only=True)}
    async def check():
        t=tools()
        query=dict(source='github_public',query='sample/app',identifier='v1.5')
        _,r=await t['query_official_research_data'](**query)
        [item]=r['items']
        assert item['body_truncated'] and len(item['body'])==10000 and 'marker' not in item['body']
        assert item['original_sha256']==r['receipts'][-1]['sha256']
        count=len(seen)
        _,more=await t['read_public_source'](**item['readback'])
        [tail]=more['items']
        assert item['body']+tail['passage']==body and more['stop_reading_forward']
        _,find=await t['read_public_source'](**item['search_within'],query='marker')
        assert 'marker' in find['items'][0]['passage']
        _,done=await t['read_public_source'](operation='read',document_id=item['document_id'],offset=len(body))
        assert done['technical_status']=='end_of_document'
        _,cross=await tools()['read_public_source'](**item['readback'])
        assert not cross['items'] and len(seen)==count
        _,old=await tools('2024-02-01')['query_official_research_data'](**query)
        assert 'document_id' not in old['items'][0] and 'body' not in old['items'][0]
    asyncio.run(check())


def test_scope_language_and_no_cross_session(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "ROOT", tmp_path)
    ts.registry.cache_clear()
    seen = []
    async def discover(name, market, variant, language):
        seen.append((name, market, variant, language))
        return dict(identity=name, title=name, format="html", captured=datetime.now(timezone.utc).isoformat(),
                    sha256='a'*64, url="https://item.jd.com/product"), ["x"*1700+" 512GB model id\n"+"z"*1700]
    async def run():
        tool = grant(tmp_path, discover)
        content, full = await tool.coroutine(operation='search', query="tech: CM 901",
                                             market="cn", variant="512GB", search_language="zh-CN")
        item = full['items'][0]
        visible = json.loads(content)
        assert "512GB model id" in visible["items"][0]["passage"] and "source_locator" in item
        assert visible["items"][0]["market"] == "CN" and not visible["items"][0]["variant_verified"]
        assert seen == [("CM 901","CN","512GB","zh-CN")]
        assert visible["next_offset"] == item["source_locator"]["character_end"]
        _, more = await tool.coroutine(operation="read",document_id=item["document_id"],offset=visible["next_offset"])
        assert more['items'][0]['source_locator']['character_start'] == visible["next_offset"]
        _, other = await grant(tmp_path, discover).coroutine(operation="read",document_id=item["document_id"])
        assert not other["items"]
        _, wrong = await tool.coroutine(operation='search',query="tech: CM 901",market="US")
        assert not wrong["items"]
    asyncio.run(run())


def test_market_only_from_reviewed_source():
    assert market_for({"url": "https://example.com/de/products/"}) == ""
    assert market_for({"url": "https://example.com/x", "market":"JP"}) == "JP"
    assert market_for({"url": "https://www.samsung.com/de/xyz"}) == 'DE'
    assert market_for({"url":"https://otherjd.com/sales/"}) == ""


def test_no_live_lookup_before_cutoff(tmp_path,monkeypatch):
    monkeypatch.setattr(ts, "ROOT", tmp_path)
    ts.registry.cache_clear()
    lib = ts.TechnicalLibrary(SimpleNamespace(research_as_of=datetime(2012,1,1,tzinfo=timezone.utc)))
    async def fail(*args):
        raise AssertionError("past query attempted live discovery")
    out=asyncio.run(technical_lookup(lib,"tech: Sample Model",200,market="GB",discover=fail))
    assert not out["items"]



def test_list_receipt_not_a_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "ROOT", tmp_path)
    ts.registry.cache_clear()
    async def discover(*args):
        return dict(identity="B5",title="List",format="listing",sha256="1"*64,
                    url="https://brand.jd.com/",captured=datetime.now(timezone.utc).isoformat()),["B5 | item"]
    tool=grant(tmp_path,discover)
    content, data=asyncio.run(tool.coroutine(operation="search",query="tech: shop B5",market="CN"))
    assert json.loads(content)["listing_only"] is True
    assert data["items"][0]["access_scope"]=="listing"
    assert "sale" in json.loads(content)["notice"]


def test_sheet_heading_requires_exact_session_and_publication():
    from sec_agent.agent_runtime.technical_requests import link_open_standard

    lib = library()
    cells = ['B5: "https://doi.org/10.6028/NIST.FIPS.999"']
    lib.opened["sheet"] = (dict(format="xlsx", url=resolve("FIPS 999 errata").url), cells, "publisher_live")
    result = dict(items=[dict(document_id="sheet", passage="Algorithm 77, line 5")], notice="")
    pages = ["Algorithm 77 Example.Name(x) . . . 3", "Title\nAlgorithm 77 Example.Name(x) \n"]
    row = dict(format="pdf", url=resolve("FIPS 998").url, sha256="a"*64)
    lib.opened["doc"] = (row, pages, "publisher_live")
    link_open_standard(lib, result)
    assert "linked_headings" not in result
    row["url"] = resolve("FIPS 999").url
    link_open_standard(lib, result)
    heading, = result.pop("linked_headings")
    assert heading["evidence_pdf_page"] == 2
    assert pages[1][heading["character_start"]:heading["character_end"]] == "Algorithm 77 Example.Name(x)"
    pages.append(pages[-1])
    link_open_standard(lib, result)
    assert "linked_headings" not in result


def test_dedicated_technical_profile(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.conversation_web import technical_source_tool

    monkeypatch.setattr(ts, "ROOT", tmp_path)
    ts.registry.cache_clear()

    async def discover(name, market, variant, language):
        assert (name, market, variant, language) == ("Model X", "DE", "8GB", "en")
        return dict(identity=name, title=name, format="html", captured=datetime.now(timezone.utc).isoformat(),
                    sha256="a"*64, url="https://www.samsung.com/de/specs/"), ["8GB " + "x"*1300 + " specification"]

    tool = technical_source_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest="a"*64,
                                 cache_root=tmp_path, technical_discovery=discover).tool
    assert set(tool.args_schema.model_fields) == {
        "identity", "market", "variant", "search_language", "document_id", "within", "offset"}
    first = json.loads(asyncio.run(tool.ainvoke(dict(identity="tech: Model X", market="DE", variant="8GB", search_language="en"))))
    doc = first["items"][0]["document_id"]
    second = json.loads(asyncio.run(tool.ainvoke(dict(document_id=doc, within="specification"))))
    assert "specification" in second["items"][0]["passage"]
    mixed = json.loads(asyncio.run(tool.ainvoke(dict(document_id=doc, market="US"))))
    assert not mixed["items"]
