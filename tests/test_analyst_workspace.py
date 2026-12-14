"""Isolated owner stores with the production HTTP, project and agent readers."""
from uuid import uuid4

import pytest

from test_project_work import Desk, OWNER
from sec_agent.research_foundation import analyst_workspace as aw, project_work
from sec_agent.research_foundation.project_library import ProjectLibrary


@pytest.fixture
def desk(tmp_path):
    client = Desk(tmp_path)
    client.path = f"/projects/{client.pid}/workspace"
    client.lib = ProjectLibrary(tmp_path / "project-library")
    return client


def change(d, payload, status=200):
    result = d.http.put(d.path, json=payload)
    assert result.status_code == status, result.text
    return result.json()


def entry(kind="document", **kwargs):
    return dict(id=str(uuid4()), base=0, card=dict(kind=kind, title="业务复查", **kwargs), data={})


def test_office_revision_isolation_and_dedup(desk):
    d = desk
    payload = entry()
    encoded = "data:image/png;base64," + "A" * 20000
    payload["data"] = {"doc": [{"image": encoded}], "private": "only in office body"}
    path = d.path + "/" + payload["id"]
    result = change(d, payload)
    assert result["revision"] == 1 and change(d, payload) == result
    assert d.http.get(path).json()["data"] == payload["data"]
    assert "only in office" not in d.http.get(d.path).text
    payload["data"]["private"] = "next"
    change(d, payload, 409)
    second = change(d, dict(payload, base=1))
    assert second["revision"] == 2 and second["digest"] != result["digest"]
    assert d.http.get(path + "?revision=1").json()["data"]["private"] != "next"
    assert d.http.get(d.path).json()["bytes"] < 22000
    assert [v["revision"] for v in d.http.get(path + "/versions").json()["items"]] == [2, 1]
    assert d.http.get(path.replace(d.pid, d.other)).status_code == 404
    assert d.http.put(d.path, json=entry(), headers={"Origin": "https://external.invalid"}).status_code == 403
    d.lib.save("different-owner", 0, {k: v for k, v in d.index.items() if k != "revision"})
    with pytest.raises(project_work.Unavailable):
        aw.AnalystWorkspace(d.lib).read("different-owner", d.pid, payload["id"])
    bad = entry(links=[str(uuid4())])
    change(d, bad, 404)
    assert len(d.http.get(d.path).json()["items"]) == 1
    d.index["projects"][0]["archived"] = True
    d.save()
    change(d, entry(), 409)
    assert d.http.get(path).json()["data"]["private"] == "next"


def test_analyst_review_lock_decimal_units_and_adoption(desk):
    d = desk
    base = dict(metric="回款", expected="-12.4", as_of="2025-02-04", unit="百万元", period="2025 Q1", basis="压力假设")
    e = entry("forecast", forecast=base, state="locked", origin="replay")
    change(d, e, 422)
    e["confirm"] = True
    change(d, e)
    e["base"] = 1
    e["card"]["state"] = "checked"
    proof = dict(kind="web", id="release", title="后续披露", url="https://example.org/1", period="2025 Q1", unit="元")
    actual = dict(base, actual="-10", finding="回收加快", released_on="2025-05-09", proof=proof)
    e["card"]["forecast"] = actual
    change(d, e, 422)
    proof["unit"] = base["unit"]
    actual["expected"] = "-10"
    change(d, e, 409)
    actual["expected"] = "-12.4"
    actual["released_on"] = "2999-01-01"
    change(d, e, 422)
    actual["released_on"] = "2025-05-09"
    assert change(d, e)["variance"] == {"delta": "2.4", "pct": "19.35"}
    assert aw.Forecast(**dict(actual, expected="0")).difference()["pct"] is None
    e["base"] = 2
    actual["actual"] = "9"
    change(d, e, 409)
    claim = entry("claim", state="adopted", origin="assistant", brief="应跟踪回款")
    change(d, claim, 409)
    change(d, dict(claim, confirm=True, reason="已复核", action="assistant"), 409)
    change(d, dict(claim, confirm=True, reason="已复核", action="review"))
    claim["card"]["brief"] = "新意见"
    change(d, dict(claim, base=1), 409)


def test_analyst_existing_sources_and_publication_to_agent(desk):
    from test_project_asset_tools import tools, call, Search, Read
    d = desk
    original = d.lib.documents.add(d.lib.scope(OWNER, d.pid), "原文.md", "保留原件".encode())
    file = d.http.get(d.path + "/materials").json()["items"][0]
    assert file["preview"] == "保留原件"
    source = {k: file[k] for k in ("kind", "id", "version", "title", "digest")}
    change(d, entry(sources=[dict(source, id="unrelated")]), 404)
    change(d, entry(sources=[dict(source, digest="unverified")]), 404)
    e = entry(sources=[source])
    e["data"]["markdown"] = "PRIVATE UNSELECTED"
    change(d, e)
    url = d.path + "/" + e["id"] + "/publication"
    publish = dict(title="回款因素", revision=1, previous=0, confirm=True, text="仅测算，不是公司指引")
    first = d.http.post(url, json=publish)
    assert first.status_code == 200, first.text
    assert d.http.post(url, json=publish).status_code == 409
    t = tools(d)
    _, listing = call(t["search_project_assets"], Search(query="回款因素"))
    pick = listing["candidates"][0]["ref"]
    assert listing["candidates"][0]["approved_summary_of_version"] == 1
    assert listing["by_type_1_based"]["summary"] == [1]
    assert "PRIVATE UNSELECTED" not in str(listing) and "仅测算" not in str(listing)
    assert pick["id"] == first.json()["id"]
    raw, _ = call(t["read_project_asset"], Read(refs=[pick]))
    assert "仅测算" in raw and "PRIVATE UNSELECTED" not in raw
    assert d.http.post(url, json=dict(publish, previous=1, stop=True)).json()["active"] is False
    # A thread already depending on the withdrawn edition must stop. In a
    # different authorized thread the entry disappears from discovery.
    from langchain_core.tools import ToolException
    with pytest.raises(ToolException):
        call(t["search_project_assets"], Search(query="回款因素"))
    d.chat = d.src
    assert not call(tools(d)["search_project_assets"], Search(query="回款因素"))[1]["candidates"]
    d.lib.set_access(OWNER, d.pid, "document", original["document_id"], True)
    assert d.http.post(url, json=dict(publish, previous=2)).status_code == 409
    assert "保留原件" not in d.http.get(d.path + "/materials").text
    assert d.http.get(d.path + "/" + e["id"]).json()["data"] == e["data"]


def test_analyst_metadata_and_quota_rollback(desk):
    d = desk
    e = entry("sheet")
    e["data"] = {"rows": [[1, 2], [3, 4]]}
    first = change(d, e)
    update = dict(id=e["id"], base=1, card=dict(e["card"], starred=True))
    assert change(d, update)["starred"]
    assert d.http.get(d.path + "/" + e["id"]).json()["data"] == e["data"]
    store = aw.AnalystWorkspace(d.lib)
    d.lib.documents.max_bytes = 4
    with pytest.raises(project_work.Conflict):
        store.save(OWNER, d.pid, aw.Edit(**entry()))
    assert len(store.index(OWNER, d.pid)["items"]) == 1
    assert store.read(OWNER, d.pid, e["id"], 1)["digest"] == first["digest"]


def test_document_source_keeps_family_across_corrections(desk):
    d = desk
    scope = d.lib.scope(OWNER, d.pid)
    original = d.lib.documents.add(scope, "初版.md", "未更正".encode())["document_id"]
    updated = d.lib.documents.add(scope, "更正.md", "更正后".encode(), revision={
        "parent": original, "change_kind": "correction", "note": "修正期间",
    })["document_id"]
    latest, = d.http.get(d.path + "/materials").json()["items"]
    assert latest["version"] == updated and latest["id"] == original
    ref = {k: latest[k] for k in ("kind", "id", "version", "title", "digest")}
    change(d, entry(sources=[ref]))
    change(d, entry(sources=[dict(ref, id=updated)]), 404)


def test_subject_links_and_archive_keep_revisions(desk):
    d = desk
    page = entry("subject")
    page["card"]["links"] = [page["id"]]
    change(d, page, 422)
    page["card"]["links"] = [str(uuid4())]
    change(d, page, 404)
    page["card"]["links"] = []
    original = change(d, page)
    source = dict(kind="entry", id=original["id"], version="1", title=original["title"], digest=original["digest"])
    change(d, entry("work", links=[original["id"]], sources=[source]))
    change(d, entry("work", sources=[dict(source, digest="stale")]), 404)
    change(d, dict(page, base=1, card=dict(page["card"], archived=True)))
    old = d.http.get(d.path + "/" + page["id"] + "?revision=1").json()
    assert not old["archived"] and old["digest"] == original["digest"]
