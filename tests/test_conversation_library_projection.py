"""Native chat should retain original evidence and protect the saved journal."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableLambda

from sec_agent.agent_runtime.conversation_runtime import library_message_view
from sec_agent.agent_runtime.model_context import RequestSummaryMiddleware


def receipt(operation="catalog", *, name="read_company_library", key="read", status="success"):
    body = dict(operation=operation, items=[dict(document_id="original", preview="long preview " * 300,
        metadata={"period_end": "2025-06-30", "accession": "v1", "opaque": "archive"})], next_offset=5)
    return ToolMessage(name=name, status=status, id="r-" + key, tool_call_id=key,
                       content=json.dumps(body), artifact=deepcopy(body))


def test_directory_compaction_is_reversible_at_original_call_id():
    message = receipt()
    original = message.model_dump()
    view = library_message_view(message)
    body = json.loads(view.content)
    assert len(view.content) < len(message.content) and body["next_offset"] == 5
    assert body["items"][0]["metadata"] == {"period_end": "2025-06-30", "accession": "v1"}
    assert (view.id, view.tool_call_id, view.artifact) == (message.id, message.tool_call_id, message.artifact)
    assert message.model_dump() == original and library_message_view(view) is view
    for other in [receipt("read"), receipt("search"), receipt("data"), receipt(status="error"),
                  receipt(name="different_tool"), message.model_copy(update={"content": "not JSON"}),
                  HumanMessage(content=message.content)]:
        assert library_message_view(other) is other


def test_library_default_precedes_company_validation_and_explicit_local_still_works(tmp_path, monkeypatch):
    from sec_agent.agent_runtime.conversation_tools import conversation_tools
    from sec_agent.research_foundation import research_library, public_library, source_document_navigation
    from pydantic import ValidationError

    seen = []
    def result(space):
        seen.append(space)
        return SimpleNamespace(model_dump=lambda **kw: {"space": space})
    monkeypatch.setattr(research_library, "open_library", lambda path: SimpleNamespace(
        navigate=lambda req, cutoff: result(req.source_space)))
    monkeypatch.setattr(public_library, "library_path", lambda root: tmp_path / "existing")
    (tmp_path / "existing").touch()
    monkeypatch.setattr(public_library, "library_nodes", lambda root, cutoff: ([], "snapshot"))
    monkeypatch.setattr(source_document_navigation, "navigate_source_nodes",
                        lambda rows, req, snapshot: result(req.source_space))
    monkeypatch.setattr("sec_agent.research_foundation.project_financial_facts.task_financial_snapshot",
                        lambda *a, **kw: None)
    def tool(path):
        return next(g.tool for g in conversation_tools(thread_id="example", research_library=path,
                    attachment_store=SimpleNamespace(root=tmp_path, list=lambda _: [])) if g.tool.name == "read_company_library")

    current = tool(tmp_path / "release")
    def invoke(target, **selection):
        return target.invoke(dict(request=selection, as_of="2026-09-22"))
    invoke(current, operation="company", entity_id="COMPANY::example", company_section="sources", limit=20)
    invoke(current, operation="catalog", source_space="local")
    invoke(tool(None), operation="catalog")
    with pytest.raises(ValidationError):
        invoke(current, operation="catalog", source_space="organization")
    assert seen == ["library", "local", "local"]


def test_only_final_chat_request_or_exhausted_tool_quota_closes_tools():
    from langchain.agents.middleware import ModelRequest
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware
    gate = ConversationDeliveryMiddleware(8, 12)
    for models, tools, closed in [(0, 0, False), (6, 11, False), (7, 3, True), (3, 12, True)]:
        req = ModelRequest(model=FakeListChatModel(responses=[]), messages=[HumanMessage(content="original")],
                           tools=[dict(name="read")], state={"run_model_call_count": models,
                           "run_tool_call_count": {"__all__": tools}})
        view = gate.request_for_delivery(req)
        assert bool(view.tools) != closed and view.messages == req.messages and req.tools


def test_final_provider_request_disables_tools_and_never_accepts_protocol_as_prose():
    from langchain.agents.middleware import ModelRequest, ModelResponse
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware
    gate = ConversationDeliveryMiddleware(8, 12, provider_tool_choice=True)
    req = ModelRequest(model=FakeListChatModel(responses=[]), messages=[HumanMessage(content="q")],
                       tools=[dict(name="read")], state={"run_model_call_count": 7})
    final = gate.request_for_delivery(req)
    assert final.tool_choice == "none" and final.tools == req.tools
    valid = ModelResponse(result=[AIMessage(content="The second filing is still missing.")])
    assert gate.checked(final, valid) is valid
    for invalid in (AIMessage(content="\n<｜｜DSML｜｜ calls>"),
                    AIMessage(content="", tool_calls=[dict(id="unexpected", name="read", args={})])):
        received = []
        async def paid(view):
            received.append(view.tool_choice)
            return ModelResponse(result=[invalid])
        with pytest.raises(ValueError, match="invalid_tool_delivery"):
            asyncio.run(gate.awrap_model_call(req, paid))
        assert received == ["none"]


def test_old_summary_resumes_without_editing_the_original_journal():
    policy = RequestSummaryMiddleware(model=FakeListChatModel(responses=[]), audited_model=None,
        trigger_tokens=32000, keep_tokens=12000, per_user_turn=True, context_policy="continuous_surface")
    policy.message_view = library_message_view
    messages = [HumanMessage(content="question", id="q"), AIMessage(content="old", id="prefix"),
                AIMessage(content="", id="call", tool_calls=[dict(id="read", name="read_company_library", args={})]),
                receipt()]
    state = dict(messages=messages, request_summary=dict(prefix_end=2, first_original_id="q",
        last_original_id="prefix", message=HumanMessage(content="existing summary").model_dump(mode="json"),
        count=1, last_summary_user_id="q"))
    saved = deepcopy(state)
    async def capture(value):
        return value["messages"]
    req = SimpleNamespace(state=state, override=lambda **kw: kw)
    new = asyncio.run(policy.awrap_model_call(req, capture))
    assert [m.content for m in new[:2]] == ["question", "existing summary"]
    assert json.loads(new[-1].content)["model_projection"]
    assert asyncio.run(policy.abefore_model(state, None)) is None and state == saved


def test_pressure_compaction_uses_compact_menus_but_authenticates_originals():
    calls = []
    async def summarize(value, config):
        # Only message content reaches the provider. The persisted artifact
        # must still contain the original preview for local rereads.
        calls.append(str([m.content for m in value]))
        return AIMessage(content="Keep the two annual periods separate.")
    policy = RequestSummaryMiddleware(model=FakeListChatModel(responses=[]), audited_model=RunnableLambda(summarize),
        trigger_tokens=1600, keep_tokens=360, per_user_turn=True, context_policy="continuous_surface")
    policy.message_view = library_message_view
    messages = [HumanMessage(content="question", id="q")]
    for n in range(7):
        key = str(n)
        messages.extend([AIMessage(content="comparison " * 220, id="c"+key,
            tool_calls=[dict(id=key, name="read_company_library", args={})]), receipt(key=key)])
    state = dict(messages=messages)
    original = deepcopy(state)
    update = asyncio.run(policy.abefore_model(state, None))
    assert state == original and update["request_summary"]["prefix_sha256"]
    assert len(calls) == 1 and "long preview" not in calls[0] and "Compact directory" in calls[0]
    resumed = {**state, **update}
    assert asyncio.run(policy.abefore_model(resumed, None)) is None
    assert policy.projected_messages(resumed)[0].id == "q"
    resumed["messages"][2].content = "changed interior"
    with pytest.raises(ValueError, match="history_changed"):
        policy.projected_messages(resumed)


def _long_pair(key, *, size=8000):
    row = dict(document_id="filing", passage_id=key, publication_date="2026-10-29",
               source_url="https://example.org/filing", passage="原文" * size, content_sha256="digest")
    body = dict(operation="read", read_only=True, source_snapshot_sha256="snapshot", items=[row])
    return [AIMessage(content="", tool_calls=[dict(name="read_public_source", args={}, id=key)]),
            ToolMessage(name="read_public_source", id="result-" + key, tool_call_id=key,
                        content=json.dumps(body, ensure_ascii=False), artifact=deepcopy(body))]


def test_pressure_keeps_new_parallel_results_and_verbatim_originals():
    from sec_agent.agent_runtime.conversation_delivery import fit_chat_receipts
    import jsonpointer
    old, recent = _long_pair("old"), _long_pair("new")
    current = HumanMessage(content="改判要看什么？")
    messages = [HumanMessage(content="第一问"), *old, current, *recent]
    original = deepcopy(messages)
    measure = lambda ms: sum(len(m.content) for m in ms)
    size = measure(messages)
    view, reduced, indexed = fit_chat_receipts(messages, messages, measure=measure,
                                              limit=size-5000, initial=size)
    assert indexed == 1 and reduced <= size-5000 and messages == original
    assert view[-3:] == messages[-3:] and view[1] is old[0]
    index = json.loads(view[2].content)
    assert index["full_receipt"]["arguments"] == {"tool_call_id": "old"}
    entry = index["items"][0]
    row = jsonpointer.resolve_pointer(json.loads(old[1].content), entry["json_pointer"])
    assert row["passage"].startswith(entry["starts_with"]) and row["passage_id"] == entry["passage_id"]
    for records in ([], [*messages, old[1]], messages[3:]):
        assert fit_chat_receipts(messages, records, measure=measure, limit=size-5000,
                                 initial=size) == (messages, size, 0)
    # This turn alone is too large. Never truncate it to force admission.
    assert fit_chat_receipts(messages, messages, measure=measure, limit=50, initial=size) == (messages, size, 0)


def test_pressure_can_remove_menus_without_retiring_a_passage_or_its_version():
    from sec_agent.agent_runtime.conversation_delivery import fit_chat_receipts
    pair = _long_pair("current", size=30)
    body = json.loads(pair[1].content)
    body["items"][0]["context_readbacks"] = ["large menu" * 1000]
    pair[1].content = json.dumps(body, ensure_ascii=False)
    messages = [HumanMessage(content="one"), *pair, *_long_pair("last", size=5)]
    measure = lambda ms: sum(len(m.content) for m in ms)
    view, size, indexed = fit_chat_receipts(messages, messages, measure=measure, limit=3000, initial=measure(messages))
    assert size < 3000 and indexed == 0 and view[-1] is messages[-1]
    row = json.loads(view[2].content)["items"][0]
    assert row == {k: v for k, v in body["items"][0].items() if k != "context_readbacks"}


def test_chat_audit_admits_only_measured_view_with_a_reader(monkeypatch):
    from langchain.agents.middleware.types import ModelRequest
    from langchain_core.messages import SystemMessage
    from sec_agent.agent_runtime.case_review_agent import CaseModelAudit
    from sec_agent.agent_runtime.openai_research import ResearchResponses

    model = ResearchResponses(model_name="gpt-6.2-sol", api_key="offline", effort="high", max_tokens=512,
                              timeout=1, editing={"policy": "continuous_surface"})
    messages = [HumanMessage(content="one"), *_long_pair("old"), HumanMessage(content="two"),
                *_long_pair("new", size=20)]
    tool = dict(type="function", function=dict(name="read_saved_result", parameters={"type": "object"}))
    events, sent = [], []
    audit = CaseModelAudit(actor="conversation", profile=SimpleNamespace(model=model.model_name),
        basis=SimpleNamespace(max_input_characters=4500), public_sink=events.append, private_sink=lambda _: None)
    audit.working_note_context = lambda: ""

    async def capture(req, handler, serialized, size, basis, call_id, **kwargs):
        actual = model._get_request_payload([req.system_message, *req.messages], tools=req.tools)
        assert size == len(json.dumps(actual, ensure_ascii=False)) <= 4500
        assert serialized[3]["content"] == req.messages[2].content
        assert req.state["messages"][2].content == messages[2].content
        sent.append(req)

    monkeypatch.setattr(audit, "_execute_model_call", capture)
    request = ModelRequest(model=model, system_message=SystemMessage(content="system"),
        messages=messages, state={"messages": messages}, tools=[tool], runtime=None)
    asyncio.run(audit.awrap_model_call(request, None))
    assert len(sent) == 1 and events[-1]["indexed_receipts"] == 1
    for bad in [request.override(tools=[]), request.override(tool_choice="none")]:
        with pytest.raises(ValueError, match="input_ceiling"):
            asyncio.run(audit.awrap_model_call(bad, None))
    assert len(sent) == 1 and events[-1]["provider_call_attempted"] is False


def test_same_question_can_revisit_an_already_seen_read_but_not_a_new_parallel_batch():
    from sec_agent.agent_runtime.conversation_delivery import fit_chat_receipts
    import jsonpointer
    first, second, last = (_long_pair(key) for key in ("seen", "next", "parallel"))
    newest=second[0].model_copy(update={"tool_calls":second[0].tool_calls + last[0].tool_calls})
    messages=[HumanMessage(content="one question"), *first, newest, second[1], last[1]]
    saved=deepcopy(messages)
    measure=lambda ms:sum(len(m.content) for m in ms)
    size=measure(messages)
    view, after, count=fit_chat_receipts(messages,messages,measure=measure,limit=size-4000,initial=size)
    assert count==1 and after==measure(view) and after<=size-4000
    assert messages==saved and view[3:]==messages[3:] and view[:2]==messages[:2]
    index=json.loads(view[2].content)
    assert index["full_receipt"]["arguments"]["tool_call_id"]=="seen"
    row=jsonpointer.resolve_pointer(json.loads(messages[2].content),index["items"][0]["json_pointer"])
    assert row["passage"]=="原文"*8000
    for bad in ("changed", "missing", "error"):
        original=deepcopy(messages)
        if bad=="error":
            original[2].status="error"
        else:
            body=json.loads(original[2].content)
            if bad=="changed":
                body["items"][0]["passage"]="different"
            else:
                del body["items"][0]["passage_id"]
            original[2].content=json.dumps(body)
        assert fit_chat_receipts(messages,original,measure=measure,limit=size-4000,initial=size)==(messages,size,0)
