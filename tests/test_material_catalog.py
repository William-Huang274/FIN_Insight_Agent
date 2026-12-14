from datetime import datetime,timezone,timedelta
import json
import pytest
from sec_agent.agent_runtime.material_catalog import MaterialCatalog,github_tree,tree_files,related,describe

def test_timeline(tmp_path):
    db = MaterialCatalog(tmp_path/'s.db')
    url='https://example.org/product'
    x=db.observe(url,b"<p>one</p>",market="DE",revision="A")
    cutoff=datetime.fromisoformat(x["observed"])
    assert not db.at(url,cutoff-timedelta(days=1),"DE")
    assert not db.at(url,cutoff,"US")
    assert not db.observe(url,b"<p>one</p>",market="DE")["changed"]
    y=db.observe(url,b"<p>two</p>",market="DE")
    assert y["changed"] and y["previous"]==x["sha"]
    assert db.at(url,cutoff,"DE")["revision"]=="A"
    assert db.at(url,datetime.now(timezone.utc),"DE")["body"]==b"<p>two</p>"

def test_edges():
    links,products=describe("https://example.org/items",'''<meta name="citation_pdf_url" content="/paper">
    <a href="/one.pdf">Specs</a><a href="https://example.org/?token=x">token</a>
    <script type="application/ld+json">{"@type":"Product","brand":{"name":"Co"},"sku":"123","name":"G"}</script>''')
    assert len(links)==2 and products==[dict(name="G",brand="Co",sku="123")]
    assert related(links,"Specs")[0][0].endswith('one.pdf')

def test_tree():
    assert 'trees/v1' in github_tree('org/repo','v1')
    with pytest.raises(ValueError):
        github_tree('org/repo','../bad')
    data=dict(tree=[dict(type="blob",path='test/DevX/file.json',sha='a'*40)])
    assert tree_files("org/repo",data,"devx json")[0][1].endswith('a'*40)
    assert not tree_files("org/repo",data,"xyz")


def test_product_refresh_preserves_old_catalog_but_does_not_automerge(tmp_path):
    db=MaterialCatalog(tmp_path/'s.db')
    url='https://example.com/devices'
    fragment=b'<span data-model-code="M701">Series X 512GB</span>'
    r=db.observe(url,fragment,market='JP')
    assert db.observe(url,fragment,market='CN')['previous'] is None
    db.observe(url,b'<span data-model-code="M999">Series X 512GB</span>',market='JP')
    now=datetime.now(timezone.utc)
    assert len(db.products("Series X",now))==2
    assert db.products("Series X",now,market="JP")[0]["fields"]["model"]=="M999"
    assert db.products("M701",datetime.fromisoformat(r["observed"]),market="JP")
    assert not db.products("M701",now,market="JP")
    out=db.selection("Series X","JP","512GB",now)
    assert not out["items"] and not out["writer_citable"] and out["choices"][0]["model"]=="M999"



def test_integration_is_locator_only(tmp_path,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from sec_agent.agent_runtime import technical_sources as ts
    from sec_agent.agent_runtime.technical_requests import technical_lookup

    monkeypatch.setattr(ts,"ROOT",tmp_path)
    ts.registry.cache_clear()
    now=datetime.now(timezone.utc)
    db=MaterialCatalog(tmp_path/'catalog.db')
    db.observe("https://example.com/items", b'<div data-model-code="AB12">Atlas X 16GB</div>',market="JP")
    def call(at,market):
        lib=ts.TechnicalLibrary(SimpleNamespace(research_as_of=at))
        return asyncio.run(technical_lookup(lib,'tech: Atlas X',280,market=market,variant="16GB",catalog=db))
    r=call(now,"JP")
    assert r["choices"][0]["model"]=="AB12" and not r["writer_citable"]
    assert not call(now-timedelta(days=1),"JP")["choices"]
    assert not call(now,"CN")["choices"]



def test_tree_results_do_not_count_as_a_file(monkeypatch,tmp_path):
    import asyncio
    import base64
    import hashlib
    from types import SimpleNamespace
    from sec_agent.agent_runtime import technical_sources as ts
    from sec_agent.agent_runtime.technical_endpoints import structured, resolve
    monkeypatch.setattr(ts,"ROOT",tmp_path)
    ts.registry.cache_clear()
    body=b'{"type":"test"}'
    blob=hashlib.sha1(b'blob 15\0'+body,usedforsecurity=False).hexdigest()
    tree={"sha":"1"*40,"tree":[dict(type="blob",path="systems/a.json",sha=blob)],"truncated":False}
    data=dict(encoding="base64",content=base64.b64encode(body).decode(),size=len(body),sha=blob)
    async def fetch(spec):
        doc=structured(spec,tree if spec.kind=="github_tree" else data)
        return [json.dumps(doc)],"c"*64
    monkeypatch.setattr(ts,"fetch",fetch)
    lib=ts.TechnicalLibrary(SimpleNamespace(research_as_of=datetime.now(timezone.utc),run_scope_digest='A'))
    res=asyncio.run(lib.search("tech: GitHub org/project tree v1 systems json",500))
    assert not res["items"] and not res["writer_citable"]
    key=res["choices"][0]["query"]
    assert blob in key
    locator = res["choices"][0]["document_id"]
    other = ts.TechnicalLibrary(SimpleNamespace(research_as_of=datetime.now(timezone.utc),run_scope_digest="B"))
    assert not asyncio.run(other.open_selected(locator,0,500,None,""))["items"]
    opened = asyncio.run(lib.open_selected(locator,0,500,None,""))
    assert json.loads(opened["items"][0]["passage"])["text"] == body.decode()
    assert len(lib.opened) == 2 and lib.budget == len(opened["items"][0]["passage"])
    assert asyncio.run(lib.open_selected(locator,0,500,None,"test"))["items"]
    assert len(lib.opened) == 2
    original=asyncio.run(lib.search(key,500))
    assert json.loads(original["items"][0]["passage"])["text"]==body.decode()
    with pytest.raises(ValueError):
        structured(resolve(key[6:]),dict(data,content='YWJj'))



def test_inference_results_are_versioned_tree_queries():
    from sec_agent.agent_runtime.technical_endpoints import resolve
    assert resolve("MLPerf inference v5.0 H100 server summary") == resolve(
        "github mlcommons/inference_results_v5.0 tree main H100 server summary")
    assert resolve("MLCommons Inference v4.0 TPU Offline").kind == "github_tree"
    assert resolve("MLPerf inference v4.0 ../../secret") is None


def test_holdings_aggregate_is_not_page_or_option_total():
    from sec_agent.research_foundation.sec_financial_records import _holdings_page,_THIRTEEN_F
    package = dict(cik="1",accession="test",form="13F-HR",report_date="2024-09-30",
                   filing_date="2024-11-14",filing_index_url="test")
    def capture(extra="", offset=0, selector='123456789'):
        entry = '''<infoTable><nameOfIssuer>A</nameOfIssuer><titleOfClass>COM</titleOfClass>
        <cusip>123456789</cusip><value>21</value><shrsOrPrnAmt><sshPrnamt>2</sshPrnamt>
        <sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>'''
        raw = f'<informationTable xmlns="{_THIRTEEN_F}">'+entry*10+entry.replace('</infoTable>',extra+'</infoTable>')+'</informationTable>'
        rows,total = _holdings_page(raw.encode(),'sec_13f',package,None,'test',selector,offset,4)
        assert total==11 and len(rows)==4
        return rows[0].get("filing_security_total")
    assert capture()["shares"]=="22" and capture(offset=4)["market_value_usd"]=="231"
    assert capture("<putCall>Call</putCall>") is None
    assert capture(offset=4, selector="") == capture()
    assert capture("<putCall>Put</putCall>", selector="") is None
    package.update(form='13F-HR/A')
    assert capture() is None
