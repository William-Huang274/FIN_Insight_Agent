"""Thin local Workbench BFF for the native Dell review graph.

No generic proxy, application queue, checkpoint store or private-message route.
The native server owns sessions/runs/concurrency. Browser inputs cannot select
graphs, credentials, paths, model budgets or arbitrary checkpoint updates.
"""
from __future__ import annotations

import json
import os
import re
from difflib import unified_diff
from copy import deepcopy
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, unquote, quote
from uuid import UUID, uuid4
from sec_agent.research_foundation.task_asset_updates import AssetUpdateRequest

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from ...application.research_history import personal_page, merge_activity
from ... import generation_view
from ...application import question_directory
from sec_agent.research_foundation.research_questions import question_digest
from fastapi.responses import StreamingResponse, Response
from starlette.concurrency import run_in_threadpool
from langgraph_sdk.client import LangGraphClient
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sec_agent.research_foundation.data_ports import CompanyFinancialFactQuery

from sec_agent.agent_runtime.report_session import ReviewAction, abandoned_question_update
from sec_agent.agent_runtime.targeted_revision import report_digest, validate_revision_target
from .research_studio import build_studio_router, run_configuration, owned_configuration
from sec_agent.agent_runtime.execution_options import ExecutionOptions
from sec_agent.agent_runtime.manual_review import manual_review_available, apply_manual_review
from ...authentication import current_owner, service_owner

SURFACE = 'research_workbench'
GRAPH = 'report_session'
RESEARCH_GRAPH = "research_session"


def continuation_execution(thread, previous_run):
    """Resume the last run's effective options, not a later session default.

    Legacy records without a snapshot retain their session default. Never
    rewrite history or silently replace a malformed saved snapshot.
    """
    metadata = (previous_run or {}).get("metadata") or {}
    configured = ((previous_run or {}).get("config") or {}).get("configurable") or {}
    if "execution" in metadata and metadata["execution"] is not None:
        selection = metadata["execution"]
    elif "finsight_execution" in configured:
        selection = configured["finsight_execution"]
    else:
        selection = thread.get("metadata", {}).get("execution") or {}
    try:
        return ExecutionOptions.model_validate(selection).model_dump()
    except ValueError as exc:
        raise HTTPException(409, "历史运行配置无效，请核对后再接续；未提交新运行") from exc


class WorkpaperRecovery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=240)
    base_agent_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    submission: dict
    reason: str = Field(min_length=1, max_length=4000)
    confirmed: bool
    original_tool_arguments: str | None = Field(default=None, max_length=200000)

PUBLIC_EVENT_FIELDS = frozenset({"sequence", "error_code", "error_phase", "estimated_time", "kind", "actor", "event", "status", "call_id", "tool", "recorded_at",
    "model", "thinking", "reasoning_effort", "elapsed_ms", "input_tokens", "output_tokens", "total_tokens",
    "cache_hit_tokens", "cache_miss_tokens", "reasoning_tokens", "usage_reported", "error_type", "http_status_code",
    "max_output_tokens", "valid_tool_call_count", "invalid_tool_call_count", "success_scope", "run_id",
    "task_id", "objective", "activity_index", "responsible_author_count", "correction_round", "paper_id", "input_characters", "max_input_characters", "provider_call_attempted", "execution_source"})


def public_run_usage(audit_root, thread_id, run_id):
    """Read the existing public audit sink, including failed native nodes.

    No new store or billing authority; private message/reasoning files are never
    opened. The directory is host configured, IDs come from owned native runs.
    """
    if audit_root is None:
        return [], None
    root = Path(audit_root).resolve()
    path = (root / str(UUID(str(thread_id))) / str(UUID(str(run_id))) / "model-call-events.jsonl").resolve()
    if not path.is_relative_to(root):
        raise ValueError("public_audit_path_outside_configured_root")
    if not path.is_file():
        return [], None  # unavailable is not a measured zero
    events, partial = [], False
    with path.open('rb') as stream:
        lines = stream.readlines()
    for line in lines:
        try:
            raw = json.loads(line)
        except (ValueError, UnicodeError):
            partial = True  # append in progress/corruption; do not claim complete usage
            continue
        if not isinstance(raw, dict):
            partial = True
            continue
        if event := public_event({"kind": "model", **raw, "run_id": str(run_id)}):
            events.append(event)
    recovery = path.parent / "public-output-recovery.json"
    if recovery.is_file() and recovery.resolve().is_relative_to(root):
        recovered = json.loads(recovery.read_text(encoding="utf-8"))
        if recovered.get("origin") == "explicit_submission_projection_not_acceptance":
            events.extend(p for row in recovered.get("events", [])
                if (p := public_event({**row, "run_id": str(run_id)})) and p.get("kind") == "stage")
    ids = {e["call_id"] for e in events if e.get("kind") == "model" and e.get("call_id")}
    outcomes = {e["call_id"]: e for e in events if e.get("kind") == "model" and e.get("call_id") and e.get("event") == "outcome"}
    not_attempted = {i for i, e in outcomes.items() if e.get("provider_call_attempted") is False}
    possible_calls = ids - not_attempted
    totals = {key: sum(e[key] for e in outcomes.values() if isinstance(e.get(key), (int, float)) and not isinstance(e.get(key), bool))
              for key in ("input_tokens", "output_tokens", "total_tokens", "cache_hit_tokens", "cache_miss_tokens", "elapsed_ms")}
    return generation_view.compact(events), {"recorded_requests": len(ids), "reported_requests": sum(isinstance(e.get("total_tokens"), int) for e in outcomes.values()),
        "not_attempted_requests": len(not_attempted),
        "unknown_or_pending_requests": sum(not isinstance(outcomes.get(i, {}).get("total_tokens"), int) for i in possible_calls),
        "unknown_cache_requests": sum(not all(isinstance(outcomes.get(i, {}).get(k), int) for k in ("cache_hit_tokens", "cache_miss_tokens")) for i in possible_calls),
        "unknown_elapsed_requests": sum(not isinstance(outcomes.get(i, {}).get("elapsed_ms"), (int, float)) for i in possible_calls),
        "partial_audit": partial, **totals}


def public_event(value):
    if not isinstance(value, dict):
        return None
    result = {k: v for k, v in value.items() if k in PUBLIC_EVENT_FIELDS and isinstance(v, (str, int, float, bool, type(None)))}
    # Only the configuration flag is public. Never pass arbitrary thinking text.
    if result.get('thinking') not in (None, True, False, 'enabled', 'disabled', 'auto'):
        result.pop('thinking', None)
    if result.get('execution_source') not in ('native_checkpoint', 'provider_model', 'tool_execution'):
        result.pop('execution_source', None)
    if result.get("kind") == "task":
        result["dependency_ids"] = [v for v in value.get("dependency_ids", []) if isinstance(v, str)][:24]
        from sec_agent.agent_runtime.task_outcome import public_task_outcome
        note = public_task_outcome(value.get("task_outcome"))
        if note and note["task_id"] == value.get("task_id"):
            result["task_outcome"] = note
    if result.get("actor") == "responsibility_router":
        result["responsible_paper_ids"] = [v for v in value.get("responsible_paper_ids", [])
            if isinstance(v, str) and re.fullmatch(r"P\d{2}", v)][:24]
    return result if result.get("kind") in {"model", "tool", "stage", "task"} else None


def public_activity(audit_root, thread_id, run_id):
    """Only the separately persisted public progress log, never raw ACP messages."""
    if not audit_root:
        return []
    root = Path(audit_root).resolve()
    path = (root / str(UUID(str(thread_id))) / str(UUID(str(run_id))) / 'research-activity.jsonl').resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return []
    rows = []
    with path.open('rb') as stream:
        for line in stream:
            try:
                event = public_event(json.loads(line))
            except (ValueError, UnicodeError):
                continue
            if (event and event.get('actor') == 'research_partner'
                    and event.get('event') in ('assistant_message', 'tool_activity')):
                rows.append({**event, 'run_id': str(run_id)})
    return rows


def public_native_failures(state, run):
    """Project the latest native checkpoint's failure without raw exception data.

    Checkpoints belong to the native server. Never assign their current failure
    to an older run or expose provider payloads, filesystem paths or credentials.
    """
    events = []
    for index, task in enumerate(state.get("tasks", [])):
        raw = task.get("error")
        if not isinstance(raw, str) or not raw:
            continue
        match = re.match(r"(ValueError|RuntimeError|TypeError|TimeoutError)\(['\"]([a-z_]{3,96})(?=[:'\"])", raw)
        error_type, code = match.groups() if match else ("NativeNodeError", None)
        summary = "原生运行节点失败；已产生的候选输出保留，未通过的产物不会作为正式报告。"
        if code == "research_bundle_invalid_citations":
            summary = "研究底稿未通过交接时的引用校验，因而停止生成报告。已提交的候选底稿仍可查看。"
        elif code:
            summary = "原生节点返回执行错误，已产生的候选输出保留。"
        if code:
            summary += f"\n\n系统错误代码：`{code}`。此为运行系统的记录，并非模型自行解释。"
        actor = task.get("name", "research")
        actor = actor if isinstance(actor, str) and re.fullmatch(r"[a-z_]{1,80}", actor) else "research"
        events.append({"kind": "stage", "actor": actor, "event": "failure", "status": "error",
            "error_type": error_type, "objective": summary, "run_id": run["run_id"],
            "call_id": f"native-failure:{run['run_id']}:{index}",
            "recorded_at": run.get("updated_at") or run.get("created_at")})
    return events


def public_cost_estimate(events):
    from sec_agent.agent_runtime.usage_pricing import dated_public_cost
    starts = {e["call_id"]: e for e in events if e.get("kind", "model") == "model" and e.get("call_id") and e.get("event") == "started"}
    outcomes = {e["call_id"]: e for e in events if e.get("kind", "model") == "model" and e.get("call_id") and e.get("event") == "outcome"}
    amount, priced = 0.0, 0
    not_attempted = {i for i, e in outcomes.items() if e.get("provider_call_attempted") is False}
    for call_id, outcome in outcomes.items():
        if call_id in not_attempted:
            continue
        start = starts.get(call_id, {})
        model = start.get("model") or outcome.get("model")
        counts = [outcome.get(key) for key in ("cache_hit_tokens", "cache_miss_tokens", "output_tokens")]
        timestamp = start.get("recorded_at") or outcome.get("recorded_at")
        if timestamp and all(type(n) is int and n >= 0 for n in counts):
            value = dated_public_cost(model, *counts, timestamp)
            if value is not None:
                amount += value
                priced += 1
    return {"known_cny": round(amount, 6), "priced_requests": priced, "not_attempted_requests": len(not_attempted),
        "unknown_or_pending_requests": len((set(starts) | set(outcomes)) - not_attempted) - priced,
        "price_as_of": "2026-09-11", "notice": "按已报告用量和请求日期对应的公开分时单价估算，不是账单；旧记录保留原计价方案，未知/进行中请求未计入。"}


def review_interrupts(state):
    items = list(state.get("interrupts") or [])
    for task in state.get("tasks", []):
        items.extend(task.get("interrupts") or [])
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("value"), dict)
        and i["value"].get("kind") == "dell_report_review"]


def public_state(state):
    values = state.get("values", {})
    result = {k: deepcopy(values[k]) for k in ("report", "report_review", "report_version", "phase", "conversation",
        "question", "case_profile", "research_as_of", "snapshot_id", "research_stop_reason", "human_edits") if k in values}
    outcomes = {row["task_id"]: row["status"] for row in values.get("research_outcomes", [])}
    from sec_agent.agent_runtime.task_outcome import public_task_outcome
    result["task_outcome_history"] = [{"run_id": attempt.get("run_id"), "task_outcome": note}
        for attempt in values.get("research_attempt_history", []) for row in attempt.get("outcomes", [])
        if (note := public_task_outcome(row.get("task_outcome"))) and note["task_id"] == row.get("task_id")]
    result["research_tasks"] = [{**{key: deepcopy(row[key]) for key in ("task_id", "owner_role", "objective", "dependency_ids") if key in row},
        "status": outcomes.get(row["task_id"], row.get("status", "planned"))} for row in values.get("research_tasks", [])]
    from sec_agent.agent_runtime.research_session import can_continue_remaining_research
    result["can_continue_remaining"] = can_continue_remaining_research(values)
    result["research_attempt_history"] = [{key: deepcopy(row[key]) for key in ("run_id", "phase", "outcomes") if key in row}
        for row in values.get("research_attempt_history", [])]
    result["research_failures"] = []
    for row in values.get("research_failed_workpapers", []):
        agent = row.get("agent_state") or {}
        attempt = agent.get("last_submission_attempt") or {}
        arguments = attempt.get("arguments")
        # Only explicit deliverable prose is public. Invalid JSON, raw tool
        # payloads, private reasoning and checkpoint notebooks stay server-side.
        candidate = {key: arguments[key] for key in ("thesis", "mechanism", "narrative_markdown", "summary")
            if isinstance(arguments, dict) and isinstance(arguments.get(key), str)}
        notebook = agent.get("notebook") or {}
        records = notebook.get("model_turn_records") or []
        last_action = records[-1].get("action", {}) if records else {}
        # This is the model's explicit public handoff rationale, not reasoning
        # text and not a host-generated claim that unfinished work succeeded.
        explanation = last_action.get("reason_summary") if last_action.get("action") == "request_human_review" else None
        result["research_failures"].append({"run_id": row.get("run_id"), "task_id": row.get("task_id"),
            "reason": agent.get("review_reason"), "candidate": candidate,
            "model_explanation": explanation if isinstance(explanation, str) else None,
            "accepted": False,
            "validation_issues": [{key: deepcopy(item[key]) for key in ("location", "type", "message") if key in item}
                for item in attempt.get("validation_issues", []) if isinstance(item, dict)],
            "feedback_codes": list(dict.fromkeys(item["code"] for item in
                (attempt.get("feedback") or notebook.get("feedback", [])[-10:])
                if isinstance(item, dict) and isinstance(item.get("code"), str))),
            "model_turns": notebook.get("model_turn_count"), "tool_actions": notebook.get("tool_action_count"),
            "saved_observations": len(notebook.get("observations", []))})
    # Public source-bound deliverables, not private agent message histories.
    result["research_synthesis"] = {key: deepcopy(values["synthesis"][key]) for key in ("title", "narrative_markdown")
        if key in values.get("synthesis", {})}
    if values.get("synthesis_review"):
        result["synthesis_review"] = deepcopy(values["synthesis_review"])
    result["workpaper_reviews"] = []
    for actor in ("counter", "verifier"):
        review_state = values.get("case_review", {})
        reviewer = review_state.get(actor, {})
        review = reviewer.get("review")
        if reviewer.get("status") in {"incomplete_no_submission", "incomplete_review"}:
            # Separate the native limit notice from actual public model output.
            texts = [x for x in reviewer.get("incomplete_output", []) if isinstance(x, str)]
            if review:
                texts.extend("**尚未完成的检查**：" + item for item in review.get("unresolved_data_requests", []) if isinstance(item, str))
            for finding in reviewer.get("recorded_findings", {}).values():
                if not isinstance(finding, dict):
                    continue
                # Explicit public fields only; never expose native/private state.
                fields = [("原判断", "problematic_quote"), ("已发现的问题", "diagnosis"), ("建议修订", "requested_change")]
                text = "\n\n".join(f"**{label}**：{finding[key]}" for label, key in fields if isinstance(finding.get(key), str))
                if text:
                    texts.append("### 已保存审查发现（审查尚未完成）\n\n" + text)
            result["research_failures"].append({"run_id": review_state.get("source_run_id"),
                "task_id": "反证审查" if actor == "counter" else "事实与引用核验",
                "reason": "独立审查尚有未完成检查；已保存结果，不能进入报告交付。",
                "candidate": {"narrative_markdown": "\n\n".join(texts)}, "accepted": False,
                "model_explanation": None, "model_turns": reviewer.get("model_calls"),
                "tool_actions": reviewer.get("tool_calls"), "saved_observations": None,
                "validation_issues": [], "feedback_codes": [x for x in reviewer.get("runtime_notices", []) if isinstance(x, str)]})
        if not review:
            continue
        result["workpaper_reviews"].append({"actor": actor, "summary": review["summary"],
            "findings": [{key: deepcopy(row[key]) for key in ("finding_id", "paper_id", "severity",
                "problematic_quote", "diagnosis", "requested_change") if key in row} for row in review.get("findings", [])]})
    result["responsibility_history"] = [{"actor": row["actor"], "correction_round": row["correction_round"]}
        for row in values.get("convergence_history", [])]
    result["model_events"] = [p for e in values.get("model_events", []) if (p := public_event({"kind": "model", **e}))]
    result["can_respond"] = bool(review_interrupts(state))
    result["report_digest"] = report_digest(values["report"]) if values.get("report") else None
    result["can_accept"] = result["can_respond"] and result.get("phase") == "ready_for_human_review"
    result['can_manual_complete'] = result['can_respond'] and manual_review_available(values)
    result['human_edit_count'] = len(values.get('human_edits', []))
    # No tasks, raw native messages, private checkpoints or source filesystem paths.
    return result


def can_abandon_question(thread, state, last_run=None):
    tasks = state.get("tasks") or []
    # Some native error-handler failures expose no pending tasks in state.
    # Use the latest server-owned run metadata, never browser-supplied state.
    missing_task_failure = (not tasks and last_run and last_run.get("status") == "error"
        and last_run.get("metadata", {}).get("human_action") == "ask"
        and last_run.get("metadata", {}).get("surface") == SURFACE)
    return (thread.get("status") == "error" and not review_interrupts(state)
        and state.get("values", {}).get("request_action") == "ask"
        and bool(state.get("values", {}).get("report"))
        and (missing_task_failure or (bool(tasks)
            and all(t.get("name") in {"writer", "quick_writer"} and t.get("error") for t in tasks))))


def can_restart_remaining_node(thread, state, last_run, usage):
    tasks = state.get("tasks", [])
    return bool(thread.get("status") == "error" and len(tasks) == 1
        and tasks[0].get("name") in {"remaining_research", "convergence"} and tasks[0].get("error")
        and last_run and last_run.get("metadata", {}).get("human_action") in {"research", "continue_remaining"}
        and usage and usage["recorded_requests"] > 0 and not usage["unknown_or_pending_requests"] and not usage["partial_audit"])


class ProjectMaterials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project_id: UUID
    document_ids: list[str] = Field(default_factory=list, max_length=12)
    sec_version: UUID | None = None

    @model_validator(mode='after')
    def nonempty(self):
        if not self.document_ids and self.sec_version is None:
            raise ValueError('请选择项目资料或SEC数据版本')
        return self


from sec_agent.agent_runtime.model_choices import Effort, RATES
from sec_agent.agent_runtime.project_sponsorship import SponsorshipRequest, public_scope
from ... import private_funding
from . import project_work, research_desk as desk


class DeskAction(ReviewAction):
    desk_refs: desk.Refs | None = None


class NewSession(BaseModel):
    desk_refs: desk.Refs | None = None
    personal_project_id: UUID | None = None
    research_as_of: str | None = Field(None, strict=True, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    exclude_research_history: bool = Field(False, strict=True)
    reasoning_effort: Effort | None = None
    sponsorship: SponsorshipRequest | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="新研究任务", min_length=1, max_length=120)
    mode: Literal["review", "research"] = "review"
    question: str | None = Field(default=None, min_length=10, max_length=16000)
    defer_start: bool = False
    studio_assistant_id: UUID | None = None
    execution: ExecutionOptions | None = None
    project_materials: ProjectMaterials | None = None
    asset_context_id: UUID | None = None

    @model_validator(mode='after')
    def supported_delivery(self):
        if self.research_as_of is not None:
            if self.mode != 'research' or self.asset_context_id or self.studio_assistant_id:
                raise ValueError("仅新建个人研究可指定资料截止日，交接和自定义配置沿用原有规则")
            date.fromisoformat(self.research_as_of)
        if self.execution is not None:
            if self.execution.runtime_profile:
                raise ValueError("organization_profile_requires_organization_project")
            self.execution.require_report_workflow()
        return self


def research_cutoff(day: str | None, now: datetime) -> str:
    """Use the existing UTC instant contract throughout the life of the research."""
    if day is not None:
        selected = date.fromisoformat(day)
        if selected > now.date():
            raise HTTPException(422, '资料截止日不能晚于今天（UTC）。')
        if selected < now.date():
            now = datetime.combine(selected, time.max, tzinfo=timezone.utc)
    return now.isoformat().replace('+00:00', 'Z')


class ResearchGuidance(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=4000)


def check_history_scope(body: NewSession, intake):
    if not body.exclude_research_history:
        return
    if (body.mode != 'research' or intake or body.asset_context_id or body.studio_assistant_id
            or (body.sponsorship and body.sponsorship.preferred_execution_id)
            or (body.execution and body.execution.mode != 'normal')):
        raise HTTPException(409, '不查历史研究时，请从空白的普通研究开始，不带入前题、交接或自定义配置。')


def check_fresh_material(row):
    origin = row.get('project_origin') or {}
    if (origin.get('source_role') in ('project_research_artifact', 'project_source_snapshot_with_user_note', 'research_record')
            or any(k in origin for k in ('research_origin', 'asset_capture', 'ongoing_research'))
            or row.get('name', '').startswith('【历史题目】')):
        raise HTTPException(409, '本次已关闭历史研究。请移除旧研究、历史题目或收藏，再保存或开始。普通附件仍可使用。')


def check_material_family(library, scope, document_id):
    from sec_agent.research_foundation.project_asset_versions import document_versions

    # A renamed revision can still belong to an archived question.
    version, = document_versions(library.documents, scope, ids=[document_id])
    check_fresh_material(version)
    if version['version_info']['parent']:
        root = version['version_info']['family']
        check_fresh_material(library.documents.get(scope, root))


def graph_for_thread(thread):
    graph = thread.get("metadata", {}).get("graph", GRAPH)
    if graph not in {GRAPH, RESEARCH_GRAPH}:
        raise HTTPException(409, "会话的执行入口不受本工作台支持")
    return graph


class ReportSessionService:
    def __init__(self, api_url, artifacts, *, sdk=None, audit_root=None, research_profile=None, attachment_store=None, attachment_archive_roots=()):
        parsed = urlsplit(api_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "langgraph-api"} or parsed.username or parsed.query or parsed.fragment:
            raise ValueError("report_session_server_must_be_local")
        self.http = httpx.AsyncClient(base_url=api_url, trust_env=False, transport=httpx.AsyncHTTPTransport(retries=0),
            timeout=httpx.Timeout(300, connect=5))
        self.sdk = sdk or LangGraphClient(self.http)
        self.artifacts = artifacts
        self.audit_root = audit_root
        self.research_profile = deepcopy(research_profile)
        self.attachment_store = attachment_store
        from ...attachment_archive import AttachmentArchive
        self.attachment_archives = tuple(AttachmentArchive(root) for root in attachment_archive_roots)

    async def owned_thread(self, thread_id):
        thread = await self.sdk.threads.get(str(thread_id))
        if (thread.get("metadata", {}).get("surface") != SURFACE
                or thread.get('metadata', {}).get('owner_id', 'local-pilot') != service_owner()):
            raise HTTPException(404, "研究会话不存在")
        return thread

    async def state(self, thread_id):
        await self.owned_thread(thread_id)
        return await self.sdk.threads.get_state(str(thread_id))

    async def report_state(self, thread_id, checkpoint_id=None):
        if checkpoint_id is None:
            return await self.state(thread_id)
        await self.owned_thread(thread_id)
        state = await self.sdk.threads.get_state(str(thread_id), checkpoint_id=str(checkpoint_id))
        if not report_snapshot(state):
            raise HTTPException(404, "该历史记录没有完成的报告版本")
        return state

    async def all_runs(self, thread_id):
        """Read native pagination; do not call ten recent runs a session total."""
        rows, offset = {}, 0
        while True:
            page = await self.sdk.runs.list(str(thread_id), limit=100, offset=offset)
            rows.update({row["run_id"]: row for row in page})
            if len(page) < 100:
                return list(rows.values())
            offset += len(page)

    async def report_history(self, thread_id, before=None):
        if before is None:
            return await self.sdk.threads.get_history(str(thread_id), limit=10)
        # API 0.13.3 POST rejects SDK string cursors and fails on its own
        # CheckpointConfig shape. Its documented GET cursor route works.
        response = await self.http.get(f"/threads/{thread_id}/history",
            params={"limit": 10, "before": str(before)})
        response.raise_for_status()
        return response.json()


def report_snapshot(state):
    """Only completed human-review snapshots, not intermediate Writer output."""
    values = state.get("values", {})
    return bool(values.get("report") and values.get("report_version") and (
        "human_review" in state.get("next", []) or values.get("phase") == "human_reviewed_not_released"))


def build_report_sessions_router(service):
    from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
    from sec_agent.research_foundation.task_asset_updates import TaskAssetUpdates, TaskAssetView
    from sec_agent.research_foundation.asset_workspace import AssetConflict
    def project_access_error(thread_id):
        from sec_agent.research_foundation.project_asset_access import require_task_assets, ProjectAssetUnavailable
        if service.attachment_store:
            try: require_task_assets(TaskAssetView(service.attachment_store.root, thread_id), thread_id)
            except ProjectAssetUnavailable as exc: return str(exc)
            except (ValueError, OSError): return '任务资料版本校验失败，请检查已保存资料；不会自动回退到旧版本。'
        return None

    async def require_project_access(thread_id):
        error = await run_in_threadpool(project_access_error, thread_id)
        if error: raise HTTPException(409, error)

    def archived(thread):
        return (getattr(service, 'artifacts', object()) is None
                and thread.get('metadata', {}).get('graph_id') == GRAPH)

    async def protect_archive(request: Request):
        tid = request.path_params.get('thread_id')
        if tid and request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            thread = await service.owned_thread(tid)
            if archived(thread):
                raise HTTPException(409, '这是旧版只读研究档案；请新建研究继续，原始报告和运行记录仍可查看。')
            # Stopping a running request must remain possible after a data
            # publication changes; cancellation cannot dispatch new research.
            intake = thread.get('metadata', {}).get('business_intake')
            if intake and not request.url.path.endswith('/cancel'):
                from ...research_intake import require_binding
                await require_binding(service, intake['binding'])

    router = APIRouter(dependencies=[Depends(protect_archive)])
    from ...application.reader_evidence import install, authorize
    install(router, service, chat=False, owned=service.owned_thread)

    @router.get('/research-sessions/{thread_id}/asset-updates')
    async def asset_updates(thread_id: UUID, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        thread = await service.owned_thread(thread_id)
        if service.attachment_store is None:
            raise HTTPException(503, '本部署未配置资产存储')
        from ...application.task_asset_updates import update_status
        return await run_in_threadpool(update_status, service.attachment_store.root, service_owner(),
                                       thread_id, thread.get('metadata', {}))

    @router.post('/research-sessions/{thread_id}/asset-updates')
    async def prepare_asset_update(thread_id: UUID, body: AssetUpdateRequest, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        if graph_for_thread(thread) != RESEARCH_GRAPH or service.attachment_store is None:
            raise HTTPException(409, '仅当前研究任务可采用新版项目资料')
        if thread.get('metadata', {}).get('project_materials_status') not in (None, 'ready'):
            raise HTTPException(409, '原始任务资料尚未准备完成')
        if thread['metadata'].get('exclude_research_history') and body.ref.kind == 'document':
            from sec_agent.research_foundation.project_library import ProjectLibrary
            library = ProjectLibrary(service.attachment_store.root.parent / 'project-library')
            try:
                scope = await run_in_threadpool(library.scope, service_owner(), body.ref.project_id)
                await run_in_threadpool(check_material_family, library, scope, body.ref.version_id)
            except (KeyError, ValueError, ProjectAssetUnavailable):
                raise HTTPException(409, '不能确认所选资料的来源，请保留原版本。') from None
        try:
            result = await run_in_threadpool(TaskAssetUpdates(service.attachment_store.root).prepare,
                service_owner(), thread_id, thread.get('metadata', {}), body)
        except KeyError:
            raise HTTPException(404, '所选资产不属于当前用户或版本不存在') from None
        except (AssetConflict, ProjectAssetUnavailable) as exc:
            raise HTTPException(409, str(exc)) from None
        except Exception:
            raise HTTPException(409, '资料准备未确认完成，原任务仍用原版本；请刷新查看记录，不会自动重试或启动模型') from None
        return {'revision': result['revision'], 'state': result['state'],
                'notice': '已保存版本选择，下一次运行采用；当前运行和旧结果保留。' if result['state'] == 'ready' else '该请求尚未就绪，请检查更新记录。'}

    @router.post('/research-sessions/{thread_id}/asset-updates/{revision}/abandon')
    async def abandon_asset_preparation(thread_id: UUID, revision: int, request: Request):
        browser_write(request)
        await service.owned_thread(thread_id)
        if service.attachment_store is None:
            raise HTTPException(503, '本部署未配置资产存储')
        try:
            await run_in_threadpool(TaskAssetUpdates(service.attachment_store.root).abandon_preparation, thread_id, revision)
        except AssetConflict as exc:
            raise HTTPException(409, str(exc)) from None
        return {'state': 'abandoned', 'notice': '已放弃未完成的准备，原任务保持原输入；副本与失败记录保留，可重新选择版本。'}

    def browser_write(request):
        # A cross-site form/opaque fetch must not be able to start paid work.
        if request.headers.get("x-workbench-request") != "1":
            raise HTTPException(403, "缺少本地工作台请求标识")
        origin = request.headers.get("origin")
        if origin:
            allowed = {str(request.base_url).rstrip("/"), "http://127.0.0.1:5173", "http://localhost:5173"}
            if origin not in allowed:
                raise HTTPException(403, "拒绝跨站点执行请求")

    from ...model_access import router_for
    router.include_router(router_for(service, browser_write))
    question_directory.install_personal(router, service, SURFACE, service_owner, browser_write)

    @router.get("/research-sessions")
    async def sessions(response: Response, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        response.headers['Cache-Control'] = 'private, no-store'
        owner = service_owner()
        directory = await run_in_threadpool(question_directory.Directory, service, owner, personal=True)
        return await personal_page(service.sdk, SURFACE, owner, offset, limit, directory=directory)

    from sec_agent.agent_runtime.personal_research_keys import ResearchKeys, requires_personal_key

    def personal_enabled():
        return os.getenv('FINSIGHT_ON_DEMAND_ENABLED') != '1' or os.getenv('FINSIGHT_PERSONAL_RESEARCH_ENABLED') == '1'

    from sec_agent.agent_runtime.research_budget import personal_budget_status

    @router.get("/personal-research-key")
    async def personal_key_status(request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        owner = current_owner(request)
        store = ResearchKeys.configured()
        return {"personal_budget": await run_in_threadpool(personal_budget_status, owner, os.environ),
            "personal_keys_enabled": store is not None, "personal_key_required": requires_personal_key(owner),
            "personal_key_configured": bool(store and await run_in_threadpool(store.contains, owner))}

    @router.put("/personal-research-key")
    @router.delete("/personal-research-key")
    async def personal_key(request: Request):
        browser_write(request)
        store = ResearchKeys.configured()
        if not store:
            raise HTTPException(503, "部署尚未配置个人凭据存储")
        owner = current_owner(request)
        if request.method == "DELETE":
            await run_in_threadpool(store.remove, owner)
            return {"configured": False}
        data = bytearray()
        async for chunk in request.stream():
            if len(chunk) + len(data) > 512:
                raise HTTPException(422, "密钥格式无效")
            data.extend(chunk)
        try:
            await run_in_threadpool(store.save, owner, data.decode('ascii'))
        except (UnicodeError, ValueError):
            raise HTTPException(422, "密钥格式无效") from None
        return {"configured": True}

    @router.get("/research-session-config")
    async def configuration(response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        profile = getattr(service, "research_profile", None)
        store = ResearchKeys.configured()
        owner = service_owner()
        review_copy = (os.environ.get("FINSIGHT_WORKBENCH_REVIEW_COPY") == "1"
                       and os.environ.get("FINSIGHT_AUTH_MODE", "local") == "local"
                       and not profile and not service.artifacts and not getattr(service, "intake_enabled", False))
        return {**({"review_copy": True} if review_copy else {}), "personal_keys_enabled": store is not None,
            "personal_budget": await run_in_threadpool(personal_budget_status, owner, os.environ),
            "personal_key_required": requires_personal_key(owner),
            "personal_key_configured": bool(store and await run_in_threadpool(store.contains, owner)),
            "fresh_research_enabled": profile is not None and personal_enabled(), "legacy_review_enabled": service.artifacts is not None,
            **(deepcopy(profile) if profile else {}),
            "supports_research_as_of": profile is not None and personal_enabled(),
            "research_today": datetime.now(timezone.utc).date().isoformat()}

    @router.get("/research-studio")
    async def research_studio():
        # Public, answer-free packaged methods; no caller-selected file paths or secrets.
        from sec_agent.research_foundation.research_methods import METHODS, get_research_method
        return {"methods": [get_research_method(key) for key in METHODS],
            "origin": "workbench_packaged_methods", "editable_runtime": False,
            "notice": "方法为本地工作台源码版本；草稿不发布到运行服务。运行图单独从原生服务读取。"}

    @router.get("/research-studio/graph/{kind}")
    async def research_studio_graph(kind: Literal["research", "review"]):
        graph_id = RESEARCH_GRAPH if kind == "research" else GRAPH
        try:
            graph = await service.sdk.assistants.get_graph(graph_id)
        except httpx.HTTPError as exc:
            raise HTTPException(502, "原生运行图暂不可读取，请稍后重试") from exc
        # Node data may include implementation details; expose only IDs and topology.
        return {"graph_id": graph_id, "origin": "native_runtime", "editable_runtime": False,
            "nodes": [{"id": str(n["id"])} for n in graph.get("nodes", [])],
            "edges": [{"source": str(e["source"]), "target": str(e["target"]),
                "conditional": bool(e.get("conditional"))} for e in graph.get("edges", [])]}

    @router.get("/research-sessions/{thread_id}/report-versions")
    async def report_versions(thread_id: UUID, before: UUID | None = None):
        await service.owned_thread(thread_id)
        history = await service.report_history(thread_id, before)
        versions = {}
        for state in history:
            if not report_snapshot(state):
                continue
            values = state["values"]
            number = values["report_version"]
            versions.setdefault(number, {"version": number, "checkpoint_id": state["checkpoint"]["checkpoint_id"],
                "created_at": state.get("created_at"), "title": values["report"]["title"],
                "reason": values.get("report_revision_reason") or "历史版本未单独记录修订原因"})
        return {"versions": list(versions.values()),
            "next_cursor": history[-1]["checkpoint"]["checkpoint_id"] if len(history) == 10 else None}

    @router.get("/research-sessions/{thread_id}/report-versions/{checkpoint_id}")
    async def report_version(thread_id: UUID, checkpoint_id: UUID):
        state = await service.report_state(thread_id, checkpoint_id)
        values = state["values"]
        return {"report": values["report"], "report_version": values["report_version"],
            "report_digest": report_digest(values["report"]),
            "report_review": values.get("report_review"), "reason": values.get("report_revision_reason"),
            "checkpoint_id": str(checkpoint_id)}

    @router.get("/research-sessions/{thread_id}/report-diff")
    async def report_diff(thread_id: UUID, before: UUID, after: UUID | None = None):
        old = (await service.report_state(thread_id, before))["values"]
        current = await service.report_state(thread_id, after)
        if not report_snapshot(current):
            raise HTTPException(409, "当前修订尚未完成，请完成后比较，或选择已完成的历史版本")
        new = current["values"]
        if not new.get("report"):
            raise HTTPException(409, "报告尚未生成")
        return {"before_version": old["report_version"], "after_version": new["report_version"],
            "reason": new.get("report_revision_reason") or "历史版本未单独记录修订原因",
            "diff": "\n".join(unified_diff(old["report"]["narrative_markdown"].splitlines(),
                new["report"]["narrative_markdown"].splitlines(), fromfile=f"v{old['report_version']}",
                tofile=f"v{new['report_version']}", lineterm="")),
            "before_citation_ids": list(old["report"].get("citations", {})),
            "after_citation_ids": list(new["report"].get("citations", {})),
            "charts_changed": old["report"].get("charts", []) != new["report"].get("charts", []),
            "citations_changed": old["report"].get("citations", {}) != new["report"].get("citations", {})}

    @router.post('/research-sessions/{thread_id}/financial-facts')
    async def task_financial_query(thread_id: UUID, body: CompanyFinancialFactQuery):
        thread = await service.owned_thread(thread_id)
        if service.attachment_store is None:
            raise HTTPException(503, '本部署未配置任务资料存储')
        from sec_agent.research_foundation.project_financial_facts import query_task_financial_snapshot
        try:
            return await run_in_threadpool(query_task_financial_snapshot, service.attachment_store.root,
                TaskAssetView(service.attachment_store.root, thread_id).financial_scope, body, thread['metadata']['research_as_of'])
        except (KeyError, ValueError, OSError):
            raise HTTPException(409, '本任务财务数据未就绪、校验失败或查询超出研究时点；不会改读其他资料。') from None

    @router.post("/research-sessions")
    async def create(body: NewSession, request: Request):
        if not personal_enabled():
            raise HTTPException(409, '新研究请使用项目的按需任务入口；历史记录仍可读取和接续')
        browser_write(request)
        check_history_scope(body, request.scope.get('finsight_intake_context'))
        asset_context = None
        if body.asset_context_id:
            if body.mode != 'research' or not body.defer_start or body.project_materials or body.question:
                raise HTTPException(422, '资产交接须先准备草稿，问题和资料由已保存交接记录提供')
            from ...application.asset_handoff import load_asset_context, context_materials
            asset_context = await run_in_threadpool(load_asset_context, service, service_owner(), body.asset_context_id)
            body = body.model_copy(update={'question': asset_context['question'], 'project_materials': ProjectMaterials.model_validate(context_materials(asset_context))})
        await project_work.validate_target(service,service_owner(),body.personal_project_id,
            other=body.project_materials.project_id if body.project_materials else None,
            supported=not request.scope.get('finsight_intake_context'))
        project_library = None
        project_rows = []
        if body.project_materials:
            if body.mode != 'research' or not body.defer_start:
                raise HTTPException(422, '项目资料须先保存为研究草稿，核对后再启动')
            if service.attachment_store is None:
                raise HTTPException(503, '本部署未配置任务资料存储')
            from sec_agent.research_foundation.project_library import ProjectLibrary
            project_library = ProjectLibrary(service.attachment_store.root.parent / 'project-library')
            selection = body.project_materials
            if len(set(selection.document_ids)) != len(selection.document_ids):
                raise HTTPException(422, '请勿重复选择同一份项目资料')
            try:
                scope = await run_in_threadpool(project_library.scope, service_owner(), selection.project_id)
                for document_id in selection.document_ids:
                    project_rows.append(await run_in_threadpool(project_library.documents.get, scope, document_id))
                    if body.exclude_research_history:
                        await run_in_threadpool(check_material_family, project_library, scope, document_id)
                if selection.sec_version:
                    from sec_agent.research_foundation.project_sec_sources import ProjectSecSources
                    project_sec = ProjectSecSources(project_library)
                    for kind in ('sec_companyfacts', 'sec_submissions'):
                        await run_in_threadpool(project_sec.raw, service_owner(), selection.project_id, selection.sec_version, kind)
            except ProjectAssetUnavailable as exc:
                raise HTTPException(409, str(exc)) from None
            except (KeyError, ValueError):
                raise HTTPException(404, '所选项目或资料不存在于当前工作区') from None
        if service_owner() != 'local-pilot' and body.mode != 'research':
            raise HTTPException(403, '共享历史样例只在本地个人模式开放')
        graph, payload = GRAPH, {"open": True}
        if body.mode == "research":
            profile = getattr(service, "research_profile", None)
            if not profile:
                raise HTTPException(503, "完整新研究入口尚未在本部署启用；不会退回旧报告冒充新研究")
            from sec_agent.agent_runtime.research_session import ResearchRequest
            graph = RESEARCH_GRAPH
            payload = ResearchRequest(question=body.question or profile["default_question"]).model_dump(mode="json")
        elif body.question is not None:
            raise HTTPException(422, "研究问题请使用新研究模式；打开旧报告不执行研究")
        elif service.artifacts is None:
            raise HTTPException(409, "本部署未配置旧报告；可以创建新研究或打开任务历史")
        if body.defer_start and body.mode != "research":
            raise HTTPException(422, "只有新研究支持先上传资料")
        metadata = {"surface": SURFACE, "title": body.title, "graph": graph, "mode": body.mode, 'owner_id': service_owner()}
        if body.exclude_research_history:
            metadata['exclude_research_history'] = True
            if body.execution is None:
                metadata['execution'] = ExecutionOptions(mode='normal').model_dump()
        intake = request.scope.get('finsight_intake_context')
        if intake and body.research_as_of is not None:
            raise HTTPException(422, '组织任务的资料截止日由原任务确定。')
        if body.sponsorship and (intake or graph != RESEARCH_GRAPH or body.studio_assistant_id):
            raise HTTPException(409, '组织资助只支持本人的普通研究。')
        if intake:
            metadata['business_intake'] = intake
            metadata['business_prepared'] = False
        if asset_context:
            metadata['asset_context'] = asset_context
        if graph == RESEARCH_GRAPH:
            store = ResearchKeys.configured()
            personal = bool(store and await run_in_threadpool(store.contains, service_owner()))
            if not body.sponsorship and (personal or requires_personal_key(service_owner())):
                metadata["personal_provider_key"] = True
            if metadata.get("personal_provider_key") and not personal and not body.defer_start:
                raise HTTPException(409, "请先保存当前账户的 DeepSeek API Key")
            # Freeze new research at creation time; continuations retain it.
            # Existing tasks without this field keep their historical binding.
            metadata['original_question_digest'] = question_digest(payload['question'])
            metadata['research_as_of'] = (intake['binding']['research_as_of'] if intake else
                                          research_cutoff(body.research_as_of, datetime.now(timezone.utc)))
        if body.execution:
            if graph != RESEARCH_GRAPH:
                raise HTTPException(422, "运行模式选择仅适用于研究任务")
            try:
                body.execution.validate_catalog((service.research_profile or {}).get("branch_topics", []))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            metadata["execution"] = body.execution.model_dump()
        if body.studio_assistant_id:
            if graph != RESEARCH_GRAPH:
                raise HTTPException(422, "研究配置需要新研究模式")
            _, studio = await owned_configuration(service, body.studio_assistant_id)
            metadata.update(studio_assistant_id=str(body.studio_assistant_id), studio_configuration_title=studio.title,
                studio_configuration_digest=studio.digest)
        if body.defer_start:
            metadata["pending_question"] = payload["question"]
        if body.project_materials:
            metadata['project_materials_status'] = 'preparing'
        private_funding.bind_effort(metadata, body, supported=graph == RESEARCH_GRAPH and not intake)
        if body.execution and body.execution.model in RATES and (
                not body.sponsorship or body.sponsorship.model != body.execution.model):
            raise HTTPException(409, 'GPT 需要选择对应的组织资助模型。')
        creation = {'thread_id': intake['task_id']} if intake else {}
        if body.sponsorship:
            creation = await private_funding.bind(metadata, body.sponsorship, draft=body.defer_start)
        if body.desk_refs:
            if intake or graph!=RESEARCH_GRAPH:
                raise HTTPException(409,'只有普通个人研究支持工作台选择。')
            metadata['desk_selection']=await desk.selection(service,service_owner(),body.personal_project_id,metadata,body.desk_refs)
        thread = await service.sdk.threads.create(metadata=metadata, **creation)
        desk.require_created(thread,metadata)
        private_funding.verify_selection(metadata, thread)
        if (body.research_as_of is not None and
                thread.get('metadata', {}).get('research_as_of') != metadata['research_as_of']):
            raise HTTPException(409, '未能核实保存的资料截止日，未启动研究。请核对新记录。')
        if body.exclude_research_history and thread.get('metadata', {}).get('exclude_research_history') is not True:
            raise HTTPException(409, '无法确认新研究的历史限制，未启动模型。请勿继续使用该草稿。')
        if not body.project_materials:
            await project_work.bind(service,service_owner(),body.personal_project_id,thread['thread_id'])
        if body.project_materials:
            try:
                if project_rows:
                    await run_in_threadpool(service.attachment_store.copy_project_materials, thread['thread_id'],
                                            body.project_materials.project_id, project_rows)
                if body.project_materials.sec_version:
                    from sec_agent.research_foundation.project_financial_facts import prepare_task_financial_snapshot
                    financial = await run_in_threadpool(prepare_task_financial_snapshot, project_sec, service_owner(),
                        body.project_materials.project_id, body.project_materials.sec_version,
                        service.attachment_store.root, thread['thread_id'])
                    await service.sdk.threads.update(thread['thread_id'], metadata={'project_financial_data': financial})
                await run_in_threadpool(project_library.assign_new_thread, service_owner(),
                                        body.project_materials.project_id, thread['thread_id'])
                await service.sdk.threads.update(thread['thread_id'], metadata={'project_materials_status': 'ready'})
            except Exception:
                raise HTTPException(409, f"研究草稿 {thread['thread_id']} 已保留，项目资料准备未确认完成；未启动模型，请检查草稿，不要重复创建。") from None
        if body.defer_start:
            return {"thread_id": thread["thread_id"], "run_id": None, "status": "draft"}
        await require_project_access(thread["thread_id"])
        run_config = await run_configuration(service, thread)
        chosen=await desk.verified(service,thread,thread.get('metadata',{}).get('desk_selection'))
        desk_metadata=desk.bind(run_config,chosen)
        run = await service.sdk.runs.create(thread["thread_id"], graph, input=payload, stream_mode="custom",
            config=run_config,
            stream_subgraphs=True, stream_resumable=True, multitask_strategy="reject", metadata={"surface": SURFACE, "human_action": body.mode,"request_turn":1, **desk_metadata, "execution": run_config["configurable"]["finsight_execution"], "request_message": payload.get("question")})
        return {"thread_id": thread["thread_id"], "run_id": run["run_id"], "status": run["status"]}

    @router.post("/research-sessions/{thread_id}/start")
    async def start_draft(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        await require_project_access(thread_id)
        if thread.get('metadata', {}).get('business_intake') and not request.scope.get('finsight_intake_start'):
            raise HTTPException(409, '请从项目任务页启动此研究，以保留业务提交凭证')
        question = thread.get("metadata", {}).get("pending_question")
        if thread.get('metadata', {}).get('project_materials_status') not in (None, 'ready'):
            raise HTTPException(409, '项目资料准备未完成，不能启动研究；请检查原草稿')
        if graph_for_thread(thread) != RESEARCH_GRAPH or not service.research_profile or not question:
            raise HTTPException(409, "这不是待启动的新研究任务")
        if not thread.get('metadata', {}).get('sponsorship') and (
                requires_personal_key(service_owner()) or thread.get("metadata", {}).get("personal_provider_key")):
            store = ResearchKeys.configured()
            if store is None or not await run_in_threadpool(store.contains, service_owner()):
                raise HTTPException(409, "请先保存当前账户的 DeepSeek API Key")
        if await service.sdk.runs.list(str(thread_id), limit=1):
            raise HTTPException(409, "本任务已有启动记录，请查看状态；不会重复启动付费研究")
        from sec_agent.agent_runtime.research_session import ResearchRequest
        run_config = await run_configuration(service, thread)
        chosen=await desk.verified(service,thread,thread.get('metadata',{}).get('desk_selection'))
        desk_metadata=desk.bind(run_config,chosen)
        run = await service.sdk.runs.create(str(thread_id), RESEARCH_GRAPH,
            config=run_config,
            input=ResearchRequest(question=question).model_dump(mode="json"), stream_mode="custom", stream_subgraphs=True,
            stream_resumable=True, multitask_strategy="reject", metadata={"surface": SURFACE, "human_action": "research","request_turn":1, **desk_metadata, "execution": run_config["configurable"]["finsight_execution"], "request_message": question,
                **({'business_operation_id': request.scope['finsight_intake_start']} if request.scope.get('finsight_intake_start') else {})})
        return {"thread_id": str(thread_id), "run_id": run["run_id"], "status": run["status"]}

    @router.post("/research-sessions/{thread_id}/guidance")
    async def guidance(thread_id: UUID, body: ResearchGuidance, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        if graph_for_thread(thread) != RESEARCH_GRAPH or thread.get("status") != "busy":
            raise HTTPException(409, "此入口仅用于研究运行中的补充意见；结束后请使用追问或修订")
        metadata = thread.get("metadata", {})
        items = list(metadata.get("research_guidance", []))
        if len(items) >= 12:
            raise HTTPException(409, "本任务已有12条运行中意见，请等待处理后在人工点继续")
        items.append({"message": body.message, "created_at": datetime.now(timezone.utc).isoformat()})
        await service.sdk.threads.update(str(thread_id), metadata={"research_guidance": items})
        return {"recorded": True, "notice": "已保存到原生任务。后续研究/审查/写作阶段交接时读取；不打断正在生成的模型回复，不绕过工具权限。"}

    @router.post("/research-sessions/{thread_id}/acknowledge-incomplete")
    async def acknowledge_incomplete(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        state = await service.sdk.threads.get_state(str(thread_id))
        interrupts = [*state.get("interrupts", []), *[i for task in state.get("tasks", []) for i in task.get("interrupts", [])]]
        if graph_for_thread(thread) != RESEARCH_GRAPH or not any(i.get("value", {}).get("kind") == "research_needs_attention" for i in interrupts):
            raise HTTPException(409, "当前没有待确认的未完成研究交接")
        run = await service.sdk.runs.create(str(thread_id), RESEARCH_GRAPH, command={"resume": {"action": "acknowledge"}},
            config=await run_configuration(service, thread),
            multitask_strategy="reject", metadata={"surface": SURFACE, "human_action": "acknowledge_incomplete", "model_calls_requested": 0})
        return {"run_id": run["run_id"], "notice": "只确认已查看；不接受报告、不重跑研究。"}

    @router.post("/research-sessions/{thread_id}/recover-workpaper")
    async def recover_saved_workpaper(thread_id: UUID, body: WorkpaperRecovery, request: Request):
        browser_write(request)
        from ...authentication import current_owner
        from sec_agent.agent_runtime.workpaper_intervention import recover_workpaper
        thread = await service.owned_thread(thread_id)
        state = await service.sdk.threads.get_state(str(thread_id))
        interrupts = [*state.get('interrupts', []), *[i for t in state.get('tasks', []) for i in t.get('interrupts', [])]]
        if (graph_for_thread(thread) != RESEARCH_GRAPH or thread.get('status') in {'busy', 'error'}
                or not any(i.get('value', {}).get('kind') == 'research_needs_attention' for i in interrupts)):
            raise HTTPException(409, '请在研究暂停、待处理时修正未交出的底稿')
        decision = {'action': 'recover_workpaper', **body.model_dump()}
        try:
            recover_workpaper(state.get('values', {}), decision, owner=current_owner(request))
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        await require_project_access(thread_id)
        last_runs = await service.sdk.runs.list(str(thread_id), limit=1)
        previous = last_runs[0] if last_runs else None
        config = await run_configuration(service, thread, continuation_execution(thread, previous))
        chosen=await desk.verified(service,thread,((previous or {}).get('metadata') or {}).get('desk_selection'))
        config.setdefault('configurable', {})['manual_review_owner'] = current_owner(request)
        desk_metadata=desk.bind(config,chosen)
        run = await service.sdk.runs.create(str(thread_id), RESEARCH_GRAPH,
            command={'resume': decision}, config=config, multitask_strategy='reject',
            metadata={'surface': SURFACE, 'human_action': 'recover_workpaper',**desk_metadata,
                'execution': config['configurable']['finsight_execution'],
                **({'continued_from_run_id': previous['run_id']} if previous else {})})
        return {'run_id': run['run_id'], 'notice': '保存人工修正并接续下游；原始失败和其他角色底稿保留。'}

    @router.post("/research-sessions/{thread_id}/continue-remaining")
    async def continue_remaining(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        state = await service.sdk.threads.get_state(str(thread_id))
        interrupts = [*state.get("interrupts", []), *[i for task in state.get("tasks", []) for i in task.get("interrupts", [])]]
        handoff = any(i.get("value", {}).get("kind") == "research_needs_attention" for i in interrupts)
        last_runs = []
        if handoff:
            last_runs = await service.sdk.runs.list(str(thread_id), limit=1)
            if last_runs:
                _, usage = public_run_usage(service.audit_root, thread_id, last_runs[0]["run_id"])
                if ((usage is None and last_runs[0].get("metadata", {}).get("model_calls_requested") != 0)
                        or (usage and (usage["unknown_or_pending_requests"] or usage["partial_audit"]))):
                    raise HTTPException(409, "上次运行仍有未知请求或不完整用量记录，先核实结果；不会重发。")
        known_failure = False
        if not handoff and thread.get("status") == "error":
            last_runs = await service.sdk.runs.list(str(thread_id), limit=1)
            if last_runs:
                _, usage = public_run_usage(service.audit_root, thread_id, last_runs[0]["run_id"])
                known_failure = can_restart_remaining_node(thread, state, last_runs[0], usage)
        if (graph_for_thread(thread) != RESEARCH_GRAPH or thread.get("status") == "busy"
                or not (public_state(state)["can_continue_remaining"] or known_failure)
                or not (handoff or known_failure)):
            raise HTTPException(409, "仅未完成研究交接或用量已知的接续失败可继续；未知结果不重发，不跳过审查或重跑已交稿")
        await require_project_access(thread_id)
        invocation = {"input": None} if known_failure else {"command": {"resume": {"action": "continue_remaining"}}}
        previous = last_runs[0] if last_runs else None
        run_config = await run_configuration(service, thread, continuation_execution(thread, previous))
        chosen=await desk.verified(service,thread,((previous or {}).get('metadata') or {}).get('desk_selection'))
        desk_metadata=desk.bind(run_config,chosen)
        run = await service.sdk.runs.create(str(thread_id), RESEARCH_GRAPH, **invocation,
            config=run_config,
            stream_mode="custom", stream_subgraphs=True, stream_resumable=True, multitask_strategy="reject",
            metadata={"surface": SURFACE, "human_action": "continue_remaining",**desk_metadata, "execution": run_config["configurable"]["finsight_execution"],
                **({'continued_from_run_id': previous['run_id']} if previous else {})})
        return {"run_id": run["run_id"], "status": run["status"], "notice": "沿用上次运行的执行选择开启一次接续额度；旧记录无快照时沿用会话配置。原任务、候选与累计用量保留，不重发未知请求。"}

    def attachments():
        if service.attachment_store is None:
            raise HTTPException(503, "本部署尚未配置任务资料存储")
        return service.attachment_store

    @router.get("/research-sessions/{thread_id}/attachments")
    async def list_attachments(thread_id: UUID):
        await service.owned_thread(thread_id)
        return TaskAssetView(attachments().root, thread_id).list(thread_id)

    @router.post("/research-sessions/{thread_id}/attachments")
    async def upload(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        if graph_for_thread(thread) != RESEARCH_GRAPH or thread.get("status") == "busy":
            raise HTTPException(409, "请在新研究开始前或安全人工点上传，不修改运行中资料")
        from sec_agent.research_foundation.task_attachments import MAX_BYTES
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise HTTPException(413, "单文件上限20MiB")
        filename = unquote(request.headers.get("x-filename", ""))
        try:
            return await run_in_threadpool(attachments().add, thread_id, filename, bytes(body))
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            raise HTTPException(422, "文件解析失败，未启动模型。请检查文件是否加密、损坏或为不支持的格式。") from None

    @router.get("/research-sessions/{thread_id}/attachments/{document_id}")
    async def download_attachment(thread_id: UUID, document_id: str):
        await service.owned_thread(thread_id)
        from ...attachment_archive import read_attachment
        from sec_agent.research_foundation.asset_workspace import AssetConflict
        try:
            row = await run_in_threadpool(read_attachment,
                TaskAssetView(attachments().root, thread_id, validate=False),
                service.attachment_archives, thread_id, document_id)
        except (ProjectAssetUnavailable, AssetConflict) as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError:
            raise HTTPException(404, "本任务没有这份资料") from None
        return Response(row["body"], media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @router.get("/research-sessions/{thread_id}")
    async def snapshot(thread_id: UUID, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        thread = await service.owned_thread(thread_id)
        state = await service.sdk.threads.get_state(str(thread_id))
        runs = await service.all_runs(thread_id)
        projection = public_state(state)
        if not projection.get('research_as_of') and thread.get('metadata', {}).get('research_as_of'):
            projection['research_as_of'] = thread['metadata']['research_as_of']
        if archived(thread):
            projection.update(can_respond=False, can_accept=False, can_manual_complete=False,
                              can_continue_remaining=False,
                              archive_notice='旧版只读研究档案：报告、来源和原始运行记录保留。继续工作请新建研究；旧执行器不会重新调用模型。')
        if not runs and thread.get("metadata", {}).get("pending_question"):
            projection.update(question=thread["metadata"]["pending_question"], phase="draft", case_profile="general_research")
        public_runs, activity = [], []
        turns=desk.turns(state)
        checkpoint_events = list(projection['model_events'])
        for run in runs:
            events, usage = await run_in_threadpool(public_run_usage, service.audit_root, thread_id, run["run_id"])
            if run is runs[0] and thread.get("status") == "error" and run.get("status") == "error":
                events.extend(public_native_failures(state, run))
            projection["model_events"].extend(events)
            activity.extend(events)
            activity.extend(await run_in_threadpool(public_activity, service.audit_root, thread_id, run['run_id']))
            public_runs.append({**{k: run.get(k) for k in ("run_id", "status", "created_at")},
                "revision_target": run.get("metadata", {}).get("revision_target"),
                "desk_refs":run.get("metadata",{}).get("desk_refs",[]),
                "request_message_id":run.get("metadata",{}).get("request_message_id"),
                "request_turn":turns.get(run.get("metadata",{}).get("request_message_id"),run.get("metadata",{}).get("request_turn")),
                "continued_from_run_id":run.get("metadata",{}).get("continued_from_run_id"),
                "human_action": run.get("metadata", {}).get("human_action"),
                "request_message": run.get("metadata", {}).get("request_message"),
                "execution": run.get("metadata", {}).get("execution"),
                "answer_mode": run.get("metadata", {}).get("answer_mode"), "usage": usage})
            public_runs[-1]["cost_estimate"] = public_cost_estimate(events)
            from ...application.context_usage import request_context_usage
            public_runs[-1]["context_usage"] = request_context_usage(events)
            public_runs[-1]["model_calls_requested"] = run.get("metadata", {}).get("model_calls_requested")
            if run.get("status") not in {"pending", "running"} and run.get("created_at") and run.get("updated_at"):
                public_runs[-1]["elapsed_ms"] = max(0, round((datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
                    - datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))).total_seconds()*1000))
        usages = [r["usage"] for r in public_runs if r["usage"] is not None]
        cumulative = {key: sum(u.get(key, 0) for u in usages) for key in (
            "recorded_requests", "reported_requests", "not_attempted_requests", "unknown_or_pending_requests", "input_tokens", "output_tokens",
            "total_tokens", "cache_hit_tokens", "cache_miss_tokens", "unknown_cache_requests", "unknown_elapsed_requests", "elapsed_ms")}
        cumulative.update(native_runs=len(public_runs), known_cny=round(sum(r["cost_estimate"]["known_cny"] for r in public_runs), 6),
            unpriced_requests=sum(r["cost_estimate"]["unknown_or_pending_requests"] for r in public_runs),
            missing_audit_runs=sum(r["usage"] is None and r.get("model_calls_requested") != 0 for r in public_runs),
            partial_audit=any(u["partial_audit"] for u in usages),
            notice="本任务全部原生运行的已知用量；并行模型耗时为求和，不是墙钟时间。外部导入修订费用另见版本原因，缺失用量不计零。")
        if thread.get("status") == "error" and not archived(thread):
            projection["can_continue_remaining"] = can_restart_remaining_node(thread, state, runs[0] if runs else None,
                public_runs[0]["usage"] if public_runs else None)
        asset_view, asset_binding = None, None
        financial_data = thread.get('metadata', {}).get('project_financial_data')
        if service.attachment_store:
            asset_binding = TaskAssetUpdates(service.attachment_store.root).binding(thread_id)
            try:
                asset_view = TaskAssetView(service.attachment_store.root, thread_id)
                if asset_binding:
                    from sec_agent.research_foundation.project_financial_facts import task_financial_snapshot
                    chosen = task_financial_snapshot(service.attachment_store.root, asset_view.financial_scope)
                    financial_data = chosen[1] if chosen else None
            except (ValueError, OSError):
                pass  # Preserve public history; project_access_error disables new work.
        directory = await run_in_threadpool(question_directory.Directory, service, service_owner(), personal=True)
        navigation = question_directory.detail_fields(
            directory, thread, state, draft=bool(thread.get("metadata", {}).get("pending_question")) and not runs)
        merged = merge_activity(checkpoint_events, activity)
        await generation_view.details(service, thread_id, thread, runs, merged)
        desk.order(merged)
        return {"thread_id": str(thread_id), "status": thread["status"], "title": thread.get("metadata", {}).get("title"),
            "checkpoint_id": (state.get("checkpoint") or {}).get("checkpoint_id"),
            **projection, "execution": thread.get("metadata", {}).get("execution"), "studio_assistant_id": thread.get('metadata', {}).get('studio_assistant_id'), "can_abandon_question": bool(can_abandon_question(thread, state, runs[0] if runs else None)),
            "reasoning_effort": private_funding.effort(thread.get('metadata', {})),
            "sponsorship": public_scope(thread.get("metadata", {})),
            "exclude_research_history": thread.get('metadata', {}).get('exclude_research_history') is True,
            "desk_refs":(thread.get("metadata",{}).get("desk_selection") or {}).get("refs",[]),
            "personal_project_id":await project_work.current(service,service_owner(),thread_id),
            "business_task_id":(thread.get('metadata',{}).get('business_intake') or {}).get('task_id'),
            "is_draft": bool(thread.get("metadata", {}).get("pending_question")) and not runs,
            "project_materials_ready": thread.get('metadata', {}).get('project_materials_status') in (None, 'ready'),
            "project_financial_data": financial_data,
            "asset_context": asset_binding['body']['context'] if asset_binding else thread.get('metadata', {}).get('asset_context'),
            "asset_input_revision": asset_binding['revision'] if asset_binding else 0,
            "can_upload": service.attachment_store is not None and graph_for_thread(thread) == RESEARCH_GRAPH and thread.get("status") != "busy",
            "research_guidance": deepcopy(thread.get("metadata", {}).get("research_guidance", [])),
            "project_access_error": await run_in_threadpool(project_access_error, thread_id),
            "attachments": asset_view.list(thread_id) if asset_view else [],
            "activity_events": merged,
            "runs": public_runs, "cumulative_usage": cumulative, **navigation}

    @router.post("/research-sessions/{thread_id}/abandon-question")
    async def abandon_question(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        state = await service.sdk.threads.get_state(str(thread_id))
        last_runs = await service.sdk.runs.list(str(thread_id), limit=1)
        if not can_abandon_question(thread, state, last_runs[0] if last_runs else None):
            raise HTTPException(409, "仅已停止或失败且未交稿的追问可返回原报告；不跳过报告复核或重试运行")
        stopped = bool(last_runs and last_runs[0].get("status") == "interrupted")
        # Official checkpoint update changes only public request disposition.
        # as_node does NOT execute finish or any model; its only successor is
        # human_review. The failed run/checkpoint and report remain untouched.
        checkpoint = await service.sdk.threads.update_state(str(thread_id),
            abandoned_question_update(state["values"], "已停止这次追问并返回报告审阅。" if stopped else "已放弃这次失败的追问并返回报告审阅。"), as_node="finish")
        run = await service.sdk.runs.create(str(thread_id), graph_for_thread(thread), input=None, checkpoint=checkpoint["checkpoint"],
            config=await run_configuration(service, thread),
            stream_mode="custom", stream_subgraphs=True, stream_resumable=True, multitask_strategy="reject",
            metadata={"surface": SURFACE, "human_action": "return_stopped_question" if stopped else "abandon_failed_question", "model_calls_requested": 0})
        return {"run_id": run["run_id"], "status": run["status"], "model_retry_requested": False}

    @router.post("/research-sessions/{thread_id}/actions")
    async def action(thread_id: UUID, body: DeskAction, request: Request):
        browser_write(request)
        if body.target:
            await service.owned_thread(thread_id)
            for previous in await service.all_runs(thread_id):
                meta = previous.get("metadata", {})
                if meta.get("revision_target", {}).get("request_id") == str(body.target.request_id):
                    if "request_execution" not in meta and meta.get("execution") is not None and body.execution is None:
                        raise HTTPException(409, "旧请求未记录配置是否省略，无法确认重复提交；请查看原运行，未创建新运行")
                    requested_execution = meta.get("request_execution", meta.get("execution"))
                    if requested_execution is not None:
                        requested_execution = ExecutionOptions.model_validate(requested_execution).model_dump()
                    if (meta["revision_target"] != body.target.model_dump(mode="json")
                            or meta.get("desk_refs",[]) != desk.refs(body.desk_refs)
                            or meta.get("revision_feedback_digest") != report_digest(body.message)
                            or requested_execution != (body.execution.model_dump() if body.execution else None)):
                        raise HTTPException(409, "相同请求标识不能提交不同修订内容")
                    return {"run_id": previous["run_id"], "status": previous["status"], "existing_request": True}
        state = await service.state(thread_id)
        if body.target:
            try:
                validate_revision_target(state.get("values", {}), body.target)
                baseline = await service.report_state(thread_id, body.target.base_checkpoint)
                validate_revision_target(baseline.get("values", {}), body.target)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        if not review_interrupts(state):
            raise HTTPException(409, "当前不在人工审阅点；运行中请先等待或停止，不会自动重发模型调用")
        if body.action == "accept" and not public_state(state)["can_accept"]:
            raise HTTPException(409, "仍有重大问题，不能标记人工审阅通过")
        if body.action not in {"accept", "manual_complete"} and not body.message.strip():
            raise HTTPException(422, "请填写问题或修订意见")
        thread = await service.owned_thread(thread_id)
        if body.action == 'manual_complete':
            if thread.get('status') in {'error', 'busy'}:
                raise HTTPException(409, '请先处理当前运行，失败或运行中不能标记完成')
            from sec_agent.agent_runtime.research_session import current_task_artifacts
            try:
                artifacts = current_task_artifacts(state['values']) if graph_for_thread(thread) == RESEARCH_GRAPH else service.artifacts
                apply_manual_review(state['values'], body.manual_review, artifacts)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if body.execution:
            if graph_for_thread(thread) != RESEARCH_GRAPH:
                raise HTTPException(422, "旧报告审阅入口不支持切换研究模式")
            try:
                body.execution.validate_catalog((service.research_profile or {}).get("branch_topics", []))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if body.action not in {'accept', 'manual_complete'}:
            await require_project_access(thread_id)
        if body.desk_refs and (body.action not in ('ask','revise') or graph_for_thread(thread)!=RESEARCH_GRAPH):
            raise HTTPException(409,'仅普通研究追问和修订支持工作台选择。')
        chosen=await desk.selection(service,service_owner(),None,thread.get('metadata',{}),body.desk_refs,thread_id)
        action_config = await run_configuration(service, thread, body.execution.model_dump() if body.execution else None)
        if body.action == 'manual_complete':
            from ...authentication import current_owner
            action_config.setdefault('configurable', {})['manual_review_owner'] = current_owner(request)
        desk_metadata=desk.bind(action_config,chosen,clear=True)
        if body.action in ('ask','revise'):
            message_id=str(uuid4())
            action_config['configurable']['finsight_request_message_id']=message_id
            desk_metadata['request_message_id']=message_id
        run = await service.sdk.runs.create(str(thread_id), graph_for_thread(thread), command={"resume": body.model_dump(mode="json", exclude_none=True,exclude={"desk_refs"})},
            config=action_config,
            stream_mode="custom", stream_subgraphs=True, stream_resumable=True, multitask_strategy="reject",
            metadata={"surface": SURFACE, "human_action": body.action, **desk_metadata, "answer_mode": body.answer_mode, "request_message": body.message,
                **({'model_calls_requested': 0} if body.action == 'manual_complete' else {}),
                "execution": action_config["configurable"]["finsight_execution"],
                "request_execution": body.execution.model_dump() if body.execution else None,
                **({"revision_target": body.target.model_dump(mode="json"), "revision_feedback_digest": report_digest(body.message)} if body.target else {})})
        return {"run_id": run["run_id"], "status": run["status"]}

    @router.post('/research-sessions/{thread_id}/remember')
    async def remember(thread_id: UUID, request: Request):
        browser_write(request)
        await service.owned_thread(thread_id)
        from ...authentication import current_owner
        from sec_agent.agent_runtime.research_memory import remember_research
        try:
            return await remember_research(service.sdk,str(thread_id),current_owner(request))
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

    @router.get('/research-sessions/{thread_id}/manual-review')
    async def manual_review_draft(thread_id: UUID):
        thread = await service.owned_thread(thread_id)
        state = await service.state(thread_id)
        values = state.get('values', {})
        if not public_state(state)['can_manual_complete'] or thread.get('status') in {'error', 'busy'}:
            raise HTTPException(409, '当前没有可人工修订的报告，请先完成运行或处理数据问题')
        from sec_agent.agent_runtime.research_session import current_task_artifacts
        artifacts = current_task_artifacts(values) if graph_for_thread(thread) == RESEARCH_GRAPH else service.artifacts
        previous = {p['paper_id']: p['after'] for h in values.get('human_edits', []) for p in h['papers']}
        from sec_agent.agent_runtime.manual_review import paper_owner_role
        return {'base_version': values['report_version'], 'report_markdown': values['report']['narrative_markdown'],
            'charts': [{'chart_index': i, 'title': c.get('title', '图表'), 'interpretation': c.get('interpretation', '')}
                for i, c in enumerate(values['report'].get('charts', []))],
            'papers': [{**p, 'branch_id': paper_owner_role(values, p), 'body': previous.get(p['paper_id'], artifacts.read_paper(p['paper_id'])['narrative_markdown'])}
                for p in artifacts.catalog()['papers']], 'review': values.get('report_review')}

    @router.post("/research-sessions/{thread_id}/runs/{run_id}/cancel")
    async def cancel(thread_id: UUID, run_id: UUID, request: Request):
        browser_write(request)
        await service.owned_thread(thread_id)
        try:
            await service.sdk.runs.cancel(str(thread_id), str(run_id), action="interrupt", wait=True)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (404, 409):
                raise
            # The native API also returns 404 when a known run has already ended.
            # Resolve the exact run; never infer completion from a failed cancel.
            try:
                run = await service.sdk.runs.get(str(thread_id), str(run_id))
            except httpx.HTTPStatusError as lookup:
                if lookup.response.status_code == 404:
                    raise HTTPException(404, "此研究下不存在该运行") from lookup
                raise
            if run.get('status') in {'success', 'error', 'interrupted', 'timeout'}:
                return {'cancel_requested': False, 'run_status': run['status'],
                    'notice': '该运行已结束，保留实际结果与用量；无需再次停止。'}
            raise HTTPException(409, "停止结果尚未确认，请刷新该运行核对；不会自动重发") from exc
        return {"cancel_requested": True, "notice": "保留已完成内容；未知供应商用量不记零。不会自动重发。"}

    @router.get("/research-sessions/{thread_id}/source")
    async def source(thread_id: UUID, source_id: str, offset: int = 0, checkpoint_id: UUID | None = None):
        await authorize(service, await service.owned_thread(thread_id))
        state = await service.report_state(thread_id, checkpoint_id) if checkpoint_id else await service.state(thread_id)
        values = state.get("values", {})
        citations = [values.get("report", {}).get("citations", {})]
        citations += [values.get("synthesis", {}).get("citations", {}), values.get("research_synthesis", {}).get("citations", {})]
        citations += [m.get("citations", {}) for m in values.get("conversation", [])]
        available = {s["source_id"] for group in citations for c in group.values() for s in c["sources"]}
        from sec_agent.research_foundation.report_charts import chart_source_records
        chart_sources = {**chart_source_records(values.get("synthesis", {})),
                         **chart_source_records(values.get("report", {}))}
        if source_id not in available and source_id in chart_sources:
            if offset < 0:
                raise HTTPException(422, "来源阅读范围不合法")
            source = chart_sources[source_id]
            text = source["text"]
            return {**source, "text": text[offset:offset + 16000],
                    "next_offset": offset + 16000 if offset + 16000 < len(text) else None}
        if source_id not in available:
            raise HTTPException(404, "来源未与本会话已提交内容绑定")
        if not re.fullmatch(r"P\d{2}:S\d+", source_id):
            source = next(s for group in citations for c in group.values() for s in c["sources"] if s["source_id"] == source_id)
            if offset < 0:
                raise HTTPException(422, "来源阅读范围不合法")
            if "text" not in source:
                return deepcopy(source)
            text = source.get("text", "")
            return {**deepcopy(source), "text": text[offset:offset + 16000],
                "next_offset": offset + 16000 if offset + 16000 < len(text) else None}
        try:
            if "case_papers" in values:
                from sec_agent.agent_runtime.research_session import current_task_artifacts
                artifacts = current_task_artifacts(values)
            else:
                artifacts = service.artifacts
            return artifacts.with_revisions(values.get("revisions", {})).read_source(source_id, offset, 16000)
        except ValueError:
            raise HTTPException(422, "来源或阅读范围不合法") from None

    @router.get("/research-sessions/{thread_id}/report/export/{format}")
    async def export(thread_id: UUID, format: Literal["md", "html", "pdf", "docx", "pptx"], request: Request, checkpoint_id: UUID | None = None):
        state = await service.report_state(thread_id, checkpoint_id) if checkpoint_id else await service.state(thread_id)
        report = state.get("values", {}).get("report")
        if not report:
            raise HTTPException(409, "报告尚未生成，不能导出空结果")
        from apps.workbench.backend.application.report_delivery import export_report
        values = state.get('values', {})
        review_label = (f"人工修改 {len(values.get('human_edits', []))} 次后确认完成；原模型审查与修改记录保留。"
            if values.get('phase') == 'human_completed' else "报告导出快照，请以工作台中当前的人工审阅状态为准")
        data, mime = await run_in_threadpool(export_report, report, format,
            review_status=review_label, public_base_url=str(request.base_url))
        version = state.get("values", {}).get("report_version", "snapshot")
        return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="finsight-research-v{version}.{format}"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @router.get("/research-sessions/{thread_id}/report/charts/{index}.png")
    async def report_chart(thread_id: UUID, index: int, checkpoint_id: UUID | None = None):
        state = await service.report_state(thread_id, checkpoint_id) if checkpoint_id else await service.state(thread_id)
        charts = state.get("values", {}).get("report", {}).get("charts", [])
        if index < 0 or index >= len(charts):
            raise HTTPException(404, "报告中没有这个图表")
        from apps.workbench.backend.application.report_delivery import chart_png
        return Response(await run_in_threadpool(chart_png, charts[index]), media_type="image/png", headers={"Cache-Control": "no-store"})

    # This narrow path matches the official JS SDK's joinStream API. All other
    # generic native endpoints remain unexposed by this BFF.
    @router.get("/agent/threads/{thread_id}/runs/{run_id}/stream")
    async def stream(thread_id: UUID, run_id: UUID, request: Request):
        thread = await service.owned_thread(thread_id)
        # These runs are created with stream_resumable=True. Replay retained
        # events on initial attach/refresh; never restart the model run.
        last_id = request.headers.get("last-event-id") or "0-0"
        if last_id and not re.fullmatch(r"[0-9]+-[0-9]+", last_id):
            raise HTTPException(422, "无效的事件续读位置")
        async def events():
            async for part in service.sdk.runs.join_stream(str(thread_id), str(run_id), last_event_id=last_id):
                if part.event.split("|", 1)[0] != "custom":
                    continue
                data = public_event(part.data)
                if data is None:
                    continue
                await generation_view.live(service, thread_id, run_id, data,
                                           owner=(thread or {}).get("metadata", {}).get("owner_id"))
                prefix = f"id: {part.id}\n" if part.id and re.fullmatch(r"[0-9]+-[0-9]+", part.id) else ""
                yield prefix + "event: custom\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"
        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    router.include_router(build_studio_router(service, browser_write))
    from .working_notes import WorkingNoteRevision, revise_working_note
    @router.post('/research-sessions/{thread_id}/working-notes/revise')
    async def revise_note(thread_id: UUID, body: WorkingNoteRevision, request: Request):
        browser_write(request)
        thread = await service.owned_thread(thread_id)
        if thread.get('metadata', {}).get('sponsorship'):
            raise HTTPException(409, '独立修订会另开个人付费对话。请在原会话内说明修改意见，沿用当前资助。')
        if thread.get('status') == 'busy':
            raise HTTPException(409,'当前运行尚未完成，请等待或停止后再修订底稿')
        from ...authentication import current_owner
        return await revise_working_note(service,thread_id,current_owner(request),body,
            personal_provider_key=bool(thread.get('metadata',{}).get('personal_provider_key')))
    @router.get("/research-sessions/{thread_id}/working-notes")
    async def notes(thread_id: UUID, request: Request, query: str = "", note_id: str | None = None,
                    version: int | None = None, offset: int = 0, download: bool = False):
        await service.owned_thread(thread_id)
        from ...authentication import current_owner
        from .working_notes import working_notes_view
        return await working_notes_view(thread_id, current_owner(request), query=query, note_id=note_id,
                                        version=version, offset=offset, download=download,
                                        checkpoint=await service.sdk.threads.get_state(str(thread_id)))

    # Source-only deployments and their contract tests intentionally omit the
    # native thread SDK.  Keep that read-only surface independent from the
    # direct-editing endpoints, which require the SDK for owner and busy checks.
    if hasattr(service, "sdk"):
        from .working_notes import install_edit_routes

        async def authorize_edit(thread_id,request):
            return await service.owned_thread(thread_id)

        install_edit_routes(router,'/research-sessions',authorize_edit,service.sdk)
    if getattr(service, 'intake_enabled', False):
        from ...research_intake import install_intake_routes
        install_intake_routes(router, service, create, start_draft)
        from ...organization_native_drafts import install_organization_native_routes
        install_organization_native_routes(router, service)
        from ...organization_research_reads import install_organization_read_routes
        install_organization_read_routes(router, service, browser_write)
        from ...organization_research_commands import install_organization_command_routes
        install_organization_command_routes(router, service, browser_write)
    return router
