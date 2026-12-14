import asyncio
import pytest
from langchain_core.messages import HumanMessage
from test_research_desk import d, post, ref, pick, use, params
from test_supervisor_corrections import note
from test_project_asset_tools import tools, call, Read, Search
from test_financial_register import save, assumption
from sec_agent.agent_runtime.project_memory import ProjectMemory
from sec_agent.research_foundation import research_desk as desk
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_work_sources import public_messages
from sec_agent.research_foundation.research_outline import present


def test_public_structure_and_stage():
    text = "## 假设与情景\n💡 CALC::abc123\n## 改判条件\n待查\n~~~\n## 假标题\n~~~"
    msgs = [
        dict(type="ai", content=text, additional_kwargs=extra)
        for extra in ({"financial_review_draft": True}, {"progress_original": ""}, {})
    ]
    data = present(dict(messages=public_messages(dict(values=dict(messages=msgs)))))
    a, b, c = data["messages"]
    assert not a["final_answer"] and not b["final_answer"] and c["final_answer"]
    assert "research_outline" not in a
    x, y = c["research_outline"]["sections"]
    assert x["refs"] == ["CALC::abc123"] and y["group"] == "复核条件"
    assert text[y["start"] : y["end"]].startswith("## 改判")
    assert present(dict(view="unchanged")) == dict(view="unchanged")


def remember(d, run, question="微软云业务怎么看"):
    meta = d.n.rows[d.chat]["metadata"]
    asyncio.run(desk.current_corrections(d.sdk, d.store, d.chat, meta, run_id=run))
    agent = ProjectMemory(d.sdk, d.store, d.chat, meta, run, None)
    return asyncio.run(agent.recall([HumanMessage(content=question)]))


def test_branch_recall_revision_gate_and_revocation(d):
    item = d.select(note="原有口径")
    post(d, "corrections", **note(item))
    assert not remember(d, "r0", "苹果手机")
    result = remember(d, "r1")
    assert "原有口径" in result and "分别核算单季和累计" in result
    path = d.url + "/items/" + item["id"]
    assert d.http.put(
        path, json=dict(revision=1, title="微软修订", note="新口径", tracking=True)
    ).is_success
    with pytest.raises(ProjectAssetUnavailable):
        desk.require_current_corrections(d.store, d.chat)
    assert "新口径" in remember(d, "r2")
    rows = d.get("/desk/continuity?view=uses&thread=" + d.chat)["rows"]
    assert any(x["status"] == "changed" and x["current"] == 2 for x in rows)
    assert d.get("/desk/continuity?view=memory&q=微软")["rows"][0]["review_count"] == 1
    assert d.http.put(
        path, json=dict(revision=2, title="微软修订", recall=False)
    ).is_success
    assert not d.get("/desk/continuity?view=memory")["rows"]
    with pytest.raises(ProjectAssetUnavailable):
        desk.require_current_corrections(d.store, d.chat)


def test_no_automatic_read_without_marks(d):
    d.select(important=False, tracking=False)
    assert not remember(d, "r")
    assert not d.get("/desk/continuity?view=uses")["rows"]


def test_only_actual_reads_and_reverse_lookup(d):
    a = save(d, assumption("购建", "2300"))
    t = tools(d)
    call(t["search_project_assets"], Search(query="购建"))
    assert not d.get("/desk/continuity?view=uses")["rows"]
    call(t["read_project_asset"], Read(refs=[ref(a, "field")]))
    rows = d.get("/desk/continuity?view=uses&kind=field&ident=" + a["id"])["rows"]
    assert (
        len(rows) == 1
        and rows[0]["thread"] == d.chat
        and rows[0]["status"] == "current"
    )


def test_selected_model_retains_upstream(d):
    item = d.select()
    model = post(d, "models", **params(item))
    call(tools(d)["read_project_asset"], Read(refs=[ref(model, "model")]))
    rows = d.get("/desk/continuity?view=uses")["rows"]
    assert {x["kind"] for x in rows} == {"item", "model"}


def test_restricted_question_and_new_objection(d):
    item = d.select()
    assert not remember(d, "isolated", "只用今天的微软公告独立研究")
    assert "微软" in remember(d, "active")
    post(d, "corrections", **note(item))
    with pytest.raises(ProjectAssetUnavailable):
        desk.require_current_corrections(d.store, d.chat)
    assert "分别核算单季和累计" in remember(d, "fresh")


def test_runtime_message_and_restricted_recall(d):
    from types import SimpleNamespace
    from langchain_core.messages import SystemMessage
    from sec_agent.agent_runtime.supervisor_context import supervisor_context

    a = d.select(note="单独核对两种口径")
    meta = d.n.rows[d.chat]["metadata"]
    _, gate = asyncio.run(supervisor_context(d.sdk, d.store, d.chat, meta, "r", None))
    events = []
    agent = ProjectMemory(d.sdk, d.store, d.chat, meta, "r", events.append)
    request = SimpleNamespace(
        system_message=SystemMessage(content="primary"),
        override=lambda **kw: kw,
        state=dict(messages=[HumanMessage(content="微软云业务")]),
    )

    async def capture(payload):
        gate()
        return payload["system_message"].content

    for _ in range(2):
        blocks = asyncio.run(agent.awrap_model_call(request, capture))
        assert (
            blocks[0]["text"] == "primary" and "单独核对两种口径" in blocks[-1]["text"]
        )
    assert len(events) == 1
    assert d.http.put(
        d.url + "/items/" + a["id"], json=dict(revision=1, title="微软", recall=False)
    ).is_success
    assert not d.get("/desk/continuity?view=memory")["rows"]
    with pytest.raises(ProjectAssetUnavailable):
        asyncio.run(agent.awrap_model_call(request, capture))


def test_ordinary_item_opt_out_is_not_a_search_candidate(d):
    a = d.select(recall=False)
    t = tools(d)
    _, out = call(t["search_project_assets"], Search(kind="item"))
    assert not out["candidates"]
    from langchain_core.tools import ToolException

    with pytest.raises(ToolException):
        call(t["read_project_asset"], Read(refs=[ref(a)]))


def test_no_cross_project_thread_or_citation(d):
    from uuid import uuid4

    for path in (
        "/continuity?view=uses&thread=" + str(uuid4()),
        "/citations/" + str(uuid4()) + "?key=CALC::a",
    ):
        assert d.http.get(d.url + "/desk" + path).status_code == 404


def test_changed_field_stops_old_dispatch_but_not_next_historical_read(d):
    a = save(d, assumption("购建", "2300"))
    remember(d, "trial")
    t = tools(d)["read_project_asset"]
    call(t, Read(refs=[ref(a, "field")]))
    save(d, dict(assumption("购建", "2310", id=a["id"], revision=1), reason="试算调整"))
    with pytest.raises(ProjectAssetUnavailable):
        desk.require_current_corrections(d.store, d.chat)
    rows = d.get("/desk/continuity?view=uses&thread=" + d.chat)["rows"]
    assert rows[0]["status"] == "changed" and rows[0]["current"] == 2
    remember(d, "next")
    desk.require_current_corrections(d.store, d.chat)
    assert (
        call(t, Read(refs=[ref(a, "field")]))[1]["calculation_inputs"][0]["value"]
        == "2300"
    )


def test_pinned_paths(d):
    from test_financial_register import formula

    a, b = save(d, assumption("购建", "2300")), save(d, assumption("回款", "1980"))
    x = save(d, formula(a, b))
    y = save(d, formula(x, b, "间接"))
    post(d, "fields/notes", text="跟踪现金", refs=[dict(id=y["id"], revision=1)])
    save(d, dict(assumption("购建", "2200", id=a["id"], revision=1), reason="更新预算"))
    path = "/desk/impact?kind=field&ident=" + a["id"] + "&revision="
    rows = d.get(path + "1")["rows"]
    assert [r["depth"] for r in rows] == [0, 1, 2, 3]
    assert rows[0]["current"] == 2 and rows[-1]["pending"]
    assert all(
        r["revision"] == 2 for r in d.get(path + "2")["rows"] if r["kind"] == "field"
    )


def test_item_model_path_and_alias(d):
    it = d.select(note="资本开支")
    m = post(d, "models", **params(it))
    path = "/desk/impact?kind=item&ident=" + it["id"] + "&revision=1"
    assert m["id"] in [r["id"] for r in d.get(path)["rows"]]
    assert "资本开支" in remember(d, "r", "CAPEX")


def test_review_atomic_selection_and_conflict(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime import working_memory_tools as w

    def mem(owner="a", ws="w"):
        return WorkingMemory(
            tmp_path / "notes.sqlite", owner=owner, workspace=ws, actor="research"
        )

    m = mem()
    original = "一行\n不变\n三行\n"
    key = m.save("原稿", original, user_edit=True)["note_id"]
    monkeypatch.setattr(w, "memory_for", lambda *a, **kw: m)
    args = dict(title="原稿", body="修改一\n不变\n修改三\n", base_version=1)

    def write(**kw):
        return w.execute_memory_tool("WriteWorkingNote", args, {}, "research", **kw)

    pid = write(target=dict(id=key, review=True))["proposal_id"]
    assert write()["proposal_id"] == pid
    assert not mem("b").proposals(pid) and not mem(ws="other").proposals()
    with pytest.raises(ValueError):
        mem("b").decide(pid, [True, True])
    with pytest.raises(ValueError):
        m.decide(pid, [True])
    assert m.read(key)["body"] == original
    assert m.decide(pid, [True, False])["version"] == 2
    assert m.read(key)["body"] == "修改一\n不变\n三行\n"
    assert m.read(key, version=1)["body"] == original
    assert mem().proposals(pid)[0]["decisions"] == [True, False]
    with pytest.raises(ValueError):
        m.decide(pid, [True, False])
    args["base_version"] = 2
    pid = write()["proposal_id"]
    m.save("原稿", "用户再次编辑", 2, user_edit=True)
    with pytest.raises(ValueError):
        m.decide(pid, [True])
    assert not m.decide(pid, [False])["saved"]
    assert m.read(key)["body"] == "用户再次编辑"


def test_resume_scope_and_memory_warning(d):
    it = d.select(note="资本支出")
    a = save(d, assumption("购建", "2300"))
    call(tools(d)["read_project_asset"], Read(refs=[ref(a, "field")]))
    save(d, dict(assumption("购建", "2200", id=a["id"], revision=1), reason="修订"))
    rows = d.get("/desk/continuity?view=memory")["rows"]
    assert not rows[0]["source_warning"]
    from sec_agent.research_foundation import research_continuity as journal

    meta = d.n.rows[d.chat]["metadata"]
    instance = asyncio.run(desk._runtime_desk(d.sdk, d.store, d.chat, meta, None))
    assert journal.source_warning(instance, d.chat)
    journal.log(instance, d.src, "r0", "read", [ref(a, "field")])
    assert d.get("/desk/continuity?view=memory")["rows"][0]["source_warning"]
    path = "/desk/continuity?view=uses&kind=field&ident=" + a["id"] + "&revision="
    assert d.get(path + "1")["rows"] and not d.get(path + "2")["rows"]
    meta = d.n.rows[d.chat]["metadata"]
    asyncio.run(desk.current_corrections(d.sdk, d.store, d.chat, meta, run_id="resume"))
    agent = ProjectMemory(d.sdk, d.store, d.chat, meta, "resume", None)

    def repeat(q):
        return asyncio.run(
            agent.recall([HumanMessage(content=s) for s in [q] + ["/resume"] * 6])
        )

    assert "资本支出" in repeat("CAPEX")
    assert "资本支出" in repeat("站在今天，CAPEX 怎么看")
    assert not asyncio.run(agent.recall([HumanMessage(content=s) for s in
        ["站在今天，CAPEX 怎么看", "/resume 只用附件", "/resume"]]))
    assert not repeat("只用今天的微软公告独立研究")


def test_proposal_http_scope_and_review(tmp_path, monkeypatch):
    from fastapi import FastAPI, APIRouter, HTTPException
    from fastapi.testclient import TestClient
    from uuid import uuid4
    from types import SimpleNamespace
    from apps.workbench.backend.api.v1 import working_notes as api
    from apps.workbench.backend import authentication
    from sec_agent.agent_runtime.working_memory import WorkingMemory

    tid = str(uuid4())

    def memory(config, actor, *, owner, workspace):
        return WorkingMemory(
            tmp_path / "notes", owner=owner, workspace=workspace, actor=actor
        )

    monkeypatch.setattr(api, "memory_enabled", lambda: True)
    monkeypatch.setattr(api, "memory_for", memory)
    monkeypatch.setattr(authentication, "current_owner", lambda req: "alice")

    async def authorize(key, req):
        if str(key) != tid:
            raise HTTPException(404)
        return {}

    app = FastAPI()
    router = APIRouter()
    api.install_edit_routes(router, "", authorize, None)
    app.include_router(router)
    m = memory({}, "lead", owner="alice", workspace=tid)
    key = m.save("底稿", "初稿")["note_id"]
    pid = m.propose(
        {"id": key},
        SimpleNamespace(title="底稿", mode="replace", body="修改", base_version=1),
    )["proposal_id"]
    path = f"/{tid}/working-notes/proposals"
    with TestClient(app) as c:
        assert len(c.get(path).json()["proposals"]) == 1
        detail = path + "/" + pid
        assert c.get(detail.replace(tid, str(uuid4()))).status_code == 404
        assert c.get(detail).json()["chunks"][0]["old"] == "初稿"
        send = lambda **kw: c.post(detail, json={"choices": [True]}, **kw)
        assert send().status_code == 403
        headers = {"X-Workbench-Request": "1"}
        assert send(headers=headers).json()["version"] == 2
        assert send(headers=headers).status_code == 409
        assert m.read(key)["body"] == "修改"
        assert not c.get(path).json()["proposals"]
        assert c.get(detail).json()["result"] == 2


def test_model_field_fixed_values(d):
    a = save(d, assumption("回款", "1700"))
    m = params()
    m["unit"] = "亿美元"
    for x in m["parameters"]:
        if x["key"] in ("ocf", "capex"):
            x.update(unit="亿美元", period="2027E")
    ocf = next(x for x in m["parameters"] if x["key"] == "ocf")
    ocf.update(field_id=a["id"], field_revision=1, value="1701")
    post(d, "models", 409, **m)
    ocf["value"] = "1700"
    capex = next(x for x in m["parameters"] if x["key"] == "capex")
    ocf["period"] = capex["period"] = "2026E"
    post(d, "models", 409, **m)
    ocf["period"] = capex["period"] = "2027E"
    ocf.update(unit="百万元")
    m.update(unit="百万元")
    capex.update(unit="百万元")
    post(d, "models", 409, **m)
    for x in (m, ocf, capex):
        x.update(unit="亿美元")
    model = post(d, "models", **m)
    call(tools(d)["read_project_asset"], Read(refs=[ref(model, "model")]))
    assert any(
        x["kind"] == "field" for x in d.get("/desk/continuity?view=uses")["rows"]
    )
    save(d, dict(assumption("回款", "1900", id=a["id"], revision=1), reason="修订"))
    rows = d.get("/desk/impact?kind=field&ident=" + a["id"] + "&revision=1")["rows"]
    assert rows[-1]["kind"] == "model" and rows[-1]["pending"]
    assert "1900" in d.get("/desk")["models"][0]["review_hints"][0]


def test_canvas_opt_in_and_version_conflict(d):
    item = d.select()
    path = d.url + "/desk/canvas"
    v = d.get("/desk/canvas")
    assert not v["nodes"] and not v["pool"]
    pin = ref(item, "item")
    v.pop("sources")
    v.update(pool=[pin])
    assert d.http.put(path, json=v).status_code == 200
    assert d.http.put(path, json=v).status_code == 409
    got = d.get("/desk/canvas")
    assert not got["nodes"] and len(got.pop("sources")) == 1
    got["nodes"] = [dict(id="a", category="材料", material=pin, x=10, y=20)]
    assert d.http.put(path, json=got).status_code == 200
    stored = d.get("/desk/canvas")
    assert stored["nodes"][0]["material"] == pin
    assert d.http.delete(d.url + "/items/" + item["id"] + "?revision=1").status_code == 200
    hidden = d.get("/desk/canvas")
    assert list(hidden.pop("sources").values()) == [None]
    assert d.http.put(path, json=hidden).status_code == 409
    hidden.update(pool=[], nodes=[])
    assert d.http.put(path, json=hidden).status_code == 200


def test_paper_pin_exact_scope_and_line(d, monkeypatch, tmp_path):
    from apps.workbench.backend.api.v1 import working_notes as api
    from sec_agent.agent_runtime.working_memory import WorkingMemory

    def memory(config, actor, *, owner, workspace):
        return WorkingMemory(
            tmp_path / "notes", owner=owner, workspace=workspace, actor=actor
        )

    monkeypatch.setattr(api, "memory_enabled", lambda: True)
    monkeypatch.setattr(api, "memory_for", memory)
    from test_research_desk import OWNER

    m = memory({}, "lead", owner=OWNER, workspace=d.chat)
    key = m.save("底稿", "同文\n同文")["note_id"]
    a = save(d, assumption("购建", "2300"))
    body = dict(thread=d.chat, note=key, version=1, line=2, field=a["id"], revision=1)
    post(d, "pins", 404, **dict(body, line=3))
    post(d, "pins", **body)
    m.save("底稿", "另起一行\n同文\n同文", 1)
    path = "/desk/impact?kind=field&ident=" + a["id"] + "&revision=1"
    row = d.get(path)["rows"][-1]
    assert row["kind"] == "paper" and row["current"] == 2 and row["paper"]["line"] == 2
    assert not d.get(f"/desk/pins?thread={d.chat}&note={key}&version=2")["rows"]
    post(d, "pins", remove=True, **body)
    assert len(d.get(path)["rows"]) == 1


def test_voluntary_proposal_with_evidence(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime import working_memory_tools as tools

    m = WorkingMemory(tmp_path / "notes", owner="a", workspace="w", actor="lead")
    key = m.save("现金", "原判断")["note_id"]
    monkeypatch.setattr(tools, "memory_for", lambda *args, **kw: m)
    result = tools.execute_memory_tool(
        "WriteWorkingNote",
        dict(
            title="现金",
            body="新判断",
            base_version=1,
            propose_only=True,
            rationale="新披露需要复核",
        ),
        {},
        "lead",
    )
    assert result["proposed"] and m.read(key)["body"] == "原判断"
    assert m.proposals(result["proposal_id"])[0]["rationale"] == "新披露需要复核"


def test_personal_requirements_clear_and_scope(tmp_path, monkeypatch):
    from sec_agent.agent_runtime import user_context as brief
    from sec_agent.agent_runtime.working_memory import WorkingMemory

    def store(env, actor, *, owner, workspace):
        return WorkingMemory(tmp_path / "requirements", owner=owner, workspace=workspace,
                             actor=actor, allow_remote_search=False)

    monkeypatch.setattr(brief, "memory_enabled", lambda: True)
    monkeypatch.setattr(brief, "memory_for", store)
    assert brief.save_user_context("alice", "one", "区分利润与现金流", 0)["saved"]
    assert "区分利润与现金流" in brief.user_context_prompt("alice", "one")
    assert not brief.user_context_prompt("bob", "one")
    assert not brief.user_context_prompt("alice", "two")
    assert brief.save_user_context("alice", "one", "", 1)["saved"]
    assert not brief.user_context_prompt("alice", "one")
    assert not brief.save_user_context("alice", "one", "old edit", 1)["saved"]
    assert not brief.user_context_prompt("alice", "one")


def test_local_paper_changes(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime import working_memory_tools as w
    m = WorkingMemory(tmp_path / "paper", owner="a", workspace="w", actor="conversation")
    before = "💡原判断；重复\r\n下一段，重复。"
    key = m.save("稿",before,user_edit=True)["note_id"]
    monkeypatch.setattr(w,"memory_for",lambda *a,**kw:m)
    def edit(old,new):
        return dict(old=old,new=new,kind="judgment",reason="口径不同",impact="待查",evidence="附注")
    def write(*edits):
        return w.execute_memory_tool("WriteWorkingNote",dict(title="稿",base_version=1,edits=list(edits)),{},"conversation")
    first,second=edit("原判断","修订"),edit("下一段","更新")
    for bad in [[edit("重复","a")],[first,edit("判断","x")],[edit("缺失","x")],[]]:
        assert not write(*bad)["saved"]
    pid=write(second,first)["proposal_id"]
    assert write(first,second)["proposal_id"]==pid
    assert m.read(key)["body"]==before
    assert m.review_history()[0]["edits"][0]["accepted"] is None
    assert not WorkingMemory(tmp_path/"paper",owner="a",workspace="other",actor="conversation").review_history()
    m.decide(pid,[True,False])
    def read(**kw):
        return w.execute_memory_tool("ReadWorkingNote",dict(note_id=key,**kw),{},"conversation")
    assert read()["body"]==before.replace("原判断","修订")
    assert [e["accepted"] for e in read()["review_preview"][0]["edits"]]==[True,False]
    assert "review_preview" not in read(version=1) and read(version=1)["body"]==before
    assert not write(first)["saved"]


def test_batch_authority_checks_each_signature_and_rechecks(monkeypatch):
    import pytest
    from apps.workbench.backend import private_funding as pf,organization_history as hist
    from sec_agent.agent_runtime import sponsored_sources as sources
    calls=[]
    def verify(s,*_):
        if s=="bad":
            raise ValueError("signature")
        return dict(owner_id=s,project_id="p",organization_id="o")
    async def check(deps,*,sdk,owner_id,**kw):
        calls.append((owner_id,deps))
        if revoked:
            raise ValueError("revoked")
    revoked=False
    monkeypatch.setattr(pf.policy,"settings_from",lambda env:None)
    monkeypatch.setattr(pf.policy,"verified",verify)
    monkeypatch.setattr(hist,"check_organization_history_batch",check)
    monkeypatch.setattr(sources,"_local_check",pf.local_check)
    checks=[dict(scope=k,dependencies=[i]) for i,k in enumerate("aba")]
    sources.check_many(checks)
    assert calls==[("a",[0,2]),("b",[1])]
    with pytest.raises(ValueError,match="signature"):
        sources.check_many(checks+[dict(scope="bad",dependencies=[])])
    revoked=True
    with pytest.raises(ValueError,match="revoked"):
        sources.check_many(checks)


def test_sponsored_batches_preserve_all_scopes_and_fail_closed(monkeypatch):
    import pytest
    from sec_agent.agent_runtime import sponsored_sources as sources
    checks = [dict(scope={"n": i}, dependencies=[{"execution_id": i}]) for i in range(130)]
    batches = []
    def bridge(payload):
        batches.append(payload["checks"])
        return {"allowed": len(batches) < 3}
    monkeypatch.setattr(sources, "_local_check", bridge)
    with pytest.raises(ValueError, match="authority_missing"):
        sources.check_many(checks)
    assert [len(b) for b in batches] == [64, 64, 2]
    assert sum(batches, []) == checks
    seen = []
    monkeypatch.setattr(sources, "encoded", lambda payload: b"x" * 1900001)
    monkeypatch.setattr(sources, "check_access", lambda s, d: seen.append(dict(scope=s, dependencies=d)))
    sources.check_many(checks[:2])
    assert seen == checks[:2]


def test_local_review_rejects_ambiguous_unicode_and_stale_edits(tmp_path, monkeypatch):
    import pytest
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime import working_memory_tools as w
    m = WorkingMemory(tmp_path / "notes", owner="a", workspace="w", actor="conversation")
    key = m.save("original", "aaaa💡old", user_edit=True)["note_id"]
    monkeypatch.setattr(w, "memory_for", lambda *a, **kw: m)
    def propose(old, new):
        edit = dict(old=old, new=new, kind="assumption", reason="r", impact="i", evidence="e")
        return w.execute_memory_tool("WriteWorkingNote", dict(title="original", base_version=1, edits=[edit]), {}, "conversation")
    assert not propose("aaa", "a")["saved"]
    pid = propose("💡old", "new")["proposal_id"]
    other = propose("💡old", "revised")["proposal_id"]
    m.decide(other, [True])
    with pytest.raises(ValueError):
        m.decide(pid, [True])
    m.decide(pid, [False])
    assert m.read(key)["body"] == "aaaarevised"
    assert m.read(key, version=1)["body"] == "aaaa💡old"
    rows = {r["pid"]: r for r in m.review_history(key)}
    assert rows[pid]["edits"][0]["accepted"] is False
    assert rows[other]["result"] == 2


def test_paper_dependencies(tmp_path):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime.working_memory_tools import WriteWorkingNote
    m=WorkingMemory(tmp_path/"notes",owner="a",workspace="w",actor="conversation")
    key=m.save("稿","甲乙丙丁",user_edit=True)["note_id"]
    def write(*items):
        edits=[dict(old=s,new=s+"约596.2亿",kind="assumption",reason="理由",evidence="情景",impact="影响",key=s,**extra) for s,extra in items]
        return m.propose(dict(id=key),WriteWorkingNote(title="稿",base_version=1,edits=edits))
    assert not write(("甲",dict(requires=["错"])))["saved"]
    pid=write(("丙",dict(requires=["乙"])),("甲",dict(group="同一口径")),("乙",dict(group="同一口径")),("丁",{}))["proposal_id"]
    for choices,ack in [([False,False,True,False],True),([True,False,False,False],True),([True,True,False,False],False)]:
        with pytest.raises(ValueError):
            m.decide(pid,choices,acknowledge=ack)
        assert m.read(key)["version"]==1
    m.decide(pid,[True,True,False,False],acknowledge=True)
    assert m.proposals(pid)[0]["acknowledged"]
    assert m.read(key)["body"]=="甲约596.2亿乙约596.2亿丙丁"


def test_read_mixed_decisions_and_register_against_frozen_watch(tmp_path,monkeypatch):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime import working_memory_tools as w
    m=WorkingMemory(tmp_path/"p",owner="u",workspace="s",actor="conversation")
    key=m.save("稿","事实甲。方法乙。",user_edit=True)["note_id"]
    monkeypatch.setattr(w,"memory_for",lambda *a,**kw:m)
    def call(name,**args):
        return w.execute_memory_tool(name,args,{},"conversation")
    def edit(old,new):
        return dict(old=old,new=new,reason="新资料",impact="更新",evidence="原表",kind="fact")
    pid=call("WriteWorkingNote",title="稿",base_version=1,edits=[edit("事实甲","事实丙"),edit("方法乙","方法丁")])["proposal_id"]
    m.decide(pid,[True,False],True)
    watched=m.watch(key,2)
    seen=call("ReadWorkingNote",note_id=key)
    assert seen["body"]=="事实丙。方法乙。"
    assert [c["accepted"] for c in seen["last_review"]["edits"]]==[True,False]
    assert "last_review" not in call("ReadWorkingNote",note_id=key,version=1)
    args=dict(title="稿",track_epoch=watched["epoch"],base_version=2,disposition="keep",rationale="最新复核未见变化")
    assert call("WriteWorkingNote",**args)["decision"]=="keep"
    m.watch(key,2)
    assert not call("WriteWorkingNote",**args)["saved"]
    assert m.read(key)["version"]==2


@pytest.mark.parametrize("mode",["submitted","keep","uncertain","missing","conflict","failed"])
def test_delivery_checkpoint(tmp_path,mode):
    import asyncio, hashlib, json
    from langchain.agents import create_agent
    from langchain_core.messages import HumanMessage,AIMessage,ToolMessage
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime.working_memory_tools import paper_review_middleware,WriteWorkingNote
    m=WorkingMemory(tmp_path/"p",owner="u",workspace="s",actor="conversation")
    key=m.save("底稿","原判断",user_edit=True)["note_id"]
    target=m.watch(key,1)
    before=[HumanMessage(content="独立研究")]
    def receipt(name,args,data):
        cid=str(len(before))
        before.extend([AIMessage(content="",tool_calls=[dict(id=cid,name=name,args=args)]),
                       ToolMessage(content=json.dumps(data),tool_call_id=cid)])
    receipt("ReadWorkingNote",dict(note_id=key),m.read(key))
    if mode in ("submitted","failed"):
        proposal=m.propose(dict(id=key),WriteWorkingNote(title="底稿",base_version=1,body="新判断"))
        if mode=="failed":
            proposal["proposal_id"]="0"*32
        receipt("WriteWorkingNote",dict(title="底稿"),proposal)
    elif mode in ("keep","uncertain"):
        receipt("WriteWorkingNote",dict(title="底稿"),dict(checked=True,decision=mode,reason="根据不足",note_id=key,version=1,epoch=target["epoch"]))
    elif mode=="conflict":
        m.watch("")
    model=FakeMessagesListChatModel(responses=[AIMessage(content="完整回答",id="answer")])
    graph=create_agent(model,middleware=[paper_review_middleware(m,target)])
    for _ in range(2):
        result=asyncio.run(graph.ainvoke(dict(messages=before)))
        assert result["messages"][-1].text=="完整回答"
    assert m.delivery("answer",hashlib.sha256("完整回答".encode()).hexdigest())["status"]==mode
    assert not m.delivery("answer","wrong")
    assert m.read(key)["version"]==1


@pytest.mark.parametrize("choice",[True,False,None])
def test_explicit_dependency_on_another_working_paper(tmp_path,choice):
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime.working_memory_tools import WriteWorkingNote
    m=WorkingMemory(tmp_path/"p",owner="u",workspace="s",actor="conversation")
    def proposal(title,upstream=None):
        note=m.save(title,"需调整",user_edit=True)["note_id"]
        args=dict(old="需调整",new="新判断",kind="method",reason="说明",impact="复核",evidence="原文")
        if upstream:
            args["prior"]=[dict(proposal=upstream,change=1)]
        return m.propose(dict(id=note),WriteWorkingNote(title=title,base_version=1,edits=[args]))
    pid=proposal("假设")["proposal_id"]
    assert not proposal("无此前提","0"*32)["saved"]
    dep=proposal("估值",pid)["proposal_id"]
    with pytest.raises(ValueError):
        m.decide(dep,[True])
    m.decide(pid,[choice is not False])
    if choice is None:
        m.save("假设","又一版",base_version=2,user_edit=True)
    status=m.proposals(dep)[0]["prior"][0]["status"]
    if choice is True:
        assert status=="accepted" and m.decide(dep,[True])["saved"]
    else:
        assert status in ("rejected","outdated")
        with pytest.raises(ValueError):
            m.decide(dep,[True])
        assert not m.decide(dep,[False])["saved"]

@pytest.mark.parametrize("choice",["revise","keep","uncertain","invalid","stale"])
def test_last_primary_response_delivers_answer_and_scoped_decision(tmp_path,choice):
    import asyncio, hashlib
    from langchain_core.messages import AIMessage,HumanMessage,SystemMessage
    from langchain.agents.middleware.types import ModelRequest,ModelResponse
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from sec_agent.agent_runtime.working_memory import WorkingMemory
    from sec_agent.agent_runtime.working_memory_tools import paper_review_middleware
    m=WorkingMemory(tmp_path/"papers",owner="u",workspace="s",actor="conversation")
    note=m.save("底稿","原判断",user_edit=True)["note_id"]
    target=m.watch(note,1)
    hook=paper_review_middleware(m,target,require_tool=True)
    msgs=[HumanMessage(content="继续")]
    req=ModelRequest(model=FakeMessagesListChatModel(responses=[]),messages=msgs,state={"messages":msgs},
                     tools=[],system_message=SystemMessage(content="Answer now"))
    async def handler(req):
        assert req.messages[-1] is msgs[0] and "原判断" in req.messages[-2].text
        assert req.tool_choice["function"]["name"]=="SubmitTrackedAnswer" and len(req.tools)==1
        edits=[dict(old="原判断",new="有待核实",reason="范围改变",evidence="来源",kind="judgment",impact="需核查")]
        args=dict(answer="正式研究答文",disposition=choice if choice in ("keep","uncertain") else "revise",
                  rationale="范围改变",edits=edits if choice in ("revise","stale") else [])
        if choice=="stale":
            m.watch("")
        return ModelResponse(result=[AIMessage(content="",id="answer",tool_calls=[dict(id="call",name="SubmitTrackedAnswer",args=args)])])
    response=asyncio.run(hook.awrap_model_call(req,handler))
    answer=response.result[0]
    assert answer.text=="正式研究答文" and not answer.tool_calls
    for _ in range(2):
        asyncio.run(hook.aafter_agent(dict(messages=[*msgs,answer]),None))
    delivery=m.delivery("answer",hashlib.sha256(answer.text.encode()).hexdigest())
    assert delivery["status"]==dict(revise="submitted",invalid="failed",stale="conflict").get(choice,choice)
    assert m.read(note)["version"]==1 and bool(delivery["pid"])==(choice=="revise")

def test_history_resolves_each_visible_project_archive_once_per_page(monkeypatch):
    from types import SimpleNamespace
    from sec_agent.research_foundation import research_continuity as journal

    events = [
        (tid, 'run', 'read', 'archive', name, 1, '2026-01-01')
        for tid, name in [('a', 'first'), ('denied', 'secret'), ('b', 'second'), ('b', 'first'),
                          ('other', 'outside'), ('a', 'withdrawn')]
    ]
    opened, rights = [], []
    class Book:
        def __init__(self, lib, owner, pid):
            assert (lib, owner, pid) == ('lib', 'me', 'p')

        def reopen_many(self, keys, cutoff):
            opened.append((keys, cutoff))
            return {k: dict(title=k, status='pinned') for k in keys if k != 'withdrawn'}

    async def allow(tid):
        rights.append(tid)
        return tid != 'denied'

    project = dict.fromkeys(['a','b','denied'], 'p')
    project['other'] = 'elsewhere'
    d = SimpleNamespace(lib='lib', owner='me', pid='p', cutoff='2026-02-01',
                        stable=lambda: None, work={'assignments':project})
    monkeypatch.setattr(journal, 'history', lambda *a: events)
    monkeypatch.setattr(journal, 'Archive', Book)
    result = asyncio.run(journal.page(d, allow))
    assert opened == [(['first', 'second', 'withdrawn'], d.cutoff)]
    assert rights == ['a','denied','b']
    assert [r['id'] for r in result['rows']] == ['first', 'second', 'first']
