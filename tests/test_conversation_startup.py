"""Native chat startup must not require the reference graph or block unrelated reads."""

import asyncio
import json
from pathlib import Path
import sys
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from sec_agent.agent_runtime import conversation_runtime as runtime
from sec_agent.agent_runtime import trace_environment as gates


def _environment(monkeypatch):
    for key, value in {
        "TRACING": "true",
        "API_KEY": "offline-test",
        "PROJECT": gates.LANGSMITH_PROJECT,
        "HIDE_INPUTS": "true",
        "HIDE_OUTPUTS": "true",
    }.items():
        monkeypatch.setenv("LANGSMITH_" + key, value)


@pytest.mark.parametrize("variable,code", [
    ("TRACING", "langsmith_tracing_required"),
    ("API_KEY", "langsmith_api_key_required"),
    ("PROJECT", "langsmith_project_mismatch"),
    ("HIDE_INPUTS", "langsmith_inputs_must_be_hidden"),
    ("HIDE_OUTPUTS", "langsmith_outputs_must_be_hidden"),
])
def test_cold_execution_fails_closed_without_trace_settings(monkeypatch, variable, code):
    _environment(monkeypatch)
    monkeypatch.delenv("LANGSMITH_" + variable)
    monkeypatch.setitem(sys.modules, "sec_agent.agent_runtime.agent_server_entry", None)

    async def run():
        async with runtime.conversation_session_graph({}, SimpleNamespace(execution_runtime=True)):
            pytest.fail("no graph may be constructed")

    with pytest.raises(gates.AgentServerEntryError) as error:
        asyncio.run(run())
    assert error.value.code == code


def test_runner_cannot_override_the_deployment_trace_project(monkeypatch):
    _environment(monkeypatch)
    with pytest.raises(gates.AgentServerEntryError, match="langsmith_run_project_override_forbidden"):
        gates._require_langsmith_execution_environment({"configurable": {"__langsmith_project__": "other"}})


def test_native_startup_offloads_setup_without_invoking_a_model(tmp_path, monkeypatch):
    import langgraph_sdk
    from sec_agent.agent_runtime import native_thread_header, research_budget, conversation_summary

    _environment(monkeypatch)
    monkeypatch.setitem(sys.modules, "sec_agent.agent_runtime.agent_server_entry", None)
    monkeypatch.setenv("FINSIGHT_RESEARCH_SESSION_ENABLED", "1")
    monkeypatch.setenv("FIN_REPO_ROOT", str(Path(__file__).resolve().parents[1]))
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"audit_root": str(tmp_path / "audit")}), encoding="utf-8")
    monkeypatch.setenv("FINSIGHT_REPORT_SESSION_SETTINGS", str(settings))
    monkeypatch.delenv("FINSIGHT_TASK_ATTACHMENTS_ROOT", raising=False)
    monkeypatch.delenv("FINSIGHT_RESEARCH_LIBRARY_PATH", raising=False)
    main = get_ident()
    seen = []

    def setup(label, value):
        def create(*args, **kwargs):
            assert get_ident() != main, label
            seen.append(label)
            return value
        return create

    sdk = SimpleNamespace(aclose=AsyncMock())
    metadata = dict(surface="finsight_general_conversation", graph="conversation_session",
                    exclude_research_history=True)
    monkeypatch.setattr(langgraph_sdk, "get_client", lambda **kw: sdk)
    monkeypatch.setattr(native_thread_header, "thread_header", AsyncMock(return_value={"metadata": metadata}))
    monkeypatch.setattr(research_budget, "budget_from_host", setup("budget", None))
    monkeypatch.setattr(research_budget, "service_flash_key", lambda *args: "offline-test")
    monkeypatch.setattr(runtime, "conversation_tools", setup("tools", []))
    fake = runtime.FakeMessagesListChatModel(responses=[])
    monkeypatch.setattr(runtime, "case_chat_model", setup("client", fake))
    monkeypatch.setattr(conversation_summary, "summary_middleware", lambda *a, **kw: SimpleNamespace(context_policy="test"))
    graph = object()

    def build(**kwargs):
        assert get_ident() == main
        assert kwargs["model"] is fake
        return SimpleNamespace(with_config=lambda config: graph)

    monkeypatch.setattr(runtime, "build_conversation_agent", build)
    ids = dict(thread_id=str(uuid4()), run_id=str(uuid4()), finsight_dialogue_and_public_only=True)

    async def run():
        async with runtime.conversation_session_graph({"configurable": ids},
                                                      SimpleNamespace(execution_runtime=True)) as result:
            assert result is graph

    asyncio.run(run())
    assert seen == ["tools", "budget", "client"]
    sdk.aclose.assert_awaited_once()
