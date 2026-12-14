"""Compare incremental reads with authoritative projections. No model transport."""

import asyncio
from collections import Counter
import sqlite3
from uuid import uuid4

import pytest
from fastapi import HTTPException

from apps.workbench.backend.application import workspace_index as ix
from test_project_work import Desk, OWNER, QUESTION, ANSWER


def configure(tmp_path, monkeypatch, native):
    root = tmp_path / "workspace-index"
    root.mkdir()
    (root / "enabled").touch()
    monkeypatch.setenv("FINSIGHT_LOCAL_STATE_ROOT", str(tmp_path))
    monkeypatch.delenv("FINSIGHT_DISABLE_WORKSPACE_INDEX", raising=False)
    seen = Counter()
    old = native.get_state

    async def read(tid, checkpoint=None):
        seen[tid] += 1
        return await old(tid, checkpoint)

    def heads(owner, pairs):
        assert owner == OWNER
        result = {}
        for tid, cp in pairs:
            states = native.states[tid]
            if not cp or cp in states:
                result[tid, cp] = (str(cp or next(reversed(states), None)), "version")
        return result

    monkeypatch.setattr(native, "get_state", read)
    monkeypatch.setattr(ix, "versions", heads)
    return seen


def test_fixed_selection_rebuild_revoke_and_move(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    seen = configure(tmp_path, monkeypatch, d.n)
    d.select()
    first = d.get("?view=items&mark=tracking&tag=微软")
    assert first["total"] == first["counts"]["tracking"] == 1
    assert first["items"][0]["preview"] == ANSWER
    seen.clear()
    ix._memory.clear()
    assert d.get("?view=nodes")["items"] == first["items"]
    assert not seen
    with sqlite3.connect(ix.directory() / "reader.sqlite") as db:
        db.execute("UPDATE projection SET body=x'00'")
    ix._memory.clear()
    assert d.get("?view=items")["items"] == first["items"]
    assert seen[d.src] == 1
    d.n.rows[d.src]["metadata"]["owner_id"] = "other"
    assert not d.get("?view=items")["items"]
    d.n.rows[d.src]["metadata"]["owner_id"] = OWNER
    d.index["assignments"][d.src] = d.other
    d.save()
    assert not d.get("?view=items")["items"]
    d.index["assignments"][d.src] = d.pid
    d.save()
    d.n.states[d.src].clear()
    assert not d.get("?view=items")["items"]


def test_initial_combined_directory_matches_both_projections_and_rechecks(tmp_path, monkeypatch):
    from apps.workbench.backend.api.v1 import project_work as api

    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    d.select()
    d.n.rows[d.src]["updated_at"] = "2020-01-01T00:00:00Z"
    first = d.get("?view=records&limit=1")
    nodes = d.get("?view=nodes")
    assert d.src != first["records"][0]["thread_id"]
    assert nodes["items"][0]["preview"] == ANSWER
    path = "?view=records&limit=1&include_nodes=true"
    previous = api.DirectoryReads.batch
    passes = []

    async def count(self, tids, *, final=False):
        passes.append((final, set(tids)))
        return await previous(self, tids, final=final)

    monkeypatch.setattr(api.DirectoryReads, "batch", count)
    result = d.get(path)
    assert result == dict(first, nodes=nodes)
    assert passes == [(False, set(d.n.rows)), (True, set(d.n.rows))]
    assert "HIDDEN_" not in str(result)
    assert d.http.get(d.url + path + "&offset=1").status_code == 422
    assert d.http.get(d.url + path + "&shelf=archived").status_code == 422
    assert d.http.get(d.url + "?view=items&include_nodes=true").status_code == 422
    d.n.rows[d.src]["metadata"]["owner_id"] = "other"
    result = d.get(path)
    assert not result["nodes"]["items"]
    assert not any(e["id"] != "goal" for e in result["nodes"]["events"])
    d.n.rows[d.src]["metadata"]["owner_id"] = OWNER
    d.index["assignments"][d.src] = d.other
    d.save()
    assert not d.get(path)["nodes"]["items"]


def test_initial_combined_directory_rejects_a_change_during_the_read(tmp_path, monkeypatch):
    from apps.workbench.backend.api.v1 import project_work as api

    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    d.select()
    previous = api.DirectoryReads.recheck

    async def change(self):
        d.n.rows[d.src]["metadata"] = dict(d.n.rows[d.src]["metadata"], owner_id="other")
        await previous(self)

    monkeypatch.setattr(api.DirectoryReads, "recheck", change)
    response = d.http.get(d.url + "?view=records&include_nodes=true")
    assert response.status_code in (403, 404, 409)
    assert ANSWER not in response.text


@pytest.mark.parametrize("size", [10, 100, 1000])
def test_navigation_bounded_reads_and_changed_head(tmp_path, monkeypatch, size):
    d = Desk(tmp_path)
    for _ in range(size - len(d.index["assignments"])):
        d.index["assignments"][d.n.add(dict(messages=[]))] = d.pid
    d.save()
    seen = configure(tmp_path, monkeypatch, d.n)
    first = d.get("?view=records&limit=8")
    assert (
        first["total"] == size and first["next_offset"] == 8 and sum(seen.values()) == 8
    )
    assert all("turns" not in x for x in first["records"])
    assert d.get("?view=records&limit=8") == first and sum(seen.values()) == 8
    next_page = d.get("?view=records&limit=8&offset=8&snapshot=" + first["snapshot"])
    assert not {x["thread_id"] for x in first["records"]}.intersection(
        x["thread_id"] for x in next_page["records"]
    )
    d.n.write(d.src, dict(messages=[dict(type="human", content="换题")]))
    assert (
        d.http.get(
            d.url + "?view=records&offset=8&snapshot=" + first["snapshot"]
        ).status_code
        == 409
    )
    assert (
        d.get("?view=thread&thread_id=" + d.src)["records"][0]["turns"][0]["question"]
        == "换题"
    )
    if size == 10:
        assert d.get("?view=records&query=换题")["total"] == 1
        assert d.get("?view=records&query=个人研究")["total"] == 1


def test_version_race_concurrency_and_unavailable(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    calls = []
    row = d.n.rows[d.src]
    cid = next(iter(d.n.states[d.src]))

    async def load():
        calls.append(1)
        await asyncio.sleep(0.01)
        return dict(checkpoint_id=cid)

    async def run():
        a, b = ix.Index(OWNER), ix.Index(OWNER)
        await asyncio.gather(*(i.read(row, None, "chat", load) for i in (a, b)))
        assert len(calls) == 1
        d.n.write(d.src, dict(messages=[]))
        with pytest.raises(HTTPException) as err:
            await a.finish()
        assert err.value.status_code == 409
        monkeypatch.setattr(ix, "versions", lambda *_: 1 / 0)
        await ix.Index(OWNER).read(row, None, "chat", load)
        assert len(calls) == 2

    asyncio.run(run())


def test_exact_turn_unbound_and_empty_delta():
    messages = [
        dict(role="user", id="a", content=QUESTION),
        dict(role="assistant", content=ANSWER),
        dict(role="user", id="b", content=QUESTION),
    ]
    runs = [
        dict(run_id="new", request_message_id="b", status="error"),
        dict(run_id="old", request_message_id="a"),
        dict(run_id="unknown"),
    ]
    events = [dict(run_id=r["run_id"], i=i) for r in runs for i in range(1001)]
    detail = dict(
        thread_id="t", messages=messages, runs=runs, events=events, approvals=[]
    )
    first = ix.conversation(detail, "latest", None, None)
    token = first["snapshot"]
    assert first["deferred_runs"] == ["unknown"] and first["messages"][1]["deferred"]
    assert first["messages"][1]["content"] == "" and len(first["events"]) == 1001
    assert ix.conversation(detail, "turn", 1, token)["messages"][1]["content"] == ANSWER
    assert (
        ix.conversation(detail, "run", None, token, rid="unknown")["events"]
        == events[-1001:]
    )
    assert ix.conversation(detail, "latest", None, token)["view"] == "unchanged"
    detail["approvals"].append("changed")
    with pytest.raises(HTTPException):
        ix.conversation(detail, "turn", 1, token)
    messages[-1]["id"] = "a"
    assert "old" in ix.conversation(detail, "latest", None, None)["deferred_runs"]


def test_audit_revision_and_recovery(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    tid = d.src
    ids = [str(uuid4()) for _ in range(2)]
    runs = [dict(run_id=k, status="success") for k in ids]
    calls = Counter()

    def read(run):
        calls[run["run_id"]] += 1
        return [], [run]

    def load():
        return ix.activity(ix.Index(OWNER), tmp_path, tid, [], runs, None, read)

    first = load()
    assert load() == first and calls[ids[1]] == 1
    folder = tmp_path / tid / ids[1]
    folder.mkdir(parents=True)
    (folder / "public-output-recovery.json").write_text("{}")
    assert load() != first and calls[ids[1]] == 2


def test_cached_document_must_follow_writer_token_and_grant(tmp_path, monkeypatch):
    from sec_agent.research_foundation.project_library import ProjectLibrary
    from sec_agent.research_foundation import research_desk as desk

    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    lib = ProjectLibrary(tmp_path / "project-library")
    doc = lib.documents.add(
        lib.scope(OWNER, d.pid), "source.txt", "固定原文示例".encode()
    )["document_id"]
    v = d.get("/desk/document?document_id=" + doc)
    result = d.http.post(
        d.url + "/desk/documents",
        json=dict(
            document_id=doc,
            digest=v["digest"],
            sha256=v["sha256"],
            start=0,
            end=3,
            title="示例",
        ),
    )
    assert result.status_code in (200, 201)
    first = d.get("/desk?view=models")
    assert first["documents"][0]["preview"] == "固定原"
    with monkeypatch.context() as local:
        local.setattr(
            desk, "excerpt", lambda *_: pytest.fail("expected indexed excerpt")
        )
        assert d.get("/desk?view=models") == first
    lib.set_access(OWNER, d.pid, "document", doc, True)
    assert not d.get("/desk?view=models")["documents"]
    lib.set_access(OWNER, d.pid, "document", doc, False)
    with lib.documents.connect() as db:
        db.execute(
            "UPDATE attachments SET pages=? WHERE id=?", ('[{"text":"修改后"}]', doc)
        )
    assert not d.get("/desk?view=models")["documents"]


def test_answer_chunk_loss_recovers_same_version(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    calls = []

    async def load():
        calls.append(1)
        return dict(
            thread_id=d.src,
            checkpoint_id=next(iter(d.n.states[d.src])),
            events=[],
            runs=[],
            messages=[
                dict(role="user", content="原问"),
                dict(role="assistant", content="旧答"),
                dict(role="user", content="追问"),
            ],
        )

    async def run():
        row = d.n.rows[d.src]
        a = await ix.Index(OWNER).chat(row, load, None)
        key = ix.namespace(OWNER, d.src) + ix.digest(
            ["answer-v1", OWNER, d.src, "旧答"]
        )
        first = ix.conversation(a, "latest", None, None)
        assert "_hash" not in str(first) and "旧答" not in str(first)
        with sqlite3.connect(ix.directory() / "reader.sqlite") as db:
            db.execute("DELETE FROM projection WHERE k=?", (key,))
        ix._memory.clear()
        for _ in range(2):
            b = await ix.Index(OWNER).chat(row, load, 1)
            assert (
                ix.conversation(b, "turn", 1, first["snapshot"])["messages"][1][
                    "content"
                ]
                == "旧答"
            )
        assert len(calls) == 2

    asyncio.run(run())


def test_more_than_one_hundred_runs():
    class Runs:
        async def list(self, tid, limit, offset, select):
            assert "kwargs" not in select
            return [
                dict(run_id=str(i)) for i in range(offset, min(offset + limit, 205))
            ]

    assert len(asyncio.run(ix.run_headers(Runs(), "t"))) == 205

def test_directory_batches_only_requested_owner_scoped_rows_and_falls_back(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    seen = configure(tmp_path, monkeypatch, d.n)
    for _ in range(10):
        d.index["assignments"][d.n.add(dict(messages=[]))] = d.pid
    d.save()
    url = "?view=records&limit=5"
    expected = d.get(url)
    assert len(expected["records"]) == 5
    ix._memory.clear()
    seen.clear()
    original, calls = ix.disk, []

    def single(*args):
        calls.append(args[1])
        return original(*args)

    monkeypatch.setattr(ix, "disk", single)
    assert d.get(url) == expected
    assert not calls and not seen
    requested = set(t["thread_id"] for t in expected["records"])
    prefixes = {ix.namespace(OWNER,t) for t in requested}
    assert len(ix._memory) == 5
    assert all(key.startswith(tuple(prefixes)) for _,key in ix._memory)
    ix._memory.clear()
    with sqlite3.connect(ix.directory() / "reader.sqlite") as db:
        db.execute("UPDATE projection SET checksum='wrong' WHERE k=(SELECT k FROM projection LIMIT 1)")
    assert d.get(url) == expected
    assert sum(seen.values()) == 1
    revoked = next(iter(requested))
    d.n.rows[revoked]["metadata"]["owner_id"] = "someone else"
    assert revoked not in {r["thread_id"] for r in d.get(url)["records"]}


def test_pinned_document_history_checks_scope_per_pass_and_blocks_late_revocation(tmp_path, monkeypatch):
    from sec_agent.research_foundation.project_library import ProjectLibrary
    from sec_agent.research_foundation import research_desk as desk
    from test_project_asset_tools import tools, call, Read
    from test_research_desk import post, ref

    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    lib = ProjectLibrary(tmp_path / "project-library")
    doc = lib.documents.add(lib.scope(OWNER, d.pid), "memo.txt", "原文甲段，原文乙段".encode())["document_id"]
    info = d.get("/desk/document?document_id=" + doc)
    refs = [ref(post(d, "documents", document_id=doc, digest=info["digest"], sha256=info["sha256"],
                     start=start, end=start + 4, title=title)) for start, title in [(0, "原文甲"), (5, "原文乙")]]
    call(tools(d)["read_project_asset"], Read(refs=refs))
    route = "/desk/continuity?view=uses"
    expected = d.get(route)
    assert {r["title"] for r in expected["rows"]} == {"原文甲", "原文乙"}
    passes = []
    versions = ix.Documents.versions

    def check(instance):
        passes.append(instance.desk.owner)
        return versions(instance)

    monkeypatch.setattr(ix.Documents, "versions", check)
    monkeypatch.setattr(desk, "excerpt", lambda *_: pytest.fail("expected indexed excerpt"))
    assert d.get(route) == expected
    assert passes == [OWNER, OWNER]
    recheck = ix.Documents.recheck

    def revoke(instance):
        lib.set_access(OWNER, d.pid, "document", doc, True)
        return recheck(instance)

    with monkeypatch.context() as local:
        local.setattr(ix.Documents, "recheck", revoke)
        conflict = d.http.get(d.url + route)
        assert conflict.status_code == 409 and "原文甲" not in conflict.text
    assert d.get(route)["rows"] == []


def test_old_chat_directory_cannot_mask_a_new_budget_comparison(tmp_path, monkeypatch):
    d = Desk(tmp_path)
    configure(tmp_path, monkeypatch, d.n)
    calls = []
    row = dict(d.n.rows[d.src], judgment_project=d.pid)
    original = dict(thread_id=d.src, checkpoint_id=next(iter(d.n.states[d.src])), events=[], runs=[],
                    messages=[dict(role="user", content="基准有变吗？"),
                              dict(role="assistant", content="旧稿", judgments=[dict(kind="model")])])

    async def old():
        return original

    async def latest():
        calls.append(1)
        return dict(original, messages=[original["messages"][0],
                    dict(original["messages"][1], judgments=[dict(kind="model", cash={"change": "10.75"})])])

    async def run():
        cache = ix.Index(OWNER)
        await cache.prime([(d.src, None)])
        await cache.read(row, None, ("chat-directory-v3", d.pid), old)
        for _ in range(2):
            result = await ix.Index(OWNER).chat(row, latest, None)
            message = result["messages"][-1]
            assert message["content"] == "旧稿" and message["judgments"][0]["cash"]["change"] == "10.75"
        assert len(calls) == 1

    asyncio.run(run())
