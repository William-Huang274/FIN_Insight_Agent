import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.fernet import Fernet
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sec_agent.agent_runtime import conversation_progress as progress
from sec_agent.agent_runtime.conversation_agent import build_conversation_agent, ConversationDeliveryMiddleware
from sec_agent.agent_runtime.conversation_steering import RunDirections
from sec_agent.agent_runtime.personal_research_keys import ResearchKeys


@pytest.fixture
def keys(tmp_path):
    master = tmp_path / "master"
    master.write_bytes(Fernet.generate_key())
    return ResearchKeys(tmp_path, master)


def test_first_reader_can_arrive_before_schema_commit(keys):
    store = RunDirections(keys, "owner", "thread")
    with store.connect(write=True):
        assert store.read() == []


def test_idempotence_scope_and_late_arrival(keys):
    d = RunDirections(keys, "owner", "thread")
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: d.submit("r", "one", "private direction"), range(8)))
    assert len(d.read()) == 1 and rows[0] == rows[-1]
    assert b"private direction" not in d.path.read_bytes()
    assert not RunDirections(keys, "other", "thread").read()
    assert not RunDirections(keys, "owner", "next").read()
    assert not d.read("next")
    with pytest.raises(ValueError):
        d.submit("r", "one", "changed")
    d.submit("r", "two", "late")
    d.acknowledge("r", ["one"])
    assert [bool(v["received_at"]) for v in d.read()] == [True, False]
    for i in range(3):
        d.submit("r", str(i), "further")
    with pytest.raises(ValueError, match="direction_limit"):
        d.submit("r", "extra", "over")


@pytest.mark.parametrize("fail", [False, True])
def test_mid_run_direction_reaches_only_next_request(keys, fail):
    d = RunDirections(keys, "owner", "thread")
    seen = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, *args, **kwargs):
            return self

        async def _agenerate(self, messages, **kwargs):
            seen.append(messages)
            if len(seen) == 1:
                d.submit("r", "first", "改看最大误差")
            elif fail:
                raise RuntimeError("lost")
            else:
                d.submit("r", "second", "最终回复在途")
            return await super()._agenerate(messages, **kwargs)

    delivery = ConversationDeliveryMiddleware(32, 64, answer_view=True)
    delivery.directions, delivery.direction_run = d, "r"
    call = dict(name=progress.SAVE, args=dict(findings="需要复算", evidence="表 A", remaining="对比"), id="s")
    graph = build_conversation_agent(
        model=Model(responses=[AIMessage(content="", tool_calls=[call]), AIMessage(content="结论")]),
        grants=[progress.grant()], permission_mode="request_standard", middleware=[delivery],
        checkpointer=InMemorySaver(), model_calls=32, tool_calls=64)
    task = graph.ainvoke(dict(messages=[HumanMessage(content="研究")]), dict(configurable=dict(thread_id="thread")))
    if fail:
        with pytest.raises(RuntimeError, match="lost"):
            asyncio.run(task)
    else:
        result = asyncio.run(task)
        assert len([m for m in result["messages"] if isinstance(m, HumanMessage)]) == 1
        assert not d.read()[1]["received_at"]
    assert len(seen) == 2
    assert seen[0][-1].content == "研究"
    assert isinstance(seen[1][-2], ToolMessage)
    assert isinstance(seen[1][-1], HumanMessage) and "改看最大误差" in seen[1][-1].content
    assert bool(d.read()[0]["received_at"]) != fail


def test_http_direction_boundary(keys, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from apps.workbench.backend.api.v1 import conversations as api
    from apps.workbench.backend.application import reader_evidence

    monkeypatch.setattr(ResearchKeys, "configured", lambda: keys)
    tid, rid = str(uuid4()), str(uuid4())
    meta = dict(surface=api.SURFACE, graph=api.GRAPH, owner_id="local-pilot")
    running = dict(run_id=rid, status="running")

    async def get(thread):
        return dict(thread_id=thread, metadata=meta)

    async def recent(thread, limit):
        return [running]

    async def authorize(*args):
        assert args[1]["thread_id"] == tid

    monkeypatch.setattr(reader_evidence, "authorize", authorize)
    app = FastAPI()
    obj = SimpleNamespace
    app.include_router(api.build_conversations_router(obj(sdk=obj(threads=obj(get=get), runs=obj(list=recent)))))
    path = f"/conversations/{tid}/runs/{rid}/directions"
    with TestClient(app) as client:
        body = dict(id=str(uuid4()), text="不要合并版本")
        assert client.post(path, json=body).status_code == 403
        client.headers["X-Workbench-Request"] = "1"
        assert client.post(path, json=dict(body, permission="full_access")).status_code == 422
        saved = client.post(path, json=body)
        assert saved.status_code == 200
        assert client.get(path).json() == [saved.json()]
        assert client.post(path.replace(rid, str(uuid4())), json=body).status_code == 409
        running["status"] = "success"
        assert client.post(path, json=body).status_code == 409
        meta["owner_id"] = "unrelated"
        assert client.get(path).status_code == 404
        assert client.post(path, json=body).status_code == 404
