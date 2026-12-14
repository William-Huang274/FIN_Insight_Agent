from test_research_desk import d, post, ref, pick, use, OWNER
from sec_agent.research_foundation.project_library import ProjectLibrary
from sec_agent.research_foundation.project_asset_access import (
    require_task_assets,
    ProjectAssetUnavailable,
)
from sec_agent.research_foundation import project_work as work
import pytest


def assumption(name, value, **extra):
    return dict(
        kind="assumption",
        title=name,
        period="2027E",
        unit="亿美元",
        value=value,
        reason="回款情景",
        **extra,
    )


def formula(a, b, title="经营现金缺口", expr="A-B"):
    return dict(
        kind="formula",
        title=title,
        period="2027E",
        unit="亿美元",
        reason="比较同一年度",
        expression=expr,
        args=dict(A=a["id"], B=b["id"]),
        versions=dict(A=a["revision"], B=b["revision"]),
    )


def save(d, b):
    return post(d, "fields/save", **b)["row"]


def cat(d):
    return d.get("/desk/fields")


def test_cascade_and_history(d):
    a, b, c = [
        save(d, assumption(k, v))
        for k, v in [("支出", "2300"), ("经营现金", "1980"), ("预算", "1700")]
    ]
    x = save(d, formula(a, b))
    y = save(d, formula(a, c, "预算差额"))
    z = save(d, formula(y, x, "比较"))
    old = pick(d, [ref(x, "field")])
    assert "1980" in use(d, old)
    edit = assumption("经营现金", "2100", id=b["id"], revision=1)
    edit["reason"] = "回款加快"
    assert len(post(d, "fields/preview", **edit)["affected"]) == 3
    assert len(cat(d)["rows"]) == 6 and all(r["revision"] == 1 for r in cat(d)["rows"])
    save(d, edit)
    rows = {r["id"]: r for r in cat(d)["rows"]}
    assert rows[x["id"]]["value"] == "200" and rows[x["id"]]["pending"]
    assert rows[y["id"]]["receipt"] == y["receipt"] and rows[y["id"]]["revision"] == 1
    assert rows[z["id"]]["value"] == "400"
    assert "1980" in use(d, old) and cat(d)["reads"][0]["current"] == 2
    import asyncio
    from sec_agent.research_foundation import research_desk as core

    notice = asyncio.run(
        core.current_corrections(d.sdk, d.store, d.chat, d.n.rows[d.chat]["metadata"])
    )
    assert "已有修订" in notice and x["id"] in notice
    post(d, "fields/save", 409, **edit)
    post(d, "fields/save", 409, **formula(a, b))
    post(d, "fields/" + x["id"] + "/decision", revision=2, action="review")
    assert not next(r for r in cat(d)["rows"] if r["id"] == x["id"])["pending"]
    assert (
        d.http.get(d.url.replace(d.pid, d.other) + "/desk/fields").json()["rows"] == []
    )
    post(d, "resolve", 404, desk_refs=[ref(x, "field")], as_of="2000-01-01")


def test_preview_conflict_and_tracking(d):
    a = save(d, assumption("预计支出", "2300"))
    b = save(d, assumption("经营现金", "1980"))
    edit = dict(
        assumption("经营现金", "2100", id=b["id"], revision=1), reason="回款改善"
    )
    old = post(d, "fields/preview", **edit)
    x = save(d, formula(a, b))
    pins = [dict(id=x["id"], revision=1)]
    note = post(d, "fields/notes", text="跟踪现金", refs=pins)
    assert not cat(d)["notes"][0]["stale"]
    post(d, "fields/save", 409, **edit, preview_key=old["preview_key"])
    trial = post(d, "fields/preview", **edit)
    save(d, dict(edit, preview_key=trial["preview_key"]))
    assert cat(d)["notes"][0]["stale"]
    post(d, "fields/notes", 409, **note, text="旧版", refs=pins)
    post(d, "fields/notes", **note, text="复核", refs=[dict(id=x["id"], revision=2)])
    assert [r["stale"] for r in cat(d)["notes"]] == [False, True]
    assert d.get("/desk/fields?as_of=2000-01-01")["rows"] == []


def test_filing_versions_cutoff_and_integrity(d, monkeypatch):
    import json, hashlib, uuid
    from sec_agent.research_foundation.project_sec_sources import ProjectSecSources
    from sec_agent.research_foundation import financial_disclosures as fd

    lib = ProjectLibrary(d.store.root.parent / "project-library")
    sec = ProjectSecSources(lib)
    scope = lib.scope(OWNER, d.pid)
    v = str(uuid.uuid4())
    tag = "NetCashProvidedByUsedInOperatingActivities"
    obs = [
        dict(
            start="2024-01-01",
            end="2024-03-31",
            filed=f"2024-0{i}-30",
            form="10-Q",
            accn=f"0000000001-24-00000{i}",
            val=i * 100000000,
        )
        for i in (4, 5)
    ]
    raw = json.dumps(
        dict(cik=1, facts={"us-gaap": {tag: {"units": {"USD": obs}}}})
    ).encode()
    path = sec.root / scope / v / "raw" / "EX" / "sec_companyfacts.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    meta = dict(
        status="complete",
        version=v,
        cik="0000000001",
        ticker="EX",
        sources=[
            dict(
                kind="sec_companyfacts",
                url="https://data.sec.gov/",
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        ],
    )
    with lib.documents.connect() as db:
        db.execute(
            "INSERT INTO project_sec_versions VALUES(?,?,?)",
            (scope, v, json.dumps(meta)),
        )
    initial = fd.index(lib, OWNER, d.pid, v)
    assert initial["revisions"] == 2
    assert fd.index(lib, OWNER, d.pid, v) == initial
    (x,) = cat(d)["rows"]
    assert x["revision"] == 2
    from test_project_asset_tools import tools, call, Search, Read
    t = tools(d, research_as_of="2024-05-01")
    hits = call(t["search_project_assets"], Search(kind="sec"))[1]["candidates"]
    assert len(hits) == 1 and hits[0]["ref"]["revision"] == 1
    got = call(t["read_project_asset"], Read(refs=[hits[0]["ref"]]))[1]
    val = got["calculation_inputs"][0]
    assert not val["newer_revision"]
    assert got["source_items"][val["source_id"]]["value_decimal"] == "4"
    assert d.get("/desk/fields?as_of=2024-05-01")["rows"][0]["revision"] == 1
    assert len(d.get("/desk/fields/" + x["id"])["rows"]) == 2
    assert tag in use(d, pick(d, [ref(x, "field")]))
    from sec_agent.research_foundation import financial_register as fr

    calls = []
    original = fr.access_state

    def counted(*args):
        calls.append(args[-1])
        return original(*args)

    monkeypatch.setattr(fr, "access_state", counted)
    book = fr.Register(lib, OWNER, d.pid)
    assert [r["current"] for r in book.catalog(x["id"])["rows"]] == [True, False]
    assert calls == [v]
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="校验失败"):
        fd.index(lib, OWNER, d.pid, v)
    assert not book.catalog(x["id"])["rows"]
    assert calls == [v, v]
    assert not cat(d)["rows"]
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)


def test_inline_replay_verifies_the_original_and_legacy_digest(d, monkeypatch):
    import hashlib, json, uuid
    from sec_agent.research_foundation.project_sec_sources import ProjectSecSources
    from sec_agent.research_foundation import financial_disclosures as fd

    lib = ProjectLibrary(d.store.root.parent / "project-library")
    scope, version = lib.scope(OWNER, d.pid), str(uuid.uuid4())
    acc, cik = "0001652044-24-000001", "0001652044"
    base = ProjectSecSources(lib).root / scope / version
    source = base / "raw" / "EX" / "sec_submissions.json"
    source.parent.mkdir(parents=True)
    recent = dict(accessionNumber=[acc], form=["10-Q"], primaryDocument=["main.htm"],
                  filingDate=["2024-04-30"], reportDate=["2024-03-31"])
    source.write_bytes(json.dumps(dict(cik=cik, filings=dict(recent=recent))).encode())
    meta = dict(status="complete", version=version, cik=cik, ticker="EX", sources=[
        dict(kind="sec_submissions", sha256=hashlib.sha256(source.read_bytes()).hexdigest())])
    with lib.documents.connect() as db:
        db.execute("INSERT INTO project_sec_versions VALUES(?,?,?)", (scope, version, json.dumps(meta)))
    doc = base / (acc + ".htm")
    doc.write_bytes(f"""<root xmlns="http://www.xbrl.org/2003/instance">
        <unit id="u"><measure>iso4217:USD</measure></unit>
        <context id="c"><entity><identifier>{cik}</identifier></entity>
        <period><instant>2024-03-31</instant></period></context>
        <nonFraction xmlns="http://www.xbrl.org/2013/inlineXBRL" id="amount" name="{fd.EXT}"
          scale="6" format="ixt:num-dot-decimal" unitRef="u" contextRef="c">900</nonFraction>
        </root>""".encode())
    monkeypatch.setattr(fd, "fetch", lambda url: pytest.fail("Never refetch to repair an old receipt"))
    args = lib, OWNER, d.pid, version, acc
    receipt = fd.index(*args)
    assert receipt["revisions"] == 1 and fd.index(*args) == receipt
    with lib.documents.connect() as db:
        db.execute("UPDATE financial_imports SET body=? WHERE scope=? AND version=? AND kind=?",
                   (json.dumps(receipt), scope, version, acc))
    assert fd.index(*args) == receipt
    doc.write_bytes(b"replacement")
    with pytest.raises(work.Conflict):
        fd.index(*args)


def test_rejections(d):
    a = save(d, assumption("A", "10"))
    b = save(d, assumption("B", "2"))
    x = save(d, formula(a, b))
    for expr in ("eval(A)", "A/(B-B)", "A+B+5", "A**B", "A+C"):
        post(d, "fields/save", 409, **formula(a, b, expr=expr))
    post(d, "fields/save", 409, **dict(formula(x, b), id=x["id"], revision=1))
    post(d, "fields/save", 409, **dict(formula(a, b), unit="元"))
    post(d, "fields/save", 409, **dict(formula(a, b), period="2029"))
    post(d, "fields/save", 422, **dict(assumption("伪造", "1"), kind="sec"))
    assert len(cat(d)["rows"]) == 3


def test_external_revocation(d):
    lib = ProjectLibrary(d.store.root.parent / "project-library")
    doc = lib.documents.add(
        lib.scope(OWNER, d.pid), "other.txt", "预测 1,980 亿".encode()
    )["document_id"]
    value = d.get("/desk/document?document_id=" + doc)
    e = post(
        d,
        "documents",
        document_id=doc,
        digest=value["digest"],
        sha256=value["sha256"],
        title="外部估计",
        start=0,
        end=len(value["text"]),
    )
    a = save(d, assumption("支出", "2300"))
    b = save(
        d,
        dict(
            kind="external",
            title="第三方",
            period="2027E",
            unit="亿美元",
            reason="外部估计",
            document=e["id"],
            document_revision=1,
        ),
    )
    x = save(d, formula(a, b))
    assert not x["allowed"]
    from test_project_asset_tools import tools, call, Search, Read, ToolException
    t = tools(d)
    assert not call(t["search_project_assets"], Search(kind="formula"))[1]["candidates"]
    with pytest.raises(ToolException):
        call(t["read_project_asset"], Read(refs=[ref(x,"field")]))
    post(d, "resolve", 409, desk_refs=[ref(x, "field")])
    path = "fields/" + b["id"] + "/decision"
    post(d, path, revision=1, action="allow")
    assert "1980" in use(d, pick(d, [ref(x, "field")]))
    assert call(t["read_project_asset"], Read(refs=[ref(x,"field")]))[1]["calculation_inputs"]
    post(d, path, revision=1, action="deny")
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)
    lib.set_access(OWNER, d.pid, "document", doc, True)
    assert len(cat(d)["rows"]) == 1
