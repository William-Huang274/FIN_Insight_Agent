from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
import inspect
from typing import Annotated, Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field, ValidationError

from sec_agent.research.finance_tool_contract import (
    READ_NUMERIC_FACTS_TOOL,
    READ_REVIEWED_EVIDENCE_TOOL,
)

from .contracts import (
    ResearchGraphFoundation,
    ResearchMethodBinding,
    ResearchRunScope,
    bind_research_method,
    load_research_graph_foundation,
)
from .external_sources import (
    CaptureReceipt,
    DiscoveryReceipt,
    ExternalCaptureRequest,
    ExternalSearchRequest,
    ExternalSourceCapture,
    ExternalSourceDiscovery,
)
from .data_ports import (
    CompanyFinancialFactQuery,
    CompanyFinancialFactQueryResult,
    LocalKnowledgeReadResult,
    LocalKnowledgeScope,
    ReviewedEvidenceReadResult,
    ReviewedEvidenceSearchResult,
)
from .source_document_navigation import SourceDocumentRequest, SourceDocumentResult, SourceDocumentToolRequest


# Published tool ID retained so saved calls and method bindings remain valid.
GET_RESEARCH_METHOD_TOOL = "get_research_source_binding"
SEARCH_LOCAL_KNOWLEDGE_TOOL = "search_local_knowledge"
SEARCH_REVIEWED_EVIDENCE_TOOL = "search_reviewed_evidence"
READ_REVIEWED_EVIDENCE_BY_ID_TOOL = "read_reviewed_evidence"
QUERY_COMPANY_FINANCIAL_FACTS_TOOL = "query_company_financial_facts"
SEARCH_EXTERNAL_SOURCES_TOOL = "search_external_sources"
CAPTURE_EXTERNAL_SOURCE_TOOL = "capture_external_source"
READ_SOURCE_DOCUMENT_TOOL = "read_source_document"


class MethodReader(Protocol):
    def __call__(
        self,
        *,
        branch_ids: Sequence[str],
        research_as_of: datetime,
        data_snapshot_id: str,
        execution_attempt_id: str,
        source_policy: str,
    ) -> ResearchMethodBinding | Awaitable[ResearchMethodBinding]: ...


class LocalKnowledgeReader(Protocol):
    def __call__(
        self,
        *,
        query: str,
        branch_id: str,
        limit: int,
        run_scope: ResearchRunScope,
        retrieval_scope: LocalKnowledgeScope,
    ) -> LocalKnowledgeReadResult | Awaitable[LocalKnowledgeReadResult]: ...


class CellReader(Protocol):
    def __call__(
        self, *, cell_id: str
    ) -> Mapping[str, Any] | Awaitable[Mapping[str, Any]]: ...


class EvidenceReader(Protocol):
    def __call__(
        self,
        *,
        evidence_ids: Sequence[str],
        branch_id: str,
        run_scope: ResearchRunScope,
    ) -> ReviewedEvidenceReadResult | Awaitable[ReviewedEvidenceReadResult]: ...


class EvidenceSearchReader(Protocol):
    def __call__(
        self,
        *,
        query: str,
        branch_id: str,
        limit: int,
        run_scope: ResearchRunScope,
    ) -> ReviewedEvidenceSearchResult | Awaitable[ReviewedEvidenceSearchResult]: ...


class FinancialFactReader(Protocol):
    def __call__(
        self,
        *,
        request: CompanyFinancialFactQuery,
        branch_id: str,
        run_scope: ResearchRunScope,
    ) -> CompanyFinancialFactQueryResult | Awaitable[CompanyFinancialFactQueryResult]: ...


@dataclass(frozen=True)
class FoundationMethodReader:
    """Adapter from the frozen foundation contract to an MCP method port."""

    foundation: ResearchGraphFoundation

    @classmethod
    def from_default_contract(cls) -> "FoundationMethodReader":
        return cls(
            foundation=load_research_graph_foundation()
        )

    def __call__(
        self,
        *,
        branch_ids: Sequence[str],
        research_as_of: datetime,
        data_snapshot_id: str,
        execution_attempt_id: str,
        source_policy: str,
    ) -> ResearchMethodBinding:
        if source_policy != "frozen_local_reviewed_plus_public_web_locator_only":
            raise ValueError("research_source_policy_invalid")
        return bind_research_method(
            self.foundation,
            branch_ids,
            research_as_of=research_as_of,
            data_snapshot_id=data_snapshot_id,
            execution_attempt_id=execution_attempt_id,
            source_policy="frozen_local_reviewed_plus_public_web_locator_only",
        )


@dataclass(frozen=True)
class ResearchDataMCPDependencies:
    """Ports supplied by FIN domain services; this module owns transport only."""

    method_reader: MethodReader
    local_knowledge_reader: LocalKnowledgeReader | None = None
    reviewed_evidence_search_reader: EvidenceSearchReader | None = None
    reviewed_evidence_reader: EvidenceReader | None = None
    financial_fact_reader: FinancialFactReader | None = None
    external_discovery: ExternalSourceDiscovery | None = None
    external_capture: ExternalSourceCapture | None = None
    legacy_reviewed_evidence_cell_reader: CellReader | None = None
    legacy_numeric_fact_cell_reader: CellReader | None = None
    source_document_reader: Callable[..., Any] | None = None
    # Only a trusted review/report composition supplies a frozen case bundle.
    # Existing single-branch servers do not acquire cross-paper tools by default.
    case_artifacts: Any | None = None
    # Host-restored native task observations; never accepted from model input.
    restored_observations: Sequence[Mapping[str, Any]] = ()
    source_registry: Any | None = None


def build_research_data_mcp_server(
    dependencies: ResearchDataMCPDependencies,
    *, role_method_reader=None, source_access_check=None, source_guidance='',
) -> Any:
    """Build the thin MCP v2 surface for the active research composition.

    Evidence admission, NumericFact authority and local knowledge ranking remain in
    the injected FIN services. External discovery and capture return candidates,
    never writer-citable Evidence.
    """

    try:
        from mcp.server import MCPServer
    except ImportError as exc:  # pragma: no cover - optional dependency guard
        raise RuntimeError("mcp_v2_dependency_missing") from exc

    async def check_project_access(context, call_next):
        if context.method == 'tools/call' and source_access_check:
            import asyncio
            from .project_asset_access import ProjectAssetUnavailable
            try:
                await asyncio.to_thread(source_access_check)
            except ProjectAssetUnavailable as exc:
                from mcp_types import CallToolResult, TextContent
                return CallToolResult(isError=True, content=[TextContent(text=str(exc))])
        return await call_next(context)

    server = MCPServer(
        middleware=[check_project_access] if source_access_check else [],
        name="fin-insight-research-data",
        title="FIN Insight Research Data",
        version="0.1.0",
        instructions=(
            ("Read only the injected case's submitted workpapers with the case artifact tools; those tools allow "
             "cross-paper review within this case. Other data tools still require their bound branch and run scope. "
             if dependencies.case_artifacts is not None else "Use only the active question branch. ") +
            "Retrieval and captured-source "
            "candidates are not Evidence. Read reviewed Evidence or NumericFacts "
            "through their typed tools; when source reading is enabled, exact "
            "SourceBoundPassages can support explicitly non-S2 statements, not "
            "Evidence admission or authoritative financial numbers. Cell-bound "
            "tools are legacy compatibility only."
        ),
    )
    # Source projection of this composition's successful data/calculator responses.
    # No new store/admission: the typed SQL result remains the authority and is
    # already persisted in the agent's native ToolMessages. A new composition
    # restores the SAME trusted author notebook as the graph (or its case
    # archive); previously observed originals need no re-query. Never accept
    # a model-supplied number as an observed fact.
    from .source_bound_calculator import ObservedSourceRegistry, register_source_calculator_tool
    source_registry = dependencies.source_registry or ObservedSourceRegistry()
    source_registry.restore(dependencies.restored_observations)

    def remember_sources(tool_name, result):
        body = result if isinstance(result, dict) else result.model_dump(mode="json")
        source_registry.remember(tool_name, body)
        return result

    def when_available(port, **kwargs):
        # Do not advertise archived data operations to tasks without these readers.
        return server.tool(**kwargs) if port is not None else lambda fn: fn

    @server.tool(name="get_research_method",
        description="Read research teaching resources. Empty method_id lists the catalog and section titles; select a method_id and optional exact section title. Methods are not evidence or extra permissions.",
        structured_output=True)
    def read_role_method(method_id: str = "", section: str = "") -> dict[str, Any]:
        from .research_methods import get_research_method, select_method_section
        return select_method_section((role_method_reader or get_research_method)(method_id), section)

    @server.tool(
        name=GET_RESEARCH_METHOD_TOOL,
        description=(
            "Read the answer-free task method, formula contracts and "
            "source boundaries for selected branches."
        ),
        structured_output=True,
    )
    async def get_case_method_binding(
        branch_ids: list[str],
        research_as_of: datetime,
        data_snapshot_id: str,
        execution_attempt_id: str,
        source_policy: Literal[
            "frozen_local_reviewed_plus_public_web_locator_only"
        ] = "frozen_local_reviewed_plus_public_web_locator_only",
    ) -> ResearchMethodBinding:
        return await _invoke_model(
            dependencies.method_reader,
            ResearchMethodBinding,
            branch_ids=tuple(branch_ids),
            research_as_of=research_as_of,
            data_snapshot_id=data_snapshot_id,
            execution_attempt_id=execution_attempt_id,
            source_policy=source_policy,
        )

    @when_available(dependencies.local_knowledge_reader,
        name=SEARCH_LOCAL_KNOWLEDGE_TOOL,
        description=(
            "Search the versioned local knowledge base for the active research "
            "branch. The injected FIN reader owns ranking and authority labels."
        ),
        structured_output=True,
    )
    async def search_local_knowledge(
        query: str,
        branch_id: str,
        run_scope: ResearchRunScope,
        limit: int = 8,
        issuer_ids: list[str] | None = None,
        fiscal_periods: list[str] | None = None,
        source_roles: list[str] | None = None,
        route_ids: list[str] | None = None,
        lanes: list[Literal["prose_leaf", "table_leaf"]] | None = None,
    ) -> LocalKnowledgeReadResult:
        if not 1 <= limit <= 12:
            raise ValueError("local_knowledge_limit_invalid")
        if not issuer_ids or not source_roles:
            raise ValueError("local_knowledge_scope_underbounded")
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        return await _invoke_model(
            dependencies.local_knowledge_reader,
            LocalKnowledgeReadResult,
            query=query.strip(),
            branch_id=branch_id.strip(),
            limit=limit,
            run_scope=run_scope,
            retrieval_scope=LocalKnowledgeScope(
                issuer_ids=tuple(issuer_ids or ()),
                fiscal_periods=tuple(fiscal_periods or ()),
                source_roles=tuple(source_roles or ()),
                route_ids=tuple(route_ids or ()),
                lanes=tuple(lanes or ()),
            ),
        )

    @when_available(dependencies.reviewed_evidence_search_reader,
        name=SEARCH_REVIEWED_EVIDENCE_TOOL,
        description=(
            "Discover stable IDs for already-reviewed, writer-citable Evidence. "
            "The result is an ID locator set and never promotes a retrieval or "
            "capture candidate; call read_reviewed_evidence before citation."
        ),
        structured_output=True,
    )
    async def search_reviewed_evidence(
        query: str,
        branch_id: str,
        run_scope: ResearchRunScope,
        limit: int = 8,
        eligible_evidence_ids: list[str] | None = None,
    ) -> ReviewedEvidenceSearchResult:
        if not 1 <= limit <= 12:
            raise ValueError("reviewed_evidence_search_limit_invalid")
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        return await _invoke_model(
            dependencies.reviewed_evidence_search_reader,
            ReviewedEvidenceSearchResult,
            query=query.strip(),
            branch_id=branch_id.strip(),
            limit=limit,
            run_scope=run_scope,
            **({"eligible_evidence_ids": tuple(eligible_evidence_ids)}
               if eligible_evidence_ids is not None else {}),
        )

    @when_available(dependencies.reviewed_evidence_reader,
        name=READ_REVIEWED_EVIDENCE_BY_ID_TOOL,
        description=(
            "Read selected writer-citable Evidence by stable evidence IDs from "
            "the injected FIN authority service."
        ),
        structured_output=True,
    )
    async def read_reviewed_evidence(
        evidence_ids: list[str],
        branch_id: str,
        run_scope: ResearchRunScope,
    ) -> ReviewedEvidenceReadResult:
        if (
            not evidence_ids
            or len(evidence_ids) > 24
            or len(set(evidence_ids)) != len(evidence_ids)
        ):
            raise ValueError("evidence_id_count_invalid")
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        result = await _invoke_model(
            dependencies.reviewed_evidence_reader,
            ReviewedEvidenceReadResult,
            evidence_ids=tuple(evidence_ids),
            branch_id=branch_id.strip(),
            run_scope=run_scope,
        )
        return remember_sources(READ_REVIEWED_EVIDENCE_BY_ID_TOOL, result)

    @when_available(dependencies.financial_fact_reader,
        name=QUERY_COMPANY_FINANCIAL_FACTS_TOOL,
        description=(
            "Query company financial facts through the injected typed SQL/domain "
            "port. Every query field is explicit in the MCP schema; there is no "
            "free-form request object or narrative numeric fallback. Use this first for covered financial "
            "facts with a known company, period and accounting basis. If the user requests a specific "
            "disclosure or exact table row, verify that source and read it directly when its locator is known. "
            "Prefer catalog derived metric IDs "
            "for standard ratios and period comparisons, rather than re-entering formulas. "
            "Use the returned NumericFact IDs unchanged in workpapers, report citations and charts; "
            "formula_trace preserves inputs, period and interpretation limits."
        ),
        structured_output=True,
    )
    async def query_company_financial_facts(
        branch_id: str,
        run_scope: ResearchRunScope,
        ticker: str,
        metric_ids: Annotated[list[str], Field(min_length=1, max_length=12,
            description="Existing lowercase snake_case S2 metric IDs, e.g. revenue, operating_income (GAAP), net_income, diluted_eps. Not display labels or uppercase formula IDs. Inspect returned periods; a company's fiscal year is not its calendar year.")],
        research_as_of: date,
        granularity: Literal["quarter_discrete", "fiscal_ytd", "fiscal_year", "instant", "quarter", "quarter_and_fiscal_year"],
        selection_mode: Annotated[Literal[
            "exact_period_end", "latest_on_or_before"
        ], Field(description="exact_period_end REQUIRES a known period_end date. When only a fiscal-year label is known, use latest_on_or_before with fiscal_years; inspect returned period_start/period_end. Never guess a fiscal year-end from its label.")],
        period_start: date | None = None,
        period_end: Annotated[date | None, Field(description="Required YYYY-MM-DD date for exact_period_end; optional upper bound for latest_on_or_before. A fiscal-year label is not an end date.")] = None,
        fiscal_years: list[int] | None = None,
        requested_unit: Literal["reported_source_unit"] = "reported_source_unit",
        unit_family: str | None = None,
    ) -> CompanyFinancialFactQueryResult:
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        try:
            request = CompanyFinancialFactQuery(
                ticker=ticker,
                metric_ids=tuple(metric_ids),
                research_as_of=research_as_of,
                period_start=period_start,
                period_end=period_end,
                fiscal_years=tuple(fiscal_years or ()),
                selection_mode=selection_mode,
                granularity=granularity,
                requested_unit=requested_unit,
                unit_family=unit_family,
            )
        except ValidationError as exc:
            from mcp.server.mcpserver.exceptions import ToolError
            # MCP2's anticipated ToolError returns actionable field errors.
            # Do not expose input values, exception context or backend crashes.
            problems = "; ".join(".".join(map(str, e["loc"])) + ": " + e["msg"]
                for e in exc.errors(include_input=False, include_context=False, include_url=False))
            raise ToolError("Financial query validation failed: " + problems
                + ". exact_period_end requires period_end. If only fiscal_years is known, use latest_on_or_before and inspect the returned dates; do not invent an end date. Use lowercase metric IDs such as revenue and operating_income. No SQL query was executed.") from None
        result = await _invoke_model(
            dependencies.financial_fact_reader,
            CompanyFinancialFactQueryResult,
            request=request,
            branch_id=branch_id.strip(),
            run_scope=run_scope,
        )
        return remember_sources(QUERY_COMPANY_FINANCIAL_FACTS_TOOL, result)

    if dependencies.source_document_reader is not None:

        from .research_methods import REPORT_PROCESSING_TOOL_GUIDANCE

        @server.tool(name=READ_SOURCE_DOCUMENT_TOOL, structured_output=True,
                     description=source_guidance + "Read sources from runtime-enabled spaces: library catalog/company/data/related/observations/search/read; local case catalog/outline/search/read; web search/read; uploads task-only catalog/outline/search/read and inspect_image for uploaded image or PDF page. Inspect_image delegates to a vision model and returns fallible source-linked interpretation, not authoritative facts. Unavailable spaces are rejected. Use returned server document IDs, never paths or shell. Web offsets are characters. Search previews cannot be cited; source passages are not Reviewed Evidence or NumericFacts." + REPORT_PROCESSING_TOOL_GUIDANCE)
        async def read_source_document(
            request: SourceDocumentToolRequest, branch_id: str, run_scope: ResearchRunScope,
        ) -> SourceDocumentResult:
            await _validate_scope(dependencies.method_reader, run_scope=run_scope, branch_id=branch_id)
            try:
                from .saved_web_navigation import read_saved_web_window
                result = None
                if request.source_space == 'web' and request.operation == 'read':
                    saved = list(source_registry.snapshot().values())
                    if dependencies.case_artifacts is not None:
                        saved.extend(dependencies.case_artifacts.source_snapshot().values())
                    result = read_saved_web_window(request, saved, research_as_of=run_scope.research_as_of)
                if result is None:
                    result = await _invoke_model(dependencies.source_document_reader, SourceDocumentResult,
                                             request=request, branch_id=branch_id, run_scope=run_scope)
            except ValueError as exc:
                # Only anticipated locator mistakes become public tool errors.
                # Storage/integrity faults retain the SDK's private crash detail.
                if str(exc) != "source_node_not_in_selected_document":
                    raise
                from mcp.server.mcpserver.exceptions import ToolError
                raise ToolError(
                    "source_node_not_in_selected_document: use outline/search for the selected document "
                    "and copy a returned node_id, or use returned next_offset/follow-up arguments. "
                    "Do not increment or invent node IDs. This locator failure is not evidence of non-disclosure."
                ) from exc
            return remember_sources(READ_SOURCE_DOCUMENT_TOOL, result)

    if dependencies.legacy_reviewed_evidence_cell_reader is not None:

        @server.tool(
            name=READ_REVIEWED_EVIDENCE_TOOL,
            description=(
                "Legacy compatibility: read reviewed Evidence for an existing "
                "cell-bound workflow. New agents should use read_reviewed_evidence."
            ),
            structured_output=True,
        )
        async def read_reviewed_evidence_for_cell(
            cell_id: str,
            branch_id: str,
            run_scope: ResearchRunScope,
        ) -> dict[str, Any]:
            await _validate_scope(
                dependencies.method_reader,
                run_scope=run_scope,
                branch_id=branch_id,
            )
            return await _invoke_mapping(
                dependencies.legacy_reviewed_evidence_cell_reader,
                cell_id=cell_id.strip(),
            )

    if dependencies.legacy_numeric_fact_cell_reader is not None:

        @server.tool(
            name=READ_NUMERIC_FACTS_TOOL,
            description=(
                "Legacy compatibility: read NumericFacts for an existing "
                "cell-bound workflow. New agents should use "
                "query_company_financial_facts."
            ),
            structured_output=True,
        )
        async def read_numeric_facts_for_cell(
            cell_id: str,
            branch_id: str,
            run_scope: ResearchRunScope,
        ) -> dict[str, Any]:
            await _validate_scope(
                dependencies.method_reader,
                run_scope=run_scope,
                branch_id=branch_id,
            )
            return await _invoke_mapping(
                dependencies.legacy_numeric_fact_cell_reader,
                cell_id=cell_id.strip(),
            )

    @when_available(dependencies.external_discovery,
        name=SEARCH_EXTERNAL_SOURCES_TOOL,
        description=(
            "Discover public external locators for one branch. Results and snippets "
            "are retrieval candidates, not source text or Evidence."
        ),
        structured_output=True,
    )
    async def search_external_sources(
        query: str,
        branch_id: str,
        run_scope: ResearchRunScope,
        purpose: str,
        max_results: int = 5,
        include_domains: list[str] | None = None,
    ) -> DiscoveryReceipt:
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        request = ExternalSearchRequest(
            query=query,
            branch_id=branch_id,
            run_scope=run_scope,
            purpose=purpose,
            max_results=max_results,
            include_domains=tuple(include_domains or ()),
        )
        return await dependencies.external_discovery.search(request)

    @when_available(dependencies.external_capture,
        name=CAPTURE_EXTERNAL_SOURCE_TOOL,
        description=(
            "Read one bound frozen exact-URL candidate when available, otherwise "
            "transition-capture one public locator with direct trafilatura, Exa's "
            "maintained web_fetch fallback, and an optional Playwright fallback. "
            "This tool does not enforce robots or create WARC/archive-grade "
            "records; the result remains a candidate until FIN evidence admission."
        ),
        structured_output=True,
    )
    async def capture_external_source(
        discovery_receipt: DiscoveryReceipt,
        candidate_id: str,
        branch_id: str,
        run_scope: ResearchRunScope,
        max_characters: int = 12_000,
        render_policy: Literal["auto", "static", "hosted", "browser"] = "auto",
    ) -> CaptureReceipt:
        await _validate_scope(
            dependencies.method_reader,
            run_scope=run_scope,
            branch_id=branch_id,
        )
        request = ExternalCaptureRequest(
            discovery_receipt=discovery_receipt,
            candidate_id=candidate_id,
            branch_id=branch_id,
            run_scope=run_scope,
            max_characters=max_characters,
            render_policy=render_policy,
        )
        return await dependencies.external_capture.capture(request)

    def calculation_source(source_id):
        item = source_registry.get(source_id)
        if item is not None:
            return item
        if dependencies.case_artifacts is not None:
            return dependencies.case_artifacts.source_item(source_id)
        raise ValueError("source_id_not_observed_in_this_tool_session")

    if dependencies.case_artifacts is not None:
        from sec_agent.agent_runtime.case_artifacts import register_case_artifact_tools
        register_case_artifact_tools(server, dependencies.case_artifacts, source_lookup=calculation_source,
            calculation_observer=lambda result: remember_sources("calculate_research_metric", result))
    else:
        register_source_calculator_tool(server, calculation_source,
            on_result=lambda result: remember_sources("calculate_research_metric", result))
    return server


async def _invoke_mapping(
    callable_port: Callable[..., Any],
    **kwargs: Any,
) -> dict[str, Any]:
    result = callable_port(**kwargs)
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, Mapping):
        return dict(result)
    model_dump = getattr(result, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump(mode="json")
        if isinstance(dumped, Mapping):
            return dict(dumped)
    as_dict = getattr(result, "as_dict", None)
    if callable(as_dict):
        dumped = as_dict()
        if isinstance(dumped, Mapping):
            return dict(dumped)
    raise TypeError("research_mcp_port_result_not_mapping")


_ModelT = TypeVar("_ModelT", bound=BaseModel)


async def _invoke_model(
    callable_port: Callable[..., Any],
    model_type: type[_ModelT],
    **kwargs: Any,
) -> _ModelT:
    result = callable_port(**kwargs)
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, model_type):
        return result
    if isinstance(result, BaseModel):
        return model_type.model_validate(result.model_dump(mode="json"))
    if isinstance(result, Mapping):
        return model_type.model_validate(dict(result))
    as_dict = getattr(result, "as_dict", None)
    if callable(as_dict):
        return model_type.model_validate(as_dict())
    raise TypeError("research_mcp_port_result_model_invalid")


async def _validate_scope(
    method_reader: MethodReader,
    *,
    run_scope: ResearchRunScope,
    branch_id: str,
) -> None:
    normalized_branch = str(branch_id).strip()
    if normalized_branch not in run_scope.selected_branch_ids:
        raise ValueError("research_branch_outside_run_scope")
    expected = await _invoke_model(
        method_reader,
        ResearchMethodBinding,
        branch_ids=run_scope.selected_branch_ids,
        research_as_of=run_scope.research_as_of,
        data_snapshot_id=run_scope.data_snapshot_id,
        execution_attempt_id=run_scope.execution_attempt_id,
        source_policy=run_scope.source_policy,
    )
    if expected.run_scope != run_scope:
        raise ValueError("research_run_scope_not_bound_to_method")


__all__ = [
    "CAPTURE_EXTERNAL_SOURCE_TOOL",
    "FoundationMethodReader",
    "GET_RESEARCH_METHOD_TOOL",
    "QUERY_COMPANY_FINANCIAL_FACTS_TOOL",
    "READ_REVIEWED_EVIDENCE_BY_ID_TOOL",
    "SEARCH_REVIEWED_EVIDENCE_TOOL",
    "SEARCH_EXTERNAL_SOURCES_TOOL",
    "SEARCH_LOCAL_KNOWLEDGE_TOOL",
    "ResearchDataMCPDependencies",
    "build_research_data_mcp_server",
]
