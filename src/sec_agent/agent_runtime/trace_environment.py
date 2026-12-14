"""Shared dispatch checks without importing the reference research graph."""

import os
from collections.abc import Mapping
from typing import Any

LANGSMITH_PROJECT = "fin-insight-dell-reference-vertical"


class AgentServerEntryError(RuntimeError):
    """Typed, secret-free Agent Server composition failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _require_langsmith_execution_environment(config: Mapping[str, Any]) -> None:
    """Enforce one deployment-owned LangSmith trace destination.

    Agent Server 0.13.3 already traces through its deployment environment.
    A run-level project override creates an additional trace replica, so the
    product seam rejects it instead of consuming quota twice or allowing trace
    destinations to drift by caller.
    """

    tracing = os.environ.get("LANGSMITH_TRACING", "").strip().lower()
    if tracing != "true":
        raise AgentServerEntryError("langsmith_tracing_required")
    if not os.environ.get("LANGSMITH_API_KEY", "").strip():
        raise AgentServerEntryError("langsmith_api_key_required")
    project = os.environ.get("LANGSMITH_PROJECT", "").strip()
    if project != LANGSMITH_PROJECT:
        raise AgentServerEntryError("langsmith_project_mismatch")
    configurable = config.get("configurable")
    if isinstance(configurable, Mapping) and configurable.get(
        "__langsmith_project__"
    ) is not None:
        raise AgentServerEntryError("langsmith_run_project_override_forbidden")
    # The pinned LangSmith client enables this control only for the literal
    # string ``true``.  Accepting truthy aliases here would let the entry gate
    # pass while the tracer still exported payloads.
    if os.environ.get("LANGSMITH_HIDE_INPUTS", "").strip().lower() != "true":
        raise AgentServerEntryError("langsmith_inputs_must_be_hidden")
    if os.environ.get("LANGSMITH_HIDE_OUTPUTS", "").strip().lower() != "true":
        raise AgentServerEntryError("langsmith_outputs_must_be_hidden")
