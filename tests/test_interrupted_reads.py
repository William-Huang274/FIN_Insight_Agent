import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_to_dict
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from apps.workbench.backend.api.v1.conversations import interrupted_reads
from sec_agent.agent_runtime.conversation_agent import build_conversation_agent, GrantedTool
from sec_agent.agent_runtime.conversation_web import public_web_tool
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel


class Fake(FakeMessagesListChatModel):
    def bind_tools(self,*args,**kwargs):
        return self


def test_transport_is_one_failed_observation(tmp_path):
    async def down(**kwargs):
        raise httpx.ConnectError("PRIVATE example")
    grant=public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()),method_digest="a"*64,
                          cache_root=tmp_path,reader=down)
    call=dict(name="read_public_source",args=dict(operation="search",query="public filings"),id="one")
    model=Fake(responses=[AIMessage(content="",tool_calls=[call]),AIMessage(content="qualified answer")])
    g=build_conversation_agent(model=model,grants=[grant],permission_mode="request_standard",checkpointer=None)
    ms=asyncio.run(g.ainvoke(dict(messages=[HumanMessage(content="question")])))["messages"]
    assert ms[-1].text=="qualified answer" and ms[-2].status=="error"
    assert json.loads(ms[-2].text)["code"]=="connect" and "PRIVATE" not in ms[-2].text
    assert not json.loads(ms[-2].text)["citable"]


def test_resume_native_parallel_batch_without_repeating_or_losing_siblings():
    seen=[]
    @tool
    async def read_public_source(n:int)->str:
        """Simulate an old parallel read."""
        seen.append(n)
        if n==0:
            await asyncio.sleep(.1)
            raise RuntimeError("lost")
        return "verified"
    saver=InMemorySaver()
    cfg=dict(configurable=dict(thread_id="isolated"))
    def graph(reply):
        return build_conversation_agent(model=Fake(responses=[reply]),
            grants=[GrantedTool(read_public_source,"read","scope")],permission_mode="request_standard",checkpointer=saver)
    async def run():
        g=graph(AIMessage(content="",tool_calls=[dict(name="read_public_source",id=str(i),args=dict(n=i)) for i in (0,1)]))
        with pytest.raises(RuntimeError,match="lost"):
            await g.ainvoke(dict(messages=[HumanMessage(content="question")]),cfg)
        s=await g.aget_state(cfg)
        state=dict(next=s.next,tasks=[dict(error=bool(t.error),interrupts=t.interrupts) for t in s.tasks],
                   values=dict(messages=[m["data"] for m in messages_to_dict(s.values["messages"])]))
        batch=interrupted_reads(state)
        assert len(batch)==2
        assert interrupted_reads(dict(state,tasks=[dict(error=True,interrupts=[1])]))==[]
        g=graph(AIMessage(content="finished"))
        out=await g.ainvoke(dict(messages=[*batch,dict(role="user",content="/resume")]),cfg)
        results=[m for m in out["messages"] if isinstance(m,ToolMessage)]
        assert sorted(seen)==[0,1] and len(results)==2
        assert {m.tool_call_id:m.status for m in results}=={"0":"error","1":"success"}
        assert results[0].text=="verified" and out["messages"][-1].text=="finished"
        state["values"]["messages"][-1]["tool_call_id"]="other"
        with pytest.raises(HTTPException):
            interrupted_reads(state)
        state["values"]["messages"][-2]["tool_calls"][0]["name"]="external_write"
        assert not interrupted_reads(state)
    asyncio.run(run())


def test_parallel_history_resume_marks_missing_reads_without_replaying_writes():
    names = ["read_project_history", "read_project_history", "SearchWorkingNotes", "browse_context"]
    calls = [dict(name=name, id=str(i)) for i, name in enumerate(names)]
    reply = dict(type="tool", id="saved", name=names[2], tool_call_id="2", content="kept")
    state = dict(next=["tools"] * 4, tasks=[dict(error=True)], values=dict(messages=[
        dict(type="ai", tool_calls=calls), reply]))
    result = interrupted_reads(state)
    assert result[0] == reply
    assert {r["tool_call_id"] for r in result[1:]} == {"0", "1", "3"}
    assert all(r["status"] == "error" for r in result[1:])
    assert interrupted_reads(dict(state, next=["tools", "model"])) == []
    calls[-1]["name"] = "WriteWorkingNote"
    assert interrupted_reads(state) == []
