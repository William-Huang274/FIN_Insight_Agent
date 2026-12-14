import asyncio
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import ToolException
from test_research_desk import d, post, OWNER, ref
from test_financial_register import save, assumption
from test_project_asset_tools import tools, call, Read
from sec_agent.agent_runtime.project_archive_tools import (
    install,
    Lookup,
    PreserveResearch,
)
from sec_agent.agent_runtime.project_calculation import check_project_inputs
from sec_agent.research_foundation import (
    research_capture as capture,
    project_work as work,
)
from sec_agent.research_foundation.project_asset_access import (
    require_task_assets,
    ProjectAssetUnavailable,
)
from sec_agent.research_foundation.project_library import ProjectLibrary
from sec_agent.research_foundation.research_archive import Archive
from sec_agent.research_foundation.source_bound_calculator import (
    run_calculation,
    parse_calculation,
)
from sec_agent.research_foundation.report_charts import ReportChart, bind_report_charts


def book(d):
    return Archive(
        ProjectLibrary(d.store.root.parent / "project-library"), OWNER, d.pid
    )


def calc(op):
    return parse_calculation(
        dict(
            expression="a*2",
            operands=dict(a=op),
            result_unit="USD",
            rationale="two periods",
        )
    )


def test_project_choices(d):
    a = save(d, assumption("现金", "100"))
    data = call(tools(d)["read_project_asset"], Read(refs=[ref(a, "field")]))[1]
    sid = data["calculation_inputs"][0]["source_id"]
    src = data["source_items"]
    op = dict(literal="100", assumption_note="独立估计")
    with pytest.raises(ToolException):
        check_project_inputs(calc(op), src)
    for args, mode in [
        (dict(source_id=sid), "reuse"),
        (dict(op, independent=True), "independent"),
        (dict(op, based_on=sid, literal="101"), "revised"),
    ]:
        req = calc(args)
        check_project_inputs(req, src)
        row = run_calculation(req, src.__getitem__)
        assert row["operands"]["a"]["relationship"] == mode
        if mode != "independent":
            assert row["operands"]["a"]["project_input"]["id"] == a["id"]
    with pytest.raises((KeyError, ValueError)):
        run_calculation(calc(dict(op, based_on="invented")), src.__getitem__)


def filing():
    url = "https://data.sec.gov/api/xbrl/companyconcept/CIK0000000001/us-gaap/Test.json"
    v = dict(
        val=32,
        end="2025-12-31",
        filed="2026-02-01",
        form="10-K",
        accn="0000000001-26-000001",
    )
    raw = json.dumps(
        dict(cik=1, tag="Test", taxonomy="us-gaap", units={"USD": [v]})
    ).encode()
    return (
        url,
        raw,
        dict(
            source="sec_companyfacts",
            status="ok",
            research_as_of="2026-03-01",
            receipts=[
                dict(source_url=url, sha256=sha256(raw).hexdigest(), http_status=200)
            ],
            items=[dict(v, data_url=url, unit="USD")],
        ),
    )


def test_sponsored_sec_tool_preserves_verified_source_and_cutoff(monkeypatch):
    from datetime import date
    from connectors.sec_edgar_connector import SecEdgarConnector
    from sec_agent.agent_runtime.project_sec_read import Question, grant

    url, raw, body = filing()
    def fetch(self, target, **options):
        assert target == url
        return raw

    monkeypatch.setattr(SecEdgarConnector, "read_public_resource", fetch)
    tool = grant("Research test@example.com", date(2026, 3, 1)).tool
    q = Question(cik="1", tag="Test", unit="USD")
    visible, result = asyncio.run(tool.coroutine(request=q))
    expected = capture.concepts(body, {url: [("application/json", raw)]})
    assert expected and result["verified_sec_inputs"] == expected
    assert json.loads(visible)["verified_sec_inputs"] == expected
    q.as_of = date(2026, 1, 31)
    assert not asyncio.run(tool.coroutine(request=q))[1]["verified_sec_inputs"]


def test_regulator_to_calculation_and_revocation(d):
    b = book(d)
    url, raw, body = filing()
    bag = {url: [("application/json", raw)]}
    assert not capture.concepts(body, {url: [("", raw + b" ")]})
    assert not capture.concepts(dict(body, research_as_of="2025-01-01"), bag)
    src = capture.concepts(body, bag)
    sid = next(iter(src))
    body["verified_sec_inputs"] = src
    for i in range(2):
        counts = b.save(
            d.chat, "run", str(i), "query_official_research_data", body, bag, {}
        )
        assert counts["added"] == (2 if i == 0 else 0)
    assert b.binary(b.page("documents")["rows"][0]["key"])[1] == raw
    row = run_calculation(calc(dict(source_id=sid)), src.__getitem__)
    b.save(d.chat, "run", "calc", "calculate_research_metric", row, {}, src)
    out = b.page("numbers", grade="derived")["rows"][0]
    assert out["allowed"] and out["value"] == "64"
    path = "/desk/fields/archive"
    assert len(d.get(path + "?thread=" + d.chat)["rows"]) == 3
    assert d.get(path + "/" + out["key"])["inputs"][0]["grade"] == "verified"
    meta = d.n.rows[d.src]["metadata"]
    middleware = []
    grants = asyncio.run(
        install(d.sdk, d.store, d.src, meta, "another", None, middleware)
    )
    assert grants
    stored = call(grants[0].tool, Lookup(key=out["key"]))[1]["source_items"]
    assert (
        run_calculation(
            calc(dict(source_id=row["calculation_id"])), stored.__getitem__
        )["value_decimal"]
        == "128"
    )
    chart = ReportChart(
        title="two values",
        unit="USD",
        interpretation="compare like periods",
        points=[
            dict(label=k, source=dict(source_id=i))
            for k, i in [("base", sid), ("twice", row["calculation_id"])]
        ],
    )
    assert (
        bind_report_charts([chart], stored.__getitem__)[0]["points"][1]["value"] == 64
    )
    require_task_assets(d.store, d.src)
    key = b.page("documents")["rows"][0]["key"]
    visible=b.reopen_many([key,out["key"]])
    assert set(visible)=={key,out["key"]}
    assert visible[out["key"]]["title"]==out["title"]
    # Reopening a number, a calculation or an existing chat must not bypass
    # damage to a parent, even when permissions and the metadata still match.
    with b.lib.documents.connect() as db:
        db.execute("UPDATE research_files SET bytes=? WHERE s=?", (b"x"*len(raw), b.s))
    assert b.reopen_many([key, out["key"]]) == {}
    assert not b.page(reusable=True)["rows"]
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.src)
    with pytest.raises(work.Unavailable):
        b.detail(out["key"], reopen=True)
    with b.lib.documents.connect() as db:
        db.execute("UPDATE research_files SET bytes=? WHERE s=?", (raw, b.s))
    assert b.detail(out["key"], reopen=True)
    post(d, "fields/archive/" + key + "/permission", allowed=False)
    assert b.reopen_many([key,out["key"]])=={}
    assert not b.detail(out["key"])["allowed"]
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.src)
    with pytest.raises(work.Unavailable):
        b.detail(out["key"], reopen=True)
    assert not b.page(reusable=True)["rows"]


def test_files_read_only_success_dedup_and_scope(d):
    b = book(d)
    mw = PreserveResearch(b, d.chat, "r", None)

    async def one(url, raw, status="success", operation="read"):
        async def read(req):
            capture.collect(url, 200, "application/pdf", raw)
            item = dict(
                source_url=url,
                passage="verified excerpt",
                passage_id="PASSAGE::" + url + raw.hex(),
                result_state="source_bound_passage",
                writer_citable=True,
                numeric_fact_authority=False,
            )
            return ToolMessage(
                content="{}",
                artifact=dict(operation=operation, items=[item]),
                status=status,
                tool_call_id="c",
            )

        return await mw.awrap_tool_call(
            SimpleNamespace(tool_call={"name": "read_public_source"}, state={}), read
        )

    u = "https://example.org/a.pdf"
    asyncio.run(one(u, b"bad", "error"))
    assert not b.save(
        d.chat,
        "r",
        "candidate",
        "read_public_source",
        dict(
            operation="search",
            items=[dict(result_state="retrieval_candidate", writer_citable=False)],
        ),
        {u: [("application/pdf", b"bad")]},
        {},
    )
    assert not b.page()["rows"]
    assert (
        asyncio.run(one(u, b"a", operation="search")).artifact["project_capture"][
            "files"
        ]
        == 1
    )
    for url, raw in [(u, b"a"), (u, b"a"), (u, b"b"), (u + "?attachment", b"a")]:
        result = asyncio.run(one(url, raw))
        assert not result.artifact["project_capture"].get("failed")
    rows = b.page()["rows"]
    assert len(rows) == 3 and not any(x["allowed"] for x in rows)
    with b.lib.documents.connect() as db:
        assert db.execute("select count(*) from research_files").fetchone()[0] == 2
    key = rows[0]["key"]
    b.grant(key, True)
    assert b.detail(key, reopen=True)
    assert not b.page(cutoff="2001-01-01")["rows"]
    assert not Archive(b.lib, OWNER, d.other).page()["rows"]
    d.index["assignments"][d.chat] = d.other
    d.save()
    assert not b.page()["rows"]
    with pytest.raises(work.Unavailable):
        b.binary(key)


def test_search_attachment_reuse_requires_exact_capture(d):
    b = book(d)
    url = "https://www.sec.gov/a.htm"

    def read(i, receipt, files, **kw):
        item = dict(
            source_url=url,
            document_id="doc",
            passage_id=f"p{i}",
            passage=str(i),
            content_sha256=str(i),
            result_state="source_bound_passage",
            writer_citable=True,
            numeric_fact_authority=False,
            source_locator={"capture_receipt_digest": receipt},
        )
        b.save(
            d.chat,
            "r",
            str(i),
            "read_public_source",
            dict(operation="search", items=[item]),
            files,
            {},
            **kw,
        )
        return next(
            x
            for x in b.page()["rows"]
            if b.detail(x["key"])["item"]["passage"] == str(i)
        )

    files = {url: [("text/html", b"12345")]}
    first = read(1, "a", files)
    assert first["file"]
    assert read(2, "a", {})["file"]
    assert not read(3, "b", {})["file"]
    assert read(4, "c", files, matched_at="2026-01-01")["file"]["matched_at"]
    assert not read(5, "c", {})["file"]
    b.grant(first["key"], False)
    with pytest.raises(work.Unavailable):
        read(6, "a", {})
    b.grant(first["key"], True)
    with b.lib.documents.connect() as db:
        db.execute("DELETE FROM research_files WHERE s=?", (b.s,))
    with pytest.raises(work.Unavailable):
        read(7, "a", {})
    assert not b.grant(first["key"], False)["permitted"]
    with pytest.raises(work.Unavailable):
        b.grant(first["key"], True)
    with b.lib.documents.connect() as db:
        assert not db.execute("SELECT 1 FROM research_uses WHERE s=? AND call IN ('6','7')", (b.s,)).fetchone()

def test_archived_pdf_purpose_deduplication_and_scope(d):
    archive = book(d)
    raw = b"%PDF-1.4\nfixture"
    saved = archive.upload_pdf(d.chat, "验收件.pdf", raw, "核对支付期间", ["现金流"])
    assert not saved["permitted"]
    same = archive.upload_pdf(d.chat, "原件副本.pdf", raw, "核对支付期间与币种", ["期间"])
    assert same["key"] == saved["key"]
    assert archive.binary(saved["key"])[1] == raw
    archive.describe(saved["key"], "复核截止日", ["审阅"])
    reread = book(d).detail(saved["key"])
    assert (reread["purpose"], reread["tags"]) == ("复核截止日", ["审阅"])
    with pytest.raises(work.Unavailable):
        archive.upload_pdf("unassigned", "超出范围.pdf", raw, "隔离验证", [])


def test_user_and_agent_share_bytes_but_never_grants_or_reuse_corruption(d):
    archive = book(d)
    raw = b"%PDF-1.4\nindependent source"
    upload = archive.upload_pdf(d.chat, "uploaded.pdf", raw, "研究", [])
    url = "https://www.sec.gov/Archives/example.pdf"
    item = dict(source_url=url, passage="excerpt", passage_id="PASSAGE::version",
                result_state="source_bound_passage", writer_citable=True,
                numeric_fact_authority=False)

    def ingest(call):
        return archive.save(d.chat, "run", call, "read_public_source",
                            dict(operation="read", items=[item]), {url: [("application/pdf", raw)]}, {})

    assert ingest("call")["reused_bytes"] == len(raw)
    other, = [x for x in archive.page()["rows"] if x["key"] != upload["key"]]
    assert other["allowed"] and not archive.detail(upload["key"])["allowed"]
    archive.grant(other["key"], False)
    archive.grant(upload["key"], True)
    assert archive.detail(upload["key"])["allowed"] and not archive.detail(other["key"])["allowed"]
    with archive.lib.documents.connect() as db:
        assert db.execute("UPDATE research_files SET bytes=? WHERE s=?", (b"corrupt", archive.s)).rowcount == 1
    with pytest.raises(work.Unavailable):
        archive.upload_pdf(d.chat, "again.pdf", raw, "replay", [])
    with pytest.raises(work.Unavailable):
        ingest("repeat")
    with archive.lib.documents.connect() as db:
        assert not db.execute("SELECT 1 FROM research_uses WHERE s=? AND call='repeat'", (archive.s,)).fetchone()


def test_archived_pdf_http_round_trip(d):
    import base64

    raw = b"%PDF-1.4\nsource fixture"
    item = post(d, "fields/archive/upload", thread=d.chat, title="statement.pdf",
                purpose="check reporting period", tags=["period"],
                content=base64.b64encode(raw).decode())
    route = "fields/archive/" + item["key"]
    post(d, route + "/description", purpose="compare reported totals", tags=["total"])
    assert d.http.get(d.url + "/desk/" + route + "/file").content == raw
    events = d.http.get(d.url + "/desk/fields/archive-activity")
    assert events.status_code == 200
    assert events.json()["items"][0]["purpose"] == "compare reported totals"


def _project_report(d,raw,lei,period,marker):
    """Simulate only regulator HTTP. Run the real parser, middleware and project tools."""
    import httpx
    from sec_agent.agent_runtime.official_research import official_research_tool
    from sec_agent.agent_runtime.technical_sources import TechnicalLibrary
    from sec_agent.agent_runtime.project_asset_tools import Search
    b=book(d)
    name="query_official_research_data"
    def response(req):
        if req.method=="POST":
            record=dict(type='Annual Financial Report',tag_esef='Tagged',document_date=period,
                        company='Example PLC',lei=lei,disclosure_id='NI-000123456-0',hist_seq=1,
                        headline='Annual Report',submitted_date='2025-05-01T10:00:00Z',
                        publication_date='2025-05-01T11:00:00Z',download_link='NSM/Portal/NI-000123456/report.zip')
            return httpx.Response(200,json={'hits':{'total':{'value':1},'hits':[{'_source':record}]}})
        return httpx.Response(200,content=raw)
    def invoke(doc,tid):
        granted=official_research_tool(transport=httpx.MockTransport(response),technical_library=doc)
        mw=PreserveResearch(b,tid,'r',None)
        req=SimpleNamespace(tool_call={'name':name},state={})
        async def native(_):
            return await granted.tool.ainvoke(dict(name=name,id='test',type='tool_call',args=dict(
                source='fca_nsm_annual_reports',identifier=lei,period=period)))
        msg=asyncio.run(mw.awrap_tool_call(req,native))
        assert msg.artifact['status']=='ok',msg.artifact
        return msg.artifact
    library=TechnicalLibrary(SimpleNamespace(run_scope_digest='a'*64))
    a=invoke(library,d.chat)
    assert a['project_capture']['files']==1
    other=TechnicalLibrary(SimpleNamespace(run_scope_digest='b'*64))
    copy=invoke(other,d.chat)
    assert copy['project_capture']['reused_bytes']==len(raw) and copy['project_capture']['duplicate']==1
    assert copy['items'][0]['document_id']!=a['items'][0]['document_id']
    [record]=b.page(q=marker,reusable=True)['rows']
    key=record['key']
    assert b.binary(key)[1]==raw and record['file']['hash']==sha256(raw).hexdigest()
    assert not b.page(q=marker,cutoff="2000-01-01",reusable=True)['rows']
    assert not Archive(b.lib,OWNER,d.other).page(q=marker,reusable=True)['rows']
    assert b.lib.search(OWNER,d.pid,marker)['saved_originals']['rows'][0]['key']==key
    result=call(tools(d)["search_project_assets"],Search(query=marker))[1]
    assert result["saved_originals"][0]["key"]==key
    grants=asyncio.run(install(d.sdk,d.store,d.src,d.n.rows[d.src]["metadata"],"new-session",None,[]))
    get=grants[0].tool
    multi="Example PLC 2025 annual report Orchard"
    assert b.lib.search(OWNER,d.pid,multi)["saved_originals"]["rows"][0]["key"]==key
    assert call(tools(d)["search_project_assets"],Search(query=multi))[1]["saved_originals"][0]["key"]==key
    assert not b.page(q="Example PLC 半年报",reusable=True)["rows"]
    assert not b.page(q="Example PLC period end 2024-01-01",reusable=True)["rows"]
    assert not b.page(q=multi,reusable=True,cutoff="2000-01-01")["rows"]
    found=call(get,Lookup(query=marker))[1]
    assert found["rows"][0]["key"]==key
    reopened=call(get,Lookup(key=key,query=marker))[1]
    hit=reopened["item"]
    assert marker in hit["passage"] and hit["source_locator"]["original_sha256"]==sha256(raw).hexdigest()
    assert not hit["numeric_fact_authority"]
    related=call(get,Lookup(key=key,query="Orchard contracts"))[1]
    assert related["match_kind"]=="related" and marker in related["item"]["passage"]
    assert not call(get,Lookup(key=key,query="unrelated-missing-marker"))[1]["source_items"]
    require_task_assets(d.store,d.src)
    state=b.lib.intake(OWNER,d.pid)
    assert any(r['lexical'] and r['vector']=='local_only' for r in state['reports'])
    b.grant(key,False)
    assert not b.page(q=marker,reusable=True)["rows"]
    assert not b.lib.search(OWNER,d.pid,marker).get("saved_originals")
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store,d.src)
    with pytest.raises(ToolException):
        call(get,Lookup(key=key))
    invoke(other,d.chat)
    assert not b.page(q=marker,reusable=True)['rows']
    return key


def test_project_report_offline_full_text_and_revocation(d):
    from io import BytesIO
    from zipfile import ZipFile
    lei='2138002P5RNKC5W2JZ46'
    end='2025-02-22'
    buf=BytesIO()
    with ZipFile(buf,'w') as z:
        z.writestr('reports/demo.xhtml',
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:x="http://www.xbrl.org/2003/instance">'
            '<head><x:context><x:entity><x:identifier scheme="http://standards.iso.org/iso/17442">'+lei+
            '</x:identifier></x:entity><x:period><x:endDate>'+end+'</x:endDate></x:period></x:context></head>'
            '<body>'+'Heading '*1550+'Orchard costs and contracts</body></html>')
        z.writestr('schema.xsd','schema')
    _project_report(d,buf.getvalue(),lei,end,'Orchard costs')
    assert not book(d).lib.intake(OWNER,d.pid)['reports']


def test_authorized_knowledge_search_scope_and_upload(d):
    from sec_agent.research_foundation.project_text_index import ranked
    lib=book(d).lib
    scope=lib.scope(OWNER,d.pid)
    lib.documents.add(scope,"Mercury 2025.md",b"Industrial cloud operating income increased.")
    result=lib.search(OWNER,d.pid,"Mercury 2025 营业利润")
    assert result["total"]==1 and result["items"][0]["match_kind"]=="related"
    assert lib.search(OWNER,d.other,"Mercury 2025 营业利润")["total"]==0
    # Two fiscal editions and another issuer which mentions the subject.
    records={key:dict(title=title,issuer=issuer,period=period,item=dict(source=kind,issuer_code=code,
            issuer_english_name=english)) for key,title,issuer,period,kind,code,english in [
        ('a','中間報告','水星','2025-09-30','edinet_public_half_year_reports','E00101','Mercury PLC'),
        ('b','年次報告','水星','2025-03-31','edinet_public_annual_reports','E00101','Mercury PLC'),
        ('c','中間報告','金星','2025-09-30','edinet_public_half_year_reports','E00102','Venus PLC')]}
    def content(k):
        return records[k]['item']['issuer_english_name'], 'Mercury PLC sales'
    assert list(ranked("Mercury PLC 水星 2025 半年报",records,content))==['a']
    assert list(ranked("水星 年报",records,content))==['b']
    # A peer has more metric terms in the same period and names the requested issuer.
    def peers(k):
        text="Japan" if k=="a" else "Mercury Japan operating income"
        return records[k]["item"]["issuer_english_name"],text
    order=list(ranked("Mercury half-year Japan operating income",records,peers))
    assert order[0]=="a" and "b" not in order
    assert list(ranked("Mercury Japan operating income",records,peers))[0] in ("a","b")
    assert not ranked("水星 半年报 期末 2025-03-31",records,content)


def test_scope_issuer_hints_require_both_names_and_unique_alias(tmp_path):
    import json
    from sec_agent.research_foundation.project_text_index import public_names,report_cards
    (tmp_path/'issuer-names.json').write_text(json.dumps([
        dict(lei='A',legal=['Alpha','甲公司'],hints=['甲企','共同']),
        dict(lei='B',legal=['Beta','乙公司'],hints=['共同'])]))
    doc=dict(issuer='甲公司',title='report',grade='disclosure',purpose='private',
             item=dict(issuer_code='E12345',issuer_english_name='Alpha',project_text_sha256='sha'))
    rows={'first':doc,'different':dict(doc,issuer='乙公司',item=dict(doc['item'],project_text_sha256='other'))}
    names=public_names(tmp_path,rows)
    assert names=={'first':['甲企']}
    cards=report_cards(rows,names,['sha'])
    assert len(cards)==1 and 'private' not in str(cards) and '甲企' in cards[0]['model_text']


def test_archive_grouped_label_and_approved_transfer_notice():
    import asyncio
    from concurrent.futures import Future
    from types import SimpleNamespace as NS
    from sec_agent.agent_runtime.project_archive_tools import PreserveResearch, _layout_lead

    text="Adju sted op erating profit 1,111 2,222 "+("x"*1800)+" 2025 2024 €m €m "+("Z "*175)+" Re sul t 123,456 234,567"
    start=_layout_lead(text,'result',0)
    assert start>0 and '2025 2024' in text[start:start+3600]
    assert _layout_lead(text,'123456',0) is None
    assert _layout_lead(text,'result',len(text)-9) is None

    async def check():
        session=PreserveResearch(None,'t','r',None)
        work=Future()
        session.pending['123456789abcdef0']=('query_official_research_data',work)
        req=NS(tools=[NS(name='query_official_research_data')],system_message=None,
               override=lambda **kwargs:NS(**kwargs))
        async def answer(view):
            return view.system_message
        assert await session.awrap_model_call(req,answer) is None
        work.set_result(dict(status='verified'))
        assert '123456789abcdef0' in (await session.awrap_model_call(req,answer)).text
        assert await session.awrap_model_call(req,answer) is None
    asyncio.run(check())


def test_scoped_body_windows_and_batch_reuse(tmp_path):
    from types import SimpleNamespace as NS
    from threading import Lock
    from sec_agent.research_foundation.project_text_index import report_sections,active_lookup,once_per_batch
    row=dict(grade='disclosure',item=dict(project_text_sha256='a'),file=dict(mime='application/pdf'))
    book=NS(report_text=lambda k,cutoff:(row,['not approved','!'+('A'*3000)+'!']))
    cards=[dict(node_id='x')]
    grant=dict(sha='a',ranges=[[2,1,3001]])
    chunks=report_sections(book,cards,{'x':grant})
    assert [r['location'] for r in chunks]==[dict(pdf_page=2,offset=1),dict(pdf_page=2,offset=1601)]
    assert all(set(r['model_text'])=={'A'} for r in chunks)
    assert not report_sections(book,cards,{'x':dict(grant,sha='b')})
    seen=[]
    token=active_lookup.set((Lock(),{}))
    try:
        def rank():
            seen.append(1)
            return {'x':dict(score=1)}
        for k in ['q','q','changed']:
            assert once_per_batch(k,rank)['x']['score']==1
        assert len(seen)==2
    finally:
        active_lookup.reset(token)
    once_per_batch('q',rank)
    assert len(seen)==3


def test_active_report_wait_rechecks_after_transfer():
    import asyncio
    from concurrent.futures import Future
    from sec_agent.research_foundation.public_report_downloads import _continue_active
    async def attempt(access):
        f=Future()
        async def admitted():
            return next(access)
        asyncio.get_running_loop().call_soon(f.set_result,dict(status='verified'))
        return await _continue_active(f,admitted,seconds=1)
    assert asyncio.run(attempt(iter([True,True])))['resumed_by']=='authorized_run'
    assert asyncio.run(attempt(iter([True,False]))) is None
    assert asyncio.run(attempt(iter([False]))) is None


def test_market_namespace_and_ambiguous_symbol(tmp_path):
    import json
    from sec_agent.research_foundation.project_text_index import public_names
    from scripts.data_retrieval.public_issuer_names import bulk_records, consolidate
    f=tmp_path/'tickers.csv'
    f.write_text("cik_str,ticker,title\n1,AAA,Alpha\n2,BBB,Beta\n1,BBB,Alpha\n")
    (tmp_path/'issuer-names.json').write_text(json.dumps(consolidate(bulk_records([f]))))
    names=public_names(tmp_path,dict(one=dict(item=dict(cik=1)),two=dict(item=dict(cik=2)),
                                    three=dict(item=dict(issuer_code='1'))))
    assert names=={'one':['aaa']}


def test_only_delimited_printed_page_for_split_layout():
    from sec_agent.agent_runtime.project_archive_tools import _layout_lead,_printed_window
    header="An nual Report and Financial Statements 2025 "
    body=header+"45. Gr oup in come statement 2025 2024 £m £m Op erating profit 2,341 2,010 "+header+"46."
    hit=_layout_lead(body,'Group income statement operating profit',0,hit_only=True)
    assert _printed_window(body,hit)[2]==46
    assert not _printed_window(body.replace('46.','47.'),hit)
    assert not _layout_lead(body,'Company income statement operating profit',0,hit_only=True)

def test_intake_real_files_failures_and_revocation(d):
    from io import BytesIO
    from PIL import Image
    lib=book(d).lib
    scope=lib.scope(OWNER,d.pid)
    doc=lib.receive(scope,"Sales.md",b"# Sales\nRevenue 2025 123")
    image=BytesIO()
    Image.new("RGB",(16,16)).save(image,format="PNG")
    lib.receive(scope,"photo.png",image.getvalue())
    with pytest.raises(ValueError):
        lib.receive(scope,"bad.pdf",b"not a pdf")
    status=lib.intake(OWNER,d.pid)
    rows={r["name"]:r for r in status["documents"]}
    assert rows["Sales.md"]["lexical"] and rows["Sales.md"]["vector"]=="local_only"
    assert rows["photo.png"]["needs_vision"] and not rows["photo.png"]["lexical"]
    assert status["jobs"][0]["stage"]=="failed_parsing" and "bad.pdf" not in str(status)
    with pytest.raises(KeyError):
        lib.intake("other-user",d.pid)
    lib.set_access(OWNER,d.pid,"document",doc["document_id"],True)
    assert "Sales.md" not in str(lib.intake(OWNER,d.pid))

def test_project_candidate_restart_compare_publish_revert(tmp_path):
    from scripts.data_retrieval.project_index_job import ProjectJob
    from sec_agent.research_foundation.project_text_index import active_report_index,prepare_report_sections
    from retrieval.qwen_api import RetrievalResponse
    class API:
        embedding_model="text-embedding-v4"
        rerank_model="qwen3-rerank"
        def embed(self,texts):
            return RetrievalResponse([[1.0]+[0.0]*1023 for _ in texts],{},None,self.embedding_model)
        def rerank(self,query,texts):
            return RetrievalResponse([dict(index=i) for i in range(len(texts))],{},None,self.rerank_model)
    folder=tmp_path/'report-search'/'scope'
    folder.mkdir(parents=True)
    key="a"*64
    pages=["Growth "+str(i) for i in range(12)]
    policy=dict(allow_body=True,allow_query=True,hashes=["sha"],windows={
        key:dict(sha="sha",ranges=[[i,0,len(t)] for i,t in enumerate(pages,1)])})
    (folder/'approved.json').write_text(json.dumps(policy))
    row=dict(allowed=True,title="Sample",grade="disclosure",item=dict(lei="issuer",project_text_sha256="sha"),
             file=dict(mime="application/pdf"))
    b=SimpleNamespace(s="scope",path=tmp_path/"db",report_text=lambda *a:(row,pages),detail=lambda k:row)
    profile=dict(url="https://dashscope.aliyuncs.com/compatible-mode/v1",model=API.embedding_model,
                 measurement=dict(dimensions=1024,fingerprint="checked"))
    suite=[dict(query="growth",keys=[key],evidence={key:["Growth"]})]
    prepare_report_sections(b,policy,API())
    first=ProjectJob(b,profile,suite)
    assert first.build()["ready"]==0
    assert first.build(api=API(),max_requests=1)["ready"]==10
    resumed=ProjectJob(b,profile,suite)
    assert resumed.build(api=API(),max_requests=1)["ready"]==12
    with pytest.raises(FileNotFoundError):
        resumed.switch()
    assert resumed.compare(API(),API())["passed"]
    assert resumed.switch()==resumed.version
    assert active_report_index(folder,policy)[0]==resumed.folder
    with pytest.raises(ValueError):
        active_report_index(folder,dict(policy,allow_query=False))
    assert resumed.switch(rollback=True)=="legacy"
    assert active_report_index(folder,policy)[0]==folder
    row['allowed']=False
    with pytest.raises(ValueError):
        resumed.switch()

def test_embedding_change_same_dimensions_and_diagnostic(monkeypatch):
    from sec_agent.agent_runtime import embedding_health as health
    from sec_agent.agent_runtime.personal_research_keys import ResearchKeys
    a=dict(model="v1",url="https://example.invalid",measurement=dict(dimensions=1024,fingerprint="a"))
    assert health.compare(a,dict(a,model="v2"))["state"]=="rebuild"
    assert health.compare(a,dict(a,measurement=dict(dimensions=1024,fingerprint="b")))["state"]=="drift"
    assert health.compare(a,a)["state"]=="consistent"
    monkeypatch.setattr(ResearchKeys,"configured",lambda:None)
    item=health.grant("project-owner")
    assert not json.loads(item.tool.invoke({}))["items"]


def test_release_chunk_check_distinguishes_structure_from_content():
    from scripts.data_retrieval.audit_library_release import check_chunks
    rows=[dict(block=0,start=0,end=0,role="retained_structure"),
          dict(block=0,start=0,end=5), dict(block=0,start=3,end=2),dict(block=5)]
    result=check_chunks([dict(text="value")],rows,proof=False)
    assert result["structure_only"]==1 and not result["blank_pieces"]
    assert result["bad_bounds"]==result["bad_block"]==1
