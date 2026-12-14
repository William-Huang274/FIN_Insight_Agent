"""Only synthetic private projects. No external accounts or model transport."""

import asyncio
from uuid import uuid4

import pytest
from test_project_work import Desk, OWNER, ANSWER
import test_history_scope
from apps.workbench.backend.api.v1.research_desk import selection
from sec_agent.research_foundation import research_desk as core
from sec_agent.research_foundation.project_asset_access import require_task_assets, ProjectAssetUnavailable


workbench = test_history_scope.workbench


@pytest.fixture
def d(tmp_path):
    return Desk(tmp_path)


def post(d, path, code=200, **body):
    r = d.http.post(d.url + "/desk/" + path, json=body)
    assert r.status_code == code, r.text
    return r.json()


def ref(row, kind="item"):
    return dict(kind=kind, id=row["id"], revision=row["revision"])


def params(source=None):
    return dict(
        title="压力假设",
        period="FY27",
        unit="USD",
        parameters=[
            dict(
                key=k,
                value=v,
                period="FY27" if g else "FY26",
                unit="%" if g else "USD",
                source="示例，待复核",
                **(dict(item_id=source["id"], item_revision=source["revision"]) if source else {}),
            )
            for k, v, g in [
                ("ocf", "100", False),
                ("capex", "50", False),
                ("ocf_growth", "5", True),
                ("capex_growth", "20", True),
            ]
        ],
    )


def pick(d, refs):
    meta = d.n.rows[d.chat]["metadata"]
    return asyncio.run(selection(d.service, OWNER, None, meta, refs, d.chat))


def use(d, picked):
    return asyncio.run(core.runtime_context(d.sdk, d.store, d.chat, d.n.rows[d.chat]["metadata"], picked))


def test_suggestions_versions_review_and_revoke(d):
    item = d.select()
    q = post(d, "questions", title="微软云业务毛利率", conditions=["按同一期间复核"])
    board = d.get("/desk")
    assert not board["relations"] and len(board["suggestions"]) == 1
    candidate = board["suggestions"][0]
    assert candidate["item_id"] == item["id"] and candidate["status"] == "suggested"
    ignored = post(d, "relations", **dict(candidate, status="ignored"))
    assert not d.get("/desk")["suggestions"]
    model = post(d, "models", **params(item), question_id=q["id"], question_revision=1)
    updated = dict(candidate, id=ignored["id"], revision=1, status="confirmed", relation="challenge")
    confirmed = post(d, "relations", **updated)
    assert d.get("/desk")["models"][0]["review_hints"]
    post(d, "relations", 409, **updated)
    post(d, "relations", **dict(updated, revision=2, status="removed"))
    assert not d.get("/desk")["suggestions"]
    assert [r["status"] for r in d.get("/desk/history/" + confirmed["id"])["items"]] == [
        "removed",
        "confirmed",
        "ignored",
    ]
    q2 = post(d, "questions", id=q["id"], revision=1, title=q["title"], hypothesis="新的假设")
    assert d.get("/desk")["suggestions"][0]["question_revision"] == 2
    assert not d.get("/desk?as_of=2000-01-01")["models"]
    refs = [ref(item), ref(model, "model"), ref(q2, "question")]
    post(d, "resolve", 404, desk_refs=refs, as_of="2000-01-01")
    picked = pick(d, refs)
    prompt = use(d, picked)
    assert ANSWER in prompt and "HIDDEN" not in prompt and "view=scenarios" in prompt
    assert ANSWER not in str(picked)
    require_task_assets(d.store, d.chat)
    assert d.http.delete(d.url + "/items/" + item["id"] + "?revision=1").status_code == 200
    assert not d.get("/desk")["models"]
    post(d, "resolve", 404, desk_refs=refs)
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)


def test_fixed_decimal_preview_no_implicit_revision(d):
    body = params()
    result = post(d, "preview", **body)["results"]
    assert float(result["coverage"]) == 1.75 and float(result["gap"]) == 45
    assert d.get("/desk")["models"] == []
    v1 = post(d, "models", **body)
    update = dict(body, id=v1["id"], revision=1, reason="调整支出假设")
    update["parameters"][1]["value"] = "0"
    post(d, "models", 409, **update)
    update["parameters"][1]["reason"] = "检查零支出"
    v2 = post(d, "models", **update)
    assert v2["results"]["coverage"] is None
    assert [x["revision"] for x in d.get("/desk/history/" + v1["id"])["items"]] == [2, 1]
    assert "1.7500000000" in use(d, pick(d, [ref(v1, "model")]))
    post(d, "models", 409, **update)
    post(d, "preview", 422, **dict(body, unit="CNY"))
    post(d, "resolve", 422, desk_refs=[ref(v2, "model")] * 9)
    post(d, "resolve", 409, desk_refs=[ref(v2, "model")] * 2)


def test_file_unicode_source_removal_and_scope(d):
    text = "甲📌年度现金流与扩建支出"
    r = d.http.post(
        "/projects/" + d.pid + "/documents", headers={"x-file-name": "source.txt"}, content=text.encode()
    )
    assert r.status_code == 200, r.text
    doc = r.json()["document_id"]
    url = "/desk/document?document_id=" + doc
    window = d.get(url + "&offset=1&limit=2")
    assert window["text"] == text[1:3] and window["next_offset"] == 3
    payload = dict(
        document_id=doc, digest=window["digest"], sha256=window["sha256"], start=1, end=5, title="现金流"
    )
    post(d, "documents", 409, **dict(payload, sha256="a" * 64))
    item = post(d, "documents", **payload)
    assert item["preview"] == text[1:5] and d.get("/desk")["documents"] == [item]
    assert d.http.get("/projects/" + d.other + "/work" + url).status_code == 404
    assert d.http.get(d.url + url + "&as_of=2000-01-01").status_code == 404
    picked = pick(d, [ref(item)])
    assert text[1:5] in use(d, picked)
    assert d.http.delete(d.url + "/desk/documents/" + item["id"] + "?revision=1").status_code == 200
    post(d, "resolve", 404, desk_refs=[ref(item)])
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)


@pytest.mark.parametrize("study,draft", [(False, False), (False, True), (True, False), (True, True)])
def test_new_and_draft_bind_before_dispatch(workbench, d, study, draft):
    client, rows, sdk = workbench
    client.app.state.test_service.attachment_store = d.store
    q = post(d, "questions", title="只在版本中出现的判断")
    refs = [ref(q, "question")]
    body = dict(personal_project_id=d.pid, desk_refs=refs)
    if study:
        body.update(mode="research", question="研究公司过去两个年度的现金流覆盖情况", defer_start=draft)
    elif not draft:
        body.update(message="研究现金流")
    path = "/research-sessions" if study else "/conversations" + ("/drafts" if draft else "")
    for bad in [
        dict(exclude_research_history=True),
        dict(personal_project_id=d.other),
        dict(desk_refs=[dict(refs[0], revision=2)]),
    ]:
        assert client.post(path, json=body | bad).status_code in (404, 409)
    assert not rows and not sdk.runs.create.await_count
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    tid = response.json()["thread_id"]
    if draft:
        assert not sdk.runs.create.await_count
        target = "/research-sessions/" + tid + "/start" if study else "/conversations/" + tid + "/messages"
        r = client.post(target, json={} if study else dict(message="研究现金流"))
        assert r.status_code == 200, r.text
    assert sdk.runs.create.await_count == 1
    args = sdk.runs.create.await_args.kwargs
    selected = args["config"]["configurable"]["finsight_desk"]
    assert selected["refs"] == args["metadata"]["desk_refs"] == refs
    assert q["title"] not in str(args)
    assert q["title"] in asyncio.run(
        core.runtime_context(sdk, d.store, tid, rows[tid]["metadata"], selected)
    )
    if not study:
        assert args["metadata"]["request_message_id"] == args["input"]["messages"][0]["id"]
        assert (
            client.post(
                "/conversations/" + tid + "/messages", json=dict(message="新问题", desk_refs=[])
            ).status_code
            == 200
        )
        assert not sdk.runs.create.await_args.kwargs["config"]["configurable"]["finsight_desk"]


def test_old_label_preserved_recall_opt_out_and_archive(d):
    item = d.select()
    q = post(d, "questions", title="微软云业务毛利率")
    model = post(d, "models", **params(item))
    path = d.url + "/items/" + item["id"]
    assert d.http.put(path, json=dict(revision=1, title="修订名称")).status_code == 200
    assert d.http.get(path + "?revision=1").json()["item"]["title"] == item["title"]
    assert item["title"] in use(d, pick(d, [ref(model, "model")]))
    assert d.http.put(path, json=dict(revision=2, title="限制自动读取", recall=False)).status_code == 200
    assert d.http.get(path + "?revision=1").status_code == 404
    assert d.get("/desk")["unavailable"] and not d.get("/desk")["models"]
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)
    d.index["projects"][0]["archived"] = True
    d.save()
    assert d.get("/desk")["archived"]
    post(d, "questions", 409, title="归档后不可写")
    assert post(d, "resolve", desk_refs=[ref(q, "question")])["items"]


def test_document_revoke_without_removing_selection(d):
    from sec_agent.research_foundation.project_library import ProjectLibrary

    lib = ProjectLibrary(d.store.root.parent / "project-library")
    doc = lib.documents.add(lib.scope(OWNER, d.pid), "filing.txt", "公开示例数据".encode())["document_id"]
    value = d.get("/desk/document?document_id=" + doc)
    row = post(
        d,
        "documents",
        document_id=doc,
        digest=value["digest"],
        sha256=value["sha256"],
        title="示例",
        start=0,
        end=4,
    )
    model = post(d, "models", **params(row))
    use(d, pick(d, [ref(model, "model")]))
    lib.set_access(OWNER, d.pid, "document", doc, True)
    board = d.get("/desk")
    assert not board["models"] and not board["documents"] and board["unavailable"] == 2
    post(d, "resolve", 404, desk_refs=[ref(model, "model")])
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)


def two_turns(d, workbench):
    """Real HTTP routes and stores. Stand in only for native execution and its journal."""
    import json
    from unittest.mock import AsyncMock

    client, rows, sdk = workbench
    service = client.app.state.test_service
    service.attachment_store = d.store
    service.audit_root = d.store.root.parent / "audit"
    item = d.select()
    q = post(d, "questions", title="微软云业务毛利率", conditions=["统一报告期"])
    model = post(d, "models", **params(item), question_id=q["id"], question_revision=1)
    refs = [ref(q, "question"), ref(model, "model"), ref(item)]
    data = dict(
        work=d.get(),
        desk=d.get("/desk"),
        preview=post(d, "preview", **params(item)),
        resolve=post(d, "resolve", desk_refs=refs),
        project_id=d.pid,
    )
    # Both routers use the same native checkpoint double, including project excerpt reads.
    sdk.threads.search = d.n.search
    sdk.threads.get_state = d.n.get_state
    service.owned_thread = d.n.get
    service.state = d.n.get_state
    for study in (False, True):
        key = "research" if study else "chat"
        root = "/research-sessions" if study else "/conversations"
        question = "如何验证这项现金流覆盖假设？"
        initial = dict(mode="research", question=question) if study else dict(message=question)
        result = client.post(root, json=dict(initial, personal_project_id=d.pid, desk_refs=refs))
        assert result.status_code == 200, result.text
        tid = result.json()["thread_id"]
        d.n.rows[tid] = rows[tid]
        d.n.states[tid] = {}
        path = root + "/" + tid
        state = dict(question=question, conversation=[]) if study else dict(messages=[])
        runs = []
        service.all_runs = sdk.runs.list = AsyncMock(return_value=runs)
        for turn in (1, 2):
            if turn == 2:
                payload = dict(message=question, desk_refs=refs[:1])
                if study:
                    payload.update(action="ask")
                r = client.post(path + ("/actions" if study else "/messages"), json=payload)
                assert r.status_code == 200, r.text
            args = sdk.runs.create.await_args.kwargs
            assert args["config"]["configurable"]["finsight_desk"]["refs"] == (
                refs if turn == 1 else refs[:1]
            )
            meta = args["metadata"]
            rid = str(uuid4())
            stamp = f"2026-01-0{turn}T10:00:00Z"
            runs.insert(
                0,
                dict(
                    run_id=rid,
                    thread_id=tid,
                    created_at=stamp,
                    updated_at=stamp,
                    status="success",
                    metadata=meta,
                ),
            )
            directory = service.audit_root / tid / rid
            directory.mkdir(parents=True)
            event = dict(
                kind="stage",
                actor="history",
                event="read",
                status="completed",
                objective="隔离样例，核对一个片段",
                recorded_at=stamp,
            )
            (directory / "model-call-events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf8")
            passage = dict(
                result_state="source_bound_passage", passage="这是隔离测试的原文。", document_id="demo"
            )
            if study:
                if turn == 2:
                    assert "desk_refs" not in args["command"]["resume"]
                    state["conversation"] = [
                        dict(
                            role="user",
                            action="ask",
                            content=question,
                            request_message_id=args["config"]["configurable"][
                                "finsight_request_message_id"
                            ],
                        ),
                        dict(role="assistant", content="第二轮示例"),
                    ]
                state["case_papers"] = [
                    dict(
                        run_id=rid,
                        notebook={
                            "observations": [
                                dict(
                                    kind="evidence",
                                    status="success",
                                    action_attempt_id="example",
                                    content=[passage],
                                )
                            ]
                        },
                    )
                ]
            else:
                call = "call_" + str(turn)
                state["messages"] += [
                    args["input"]["messages"][0],
                    dict(
                        type="ai",
                        content="",
                        tool_calls=[dict(id=call, name="read_company_library", args={"operation": "read"})],
                    ),
                    dict(
                        type="tool",
                        name="read_company_library",
                        tool_call_id=call,
                        status="success",
                        content=json.dumps(dict(operation="read", items=[passage])),
                    ),
                    dict(type="ai", content="示例回答 " + str(turn)),
                ]
            cid = d.n.write(tid, state.copy())
            d.n.states[tid][cid].update(
                next=[], interrupts=[dict(value=dict(kind="dell_report_review"))] if study else []
            )
        for suffix, name in [("", key), ("/evidence", key + "_evidence")]:
            response = client.get(path + suffix)
            assert response.status_code == 200, response.text
            data[name] = response.json()
    return data


def test_two_turns_same_question_exact_ids(d, workbench):
    data = two_turns(d, workbench)
    assert [r["request_turn"] for r in data["research"]["runs"]] == [2, 1]
    ids = [r["request_message_id"] for r in reversed(data["chat"]["runs"])]
    assert len(set(ids)) == 2
    assert [a["request_message_id"] for a in data["chat_evidence"]["actions"]] == ids
    assert len(data["chat"]["events"]) == 2
    assert all(e["display_order"] == 1 for e in data["chat"]["events"])


def test_interrupted_native_review_records_only_committed_message():
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from sec_agent.agent_runtime.report_session import build_report_session_graph
    from apps.workbench.backend.api.v1.research_desk import turns

    def forbidden(_):
        pytest.fail("No model may be dispatched")

    graph = build_report_session_graph(
        writer=forbidden,
        verifier=forbidden,
        artifacts=None,
        initial=dict(report={}, report_review={}, revisions=[]),
    ).compile(checkpointer=InMemorySaver(), interrupt_before=["writer"])
    cfg = {"configurable": {"thread_id": "local-native"}}
    graph.invoke({"open": True}, cfg)
    cfg["configurable"]["finsight_request_message_id"] = "confirmed"
    graph.invoke(Command(resume={"action": "ask", "message": "same question"}), cfg)
    state = graph.get_state(cfg)
    assert state.next == ("writer",)
    assert turns({"values": state.values}) == {"confirmed": 2}
    assert turns({"values": {"conversation": [dict(role="user", content="same question")]}}) == {}


def test_cross_project_and_untrusted_scope(d):
    from fastapi import HTTPException

    item = d.select()
    d.n.rows[d.src]["metadata"]["organization_id"] = "unrelated"
    post(d, "resolve", 404, desk_refs=[ref(item)])
    d.n.rows[d.src]["metadata"].pop("organization_id")
    q = post(d, "questions", title="限定范围")
    selection_before_move = pick(d, [ref(q, "question")])
    assert q["title"] in use(d, selection_before_move)
    d.index["assignments"][d.chat] = d.other
    d.save()
    with pytest.raises(core.work.Unavailable):
        use(d, selection_before_move)
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store, d.chat)
    with pytest.raises(HTTPException):
        pick(d, [ref(q, "question")])
