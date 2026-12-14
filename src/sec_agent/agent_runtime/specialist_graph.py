"""Specialist tool loop for source reading, calculation and working papers."""

from __future__ import annotations

import json
import jsonpatch
from collections.abc import Callable, Mapping
from copy import deepcopy
from .workpaper_delivery import decode_workpaper_arguments
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, ToolRuntime
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

from .research_contracts import ProviderEvidenceIntent
from .calculation_bindings import FACT_STATES, KIND_DESCRIPTION, calculation_binding_issues
from .task_outcome import AuthorTaskNote, TaskCoverage
from .specialist_delegation import DelegateSubtasksAction, ReadDelegatedWorkAction, DELEGATION_GUIDANCE
from .authoring_context import PrepareWorkpaperAction, bind_authoring, validate_specialist_preparation, specialist_basis, stage_methods
from .research_working_state import UpdateResearchStateAction, WORKING_STATE_GUIDANCE, observed_sources, progress_after_tools, apply_working_state, accepted_context_checkpoint
from .source_check_scope import RequiredSourceCheck, SOURCE_CHECK_GUIDANCE, source_check_progress, source_check_errors
from .workpaper_revision_state import revision_state, revision_progress, revision_submission_issues
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest
from sec_agent.research_foundation.source_bound_calculator import CalculationRequest
from sec_agent.research_foundation.source_quotes import contains_source_quote
from .research_graph_contracts import (
    BoundBranchTask,
    RuntimeReceipt,
    canonical_sha256,
)


SPECIALIST_AGENTIC_GRAPH_SCHEMA_VERSION = (
    "fin_ia_specialist_agentic_graph_v1_0"
)
_DIGEST_PATTERN = r"^[0-9a-f]{64}$"


class SpecialistAgenticGraphError(RuntimeError):
    """Typed graph/composition failure with no provider or secret payload."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        str_strip_whitespace=True,
    )


class SpecialistL0Context(_StrictModel):
    """Answer-free context disclosed before the first model decision."""

    owner_data_gate_decision_digest: str = Field(pattern=_DIGEST_PATTERN)
    source_route_catalog_digest: str = Field(pattern=_DIGEST_PATTERN)
    inventory_snapshot_digest: str = Field(pattern=_DIGEST_PATTERN)
    disclosure_runtime_state: Literal[
        "current_state_authority_unavailable_fail_closed"
    ] = "current_state_authority_unavailable_fail_closed"
    capability_summaries: tuple[dict[str, Any], ...] = Field(min_length=1)
    skill_summaries: tuple[dict[str, Any], ...] = ()
    source_read_enabled: bool = False


class SpecialistAgenticInput(_StrictModel):
    schema_version: Literal[
        "fin_ia_specialist_agentic_graph_v1_0", "fin_ia_dell_specialist_agentic_graph_v1_0"
    ] = SPECIALIST_AGENTIC_GRAPH_SCHEMA_VERSION
    run_id: str = Field(min_length=1, max_length=240)
    run_invocation_id: str = Field(min_length=1, max_length=240)
    agent_id: str = Field(min_length=1, max_length=240)
    task: BoundBranchTask
    required_route_obligation_ids: tuple[str, ...] = Field(
        min_length=0,
        max_length=16,
    )
    l0_context: SpecialistL0Context
    # Match the host runtime profile envelope; task-specific limits still bind
    # every invocation. Legacy paid-shadow authority keeps its narrower caps.
    max_model_turns: int = Field(default=8, ge=1, le=48)
    max_tool_actions: int = Field(default=12, ge=1, le=96)
    # Trusted composition-root artifact handoff, never provider-supplied state.
    collaboration_context: dict[str, Any] | None = None
    task_context: dict[str, Any] | None = None
    required_source_checks: tuple[RequiredSourceCheck, ...] = Field(default=(), max_length=24)

    @model_validator(mode="after")
    def validate_required_routes(self) -> "SpecialistAgenticInput":
        if not self.required_route_obligation_ids and not self.task.case_id.startswith('research:'):
            raise ValueError('historical_specialist_requires_route_obligations')
        criteria = [c.criterion for c in self.required_source_checks]
        if len(criteria) != len(set(criteria)):
            raise ValueError("required_source_check_criterion_duplicate")
        if len(self.required_route_obligation_ids) != len(
            set(self.required_route_obligation_ids)
        ):
            raise ValueError("specialist_required_route_duplicate")
        seeded = tuple(
            str(row["minimum_route_obligation_id"])
            for row in self.task.evidence_requests
            if row.get("minimum_route_obligation_id")
        )
        if (
            len(seeded) != len(set(seeded))
            or set(seeded) != set(self.required_route_obligation_ids)
        ):
            raise ValueError("specialist_required_route_task_binding_invalid")
        return self


class SpecialistDisclosureSelection(_StrictModel):
    kind: Literal["capability", "data_inventory", "skill", "artifact"]
    ref: str = Field(min_length=1, max_length=500)
    depth: Literal["summary", "metadata", "content"]
    reason: str = Field(min_length=1, max_length=1_000)
    expected_use: str = Field(min_length=1, max_length=1_000)
    parent_receipt_digest: str | None = Field(
        default=None,
        pattern=_DIGEST_PATTERN,
    )


class SpecialistFinanceIntent(_StrictModel):
    ticker: str = Field(min_length=1, max_length=16)
    metric_ids: tuple[str, ...] = Field(min_length=1, max_length=12)
    granularity: Literal[
        "quarter_discrete", "fiscal_ytd", "fiscal_year", "instant"
    ]
    selection_mode: Literal["exact_period_end", "latest_on_or_before"]
    period_start: str | None = Field(default=None, max_length=10)
    period_end: str | None = Field(default=None, max_length=10)
    fiscal_years: tuple[int, ...] = Field(default=(), max_length=4)
    requested_unit: str = Field(
        default="reported_source_unit",
        min_length=1,
        max_length=64,
    )
    unit_family: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        from sec_agent.research_foundation.data_ports import CompanyFinancialFactQuery
        return CompanyFinancialFactQuery.normalize_ticker(value)

    @model_validator(mode="after")
    def validate_period(self) -> "SpecialistFinanceIntent":
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_start > self.period_end
        ):
            raise ValueError("specialist_finance_period_inverted")
        if self.selection_mode == "exact_period_end" and self.period_end is None:
            raise ValueError("specialist_finance_exact_period_end_required")
        if len(self.metric_ids) != len(set(self.metric_ids)):
            raise ValueError("specialist_finance_metric_duplicate")
        if len(self.fiscal_years) != len(set(self.fiscal_years)):
            raise ValueError("specialist_finance_fiscal_year_duplicate")
        return self


class RequestDisclosureAction(_StrictModel):
    action: Literal["request_disclosure"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    selection: SpecialistDisclosureSelection


class RequestEvidenceAction(_StrictModel):
    action: Literal["request_evidence"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    minimum_route_obligation_id: str = Field(min_length=1, max_length=240)
    intent: ProviderEvidenceIntent


class RequestFinanceAction(_StrictModel):
    action: Literal["request_finance"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    intent: SpecialistFinanceIntent


class ReadResearchHistoryAction(_StrictModel):
    """Read saved history, never re-execute. operation requires tool_call_id and forbids index; turn/lead_assistance require index and forbid tool_call_id/source_ids."""
    action: Literal['read_research_history'] = 'read_research_history'
    context_digest: str
    section: Literal['turn', 'lead_assistance', 'operation']
    index: int | None = Field(default=None, ge=1, description='Required for turn or lead_assistance only. Must be omitted for operation; it cannot replace tool_call_id.')
    tool_call_id: str | None = Field(default=None, description='Required for operation, with index omitted. Copy the exact ID from saved_reads, operation_catalog or a supplied context-field readback. Source/document IDs are not tool_call_id. Reads saved data without re-execution; runtime:context: locators return run-bound current metadata.')
    view: Literal['receipt', 'record'] | None = Field(default=None, exclude_if=lambda value: value is None,
        description='For operation: receipt reads the outcome without old arguments. Revision manuscript reads separate old task records into task_record_read; record returns the complete original field/operation. If omitted, submissions and revision manuscripts return receipt. Follow next_read for paging.')
    offset: int = Field(default=0, ge=0, description='Character offset for a large saved operation record. Copy next_offset from the prior historical receipt.')
    max_characters: int = Field(default=12_000, ge=1_000, le=24_000, description='Largest serialized historical-record window. This does not reread, truncate or alter the archived original.')
    source_ids: tuple[str, ...] = Field(default=(), max_length=12, description='For operation only: optional filter within the saved operation identified by required tool_call_id. Cannot be used alone or search across operations. Copy saved_reads arguments to return exact original objects instead of a generic serialized page.')
    reason_summary: str

    @model_validator(mode='after')
    def history_selector(self):
        if self.section == 'operation':
            if not self.tool_call_id or self.index is not None:
                raise ValueError('operation_requires_tool_call_id_without_index: copy section=operation, tool_call_id and source_ids from saved_reads; or copy the operation_catalog tool_call_id. Omit index. source_ids alone cannot locate an operation.')
        elif self.index is None or self.tool_call_id is not None or self.source_ids:
            raise ValueError('history_section_requires_index_without_tool_call_id')
        return self


class ReadDependencyWorkAction(_StrictModel):
    """Read saved task/predecessor sources; predecessor analysis is optional."""
    action: Literal['read_dependency_work'] = 'read_dependency_work'
    context_digest: str
    task_id: str
    section: Literal['sources', 'handoff', 'overview', 'analysis', 'assignment'] = 'sources'
    source_ids: tuple[str, ...] | None = None
    claim_ids: tuple[str, ...] | None = None
    analysis_fields: tuple[str, ...] | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4, ge=1, le=12)
    max_characters: int = Field(default=16000, ge=1000, le=128000,
        description='Handoff page target; follow next_read. Originals are never cut mid-record.')
    reason_summary: str


class RequestSourceAction(_StrictModel):
    action: Literal["request_source"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    selection: SourceDocumentRequest


class RequestCalculationAction(_StrictModel):
    action: Literal["request_calculation"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    request: CalculationRequest


class RequestResearchMethodAction(_StrictModel):
    """Read a role method through the existing MCP service, not arbitrary files."""
    action: Literal["request_method"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    method_id: str = Field(default="", max_length=64,
        description="Empty for catalog, or a method_id from that catalog. This does not enable the unavailable general disclosure service.")
    section: str = Field(default="", max_length=120, exclude_if=lambda v: not v,
        description="Optional exact section title from the method catalog; empty reads the complete method.")


class RequestHumanReviewAction(_StrictModel):
    task_note: AuthorTaskNote | None = Field(default=None, exclude_if=lambda value: value is None,
        description="Public partial task coverage, blockers and located next actions; not runtime or review approval. Include when handing off unfinished research.")
    action: Literal["request_human_review"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    blocker_code: str = Field(min_length=1, max_length=240)


ClaimKind = Literal[
    "reported_fact",
    "numeric_fact",
    "calculation",
    "inference",
    "hypothesis",
    "boundary",
]


class SpecialistClaim(_StrictModel):
    claim_id: str = Field(min_length=1, max_length=240)
    kind: ClaimKind = Field(description=KIND_DESCRIPTION)
    materiality: Literal["high", "medium", "low"]
    statement: str = Field(min_length=1, max_length=4_000)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=32, description=(
        "Only observed writer-citable evidence or PASSAGE IDs. CALC receipts belong in fact_ids, "
        "never here. DOC/SRC/CHUNK navigation identities are not evidence. A boundary about your own "
        "reading coverage may leave this empty and explain its scope in authority_note; do not claim issuer non-disclosure from search failure."))
    fact_ids: tuple[str, ...] = Field(default=(), max_length=48, description=(
        "Observed NUMFACT/S2 IDs for numeric_fact, or canonical CALC IDs for calculation. "
        "inference/hypothesis/boundary may also retain supporting observed CALC IDs with numeric_authority=not_applicable. "
        "Do not also copy CALC IDs into evidence_ids. Preserve source operands and calculation limitations."))
    numeric_authority: Literal[
        "authoritative", "non_authoritative", "not_applicable"
    ] = Field(default="not_applicable", description=(
        "Use authoritative only for numeric_fact backed by observed S2 fact_ids (including S2-derived facts); "
        "use non_authoritative for calculation; use not_applicable for all other kinds. "
        "For source-reported numbers, describe non-S2/source limitations in authority_note instead. "
        "This provenance label does not establish GAAP status or semantic correctness."
    ))
    authority_note: str | None = Field(default=None, min_length=1, max_length=1_000, description=(
        "Required (non-null) for calculation, inference, hypothesis and boundary claims, "
        "and for every claim citing source PASSAGE IDs. State the actual source/assumption "
        "limitations and why this is a calculation or interpretation rather than an S2 fact. "
        "Include it in the first submission; do not wait for validation feedback."
    ))
    reasoning_summary: str | None = Field(default=None, max_length=4_000)
    citation_quotes: dict[str, str | list[str]] = Field(default_factory=dict, description=(
        "Required for EVERY PASSAGE reference in evidence_ids, including inference and boundary claims: "
        "citation_quotes[that_exact_PASSAGE_ID] must contain observed source text. An empty map is rejected. "
        "Map each evidence/PASSAGE ID to one exact contiguous source quote or a list of exact "
        "contiguous quotes. For separate table rows use separate list entries, not ellipses, "
        "invented separators or paraphrases. Moving a material assertion into prose does not "
        "remove its citation obligation."
    ))

    @model_validator(mode="after")
    def validate_claim_shape(self) -> "SpecialistClaim":
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("specialist_claim_evidence_id_duplicate")
        if len(self.fact_ids) != len(set(self.fact_ids)):
            raise ValueError("specialist_claim_fact_id_duplicate")
        if self.kind == "reported_fact" and not self.evidence_ids:
            raise ValueError("reported_fact_requires_evidence")
        if self.kind == "numeric_fact" and (
            not self.fact_ids or self.numeric_authority != "authoritative"
        ):
            raise ValueError("numeric_fact_requires_authoritative_fact")
        if self.kind == "calculation" and (
            not (self.evidence_ids or self.fact_ids)
            or self.numeric_authority != "non_authoritative"
            or self.authority_note is None
        ):
            raise ValueError("calculation_requires_non_authoritative_disclosure")
        if self.kind in {"inference", "hypothesis", "boundary"} and (
            self.authority_note is None
        ):
            raise ValueError("analytical_claim_requires_authority_note")
        if self.kind not in {"numeric_fact", "calculation"} and (
            self.numeric_authority != "not_applicable"
        ):
            raise ValueError("non_numeric_claim_numeric_authority_invalid")
        return self


class SubmitWorkpaperAction(_StrictModel):
    action: Literal["submit_workpaper"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1_000)
    terminal_state: Literal["supported", "countered", "bounded_gap", "not_material"] = Field(description=(
        "Workpaper stance, not independent semantic approval or complete case coverage. "
        "supported/countered may retain explicit open_gaps. bounded_gap requires a canonical public-gap "
        "eligibility receipt, unavailable in this profile; do not use it for a missing source, incomplete "
        "Reviewed metadata or limited search. Describe those in open_gaps, or request human review if "
        "no grounded workpaper can be produced."
    ))
    thesis: str = Field(min_length=1, max_length=4_000)
    mechanism: str = Field(min_length=1, max_length=6_000)
    narrative_markdown: str = Field(min_length=1, max_length=30_000)
    claims: tuple[SpecialistClaim, ...] = Field(default=(), max_length=64)
    counterevidence: tuple[str, ...] = Field(min_length=1, max_length=12)
    what_would_change: tuple[str, ...] = Field(min_length=1, max_length=12)
    open_gaps: tuple[str, ...] = Field(default=(), max_length=16)
    task_note: AuthorTaskNote | None = Field(default=None, exclude_if=lambda value: value is None, description=(
        "Include a public task result note when returning assigned research: assess each exact original success "
        "criterion, locate issues using actual claim IDs/fields, and suggest next actions. Explain partial work "
        "and actual changes. This is an author assessment, never execution or independent-review approval. "
        "Null is retained for older artifacts; it is displayed as missing, not completed."))
    citation_quotes: dict[str, str | list[str]] = Field(default_factory=dict, exclude=True,
        description="Optional default quotes keyed by exact evidence ID. Runtime copies them only to claims already citing that ID without their own quote. Explicit claim-specific quotes take precedence and remain subject to source validation.")

    @model_validator(mode="after")
    def validate_submission_shape(self) -> "SubmitWorkpaperAction":
        referenced = {ref for claim in self.claims for ref in claim.evidence_ids}
        unused_quotes = sorted(set(self.citation_quotes) - referenced)
        if unused_quotes:
            raise ValueError("workpaper_shared_quote_not_referenced: " + ", ".join(unused_quotes)
                + "; remove only the unused shared quote entries, or cite them in a supported claim if intended")
        for claim in self.claims:
            for ref in claim.evidence_ids:
                if ref not in self.citation_quotes:
                    continue
                # A claim may select a more precise excerpt from the same
                # passage. Shared quotes are defaults, not a second assertion
                # that every claim must quote the whole passage identically.
                # Do not overwrite even an invalid local quote: the source
                # validator must still report it to the author.
                if ref not in claim.citation_quotes:
                    claim.citation_quotes[ref] = deepcopy(self.citation_quotes[ref])
        claim_ids = tuple(claim.claim_id for claim in self.claims)
        if len(claim_ids) != len(set(claim_ids)):
            raise ValueError("specialist_submission_claim_id_duplicate")
        if self.terminal_state in {"supported", "countered"} and not self.claims:
            raise ValueError("supported_submission_requires_claims")
        return self


class WorkpaperFieldEdit(_StrictModel):
    op: Literal["replace"] = Field(default="replace", description="Replace an existing complete field; omission is accepted for legacy callers. The exact old_value and base digest remain required.")
    path: str = Field(min_length=1, description=("RFC 6901 JSON Pointer into the current rejected workpaper. "
        "Arrays use zero-based numeric indices: /claims/0/kind edits the first claim's kind. "
        "A claim_id is a value, never an array index. Replace existing fields only; no wildcards or partial-string replacements."))
    old_value: Any = Field(description="Exact current JSON value; the edit fails if it does not match.")
    new_value: Any = Field(description="Replacement JSON value. Preserve unchanged claims and prose.")


class WorkpaperTextEdit(_StrictModel):
    op: Literal["str_replace"]
    path: str = Field(min_length=1, description="JSON Pointer to a text field, e.g. /narrative_markdown or /claims/0/statement.")
    old_string: str = Field(min_length=1, description="Exact original fragment, not the whole field. Must occur exactly once; include adjacent text if ambiguous.")
    new_string: str = Field(description="Replacement fragment; empty string deletes it. All other text stays unchanged.")


class WorkpaperCoverageEdit(_StrictModel):
    op: Literal["upsert_coverage"]
    assessment: TaskCoverage = Field(description="One assessment keyed by the exact assigned criterion. Inserts if absent, replaces if unique; do not echo the old coverage array.")


def _claim_changes_schema(schema):
    # Absence retains a field. Null is a real value only for nullable notes;
    # do not advertise placeholder nulls that the host would then reject.
    for name, field in schema.get('properties', {}).items():
        field.pop('default', None)
        if name not in {'authority_note', 'reasoning_summary'} and 'anyOf' in field:
            variants = [v for v in field['anyOf'] if v.get('type') != 'null']
            if len(variants) == 1:
                field.pop('anyOf')
                field.update(variants[0])
            else:
                field['anyOf'] = variants


class WorkpaperClaimChanges(_StrictModel):
    """Only supplied fields change; complete claim validation follows assembly."""
    model_config = ConfigDict(json_schema_extra=_claim_changes_schema)
    kind: ClaimKind | None = Field(default=None, description=KIND_DESCRIPTION)
    materiality: Literal["high", "medium", "low"] | None = None
    statement: str | None = Field(default=None, min_length=1, max_length=4_000)
    evidence_ids: tuple[str, ...] | None = Field(default=None, max_length=32,
        description="PASSAGE/evidence IDs only. Omit to retain existing bindings; [] explicitly clears them.")
    fact_ids: tuple[str, ...] | None = Field(default=None, max_length=48,
        description="NUMFACT/S2 or CALC IDs. CALC remains usable for calculation/inference/hypothesis/boundary even when writer_citable=false. Preserve its binding while dependent text remains. [] clears bindings, not dependent assertions; omit to retain existing IDs.")
    numeric_authority: Literal["authoritative", "non_authoritative", "not_applicable"] | None = None
    authority_note: str | None = Field(default=None, min_length=1, max_length=1_000)
    reasoning_summary: str | None = Field(default=None, max_length=4_000)
    citation_quotes: dict[str, str | list[str]] | None = Field(default=None,
        description="Complete replacement of this claim's quote map when supplied. Omit to retain it. Shared source text may support multiple claims.")

    @model_validator(mode="after")
    def require_actual_fields(self):
        if not self.model_fields_set:
            raise ValueError("claim_changes_empty")
        for key in self.model_fields_set - {"authority_note", "reasoning_summary"}:
            if getattr(self, key) is None:
                raise ValueError(f"claim_change_null_not_allowed:{key};omit_to_retain")
        return self

    @model_serializer(mode="wrap")
    def only_changed_fields(self, handler):
        return {key: value for key, value in handler(self).items() if key in self.model_fields_set}


class WorkpaperClaimEdit(_StrictModel):
    op: Literal["update_claim"]
    claim_id: str = Field(min_length=1, max_length=240,
        description="Exact existing claim ID, not its array position. Cannot insert or rename claims.")
    changes: WorkpaperClaimChanges = Field(description="New values for changed fields only. The base_submission_digest guards the whole version; never copy old values or unchanged fields.")


class WorkpaperSetField(_StrictModel):
    op: Literal["set_field"]
    path: str = Field(min_length=1, description=(
        "JSON Pointer to a non-claim content field; an omitted optional top-level field may be initialized. E.g. /thesis, /mechanism, "
        "/task_note/finding_responses or /open_gaps. Use update_claim for claims. "
        "Use str_replace for a short prose fragment instead of copying a whole long section."))
    value: Any = Field(description="New field value only; base_submission_digest protects the version. Omitted fields remain unchanged.")
    value_note: str | None = Field(default=None, max_length=1000,
        description="Optional explanation of this edit. Preserved in the save receipt as metadata; never inserted into manuscript text or treated as evidence or completion.")

    @model_serializer(mode="wrap")
    def preserve_legacy_edit_shape(self, handler):
        body = handler(self)
        if 'value_note' not in self.model_fields_set:
            body.pop('value_note', None)
        return body


class WorkpaperEditError(ValueError):
    def __init__(self, code, issues):
        super().__init__(code)
        self.issues = issues


class WorkpaperEditCorrection(_StrictModel):
    edit_index: int = Field(ge=0)
    edit: WorkpaperClaimEdit | WorkpaperSetField | WorkpaperTextEdit | WorkpaperCoverageEdit | WorkpaperFieldEdit


class ReviseWorkpaperAction(_StrictModel):
    """Apply version-bound local edits and submit the assembled workpaper for validation.

    Reuses unchanged content; no subsequent full SubmitWorkpaperAction is needed.
    """
    action: Literal["revise_workpaper"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1000)
    base_submission_digest: str = Field(pattern=_DIGEST_PATTERN)
    edits: tuple[WorkpaperClaimEdit | WorkpaperSetField | WorkpaperTextEdit | WorkpaperCoverageEdit | WorkpaperFieldEdit, ...] = Field(default=(),
        description="One version-bound batch: update_claim by ID with changed fields, set_field for other complete fields, str_replace for prose fragments, upsert_coverage for assessments. On rejection, repair only affected saved edits with pending_revision_digest and edit_corrections.")
    pending_revision_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    edit_corrections: tuple[WorkpaperEditCorrection, ...] = ()

    @model_serializer(mode="wrap")
    def preserve_archived_revision_shape(self, handler):
        body = handler(self)
        for field in ('pending_revision_digest', 'edit_corrections'):
            if field not in self.model_fields_set:
                body.pop(field, None)
        return body

    @model_validator(mode="after")
    def revision_mode(self):
        if self.edits:
            if self.pending_revision_digest or self.edit_corrections:
                raise ValueError("send_edits_or_pending_revision_corrections")
        elif not self.pending_revision_digest or not self.edit_corrections:
            raise ValueError("revision_requires_edits_or_pending_revision_corrections")
        return self


class SaveWorkpaperEditsAction(ReviseWorkpaperAction):
    """Persist ready changes, even one field, without waiting for the whole revision.

    Related prose or dependencies may be completed in later batches before final
    submission. One save may accompany independent reads/calculations whose
    inputs are already available. Saving never submits the paper or finishes research.
    """
    action: Literal["save_workpaper_edits"]
    operation_id: str = Field(min_length=1, max_length=160,
        description="Unique batch identity. Reuse with identical content only when checking an uncertain save receipt.")


class FinalizeWorkpaperRevisionAction(_StrictModel):
    """Submit the saved draft version for complete validation without resending its content."""
    action: Literal["finalize_workpaper_revision"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1000)
    draft_digest: str = Field(pattern=_DIGEST_PATTERN)


def resolve_workpaper_revision(action: ReviseWorkpaperAction, pending: dict | None, *, current_base: str | None = None) -> ReviseWorkpaperAction:
    """Repair a saved atomic batch without guessing or dropping its other edits."""
    if action.edits:
        return action
    if not pending or action.pending_revision_digest != pending.get("digest"):
        raise ValueError("pending_revision_digest_mismatch_use_current_edit_feedback")
    if action.base_submission_digest not in {pending.get("base_submission_digest"), current_base}:
        raise ValueError("pending_revision_base_mismatch")
    edits = deepcopy(pending["edits"])
    seen = set()
    for correction in action.edit_corrections:
        index = correction.edit_index
        if index >= len(edits) or index in seen:
            raise ValueError("pending_revision_edit_index_invalid_or_repeated")
        seen.add(index)
        edits[index] = correction.edit.model_dump(mode="json")
    return type(action).model_validate_json(json.dumps({
        **action.model_dump(mode="json"), "edits": edits,
        "pending_revision_digest": None, "edit_corrections": []}))


def save_workpaper_revision(action: ReviseWorkpaperAction) -> dict:
    batch = {"base_submission_digest": action.base_submission_digest,
        "edits": [edit.model_dump(mode="json") for edit in action.edits]}
    return {**batch, "digest": canonical_sha256(batch)}


def workpaper_edit_path(original: dict, edit) -> str:
    if isinstance(edit, WorkpaperCoverageEdit):
        return "/task_note/coverage"
    if isinstance(edit, WorkpaperClaimEdit):
        matches = [i for i, claim in enumerate(original.get("claims", []))
                   if isinstance(claim, dict) and claim.get("claim_id") == edit.claim_id]
        if len(matches) != 1:
            raise ValueError("claim_id_not_found_or_not_unique")
        return f"/claims/{matches[0]}"
    return edit.path


def workpaper_revision_contract() -> dict[str, str]:
    from .task_outcome import AuthorFindingResponse
    return {
        "local_revision": "SaveWorkpaperEditsAction persists ready changes, even one field or claim, without waiting for all related edits. Related prose and dependencies may be completed in later batches. Previously saved batches survive a later failure. FinalizeWorkpaperRevisionAction submits the saved draft_digest for complete validation; only then must the complete revision be consistent. No full content resubmission.",
        "claim_changes": "Use op=update_claim, exact claim_id, changes containing only new values for affected fields. Omitted fields retain their values; no old_value or array index is needed.",
        "calculation_bindings": "Keep supporting CALC IDs in fact_ids while dependent results or interpretation remain. Use the supplied kind/numeric_authority schema. Draft warnings do not reject saving; finalization checks explicit references and bindings.",
        "other_changes": "Use set_field with path/value for complete non-claim fields; str_replace for a short text fragment; upsert_coverage for an assessment. Update affected prose and judgments as needed; this does not auto-rewrite them.",
        "review_response_path": "/task_note/finding_responses",
        "review_response_item_schema": json.dumps(AuthorFindingResponse.model_json_schema(), ensure_ascii=False),
        "change_note_path": "/task_note/changes",
    }


def apply_workpaper_edits(original: dict[str, Any], action: ReviseWorkpaperAction) -> dict[str, Any]:
    """Standard atomic JSON Patch against a rejected artifact, then normal gates.

    No file access, accepted-report mutation or independent acceptance authority.
    """
    if not action.edits:
        raise ValueError('resolve_pending_revision_before_applying')
    if canonical_sha256(original) != action.base_submission_digest:
        raise WorkpaperEditError("workpaper_edit_base_mismatch", [{"location": ["base_submission_digest"],
            "code": "stale_base", "remedy": "Use submission_to_repair's current candidate and base_submission_digest; recheck intended fragments before retrying."}])
    editable = set(SubmitWorkpaperAction.model_fields) - {"action", "context_digest", "reason_summary"}
    updated, issues = deepcopy(original), []
    for index, edit in enumerate(action.edits):
        try:
            path = workpaper_edit_path(updated, edit)
        except ValueError:
            issues.append({"location": ["edits", index], "edit_index": index,
                "claim_id": edit.claim_id, "path": "/claims", "code": "claim_id_not_found_or_not_unique",
                "remedy": "Copy an exact existing claim_id from the current candidate; IDs are not inferred or created."})
            continue
        def issue(code, remedy, **details):
            issues.append({"location": ["edits", index], "edit_index": index, "path": path,
                "code": code, "remedy": remedy, **details})
        try:
            pointer = jsonpatch.JsonPointer(path)
            parts = pointer.parts
        except jsonpatch.JsonPointerException:
            issue("invalid_path", "Use a valid JSON Pointer into the current candidate.")
            continue
        if not parts or parts[0] not in editable:
            nested = ("/task_note" + path if parts and parts[0] in (original.get("task_note") or {}) else None)
            if nested:
                issue("field_not_editable", f"This field belongs under task_note. Use {nested}; retain the intended edit content. Correct this saved edit only, not the whole workpaper.", suggested_path=nested)
            else:
                issue("field_not_editable", "Edit only workpaper content, not action/context/reason metadata.")
            continue
        missing_optional = False
        try:
            current = pointer.resolve(updated)
        except (jsonpatch.JsonPointerException, TypeError):
            # Historical submissions omit optional fields (e.g. task_note).
            # An explicit field edit can initialize one without rewriting or
            # normalizing the frozen original/digest. Nested typos still fail.
            missing_optional = (isinstance(edit, WorkpaperSetField) and len(parts) == 1
                and parts[0] not in updated and not SubmitWorkpaperAction.model_fields[parts[0]].is_required()
                and SubmitWorkpaperAction.model_fields[parts[0]].exclude is not True)
            if not missing_optional:
                issue("path_not_found", "Locate the existing field in submission_to_repair.candidate; array paths use numeric indices.")
                continue
            current = None
        if isinstance(edit, WorkpaperClaimEdit):
            replacement = {**current, **edit.changes.model_dump(mode="json")}
        elif isinstance(edit, WorkpaperSetField):
            if parts[0] == "claims":
                issue("claim_update_requires_id", "Use update_claim with an existing claim_id and changed fields.")
                continue
            replacement = edit.value
        elif isinstance(edit, WorkpaperTextEdit):
            if not isinstance(current, str):
                issue("text_field_required", "Use str_replace only on a text field; use upsert_coverage for assessments.")
                continue
            # Include overlapping matches in ambiguity detection; never pick one silently.
            count, start = 0, 0
            while (start := current.find(edit.old_string, start)) >= 0:
                count += 1
                start += 1
            if count != 1:
                issue("text_not_found" if count == 0 else "text_not_unique",
                    "Copy an exact fragment from the current candidate; include adjacent text to identify one occurrence. Do not resend the whole document.",
                    match_count=count, field_characters=len(current))
                continue
            if edit.old_string == edit.new_string:
                issue("edit_no_change", "Provide a changed replacement or omit this edit.")
                continue
            replacement = current.replace(edit.old_string, edit.new_string, 1)
        elif isinstance(edit, WorkpaperCoverageEdit):
            if not isinstance(current, list):
                issue("coverage_array_required", "Provide a valid task_note with summary and coverage before updating individual assessments.")
                continue
            matches = [i for i, row in enumerate(current) if isinstance(row, dict) and row.get("criterion") == edit.assessment.criterion]
            if len(matches) > 1:
                issue("coverage_criterion_not_unique", "Resolve duplicate assessments in the current task_note first.", match_count=len(matches))
                continue
            replacement = deepcopy(current)
            if matches:
                replacement[matches[0]] = edit.assessment.model_dump(mode="json")
            else:
                replacement.append(edit.assessment.model_dump(mode="json"))
        else:
            if current != edit.old_value:
                encoded = json.dumps(current, ensure_ascii=False)
                issue("old_value_mismatch", "old_value must equal the entire current field. For a text fragment use op=str_replace with old_string/new_string; for one assessment use op=upsert_coverage.",
                    field_characters=len(encoded), current_value_digest=canonical_sha256(current),
                    **({'current_value': deepcopy(current)} if len(encoded) <= 4096 else
                       {'current_value_at': 'submission_to_repair.candidate' + path}))
                continue
            replacement = edit.new_value
        try:
            patch = ([{"op": "add", "path": path, "value": replacement}] if missing_optional else
                [{"op": "test", "path": path, "value": current}, {"op": "replace", "path": path, "value": replacement}])
            updated = jsonpatch.apply_patch(updated, patch, in_place=False)
        except (jsonpatch.JsonPatchException, jsonpatch.JsonPointerException):
            issue("path_update_failed", "Recheck this path against the current candidate.")
    if issues:
        raise WorkpaperEditError("workpaper_edit_old_value_or_path_mismatch", issues)
    if not isinstance(updated.get("claims"), list) or not all(isinstance(c, dict) for c in updated["claims"]):
        raise WorkpaperEditError("workpaper_edit_must_preserve_claim_identity_and_order", [{"location": ["claims"], "path": "/claims",
            "code": "claim_identity_changed", "remedy": "Preserve existing claim IDs and ordering; edit their content by numeric index."}])
    if [c.get("claim_id") for c in updated["claims"]] != [c.get("claim_id") for c in original.get("claims", [])]:
        raise WorkpaperEditError("workpaper_edit_must_preserve_claim_identity_and_order", [{"location": ["claims"], "path": "/claims",
            "code": "claim_identity_changed", "remedy": "Preserve existing claim IDs and ordering; edit their content by numeric index."}])
    return {**updated, "context_digest": action.context_digest, "reason_summary": action.reason_summary}


class WorkpaperReviewFinding(_StrictModel):
    finding_id: str = Field(min_length=1, max_length=120)
    severity: Literal["high", "medium", "low"]
    category: Literal["citation_coverage", "source_entailment", "financial_reasoning",
                      "counterevidence", "uncertainty", "language", "presentation", "data_or_tool"]
    target_quote: str = Field(min_length=1, max_length=2000,
                              description="Exact contiguous text in the reviewed workpaper, including its thesis, mechanism, claims or counterevidence.")
    affected_claim_ids: tuple[str, ...] = Field(default=(), max_length=24)
    evidence_refs: tuple[str, ...] = Field(default=(), max_length=24)
    rationale: str = Field(min_length=1, max_length=4000,
                           description="Concise auditable explanation with source context, not hidden chain of thought.")
    required_change: str = Field(min_length=1, max_length=2000)
    responsible_owner: Literal["author", "data", "tool", "human"]


class SubmitReviewAction(_StrictModel):
    action: Literal["submit_review"]
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    reason_summary: str = Field(min_length=1, max_length=1000)
    target_submission_digest: str = Field(pattern=_DIGEST_PATTERN)
    verdict: Literal["repair_required", "no_material_finding"]
    coverage_notes: str = Field(min_length=1, max_length=6000,
                                description="Explain which material narrative assertions, source context and counter mechanisms you checked, and limits. No rewrite of the author's report.")
    findings: tuple[WorkpaperReviewFinding, ...] = Field(default=(), max_length=24)

    @model_validator(mode="after")
    def validate_review(self) -> "SubmitReviewAction":
        ids = [row.finding_id for row in self.findings]
        if len(ids) != len(set(ids)):
            raise ValueError("review_finding_id_duplicate")
        material = any(row.severity in {"high", "medium"} for row in self.findings)
        if (self.verdict == "repair_required") != material:
            raise ValueError("review_verdict_findings_mismatch")
        return self


SpecialistResearchAction = Annotated[
    RequestEvidenceAction | RequestSourceAction | ReadDependencyWorkAction | RequestFinanceAction | RequestCalculationAction | RequestResearchMethodAction
    | RequestHumanReviewAction | SubmitWorkpaperAction,
    Field(discriminator="action"),
]

SpecialistAction = Annotated[
    RequestEvidenceAction
    | RequestSourceAction
    | ReadDependencyWorkAction
    | ReadResearchHistoryAction
    | RequestResearchMethodAction
    | RequestFinanceAction
    | RequestCalculationAction
    | RequestHumanReviewAction
    | DelegateSubtasksAction
    | PrepareWorkpaperAction
    | UpdateResearchStateAction
    | ReadDelegatedWorkAction
    | SubmitWorkpaperAction
    | SubmitReviewAction,
    # The review terminal is enabled only by a trusted collaboration profile.
    Field(discriminator="action"),
]


class SpecialistNativeToolCall(_StrictModel):
    """SDK call identity and unmodified arguments; validated per tool at dispatch."""

    id: str = Field(min_length=1, max_length=240)
    name: str = Field(min_length=1, max_length=120)
    args: dict[str, Any]
    type: Literal["tool_call"] = "tool_call"


class SpecialistInvalidToolCall(_StrictModel):
    """SDK-reported invalid JSON: correlation only, never executable arguments."""

    model_config = ConfigDict(str_strip_whitespace=False)

    id: str = Field(min_length=1, max_length=240)
    name: str = Field(min_length=1, max_length=120)
    args: str
    type: Literal["invalid_tool_call"]


class SpecialistNativeToolBatch(_StrictModel):
    """Host-only representation of ONE assistant message, not a provider tool."""

    action: Literal["native_tool_batch"] = "native_tool_batch"
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    tool_calls: tuple[SpecialistNativeToolCall | SpecialistInvalidToolCall, ...] = Field(min_length=1, max_length=48)
    # Adapter-owned, receipt-bound execution scope; never a provider tool argument.
    # None preserves stored/scripted batches predating per-turn scope enforcement.
    runtime_tool_scope: tuple[str, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    context_checkpoint_required: bool = Field(default=False, exclude_if=lambda value: value is False)

    @model_validator(mode="after")
    def validate_call_ids(self) -> "SpecialistNativeToolBatch":
        ids = [call.id for call in self.tool_calls]
        if len(ids) != len(set(ids)):
            raise ValueError("specialist_native_tool_call_id_duplicate")
        return self

    def scope_rejection(self) -> list[dict[str, Any]]:
        # Legacy checkpoint flag is readable for stored wire compatibility only.
        # Current tool permissions do not depend on a context-size reminder.
        if self.runtime_tool_scope is None or all(c.name in self.runtime_tool_scope for c in self.tool_calls):
            return []
        body = {"error": "native_tool_not_allowed_this_turn", "batch_dispatched": False,
            "context_checkpoint_required": False,
            "allowed_tools": list(self.runtime_tool_scope or ()),
            "rejected_tools": [c.name for c in self.tool_calls if c.name not in (self.runtime_tool_scope or ())],
            "next_action": "No calls in this batch executed. Choose only tools offered for this turn; do not reuse historical tool permissions."}
        return [ToolMessage(name=c.name, tool_call_id=c.id, status="error",
            content=json.dumps(body, ensure_ascii=False)).model_dump(mode="json") for c in self.tool_calls]


SpecialistDecision = SpecialistAction | SpecialistNativeToolBatch


SpecialistModelTurnSource = Literal[
    "scripted_qualification",
    "saved_response_replay",
    "provider_model",
]


class SpecialistModelTurnRecord(_StrictModel):
    """One composition-attributed model decision and its optional host receipt."""

    schema_version: Literal[
        "fin_ia_specialist_model_turn_record_v1_1", "fin_ia_dell_specialist_model_turn_record_v1_1"
    ] = "fin_ia_specialist_model_turn_record_v1_1"
    turn_index: int = Field(ge=1)
    turn_source: SpecialistModelTurnSource = "scripted_qualification"
    model_execution_evidence: bool = False
    context_digest: str = Field(pattern=_DIGEST_PATTERN)
    action: SpecialistDecision
    action_digest: str = Field(pattern=_DIGEST_PATTERN)
    runtime_receipt: RuntimeReceipt | None = None
    turn_record_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_turn_record(self) -> "SpecialistModelTurnRecord":
        action_digest = canonical_sha256(self.action.model_dump(mode="json"))
        if self.action.context_digest != self.context_digest:
            raise ValueError("specialist_model_turn_context_mismatch")
        if self.action_digest != action_digest:
            raise ValueError("specialist_model_turn_action_digest_mismatch")
        if self.turn_source == "scripted_qualification":
            if self.model_execution_evidence or self.runtime_receipt is not None:
                raise ValueError("scripted_model_turn_receipt_forbidden")
        else:
            if self.runtime_receipt is None:
                raise ValueError("receipted_model_turn_receipt_required")
            if self.model_execution_evidence != (self.turn_source == "provider_model"):
                raise ValueError("model_turn_execution_evidence_invalid")
        unsigned = self.model_dump(mode="json", exclude={"turn_record_digest"})
        if canonical_sha256(unsigned) != self.turn_record_digest:
            raise ValueError("specialist_model_turn_record_digest_mismatch")
        return self


class SpecialistObservedReference(_StrictModel):
    ref_id: str = Field(min_length=1, max_length=500)
    artifact_digest: str = Field(pattern=_DIGEST_PATTERN)
    authority_state: Literal[
        "source_bound_passage",
        "reviewed_evidence",
        "retrieval_candidate",
        "captured_source_candidate",
        "numeric_fact",
        "non_authoritative_metric",
        "research_scenario",
        "typed_gap",
    ]
    writer_citable: bool = False
    numeric_fact_authority: bool = False

    @model_validator(mode="after")
    def validate_authority_flags(self) -> "SpecialistObservedReference":
        if self.writer_citable != (self.authority_state in {"reviewed_evidence", "source_bound_passage"}):
            raise ValueError("specialist_reference_writer_authority_invalid")
        if self.numeric_fact_authority != (self.authority_state == "numeric_fact"):
            raise ValueError("specialist_reference_numeric_authority_invalid")
        return self


class SpecialistToolFailure(_StrictModel):
    code: str = Field(min_length=1, max_length=240)
    owning_plane: Literal[
        "runtime_data_binding", "s1_data", "s2_data", "tool_adapter"
    ]
    retryability: Literal[
        "not_retryable",
        "correctable_with_new_information",
        "owner_repair_required",
    ]
    public_information_gap_proved: Literal[False] = False


class SpecialistRouteCompletion(_StrictModel):
    schema_version: Literal[
        "fin_ia_specialist_route_completion_v1_0", "fin_ia_dell_specialist_route_completion_v1_0"
    ] = "fin_ia_specialist_route_completion_v1_0"
    route_obligation_id: str = Field(min_length=1, max_length=240)
    owner_data_gate_decision_digest: str = Field(pattern=_DIGEST_PATTERN)
    source_route_catalog_digest: str = Field(pattern=_DIGEST_PATTERN)
    inventory_snapshot_digest: str = Field(pattern=_DIGEST_PATTERN)
    baseline_source_plan_digest: str = Field(pattern=_DIGEST_PATTERN)
    compilation_receipt_digest: str = Field(pattern=_DIGEST_PATTERN)
    reviewed_index_digests: tuple[str, ...] = Field(min_length=1, max_length=16)
    filter_receipt_digests: tuple[str, ...] = Field(min_length=1, max_length=64)
    expected_target_refs: tuple[str, ...] = Field(min_length=1, max_length=64)
    observed_target_refs: tuple[str, ...] = Field(min_length=1, max_length=64)
    source_family_refs: tuple[str, ...] = Field(min_length=1, max_length=32)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=256)
    authority_status: Literal["reviewed_evidence_complete"] = (
        "reviewed_evidence_complete"
    )
    completion_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_completion(self) -> "SpecialistRouteCompletion":
        for field_name in (
            "reviewed_index_digests",
            "filter_receipt_digests",
            "expected_target_refs",
            "observed_target_refs",
            "source_family_refs",
            "evidence_ids",
        ):
            values = tuple(getattr(self, field_name))
            if values != tuple(sorted(set(values))):
                raise ValueError(f"specialist_route_{field_name}_not_canonical")
        if self.observed_target_refs != self.expected_target_refs:
            raise ValueError("specialist_route_target_coverage_incomplete")
        unsigned = self.model_dump(mode="json", exclude={"completion_digest"})
        if canonical_sha256(unsigned) != self.completion_digest:
            raise ValueError("specialist_route_completion_digest_mismatch")
        return self


class SpecialistToolObservation(_StrictModel):
    schema_version: Literal[
        "fin_ia_specialist_tool_observation_v1_0", "fin_ia_dell_specialist_tool_observation_v1_0"
    ] = "fin_ia_specialist_tool_observation_v1_0"
    action_attempt_id: str = Field(min_length=1, max_length=500)
    kind: Literal["disclosure", "evidence", "finance"]
    provenance_kind: Literal["direct_tool", "mcp_bridge", "runtime_failure"]
    status: Literal["success", "denied", "empty", "tool_failure"]
    request_digest: str = Field(pattern=_DIGEST_PATTERN)
    references: tuple[SpecialistObservedReference, ...] = ()
    content: tuple[dict[str, Any], ...] = Field(default=(), max_length=64)
    route_completions: tuple[SpecialistRouteCompletion, ...] = Field(
        default=(),
        max_length=16,
    )
    failure: SpecialistToolFailure | None = None
    source_runtime_receipt: RuntimeReceipt | None = None
    runtime_receipt: RuntimeReceipt
    observation_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_observation(self) -> "SpecialistToolObservation":
        if self.provenance_kind == "mcp_bridge":
            if (
                self.source_runtime_receipt is None
                or self.source_runtime_receipt.kind != "tool"
                or self.source_runtime_receipt.actor != f"{self.kind}_tool"
                or self.runtime_receipt.kind != "host"
                or self.runtime_receipt.actor
                not in {"specialist_agentic_mcp_bridge", "dell_specialist_agentic_mcp_bridge"}
            ):
                raise ValueError("specialist_observation_mcp_identity_invalid")
        elif self.provenance_kind == "direct_tool":
            if (
                self.source_runtime_receipt is not None
                or self.runtime_receipt.kind != "tool"
                or self.runtime_receipt.actor != f"{self.kind}_tool"
            ):
                raise ValueError("specialist_observation_tool_identity_invalid")
        elif (
            self.source_runtime_receipt is not None
            or self.status != "tool_failure"
            or self.runtime_receipt.kind != "host"
            or self.runtime_receipt.actor
            not in {"specialist_agentic_runtime", "dell_specialist_agentic_runtime"}
        ):
            raise ValueError("specialist_observation_runtime_failure_identity_invalid")
        if self.runtime_receipt.request_digest != self.request_digest:
            raise ValueError("specialist_observation_request_receipt_mismatch")
        if self.status == "tool_failure":
            if self.failure is None or self.runtime_receipt.status != "failure":
                raise ValueError("specialist_observation_failure_invalid")
        elif self.failure is not None or self.runtime_receipt.status != "success":
            raise ValueError("specialist_observation_success_invalid")
        if self.status in {"denied", "empty", "tool_failure"} and self.references:
            raise ValueError("specialist_observation_non_success_refs_forbidden")
        completion_route_ids = tuple(
            row.route_obligation_id for row in self.route_completions
        )
        if len(completion_route_ids) != len(set(completion_route_ids)):
            raise ValueError("specialist_observation_route_completion_duplicate")
        if self.route_completions and (
            self.kind != "evidence"
            or self.status != "success"
            or self.provenance_kind != "mcp_bridge"
        ):
            raise ValueError("specialist_observation_route_completion_invalid")
        expected_output_digest = canonical_sha256(
            {
                "schema_version": self.schema_version,
                "action_attempt_id": self.action_attempt_id,
                "kind": self.kind,
                "provenance_kind": self.provenance_kind,
                "status": self.status,
                "request_digest": self.request_digest,
                "references": tuple(
                    row.model_dump(mode="json") for row in self.references
                ),
                "content": self.content,
                "route_completions": tuple(
                    row.model_dump(mode="json")
                    for row in self.route_completions
                ),
                "failure": (
                    self.failure.model_dump(mode="json")
                    if self.failure is not None
                    else None
                ),
                "source_runtime_receipt": (
                    self.source_runtime_receipt.model_dump(mode="json")
                    if self.source_runtime_receipt is not None
                    else None
                ),
            }
        )
        if self.runtime_receipt.output_digest != expected_output_digest:
            raise ValueError("specialist_observation_output_receipt_mismatch")
        unsigned = self.model_dump(mode="json", exclude={"observation_digest"})
        if canonical_sha256(unsigned) != self.observation_digest:
            raise ValueError("specialist_observation_digest_mismatch")
        return self


class SpecialistFeedback(_StrictModel):
    code: str = Field(min_length=1, max_length=240)
    # Runtime-generated diagnostics may describe many already-bounded claims.
    # Do not turn a correct rejection into a fatal error merely because its
    # explanation is long. The provider's total input budget remains enforced.
    message: str = Field(min_length=1)
    owner_layer: Literal["agent", "runtime", "tool", "data"]
    # These are runtime-owned allowed actions, including revision operations.
    # An older fixed count must not prevent delivery of recovery feedback.
    available_next_actions: tuple[str, ...] = Field(min_length=1)
    public_information_gap_proved: Literal[False] = False


class SpecialistNotebook(_StrictModel):
    schema_version: Literal[
        "fin_ia_specialist_notebook_v1_0", "fin_ia_dell_specialist_notebook_v1_0"
    ] = "fin_ia_specialist_notebook_v1_0"
    run_id: str = Field(min_length=1, max_length=240)
    run_invocation_id: str = Field(min_length=1, max_length=240)
    agent_id: str = Field(min_length=1, max_length=240)
    task_id: str = Field(min_length=1, max_length=240)
    branch_id: str = Field(min_length=1, max_length=120)
    task_revision: int = Field(ge=0, le=100)
    owner_data_gate_decision_digest: str = Field(pattern=_DIGEST_PATTERN)
    source_route_catalog_digest: str = Field(pattern=_DIGEST_PATTERN)
    inventory_snapshot_digest: str = Field(pattern=_DIGEST_PATTERN)
    # Lifetime counters across explicit runs; each input still caps its allowance.
    model_turn_count: int = Field(ge=0)
    tool_action_count: int = Field(ge=0)
    required_route_obligation_ids: tuple[str, ...] = Field(
        min_length=0,
        max_length=16,
    )
    satisfied_route_obligation_ids: tuple[str, ...] = Field(
        default=(),
        max_length=16,
    )
    model_turn_records: tuple[SpecialistModelTurnRecord, ...] = ()
    observations: tuple[SpecialistToolObservation, ...] = ()
    feedback: tuple[SpecialistFeedback, ...] = ()
    dispatched_action_digests: tuple[str, ...] = ()
    status: Literal["researching", "submitted", "human_review_required"]
    source_read_enabled: bool = False
    notebook_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_notebook(self) -> "SpecialistNotebook":
        if len(self.required_route_obligation_ids) != len(
            set(self.required_route_obligation_ids)
        ):
            raise ValueError("specialist_notebook_required_route_duplicate")
        if len(self.satisfied_route_obligation_ids) != len(
            set(self.satisfied_route_obligation_ids)
        ):
            raise ValueError("specialist_notebook_satisfied_route_duplicate")
        if not set(self.satisfied_route_obligation_ids).issubset(
            self.required_route_obligation_ids
        ):
            raise ValueError("specialist_notebook_satisfied_route_out_of_scope")
        if len(self.dispatched_action_digests) != len(
            set(self.dispatched_action_digests)
        ):
            raise ValueError("specialist_notebook_action_digest_duplicate")
        if self.tool_action_count != len(self.dispatched_action_digests):
            raise ValueError("specialist_notebook_tool_action_count_mismatch")
        if self.model_turn_count != len(self.model_turn_records):
            raise ValueError("specialist_notebook_model_turn_count_mismatch")
        if tuple(record.turn_index for record in self.model_turn_records) != tuple(
            range(1, self.model_turn_count + 1)
        ):
            raise ValueError("specialist_notebook_model_turn_sequence_invalid")
        unsigned = self.model_dump(mode="json", exclude={"notebook_digest"})
        if "source_read_enabled" not in self.model_fields_set:
            unsigned.pop("source_read_enabled", None)
        if canonical_sha256(unsigned) != self.notebook_digest:
            raise ValueError("specialist_notebook_digest_mismatch")
        return self


class SpecialistCollaborationContext(_StrictModel):
    mode: Literal["verifier", "counter", "repair"]
    target_agent_id: str = Field(min_length=1, max_length=240)
    target_submission: SubmitWorkpaperAction
    target_notebook: SpecialistNotebook
    findings: tuple[WorkpaperReviewFinding, ...] = ()

    @model_validator(mode="after")
    def validate_target_owner(self) -> "SpecialistCollaborationContext":
        if self.target_agent_id != self.target_notebook.agent_id:
            raise ValueError("collaboration_target_owner_mismatch")
        if self.target_notebook.status != "submitted":
            raise ValueError("collaboration_requires_submitted_target")
        return self


class SpecialistToolRequest(_StrictModel):
    schema_version: Literal[
        "fin_ia_specialist_tool_request_v1_0", "fin_ia_dell_specialist_tool_request_v1_0"
    ] = "fin_ia_specialist_tool_request_v1_0"
    action_attempt_id: str = Field(min_length=1, max_length=500)
    run_id: str = Field(min_length=1, max_length=240)
    run_invocation_id: str = Field(min_length=1, max_length=240)
    agent_id: str = Field(min_length=1, max_length=240)
    task: BoundBranchTask
    owner_data_gate_decision_digest: str = Field(pattern=_DIGEST_PATTERN)
    source_route_catalog_digest: str = Field(pattern=_DIGEST_PATTERN)
    inventory_snapshot_digest: str = Field(pattern=_DIGEST_PATTERN)
    disclosure_runtime_state: Literal[
        "current_state_authority_unavailable_fail_closed"
    ] = "current_state_authority_unavailable_fail_closed"
    action: SpecialistAction
    request_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_request_digest(self) -> "SpecialistToolRequest":
        unsigned = self.model_dump(mode="json", exclude={"request_digest"})
        if canonical_sha256(unsigned) != self.request_digest:
            raise ValueError("specialist_tool_request_digest_mismatch")
        return self


class SpecialistHumanReviewHandoff(_StrictModel):
    """Terminal handoff until a canonical durable intervention path exists."""

    schema_version: Literal[
        "fin_ia_specialist_human_review_handoff_v1_0", "fin_ia_dell_specialist_human_review_handoff_v1_0"
    ] = "fin_ia_specialist_human_review_handoff_v1_0"
    handoff_id: str = Field(min_length=1, max_length=240)
    run_id: str = Field(min_length=1, max_length=240)
    run_invocation_id: str = Field(min_length=1, max_length=240)
    agent_id: str = Field(min_length=1, max_length=240)
    task_id: str = Field(min_length=1, max_length=240)
    branch_id: str = Field(min_length=1, max_length=120)
    owner_data_gate_decision_digest: str = Field(pattern=_DIGEST_PATTERN)
    source_route_catalog_digest: str = Field(pattern=_DIGEST_PATTERN)
    inventory_snapshot_digest: str = Field(pattern=_DIGEST_PATTERN)
    notebook_digest: str = Field(pattern=_DIGEST_PATTERN)
    trigger: Literal["model_request", "model_turn_ceiling", "tool_action_ceiling", "model_execution_failure"]
    reason_code: str = Field(min_length=1, max_length=240)
    continuation_authorized: Literal[False] = False
    required_resume_authority: Literal[
        "canonical_intervention_authority_unavailable"
    ] = "canonical_intervention_authority_unavailable"
    server_checkpoint_binding_state: Literal[
        "qualification_terminal_not_server_bound"
    ] = "qualification_terminal_not_server_bound"
    handoff_digest: str = Field(pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def validate_handoff_digest(self) -> "SpecialistHumanReviewHandoff":
        unsigned = self.model_dump(mode="json", exclude={"handoff_digest"})
        if canonical_sha256(unsigned) != self.handoff_digest:
            raise ValueError("specialist_human_review_handoff_digest_mismatch")
        return self


class SpecialistAgenticState(TypedDict, total=False):
    context_releases: list[dict[str, Any]]
    context_reopen_turns: dict[str, int]
    authoring_context: dict[str, Any]
    research_working_state: dict[str, Any]
    pending_working_state_update: dict[str, Any] | None
    research_context_checkpoint_accepted: bool
    runtime_progress: dict[str, Any]
    lead_assistance_history: list[dict[str, Any]]
    schema_version: str
    run_id: str
    run_invocation_id: str
    agent_id: str
    task: dict[str, Any]
    required_route_obligation_ids: tuple[str, ...]
    l0_context: dict[str, Any]
    max_model_turns: int
    max_tool_actions: int
    collaboration_context: dict[str, Any] | None
    task_context: dict[str, Any] | None
    required_source_checks: list[dict[str, Any]]
    revision_targets: dict[str, str]
    workpaper_change_history: list[dict[str, Any]]
    revision_target_origins: dict[str, Any]
    revision_tracking_version: int
    last_edit_feedback: dict[str, Any]
    pending_workpaper_revision: dict[str, Any] | None
    workpaper_draft: dict[str, Any] | None
    notebook: dict[str, Any]
    pending_action: dict[str, Any] | None
    tool_results: list[dict[str, Any]]
    # Native-state provenance for archived turns; not model-editable input.
    model_turn_invocations: dict[str, str]
    delegated_work: dict[str, Any]
    dependency_readbacks: dict[str, Any]
    lead_assistance_acknowledged: int
    final_submission: dict[str, Any] | None
    last_submission_attempt: dict[str, Any] | None
    human_review_handoff: dict[str, Any] | None
    review_reason: str | None
    review_trigger: str | None
    phase: str


ModelTurnPort = Callable[[Mapping[str, Any]], Mapping[str, Any]]
SpecialistToolPort = Callable[[Mapping[str, Any]], Mapping[str, Any]]


@dataclass(frozen=True)
class SpecialistAgenticDependencies:
    model_turn: ModelTurnPort
    evidence_tool: SpecialistToolPort
    finance_tool: SpecialistToolPort
    turn_source: SpecialistModelTurnSource = "scripted_qualification"
    expected_graph_input_digest: str | None = None
    method_reader: Callable[[str], Mapping[str, Any]] | None = None
    enforce_case_route_requirements: bool = True
    # Real model qualification is still open. Production uses the existing full
    # submission/error-feedback path; only isolated qualification opts in.
    allow_workpaper_field_edits: bool = False
    subtask_runner: Callable | None = None
    working_state_enabled: bool = False
    authoring_enabled: bool = False
    authoring_domain: str = 'finance'
    lead_assistance: Callable | None = None
    dependency_reader: Callable | None = None
    restore_source_observations: Callable | None = None
    # Live shared-run allowance supplied by the scheduler, not a fresh node quota.
    remaining_model_requests: Callable[[], int] | None = None
    reader_observation: Callable | None = None


_ACTION_ADAPTER = TypeAdapter(SpecialistAction)
_DECISION_ADAPTER = TypeAdapter(SpecialistDecision)


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def _validate_model_json(model: type[BaseModel], value: Any, *, code: str) -> Any:
    try:
        return model.model_validate_json(
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        )
    except Exception:
        raise SpecialistAgenticGraphError(code) from None


def _validate_action(value: Any) -> SpecialistAction:
    try:
        return _ACTION_ADAPTER.validate_json(
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        )
    except Exception:
        raise SpecialistAgenticGraphError(
            "specialist_model_action_invalid"
        ) from None


def _validate_decision(value: Any) -> SpecialistDecision:
    try:
        return _DECISION_ADAPTER.validate_json(
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        )
    except Exception:
        raise SpecialistAgenticGraphError("specialist_model_action_invalid") from None


def _build_notebook(**fields: Any) -> SpecialistNotebook:
    body = {
        "schema_version": "fin_ia_specialist_notebook_v1_0",
        **fields,
    }
    body = _jsonable(body)
    return SpecialistNotebook.model_validate_json(json.dumps(
        {**body, "notebook_digest": canonical_sha256(body)}, ensure_ascii=False, allow_nan=False))


def _replace_notebook(
    notebook: SpecialistNotebook,
    **updates: Any,
) -> SpecialistNotebook:
    body = notebook.model_dump(mode="json", exclude={"notebook_digest"})
    body.update({key: _jsonable(value) for key, value in updates.items()})
    return _validate_model_json(
        SpecialistNotebook,
        {**body, "notebook_digest": canonical_sha256(body)},
        code="specialist_notebook_update_invalid",
    )


def _model_request(
    *,
    state: SpecialistAgenticState,
    notebook: SpecialistNotebook,
    allow_workpaper_field_edits: bool = False,
    continuation_guidance: str | None = None,
    allow_delegation: bool = False,
    working_state_enabled: bool = False,
    authoring_enabled: bool = False,
    authoring_domain: str = 'finance',
    method_reader=None,
    remaining_model_requests: int | None = None,
) -> dict[str, Any]:
    l0 = _validate_model_json(
        SpecialistL0Context,
        state["l0_context"],
        code="specialist_l0_context_invalid",
    )
    allowed_actions = [
        "request_evidence",
        "request_finance",
        "submit_workpaper",
        "request_human_review",
    ]
    if state['task']['case_id'].startswith('research:'):
        allowed_actions.remove('request_evidence')
        if not any(row.get('capability_ref') == 'capability:research:financial-fact-query'
                   for row in l0.capability_summaries):
            allowed_actions.remove('request_finance')
    if l0.source_read_enabled:
        allowed_actions.append("request_source")
    if any(row.get("capability_ref") == "capability:research:methods" for row in l0.capability_summaries):
        allowed_actions.append("request_method")
    if any(row.get("capability_ref") == "capability:research:calculator" for row in l0.capability_summaries):
        allowed_actions.append("request_calculation")
    collaboration = state.get("collaboration_context")
    if collaboration and collaboration["mode"] in {"counter", "verifier"}:
        allowed_actions.remove("submit_workpaper")
        allowed_actions.append("submit_review")
    body = {
        "schema_version": SPECIALIST_AGENTIC_GRAPH_SCHEMA_VERSION,
        "agent_id": state["agent_id"],
        "task": state["task"],
        "l0_context": state["l0_context"],
        "notebook": notebook.model_dump(mode="json"),
        "observation_recovery": _observation_recovery_catalog(state, notebook),
        "execution_budget": {
            "max_model_turns": int(state["max_model_turns"]),
            "used_model_turns": notebook.model_turn_count,
            "remaining_model_turns": max(
                int(state["max_model_turns"]) - notebook.model_turn_count,
                0,
            ),
            "max_tool_actions": int(state["max_tool_actions"]),
            "used_tool_actions": notebook.tool_action_count,
            "remaining_tool_actions": max(
                int(state["max_tool_actions"]) - notebook.tool_action_count,
                0,
            ),
            "ceiling_semantics": "hard_anomaly_stop_not_completion_target",
        },
        "allowed_actions": allowed_actions,
        "privacy_contract": {
            "return_structured_action_only": True,
            "hidden_reasoning_must_not_be_returned": True,
            "reason_summary_is_decision_rationale_not_chain_of_thought": True,
        },
    }
    if remaining_model_requests is not None:
        if type(remaining_model_requests) is not int or remaining_model_requests < 0:
            raise SpecialistAgenticGraphError("shared_model_request_budget_invalid")
        budget = body["execution_budget"]
        budget["node_remaining_model_turns"] = budget["remaining_model_turns"]
        budget["shared_remaining_model_requests"] = remaining_model_requests
        budget["remaining_model_turns"] = min(budget["remaining_model_turns"], remaining_model_requests)
        budget["allowance_scope"] = "shared_run_including_this_request_not_reserved_for_this_author"
        budget["stop_behavior"] = "At exhaustion preserve unfinished work; do not claim completion or omit necessary checks. Transport enforces the shared allowance."
    if state.get("tool_results"):
        body["tool_results"] = state["tool_results"]
    if collaboration:
        body["collaboration_context"] = collaboration
    if state.get("task_context") is not None:
        body["task_context"] = state["task_context"]
        if (state['task_context'].get('dependency_workpapers') or state['task_context'].get('saved_source_materials')
                or any(check.get('readback', {}).get('tool') == 'ReadDependencyWorkAction'
                       for finding in state['task_context'].get('revision_feedback', [])
                       for check in finding.get('source_checks', []))):
            allowed_actions.append('read_dependency_work')
        if state['task_context'].get('professional'):
            allowed_actions[:] = [a for a in allowed_actions if a not in {'request_finance','request_evidence'}]
    if l0.source_read_enabled and any('library' in row.get('source_spaces', []) for row in l0.capability_summaries):
        from sec_agent.research_foundation.source_document_navigation import LIBRARY_SOURCE_ROUTING_GUIDANCE
        body['task_context'] = {**body.get('task_context', {}),
                               'source_routing_guidance': LIBRARY_SOURCE_ROUTING_GUIDANCE}
    if state.get("required_source_checks"):
        body["task_context"] = {**(body.get("task_context") or {}),
            "source_check_guidance": SOURCE_CHECK_GUIDANCE,
            "required_source_checks": source_check_progress(state["required_source_checks"], notebook.model_dump(mode="json"))}
    if allow_delegation and not collaboration:
        allowed_actions.extend(["delegate_subtasks", "read_delegated_work"])
        body["task_context"] = {**(body.get("task_context") or {}), "delegation_guidance": DELEGATION_GUIDANCE,
            "delegated_work": [{"subtask_id": key, "objective": row["assignment"]["objective"],
                "phase": row["result"].get("phase"), "outcome": row["outcome"]}
                for key, row in state.get("delegated_work", {}).items()]}
    if continuation_guidance:
        # A new native invocation can add an analyst instruction while retaining
        # the preceding checkpoint. This is input, never a source or authority.
        body["task_context"] = {**body.get("task_context", {}),
            "continuation_guidance": continuation_guidance}
    if working_state_enabled:
        allowed_actions.append("update_research_state")
        allowed_actions.append('read_research_history')
        body["task_context"] = {**body.get("task_context", {}),
            "working_state_guidance": WORKING_STATE_GUIDANCE,
            "research_working_state": state.get("research_working_state"),
            "context_releases": state.get("context_releases", []),
            "pending_working_state_update": state.get("pending_working_state_update"),
            "runtime_progress": state.get("runtime_progress", {}),
            "lead_assistance": state.get("lead_assistance_history", [])[state.get('lead_assistance_acknowledged', 0):],
            "archived_assistance": [{'tool': 'ReadResearchHistoryAction', 'arguments': {
                'section': 'lead_assistance', 'index': i + 1}} for i in range(state.get('lead_assistance_acknowledged', 0))],
            "overall_assignment": state["task"]["objective"]}
        if accepted_context_checkpoint(state):
            body["task_context"]["accepted_restored_checkpoint"] = True
    if authoring_enabled and not collaboration:
        from sec_agent.research_foundation.research_methods import get_research_method
        try:
            preparation_changes = validate_specialist_preparation(state.get('authoring_context') or {},
                owner=state['agent_id'], basis=specialist_basis(state))
            drafting = True
        except ValueError:
            drafting = False
            preparation_changes = []
        selected_methods = [row['role_method'] for row in body['l0_context']['skill_summaries']
                            if isinstance(row.get('role_method'), dict) and row['role_method'].get('method_id')]
        def authoring_method_reader(method_id):
            # Preserve the run-bound direction instructions appended by Studio.
            selected = next((row for row in reversed(selected_methods) if row['method_id'] == method_id), None)
            return selected if selected is not None else (method_reader or get_research_method)(method_id)
        body['l0_context'] = {**body['l0_context'], 'skill_summaries': [
            {k: v for k, v in row.items() if k != 'role_method'} for row in body['l0_context']['skill_summaries']]}
        if not drafting:
            allowed_actions.append('prepare_workpaper')
            allowed_actions.remove('submit_workpaper')
        else:
            allowed_actions[:] = [a for a in allowed_actions if a not in {'delegate_subtasks', 'read_delegated_work'}]
        context = dict(body.get('task_context') or {})
        # Replace irrelevant role instructions, retaining actual task/evidence state.
        for key in ('role_method', 'research_method', 'delegation_guidance'):
            context.pop(key, None)
        context['authoring_context'] = state.get('authoring_context') if drafting else None
        context['changes_since_preparation'] = preparation_changes
        context['stage_methods'] = stage_methods('workpaper' if drafting else 'prepare_workpaper',
            domain=authoring_domain, reader=authoring_method_reader)
        context['authoring_instruction'] = ('Your preparation for this task is retained with its original basis. '
            'Evaluate changes_since_preparation against the current sources, working state and review findings; '
            'update affected judgments in the candidate when needed. Changed inputs do not automatically require another preparation. '
            'Submit the first draft with SubmitWorkpaperAction; save revision batches with SaveWorkpaperEditsAction. '
            'FinalizeWorkpaperRevisionAction validates the saved draft version without full resubmission. Do not repeat preparation because an older note or continuation '
            'instruction still says to prepare. Preserve original evidence and unresolved limits.' if drafting else
            'Complete the assigned research, then call PrepareWorkpaperAction with your public effective state before final submission. No final submission until prepared.')
        body['task_context'] = context
    from .submission_reference_feedback import refresh_reference_feedback, refresh_terminal_receipts
    from .revision_submission_state import revision_attempt_view, accepted_baseline
    last = refresh_reference_feedback(revision_attempt_view(state),
        notebook.model_dump(mode="json"), state.get("delegated_work"))
    if body.get("tool_results"):
        body["tool_results"] = refresh_terminal_receipts(body["tool_results"], last)
    if (last.get("accepted") is False and notebook.model_turn_records
            and isinstance(notebook.model_turn_records[-1].action, (SubmitWorkpaperAction, SubmitReviewAction))):
        # Old checkpoints may contain a direct terminal action, without a native
        # ToolNode receipt. Preserve its real rejection at the tool-call boundary
        # during recovery; source reads and human-review handoffs do not qualify.
        body["terminal_result"] = {"accepted": False,
            "feedback": last.get("feedback", []),
            "validation_issues": last.get("validation_issues", [])}
    baseline = accepted_baseline(state)
    if last.get('submission_status') == 'not_submitted':
        body['revision_submission_status'] = {'status': 'not_submitted',
            'baseline_accepted': True, 'baseline_digest': baseline['submission_digest']}
        if (notebook.model_turn_records
                and notebook.model_turn_records[-1].turn_index == baseline['through_model_turn']
                and isinstance(notebook.model_turn_records[-1].action, (SubmitWorkpaperAction, SubmitReviewAction))):
            body['terminal_result'] = {'accepted': True, 'feedback': [], 'validation_issues': []}
    candidate = last.get("arguments")
    draft = state.get("workpaper_draft")
    if draft:
        from .workpaper_drafts import current_draft
        draft = current_draft(state)
        candidate = draft["arguments"]
    if "submit_workpaper" in allowed_actions and isinstance(candidate, dict) and candidate.get("action") == "submit_workpaper" and not last.get("accepted"):
        from .revision_guidance import AUTHOR_REVISION_GUIDANCE
        # Refresh the request view on resume too; do not append to stale guidance.
        body["task_context"] = {**body.get("task_context", {}), "revision_instruction": AUTHOR_REVISION_GUIDANCE}
        if allow_workpaper_field_edits:
            allowed_actions.extend(["save_workpaper_edits", "finalize_workpaper_revision"])
        body["submission_to_repair"] = {"base_submission_digest": canonical_sha256(candidate), "candidate": candidate}
        body['submission_to_repair']['calculation_binding_issues'] = calculation_binding_issues(
            candidate, notebook.model_dump(mode='json'),
            (state.get('last_submission_attempt') or {}).get('arguments'))
        from .period_relations import workpaper_period_checks, project_period_receipt
        body['submission_to_repair']['period_relation_checks'] = workpaper_period_checks(candidate)
        if draft:
            body["submission_to_repair"]["draft_state"] = {k: deepcopy(draft.get(k)) for k in ("digest", "baseline_digest", "saved_batches", "changed_paths", "latest_changed_paths", "draft_issues", "change_status")}
            from .workpaper_drafts import current_draft_issues
            body["submission_to_repair"]["draft_state"]["draft_issues"] = current_draft_issues(candidate)
            body["revision_submission_status"] = {"status": "draft_saved_not_submitted", "accepted": False}
        targets = revision_progress(state, candidate)
        body["submission_to_repair"].update(
            edit_progress=targets, last_edit_feedback=project_period_receipt(state.get("last_edit_feedback")),
            current_candidate_digest=canonical_sha256(candidate),
            validation_feedback={"issues": last.get("validation_issues", []),
                "validated_candidate_digest": last.get("validated_candidate_digest"),
                "binding": ("current_candidate" if (last.get("validated_candidate_digest") == canonical_sha256(candidate)
                    or last.get("submitted_draft_digest") == canonical_sha256(candidate))
                    else "legacy_or_attempt_feedback_not_confirmed_for_current_candidate"),
                "origin": "runtime_submission_validation",
                "notice": "Use precise current-candidate locations for repair. Older notebook feedback is history; "
                    "it does not establish an unresolved error in a later candidate. Unbound feedback requires checking the current value."})
        if allow_workpaper_field_edits:
            # An existing candidate is edited and assembled by the runtime.
            # Do not offer two competing submission protocols for this stage.
            allowed_actions.remove("submit_workpaper")
            body["submission_to_repair"]["submission_contract"] = workpaper_revision_contract()
            pending = state.get("pending_workpaper_revision") or {}
            if pending:
                # Re-evaluate old checkpoint errors with the current validator;
                # never apply or silently repair the author's proposed content.
                try:
                    proposal = ReviseWorkpaperAction.model_validate_json(json.dumps({
                        "action": "revise_workpaper", "context_digest": "0" * 64,
                        "reason_summary": "Validate saved edit paths for current feedback.",
                        "base_submission_digest": pending["base_submission_digest"], "edits": pending["edits"]}))
                    if draft and proposal.base_submission_digest != draft['digest']:
                        from .draft_rebase import assess_draft_rebase
                        assessment = assess_draft_rebase(draft, proposal)
                        if assessment['conflicts']:
                            raise WorkpaperEditError('workpaper_edit_base_conflict', assessment['conflicts'])
                        proposal = proposal.model_copy(update={'base_submission_digest': draft['digest']})
                    apply_workpaper_edits(candidate, proposal)
                except WorkpaperEditError as exc:
                    body["submission_to_repair"]["pending_edit_validation"] = {
                        "pending_revision_digest": pending["digest"], "issues": exc.issues,
                        "current_base_submission_digest": canonical_sha256(candidate),
                        "next_action": "The pending proposal is retained, not applied. Reconcile affected fields against the current candidate, then send only edit_corrections with this pending_revision_digest and current_base_submission_digest. Other pending edits are reused; existing saved batches are preserved."}
                except (ValueError, KeyError):
                    pass  # Existing schema feedback remains authoritative.
    return {**body, "context_digest": canonical_sha256(body)}


def _build_model_turn_record(
    *,
    turn_index: int,
    request: Mapping[str, Any],
    action: SpecialistDecision,
    turn_source: SpecialistModelTurnSource,
    runtime_receipt: RuntimeReceipt | None,
) -> SpecialistModelTurnRecord:
    body = {
        "schema_version": "fin_ia_specialist_model_turn_record_v1_1",
        "turn_index": turn_index,
        "turn_source": turn_source,
        "model_execution_evidence": turn_source == "provider_model",
        "context_digest": request["context_digest"],
        "action": action.model_dump(mode="json"),
        "action_digest": canonical_sha256(action.model_dump(mode="json")),
        "runtime_receipt": (
            runtime_receipt.model_dump(mode="json")
            if runtime_receipt is not None
            else None
        ),
    }
    return _validate_model_json(
        SpecialistModelTurnRecord,
        {**body, "turn_record_digest": canonical_sha256(body)},
        code="specialist_model_turn_record_invalid",
    )


def _action_attempt_id(
    state: SpecialistAgenticState,
    *,
    notebook: SpecialistNotebook,
    action: SpecialistAction,
    turn_index: int | None = None,
) -> str:
    digest = canonical_sha256(
        {
            "run_invocation_id": state["run_invocation_id"],
            "agent_id": state["agent_id"],
            "task_id": notebook.task_id,
            "model_turn_count": notebook.model_turn_count if turn_index is None else turn_index,
            "action": action.model_dump(mode="json"),
        }
    )
    return f"action-attempt:{digest[:32]}"


def _semantic_action_digest(action: SpecialistAction) -> str:
    """Identify a repeated tool request independently of a fresh context hash."""

    return canonical_sha256(
        action.model_dump(
            mode="json",
            exclude={"context_digest", "reason_summary"},
        )
    )


def _saved_read_observation(state, notebook, action):
    """Recover an exact successful read from this task's native checkpoint.

    A projected ToolMessage can be read again without dispatching or charging a
    new tool action. Failed/denied reads and control actions are never replayed.
    Bind through the original action attempt, not observation list positions
    (method reads also occupy the dispatch ledger).
    """
    if not isinstance(action, (RequestEvidenceAction, RequestFinanceAction,
                               RequestCalculationAction, RequestSourceAction)):
        return None
    digest = _semantic_action_digest(action)
    if digest not in notebook.dispatched_action_digests:
        return None
    observations = {item.action_attempt_id: item for item in notebook.observations}
    for record in notebook.model_turn_records:
        decision = record.action
        if isinstance(decision, SpecialistNativeToolBatch):
            originals = []
            for call in decision.tool_calls:
                if isinstance(call, SpecialistNativeToolCall):
                    try:
                        originals.append(_validate_action(call.args))
                    except (ValueError, SpecialistAgenticGraphError):
                        continue
        else:
            originals = [decision]
        for original in originals:
            if _semantic_action_digest(original) != digest:
                continue
            original_state = {**state, "run_invocation_id": state.get("model_turn_invocations", {}).get(
                str(record.turn_index), state["run_invocation_id"])}
            attempt = _action_attempt_id(original_state, notebook=notebook, action=original,
                                         turn_index=record.turn_index)
            observation = observations.get(attempt)
            if observation is not None and observation.status == "success" and observation.failure is None:
                return observation
    return None


def _observation_recovery_catalog(state, notebook):
    """Bind request-only locators through the same exact replay path as tools.

    Never infer a reader from a source ID or zip observations to model turns:
    parallel batches, method reads and rejected actions break that alignment.
    Unmatched/imported observations keep their full body in the request.
    """
    catalog = {key: deepcopy(value) for key, value in state.get('dependency_readbacks', {}).items()
               if key in {obs.observation_digest for obs in notebook.observations}}
    for record in notebook.model_turn_records:
        decision = record.action
        if isinstance(decision, SpecialistNativeToolBatch):
            actions = []
            for call in decision.tool_calls:
                if isinstance(call, SpecialistNativeToolCall):
                    try:
                        actions.append(_validate_action(call.args))
                    except (ValueError, SpecialistAgenticGraphError):
                        continue
        else:
            actions = [decision]
        for action in actions:
            # Financial results remain by default, but now also have a verified
            # saved-read route for explicit author dismissal and recovery.
            if not isinstance(action, (RequestEvidenceAction, RequestSourceAction, RequestFinanceAction, RequestCalculationAction)):
                continue
            saved = _saved_read_observation(state, notebook, action)
            if saved is None:
                continue
            catalog.setdefault(saved.observation_digest, {
                "read_tool": type(action).__name__,
                "arguments": action.model_dump(mode="json", exclude={"context_digest"}),
                "saved_observation_id": saved.observation_digest,
                "batch_turn": max(record.turn_index, state.get("context_reopen_turns", {}).get(saved.observation_digest, 0)),
                "notice": "Repeat these arguments with current execution binding to read the exact saved "
                    "successful observation in this task. No new source dispatch; not new evidence.",
            })
    return catalog


def _build_tool_request(
    state: SpecialistAgenticState,
    *,
    notebook: SpecialistNotebook,
    action: SpecialistAction,
) -> SpecialistToolRequest:
    l0 = _validate_model_json(
        SpecialistL0Context,
        state["l0_context"],
        code="specialist_l0_context_invalid",
    )
    body = {
        "schema_version": "fin_ia_specialist_tool_request_v1_0",
        "action_attempt_id": _action_attempt_id(
            state,
            notebook=notebook,
            action=action,
        ),
        "run_id": state["run_id"],
        "run_invocation_id": state["run_invocation_id"],
        "agent_id": state["agent_id"],
        "task": state["task"],
        "owner_data_gate_decision_digest": (
            l0.owner_data_gate_decision_digest
        ),
        "source_route_catalog_digest": l0.source_route_catalog_digest,
        "inventory_snapshot_digest": l0.inventory_snapshot_digest,
        "disclosure_runtime_state": l0.disclosure_runtime_state,
        "action": action.model_dump(mode="json"),
    }
    return _validate_model_json(
        SpecialistToolRequest,
        {**body, "request_digest": canonical_sha256(body)},
        code="specialist_tool_request_invalid",
    )


def _feedback(
    code: str,
    message: str,
    *,
    owner_layer: Literal["agent", "runtime", "tool", "data"],
    next_actions: tuple[str, ...],
) -> SpecialistFeedback:
    return SpecialistFeedback(
        code=code,
        message=message,
        owner_layer=owner_layer,
        available_next_actions=next_actions,
        public_information_gap_proved=False,
    )


def _quote_issue_location(error, submission, notebook):
    """Locate the exact rejected value; candidates are navigation, not repairs."""
    if not error.startswith("source_quote_not_in_observed_passage:"):
        return None
    for claim_index, claim in enumerate(submission.claims):
        for source_id, value in claim.citation_quotes.items():
            quotes = value if isinstance(value, list) else [value]
            for quote_index, quote in enumerate(quotes):
                prefix = (f"source_quote_not_in_observed_passage:{source_id}:"
                    f"claim={claim.claim_id}:quote_index={quote_index}:")
                if not error.startswith(prefix):
                    continue
                passages = [str(item.get("passage", "")) for obs in notebook.observations
                    for item in obs.content if item.get("passage_id") == source_id]
                lines = list(dict.fromkeys(line for p in passages for line in p.splitlines()
                    if line.strip() and len(line) <= 2000))
                location = ["claims", claim_index, "citation_quotes", source_id] + ([quote_index] if isinstance(value, list) else [])
                return {"location": location, "path": jsonpatch.JsonPointer.from_parts(location).path,
                    "type": "source_quote_not_in_observed_passage", "message": error,
                    "claim_id": claim.claim_id, "source_id": source_id, "submitted_quote": quote,
                    "source_line_candidates": get_close_matches(quote, lines, n=3, cutoff=.65),
                    "origin": "runtime_quote_navigation_not_confirmation",
                    "instruction": "Inspect candidate lines in their original source context; candidates may differ "
                        "in period, value or meaning. Use SaveWorkpaperEditsAction to save only this candidate field "
                        "with exact original text after checking support. No quote or claim has been auto-corrected."}
    return None


def _normalize_submission_quotes(submission, notebook):
    """Reuse the reviewer's strict layout parser, preserving original arguments."""
    from .evidence_resolution import resolve_quote
    value = submission.model_dump(mode="json")
    records = []
    for index, claim in enumerate(submission.claims):
        for source_id, raw in claim.citation_quotes.items():
            bodies = list(dict.fromkeys(str(item.get("passage", "")) for obs in notebook.observations
                for item in obs.content if item.get("passage_id") == source_id))
            if len(bodies) != 1:
                continue
            quotes = raw if isinstance(raw, list) else [raw]
            for quote_index, quote in enumerate(quotes):
                if contains_source_quote(bodies[0], quote):
                    continue
                exact, record = resolve_quote(bodies[0], quote)
                if record is None:
                    continue
                location = ["claims", index, "citation_quotes", source_id] + ([quote_index] if isinstance(raw, list) else [])
                path = jsonpatch.JsonPointer.from_parts(location).path
                value = jsonpatch.apply_patch(value, [{"op":"replace", "path":path, "value":exact}])
                records.append({**record, "location":location, "claim_id":claim.claim_id, "source_id":source_id})
    normalized = SubmitWorkpaperAction.model_validate_json(json.dumps(value)) if records else submission
    return normalized, records


def _submission_errors(
    submission: SubmitWorkpaperAction,
    notebook: SpecialistNotebook,
    *, enforce_case_route_requirements: bool = True, enforce_calculation_bindings: bool = True,
) -> tuple[str, ...]:
    errors: list[str] = []
    references: dict[str, SpecialistObservedReference] = {}
    for observation in notebook.observations:
        for reference in observation.references:
            prior = references.get(reference.ref_id)
            if prior is not None and prior != reference:
                if (prior.authority_state == reference.authority_state == "retrieval_candidate"
                        and not any((prior.writer_citable, reference.writer_citable,
                                     prior.numeric_fact_authority, reference.numeric_fact_authority))):
                    # A source-location candidate may have different previews
                    # across catalog/outline/search. Neither view is citable;
                    # its changing preview must not poison unrelated evidence.
                    # Immutable citable source/fact conflicts still fail below.
                    continue
                errors.append(f"reference_identity_conflict:{reference.ref_id}")
                continue
            references[reference.ref_id] = reference
    missing_routes = sorted(
        set(notebook.required_route_obligation_ids)
        - set(notebook.satisfied_route_obligation_ids)
    )
    if not enforce_case_route_requirements:
        # The historical case route ledger describes its original coverage,
        # not a new user question. Keep it intact; validate every actual claim
        # below without pretending that unrelated case routes were satisfied.
        pass
    elif notebook.source_read_enabled and notebook.branch_id == "Q1_ISSUER_TRUTH":
        # Owner-approved division of work: issuer narrative and S2 financial
        # observations can arrive in different actions/periods. Do not claim
        # that the original all-Reviewed route receipt has been satisfied.
        items = [item for obs in notebook.observations for item in obs.content]
        f2_ids = {str(item.get("evidence_id")) for item in items
                  if item.get("result_state") == "reviewed_evidence"
                  and item.get("source_family_ref") == "F2_DELL_IR_EARNINGS"}
        cited_evidence = {ref for c in submission.claims for ref in c.evidence_ids}
        cited_facts = {ref for c in submission.claims for ref in c.fact_ids}
        if not f2_ids.intersection(cited_evidence):
            errors.append("q1_issuer_narrative_source_required")
        if not any(r.authority_state == "numeric_fact" and ref in cited_facts
                   for ref, r in references.items()):
            errors.append("q1_s2_financial_source_required")
    elif notebook.source_read_enabled and missing_routes:
        # The approved source-read profile permits source-grounded workpapers
        # for semantic review, not promotion into the Reviewed index. Preserve
        # the incomplete route ledger; a cited exact passage plus explicit
        # limitations is a separate admissible research input. Relevance and
        # completeness remain reviewer judgments, not source-family tag rules.
        cited = {ref for claim in submission.claims for ref in claim.evidence_ids}
        if not any(ref in cited and value.authority_state == "source_bound_passage"
                   and value.writer_citable for ref, value in references.items()):
            errors.append("source_read_alternative_requires_observed_cited_passage")
        if not submission.open_gaps:
            errors.append("incomplete_reviewed_routes_require_explicit_open_gaps")
    else:
        errors.extend(f"required_route_unsatisfied:{route_id}" for route_id in missing_routes)
    if submission.terminal_state == "bounded_gap":
        errors.append("bounded_gap_requires_canonical_gap_eligibility_receipt")
    for claim in submission.claims:
        from .source_fact_checks import fact_consistency_issues
        cited_passages = [item for obs in notebook.observations for item in obs.content
            if item.get('result_state') == 'source_bound_passage'
            and item.get('passage_id') in claim.evidence_ids and item.get('passage')]
        cited_texts = [str(item['passage']) for item in cited_passages]
        source_contexts = [str(item.get(key, '')) for item in cited_passages
                           for key in ('fiscal_period', 'title', 'section_path')]
        # Derived/scenario values need not equal a source amount. Their operand
        # and calculator receipt checks below remain authoritative for arithmetic.
        fact_issues = fact_consistency_issues(claim.statement, cited_texts,
            source_contexts=source_contexts) if claim.kind in {'reported_fact', 'numeric_fact'} else []
        for issue in fact_issues:
            errors.append('source_fact_consistency:' + claim.claim_id + ':' + json.dumps(issue, ensure_ascii=False)
                + ':preserve_original_unit_or_explicit_fiscal_label;read_and_cite_distinct_support_if_needed')
        # Current CALC references are each checked by the shared lineage checker
        # below, including inference claims. Keep the original no-receipt/legacy
        # namespace check without a second, weaker "one good CALC is enough" rule.
        typed_calcs_checked = enforce_calculation_bindings and any(
            ref.startswith('CALC::') for ref in claim.fact_ids)
        if claim.kind == "calculation" and not typed_calcs_checked and not any(
            references.get(ref) and references[ref].authority_state == "non_authoritative_metric"
            and any(item.get("calculation_id") == ref and item.get("arithmetic_verified") is True
                    and item.get("numeric_fact_authority") is False
                    for obs in notebook.observations for item in obs.content)
            for ref in claim.fact_ids
        ):
            errors.append(
                f"calculation_requires_canonical_receipt:{claim.claim_id}:"
                "request_calculation_with_observed_source_operands_and_cite_the_returned_CALC_ID_in_fact_ids;"
                "or_request_finance_for_a_disclosed_S2_derived_metric_and_use_numeric_fact;"
                "do_not_relabel_unverified_arithmetic_as_fact_or_inference"
            )
        for evidence_id in claim.evidence_ids:
            reference = references.get(evidence_id)
            if reference is None:
                errors.append(f"unknown_evidence_id:{evidence_id}")
            elif not reference.writer_citable:
                errors.append(f"non_evidence_reference_cited:{evidence_id}")
            elif reference.authority_state == "source_bound_passage":
                passages = [item for obs in notebook.observations for item in obs.content
                            if item.get("passage_id") == evidence_id]
                value = claim.citation_quotes.get(evidence_id, "")
                quotes = value if isinstance(value, list) else [value]
                for index, quote in enumerate(quotes or [""]):
                    if not any(contains_source_quote(str(p.get("passage", "")), quote) for p in passages):
                        errors.append(
                            f"source_quote_not_in_observed_passage:{evidence_id}:"
                            f"claim={claim.claim_id}:quote_index={index}:"
                            "copy_exact_contiguous_source_text;use_a_list_for_separate_spans;"
                            "do_not_remove_the_reference_while_retaining_the_assertion_in_prose"
                        )
                if not claim.authority_note:
                    errors.append(f"source_passage_requires_authority_note:{claim.claim_id}")
        for fact_id in claim.fact_ids:
            reference = references.get(fact_id)
            if reference is None:
                errors.append(f"unknown_fact_id:{fact_id}")
                continue
            allowed_fact_states = FACT_STATES[claim.kind]
            if reference.authority_state not in allowed_fact_states:
                errors.append(
                    f"fact_reference_authority_invalid:{claim.kind}:{fact_id}"
                )
        if claim.kind in {"reported_fact", "numeric_fact", "calculation", "inference"} and not (
            claim.evidence_ids or claim.fact_ids
        ):
            errors.append(f"unsupported_deliverable_claim:{claim.claim_id}")
    if enforce_calculation_bindings:
        errors.extend('calculation_binding:' + issue['code'] + ':' + issue['source_id']
            for issue in calculation_binding_issues(submission.model_dump(mode='json'), notebook.model_dump(mode='json'))
            if issue['blocking'])
    return tuple(dict.fromkeys(errors))


def _review_submission_errors(
    review: SubmitReviewAction,
    notebook: SpecialistNotebook,
    context: Mapping[str, Any] | None,
) -> tuple[str, ...]:
    """Identity/ref/anchor checks only; never pretend to evaluate semantics."""
    if not context or context.get("mode") not in {"verifier", "counter"}:
        return ("review_role_not_authorized",)
    target = context["target_submission"]
    if review.target_submission_digest != canonical_sha256(target):
        return ("review_target_revision_mismatch",)
    texts = [str(target[key]) for key in ("thesis", "mechanism", "narrative_markdown")]
    texts.extend(target.get("counterevidence", ()))
    texts.extend(target.get("what_would_change", ()))
    texts.extend(target.get("open_gaps", ()))
    texts.extend(c["statement"] for c in target.get("claims", ()))
    claims = {c["claim_id"] for c in target.get("claims", ())}
    refs = {r.ref_id for obs in notebook.observations for r in obs.references}
    errors = []
    for finding in review.findings:
        if not any(finding.target_quote in text for text in texts):
            errors.append(f"review_anchor_not_in_target:{finding.finding_id}")
        if not set(finding.affected_claim_ids).issubset(claims):
            errors.append(f"review_unknown_target_claim:{finding.finding_id}")
        if not set(finding.evidence_refs).issubset(refs):
            errors.append(f"review_unobserved_reference:{finding.finding_id}")
    return tuple(errors)


def build_specialist_agentic_state_graph(
    *,
    dependencies: SpecialistAgenticDependencies,
    recovery_state: Mapping[str, Any] | None = None,
    revision_feedback: list[dict[str, Any]] | None = None,
) -> StateGraph[SpecialistAgenticState]:
    """Build one cyclic Specialist graph with injected model and tool ports."""

    def initialize(
        state: SpecialistAgenticState,
    ) -> SpecialistAgenticState:
        validated = _validate_model_json(
            SpecialistAgenticInput,
            state,
            code="specialist_agentic_input_invalid",
        )
        if (
            dependencies.expected_graph_input_digest is not None
            and canonical_sha256(validated.model_dump(mode="json"))
            != dependencies.expected_graph_input_digest
        ):
            raise SpecialistAgenticGraphError(
                "specialist_agentic_input_binding_invalid"
            )
        collaboration = None
        if validated.collaboration_context is not None:
            collaboration = _validate_model_json(SpecialistCollaborationContext,
                validated.collaboration_context, code="collaboration_context_invalid")
            prior = collaboration.target_notebook
            if (prior.branch_id != validated.task.branch_id
                or prior.owner_data_gate_decision_digest != validated.l0_context.owner_data_gate_decision_digest
                or prior.inventory_snapshot_digest != validated.l0_context.inventory_snapshot_digest
                or prior.source_route_catalog_digest != validated.l0_context.source_route_catalog_digest
                or set(prior.required_route_obligation_ids) != set(validated.required_route_obligation_ids)):
                raise SpecialistAgenticGraphError("collaboration_data_scope_mismatch")
            if (collaboration.mode == "repair") != (validated.agent_id == collaboration.target_agent_id):
                raise SpecialistAgenticGraphError("collaboration_role_identity_mismatch")
        notebook = _build_notebook(
            run_id=validated.run_id,
            run_invocation_id=validated.run_invocation_id,
            agent_id=validated.agent_id,
            task_id=validated.task.task_id,
            branch_id=validated.task.branch_id,
            task_revision=validated.task.revision,
            owner_data_gate_decision_digest=(
                validated.l0_context.owner_data_gate_decision_digest
            ),
            source_route_catalog_digest=(
                validated.l0_context.source_route_catalog_digest
            ),
            inventory_snapshot_digest=(
                validated.l0_context.inventory_snapshot_digest
            ),
            model_turn_count=0,
            tool_action_count=0,
            required_route_obligation_ids=(
                validated.required_route_obligation_ids
            ),
            satisfied_route_obligation_ids=(collaboration.target_notebook.satisfied_route_obligation_ids if collaboration else ()),
            model_turn_records=(),
            observations=(tuple(row.model_dump(mode="json") for row in collaboration.target_notebook.observations) if collaboration else ()),
            feedback=(),
            dispatched_action_digests=(),
            status="researching",
            source_read_enabled=validated.l0_context.source_read_enabled,
        )
        if recovery_state is not None:
            # Supplied only by the server's parent checkpoint, never graph input.
            # Reuse the canonical notebook; do not promote a rejected candidate.
            prior = _validate_model_json(SpecialistNotebook, recovery_state.get("notebook"),
                                        code="recovery_notebook_invalid")
            revising = bool(revision_feedback)
            same_invocation = (not revising
                and recovery_state.get('run_invocation_id') == validated.run_invocation_id)
            interrupted_at_read_boundary = (same_invocation
                # Native preparation and completed validation feedback also
                # return to model_decide without a pending tool dispatch.
                and recovery_state.get('phase') in {
                    'ready_for_model_decision', 'tool_observation_ready',
                    'typed_feedback_ready', 'model_action_selected',
                    'submission_rejected_with_typed_feedback'}
                and recovery_state.get('pending_action') is None)
            if revising:
                from .revision_guidance import AUTHOR_REVISION_GUIDANCE
                from .workpaper_review_graph import validate_workpaper_state
                validate_workpaper_state(recovery_state)
                revision_candidate = _jsonable(recovery_state["final_submission"])
                if revision_candidate.get("task_note"):
                    # Runtime opens this round's response slots, retaining the
                    # prior author's note in the immutable submitted artifact.
                    revision_candidate["task_note"]["finding_responses"] = []
            if ((not revising and ((recovery_state.get("phase") != "specialist_human_review_handoff_emitted"
                    and not interrupted_at_read_boundary)
                    or recovery_state.get("final_submission") is not None))
                    or recovery_state.get("run_id") != validated.run_id
                    or recovery_state.get("agent_id") != validated.agent_id
                    or recovery_state.get("task") != validated.task.model_dump(mode="json")
                    or prior.task_id != validated.task.task_id
                    or prior.branch_id != validated.task.branch_id
                    or prior.owner_data_gate_decision_digest != notebook.owner_data_gate_decision_digest
                    or prior.source_route_catalog_digest != notebook.source_route_catalog_digest
                    or prior.inventory_snapshot_digest != notebook.inventory_snapshot_digest
                    or set(prior.required_route_obligation_ids) != set(notebook.required_route_obligation_ids)):
                raise SpecialistAgenticGraphError("recovery_task_or_data_scope_mismatch")
            return {**validated.model_dump(mode="json"),
                "task_context": {**_jsonable(recovery_state.get("task_context") or {}), **_jsonable(validated.task_context or {}),
                    **({"revision_feedback": _jsonable(revision_feedback),
                        "accepted_revision_baseline": {
                            "submission_digest": canonical_sha256(recovery_state["final_submission"]),
                            "through_model_turn": prior.model_turn_count,
                            "history_notice": "Earlier source requests and authoring proposals may be marked historical_operation in this request. Their original arguments remain in native history; exact results, failures and saved-read routes remain in observations. A historical request is not proof that it succeeded. Newer proposals, financial requests and calculations are not replaced.",
                            "submission": _jsonable(recovery_state["final_submission"]),
                            "notice": "This is the last accepted workpaper, supplied after native validation. Acceptance covers the submission contract, not research quality. Older failed submissions and tool errors remain audit history; they do not establish an unresolved defect in this baseline. Continue the assigned research revision and evaluate current evidence; do not repeat historical repairs unless the current candidate actually needs them."},
                        "revision_instruction": AUTHOR_REVISION_GUIDANCE} if revising else {})},
                "workpaper_change_history": _jsonable(recovery_state.get("workpaper_change_history", [])),
                "notebook": _replace_notebook(prior, run_invocation_id=validated.run_invocation_id,
                                             status="researching").model_dump(mode="json"),
                # A new user run has its configured allowance. Resuming the
                # same interrupted invocation keeps its original ceiling and
                # lifetime counters, including successful responses before stop.
                "max_model_turns": (recovery_state['max_model_turns'] if same_invocation
                    else prior.model_turn_count + validated.max_model_turns),
                "max_tool_actions": (recovery_state['max_tool_actions'] if same_invocation
                    else prior.tool_action_count + validated.max_tool_actions),
                "last_submission_attempt": ({"arguments": revision_candidate, "accepted": None,
                    "submission_status": "not_submitted", "feedback": []}
                    if revising else _jsonable(recovery_state.get("last_submission_attempt"))),
                **({"revision_targets": {}, "revision_target_origins": {}, "revision_tracking_version": 1}
                   if revising else revision_state(recovery_state)),
                "last_edit_feedback": _jsonable(recovery_state.get("last_edit_feedback", {})),
                "pending_workpaper_revision": None if revising else _jsonable(recovery_state.get("pending_workpaper_revision")),
                "workpaper_draft": None if revising else _jsonable(recovery_state.get("workpaper_draft")),
                "tool_results": _jsonable(recovery_state.get("tool_results", [])),
                "delegated_work": _jsonable(recovery_state.get("delegated_work", {})),
                "dependency_readbacks": _jsonable(recovery_state.get("dependency_readbacks", {})),
                "research_working_state": _jsonable(recovery_state.get("research_working_state")),
                "context_releases": _jsonable(recovery_state.get("context_releases", [])),
                "context_reopen_turns": _jsonable(recovery_state.get("context_reopen_turns", {})),
                "pending_working_state_update": _jsonable(recovery_state.get("pending_working_state_update")),
                "research_context_checkpoint_accepted": accepted_context_checkpoint(recovery_state),
                "authoring_context": _jsonable(recovery_state.get("authoring_context")),
                "runtime_progress": _jsonable(recovery_state.get("runtime_progress", {})),
                "lead_assistance_history": _jsonable(recovery_state.get("lead_assistance_history", [])),
                "lead_assistance_acknowledged": recovery_state.get('lead_assistance_acknowledged', 0),
                "model_turn_invocations": {
                    str(record.turn_index): recovery_state.get("model_turn_invocations", {}).get(
                        str(record.turn_index), recovery_state["run_invocation_id"])
                    for record in prior.model_turn_records},
                "pending_action": None, "final_submission": None, "human_review_handoff": None,
                "review_reason": None, "review_trigger": None, "phase": "ready_for_model_decision"}
        return {
            **validated.model_dump(mode="json"),
            "notebook": notebook.model_dump(mode="json"),
            "pending_action": None,
            "tool_results": [],
            "final_submission": None,
            "last_submission_attempt": None,
            "human_review_handoff": None,
            "review_reason": None,
            "review_trigger": None,
            "phase": "ready_for_model_decision",
        }

    def model_decide(
        state: SpecialistAgenticState,
        config: RunnableConfig,
    ) -> SpecialistAgenticState:
        notebook = _validate_model_json(
            SpecialistNotebook,
            state.get("notebook"),
            code="specialist_notebook_invalid",
        )
        shared_remaining = (dependencies.remaining_model_requests()
            if dependencies.remaining_model_requests is not None else None)
        if shared_remaining is not None:
            if type(shared_remaining) is not int or shared_remaining < 0:
                raise SpecialistAgenticGraphError("shared_model_request_budget_invalid")
            if shared_remaining == 0:
                return {"pending_action": None, "phase": "human_review_required",
                    "review_trigger": "model_turn_ceiling",
                    "review_reason": "shared_model_request_ceiling_reached_no_silent_completion",
                    "notebook": _replace_notebook(notebook, status="human_review_required").model_dump(mode="json")}
        if notebook.model_turn_count >= int(state["max_model_turns"]):
            return {
                "pending_action": None,
                "review_reason": "model_turn_ceiling_reached_no_silent_completion",
                "review_trigger": "model_turn_ceiling",
                "notebook": _replace_notebook(
                    notebook,
                    status="human_review_required",
                ).model_dump(mode="json"),
                "phase": "human_review_required",
            }
        if dependencies.working_state_enabled and state.get("runtime_progress", {}).get("consecutive_no_new_observations", 0) >= 4:
            if dependencies.lead_assistance and len(state.get("lead_assistance_history", [])) < 2:
                return {"pending_action": None, "phase": "lead_assistance_required"}
            return {"pending_action": None, "phase": "human_review_required", "review_trigger": "model_request",
                "review_reason": "repeated_no_progress_after_lead_assistance"}
        request = _model_request(state=state, notebook=notebook,
            remaining_model_requests=shared_remaining,
            authoring_enabled=dependencies.authoring_enabled, authoring_domain=dependencies.authoring_domain, method_reader=dependencies.method_reader,
            working_state_enabled=dependencies.working_state_enabled,
            allow_workpaper_field_edits=dependencies.allow_workpaper_field_edits,
            allow_delegation=dependencies.subtask_runner is not None,
            continuation_guidance=config.get("configurable", {}).get("finsight_continuation_guidance"))
        try:
            raw = dependencies.model_turn(request)
        except Exception as exc:
            # A known failed model operation is a terminal task outcome, not a
            # reason to cancel unrelated LangGraph Send workers. No retry and
            # no partial model response is promoted; native state is retained.
            from .deepseek_structured_agents import DeepSeekStructuredAgentError
            if isinstance(exc, DeepSeekStructuredAgentError) and str(exc) in {
                "deepseek_specialist_input_character_limit_exceeded",
                "deepseek_specialist_single_call_failed",
                "provider_output_truncated_no_partial_promotion",
                "model_structured_parse_failed",
            }:
                return {"tool_results": [], "pending_action": None,
                        "review_reason": str(exc), "review_trigger": "model_execution_failure",
                        "notebook": _replace_notebook(notebook, status="human_review_required").model_dump(mode="json"),
                        "phase": "human_review_required"}
            raise SpecialistAgenticGraphError(
                "specialist_model_turn_failed"
            ) from None
        runtime_receipt: RuntimeReceipt | None = None
        if dependencies.turn_source == "scripted_qualification":
            action = _validate_decision(raw)
        else:
            if not isinstance(raw, Mapping) or set(raw) != {
                "action",
                "runtime_receipt",
            }:
                raise SpecialistAgenticGraphError(
                    "specialist_model_turn_receipt_envelope_invalid"
                )
            action = _validate_decision(raw.get("action"))
            runtime_receipt = _validate_model_json(
                RuntimeReceipt,
                raw.get("runtime_receipt"),
                code="specialist_model_turn_receipt_invalid",
            )
            expected_receipt_kind = (
                "model"
                if dependencies.turn_source == "provider_model"
                else "host"
            )
            expected_receipt_actor = (
                request["agent_id"]
                if dependencies.turn_source == "provider_model"
                else "dell_specialist_saved_response_replay"
            )
            if (
                runtime_receipt.kind != expected_receipt_kind
                or runtime_receipt.status != "success"
                or runtime_receipt.actor != expected_receipt_actor
                or runtime_receipt.request_digest != canonical_sha256(request)
                or runtime_receipt.output_digest
                != canonical_sha256(action.model_dump(mode="json"))
                or runtime_receipt.transport_attempts != 1
            ):
                raise SpecialistAgenticGraphError(
                    "specialist_model_turn_receipt_binding_invalid"
                )
        if action.context_digest != request["context_digest"]:
            raise SpecialistAgenticGraphError(
                "specialist_model_turn_context_binding_invalid"
            )
        updated = _replace_notebook(
            notebook,
            model_turn_count=notebook.model_turn_count + 1,
            model_turn_records=(
                *notebook.model_turn_records,
                _build_model_turn_record(
                    turn_index=notebook.model_turn_count + 1,
                    request=request,
                    action=action,
                    turn_source=dependencies.turn_source,
                    runtime_receipt=runtime_receipt,
                ),
            ),
        )
        if isinstance(action, SpecialistNativeToolBatch):
            return {
                "notebook": updated.model_dump(mode="json"),
                "pending_action": action.model_dump(mode="json"),
                "tool_results": [],
                "review_reason": None,
                "review_trigger": None,
                "phase": "model_action_selected",
            }
        review_reason = (
            action.blocker_code
            if isinstance(action, RequestHumanReviewAction)
            else None
        )
        review_trigger = (
            "model_request" if isinstance(action, RequestHumanReviewAction) else None
        )
        if action.action not in request["allowed_actions"]:
            feedback = _feedback(
                "specialist_action_not_available_in_current_runtime",
                f"Action {action.action} is not available in the current runtime state.",
                owner_layer="runtime",
                next_actions=tuple(request["allowed_actions"]),
            )
            return {
                "tool_results": [],
                "notebook": _replace_notebook(
                    updated,
                    feedback=(*updated.feedback, feedback),
                ).model_dump(mode="json"),
                "pending_action": None,
                "review_reason": None,
                "review_trigger": None,
                "phase": "typed_feedback_ready",
            }
        if isinstance(action, RequestEvidenceAction):
            assigned_route_ids = {
                str(row.get("minimum_route_obligation_id") or "")
                for row in state["task"].get("evidence_requests", ())
                if isinstance(row, Mapping)
            }
            if action.minimum_route_obligation_id not in assigned_route_ids:
                feedback = _feedback(
                    "specialist_evidence_route_not_assigned",
                    "The requested evidence route is outside this Specialist task assignment.",
                    owner_layer="runtime",
                    next_actions=(
                        "request_evidence",
                        "request_human_review",
                    ),
                )
                return {
                    "tool_results": [],
                    "notebook": _replace_notebook(
                        updated,
                        feedback=(*updated.feedback, feedback),
                    ).model_dump(mode="json"),
                    "pending_action": None,
                    "review_reason": None,
                    "review_trigger": None,
                    "phase": "typed_feedback_ready",
                }
        return {
            "tool_results": [],
            "notebook": updated.model_dump(mode="json"),
            "pending_action": action.model_dump(mode="json"),
            "review_reason": review_reason,
            "review_trigger": review_trigger,
            "phase": "model_action_selected",
        }

    def route_model_action(state: SpecialistAgenticState) -> str:
        if state.get("phase") == "lead_assistance_required":
            return "lead_assistance"
        raw = state.get("pending_action")
        if raw is None:
            if state.get("phase") == "typed_feedback_ready":
                return "decide"
            return "human_review"
        return _validate_decision(raw).action

    def execute_tool(
        state: SpecialistAgenticState,
        *,
        port: SpecialistToolPort,
        expected_kind: Literal["evidence", "finance"],
    ) -> SpecialistAgenticState:
        notebook = _validate_model_json(
            SpecialistNotebook,
            state.get("notebook"),
            code="specialist_notebook_invalid",
        )
        action = _validate_action(state.get("pending_action"))
        if notebook.tool_action_count >= int(state["max_tool_actions"]):
            return {
                "pending_action": None,
                "review_reason": "tool_action_ceiling_reached_no_silent_completion",
                "review_trigger": "tool_action_ceiling",
                "notebook": _replace_notebook(
                    notebook,
                    status="human_review_required",
                ).model_dump(mode="json"),
                "phase": "human_review_required",
            }
        request = _build_tool_request(
            state,
            notebook=notebook,
            action=action,
        )
        action_digest = _semantic_action_digest(action)
        if action_digest in notebook.dispatched_action_digests:
            feedback = _feedback(
                "duplicate_tool_request_blocked_before_dispatch",
                "The identical request already ran; choose a different source, period, metric, or action.",
                owner_layer="agent",
                next_actions=(
                    "revise_request",
                    "request_disclosure",
                    "submit_workpaper",
                    "request_human_review",
                ),
            )
            return {
                "pending_action": None,
                "notebook": _replace_notebook(
                    notebook,
                    feedback=(*notebook.feedback, feedback),
                ).model_dump(mode="json"),
                "phase": "typed_feedback_ready",
            }
        try:
            raw = port(request.model_dump(mode="json"))
        except Exception:
            tool_failure = SpecialistToolFailure(
                code="tool_port_exception",
                owning_plane="tool_adapter",
                retryability="owner_repair_required",
            )
            failure_body = {
                "schema_version": "fin_ia_specialist_tool_observation_v1_0",
                "action_attempt_id": request.action_attempt_id,
                "kind": expected_kind,
                "provenance_kind": "runtime_failure",
                "status": "tool_failure",
                "request_digest": request.request_digest,
                "references": (),
                "content": (),
                "route_completions": (),
                "failure": tool_failure.model_dump(mode="json"),
                "source_runtime_receipt": None,
                "runtime_receipt": {
                    "receipt_id": (
                        f"specialist-tool-failure:{request.request_digest[:24]}"
                    ),
                    "kind": "host",
                    "actor": "specialist_agentic_runtime",
                    "status": "failure",
                    "request_digest": request.request_digest,
                    "output_digest": None,
                    "elapsed_ms": 0.0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "usage_reported": None,
                    "transport_attempts": 1,
                },
            }
            failure_body["runtime_receipt"]["output_digest"] = canonical_sha256(
                {
                    key: value
                    for key, value in failure_body.items()
                    if key != "runtime_receipt"
                }
            )
            failure_observation = _validate_model_json(
                SpecialistToolObservation,
                {
                    **failure_body,
                    "observation_digest": canonical_sha256(failure_body),
                },
                code="specialist_tool_failure_observation_invalid",
            )
            failure = _feedback(
                "tool_port_exception",
                "The tool did not return a valid receipt. This is a tool/runtime failure, not proof that public information is absent.",
                owner_layer="tool",
                next_actions=(
                    "choose_alternative_route",
                    "request_human_review",
                ),
            )
            updated = _replace_notebook(
                notebook,
                tool_action_count=notebook.tool_action_count + 1,
                dispatched_action_digests=(
                    *notebook.dispatched_action_digests,
                    action_digest,
                ),
                observations=(*notebook.observations, failure_observation),
                feedback=(*notebook.feedback, failure),
            )
            return {
                "pending_action": None,
                "notebook": updated.model_dump(mode="json"),
                "phase": "typed_feedback_ready",
            }
        observation = _validate_model_json(
            SpecialistToolObservation,
            raw,
            code="specialist_tool_observation_invalid",
        )
        if (
            observation.kind != expected_kind
            or observation.request_digest != request.request_digest
            or observation.action_attempt_id != request.action_attempt_id
        ):
            raise SpecialistAgenticGraphError(
                "specialist_tool_observation_binding_invalid"
            )
        if observation.route_completions:
            if (
                observation.provenance_kind != "mcp_bridge"
                or not isinstance(action, RequestEvidenceAction)
                or any(
                    completion.route_obligation_id
                    != action.minimum_route_obligation_id
                    or completion.owner_data_gate_decision_digest
                    != notebook.owner_data_gate_decision_digest
                    or completion.source_route_catalog_digest
                    != notebook.source_route_catalog_digest
                    or completion.inventory_snapshot_digest
                    != notebook.inventory_snapshot_digest
                    for completion in observation.route_completions
                )
            ):
                raise SpecialistAgenticGraphError(
                    "specialist_route_completion_action_binding_invalid"
                )
        updated = _replace_notebook(
            notebook,
            tool_action_count=notebook.tool_action_count + 1,
            dispatched_action_digests=(
                *notebook.dispatched_action_digests,
                action_digest,
            ),
            observations=(*notebook.observations, observation),
        )
        if (
            expected_kind == "evidence"
            and isinstance(action, RequestEvidenceAction)
            and action.minimum_route_obligation_id
            in notebook.required_route_obligation_ids
            and any(
                completion.route_obligation_id
                == action.minimum_route_obligation_id
                for completion in observation.route_completions
            )
        ):
            updated = _replace_notebook(
                updated,
                satisfied_route_obligation_ids=tuple(
                    dict.fromkeys(
                        (
                            *updated.satisfied_route_obligation_ids,
                            action.minimum_route_obligation_id,
                        )
                    )
                ),
            )
        if observation.failure is not None:
            updated = _replace_notebook(
                updated,
                feedback=(
                    *updated.feedback,
                    _feedback(
                        observation.failure.code,
                        "The tool returned a typed failure. Correct the request, choose an allowed alternative, or ask for human review; do not claim a public-information gap.",
                        owner_layer="data",
                        next_actions=(
                            "revise_request",
                            "choose_alternative_route",
                            "request_human_review",
                        ),
                    ),
                ),
            )
        return {
            "pending_action": None,
            "notebook": updated.model_dump(mode="json"),
            "phase": "tool_observation_ready",
        }

    def execute_evidence(
        state: SpecialistAgenticState,
    ) -> SpecialistAgenticState:
        return execute_tool(
            state,
            port=dependencies.evidence_tool,
            expected_kind="evidence",
        )

    def execute_finance(
        state: SpecialistAgenticState,
    ) -> SpecialistAgenticState:
        return execute_tool(
            state,
            port=dependencies.finance_tool,
            expected_kind="finance",
        )

    def execute_method(state, tool_call_id=None):
        """One existing MCP method read, with normal tool feedback and counting.

        Methods are not data observations, citations, or permission receipts.
        The native ToolMessage retains the content for this agent's own context.
        """
        notebook = _validate_model_json(SpecialistNotebook, state["notebook"], code="specialist_notebook_invalid")
        action = _validate_action(state["pending_action"])
        digest = _semantic_action_digest(action)
        message_id = tool_call_id or "method:" + digest[:24]

        def result(body, *, error=False, updated=notebook, review=False):
            message = ToolMessage(name="RequestResearchMethodAction", tool_call_id=message_id,
                status="error" if error else "success",
                content=json.dumps(body.get("method", body), ensure_ascii=False), artifact=body)
            update = {"notebook": updated.model_dump(mode="json"), "pending_action": None,
                "tool_results": [message.model_dump(mode="json")],
                "phase": "human_review_required" if review else "typed_feedback_ready"}
            if review:
                update.update(review_reason="tool_action_ceiling_reached_no_silent_completion", review_trigger="tool_action_ceiling")
            return update, message

        if dependencies.method_reader is None:
            return result({"error": "method_reader_unavailable", "method_access_grants_no_general_disclosure": True}, error=True)
        if notebook.tool_action_count >= state["max_tool_actions"]:
            return result({"error": "tool_action_ceiling_reached_no_silent_completion"}, error=True,
                updated=_replace_notebook(notebook, status="human_review_required"), review=True)
        # A read-only method may have left the active context. Permit an exact
        # readback under the same tool ceiling; no paid retry or authority change.
        updated = _replace_notebook(notebook, tool_action_count=notebook.tool_action_count + 1,
            dispatched_action_digests=(*notebook.dispatched_action_digests, digest))
        try:
            body = dependencies.method_reader(action.method_id)
            method = body["method"]
            if method.get("answer_free") is not True or (
                action.method_id and (method.get("method_id") != action.method_id or method.get("grants_authority") is not False)
            ):
                raise ValueError("invalid_method_projection")
            if action.section:
                from sec_agent.research_foundation.research_methods import select_method_section
                body = {**body, "method": select_method_section(method, action.section),
                        "runtime_projection": "exact_method_section"}
        except Exception:
            return result({"error": "method_read_failed", "next_action": "Select a method ID and optional exact section title from the catalog; paths are not allowed."},
                error=True, updated=updated)
        return result(body, updated=updated)

    def execute_native_tools(
        state: SpecialistAgenticState,
        config: RunnableConfig,
    ) -> SpecialistAgenticState:
        batch = _validate_model_json(
            SpecialistNativeToolBatch, state["pending_action"],
            code="specialist_native_tool_batch_invalid",
        )
        if rejected := batch.scope_rejection():
            # Check before ToolNode, candidate capture, memory writes or any port.
            return {"pending_action": None, "tool_results": rejected, "phase": "typed_feedback_ready"}
        # ToolNode owns dispatch and call-ID correlation. Its standard executor
        # is deliberately serial here: existing MCP ports and notebook reduction
        # share one local snapshot; do not add another queue or scheduler.
        working: SpecialistAgenticState = {**state, **revision_state(state)}
        calls = {call.id: call for call in batch.tool_calls}
        argument_repairs = {}
        models = {model.__name__: model for model in (
            RequestEvidenceAction, RequestFinanceAction, RequestCalculationAction, RequestSourceAction, RequestResearchMethodAction,
            SubmitWorkpaperAction, ReviseWorkpaperAction, SaveWorkpaperEditsAction, FinalizeWorkpaperRevisionAction, SubmitReviewAction, RequestHumanReviewAction,
        )}
        if dependencies.dependency_reader is not None:
            models['ReadDependencyWorkAction'] = ReadDependencyWorkAction
        if dependencies.subtask_runner is not None:
            models.update({m.__name__: m for m in (DelegateSubtasksAction, ReadDelegatedWorkAction)})
        if dependencies.working_state_enabled:
            models["UpdateResearchStateAction"] = UpdateResearchStateAction
            models['ReadResearchHistoryAction'] = ReadResearchHistoryAction
        if dependencies.authoring_enabled:
            models['PrepareWorkpaperAction'] = PrepareWorkpaperAction
        from .working_memory_tools import memory_enabled, WORKING_MEMORY_MODELS, execute_memory_tool
        if memory_enabled():
            models.update(WORKING_MEMORY_MODELS)
        terminal_mixed = len(batch.tool_calls) > 1 and any(
            call.name in {"SubmitWorkpaperAction", "ReviseWorkpaperAction", "FinalizeWorkpaperRevisionAction", "SubmitReviewAction", "RequestHumanReviewAction", "UpdateResearchStateAction", 'PrepareWorkpaperAction'}
            for call in batch.tool_calls)
        saves = [call for call in batch.tool_calls if call.name == 'SaveWorkpaperEditsAction']
        # Persistence is not terminal. Allow one version-bound save alongside
        # reads; do not allow two writers or a finalization against an unseen
        # draft version. ToolNode's existing serial executor preserves receipts.
        save_mixed_invalid = bool(saves) and (len(saves) > 1 or any(call.name not in {
            'SaveWorkpaperEditsAction', 'RequestEvidenceAction', 'RequestFinanceAction',
            'RequestCalculationAction', 'RequestSourceAction', 'RequestResearchMethodAction',
            'ReadResearchHistoryAction', 'ReadDependencyWorkAction', 'ReadDelegatedWorkAction'}
            for call in batch.tool_calls))
        l0 = _validate_model_json(SpecialistL0Context, state["l0_context"], code="specialist_l0_context_invalid")
        assigned_routes = {row.get("minimum_route_obligation_id")
                           for row in state["task"].get("evidence_requests", ()) if isinstance(row, Mapping)}

        def run_tool(runtime: ToolRuntime, **_arguments: Any) -> ToolMessage:
            call = calls[runtime.tool_call_id]
            raw_arguments = call.args if isinstance(call, SpecialistInvalidToolCall) else None
            recovered, recoverable, repair = ({}, False, None)
            if raw_arguments is not None and call.name == "SubmitWorkpaperAction":
                recovered, recoverable, repair = decode_workpaper_arguments(raw_arguments)
                if recoverable:
                    call = SpecialistNativeToolCall(id=call.id, name=call.name,
                        args={"context_digest": batch.context_digest, **recovered})
            before = _validate_model_json(SpecialistNotebook, working["notebook"], code="specialist_notebook_invalid")
            if call.name in WORKING_MEMORY_MODELS:
                if before.tool_action_count >= working["max_tool_actions"]:
                    body = {"saved": False, "notice": "工具额度已用完；底稿未保存，可按当前未完成状态交接。"}
                else:
                    body = execute_memory_tool(call.name, call.args, config, str(working["task"]["task_id"]))
                    digest = canonical_sha256({"memory_call_id": call.id, "arguments": call.args})
                    if digest not in before.dispatched_action_digests:
                        working["notebook"] = _replace_notebook(before,
                            tool_action_count=before.tool_action_count + 1,
                            dispatched_action_digests=(*before.dispatched_action_digests, digest)).model_dump(mode="json")
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps(body, ensure_ascii=False))
            # Check the offered stage before recording a proposal. Recording a
            # first draft creates a candidate; it must not retroactively revoke
            # that first submission, nor may an unavailable old tool replace it.
            stage_actions = _model_request(state=working, notebook=before,
                authoring_enabled=dependencies.authoring_enabled, authoring_domain=dependencies.authoring_domain,
                method_reader=dependencies.method_reader, allow_workpaper_field_edits=dependencies.allow_workpaper_field_edits,
                allow_delegation=dependencies.subtask_runner is not None,
                working_state_enabled=dependencies.working_state_enabled)['allowed_actions']
            unavailable_full_submission = call.name == 'SubmitWorkpaperAction' and 'submit_workpaper' not in stage_actions
            terminal_submission = call.name in {"SubmitWorkpaperAction", "ReviseWorkpaperAction", "SubmitReviewAction"} and not unavailable_full_submission
            if call.name == "ReviseWorkpaperAction":
                working["last_submission_attempt"] = {**(working.get("last_submission_attempt") or {}),
                    "tool_call_id": call.id, "tool_name": call.name, "feedback": [], "accepted": False}
            elif terminal_submission:
                working["pending_workpaper_revision"] = None
                # Retain the original assertion even when schema validation fails.
                # This is checkpoint evidence, never an accepted deliverable.
                working["last_submission_attempt"] = {
                    "tool_call_id": call.id, "tool_name": call.name,
                    "arguments": {key: deepcopy(value) for key, value in call.args.items()
                        if key in models[call.name].model_fields} if isinstance(call.args, dict) else None,
                    "accepted": False, "feedback": [],
                }
                if raw_arguments is not None:
                    attempt = working["last_submission_attempt"]
                    # Provider raw bytes remain in the private call audit. Keep
                    # a digest plus public fields, never arbitrary extra fields.
                    attempt["original_arguments_digest"] = canonical_sha256(raw_arguments)
                    attempt["format_recovery"] = repair
                    if not recoverable:
                        attempt["readable_candidate"] = {key: deepcopy(value) for key, value in recovered.items()
                            if key in models[call.name].model_fields and key != "context_digest"}

            def reject(code: str, message: str, *, agent_error: bool = False, edit_details=None) -> ToolMessage:
                feedback = _feedback(code, message, owner_layer="agent" if agent_error else "runtime",
                    next_actions=("revise_request", "request_human_review"))
                working["notebook"] = _replace_notebook(before, feedback=(*before.feedback, feedback)).model_dump(mode="json")
                working["phase"] = "typed_feedback_ready"
                if terminal_submission:
                    working["last_submission_attempt"]["feedback"] = [feedback.model_dump(mode="json")]
                body = {"observations": [], "feedback": [feedback.model_dump(mode="json")]}
                if call.name == "UpdateResearchStateAction":
                    if isinstance(call.args, dict) and isinstance(call.args.get("working_state"), dict):
                        draft = deepcopy(call.args["working_state"])
                        working["pending_working_state_update"] = {"working_state": draft,
                            "digest": canonical_sha256(draft), "checkpoint": call.args.get("checkpoint", False)}
                    pending = working.get("pending_working_state_update") or {}
                    body["working_state_update"] = {
                        "accepted": False, "batch_applied": False, "state_unchanged": True,
                        "current_state_at": "current_context.task_context.research_working_state",
                        "pending_update_digest": pending.get("digest"),
                        "next_action": "Draft saved, accepted state unchanged. Correct affected fields using pending_update_digest and edits (JSON Pointer path/value), omitting working_state; or submit a replacement working_state. Other research tools remain available."}
                if call.name == "ReviseWorkpaperAction":
                    pending = working.get("pending_workpaper_revision") or {}
                    detail = {"batch_applied": False, "candidate_unchanged": True,
                        "pending_revision_digest": pending.get("digest"),
                        "saved_edit_count": len(pending.get("edits", [])),
                        "base_submission_digest": canonical_sha256((working.get("last_submission_attempt") or {}).get("arguments")),
                        "issues": edit_details or (working.get("last_submission_attempt") or {}).get("validation_issues", []),
                        "next_action": ("Candidate unchanged; the batch is saved. Send pending_revision_digest and edit_corrections [{edit_index, edit}] for affected edits only, omitting edits. Other saved edits are retained and the entire batch is revalidated atomically. Alternatively send a replacement edits batch."
                            if pending else "Candidate unchanged. No valid edit batch was saved; correct the reported argument fields and submit edits against the current candidate.")}
                    working["last_edit_feedback"] = detail
                    body["edit_result"] = detail
                if call.name in {"SaveWorkpaperEditsAction", "FinalizeWorkpaperRevisionAction"}:
                    draft = working.get("workpaper_draft")
                    body["draft_result"] = {"saved": False, "submitted": False, "accepted": False,
                        "prior_draft_preserved": True, "draft_digest": draft.get("digest") if draft else None,
                        "issues": edit_details or [],
                        "pending_revision_digest": (working.get("pending_workpaper_revision") or {}).get("digest")}
                return ToolMessage(name=call.name, tool_call_id=call.id, status="error",
                    content=json.dumps(body, ensure_ascii=False))

            if unavailable_full_submission:
                return reject("specialist_action_not_available_in_current_runtime",
                    "Save changes using SaveWorkpaperEditsAction, then submit the draft version with FinalizeWorkpaperRevisionAction. This full submission was not applied."
                    if 'save_workpaper_edits' in stage_actions else "This submission tool is not available for the current role or stage. The candidate was not changed.")
            if terminal_mixed:
                return reject("specialist_terminal_action_must_be_alone",
                    "No tools in this response were dispatched. Submit or request human review as the sole call, after observing pending data results.")
            if save_mixed_invalid:
                return reject('specialist_revision_batch_requires_one_writer',
                    'No tools dispatched. A response may contain one SaveWorkpaperEditsAction and independent reads/calculations; use the returned draft version before another save or finalization.')
            if isinstance(call, SpecialistInvalidToolCall):
                # Unrecoverable syntax never executes. Complete prose fields
                # remain available for human review independently of acceptance.
                try:
                    json.loads(call.args)
                    detail = "Arguments must be one JSON object matching the supplied schema."
                except json.JSONDecodeError as exc:
                    detail = f"{exc.msg}; line {exc.lineno}, column {exc.colno}, character {exc.pos}."
                    if terminal_submission:
                        working["last_submission_attempt"]["validation_issues"] = [{"location": ["tool_arguments", exc.pos],
                            "type": "json_invalid", "message": detail}]
                return reject("specialist_tool_arguments_json_invalid",
                    "This call was not dispatched or accepted. Correct the JSON syntax and resubmit the complete arguments; "
                    "check object/array delimiters and string escaping. For revision, use a short str_replace or one upsert_coverage assessment instead of echoing large old/new fields. " + detail, agent_error=True)
            try:
                # Tool identity is redundant with its registered name. Preserve
                # original args/history; only complete an absent unique constant.
                from .native_tool_arguments import complete_action_tag
                arguments, repairs = complete_action_tag(models[call.name], call.args)
                if repairs:
                    argument_repairs[call.id] = repairs
                action = models[call.name].model_validate_json(json.dumps(arguments, ensure_ascii=False, allow_nan=False))
            except ValidationError as exc:
                # Use Pydantic's field locations and errors, never echo raw
                # arguments/reasoning. The supplied tool schema stays authoritative.
                errors = exc.errors(include_input=False, include_context=False, include_url=False)
                if terminal_submission:
                    working["last_submission_attempt"]["validation_issues"] = [
                        {"location": list(item["loc"]), "type": item["type"], "message": item["msg"]}
                        for item in errors]
                details = json.dumps(errors, ensure_ascii=False)
                return reject("specialist_tool_arguments_invalid",
                    "Submission/request was not accepted. Correct these fields against the supplied tool schema and resubmit; "
                    "do not invent references: " + details[:1800], agent_error=True)
            except (ValueError, TypeError):
                return reject("specialist_tool_arguments_invalid",
                    "Arguments do not match this tool's supplied schema. Correct the action tag, fields and types before retrying.")
            if action.context_digest != batch.context_digest:
                return reject("specialist_model_turn_context_binding_invalid",
                    "Copy the current context_digest exactly; this call was not dispatched.")
            if action.action not in stage_actions and not (type(action) is ReviseWorkpaperAction and "save_workpaper_edits" in stage_actions):
                return reject("specialist_action_not_available_in_current_runtime", "This action is not available for your assigned role.")
            if isinstance(action, RequestSourceAction) and not l0.source_read_enabled:
                return reject("specialist_action_not_available_in_current_runtime", "Source reading is not enabled in this runtime profile.")
            if isinstance(action, RequestEvidenceAction) and action.minimum_route_obligation_id not in assigned_routes:
                return reject("specialist_evidence_route_not_assigned", "This evidence route is outside this Specialist task assignment.")
            if isinstance(action, SaveWorkpaperEditsAction):
                from .workpaper_drafts import save_draft
                try:
                    draft, receipt = save_draft(working, action)
                except WorkpaperEditError as exc:
                    # A complete rejected proposal is recoverable; previously saved
                    # draft batches and the accepted baseline remain untouched.
                    if action.edits:
                        working["pending_workpaper_revision"] = save_workpaper_revision(action)
                    return reject("workpaper_draft_edit_invalid", str(exc), edit_details=exc.issues)
                except (ValueError, KeyError) as exc:
                    return reject("workpaper_draft_save_invalid", str(exc))
                working.update(workpaper_draft=draft, pending_workpaper_revision=None,
                    last_edit_feedback=receipt, pending_action=None, phase="tool_observation_ready")
                return ToolMessage(name=call.name, tool_call_id=call.id,
                    content=json.dumps({"draft_result": receipt}, ensure_ascii=False))
            if isinstance(action, FinalizeWorkpaperRevisionAction):
                from .workpaper_drafts import finalize_draft, current_draft
                try:
                    draft = current_draft(working)
                    action = finalize_draft(working, action)
                except ValidationError as exc:
                    from .calculation_bindings import claim_shape_feedback
                    return reject("workpaper_draft_finalize_shape_invalid", "Saved draft retained; correct these fields before finalizing.",
                        edit_details=claim_shape_feedback(exc.errors(include_input=False, include_context=False,
                            include_url=False), draft['arguments']))
                except (ValueError, KeyError) as exc:
                    return reject("workpaper_draft_finalize_invalid", str(exc))
                from .workpaper_changes import workpaper_changes
                previous = (working.get('last_submission_attempt') or {}).get('arguments')
                working['workpaper_change_history'] = [*working.get('workpaper_change_history', []),
                    {**workpaper_changes(previous, action.model_dump(mode='json')),
                        'attempt_id': state['run_invocation_id'], 'submitted_draft_digest': draft['digest']}]
                working["last_submission_attempt"] = {"arguments": action.model_dump(mode="json"),
                    "accepted": False, "tool_call_id": call.id, "tool_name": call.name,
                    "submitted_draft_digest": draft['digest'], "feedback": []}
            if type(action) is ReviseWorkpaperAction:
                prior = working.get("last_submission_attempt") or {}
                try:
                    action = resolve_workpaper_revision(action, working.get("pending_workpaper_revision"))
                    working["pending_workpaper_revision"] = save_workpaper_revision(action)
                except ValueError as exc:
                    return reject("specialist_workpaper_edit_invalid", str(exc), agent_error=True)
                targets = dict(working.get("revision_targets", {}))
                for edit in action.edits:
                    try:
                        path = workpaper_edit_path(prior["arguments"], edit)
                        targets.setdefault(path, canonical_sha256(jsonpatch.JsonPointer(path).resolve(prior["arguments"])))
                    except (jsonpatch.JsonPointerException, TypeError, KeyError, ValueError):
                        pass
                working["revision_targets"] = targets
                try:
                    candidate = apply_workpaper_edits(prior["arguments"], action)
                    action = SubmitWorkpaperAction.model_validate_json(json.dumps(candidate, ensure_ascii=False))
                    from .workpaper_changes import workpaper_changes
                    working["workpaper_change_history"] = [*working.get("workpaper_change_history", []),
                        {**workpaper_changes(prior["arguments"], candidate), "attempt_id": state["run_invocation_id"]}]
                    working["last_submission_attempt"] = {"arguments": candidate, "accepted": False,
                        "tool_call_id": call.id, "tool_name": call.name, "feedback": []}
                    working["last_edit_feedback"] = {"batch_applied": True, "candidate_unchanged": False,
                        "base_submission_digest": canonical_sha256(candidate), "issues": [],
                        "notice": "Edits applied to candidate only; submission checks and semantic review still apply."}
                    working["pending_workpaper_revision"] = None
                except ValidationError as exc:
                    working["last_submission_attempt"]["validation_issues"] = [
                        {"location": list(item["loc"]), "type": item["type"], "message": item["msg"]}
                        for item in exc.errors(include_input=False, include_context=False, include_url=False)]
                    terminal_submission = True
                    return reject("specialist_workpaper_edit_invalid", "Edited workpaper did not pass the existing submission schema; no changes were applied. "
                        + json.dumps(working["last_submission_attempt"]["validation_issues"], ensure_ascii=False)[:1800], agent_error=True)
                except WorkpaperEditError as exc:
                    working["last_submission_attempt"]["validation_issues"] = [{"location": row["location"],
                        "type": row["code"], "message": row["remedy"]} for row in exc.issues]
                    return reject("specialist_workpaper_edit_invalid", str(exc) + "; no changes were applied. See edit_result.issues for each edit's path and remedy.",
                        agent_error=True, edit_details=exc.issues)
                except (ValueError, KeyError) as exc:
                    return reject("specialist_workpaper_edit_invalid", str(exc), agent_error=True)
            working["pending_action"] = action.model_dump(mode="json")
            if isinstance(action, PrepareWorkpaperAction):
                # Preparation is a local transition that binds the author's
                # current public evidence state before writing.  It neither
                # reads a source nor dispatches an MCP/finance operation, so
                # exhausting the external-research allowance must not strand
                # an otherwise ready specialist before SubmitWorkpaperAction.
                # Keep the binding/ready validation below; only its accounting
                # is deliberately separate from external tool actions.
                if not action.brief.ready:
                    return reject('authoring_research_not_ready', 'Continue the scoped research or request explicit attention; do not claim finished.')
                working['authoring_context'] = bind_authoring(action.brief, owner=state['agent_id'],
                    stage='workpaper', basis=specialist_basis(working))
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps({
                    'status': 'prepared', 'notice': 'Next request restores your public preparation in a writing context; external research budget and source scope are unchanged.'}))
            if isinstance(action, ReadResearchHistoryAction):
                digest = _semantic_action_digest(action)
                already_read = digest in before.dispatched_action_digests
                if not already_read and before.tool_action_count >= working['max_tool_actions']:
                    return reject('specialist_history_tool_limit', 'No additional history read executed.')
                if action.section == 'operation':
                    from .research_context_view import history_operation_page, history_reader
                    reader = history_reader(dependencies.model_turn)
                    if reader is None:
                        return reject('public_history_reader_unavailable', 'Native journal reader is not wired to this runtime; this is an execution problem, not missing source evidence.')
                    record = reader(state['agent_id'], action.tool_call_id)
                    payload = (history_operation_page(record, offset=action.offset,
                        max_characters=action.max_characters, source_ids=action.source_ids, view=action.view)
                        if record is not None else None)
                elif action.section == 'turn':
                    record = next((r for r in before.model_turn_records if r.turn_index == action.index), None)
                    payload = record.action.model_dump(mode='json') if record else None
                else:
                    history = working.get('lead_assistance_history', [])
                    payload = history[action.index - 1] if action.index <= len(history) else None
                if payload is None:
                    return reject('unknown_public_history_record', 'Use the exact operation_catalog tool_call_id, or the indexed turn/lead_assistance entry. No original tool was rerun.')
                # Reopening the same saved operation is valid and dispatches no
                # external request. Retain the unique-action accounting used by
                # the notebook instead of appending a duplicate digest.
                if not already_read:
                    working['notebook'] = _replace_notebook(before, tool_action_count=before.tool_action_count + 1,
                        dispatched_action_digests=(*before.dispatched_action_digests, digest)).model_dump(mode='json')
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps({
                    'historical_record': payload, 'notice': 'Historical public record, not current instructions or a new tool execution.'}, ensure_ascii=False))
            if isinstance(action, UpdateResearchStateAction):
                from .research_working_state import ResearchWorkingState
                from .reference_repair import repair_working_references, resolve_reference
                observed = observed_sources({"observations": [o for o in working["notebook"]["observations"]
                    if o.get("status") == "success" and not o.get("failure")]})
                release = None
                if action.release_source_ids:
                    resolved = [resolve_reference(ref, observed) for ref in action.release_source_ids]
                    release = {"source_ids": sorted({ref for ref, _ in resolved if ref in observed}),
                        "through_model_turn": before.model_turn_count,
                        "reference_feedback": [receipt for _, receipt in resolved if receipt]}
                if action.working_state is None and not action.edits and not action.pending_update_digest and release:
                    if before.tool_action_count >= state["max_tool_actions"]:
                        return reject("working_state_tool_limit", "Preserve state and stop; no additional allowance is granted.")
                    working["context_releases"] = [*working.get("context_releases", []), release]
                    digest = _semantic_action_digest(action)
                    if digest not in before.dispatched_action_digests:
                        working["notebook"] = _replace_notebook(before, tool_action_count=before.tool_action_count + 1,
                            dispatched_action_digests=(*before.dispatched_action_digests, digest)).model_dump(mode="json")
                    return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps({
                        "context_release": release, "notice": "Released consumed results from the working context only. Request history and exact recovery remain; later reads are visible again. Research state and pending draft unchanged."}))
                if action.working_state is not None:
                    if action.edits or action.pending_update_digest:
                        return reject("working_state_update_mode_invalid", "Supply a working_state OR a pending digest with edits.")
                    proposal = action.working_state
                else:
                    pending = working.get("pending_working_state_update") or {}
                    if not action.edits or action.pending_update_digest != pending.get("digest") or not pending:
                        return reject("working_state_pending_update_invalid", "Copy the current pending_update_digest and supply edits, or send a working_state.")
                    draft = deepcopy(pending["working_state"])
                    try:
                        for edit in action.edits:
                            # jsonpatch owns JSON Pointer escaping and array validation.
                            try:
                                jsonpatch.JsonPointer(edit.path).resolve(draft)
                                operation = "replace"
                            except jsonpatch.JsonPointerException:
                                operation = "add"
                            draft = jsonpatch.apply_patch(draft, [{"op": operation, "path": edit.path, "value": edit.value}])
                        working["pending_working_state_update"] = {"working_state": draft,
                            "digest": canonical_sha256(draft), "checkpoint": pending.get("checkpoint", False)}
                        proposal = ResearchWorkingState.model_validate(draft)
                        action = action.model_copy(update={"checkpoint": pending.get("checkpoint", False)})
                    except (ValueError, TypeError, jsonpatch.JsonPatchException, jsonpatch.JsonPointerException) as error:
                        return reject("working_state_repair_invalid", str(error), agent_error=True)
                prior_note = working.get("research_working_state") or {}
                note, update_issues = apply_working_state(proposal, prior_note)
                note, reference_repairs, reference_issues = repair_working_references(note, observed)
                # These are the author's CURRENT lists, not append-only ledgers.
                # Complete previous versions remain in native model/tool history.
                if before.tool_action_count >= state["max_tool_actions"]:
                    return reject("working_state_tool_limit", "Preserve state and stop; no additional allowance is granted.")
                working["research_working_state"] = note
                working['lead_assistance_acknowledged'] = len(working.get('lead_assistance_history', []))
                if release:
                    working["context_releases"] = [*working.get("context_releases", []), release]
                draft = proposal.model_dump(mode='json', exclude_unset=True)
                working["pending_working_state_update"] = ({"working_state": draft,
                    "digest": canonical_sha256(draft), "checkpoint": action.checkpoint,
                    "issues": update_issues} if update_issues else None)
                working["research_context_checkpoint_accepted"] = action.checkpoint
                digest = _semantic_action_digest(action)
                if digest not in before.dispatched_action_digests:
                    before = _replace_notebook(before, tool_action_count=before.tool_action_count + 1,
                        dispatched_action_digests=(*before.dispatched_action_digests, digest))
                working["notebook"] = before.model_dump(mode="json")
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps({"accepted": True,
                    "working_state": note, "checkpoint": action.checkpoint,
                    "update_issues": update_issues,
                    "pending_update_digest": canonical_sha256(draft) if update_issues else None,
                    "subtask_batch_applied": not any(issue['location'][0] == 'subtasks' for issue in update_issues),
                    "working_state_update": {"accepted": True, "state_unchanged": False,
                        "pending_update_digest": canonical_sha256(draft) if update_issues else None,
                        "issues": update_issues,
                        "next_action": "Narrative saved. Correct only pending task fields with edits if needed; research and context organization can continue."},
                    "reference_repairs": reference_repairs, "reference_issues": reference_issues,
                    "context_release": release,
                    "notice": "Current author state replaced; older versions remain archived. This is not evidence or independent verification. Continue the research; budgets unchanged."}, ensure_ascii=False))
            if isinstance(action, ReadDependencyWorkAction):
                if before.tool_action_count >= working['max_tool_actions']:
                    return reject('specialist_dependency_tool_limit', 'No additional read executed; preserve saved results.')
                from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
                try:
                    payload, originals = dependencies.dependency_reader(action.model_dump(mode='json'))
                    restored = [SpecialistToolObservation.model_validate_json(json.dumps(obs)) for obs in originals]
                except ProjectAssetUnavailable:
                    # Revoked authority is not a malformed tool request for
                    # the model to repair on its next turn.
                    raise
                except (ValueError, KeyError) as exc:
                    return reject('specialist_dependency_read_invalid', str(exc), agent_error=True)
                known = {obs.observation_digest for obs in before.observations}
                if dependencies.restore_source_observations:
                    dependencies.restore_source_observations([obs.model_dump(mode='json') for obs in restored])
                working['dependency_readbacks'] = {**working.get('dependency_readbacks', {}),
                    **{obs.observation_digest: {'read_tool': 'ReadDependencyWorkAction',
                        'arguments': action.model_dump(mode='json', exclude={'context_digest'}),
                        'saved_observation_id': obs.observation_digest, 'batch_turn': before.model_turn_count,
                        'notice': 'Read the original saved dependency observation; no fresh external query.'} for obs in restored}}
                restored = [obs for obs in restored if obs.observation_digest not in known]
                digest = _semantic_action_digest(action)
                fresh_read = digest not in before.dispatched_action_digests
                before = _replace_notebook(before, observations=(*before.observations, *restored),
                    tool_action_count=before.tool_action_count + int(fresh_read),
                    dispatched_action_digests=(*before.dispatched_action_digests, digest)
                        if fresh_read else before.dispatched_action_digests)
                working.update(notebook=before.model_dump(mode='json'), pending_action=None, phase='tool_observation_ready')
                # Return canonical sources in full; the compact view alone must not
                # hide required qualifiers or make Pxx aliases citable identities.
                payload.setdefault('source_observations', [{k: obs.model_dump(mode='json')[k]
                    for k in ('kind', 'status', 'references', 'content')} for obs in
                    [SpecialistToolObservation.model_validate_json(json.dumps(obs)) for obs in originals]])
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps(payload, ensure_ascii=False))
            if isinstance(action, (DelegateSubtasksAction, ReadDelegatedWorkAction)):
                saved = dict(working.get("delegated_work", {}))
                digest = _semantic_action_digest(action)
                if before.tool_action_count >= state["max_tool_actions"]:
                    return reject("specialist_delegation_tool_limit", "No additional work was executed; preserve saved results.")
                if isinstance(action, DelegateSubtasksAction):
                    ids = [t.subtask_id for t in action.tasks]
                    if len(ids) != len(set(ids)) or any(k in saved for k in ids) or len(saved) + len(ids) > 4:
                        return reject("specialist_subtask_duplicate_or_limit", "Read saved results; no fresh identity retry of the same unfinished investigation.")
                    if any(t.objective.strip() == state["task"]["objective"].strip() for t in action.tasks):
                        return reject("specialist_subtask_whole_assignment", "Delegate a bounded subquestion; retain your domain integration responsibility.")
                    from .task_outcome import task_outcome
                    for spec in action.tasks:
                        result = dict(dependencies.subtask_runner(spec.model_dump(mode="json"), state, config))
                        for key in ("case_id", "snapshot_id", "research_as_of", "foundation_digest"):
                            if result["task"][key] != state["task"][key]:
                                raise SpecialistAgenticGraphError("delegated_source_scope_mismatch")
                        for key in ("owner_data_gate_decision_digest", "source_route_catalog_digest", "inventory_snapshot_digest"):
                            if result["notebook"][key] != before.model_dump()[key]:
                                raise SpecialistAgenticGraphError("delegated_data_scope_mismatch")
                        saved[spec.subtask_id] = {"assignment": spec.model_dump(mode="json"), "result": result,
                            "outcome": task_outcome(result)}
                        working["delegated_work"] = saved
                    payload = {"tasks": [{"subtask_id": key, "outcome": saved[key]["outcome"]} for key in ids],
                        "next": "ReadDelegatedWorkAction provides saved workpapers and original source observations. No helper private history is returned."}
                else:
                    if action.subtask_id not in saved:
                        return reject("specialist_subtask_unknown", "Copy a subtask_id from the actual delegation result.")
                    child = saved[action.subtask_id]["result"]
                    from .workpaper_review_graph import validate_workpaper_state
                    if child.get("phase") != "specialist_submission_accepted":
                        payload = {"outcome": saved[action.subtask_id]["outcome"], "workpaper": None}
                    else:
                        child = validate_workpaper_state(child)
                        observations = child["notebook"]["observations"]
                        if action.section not in {'workpaper', 'source'}:
                            from .specialist_delegation import delegated_artifact_view
                            try:
                                payload, restored = delegated_artifact_view(child, action)
                            except (ValueError, KeyError) as exc:
                                return reject('specialist_subtask_read_invalid', str(exc), agent_error=True)
                            known = {o.observation_digest for o in before.observations}
                            added = tuple(SpecialistToolObservation.model_validate_json(json.dumps(obs))
                                for obs in restored if obs['observation_digest'] not in known)
                            if dependencies.restore_source_observations:
                                dependencies.restore_source_observations([obs.model_dump(mode='json') for obs in added])
                            if added:
                                before = _replace_notebook(before, observations=(*before.observations, *added))
                            payload.setdefault('source_observations', restored)
                        elif action.section == "workpaper":
                            payload = {"workpaper": child["final_submission"],
                                "sources": [{"source_observation_ref": obs["observation_digest"], "references": obs["references"]}
                                    for obs in observations if obs["status"] == "success"],
                                "notice": "Author analysis is not evidence. Read needed source observations before citing; source records keep their original identity."}
                        else:
                            observation = next((obs for obs in observations if obs["observation_digest"] == action.source_observation_ref
                                and obs["status"] == "success"), None)
                            if observation is None:
                                return reject("specialist_subtask_source_unknown", "Copy a source_observation_ref from that helper's source catalog.")
                            source = SpecialistToolObservation.model_validate_json(json.dumps(observation))
                            if dependencies.restore_source_observations:
                                dependencies.restore_source_observations([source.model_dump(mode='json')])
                            if source.observation_digest not in {o.observation_digest for o in before.observations}:
                                before = _replace_notebook(before, observations=(*before.observations, source))
                            payload = {"references": observation["references"], "content": observation["content"],
                                "notice": "Original successful source observation restored; no new query, authority or route completion is inferred."}
                        payload['delegated_view'] = action.section
                if digest not in before.dispatched_action_digests:
                    before = _replace_notebook(before, tool_action_count=before.tool_action_count + 1,
                        dispatched_action_digests=(*before.dispatched_action_digests, digest))
                working.update(notebook=before.model_dump(mode="json"), pending_action=None, phase="tool_observation_ready")
                return ToolMessage(name=call.name, tool_call_id=call.id, content=json.dumps(payload, ensure_ascii=False))
            if isinstance(action, RequestResearchMethodAction):
                update, message = execute_method(working, tool_call_id=call.id)
                working.update(update)
                return message
            # Terminal calls are control tools, never data-port calls and never
            # charged as a data action. Reuse the existing acceptance/handoff.
            if isinstance(action, (SubmitWorkpaperAction, SubmitReviewAction)):
                working.update(validate_submission(working))
                after = _validate_model_json(SpecialistNotebook, working["notebook"], code="specialist_notebook_invalid")
                accepted = working.get("final_submission") is not None
                body = {"accepted": accepted, "feedback": [item.model_dump(mode="json")
                    for item in after.feedback[len(before.feedback):]],
                    "validation_issues": (working.get("last_submission_attempt") or {}).get("validation_issues", [])}
                if isinstance(action, SubmitWorkpaperAction):
                    from .period_relations import workpaper_period_checks
                    checks = workpaper_period_checks(action.model_dump(mode='json'))
                    if checks:
                        body['period_relation_checks'] = checks
                        body['semantic_check_status'] = 'not_verified_by_submission_acceptance'
                if call.name == "ReviseWorkpaperAction":
                    body["edit_result"] = {**working.get("last_edit_feedback", {}), "submission_accepted": accepted}
                if call.name == "FinalizeWorkpaperRevisionAction":
                    body['draft_result'] = {'submitted': True, 'accepted': accepted,
                        'draft_digest': draft['digest'], 'draft_retained': True}
                return ToolMessage(name=call.name, tool_call_id=call.id,
                    status="success" if accepted else "error", content=json.dumps(body, ensure_ascii=False))
            if isinstance(action, RequestHumanReviewAction):
                working.update(review_reason=action.blocker_code, review_trigger="model_request",
                    phase="human_review_required")
                return ToolMessage(name=call.name, tool_call_id=call.id,
                    content=json.dumps({"human_review_required": True}))
            kind = "finance" if isinstance(action, (RequestFinanceAction, RequestCalculationAction)) else "evidence"
            saved = _saved_read_observation(working, before, action)
            if saved is not None:
                working["context_reopen_turns"] = {**working.get("context_reopen_turns", {}),
                    saved.observation_digest: before.model_turn_count}
                body = {"observations": [{key: saved.model_dump(mode="json")[key] for key in (
                    "kind", "status", "references", "content", "route_completions", "failure")}],
                    "feedback": [], "checkpoint_replay": {
                        "original_action_attempt_id": saved.action_attempt_id,
                        "observation_digest": saved.observation_digest,
                        "new_tool_dispatch": False}}
                working.update(pending_action=None, phase="tool_observation_ready")
                return ToolMessage(name=call.name, tool_call_id=call.id,
                    status="success", content=json.dumps(body, ensure_ascii=False))
            update = execute_tool(working,
                port=dependencies.finance_tool if kind == "finance" else dependencies.evidence_tool,
                expected_kind=kind)
            working.update(update)
            after = _validate_model_json(SpecialistNotebook, working["notebook"], code="specialist_notebook_invalid")
            observations = after.observations[len(before.observations):]
            if dependencies.reader_observation:
                for observed in observations:
                    dependencies.reader_observation(observed, call, before.task_id)
            feedback = [item.model_dump(mode="json") for item in after.feedback[len(before.feedback):]]
            if after.status == "human_review_required":
                feedback.append(_feedback("tool_action_ceiling_reached_no_silent_completion",
                    "The existing tool-action ceiling is reached; this call was not dispatched. Remaining calls do not receive fabricated results.",
                    owner_layer="runtime", next_actions=("request_human_review",)).model_dump(mode="json"))
            content = {"observations": [
                {key: observation.model_dump(mode="json")[key] for key in (
                    "kind", "status", "references", "content", "route_completions", "failure")}
                for observation in observations], "feedback": feedback}
            failed = not observations or any(row.status in {"denied", "tool_failure"} for row in observations)
            return ToolMessage(name=call.name, tool_call_id=call.id,
                status="error" if failed else "success", content=json.dumps(content, ensure_ascii=False))

        node = ToolNode([StructuredTool.from_function(run_tool, name=name,
            description=f"Dispatch validated {name} through the existing read-only MCP port.",
            args_schema=model.model_json_schema()) for name, model in models.items()], handle_tool_errors=False)
        # Invalid calls use an empty dispatch placeholder only to obtain the
        # ToolNode's normal correlation/runtime injection. run_tool above rejects
        # them before any domain tool. The original SDK AIMessage is kept intact
        # by the provider adapter and is what the model sees on its next turn.
        dispatch_calls = [call.model_dump(mode="json") if isinstance(call, SpecialistNativeToolCall)
                          else {"id": call.id, "name": call.name, "args": {}, "type": "tool_call"}
                          for call in batch.tool_calls]
        replies = node.invoke([AIMessage(content="", tool_calls=dispatch_calls)],
                              config={**config, "max_concurrency": 1})
        for message in replies:
            if repairs := argument_repairs.get(message.tool_call_id):
                content = json.loads(message.content)
                content['argument_normalizations'] = repairs
                message.content = json.dumps(content, ensure_ascii=False)
        if dependencies.working_state_enabled:
            working["runtime_progress"] = progress_after_tools(state["notebook"], working["notebook"], state.get("runtime_progress"),
                has_reads=any(c.name in {"RequestSourceAction", "RequestEvidenceAction", "RequestFinanceAction", "RequestCalculationAction", "ReadDelegatedWorkAction", "ReadDependencyWorkAction"} for c in batch.tool_calls))
            if (working.get('workpaper_draft') or {}).get('digest') != (state.get('workpaper_draft') or {}).get('digest'):
                working['runtime_progress'] = {'consecutive_no_new_observations': 0,
                    'status': 'draft_changed', 'notice': 'Draft changes saved; full validation and submission remain pending.'}
        return {**working, "pending_action": None,
                "tool_results": [message.model_dump(mode="json") for message in replies]}

    def validate_submission(
        state: SpecialistAgenticState,
    ) -> SpecialistAgenticState:
        notebook = _validate_model_json(
            SpecialistNotebook,
            state.get("notebook"),
            code="specialist_notebook_invalid",
        )
        action = _validate_action(state.get("pending_action"))
        if not isinstance(action, (SubmitWorkpaperAction, SubmitReviewAction)):
            raise SpecialistAgenticGraphError(
                "specialist_submission_action_invalid"
            )
        parsing = {"original_arguments":None, "runtime_compatibility_parses":[],
            "original_candidate_digest":None, "normalized_candidate_digest":None}
        if isinstance(action, SubmitWorkpaperAction):
            original = action.model_dump(mode="json")
            action, records = _normalize_submission_quotes(action, notebook)
            if records:
                parsing = {"original_arguments":original, "runtime_compatibility_parses":records,
                    "original_candidate_digest":canonical_sha256(original),
                    "normalized_candidate_digest":canonical_sha256(action.model_dump(mode="json"))}
        if isinstance(action, SubmitReviewAction):
            errors = _review_submission_errors(action, notebook, state.get("collaboration_context"))
        else:
            errors = _submission_errors(action, notebook,
                enforce_case_route_requirements=dependencies.enforce_case_route_requirements)
            errors += tuple(source_check_errors(state.get("required_source_checks", []), notebook.model_dump(mode="json"), action))
            if dependencies.authoring_enabled and not state.get('collaboration_context'):
                try:
                    validate_specialist_preparation(state.get('authoring_context') or {}, owner=state['agent_id'], basis=specialist_basis(state))
                except ValueError:
                    errors += ('authoring_owner_or_task_changed_prepare_again',)
            findings = (state.get("task_context") or {}).get("revision_feedback", [])
            if findings:
                expected = {f["finding_id"] for f in findings}
                answers = action.task_note.finding_responses if action.task_note else None
                ids = [r.finding_id for r in answers or []]
                if set(ids) != expected or len(ids) != len(expected):
                    errors += ("revision_finding_responses_required:" + json.dumps(sorted(expected)),)
        revision_issues = revision_submission_issues(state, action.model_dump(mode="json")) if isinstance(action, SubmitWorkpaperAction) else []
        # A past edit proposal is navigation for review, not a permanent duty
        # to change a field. Authors may correctly abandon an invalid proposal.
        # Actual citation/source/assigned-finding checks above remain blocking.
        if errors:
            locations = []
            for error in errors:
                from .submission_reference_feedback import reference_issue
                ref_issue = reference_issue(error, action.model_dump(mode="json"),
                    notebook.model_dump(mode="json"), state.get("delegated_work"))
                if ref_issue is not None:
                    if ref_issue not in locations:
                        locations.append(ref_issue)
                    continue
                quote_issue = _quote_issue_location(error, action, notebook)
                if quote_issue is not None:
                    locations.append(quote_issue)
                    continue
                location = ["references"]
                error_type = "reference_validation"
                if error.startswith("required_source_check_assessment_missing:"):
                    location, error_type = ["task_note", "coverage"], "required_assessment_missing"
                elif error.startswith("revision_finding_responses_required:"):
                    location, error_type = ["task_note", "finding_responses"], "required_finding_response_missing"
                elif error.startswith("required_source_read_missing:"):
                    index = next(i for i, check in enumerate(state["required_source_checks"])
                        if error.startswith("required_source_read_missing:" + check["criterion"] + ":"))
                    location, error_type = ["required_source_checks", index, "required_source_ids"], "required_read_missing"
                locations.append({"location": location, "type": error_type, "message": error})
            feedback = _feedback(
                "specialist_submission_reference_validation_failed",
                "Submission rejected: " + "; ".join(errors),
                owner_layer="agent",
                next_actions=(
                    "correct_claim_ledger",
                    "request_evidence",
                    "request_finance",
                    "request_human_review",
                ),
            )
            return {
                **revision_state(state),
                "last_submission_attempt": {**(state.get("last_submission_attempt") or {}),
                    **parsing,
                    "arguments": action.model_dump(mode="json"), "accepted": False,
                    "validated_candidate_digest": canonical_sha256(action.model_dump(mode="json")),
                    "validation_issues": locations, "validation_notices": revision_issues,
                    "feedback": [feedback.model_dump(mode="json")]},
                "pending_action": None,
                "notebook": _replace_notebook(
                    notebook,
                    feedback=(*notebook.feedback, feedback),
                ).model_dump(mode="json"),
                "phase": "submission_rejected_with_typed_feedback",
            }
        return {
            "last_submission_attempt": {**(state.get("last_submission_attempt") or {}),
                **parsing,
                "arguments": action.model_dump(mode="json"), "accepted": True,
                "validated_candidate_digest": canonical_sha256(action.model_dump(mode="json")),
                "validation_issues": [], "validation_notices": revision_issues, "feedback": []},
            **revision_state(state),
            "pending_action": None,
            "final_submission": action.model_dump(mode="json"),
            "notebook": _replace_notebook(
                notebook,
                status="submitted",
            ).model_dump(mode="json"),
            "phase": "specialist_submission_accepted",
        }

    def route_after_submission(state: SpecialistAgenticState) -> str:
        return "end" if state.get("final_submission") is not None else "decide"

    def route_after_tool(state: SpecialistAgenticState) -> str:
        if state.get("final_submission") is not None:
            return "end"
        return (
            "human_review"
            if state.get("phase") == "human_review_required"
            else "decide"
        )

    def human_review(
        state: SpecialistAgenticState,
    ) -> SpecialistAgenticState:
        notebook = _validate_model_json(
            SpecialistNotebook,
            state.get("notebook"),
            code="specialist_notebook_invalid",
        )
        trigger = state.get("review_trigger")
        if trigger not in {
            "model_request",
            "model_turn_ceiling",
            "tool_action_ceiling",
            "model_execution_failure",
        }:
            raise SpecialistAgenticGraphError(
                "specialist_human_review_trigger_invalid"
            )
        terminal_notebook = _replace_notebook(
            notebook,
            status="human_review_required",
        )
        reason_code = (
            state.get("review_reason") or "specialist_requested_human_review"
        )
        handoff_identity = {
            "run_id": state["run_id"],
            "run_invocation_id": state["run_invocation_id"],
            "agent_id": state["agent_id"],
            "task_id": terminal_notebook.task_id,
            "branch_id": terminal_notebook.branch_id,
            "owner_data_gate_decision_digest": (
                terminal_notebook.owner_data_gate_decision_digest
            ),
            "source_route_catalog_digest": (
                terminal_notebook.source_route_catalog_digest
            ),
            "inventory_snapshot_digest": (
                terminal_notebook.inventory_snapshot_digest
            ),
            "notebook_digest": terminal_notebook.notebook_digest,
            "trigger": trigger,
            "reason_code": reason_code,
        }
        handoff_id = (
            "specialist-human-review-handoff:"
            f"{canonical_sha256(handoff_identity)[:32]}"
        )
        handoff_body = {
            "schema_version": (
                "fin_ia_specialist_human_review_handoff_v1_0"
            ),
            "handoff_id": handoff_id,
            **handoff_identity,
            "continuation_authorized": False,
            "required_resume_authority": (
                "canonical_intervention_authority_unavailable"
            ),
            "server_checkpoint_binding_state": (
                "qualification_terminal_not_server_bound"
            ),
        }
        handoff = _validate_model_json(
            SpecialistHumanReviewHandoff,
            {
                **handoff_body,
                "handoff_digest": canonical_sha256(handoff_body),
            },
            code="specialist_human_review_handoff_invalid",
        )
        return {
            "pending_action": None,
            "human_review_handoff": handoff.model_dump(mode="json"),
            "review_reason": reason_code,
            "review_trigger": trigger,
            "notebook": terminal_notebook.model_dump(mode="json"),
            "phase": "specialist_human_review_handoff_emitted",
        }

    graph = StateGraph(
        SpecialistAgenticState,
        input_schema=SpecialistAgenticInput,
    )
    def consult_lead(state, config: RunnableConfig):
        from .research_assistance import ResearchGuidance
        guidance = ResearchGuidance.model_validate(dependencies.lead_assistance(state, config)).model_dump(mode="json")
        updates = {"lead_assistance_history": [*state.get("lead_assistance_history", []), guidance],
            "runtime_progress": {"consecutive_no_new_observations": 0, "status": "lead_guidance_received",
                "notice": "Lead advice is not evidence; follow its scoped recovery plan with original sources. Counts and budget were not reset."},
            "pending_action": None, "phase": "ready_for_model_decision"}
        if guidance["disposition"] == "stop":
            updates.update(phase="human_review_required", review_trigger="model_request", review_reason="lead_could_not_resolve_research_blockage")
        return updates

    graph.add_node("lead_assistance", consult_lead)
    graph.add_conditional_edges("lead_assistance", route_after_tool, {"decide": "model_decide", "human_review": "human_review"})
    graph.add_node("initialize", initialize)
    graph.add_node("model_decide", model_decide)
    graph.add_node("execute_evidence", execute_evidence)
    graph.add_node("execute_finance", execute_finance)
    graph.add_node("execute_method", lambda state: execute_method(state)[0])
    graph.add_node("execute_native_tools", execute_native_tools)
    def execute_preparation(state, config):
        # Structured-action callers use the same validation and state mutation as native tools.
        batch = SpecialistNativeToolBatch(context_digest=state['pending_action']['context_digest'],
            tool_calls=(SpecialistNativeToolCall(id='prepare-' + state['pending_action']['context_digest'][:16],
                name='PrepareWorkpaperAction', args=state['pending_action']),))
        return execute_native_tools({**state, 'pending_action':batch.model_dump(mode='json')}, config)
    graph.add_node('execute_preparation', execute_preparation)
    def execute_dependency(state, config):
        action = _validate_action(state['pending_action'])
        batch = SpecialistNativeToolBatch(context_digest=action.context_digest,
            tool_calls=(SpecialistNativeToolCall(id='dependency:' + _semantic_action_digest(action)[:24],
                name=type(action).__name__, args=action.model_dump(mode='json')),))
        return execute_native_tools({**state, 'pending_action': batch.model_dump(mode='json')}, config)
    graph.add_node('execute_dependency', execute_dependency)
    graph.add_conditional_edges('execute_dependency', route_after_tool,
        {'decide': 'model_decide', 'human_review': 'human_review', 'end': END})
    graph.add_conditional_edges('execute_preparation', route_after_tool,
        {'decide':'model_decide','human_review':'human_review','end':END})
    graph.add_node("validate_submission", validate_submission)
    graph.add_node("human_review", human_review)
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "model_decide")
    graph.add_conditional_edges(
        "model_decide",
        route_model_action,
        {
            "native_tool_batch": "execute_native_tools",
            "prepare_workpaper": "execute_preparation",
            "lead_assistance": "lead_assistance",
            "request_evidence": "execute_evidence",
            "request_source": "execute_evidence",
            "read_dependency_work": "execute_dependency",
            "read_research_history": "execute_dependency",
            "request_finance": "execute_finance",
            "request_calculation": "execute_finance",
            "request_method": "execute_method",
            "submit_workpaper": "validate_submission",
            "submit_review": "validate_submission",
            "request_human_review": "human_review",
            "decide": "model_decide",
            "human_review": "human_review",
        },
    )
    graph.add_conditional_edges(
        "execute_evidence",
        route_after_tool,
        {"decide": "model_decide", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "execute_finance",
        route_after_tool,
        {"decide": "model_decide", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "execute_method", route_after_tool,
        {"decide": "model_decide", "human_review": "human_review"},
    )
    graph.add_conditional_edges(
        "execute_native_tools", route_after_tool,
        {"decide": "model_decide", "human_review": "human_review", "end": END},
    )
    graph.add_conditional_edges(
        "validate_submission",
        route_after_submission,
        {"decide": "model_decide", "end": END},
    )
    graph.add_edge("human_review", END)
    return graph


__all__ = [
    "SPECIALIST_AGENTIC_GRAPH_SCHEMA_VERSION",
    "SpecialistAgenticDependencies",
    "SpecialistAgenticGraphError",
    "SpecialistAgenticState",
    "ModelTurnPort",
    "RequestDisclosureAction",
    "RequestEvidenceAction",
    "RequestFinanceAction",
    "RequestCalculationAction",
    "RequestHumanReviewAction",
    "SpecialistAction",
    "SpecialistAgenticInput",
    "SpecialistClaim",
    "SpecialistFinanceIntent",
    "SpecialistHumanReviewHandoff",
    "SpecialistL0Context",
    "SpecialistModelTurnRecord",
    "SpecialistModelTurnSource",
    "SpecialistNotebook",
    "SpecialistObservedReference",
    "SpecialistRouteCompletion",
    "SpecialistToolFailure",
    "SpecialistToolObservation",
    "SpecialistToolRequest",
    "SubmitWorkpaperAction",
    'build_specialist_agentic_state_graph',
]
