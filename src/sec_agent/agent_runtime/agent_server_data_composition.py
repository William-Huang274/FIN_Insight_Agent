"""Open validated data sources for a configured research task."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
from typing import Any

from sec_agent.research_foundation.contracts import (
    load_research_graph_foundation,
)
from sec_agent.research_foundation.data_ports import (
    CurrentReviewedEvidenceReader,
    ExistingS2FinancialFactReader,
    StructuredLocalKnowledgeReader,
)
from sec_agent.research_foundation.external_sources import (
    ExternalCaptureRequest,
    ExternalSourceDiscovery,
    ExternalSourceError,
)
from sec_agent.research_foundation.frozen_external_candidate_pack import (
    FrozenExternalCandidatePack,
    FrozenExternalCandidatePackProvider,
    FrozenFirstExternalSourceCapture,
)
from sec_agent.research_foundation.mcp_server import (
    FoundationMethodReader,
    ResearchDataMCPDependencies,
    build_research_data_mcp_server,
)

from .capability_inventory import (
    build_current_capability_inventory,
    build_current_host_owned_baseline_source_plan,
    load_physical_route_catalog,
)
from .data_access_policy import load_owner_data_gate_decision
from .research_graph_contracts import CaseFoundationBinding
from .research_graph import ResearchGraphDependencies
from .research_mcp_tools import (
    MCPToolLaneAdapter,
    compose_mcp_graph_run,
)
from .reviewed_evidence_inventory import (
    load_executable_reviewed_evidence_index_v1_2,
    load_owner_approved_reviewed_case,
)
from .source_family_compiler import (
    HostOwnedBaselineSourcePlan,
    SourceFamilyCompiler,
)
from .planner_tool_capabilities import derive_planner_tool_capabilities


APPROVED_DATA_SNAPSHOT_ID = (
    "dell-owner-data-gate-739df0f5d2880af8e27a08b5f9e31e10"
)
APPROVED_RESEARCH_AS_OF = "2026-09-02T00:00:00Z"


def task_research_as_of(environment):
    """A task cutoff is separate from frozen historical inventory dates."""
    value = environment.get('FINSIGHT_RESEARCH_AS_OF', APPROVED_RESEARCH_AS_OF)
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed > datetime.now(timezone.utc):
        raise ValueError('research_as_of_timezone_or_future_invalid')
    return parsed.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

_ENV_PATHS = {
    "s1_nodes": "FINSIGHT_DELL_S1_NODES_PATH",
    "reviewed_base": "FINSIGHT_DELL_REVIEWED_BASE_PACK_PATH",
    "reviewed_overlay": "FINSIGHT_DELL_REVIEWED_OVERLAY_PATH",
    "s2_result": "FINSIGHT_DELL_S2_RESULT_PATH",
    "s2_mart": "FINSIGHT_COMPANY_FINANCIAL_FACT_MART_PATH",
    "external_manifest": "FINSIGHT_DELL_EXTERNAL_MANIFEST_PATH",
}


class ApprovedDataCompositionError(RuntimeError):
    """The exact approved data plane cannot be safely composed."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _NoLiveExternalCapture:
    async def capture(self, _request: ExternalCaptureRequest) -> Any:
        raise ExternalSourceError("live_external_capture_not_authorized")


def _required_file_environment(name: str, environment: Mapping[str, str]) -> Path:
    value = environment.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ApprovedDataCompositionError(
            f"approved_data_path_environment_missing:{name}"
        )
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ApprovedDataCompositionError(
            f"approved_data_path_unavailable:{name}"
        ) from exc
    if not path.is_file():
        raise ApprovedDataCompositionError(
            f"approved_data_path_not_file:{name}"
        )
    return path


def _repository_root(environment: Mapping[str, str]) -> Path:
    value = environment.get("FIN_REPO_ROOT")
    if not isinstance(value, str) or not value.strip():
        raise ApprovedDataCompositionError("approved_repository_root_missing")
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ApprovedDataCompositionError(
            "approved_repository_root_unavailable"
        ) from exc
    if not root.is_dir():
        raise ApprovedDataCompositionError("approved_repository_root_not_directory")
    return root


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _model_execution_not_authorized(*_args: Any, **_kwargs: Any) -> Any:
    raise ApprovedDataCompositionError("model_execution_not_authorized")


@dataclass(frozen=True)
class ApprovedDataComposition:
    dependencies: ResearchGraphDependencies
    foundation_binding: CaseFoundationBinding
    baseline_source_plan: HostOwnedBaselineSourcePlan | None
    source_route_catalog: dict[str, Any]
    decision_digest: str
    inventory_snapshot_digest: str
    source_route_catalog_digest: str
    reviewed_evidence_count: int
    s2_observation_count: int
    external_route_count: int
    local_candidate_count: int
    reviewed_topic_refs_by_branch: dict[str, tuple[str, ...]]
    mcp_server: Any = None
    model_calls_authorized: bool = False
    network_calls_authorized: bool = False
    paid_calls_authorized: bool = False
    method_reader: Any = None
    restore_source_observations: Any = None
    source_spaces: tuple[str, ...] | None = None
    access_check: Any = None


def compose_document_reader(env, fallback, *, source_read_enabled, live_web_read_enabled, vision_api_key=None, web_reader=None):
    """Use the same scoped uploads, live web and published-library readers in both data compositions."""
    source_reader = fallback
    if live_web_read_enabled:
        if not source_read_enabled:
            raise ApprovedDataCompositionError("live_web_requires_source_read_capability")
        if web_reader is None:
            from sec_agent.research_foundation.external_sources import (
                ExaHostedMCPProvider, ExaHostedMCPPageFetcher, ExternalSourceCapture,
                PublicURLGuard, StaticHTTPPageFetcher,
            )
            from sec_agent.research_foundation.web_source_navigation import WebSourceReader
            guard = PublicURLGuard()
            live_capture = ExternalSourceCapture(guard=guard, static_fetcher=StaticHTTPPageFetcher(guard=guard),
                hosted_fetcher=ExaHostedMCPPageFetcher(guard=guard, max_characters=200000))
            if env.get("FINSIGHT_TASK_ATTACHMENTS_ROOT") and env.get("FINSIGHT_TASK_THREAD_ID"):
                from sec_agent.research_foundation.source_capture_cache import ScopedSourceCaptureCache
                live_capture = ScopedSourceCaptureCache(
                    root=Path(env["FINSIGHT_TASK_ATTACHMENTS_ROOT"]) / "public-source-cache",
                    thread_id=env["FINSIGHT_TASK_THREAD_ID"], capture=live_capture, guard=guard)
            web_reader = WebSourceReader(
                discovery=ExternalSourceDiscovery(primary=ExaHostedMCPProvider()),
                capture=live_capture)

        async def source_reader(*, request, branch_id, run_scope):
            if request.source_space == "web":
                return await web_reader(request=request, branch_id=branch_id, run_scope=run_scope)
            import inspect
            value = fallback(request=request, branch_id=branch_id, run_scope=run_scope)
            return await value if inspect.isawaitable(value) else value

    if source_read_enabled and env.get("FINSIGHT_TASK_THREAD_ID") and env.get("FINSIGHT_TASK_ATTACHMENTS_ROOT"):
        from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
        from sec_agent.research_foundation.vision_reader import task_vision_reader
        from .report_session import session_audit_sinks
        from sec_agent.research_foundation.task_asset_updates import task_asset_view
        attachment_store = task_asset_view(env)
        original_source_reader = source_reader
        vision = None
        if env.get("FINSIGHT_TASK_VISION_ENABLED") == "1":
            public_audit, _ = session_audit_sinks(Path(env["FINSIGHT_TASK_AUDIT_ROOT"]) / env["FINSIGHT_TASK_THREAD_ID"] / env["FINSIGHT_TASK_RUN_ID"])
            vision = task_vision_reader(api_key=vision_api_key.get_secret_value() if vision_api_key is not None else env["DEEPSEEK_API_KEY"],
                public_sink=public_audit)
        async def source_reader(*, request, branch_id, run_scope):
            if request.source_space == "uploads":
                return await attachment_store.read(thread_id=env["FINSIGHT_TASK_THREAD_ID"], request=request, vision_reader=vision)
            value = original_source_reader(request=request, branch_id=branch_id, run_scope=run_scope)
            import inspect
            return await value if inspect.isawaitable(value) else value

    if source_read_enabled and env.get('FINSIGHT_RESEARCH_LIBRARY_PATH'):
        from sec_agent.research_foundation.research_library import ResearchLibrary
        library = ResearchLibrary(env['FINSIGHT_RESEARCH_LIBRARY_PATH'],retrieval_environment=env)
        pre_library_reader = source_reader
        async def source_reader(*, request, branch_id, run_scope):
            if request.source_space == 'library':
                if branch_id not in run_scope.selected_branch_ids:
                    raise ValueError('library_branch_outside_run_scope')
                from zoneinfo import ZoneInfo
                # Library publication/period fields are calendar dates.
                # Preserve the host's declared research calendar instead of
                # moving an Asia/Shanghai research day back when UTC-normalized.
                calendar=ZoneInfo(env.get('FINSIGHT_RESEARCH_DATE_TIMEZONE','UTC'))
                return library.navigate(request, run_scope.research_as_of.astimezone(calendar).date().isoformat())
            value = pre_library_reader(request=request, branch_id=branch_id, run_scope=run_scope)
            import inspect
            return await value if inspect.isawaitable(value) else value
    return source_reader


@contextmanager
def open_approved_data_composition(
    *,
    run_invocation_id: str,
    environment: Mapping[str, str] | None = None,
    source_read_enabled: bool = False,
    live_web_read_enabled: bool = False,
    case_artifacts: Any = None,
    role_method_reader: Any = None,
    vision_api_key=None,
    restored_observations=(),
) -> Iterator[ApprovedDataComposition]:
    """Open the exact Owner-approved data readers behind one MCP lifecycle."""

    if not isinstance(run_invocation_id, str) or not run_invocation_id.strip():
        raise ApprovedDataCompositionError("run_invocation_id_required")
    env = os.environ if environment is None else environment
    root = _repository_root(env)
    paths = {
        label: _required_file_environment(name, env)
        for label, name in _ENV_PATHS.items()
    }
    # Preserve signed data bindings independently from product configuration.
    # Public templates are not substitutes for a verified dataset manifest.
    resource_root = env.get("FINSIGHT_RESEARCH_RESOURCES_ROOT")
    if not resource_root:
        raise ApprovedDataCompositionError("research_resources_directory_required")
    config_root = Path(resource_root).resolve(strict=True)
    foundation_path = config_root / "foundation.json"
    physical_catalog_path = config_root / "source-routes.json"
    enrichment_path = config_root / "reviewed-evidence.json"
    owner_decision_path = config_root / "access-policy.json"

    try:
        decision = load_owner_data_gate_decision(owner_decision_path)
        catalog = load_physical_route_catalog(
            physical_catalog_path,
            expected_file_sha256=decision.bound_inputs.physical_catalog_sha256,
            expected_catalog_digest=decision.bound_inputs.physical_catalog_digest,
        )
        if _file_sha256(foundation_path) != catalog.foundation_digest:
            raise ApprovedDataCompositionError(
                "approved_foundation_file_sha256_mismatch"
            )
        foundation = load_research_graph_foundation(foundation_path)
        if catalog.research_as_of != APPROVED_RESEARCH_AS_OF[:10]:
            raise ApprovedDataCompositionError(
                "approved_research_as_of_catalog_mismatch"
            )
        from sec_agent.research_foundation.project_asset_access import task_access_check
        source_access_check = task_access_check(env)
        if source_access_check:
            source_access_check()
        planner_capabilities = derive_planner_tool_capabilities(
            sqlite_path=paths["s2_mart"],
            expected_mart_sha256=decision.bound_inputs.s2_mart_sha256,
            snapshot_id=APPROVED_DATA_SNAPSHOT_ID,
            include_runtime_derivatives=False,
        )
        reviewed_index = load_executable_reviewed_evidence_index_v1_2(
            config_path=enrichment_path,
            base_pack_path=paths["reviewed_base"],
            overlay_path=paths["reviewed_overlay"],
            physical_catalog_path=physical_catalog_path,
            owner_decision=decision,
        )
        inventory = build_current_capability_inventory(
            physical_catalog_path=physical_catalog_path,
            expected_physical_catalog_sha256=(
                decision.bound_inputs.physical_catalog_sha256
            ),
            foundation_source_families=tuple(
                row.model_dump(mode="json") for row in foundation.source_families
            ),
            foundation_question_branches=tuple(
                row.model_dump(mode="json")
                for row in foundation.question_branches
            ),
            local_nodes_path=paths["s1_nodes"],
            external_manifest_path=paths["external_manifest"],
            s2_result_path=paths["s2_result"],
            expected_s2_result_sha256=decision.bound_inputs.s2_result_sha256,
            planner_capabilities=planner_capabilities,
            reviewed_index=reviewed_index,
            snapshot_id=APPROVED_DATA_SNAPSHOT_ID,
            owner_data_gate_decision=decision,
        )
        baseline = build_current_host_owned_baseline_source_plan(
            inventory=inventory,
            owner_data_gate_decision=decision,
        )
        compiler = SourceFamilyCompiler(inventory=inventory, baseline=baseline)
        source_route_catalog = compiler.provider_route_catalog()
        # Keep the approved physical inventory identity bound to its captured
        # metric definitions. Runtime derived capabilities have their own digest
        # and do not rewrite old source inventories or report checkpoints.
        runtime_mart = paths['s2_mart']
        runtime_mart_digest = decision.bound_inputs.s2_mart_sha256
        if env.get('FINSIGHT_RESEARCH_FACT_MART_PATH'):
            runtime_mart = _required_file_environment('FINSIGHT_RESEARCH_FACT_MART_PATH', env)
            runtime_mart_digest = _file_sha256(runtime_mart)
        if env.get('FINSIGHT_TASK_ATTACHMENTS_ROOT') and env.get('FINSIGHT_TASK_THREAD_ID'):
            from sec_agent.research_foundation.project_financial_facts import task_financial_snapshot
            from sec_agent.research_foundation.task_asset_updates import task_asset_view
            selected = task_financial_snapshot(env['FINSIGHT_TASK_ATTACHMENTS_ROOT'], task_asset_view(env).financial_scope)
            if selected is not None:
                runtime_mart, financial_binding = selected
                runtime_mart_digest = financial_binding['mart_sha256']
        from sec_agent.research_foundation.project_asset_access import task_access_check
        source_access_check = task_access_check(env)
        if source_access_check:
            source_access_check()
        planner_capabilities = derive_planner_tool_capabilities(
            sqlite_path=runtime_mart,
            expected_mart_sha256=runtime_mart_digest,
            snapshot_id=APPROVED_DATA_SNAPSHOT_ID,
        )
        branch_ids = tuple(row.branch_id for row in foundation.question_branches)
        from .current_research_contract import bind_current_foundation
        runtime_foundation = bind_current_foundation(foundation, env, root)
        runtime_snapshot = APPROVED_DATA_SNAPSHOT_ID
        if runtime_foundation is not foundation:
            library_digest = ''
            if env.get('FINSIGHT_RESEARCH_LIBRARY_PATH'):
                from sec_agent.research_foundation.research_library import open_library
                library_digest = open_library(env['FINSIGHT_RESEARCH_LIBRARY_PATH']).manifest['sha256']
            runtime_snapshot = 'research-data:' + sha256(
                (inventory.inventory_snapshot_digest + runtime_mart_digest + library_digest).encode()).hexdigest()
        graph_run = compose_mcp_graph_run(
            runtime_foundation,
            branch_ids=branch_ids,
            research_as_of=task_research_as_of(env),
            snapshot_id=runtime_snapshot,
            execution_attempt_id=run_invocation_id.strip(),
        )
        reviewed_case = load_owner_approved_reviewed_case(
            config_path=enrichment_path,
            base_pack_path=paths["reviewed_base"],
            overlay_path=paths["reviewed_overlay"],
            physical_catalog_path=physical_catalog_path,
            owner_decision=decision,
        )
        reviewed_reader = CurrentReviewedEvidenceReader(
            case_reader=lambda _case_key: reviewed_case
        )
        from sec_agent.research_foundation.public_library import library_path
        public_nodes = library_path(env['FINSIGHT_TASK_ATTACHMENTS_ROOT']) if env.get('FINSIGHT_TASK_ATTACHMENTS_ROOT') else None
        nodes_path = public_nodes if public_nodes and public_nodes.is_file() else paths['s1_nodes']
        node_digest = _file_sha256(nodes_path) if nodes_path != paths['s1_nodes'] else catalog.local_nodes_sha256
        if nodes_path != paths['s1_nodes']:
            with nodes_path.open(encoding='utf-8') as source_stream:
                node_count = sum(1 for _ in source_stream)
        else:
            node_count = catalog.expected_physical_node_count
        local_reader = StructuredLocalKnowledgeReader(
            nodes_path=nodes_path,
            expected_sha256=node_digest,
            expected_node_count=node_count,
            research_as_of=date.fromisoformat(task_research_as_of(env)[:10]),
            allowed_branch_ids=branch_ids,
        )
        fact_reader = ExistingS2FinancialFactReader(
            runtime_mart,
            expected_sha256=runtime_mart_digest,
        )
        external_pack = FrozenExternalCandidatePack.load(
            paths["external_manifest"],
            expected_sha256=catalog.external_manifest_sha256,
        )
        if (
            external_pack.case_id != foundation.case_identity.case_id
            or external_pack.manifest_digest != catalog.external_manifest_digest
            or external_pack.source_research_as_of
            != APPROVED_RESEARCH_AS_OF
        ):
            raise ApprovedDataCompositionError(
                "approved_external_pack_binding_mismatch"
            )
        discovery = ExternalSourceDiscovery(
            primary=FrozenExternalCandidatePackProvider(external_pack)
        )
        capture = FrozenFirstExternalSourceCapture(
            pack=external_pack,
            fallback=_NoLiveExternalCapture(),  # type: ignore[arg-type]
        )
        source_reader = local_reader.read_source_document if source_read_enabled else None
        source_reader = compose_document_reader(env, source_reader, source_read_enabled=source_read_enabled,
                                                live_web_read_enabled=live_web_read_enabled, vision_api_key=vision_api_key)

        from sec_agent.research_foundation.source_bound_calculator import ObservedSourceRegistry
        source_registry = ObservedSourceRegistry(restored_observations)
        server = build_research_data_mcp_server(
            ResearchDataMCPDependencies(
                method_reader=FoundationMethodReader(runtime_foundation),
                local_knowledge_reader=local_reader,
                reviewed_evidence_search_reader=reviewed_reader.search,
                reviewed_evidence_reader=reviewed_reader,
                financial_fact_reader=fact_reader,
                external_discovery=discovery,
                external_capture=capture,  # type: ignore[arg-type]
                source_document_reader=source_reader,
                case_artifacts=case_artifacts,
                source_registry=source_registry,
            ), role_method_reader=role_method_reader, source_access_check=source_access_check,
        )
    except ApprovedDataCompositionError:
        raise
    except Exception as exc:
        raise ApprovedDataCompositionError(
            "approved_data_composition_validation_failed"
        ) from exc

    adapter = MCPToolLaneAdapter(
        server,
        run_binding=graph_run.mcp_run_binding,
        source_family_compiler=compiler,
        source_read_enabled=source_read_enabled,
        subject_ticker=None if runtime_foundation is not foundation else foundation.case_identity.subject_ticker,
    )
    try:
        with adapter as opened_adapter:
            dependencies = ResearchGraphDependencies(
                foundation_binder=graph_run.foundation_binder,
                planner_tool_capabilities=planner_capabilities.model_dump(
                    mode="json"
                ),
                planner_source_route_catalog=source_route_catalog,
                planner_agent=_model_execution_not_authorized,
                evidence_tool=opened_adapter.evidence_tool,
                finance_tool=opened_adapter.finance_tool,
                specialist_agent=_model_execution_not_authorized,
                counter_agent=_model_execution_not_authorized,
                lead_agent=_model_execution_not_authorized,
            )
            yield ApprovedDataComposition(
                dependencies=dependencies,
                foundation_binding=graph_run.foundation_binding,
                baseline_source_plan=baseline,
                source_route_catalog=source_route_catalog,
                decision_digest=decision.decision_digest,
                inventory_snapshot_digest=inventory.inventory_snapshot_digest,
                source_route_catalog_digest=source_route_catalog["catalog_digest"],
                reviewed_evidence_count=inventory.reviewed_evidence_count,
                s2_observation_count=inventory.s2_observation_count,
                external_route_count=inventory.external_object_count,
                local_candidate_count=inventory.local_candidate_count,
                mcp_server=server,
                method_reader=opened_adapter.read_research_method,
                restore_source_observations=source_registry.restore,
                network_calls_authorized=live_web_read_enabled,
                reviewed_topic_refs_by_branch={
                    branch_id: tuple(
                        sorted(
                            {
                                topic_ref
                                for row in reviewed_index.rows
                                if branch_id in row.coverage_obligation_ids
                                for topic_ref in row.topic_refs
                            }
                        )
                    )
                    for branch_id in graph_run.foundation_binding.required_branch_ids
                },
            )
    except ApprovedDataCompositionError:
        raise
    except Exception:
        raise


__all__ = [
    "APPROVED_DATA_SNAPSHOT_ID",
    "APPROVED_RESEARCH_AS_OF",
    "ApprovedDataComposition",
    "ApprovedDataCompositionError",
    'open_approved_data_composition',
]
