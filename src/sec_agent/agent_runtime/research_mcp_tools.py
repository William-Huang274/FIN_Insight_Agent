"""Adapt scoped research tool requests to MCP calls and typed results."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
import json
from threading import RLock
from time import perf_counter
from typing import Any, Literal

from anyio.from_thread import BlockingPortal, start_blocking_portal

from sec_agent.research_foundation.contracts import (
    ResearchGraphFoundation,
    ResearchRunScope,
    project_research_method,
)
from sec_agent.research_foundation.mcp_server import (
    CAPTURE_EXTERNAL_SOURCE_TOOL,
    GET_RESEARCH_METHOD_TOOL,
    QUERY_COMPANY_FINANCIAL_FACTS_TOOL,
    READ_REVIEWED_EVIDENCE_BY_ID_TOOL,
    SEARCH_EXTERNAL_SOURCES_TOOL,
    SEARCH_LOCAL_KNOWLEDGE_TOOL,
    SEARCH_REVIEWED_EVIDENCE_TOOL,
    READ_SOURCE_DOCUMENT_TOOL,
)
from sec_agent.research_foundation.data_ports import (
    CompanyFinancialFactQuery,
    CompanyFinancialFactQueryResult,
)
from .research_graph_contracts import (
    AgentRuntimeScopeCeiling,
    BranchMethodBinding,
    CaseFoundationBinding,
    EvidenceIntentRequest,
    EvidenceRequest,
    RuntimeReceipt,
    ToolFailure,
    ToolLaneResult,
    ToolLaneTask,
    canonical_sha256,
)
from .source_family_compiler import (
    CompiledExternalSourceTarget,
    CompiledReviewedEvidenceTarget,
    ReviewedEvidenceRereadMetadata,
    ReviewedEvidenceIndexRowV1_2,
    SourceFamilyCompilationReceipt,
    SourceFamilyCompiler,
    filter_reviewed_evidence_hits,
)


_TOOLS = frozenset(
    {
        GET_RESEARCH_METHOD_TOOL,
        SEARCH_REVIEWED_EVIDENCE_TOOL,
        READ_REVIEWED_EVIDENCE_BY_ID_TOOL,
        SEARCH_LOCAL_KNOWLEDGE_TOOL,
        QUERY_COMPANY_FINANCIAL_FACTS_TOOL,
        SEARCH_EXTERNAL_SOURCES_TOOL,
        CAPTURE_EXTERNAL_SOURCE_TOOL,
    }
)
_EVIDENCE_KEYS = frozenset(EvidenceRequest.model_fields)
_FACT_KEYS = frozenset(
    {
        "ticker", "metric_id", "metric_ids", "research_as_of", "granularity",
        "period_start", "period_end", "fiscal_years", "selection_mode",
        "requested_unit", "unit_family",
    }
)


class MCPToolAdapterError(RuntimeError):
    """The lifecycle, request, or graph-to-MCP binding is invalid."""


class _MCPTransportError(MCPToolAdapterError):
    pass


@dataclass(frozen=True)
class MCPRunBinding:
    """Composition-time bridge for graph branch digests and MCP method scope.

    Graph ``method_digest`` is branch-local; MCP ``method_sha256`` seals the whole
    selected package. They are not interchangeable, so composition must supply
    branch digests from the same foundation binder.
    """

    case_id: str
    foundation_digest: str
    selected_branch_ids: tuple[str, ...]
    branch_method_digests: Mapping[str, str]
    execution_attempt_id: str
    source_policy: Literal[
        "frozen_local_reviewed_plus_public_web_locator_only", "organization_fixed_inputs_only"
    ] = "frozen_local_reviewed_plus_public_web_locator_only"

    def __post_init__(self) -> None:
        branches = self.selected_branch_ids
        digests = (self.foundation_digest, *self.branch_method_digests.values())
        if (
            not self.case_id.strip()
            or not self.execution_attempt_id.strip()
            or not branches
            or len(branches) != len(set(branches))
            or set(self.branch_method_digests) != set(branches)
            or self.source_policy not in {'frozen_local_reviewed_plus_public_web_locator_only', 'organization_fixed_inputs_only'}
            or any(not _digest(value) for value in digests)
        ):
            raise ValueError("mcp_run_binding_invalid")


@dataclass(frozen=True)
class MCPGraphRunComposition:
    """One foundation-derived binding shared by graph and MCP composition."""

    foundation_binding: CaseFoundationBinding
    mcp_run_binding: MCPRunBinding

    def foundation_binder(self, request: Mapping[str, Any]) -> dict[str, Any]:
        expected = self.foundation_binding
        for field in ("case_id", "research_as_of", "snapshot_id", "foundation_digest"):
            if request.get(field) != getattr(expected, field):
                raise MCPToolAdapterError(
                    f"mcp_graph_foundation_request_{field}_mismatch"
                )
        return expected.model_dump(mode="json")


def compose_mcp_graph_run(
    foundation: ResearchGraphFoundation,
    *,
    branch_ids: Sequence[str],
    research_as_of: str,
    snapshot_id: str,
    execution_attempt_id: str,
    source_policy: str = "frozen_local_reviewed_plus_public_web_locator_only",
) -> MCPGraphRunComposition:
    """Atomically derive graph branch methods and the matching MCP run binding."""

    _as_of(research_as_of)
    package = project_research_method(foundation, branch_ids)
    selected = package.method.selected_branch_ids
    branch_catalog = {row.branch_id: row for row in foundation.question_branches}
    branch_methods: list[BranchMethodBinding] = []
    branch_digests: dict[str, str] = {}
    for branch_id in selected:
        branch = branch_catalog[branch_id]
        branch_package = project_research_method(foundation, (branch_id,))
        context = branch_package.method.model_dump(mode="json")
        branch_digests[branch_id] = branch_package.method_sha256
        branch_methods.append(
            BranchMethodBinding(
                branch_id=branch_id,
                priority=branch.priority,
                objective=branch.objective,
                method_digest=branch_package.method_sha256,
                method_context=context,
            )
        )
    foundation_digest = canonical_sha256(foundation)
    foundation_binding = CaseFoundationBinding(
        case_id=foundation.case_identity.case_id,
        research_as_of=research_as_of,
        snapshot_id=snapshot_id,
        foundation_digest=foundation_digest,
        scope_ceiling=AgentRuntimeScopeCeiling(
            maximum_external_search_rounds_per_high_materiality_branch=(
                foundation.scope_ceiling.maximum_external_search_rounds_per_high_materiality_branch
            ),
            maximum_results_per_search=(
                foundation.scope_ceiling.maximum_results_per_search
            ),
            maximum_captured_pages_per_branch=(
                foundation.scope_ceiling.maximum_captured_pages_per_branch
            ),
            maximum_live_pages_per_run=(
                foundation.scope_ceiling.maximum_live_pages_per_run
            ),
            maximum_sources_visible_per_agent_step=(
                foundation.scope_ceiling.maximum_sources_visible_per_agent_step
            ),
            maximum_specialist_model_rounds=(
                foundation.scope_ceiling.maximum_specialist_model_rounds
            ),
            maximum_targeted_counter_reroutes=(
                foundation.scope_ceiling.maximum_targeted_counter_reroutes
            ),
        ),
        branch_methods=tuple(branch_methods),
        required_branch_ids=selected,
    )
    return MCPGraphRunComposition(
        foundation_binding=foundation_binding,
        mcp_run_binding=MCPRunBinding(
            case_id=foundation_binding.case_id,
            foundation_digest=foundation_digest,
            selected_branch_ids=selected,
            branch_method_digests=branch_digests,
            execution_attempt_id=execution_attempt_id,
            source_policy=source_policy,
        ),
    )


@dataclass(frozen=True)
class _Call:
    content: dict[str, Any] | None
    receipt: dict[str, Any]
    error: bool
    failure_kind: Literal[
        "transport",
        "mcp_server_error",
        "semantic_tool_failure",
    ] | None = None


class MCPToolLaneAdapter(AbstractContextManager["MCPToolLaneAdapter"]):
    """Long-lived official MCP Client exposed as two graph sync callables."""

    def __init__(
        self,
        server: Any,
        *,
        run_binding: MCPRunBinding,
        source_family_compiler: SourceFamilyCompiler | None = None,
        subject_ticker: str | None = None,
        default_financial_granularity: str = "quarter_discrete",
        read_timeout_seconds: float = 60.0,
        source_read_enabled: bool = False,
        organization_sources_only: bool = False,
        document_sources_only: bool = False,
        question_lookup=None,
        history_timeout_seconds: float | None = None,
        web_timeout_seconds: float | None = None,
    ) -> None:
        self._server = server
        if question_lookup and (organization_sources_only or not document_sources_only):
            raise ValueError('question_lookup_requires_private_document_scope')
        self._question_lookup = question_lookup
        self._history_timeout = history_timeout_seconds
        self._web_timeout = web_timeout_seconds
        self._source_read_enabled = source_read_enabled
        self._organization_sources_only = organization_sources_only
        self._document_sources_only = document_sources_only
        if document_sources_only and not source_read_enabled:
            raise ValueError('document_reader_required')
        if organization_sources_only and (not source_read_enabled or run_binding.source_policy != 'organization_fixed_inputs_only'):
            raise ValueError('organization_source_adapter_scope_required')
        self._binding = run_binding
        self._source_family_compiler = source_family_compiler
        self._ticker = subject_ticker.strip().upper() if subject_ticker else None
        self._granularity = default_financial_granularity.strip()
        self._timeout = read_timeout_seconds
        if not self._granularity:
            raise ValueError("mcp_adapter_default_empty")
        self._portal_cm: Any | None = None
        self._portal: BlockingPortal | None = None
        self._client_cm: Any | None = None
        self._client: Any | None = None
        self._discovery_digest: str | None = None
        self._lock = RLock()
        self._call_sequence = 0

    def __enter__(self) -> "MCPToolLaneAdapter":
        with self._lock:
            if self._portal is not None:
                raise MCPToolAdapterError("mcp_adapter_already_open")
            try:
                from mcp import Client
            except ImportError as exc:  # pragma: no cover - optional extra
                raise MCPToolAdapterError("mcp_v2_dependency_missing") from exc
            portal_cm = start_blocking_portal(name="fin-insight-dell-mcp-client")
            portal = portal_cm.__enter__()
            client = Client(
                self._server, raise_exceptions=False, read_timeout_seconds=self._timeout
            )
            client_cm = portal.wrap_async_context_manager(client)
            client_entered = False
            try:
                client_cm.__enter__()
                client_entered = True
                listed = portal.call(client.list_tools)
                discovered = tuple(
                    sorted(
                        (tool.name, tool.input_schema, tool.output_schema)
                        for tool in listed.tools
                    )
                )
                required = _TOOLS | ({READ_SOURCE_DOCUMENT_TOOL} if self._source_read_enabled else set())
                if self._organization_sources_only or self._document_sources_only:
                    required = {GET_RESEARCH_METHOD_TOOL, READ_SOURCE_DOCUMENT_TOOL, 'get_research_method', 'calculate_research_metric'}
                missing = sorted(required.difference(row[0] for row in discovered))
                if missing:
                    raise MCPToolAdapterError(
                        f"mcp_required_tools_missing:{','.join(missing)}"
                    )
            except Exception:
                if client_entered:
                    client_cm.__exit__(None, None, None)
                portal_cm.__exit__(None, None, None)
                raise
            self._portal_cm, self._portal = portal_cm, portal
            self._client_cm, self._client = client_cm, client
            self._discovery_digest = canonical_sha256(discovered)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        with self._lock:
            portal_cm, client_cm = self._portal_cm, self._client_cm
            self._portal_cm = self._portal = self._client_cm = self._client = None
            self._discovery_digest = None
            if client_cm is None or portal_cm is None:
                return
            try:
                client_cm.__exit__(exc_type, exc, traceback)
            finally:
                portal_cm.__exit__(exc_type, exc, traceback)

    @property
    def evidence_tool(self):
        return self.execute_evidence

    @property
    def finance_tool(self):
        return self.execute_finance

    def execute_evidence(self, value: Mapping[str, Any]) -> dict[str, Any]:
        return self._execute(value, "evidence").model_dump(mode="json")

    def execute_finance(self, value: Mapping[str, Any]) -> dict[str, Any]:
        return self._execute(value, "finance").model_dump(mode="json")

    def _execute(self, value: Mapping[str, Any], lane: str) -> ToolLaneResult:
        started, task, calls, recoverable_calls, partial_items = (
            perf_counter(),
            None,
            [],
            [],
            [],
        )
        states: set[str] = set()
        try:
            task = ToolLaneTask.model_validate_json(
                json.dumps(value, ensure_ascii=False, allow_nan=False)
            )
            if task.lane != lane:
                raise MCPToolAdapterError("mcp_lane_callable_mismatch")
            self._validate_binding(task)
            if self._organization_sources_only:
                requests = task.task.evidence_requests if lane == 'evidence' else task.task.fact_requests
                if lane == 'evidence':
                    valid = all(set(row) == {'source_document'} and row['source_document'].get('source_space') == 'organization' for row in requests)
                else:
                    valid = all(set(row) == {'calculation'} for row in requests)
                if not requests or not valid:
                    raise MCPToolAdapterError('organization_tool_capability_not_authorized')
            method_call = self._method_call(task)
            calls.append(method_call)
            scope = self._scope(task, method_call)
            if lane == "evidence":
                self._evidence(
                    task,
                    scope,
                    items=partial_items,
                    states=states,
                    calls=calls,
                    recoverable_calls=recoverable_calls,
                )
            else:
                self._finance(
                    task,
                    scope,
                    items=partial_items,
                    states=states,
                    calls=calls,
                )
            if lane == "evidence" and states == {"tool_failure"}:
                failed_calls = [*calls, *recoverable_calls]
                error_owner = self._error_owner(failed_calls, lane)
                return self._failure(
                    task,
                    started,
                    failed_calls,
                    "mcp_all_required_evidence_routes_failed",
                    error_owner,
                    retryable=error_owner == "tool_transport",
                    partial_items=partial_items,
                )
            if any(call.error for call in calls):
                error_owner = self._error_owner(calls, lane)
                return self._failure(
                    task,
                    started,
                    calls,
                    "mcp_tool_returned_error",
                    error_owner,
                    retryable=error_owner == "tool_transport",
                    partial_items=partial_items,
                )
            for item in partial_items:
                item["mcp_receipt_chain"] = [
                    method_call.receipt, *item["mcp_receipt_chain"]
                ]
            return self._result(
                task,
                started,
                "success",
                states or {"typed_gap"},
                partial_items,
                None,
            )
        except Exception as exc:
            if task is None:
                raise MCPToolAdapterError("mcp_tool_lane_task_invalid") from exc
            owner = (
                "tool_transport"
                if isinstance(exc, (_MCPTransportError, OSError, TimeoutError))
                else self._error_owner(calls, lane)
            )
            return self._failure(
                task, started, calls, str(exc)[:240] or "mcp_adapter_failure", owner,
                retryable=owner == "tool_transport", exception_type=type(exc).__name__,
                partial_items=partial_items,
            )

    @staticmethod
    def _error_owner(
        calls: Sequence[_Call],
        lane: str,
    ) -> Literal["tool_transport", "s1_tool", "s2_tool"]:
        if any(call.failure_kind == "transport" for call in calls):
            return "tool_transport"
        return "s1_tool" if lane == "evidence" else "s2_tool"

    def _validate_binding(self, lane_task: ToolLaneTask) -> None:
        task, binding = lane_task.task, self._binding
        checks = {
            "mcp_task_case_binding_mismatch": task.case_id == binding.case_id,
            "mcp_task_foundation_binding_mismatch": (
                task.foundation_digest == binding.foundation_digest
            ),
            "mcp_task_branch_outside_run_binding": (
                task.branch_id in binding.selected_branch_ids
            ),
            "mcp_task_branch_method_binding_mismatch": (
                task.method_digest == binding.branch_method_digests.get(task.branch_id)
            ),
        }
        for code, valid in checks.items():
            if not valid:
                raise MCPToolAdapterError(code)

    def _method_call(self, lane_task: ToolLaneTask) -> _Call:
        task, binding = lane_task.task, self._binding
        return self._call(
            GET_RESEARCH_METHOD_TOOL,
            {
                "branch_ids": list(binding.selected_branch_ids),
                "research_as_of": task.research_as_of,
                "data_snapshot_id": task.snapshot_id,
                "execution_attempt_id": binding.execution_attempt_id,
                "source_policy": binding.source_policy,
            },
        )

    def _scope(
        self, lane_task: ToolLaneTask, call: _Call
    ) -> ResearchRunScope:
        task, binding = lane_task.task, self._binding
        if call.error or call.content is None:
            raise MCPToolAdapterError("mcp_method_binding_failed")
        scope = ResearchRunScope.model_validate(call.content.get("run_scope"))
        package = call.content.get("method_package")
        method = package.get("method") if isinstance(package, Mapping) else None
        if not isinstance(method, Mapping):
            raise MCPToolAdapterError("mcp_method_projection_missing")
        if (
            scope.case_id != task.case_id
            or scope.data_snapshot_id != task.snapshot_id
            or tuple(scope.selected_branch_ids) != binding.selected_branch_ids
            or tuple(method.get("selected_branch_ids", ())) != binding.selected_branch_ids
            or _as_of(scope.research_as_of) != _as_of(task.research_as_of)
        ):
            raise MCPToolAdapterError("mcp_method_run_scope_binding_mismatch")
        return scope

    def _read_question_history(self, extra, selection, branch_id, scope, *,
                               items, states, calls, recoverable_calls):
        from sec_agent.research_foundation.source_document_navigation import (
            SourceDocumentRequest, SourceDocumentResult,
        )

        # Keep the original library result and its immutable identity.
        # The optional lookup has its own real MCP call and receipt.
        query = SourceDocumentRequest.model_validate(extra)
        if selection.source_space != 'library' or (query.source_space, query.operation,
                query.history_kind) != ('history', 'search', 'related'):
            raise MCPToolAdapterError('invalid_question_history_lookup')
        prior = self._call(READ_SOURCE_DOCUMENT_TOOL, {
            "request": query.model_dump(mode="json"),
            "branch_id": branch_id,
            "run_scope": scope.model_dump(mode="json"),
        })
        marker = dict(question_history_lookup=True, mcp_receipt_chain=[prior.receipt])
        if prior.error or prior.content is None:
            recoverable_calls.append(prior)
            items.append(dict(result_state='typed_gap', **marker, navigation=dict(
                notice='Earlier research could not be checked. Coverage unknown.',
                public_information_gap_proved=False)))
        else:
            calls.append(prior)
            history = SourceDocumentResult.model_validate(prior.content)
            for row in history.items:
                if (row.get('source_space') != 'history' or row.get('writer_citable') is not False
                        or row.get('numeric_fact_authority') is not False):
                    raise MCPToolAdapterError('question_history_requires_non_evidence')
                items.append({**row, **marker, 'cell_binding_used': False})
                states.add(str(row['result_state']))
            items.append(dict(result_state='typed_gap', **marker, navigation=dict(
                notice=history.notice, total_matches=history.total_matches,
                public_information_gap_proved=False)))

    def _evidence(
        self,
        lane_task: ToolLaneTask,
        scope: ResearchRunScope,
        *,
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
        recoverable_calls: list[_Call],
    ) -> None:
        for request_index, raw_request in enumerate(
            lane_task.task.evidence_requests, start=1
        ):
            if "source_document" in raw_request:
                if not self._source_read_enabled or set(raw_request) != {"source_document"}:
                    raise MCPToolAdapterError("source_document_read_not_authorized")
                from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest
                selection = SourceDocumentRequest.model_validate(raw_request["source_document"])
                extra = self._question_lookup(selection) if self._question_lookup else None
                call = self._call(READ_SOURCE_DOCUMENT_TOOL, {
                    "request": selection.model_dump(mode="json"),
                    "branch_id": lane_task.task.branch_id,
                    "run_scope": scope.model_dump(mode="json"),
                })
                calls.append(call)
                if not call.error and call.content is not None:
                    from sec_agent.research_foundation.source_document_navigation import SourceDocumentResult
                    result = SourceDocumentResult.model_validate(call.content)
                    for row in result.items:
                        items.append({**row, "mcp_receipt_chain": [call.receipt], "cell_binding_used": False})
                        states.add(str(row["result_state"]))
                    items.append({"result_state": "typed_gap", "navigation": {
                        **({'question_scope': self._question_lookup.checkpoint()}
                           if self._question_lookup and selection.source_space in {'library', 'history'} else {}),
                        "next_offset": result.next_offset, "total_matches": result.total_matches,
                        "notice": result.notice, "public_information_gap_proved": False,
                        **({'execution_receipt': result.execution_receipt.model_dump(mode='json')}
                           if result.execution_receipt is not None else {}),
                    }, "mcp_receipt_chain": [call.receipt]})
                    states.add("typed_gap")
                    if extra:
                        self._read_question_history(
                            extra, selection, lane_task.task.branch_id, scope,
                            items=items, states=states, calls=calls, recoverable_calls=recoverable_calls,
                        )
                continue
            if "intent" in raw_request or "minimum_route_obligation_id" in raw_request:
                if self._source_family_compiler is None:
                    raise MCPToolAdapterError(
                        "mcp_source_family_compiler_required"
                    )
                semantic = EvidenceIntentRequest.model_validate(raw_request)
                receipt = self._source_family_compiler.compile(
                    semantic.intent,
                    minimum_route_obligation_id=(
                        semantic.minimum_route_obligation_id
                    ),
                    branch_id=lane_task.task.branch_id,
                    task_authority_refs=(
                        self._source_family_compiler.data_authority_refs
                    ),
                    expected_inventory_snapshot_digest=(
                        self._source_family_compiler.inventory_snapshot_digest
                    ),
                    compilation_receipt_id=(
                        f"compile:{self._binding.execution_attempt_id}:"
                        f"{lane_task.task.task_id}:{request_index}"
                    ),
                )
                self._compiled_evidence(
                    lane_task,
                    scope,
                    receipt,
                    items=items,
                    states=states,
                    calls=calls,
                    recoverable_calls=recoverable_calls,
                )
                continue
            if self._source_family_compiler is not None:
                raise MCPToolAdapterError(
                    "mcp_legacy_physical_evidence_request_forbidden"
                )
            request = EvidenceRequest.model_validate(raw_request)
            if request.source_route == "external_required":
                self._external(
                    lane_task,
                    scope,
                    request,
                    items=items,
                    states=states,
                    calls=calls,
                    recoverable_calls=recoverable_calls,
                    receipt_prefix=(),
                )
                continue

            common = {
                "query": request.query,
                "branch_id": lane_task.task.branch_id,
                "run_scope": scope.model_dump(mode="json"),
                "limit": request.limit,
            }
            local_scope = {
                "issuer_ids": list(request.issuer_ids),
                "fiscal_periods": list(request.fiscal_periods),
                "source_roles": list(request.source_roles),
                "route_ids": list(request.route_ids),
                "lanes": list(request.retrieval_lanes),
            }
            if request.source_route == "local_only":
                self._local(
                    lane_task,
                    {**common, **local_scope},
                    receipt_prefix=[],
                    items=items,
                    states=states,
                    calls=calls,
                )
                continue

            # Reviewed Evidence and local Candidate retrieval are independent
            # authority lanes.  Physical local selectors must never suppress the
            # reviewed search; they are passed only to the local reader below.
            search = self._call(SEARCH_REVIEWED_EVIDENCE_TOOL, common)
            calls.append(search)
            if search.error or search.content is None:
                continue
            hits = search.content.get("hits")
            if not isinstance(hits, list):
                raise MCPToolAdapterError("mcp_evidence_search_hits_invalid")
            ids = [
                str(hit["evidence_id"])
                for hit in hits
                if isinstance(hit, Mapping) and hit.get("evidence_id")
            ]
            if ids:
                read = self._call(
                    READ_REVIEWED_EVIDENCE_BY_ID_TOOL,
                    {
                        "evidence_ids": ids, "branch_id": lane_task.task.branch_id,
                        "run_scope": scope.model_dump(mode="json"),
                    },
                )
                calls.append(read)
                if read.error or read.content is None:
                    continue
                evidence = read.content.get("evidence")
                if not isinstance(evidence, list):
                    raise MCPToolAdapterError("mcp_evidence_read_items_invalid")
                for row in evidence:
                    if not isinstance(row, Mapping) or row.get("writer_citable") is not True:
                        raise MCPToolAdapterError("mcp_evidence_authority_failed")
                    items.append(
                        {
                            **row, "result_state": "reviewed_evidence",
                            "mcp_receipt_chain": [search.receipt, read.receipt],
                            "cell_binding_used": False,
                        }
                    )
                    states.add("reviewed_evidence")
                missing = read.content.get("missing_evidence_ids", [])
                if missing:
                    items.append(
                        self._gap(
                            "reviewed_evidence_id_missing",
                            [search.receipt, read.receipt],
                            missing_evidence_ids=list(missing),
                        )
                    )
                    states.add("typed_gap")
                # Reviewed Evidence v1 is case-bound but does not expose a
                # source-role/fiscal-period identity that can prove this
                # request's structured retrieval scope.  Keep valid reviewed
                # rows, then also execute the scoped local lookup; an
                # unscoped reviewed hit must not suppress a period/source
                # constrained candidate search.
                self._local(
                    lane_task,
                    {**common, **local_scope},
                    receipt_prefix=[],
                    items=items,
                    states=states,
                    calls=calls,
                )
                continue
            self._local(
                lane_task,
                {**common, **local_scope},
                receipt_prefix=[search.receipt],
                items=items,
                states=states,
                calls=calls,
            )

    def _compiled_evidence(
        self,
        lane_task: ToolLaneTask,
        scope: ResearchRunScope,
        compilation: SourceFamilyCompilationReceipt,
        *,
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
        recoverable_calls: list[_Call],
    ) -> None:
        compiler = self._source_family_compiler
        if compiler is None:  # pragma: no cover - guarded by caller
            raise MCPToolAdapterError("mcp_source_family_compiler_required")
        compilation_receipt = compilation.model_dump(mode="json")
        receipt_prefix = [compilation_receipt]
        if not compilation.tool_call_authorized:
            items.append(
                self._gap(
                    "source_family_compilation_rejected",
                    receipt_prefix,
                    compilation_disposition=compilation.disposition,
                    corrections=[
                        row.model_dump(mode="json")
                        for row in compilation.corrections
                    ],
                )
            )
            states.add("typed_gap")
            return
        if compilation.corrections:
            items.append(
                self._gap(
                    "source_family_compilation_residual",
                    receipt_prefix,
                    compilation_disposition=compilation.disposition,
                    corrections=[
                        row.model_dump(mode="json")
                        for row in compilation.corrections
                    ],
                )
            )
            states.add("typed_gap")
        for local_scope in compilation.local_scopes:
            self._local(
                lane_task,
                {
                    "query": local_scope.query,
                    "branch_id": lane_task.task.branch_id,
                    "run_scope": scope.model_dump(mode="json"),
                    "limit": local_scope.search_limit,
                    "issuer_ids": list(local_scope.issuer_ids),
                    "fiscal_periods": list(local_scope.fiscal_periods),
                    "source_roles": list(local_scope.source_roles),
                    "route_ids": list(local_scope.route_ids),
                    "lanes": list(local_scope.lanes),
                },
                receipt_prefix=receipt_prefix,
                items=items,
                states=states,
                calls=calls,
            )
        for target in compilation.reviewed_targets:
            self._reviewed(
                lane_task,
                scope,
                target,
                compilation_receipt=compilation_receipt,
                items=items,
                states=states,
                calls=calls,
            )
        for target in compilation.external_targets:
            self._external(
                lane_task,
                scope,
                target,
                items=items,
                states=states,
                calls=calls,
                recoverable_calls=recoverable_calls,
                receipt_prefix=tuple(receipt_prefix),
            )

    def _reviewed(
        self,
        lane_task: ToolLaneTask,
        scope: ResearchRunScope,
        target: CompiledReviewedEvidenceTarget,
        *,
        compilation_receipt: dict[str, Any],
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
    ) -> None:
        compiler = self._source_family_compiler
        if compiler is None:  # pragma: no cover - guarded by caller
            raise MCPToolAdapterError("mcp_source_family_compiler_required")
        index = compiler.reviewed_evidence_index
        if target.reviewed_index_digest != index.index_digest:
            raise MCPToolAdapterError("mcp_reviewed_index_binding_mismatch")
        eligible = {
            row.evidence_id: row
            for row in index.rows
            if _reviewed_row_matches_target(row, target)
        }
        if len(eligible) != target.strict_eligible_item_count:
            raise MCPToolAdapterError(
                "mcp_reviewed_target_population_mismatch"
            )
        common = {
            "query": target.query,
            "branch_id": lane_task.task.branch_id,
            "run_scope": scope.model_dump(mode="json"),
            "limit": target.search_limit,
            "eligible_evidence_ids": sorted(eligible),
        }
        search = self._call(SEARCH_REVIEWED_EVIDENCE_TOOL, common)
        calls.append(search)
        if search.error or search.content is None:
            return
        if search.content.get("source_pack_projection_digest") != index.source_pack_digest:
            raise MCPToolAdapterError(
                "mcp_reviewed_source_pack_binding_mismatch"
            )
        hits = search.content.get("hits")
        if not isinstance(hits, list):
            raise MCPToolAdapterError("mcp_evidence_search_hits_invalid")
        ids: list[str] = []
        for hit in hits:
            if not isinstance(hit, Mapping):
                raise MCPToolAdapterError("mcp_evidence_search_hit_invalid")
            evidence_id = str(hit.get("evidence_id") or "")
            indexed = next(
                (row for row in index.rows if row.evidence_id == evidence_id),
                None,
            )
            if indexed is None or hit.get("evidence_item_digest") != indexed.item_digest:
                raise MCPToolAdapterError(
                    "mcp_reviewed_search_identity_binding_mismatch"
                )
            if evidence_id in eligible:
                ids.append(evidence_id)
        ids = list(dict.fromkeys(ids))[: target.search_limit]
        if not ids:
            items.append(
                self._gap(
                    "reviewed_exact_metadata_scope_not_recalled",
                    [compilation_receipt, search.receipt],
                    target_ref=target.target_ref,
                )
            )
            states.add("typed_gap")
            return
        read = self._call(
            READ_REVIEWED_EVIDENCE_BY_ID_TOOL,
            {
                "evidence_ids": ids,
                "branch_id": lane_task.task.branch_id,
                "run_scope": scope.model_dump(mode="json"),
            },
        )
        calls.append(read)
        if read.error or read.content is None:
            return
        if read.content.get("source_pack_projection_digest") != index.source_pack_digest:
            raise MCPToolAdapterError(
                "mcp_reviewed_read_source_pack_binding_mismatch"
            )
        evidence = read.content.get("evidence")
        if not isinstance(evidence, list):
            raise MCPToolAdapterError("mcp_evidence_read_items_invalid")
        observed_ids: set[str] = set()
        reread_rows: list[ReviewedEvidenceRereadMetadata] = []
        evidence_by_id: dict[str, Mapping[str, Any]] = {}
        for row in evidence:
            if not isinstance(row, Mapping) or row.get("writer_citable") is not True:
                raise MCPToolAdapterError("mcp_evidence_authority_failed")
            evidence_id = str(row.get("evidence_id") or "")
            indexed = eligible.get(evidence_id)
            if (
                indexed is None
                or row.get("evidence_item_digest") != indexed.item_digest
                or evidence_id in observed_ids
            ):
                raise MCPToolAdapterError(
                    "mcp_reviewed_read_identity_binding_mismatch"
                )
            source_locator = row.get("source_locator")
            if not isinstance(source_locator, Mapping):
                raise MCPToolAdapterError(
                    "mcp_reviewed_read_locator_missing"
                )
            reread_body = {
                "evidence_id": evidence_id,
                "item_digest": str(row.get("evidence_item_digest") or ""),
                "locator_digest": str(
                    source_locator.get("locator_digest") or ""
                ),
                "authority_tier": indexed.authority_tier,
                "source_reporting_period_end": row.get(
                    "source_reporting_period_end"
                ),
                "reviewed_index_digest": index.index_digest,
            }
            reread_rows.append(
                ReviewedEvidenceRereadMetadata(
                    **reread_body,
                    reread_digest=canonical_sha256(reread_body),
                )
            )
            observed_ids.add(evidence_id)
            evidence_by_id[evidence_id] = row
        filter_receipt = filter_reviewed_evidence_hits(
            compiled_target=target,
            reviewed_index=index,
            search_hit_ids=tuple(ids),
            reread_metadata=tuple(reread_rows),
            expected_index_digest=index.index_digest,
            filter_receipt_id=(
                "reviewed-filter:"
                + canonical_sha256(
                    {
                        "target_digest": target.target_digest,
                        "search_hit_ids": ids,
                        "read_receipt": read.receipt,
                    }
                )[:32]
            ),
        )
        filter_receipt_body = filter_receipt.model_dump(mode="json")
        for evidence_id in filter_receipt.accepted_evidence_ids:
            row = evidence_by_id[evidence_id]
            items.append(
                {
                    **row,
                    "result_state": "reviewed_evidence",
                    "compiled_target_ref": target.target_ref,
                    "source_family_ref": target.source_family_ref,
                    "mcp_receipt_chain": [
                        compilation_receipt,
                        search.receipt,
                        read.receipt,
                        filter_receipt_body,
                    ],
                    "cell_binding_used": False,
                }
            )
            states.add("reviewed_evidence")
        missing = set(ids).difference(observed_ids)
        missing.update(str(value) for value in read.content.get("missing_evidence_ids", ()))
        if missing:
            items.append(
                self._gap(
                    "reviewed_evidence_id_missing",
                    [compilation_receipt, search.receipt, read.receipt],
                    missing_evidence_ids=sorted(missing),
                )
            )
            states.add("typed_gap")

    def _local(
        self,
        lane_task: ToolLaneTask,
        arguments: Mapping[str, Any],
        *,
        receipt_prefix: list[dict[str, Any]],
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
    ) -> None:
        local = self._call(SEARCH_LOCAL_KNOWLEDGE_TOOL, arguments)
        calls.append(local)
        if local.error or local.content is None:
            return
        candidates = local.content.get("candidates")
        if not isinstance(candidates, list):
            raise MCPToolAdapterError("mcp_local_candidates_invalid")
        requested_scope = {
            key: list(arguments.get(key) or ())
            for key in (
                "issuer_ids",
                "fiscal_periods",
                "source_roles",
                "route_ids",
                "lanes",
            )
        }
        response_scope = local.content.get("retrieval_scope")
        if (
            not isinstance(response_scope, Mapping)
            or {
                key: list(response_scope.get(key) or ())
                for key in requested_scope
            }
            != requested_scope
            or local.content.get("metadata_prefilter_applied") is not True
            or local.content.get("retrieval_strategy")
            != "metadata_prefilter_bm25"
        ):
            raise MCPToolAdapterError("mcp_local_scope_binding_failed")
        receipts = [*receipt_prefix, local.receipt]
        for row in candidates:
            if (
                not isinstance(row, Mapping)
                or row.get("candidate_is_not_evidence") is not True
                or row.get("citation_eligible") is not False
            ):
                raise MCPToolAdapterError("mcp_candidate_authority_failed")
            candidate_values = {
                "issuer_ids": str(row.get("issuer_id") or ""),
                "fiscal_periods": str(row.get("fiscal_period") or ""),
                "source_roles": str(row.get("source_role") or ""),
                "route_ids": str(row.get("route_id") or ""),
                "lanes": str(row.get("lane") or ""),
            }
            if any(
                requested_scope[key]
                and candidate_values[key] not in requested_scope[key]
                for key in requested_scope
            ):
                raise MCPToolAdapterError(
                    "mcp_local_candidate_scope_substitution"
                )
            items.append(
                {
                    **row,
                    "result_state": "retrieval_candidate",
                    "mcp_receipt_chain": receipts,
                    "cell_binding_used": False,
                }
            )
            states.add("retrieval_candidate")
        if not candidates:
            exact_route = bool(requested_scope["route_ids"])
            items.append(
                self._gap(
                    (
                        "exact_route_local_candidate_unavailable"
                        if exact_route
                        else (
                            "no_reviewed_evidence_or_local_candidate"
                            if receipt_prefix
                            else "no_local_candidate"
                        )
                    ),
                    receipts,
                    query=str(arguments["query"]),
                    retrieval_scope=requested_scope,
                )
            )
            states.add("typed_gap")

    def _external(
        self,
        lane_task: ToolLaneTask,
        scope: ResearchRunScope,
        request: EvidenceRequest | CompiledExternalSourceTarget,
        *,
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
        recoverable_calls: list[_Call],
        receipt_prefix: Sequence[dict[str, Any]],
    ) -> None:
        compiled = isinstance(request, CompiledExternalSourceTarget)
        request_limit = request.search_limit if compiled else request.limit
        capture_limit = min(2, request_limit) if compiled else request.capture_limit
        include_domains = (
            request.domain_allowlist if compiled else request.include_domains
        )
        discovery = self._call(
            SEARCH_EXTERNAL_SOURCES_TOOL,
            {
                "query": request.query,
                "branch_id": lane_task.task.branch_id,
                "run_scope": scope.model_dump(mode="json"),
                "purpose": request.purpose,
                "max_results": request_limit,
                "include_domains": list(include_domains),
            },
        )
        if discovery.error or discovery.content is None:
            recoverable_calls.append(discovery)
            items.append(
                self._external_failure_diagnostic(
                    discovery,
                    stage="discovery",
                    query=request.query,
                    receipt_prefix=receipt_prefix,
                )
            )
            states.add("tool_failure")
            return
        calls.append(discovery)
        status = discovery.content.get("status")
        candidates = discovery.content.get("candidates")
        if status not in {"ok", "zero_results"} or not isinstance(candidates, list):
            raise MCPToolAdapterError("mcp_external_discovery_invalid")
        if len(candidates) > request_limit:
            raise MCPToolAdapterError("mcp_external_discovery_limit_exceeded")

        for row in candidates:
            if not isinstance(row, Mapping) or row.get("candidate_is_not_evidence") is not True:
                raise MCPToolAdapterError("mcp_external_candidate_authority_failed")
            items.append(
                {
                    **row,
                    "result_state": "retrieval_candidate",
                    "citation_eligible": False,
                    "mcp_receipt_chain": [*receipt_prefix, discovery.receipt],
                    "cell_binding_used": False,
                }
            )
            states.add("retrieval_candidate")

        for row in candidates[:capture_limit]:
            capture = self._call(
                CAPTURE_EXTERNAL_SOURCE_TOOL,
                {
                    "discovery_receipt": discovery.content,
                    "candidate_id": row["candidate_id"],
                    "branch_id": lane_task.task.branch_id,
                    "run_scope": scope.model_dump(mode="json"),
                    "max_characters": 12_000,
                    "render_policy": "auto",
                },
            )
            if capture.error or capture.content is None:
                recoverable_calls.append(capture)
                items.append(
                    self._external_failure_diagnostic(
                        capture,
                        stage="capture",
                        query=request.query,
                        candidate_id=str(row["candidate_id"]),
                        receipt_prefix=receipt_prefix,
                    )
                )
                states.add("tool_failure")
                continue
            calls.append(capture)
            if (
                capture.content.get("status") != "captured"
                or capture.content.get("authority_state") != "captured_source_candidate"
                or capture.content.get("captured_candidate_is_not_evidence") is not True
                or capture.content.get("admission_required_before_citation") is not True
                or capture.content.get("source_capture_authority") is not False
            ):
                raise MCPToolAdapterError("mcp_external_capture_authority_failed")
            items.append(
                {
                    **capture.content,
                    "result_state": "captured_source_candidate",
                    "citation_eligible": False,
                    "mcp_receipt_chain": [
                        *receipt_prefix,
                        discovery.receipt,
                        capture.receipt,
                    ],
                    "cell_binding_used": False,
                }
            )
            states.add("captured_source_candidate")

        if not candidates:
            items.append(
                self._gap(
                    "no_external_candidate",
                    [*receipt_prefix, discovery.receipt],
                    query=request.query,
                )
            )
            states.add("typed_gap")

    @staticmethod
    def _external_failure_diagnostic(
        call: _Call,
        *,
        stage: Literal["discovery", "capture"],
        query: str,
        candidate_id: str | None = None,
        receipt_prefix: Sequence[dict[str, Any]] = (),
    ) -> dict[str, Any]:
        """Preserve one external failure without turning it into a data gap.

        The caller may continue only when another result in the same Evidence
        lane remains available.  If these diagnostics are the lane's only
        result, ``_execute`` promotes the aggregate to a typed lane failure.
        """

        return {
            "result_state": "tool_failure",
            "failure_scope": f"external_{stage}",
            "query": query,
            "candidate_id": candidate_id,
            "mcp_receipt_chain": [*receipt_prefix, call.receipt],
            "structured_output_projection": _bounded_diagnostic(call.content),
            "tool_failure_is_not_information_gap": True,
            "partial_result_may_continue": True,
            "cell_binding_used": False,
        }

    def _finance(
        self,
        lane_task: ToolLaneTask,
        scope: ResearchRunScope,
        *,
        items: list[dict[str, Any]],
        states: set[str],
        calls: list[_Call],
    ) -> None:
        for request in lane_task.task.fact_requests:
            if "calculation" in request:
                if set(request) != {"calculation"}:
                    raise MCPToolAdapterError("mcp_calculation_request_fields_invalid")
                from sec_agent.research_foundation.source_bound_calculator import parse_calculation, calculation_rows
                calculation = parse_calculation(request["calculation"])
                call = self._call("calculate_research_metric", {"request": calculation.model_dump(mode="json")})
                calls.append(call)
                if call.error or call.content is None:
                    continue
                try:
                    computed = calculation_rows(call.content)
                except ValueError as exc:
                    raise MCPToolAdapterError("mcp_calculation_response_invalid") from exc
                from sec_agent.research_foundation.period_calculations import public_summary
                summary = public_summary(call.content)
                for result in computed:
                    if (result.get("arithmetic_verified") is not True or result.get("numeric_fact_authority") is not False
                            or result.get("result_state") != "non_authoritative_metric" or not result.get("calculation_id")):
                        raise MCPToolAdapterError("mcp_calculation_response_invalid")
                    if summary:
                        result = dict(result,table_summary=summary)
                        summary = {}
                    items.append({**result, "fact_id": result["calculation_id"], "mcp_receipt_chain": [call.receipt], "cell_binding_used": False})
                states.add("deterministic_derived_metric")
                continue
            self._keys(request, _FACT_KEYS, "mcp_fact_request")
            if "selection_mode" not in request:
                raise MCPToolAdapterError(
                    "mcp_fact_selection_mode_required"
                )
            if request.get("selection_mode") not in {
                "exact_period_end",
                "latest_on_or_before",
            }:
                raise MCPToolAdapterError(
                    "mcp_fact_selection_mode_invalid"
                )
            if (
                request.get("selection_mode") == "exact_period_end"
                and not request.get("period_end")
            ):
                raise MCPToolAdapterError(
                    "mcp_fact_exact_period_end_required"
                )
            metric_ids = request.get("metric_ids")
            if metric_ids is None and request.get("metric_id") is not None:
                metric_ids = [request["metric_id"]]
            if not isinstance(metric_ids, Sequence) or isinstance(metric_ids, (str, bytes)):
                raise MCPToolAdapterError("mcp_fact_metric_ids_invalid")
            ticker = request.get('ticker') or self._ticker
            if not ticker:
                raise MCPToolAdapterError('mcp_fact_explicit_ticker_required')
            arguments = {
                "branch_id": lane_task.task.branch_id,
                "run_scope": scope.model_dump(mode="json"),
                "ticker": ticker,
                "metric_ids": list(metric_ids),
                "research_as_of": request.get(
                    "research_as_of", _as_of(lane_task.task.research_as_of)[:10]
                ),
                "granularity": request.get("granularity", self._granularity),
            }
            for key in _FACT_KEYS.difference(
                {"ticker", "metric_id", "metric_ids", "research_as_of", "granularity"}
            ):
                if key in request:
                    arguments[key] = request[key]
            call = self._call(QUERY_COMPANY_FINANCIAL_FACTS_TOOL, arguments)
            calls.append(call)
            if call.error or call.content is None:
                continue
            content = _validated_financial_response(
                content=call.content,
                request_arguments=arguments,
                branch_id=lane_task.task.branch_id,
                run_scope=scope,
            )
            results = content.get("results")
            if not isinstance(results, list):
                raise MCPToolAdapterError("mcp_financial_results_invalid")
            for row in results:
                if not isinstance(row, Mapping):
                    raise MCPToolAdapterError("mcp_financial_result_invalid")
                if row.get("status") == "resolved":
                    for fact in row.get("facts", []):
                        if (
                            not isinstance(fact, Mapping)
                            or fact.get("numeric_fact_authority") is not True
                        ):
                            raise MCPToolAdapterError("mcp_numeric_fact_authority_failed")
                        items.append(
                            {
                                **fact, "fact_id": fact.get("numeric_fact_id"),
                                "result_state": "numeric_fact",
                                "mcp_receipt_chain": [call.receipt],
                                "cell_binding_used": False,
                            }
                        )
                        states.add("numeric_fact")
                elif row.get("status") == "typed_gap":
                    items.append(
                        self._gap(
                            "financial_fact_unresolved", [call.receipt],
                            ticker=row.get("ticker"),
                            metric_id=row.get("metric_id"),
                            typed_gap=row.get("typed_gap"),
                        )
                    )
                    states.add("typed_gap")
                elif row.get("status") == "typed_conflict":
                    items.append(
                        self._conflict(
                            [call.receipt],
                            ticker=row.get("ticker"),
                            metric_id=row.get("metric_id"),
                            typed_conflict=row.get("typed_conflict"),
                        )
                    )
                    states.add("typed_conflict")
                else:
                    raise MCPToolAdapterError("mcp_financial_status_invalid")

    def read_research_method(self, method_id: str = "") -> dict[str, Any]:
        """Read a packaged method through the already-open official MCP client."""
        call = self._call("get_research_method", {"method_id": method_id})
        if call.error or not isinstance(call.content, Mapping):
            raise ValueError("research_method_MCP_read_failed: select a method ID from the catalog")
        return {"method": dict(call.content), "mcp_receipt": dict(call.receipt)}

    def _call(self, name: str, arguments: Mapping[str, Any]) -> _Call:
        if self._portal is None or self._client is None or self._discovery_digest is None:
            raise MCPToolAdapterError("mcp_adapter_not_open")
        args, started = dict(arguments), perf_counter()
        with self._lock:
            self._call_sequence += 1
            call_id = (
                f"mcp:{self._binding.execution_attempt_id}:"
                f"{self._call_sequence:05d}"
            )
        try:
            # Dated web discovery can include several sequential publisher lookups.
            # Keep the ordinary timeout on all other tools and never replay a timed-out call.
            space = (args.get('request') or {}).get('source_space') if name == READ_SOURCE_DOCUMENT_TOOL else None
            timeout = {'history': self._history_timeout, 'web': self._web_timeout}.get(space)
            if timeout:
                result = self._portal.call(self._client.call_tool, name, args, timeout)
            else:
                result = self._portal.call(self._client.call_tool, name, args)
        except Exception as exc:
            diagnostic = {
                "status": "tool_failure",
                "error_code": "mcp_transport_exception",
                "exception_type": type(exc).__name__,
                "retryable": True,
            }
            return _Call(
                content=diagnostic,
                error=True,
                failure_kind="transport",
                receipt={
                    "schema_version": "fin_ia_mcp_tool_call_receipt_v1_0",
                    "call_id": call_id,
                    "tool_name": name,
                    "request_digest": canonical_sha256(args),
                    "output_digest": canonical_sha256(diagnostic),
                    "tool_discovery_digest": self._discovery_digest,
                    "is_error": True,
                    "semantic_tool_failure": False,
                    "failure_kind": "transport",
                    "transport_exception": True,
                    "exception_type": type(exc).__name__,
                    "elapsed_ms": round((perf_counter() - started) * 1_000, 3),
                },
            )
        content = result.structured_content
        if content is not None and not isinstance(content, Mapping):
            output = {
                "status": "tool_failure",
                "error_code": "mcp_structured_content_invalid",
                "returned_type": type(content).__name__,
                "retryable": False,
            }
        else:
            output = dict(content) if isinstance(content, Mapping) else None
        if output is None and bool(result.is_error):
            output = {
                "status": "tool_failure",
                "error_code": "mcp_server_error",
                "content_projection": _mcp_error_content_projection(
                    result.content
                ),
                "retryable": False,
            }
        semantic_tool_failure = bool(
            isinstance(output, Mapping) and output.get("status") == "tool_failure"
        )
        invalid_structured_content = content is not None and not isinstance(
            content, Mapping
        )
        call_error = (
            bool(result.is_error)
            or semantic_tool_failure
            or invalid_structured_content
        )
        failure_kind: Literal[
            "transport",
            "mcp_server_error",
            "semantic_tool_failure",
        ] | None = None
        if bool(result.is_error) or invalid_structured_content:
            failure_kind = "mcp_server_error"
        elif semantic_tool_failure:
            failure_kind = "semantic_tool_failure"
        return _Call(
            content=output,
            error=call_error,
            failure_kind=failure_kind,
            receipt={
                "schema_version": "fin_ia_mcp_tool_call_receipt_v1_0",
                "call_id": call_id,
                "tool_name": name,
                "request_digest": canonical_sha256(args),
                "output_digest": canonical_sha256(output) if output is not None else None,
                "tool_discovery_digest": self._discovery_digest,
                "is_error": bool(result.is_error),
                "semantic_tool_failure": semantic_tool_failure,
                "failure_kind": failure_kind,
                "transport_exception": False,
                "structured_content_invalid": invalid_structured_content,
                "elapsed_ms": round((perf_counter() - started) * 1_000, 3),
            },
        )

    def _failure(
        self, task: ToolLaneTask, started: float, calls: Sequence[_Call], code: str,
        owner: Literal["tool_transport", "s1_tool", "s2_tool"], *,
        retryable: bool = False, exception_type: str | None = None,
        partial_items: Sequence[Mapping[str, Any]] = (),
    ) -> ToolLaneResult:
        failure = ToolFailure(
            code=code, owner_layer=owner, retryable=retryable,
            exception_type=exception_type,
        )
        items = [
            {
                "result_state": "tool_failure", "mcp_receipt": call.receipt,
                "structured_output_projection": (
                    {"successful_method_binding": True,
                     "method_package_digest": canonical_sha256(call.content["method_package"]),
                     "method_content_omitted_from_failure_diagnostic": True}
                    if not call.error and isinstance(call.content, Mapping) and "method_package" in call.content
                    else _bounded_diagnostic(call.content)
                ),
                "call_returned_error": call.error,
                "cell_binding_used": False,
            }
            for call in calls
        ]
        if partial_items:
            items.append(
                {
                    "result_state": "tool_failure",
                    "partial_success_item_count": len(partial_items),
                    "partial_success_projection": _bounded_diagnostic(
                        list(partial_items)
                    ),
                    "partial_success_not_promoted": True,
                    "cell_binding_used": False,
                }
            )
        return self._result(task, started, "tool_failure", {"tool_failure"}, items, failure)

    def _result(
        self, task: ToolLaneTask, started: float, status: str, states: set[str],
        items: list[dict[str, Any]], failure: ToolFailure | None,
    ) -> ToolLaneResult:
        body = {
            "status": status, "result_states": sorted(states), "items": items,
            "failure": failure.model_dump(mode="json") if failure else None,
        }
        request_digest = canonical_sha256(task)
        receipt = RuntimeReceipt(
            receipt_id=(
                f"{task.task.task_id}:{task.lane}:mcp:{request_digest[:24]}"
            ), kind="tool",
            actor=f"{task.lane}_tool", status="failure" if failure else "success",
            request_digest=request_digest,
            output_digest=canonical_sha256(body),
            elapsed_ms=round((perf_counter() - started) * 1_000, 3),
        )
        branch = task.task
        return ToolLaneResult(
            lane=task.lane, task_id=branch.task_id, case_id=branch.case_id,
            branch_id=branch.branch_id, revision=branch.revision,
            research_as_of=branch.research_as_of, snapshot_id=branch.snapshot_id,
            foundation_digest=branch.foundation_digest,
            method_digest=branch.method_digest, plan_digest=branch.plan_digest,
            status=status, result_states=tuple(sorted(states)), items=tuple(items),
            failure=failure, runtime_receipt=receipt,
        )

    @staticmethod
    def _keys(request: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
        unexpected = sorted(set(request).difference(allowed))
        if unexpected:
            raise MCPToolAdapterError(f"{label}_keys_invalid:{','.join(unexpected)}")

    @staticmethod
    def _gap(code: str, receipts: list[dict[str, Any]], **detail: Any) -> dict[str, Any]:
        return {
            "result_state": "typed_gap", "gap_code": code, **detail,
            "mcp_receipt_chain": receipts, "public_information_gap_proved": False,
            "cell_binding_used": False,
        }

    @staticmethod
    def _conflict(receipts: list[dict[str, Any]], **detail: Any) -> dict[str, Any]:
        return {
            "result_state": "typed_conflict",
            **detail,
            "mcp_receipt_chain": receipts,
            "public_information_gap_proved": False,
            "cell_binding_used": False,
        }


def _digest(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _reviewed_row_matches_target(
    row: ReviewedEvidenceIndexRowV1_2,
    target: CompiledReviewedEvidenceTarget,
) -> bool:
    """Repeat the compiler's public target contract at the MCP postfilter."""

    authority_ok = (
        row.authority_tier == "primary"
        if target.minimum_authority_tier == "primary"
        else row.authority_tier in {"reviewed", "primary"}
    )
    return bool(
        row.metadata_state == "complete"
        and row.case_key == target.case_key
        and target.coverage_obligation_id
        in row.minimum_route_eligible_branch_ids
        and row.source_family_ref == target.source_family_ref
        and (
            not target.entity_refs
            or set(target.entity_refs).intersection(row.entity_ids)
        )
        and (
            not target.period_intents
            or set(target.period_intents).intersection(row.period_refs)
        )
        and set(target.topic_refs).intersection(row.topic_refs)
        and (
            not target.evidence_role_refs
            or row.evidence_role in target.evidence_role_refs
        )
        and authority_ok
    )


def _validated_financial_response(
    *,
    content: Mapping[str, Any],
    request_arguments: Mapping[str, Any],
    branch_id: str,
    run_scope: ResearchRunScope,
) -> dict[str, Any]:
    """Rebind an MCP S2 response to the exact request before exposing facts.

    MCP structured output proves shape, not that a cached, substituted, or
    otherwise stale response belongs to this call.  Revalidating the canonical
    digest and the query/fact identities here keeps period authority at the S2
    boundary rather than trusting transport success.
    """

    claimed_digest = content.get("query_digest")
    unsigned = {
        key: value for key, value in content.items() if key != "query_digest"
    }
    if (
        not isinstance(claimed_digest, str)
        or claimed_digest != canonical_sha256(unsigned)
    ):
        raise MCPToolAdapterError(
            "mcp_financial_response_digest_invalid"
        )
    query_fields = {
        field: request_arguments[field]
        for field in CompanyFinancialFactQuery.model_fields
        if field in request_arguments
    }
    try:
        expected_query = CompanyFinancialFactQuery.model_validate(query_fields)
        response = CompanyFinancialFactQueryResult.model_validate(content)
    except ValueError as exc:
        raise MCPToolAdapterError(
            "mcp_financial_response_contract_invalid"
        ) from exc
    if response.query != expected_query:
        raise MCPToolAdapterError(
            "mcp_financial_response_query_binding_mismatch"
        )
    if (
        response.branch_id != branch_id
        or response.run_scope_digest != run_scope.run_scope_digest
    ):
        raise MCPToolAdapterError(
            "mcp_financial_response_scope_binding_mismatch"
        )
    if tuple(row.metric_id for row in response.results) != expected_query.metric_ids:
        raise MCPToolAdapterError(
            "mcp_financial_response_metric_binding_mismatch"
        )

    query_as_of = expected_query.research_as_of
    requested_period_end = expected_query.period_end or query_as_of
    requested_fiscal_years = set(expected_query.fiscal_years)
    allowed_period_roles = {
        "quarter_discrete": {"quarter_discrete"},
        "fiscal_ytd": {"fiscal_ytd"},
        "fiscal_year": {"fiscal_year"},
        "instant": {"instant"},
        "quarter": {"quarter_discrete"},
        "quarter_and_fiscal_year": {
            "quarter_discrete",
            "fiscal_ytd",
            "fiscal_year",
            "instant",
        },
    }[expected_query.granularity]
    for row in response.results:
        if row.ticker != expected_query.ticker:
            raise MCPToolAdapterError(
                "mcp_financial_response_ticker_binding_mismatch"
            )
        for fact in row.facts:
            if (
                fact.ticker != expected_query.ticker
                or fact.metric_id != row.metric_id
                or fact.fact_request_id != row.fact_request_id
                or _iso_date(fact.research_as_of, "fact_research_as_of")
                != query_as_of
            ):
                raise MCPToolAdapterError(
                    "mcp_financial_fact_identity_binding_mismatch"
                )
            if fact.period_role not in allowed_period_roles:
                raise MCPToolAdapterError(
                    "mcp_financial_fact_granularity_binding_mismatch"
                )
            if (
                expected_query.unit_family is not None
                and fact.unit_family != expected_query.unit_family
            ):
                raise MCPToolAdapterError(
                    "mcp_financial_fact_unit_family_binding_mismatch"
                )
            fact_period_end = _iso_date(fact.period_end, "fact_period_end")
            if expected_query.selection_mode == "exact_period_end":
                if fact_period_end != requested_period_end:
                    raise MCPToolAdapterError(
                        "mcp_financial_fact_exact_period_binding_mismatch"
                    )
            elif fact_period_end > requested_period_end:
                raise MCPToolAdapterError(
                    "mcp_financial_fact_latest_period_binding_mismatch"
                )
            if fact_period_end > query_as_of:
                raise MCPToolAdapterError(
                    "mcp_financial_fact_period_after_research_as_of"
                )
            if (
                expected_query.period_start is not None
                and fact.period_start is not None
                and _iso_date(fact.period_start, "fact_period_start")
                < expected_query.period_start
            ):
                raise MCPToolAdapterError(
                    "mcp_financial_fact_start_period_binding_mismatch"
                )
            if (
                requested_fiscal_years
                and fact.fiscal_year not in requested_fiscal_years
            ):
                raise MCPToolAdapterError(
                    "mcp_financial_fact_fiscal_year_binding_mismatch"
                )
            if _iso_date(fact.accepted_at, "fact_accepted_at") > query_as_of:
                raise MCPToolAdapterError(
                    "mcp_financial_fact_after_research_as_of"
                )
    return response.model_dump(mode="json")


def _iso_date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise MCPToolAdapterError(f"mcp_{label}_invalid") from exc


def _bounded_diagnostic(value: Any, *, depth: int = 0) -> Any:
    """Keep a bounded structured failure projection for same-stage diagnosis."""

    if depth >= 6:
        return "[depth-truncated]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:2_000]
    if isinstance(value, Mapping):
        return {
            str(key): _bounded_diagnostic(item, depth=depth + 1)
            for key, item in list(sorted(value.items(), key=lambda row: str(row[0])))[:32]
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [
            _bounded_diagnostic(item, depth=depth + 1)
            for item in list(value)[:16]
        ]
    return str(value)[:2_000]


def _mcp_error_content_projection(value: Any) -> Any:
    blocks: list[Any] = []
    if isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        source = list(value)[:8]
    else:
        source = [value]
    for block in source:
        if hasattr(block, "model_dump"):
            try:
                blocks.append(block.model_dump(mode="json"))
                continue
            except Exception:
                pass
        if isinstance(block, Mapping):
            blocks.append(dict(block))
        elif block is None:
            blocks.append(None)
        else:
            blocks.append(
                {
                    "content_type": type(block).__name__,
                    "bounded_text": str(block)[:2_000],
                }
            )
    return _bounded_diagnostic(blocks)


def _as_of(value: Any) -> str:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MCPToolAdapterError("mcp_research_as_of_timezone_required")
    return parsed.isoformat()


__all__ = [
    "MCPGraphRunComposition",
    "MCPRunBinding",
    "MCPToolAdapterError",
    "MCPToolLaneAdapter",
    'compose_mcp_graph_run',
]
