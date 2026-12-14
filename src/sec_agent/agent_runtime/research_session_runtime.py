"""Agent Server resources for the current research-session product.

Uses the approved data bridge and task-bound role graphs. No qualification
runner, archived answer bundle, new provider transport, queue or checkpoint DB.
The browser selects a case/question, never file paths, budgets or credentials.
"""
from __future__ import annotations

from contextlib import asynccontextmanager, nullcontext
from functools import wraps
import asyncio
from threading import Event
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import UUID


from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import StructuredTool, tool, ToolException
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.prebuilt import ToolRuntime
from langgraph.config import get_stream_writer
from langgraph_sdk.runtime import ServerRuntime
from mcp import Client
from pydantic import BaseModel, Field

from .deepseek_structured_agents import (
    DeepSeekModelProfile, DeepSeekStructuredAgentAdapter, TokenBudgetBasis, load_deepseek_structured_agent_config,
)
from .agent_server_data_composition import open_approved_data_composition
from .report_synthesis_agent import build_case_output_agent
from .case_review_agent import CaseModelAudit, build_case_review_graph, build_case_reviewer, case_chat_model, case_mcp_tools
from .lead_research_graph import build_lead_research_graph
from .report_session import session_audit_sinks
from .specialist_composition import open_specialist_receipted_composition
from .research_session import build_research_session_graph, current_task_artifacts
from .research_convergence import build_research_convergence_graph
from .studio_configuration import configuration_from_native
from .execution_options import ExecutionOptions, execution_from_config


def cancellable_model_turn(turn, cancelled):
    """Retain an in-flight receipt but stop cancelled synchronous workers."""
    @wraps(turn)
    def invoke(request):
        if cancelled.is_set():
            raise RuntimeError('research_cancelled_before_model_call')
        response = turn(request)
        if cancelled.is_set():
            raise RuntimeError('research_cancelled_after_model_call')
        return response
    return invoke


def block_unknown_model_inputs(turn, blocked_digests):
    """An operator continuation cannot resend an unresolved semantic input."""
    from .deepseek_structured_agents import _project_request, canonical_sha256
    @wraps(turn)
    def invoke(request):
        semantic = _project_request('specialist', request, specialist_mode='agentic_turn')
        if canonical_sha256(semantic) in blocked_digests:
            raise RuntimeError('unresolved_model_input_resend_blocked')
        return turn(request)
    return invoke


class ResearchProgress(BaseModel):
    message: str = Field(min_length=1, max_length=1200, description="面向研究者的简短进展：正在核对什么、已观察到什么、接下来做什么。不是私有思维链，不粘贴原文或凭据。")


def load_research_runtime_profile(root):
    root = Path(root)
    profile = json.loads((root / "configs/research/runtime/research_session.json").read_text(encoding="utf-8"))
    required = {"lead", "specialist", "counter", "verifier", "repair", "synthesis", "research_verifier", "writer", "report_verifier", "quick_writer"}
    if set(profile["nodes"]) != required:
        raise ValueError("research_session_node_configuration_incomplete")
    authoring = profile.get('authoring')
    if authoring is not None and (set(authoring) != {'version', 'enabled', 'context_version'}
            or type(authoring['enabled']) is not bool or authoring['version'] != 1
            or authoring['context_version'] != 'authoring_context.v1'):
        raise ValueError('research_session_authoring_configuration_invalid')
    editing = profile.get("context_editing")
    if editing is not None and (not {"trigger_tokens", "keep"}.issubset(editing)
            or set(editing) - {"trigger_tokens", "keep", "policy", "checkpoint_trigger_tokens", "checkpoint_reserve_tokens"}
            or editing.get("policy", "legacy_window") not in {"legacy_window", "task_boundary"}
            or type(editing["trigger_tokens"]) is not int or editing["trigger_tokens"] < 1
            or type(editing["keep"]) is not int or not 1 <= editing["keep"] <= 64):
        raise ValueError("research_session_context_editing_configuration_invalid")
    if editing and any(type(editing[k]) is not int or editing[k] < 1
            for k in ("checkpoint_trigger_tokens", "checkpoint_reserve_tokens") if k in editing):
        raise ValueError("research_session_context_checkpoint_configuration_invalid")
    if editing and "checkpoint_trigger_tokens" in editing and editing.get("policy") != "task_boundary":
        raise ValueError("research_session_context_checkpoint_requires_task_boundary")
    summary = profile.get("context_summarization")
    if summary:
        if (set(summary) != {"enabled", "trigger_tokens", "keep_tokens", "max_summaries", "profile", "budget"}
                or type(summary["enabled"]) is not bool
                or any(type(summary[k]) is not int for k in ("trigger_tokens", "keep_tokens", "max_summaries"))
                or not 0 < summary["keep_tokens"] < summary["trigger_tokens"]
                or not 1 <= summary["max_summaries"] <= 2):
            raise ValueError("research_session_summary_configuration_invalid")
        summary_model = DeepSeekModelProfile.model_validate_json(json.dumps(summary["profile"]))
        summary_basis = TokenBudgetBasis.model_validate_json(json.dumps(summary["budget"]))
        if summary_basis.reasoning_profile != "agentic_message_history_thinking_" + summary_model.thinking:
            raise ValueError("research_session_summary_reasoning_budget_mismatch")
    for role, node in profile["nodes"].items():
        model = DeepSeekModelProfile.model_validate_json(json.dumps(node["profile"]))
        budget = TokenBudgetBasis.model_validate_json(json.dumps(node["budget"]))
        if budget.reasoning_profile != "agentic_message_history_thinking_" + model.thinking:
            raise ValueError("research_session_node_reasoning_budget_mismatch:" + role)
        if not 1 <= node["limits"]["model_calls"] <= 48 or not 1 <= node["limits"]["tool_calls"] <= 96:
            raise ValueError("research_session_node_capacity_invalid")
    case = json.loads((root / "configs/research/cases/growth_quality.json").read_text(encoding="utf-8"))
    if not case["fresh_research"] or case["reuse_prior_workpapers"]:
        raise ValueError("fresh_research_profile_cannot_reuse_archived_answers")
    return profile, case


def create_research_phase_runnables(*, execution=None, operations=False, **kwargs):
    """Bind the actual run options before constructing any phase/provider.

    Direct diagnostic callers and the server use the same configuration path.
    Explicit factory options must agree with native run options; never silently
    freeze defaults before RunnableConfig is available.
    """
    phases_by_options = {}
    def phase(name):
        async def invoke(state, config: RunnableConfig):
            supplied = config.get('configurable', {}).get('finsight_execution')
            selected = execution_from_config(config) if supplied is not None else execution or ExecutionOptions()
            if name != 'operate':
                selected.require_report_workflow()
            if execution is not None and selected != execution:
                raise ValueError('research_execution_configuration_mismatch')
            key = selected.model_dump_json()
            if phases_by_options and key not in phases_by_options:
                raise ValueError('research_execution_configuration_changed_within_run')
            if key not in phases_by_options:
                phases_by_options[key] = _create_bound_research_phases(execution=selected, **kwargs)
            return await phases_by_options[key][name].ainvoke(state, config)
        return RunnableLambda(invoke)
    names = ('operate',) if operations else (
        'research', 'review', 'triage_review', 'converge', 'revise_research', 'writer', 'verifier', 'quick_writer')
    return {'hierarchical': True, **{name: phase(name) for name in names}}


def create_on_demand_research_agent(*, model, grants, execution, phase_arguments, artifact_reader=current_task_artifacts, **agent_arguments):
    """One admitted parent, with the same maintained phase executors.

    Product admission must select this contract before dispatch; this does not
    reinterpret orientation/begin_research or migrate a live historical thread.
    """
    from .on_demand_research import build_on_demand_research_agent
    phases = create_research_phase_runnables(execution=execution, operations=True, artifact_reader=artifact_reader, **phase_arguments)
    return build_on_demand_research_agent(model=model, grants=grants,
        artifacts=artifact_reader, operation_runner=phases['operate'],
        delivery_intent=execution.delivery_intent, required_report_review=execution.require_report_review, **agent_arguments)


def _create_bound_research_phases(*, root, settings, profile, case, run_id, thread_id, api_key,
                                    environment=None, public_sink, private_sink, read_guidance=None, studio=None, execution=None,
                                    blocked_model_inputs=(), plan_invocation_id=None, budget_scope=None, author_audit_paths=(), feedback_owner=None,
                                    contract_version='research_session.v2', organization_data_factory=None, run_access_check=None, personal_api_key=False,
                                    artifact_reader=current_task_artifacts, personal_sdk=None, exclude_history=False, reasoning_effort=None):
    if studio:
        profile = studio.apply_profile(profile)
        case = studio.apply_case(case)
    if execution is None:
        raise ValueError('research_execution_configuration_required')
    execution.validate_catalog(case["branch_topics"])
    profile = execution.apply_profile(profile)
    from . import model_choices
    sponsored = getattr(budget_scope, 'sponsorship', None)
    gpt = execution.model in model_choices.RATES
    if gpt and (not sponsored or sponsored.get('model') != execution.model or execution.mode != 'normal'):
        raise ValueError('responses_project_grant_required')
    effort = (sponsored or {}).get('reasoning_effort', reasoning_effort)
    for node in profile['nodes'].values():
        model_choices.configure_node(node, effort)
    summary = profile.get('context_summarization')
    if summary and summary.get('enabled'):
        model_choices.configure_node(summary, effort, model=execution.model if sponsored else None)
    organization = organization_data_factory
    if organization is not None:
        from .organization_data_composition import OrganizationDataFactory
        if not isinstance(organization, OrganizationDataFactory):
            raise ValueError('organization_phase_factory_required')
        if (contract_version != 'research_session.v2'
                or organization.grant['execution_id'] != thread_id
                or [(b.branch_id, b.objective) for b in organization.foundation.question_branches]
                   != [(b['branch_id'], b['objective']) for b in case['branch_topics']]):
            raise ValueError('organization_phase_scope_mismatch')
        organization.reader._after(organization.grant)
    data_factory = organization or open_approved_data_composition
    if personal_api_key and not sponsored:
        from functools import partial
        data_factory = partial(open_approved_data_composition, vision_api_key=api_key)
    specialist_data = {'data_composition_factory': data_factory} if organization or personal_api_key else {}
    live_web = organization is None and not sponsored
    environment = {**(os.environ if environment is None else environment), "FINSIGHT_TASK_THREAD_ID": thread_id,
        "FINSIGHT_TASK_RUN_ID": run_id, "FINSIGHT_TASK_AUDIT_ROOT": settings["audit_root"]}
    from .current_research_contract import CONTRACT_ENV, CONTRACT_VERSION
    environment.pop(CONTRACT_ENV, None)
    if contract_version == CONTRACT_VERSION:
        environment[CONTRACT_ENV] = CONTRACT_VERSION
        environment.setdefault('FINSIGHT_RESEARCH_AS_OF', datetime.now(timezone.utc).isoformat())
    elif contract_version != 'legacy':
        raise ValueError('unknown_research_contract_version')
    if organization is not None:
        environment.pop('FINSIGHT_RESEARCH_LIBRARY_PATH', None)
        environment['FINSIGHT_RESEARCH_AS_OF'] = organization.research_as_of
    if organization is None and settings.get('research_library'):
        from sec_agent.research_foundation.research_library import open_library
        library_path=Path(settings['research_library']).resolve(strict=True)
        open_library(library_path)
        environment['FINSIGHT_RESEARCH_LIBRARY_PATH']=str(library_path)
        environment['FINSIGHT_RESEARCH_DATE_TIMEZONE']=settings.get('research_date_timezone','UTC')
        if settings.get('research_library_hybrid'):
            environment['FINSIGHT_LIBRARY_HYBRID']='1'
            environment['FINSIGHT_LIBRARY_RAG_CACHE_PATH']=str(Path(settings['research_library_rag_cache']).resolve(strict=True))
    # The same host-approved, mounted fact snapshot serves both entry points.
    # Frozen Dell source inventories and historical result bindings stay intact.
    if organization is None and settings.get('conversation_fact_mart'):
        environment['FINSIGHT_RESEARCH_FACT_MART_PATH'] = str(Path(settings['conversation_fact_mart']).resolve(strict=True))
    personal_data = None
    if organization is None and contract_version == CONTRACT_VERSION and environment.get('FINSIGHT_RESEARCH_LIBRARY_PATH') and feedback_owner:
        from .personal_data_composition import PersonalDataFactory
        personal_data = PersonalDataFactory(environment=environment, owner_id=feedback_owner,
            profile=case, vision_api_key=api_key if personal_api_key and not sponsored else None, native=personal_sdk,
            sponsorship=getattr(budget_scope, 'sponsorship', None), audit=public_sink,
            exclude_history=exclude_history, disclosure_settings=settings)
        # A verified personal grant can read public originals without a paid search key.
        # The separate organization execution path retains its own source policy.
        live_web = True
        data_factory = personal_data
        specialist_data = {'data_composition_factory': data_factory}
    base = load_deepseek_structured_agent_config(Path(root) / profile["model_config"])
    invocation = "invocation:research-session:" + run_id
    research_id = "research-session:" + thread_id
    cancelled = Event()
    def scoped_model_turn(turn):
        @wraps(turn)
        def invoke(request):
            if source_access_check:
                source_access_check()
            response = turn(request)
            if source_access_check:
                source_access_check()
            return response
        return invoke

    def emit(event):
        event = {"recorded_at": datetime.now(timezone.utc).isoformat(), **event}
        # Redis stream retention is not a durable task history. Reuse the
        # existing public audit sink; never expose child message histories.
        if event.get("kind") in {"task", "stage"}:
            public_sink(event)
        get_stream_writer()(event)
    from .reader_activity import specialist_recorder
    reader_observation = (specialist_recorder(settings["audit_root"], thread_id, run_id, emit)
                          if settings.get("audit_root") and personal_sdk is not None and organization_data_factory is None
                          else None)

    def visible_turn(turn, actor, task_id=None):
        if blocked_model_inputs:
            turn = block_unknown_model_inputs(turn, blocked_model_inputs)
        turn = cancellable_model_turn(scoped_model_turn(turn), cancelled)
        @wraps(turn)
        def invoke(request):
            progress = (request.get("task_context") or {}).get("runtime_progress", {})
            if progress.get("status") == "warn":
                emit({"kind": "stage", "actor": actor, "event": "progress", "task_id": task_id,
                    "status": "no_new_observations", "objective": "连续读取未增加新的观察，runtime已提示专家核对已读结果、调整检索或研究步骤；持续卡住将交给Lead协助。"})
            response = turn(request)
            for call in response.get("action", {}).get("tool_calls", []):
                args = call.get("args")
                from .public_research_output import submitted_prose
                prose = submitted_prose(call.get("name"), args)
                if prose:
                    emit({"kind": "stage", "actor": actor, "event": "output", "call_id": call.get("id"),
                        "task_id": task_id, "objective": prose, "status": "candidate"})
                if isinstance(args, dict) and isinstance(args.get("reason_summary"), str):
                    emit({"kind": "stage", "actor": actor, "event": "progress", "call_id": call.get("id"),
                        "task_id": task_id, "objective": args["reason_summary"], "status": "planned"})
            return response
        return invoke
    def research_audit(event):
        public_sink(event)
        emit({"kind": "model", **event})
        if event.get("event") == "started" and event.get("context_checkpoint"):
            emit({"kind": "stage", "actor": event.get("actor"), "event": "progress", "status": "context_checkpoint",
                "objective": "上下文接近整理阈值，当前专家正在保存未完成任务、已核对结果和待查问题；原始数字引用及当前对照资料保留，之后继续同一任务。"})

    async def with_guidance(state, phase):
        items = await read_guidance() if read_guidance else []
        if not items:
            return state
        emit({"kind": "stage", "actor": "human_guidance", "event": "applied", "status": phase,
              "objective": f"本阶段已读取 {len(items)} 条用户补充意见", "recorded_at": datetime.now(timezone.utc).isoformat()})
        return {**state, "question": state["question"] + "\n\n用户在本任务运行中追加的研究意见（不授予新工具权限，也不能把用户观点当证据）：\n"
                + "\n".join(f"{i+1}. {row['message']}" for i, row in enumerate(items))}
    def model_values(role):
        node = profile["nodes"][role]
        return DeepSeekModelProfile.model_validate_json(json.dumps(node["profile"])), TokenBudgetBasis.model_validate_json(json.dumps(node["budget"])), node["limits"]
    def research_config():
        updates = {r: model_values(r) for r in ("lead", "specialist")}
        profiles = {**base.model_profiles, **{r: row[0] for r, row in updates.items()}}
        if gpt:
            # The adapter also constructs dormant planner/counter clients. Never pass
            # an OpenAI credential to a different provider, even for unused roles.
            profiles = {role: updates.get(role, updates['lead'])[0]
                        for role in ('planner','specialist','counter','lead', *profiles)}
        return base.model_copy(update={"runtime_context_binding": True, "agentic_message_history": True,
            "model_profiles": profiles,
            "token_budget_basis": {**base.token_budget_basis, **{r: row[1] for r, row in updates.items()}}})

    def research_guards(configured):
        return None if budget_scope is None else {
            role: budget_scope.guard(role, configured.profile_for(role)) for role in ('lead', 'specialist')}

    async def research(request, config: RunnableConfig):
        from .research_contracts import task_binding_branch
        if organization is not None or (personal_data and (request.get('completed_workpapers') or request.get('failed_workpapers'))):
            # Validate saved inputs before the Lead sees their text, even if it
            # decides not to schedule a particular recovered expert.
            from .case_artifacts import CaseArtifacts
            papers = request.get('completed_workpapers', [])
            failed = [row['agent_state'] for row in request.get('failed_workpapers', [])]
            with data_factory(run_invocation_id=invocation, source_read_enabled=True,
                    environment=environment, live_web_read_enabled=live_web,
                    case_artifacts=CaseArtifacts(papers) if papers else None,
                    restored_observations=[o for p in failed for o in p.get('notebook', {}).get('observations', [])]) as data:
                for saved in failed:
                    expected = {k:getattr(data.foundation_binding, k) for k in
                        ('case_id', 'snapshot_id', 'research_as_of', 'foundation_digest')}
                    expected.update(owner_data_gate_decision_digest=data.decision_digest,
                        inventory_snapshot_digest=data.inventory_snapshot_digest,
                        source_route_catalog_digest=data.source_route_catalog_digest)
                    recorded = {**saved.get('notebook', {}), **saved.get('task', {})}
                    if any(recorded.get(k) != v for k,v in expected.items()):
                        raise ValueError('organization_recovery_scope_mismatch' if organization else 'personal_recovery_scope_mismatch')
        original_question = request.get("question")
        request = await with_guidance(request, "research")
        intake_sources = specialist_data
        seeds = {paper["task"]["task_id"]: paper for paper in request.get("completed_workpapers", [])}
        recoveries = {row["task_id"]: row["agent_state"] for row in request.get("failed_workpapers", [])
                      if row["task_id"] not in seeds}
        # Saved progress does not revoke the original research authority.
        # Only an explicit user run option can freeze an existing plan.
        unfinished_only = execution.continuation_scope == "original_plan" and bool(
            seeds or request.get("unfinished_tasks"))
        if organization is None and environment.get("FINSIGHT_TASK_ATTACHMENTS_ROOT"):
            from sec_agent.research_foundation.task_attachments import task_material_catalog
            from sec_agent.research_foundation.task_asset_updates import task_asset_view
            view = task_asset_view(environment)
            uploads = view.list(thread_id)
            from sec_agent.research_foundation.project_financial_facts import task_financial_snapshot
            selected = task_financial_snapshot(environment['FINSIGHT_TASK_ATTACHMENTS_ROOT'], view.financial_scope)
            if (personal_data and not exclude_history and execution.mode == 'normal' and request.get('research_stage') != 'orientation'
                    and not uploads and selected is None and original_question == request.get('question')):
                from functools import partial as bind_inputs
                intake_sources = {'data_composition_factory': bind_inputs(
                    personal_data, discovery_question=original_question)}
            if selected is not None:
                request = {**request, 'question': request['question'] + '\n\n本任务已绑定项目SEC财务数据版本（独立快照）：'
                    + json.dumps(selected[1], ensure_ascii=False)
                    + '\n通过 query_company_financial_facts 查询已映射指标；缺失申报身份、映射或期间不等于公司未披露。原始资料和研究结论仍须核对。'}
            if uploads:
                request = {**request, "question": request["question"] + "\n\n用户为本任务上传了以下材料（不是预设答案，需核对出处/时间）。"
                    + json.dumps(task_material_catalog(uploads), ensure_ascii=False) + "\n通过 read_source_document 的 source_space=uploads 按需目录、检索、原文读取及完整出处；图片/PDF页面可用 operation=inspect_image。"}
        configured = research_config()
        if request.get('research_stage') == 'orientation':
            basis = configured.token_budget_basis['lead'].model_copy(update={
                'node_purpose': 'Preliminary research for the current question: orient using graph clues, test them with original evidence and independent searches, organize research topics; stop before delegation or report writing.',
                'input_scale': 'Current question and scope, catalog navigation, bounded graph/search results and focused original passages accumulated in native history. No full corpus or prewritten answer.',
                'required_outputs': ('Source-bound preliminary findings, prioritized topics and dependencies, unresolved scope, and material nonblocking feedback or specific external evidence requests when warranted.',),
                'schema_burden': 'Source selection, small feedback records, and one orientation submission; no specialist tasks or final report.',
                'materiality_quality_risk': 'Graph clues may be incomplete or overly broad; do not equate edge presence with truth or absence with no relationship. Check entity, period and transaction scope. Tool failures are execution problems, not proof of missing public disclosure.',
            })
            if organization is not None:
                basis = basis.model_copy(update={
                    'node_purpose':'Preliminary research from authorized fixed organization originals; organize grounded topics and unresolved scope, stop before delegation or report writing.',
                    'input_scale':'Current question, fixed manifest scope, lexical navigation and focused original windows in native history. No host public graph or personal material.',
                    'materiality_quality_risk':'Selected originals may be incomplete, outdated or truncated. Selection and cutoff do not prove historical availability or financial correctness. Preserve exact quotations, dates, units and uncertainty; source failures are execution problems.',
                })
            configured = configured.model_copy(update={'token_budget_basis': {**configured.token_budget_basis, 'lead': basis}})
        lead_adapter = DeepSeekStructuredAgentAdapter.from_config(config=configured, api_key=api_key,
            audit_sink=research_audit, private_audit_sink=private_sink, context_editing=profile.get("context_editing"),
            dispatch_guards=research_guards(configured), source_access_check=source_access_check)
        specialist_limits = profile["nodes"]["specialist"]["limits"]
        branches = [b for b in case["branch_topics"] if not execution.branch_ids or b["branch_id"] in execution.branch_ids]
        if intake_sources is not specialist_data:
            lead_adapter.offer_question_history = True
        if exclude_history:
            lead_adapter.exclude_history = True
        first_branch = branches[0]["branch_id"]
        with open_specialist_receipted_composition(run_id=research_id, run_invocation_id=invocation,
                reader_observation=reader_observation,
                plan_invocation_id=plan_invocation_id,
                branch_id=first_branch, turn_source="provider_model", model_turn=visible_turn(lead_adapter.specialist_model_turn, "specialist"),
                role_method_reader=studio.method if studio else None,
                role_method=studio.specialist_method([first_branch] if execution.mode in {'selected', 'single'} else []) if studio else None,
                environment=environment, source_read_enabled=True, live_web_read_enabled=live_web, **intake_sources,
                max_model_turns=specialist_limits["model_calls"], max_tool_actions=specialist_limits["tool_calls"],
                research_question=(request["question"] + '\n用户指定的独立研究方向：' + branches[0]['objective']
                    if execution.mode == 'single' else request["question"]),
                recovery_state=next(iter(recoveries.values()), None) if execution.mode in {"single", "normal"} else None) as bootstrap:
            if request.get('research_stage') == 'orientation':
                from .research_feedback import ResearchFeedbackStore
                from .research_orientation import orientation_library_context, orientation_organization_context
                if organization is not None:
                    owner = 'organization:' + organization.grant['organization_id']
                    orientation_context = orientation_organization_context(organization)
                else:
                    from sec_agent.research_foundation.research_library import open_library
                    if not feedback_owner:
                        raise ValueError('orientation_feedback_requires_verified_owner')
                    owner = feedback_owner
                    library = open_library(environment['FINSIGHT_RESEARCH_LIBRARY_PATH'])
                    orientation_context = orientation_library_context(library, bootstrap.graph_input.task.research_as_of)
                store = ResearchFeedbackStore(Path(settings['audit_root']) / 'research-feedback.sqlite')
                def feedback_call(operation, *args):
                    if source_access_check:
                        source_access_check()
                    result = operation(owner, thread_id, *args)
                    if source_access_check:
                        source_access_check()
                    return result
                graph = build_lead_research_graph(expected_input=bootstrap.graph_input,
                    research_question=request['question'], branch_catalog=branches,
                    allowed_branch_ids=tuple(b['branch_id'] for b in branches), seed_workpapers={},
                    model_turn=cancellable_model_turn(scoped_model_turn(lead_adapter.lead_research_turn), cancelled),
                    run_child=lambda *_: (_ for _ in ()).throw(ValueError('orientation_must_not_delegate')),
                    source_reader=bootstrap.source_reader, orientation_only=True,
                    orientation_context=orientation_context,
                    feedback_run_id=run_id,
                    feedback_sink=lambda records: feedback_call(store.save, records),
                    feedback_reader=lambda: feedback_call(store.list, run_id),
                    public_progress=emit, require_all_branches=False, open_task_scope=True,
                    max_lead_turns=profile['nodes']['lead']['limits']['model_calls'],
                    max_lead_tool_actions=profile['nodes']['lead']['limits']['tool_calls'],
                    max_tasks=profile['max_tasks'], max_parallel_tasks=profile['max_parallel_tasks'],
                    turn_source='provider_model').compile()
                return await graph.ainvoke(bootstrap.graph_input.model_dump(mode='json'),
                    {**config, 'recursion_limit': 240})
            if execution.mode in {"single", "normal"}:
                emit({"kind": "stage", "actor": "specialist", "event": "started", "objective": "单一研究者取证，提交后独立复核。" if execution.mode == "normal" else "按所选方向独立研究；不启动负责人分派或其他审查 Agent。"})
                output = await bootstrap.graph.ainvoke(bootstrap.graph_input.model_dump(mode="json"), {**config, "recursion_limit": 200})
                task_id = output["task"]["task_id"]
                submitted = output.get("final_submission") is not None
                return {"phase": "research_ready_for_review" if submitted else "research_needs_attention",
                    "tasks": [{"task_id": task_id, "owner_role": "specialist", "objective": request["question"], "dependency_ids": []}],
                    "task_results": [{"task_id": task_id, "status": "submitted" if submitted else "needs_attention", "agent_state": output}],
                    "lead_handoff": None, "stop_reason": None if submitted else "single_agent_no_submission"}
            def worker(task, dependencies, child_config, *, helper=False):
                # Native checkpoints can retain a child queued by an older
                # planner. Recheck current continuation authority before any
                # adapter/provider call, not just when creating a new task.
                if unfinished_only and not helper and task['task_id'] not in {t['task_id'] for t in request.get('unfinished_tasks', [])}:
                    raise ValueError('continuation_queued_task_outside_original_scope')
                task_event = {"kind": "task", "task_id": task["task_id"], "actor": task["owner_role"],
                    "objective": task["objective"], "dependency_ids": task["dependency_ids"],
                    "recorded_at": datetime.now(timezone.utc).isoformat()}
                emit({**task_event, "event": "started", "status": "running"})
                def run_subtask(spec, parent_state, nested_config):
                    from .professional_roles import child_assignment
                    nested_task = child_assignment(task, spec)
                    # Separate native specialist context; no entire parent question,
                    # notebook or sibling message history is copied into the helper.
                    return worker(nested_task, {}, nested_config, helper=True)
                def help_blocked_expert(state, help_config):
                    from .research_assistance import build_lead_assistance_graph
                    from .research_graph_contracts import canonical_sha256
                    emit({**task_event, "event": "progress", "status": "lead_assistance",
                        "objective": "研究执行遇到阻塞，已通知研究负责人检查当前状态、上下文负担和来源导航，协助调整研究方法。"})
                    basis = configured.token_budget_basis["lead"].model_copy(update={
                        "node_purpose": "Lead diagnoses the current blocked expert using its original assignment, actual observations and working state; source-check a changed recovery approach or stop, without replacing the task.",
                        "required_outputs": ("A concrete diagnosis, next approach, expected progress or explicit unresolved stop; preserve current task authority and lifetime limits.",)})
                    help_configured = configured.model_copy(update={"token_budget_basis": {**configured.token_budget_basis, "lead": basis}})
                    help_adapter = DeepSeekStructuredAgentAdapter.from_config(config=help_configured, api_key=api_key,
                        audit_sink=research_audit, private_audit_sink=private_sink, context_editing=profile.get("context_editing"),
                        dispatch_guards=research_guards(help_configured), source_access_check=source_access_check)
                    observations = [{"status": o["status"], "references": o["references"],
                        "navigation": [{k: item[k] for k in ("node_id", "document_id", "document_navigation", "section_path") if k in item}
                            for item in o.get("content", []) if isinstance(item, dict)]} for o in state["notebook"]["observations"]]
                    request_base = {"agent_id": "lead:assistance:" + canonical_sha256(task["task_id"])[:16] + ":" + str(len(state.get("lead_assistance_history", []))),
                        "research_question": request["question"], "research_as_of": state["task"]["research_as_of"],
                        "branch_catalog": [b for b in branches if b["branch_id"] in task["coverage_obligation_ids"]],
                        "required_branch_ids": [],
                        "capabilities": child.graph_input.l0_context.capability_summaries,
                        "capacity": {"max_lead_turns": 4, "max_tasks": 0, "max_parallel_tasks": 1},
                        "tasks": [task], "workpapers": [{"task_id": task["task_id"], "working_state": state.get("research_working_state"),
                            "runtime_progress": state.get("runtime_progress"), "observations": observations,
                            "prior_assistance": state.get("lead_assistance_history", [])}],
                        "scope_policy": "Help this original task only; source access/cutoff and root budget are unchanged."}
                    spaces = {s for row in child.graph_input.l0_context.capability_summaries for s in row.get("source_spaces", [])}
                    graph = build_lead_assistance_graph(request_base=request_base,
                        model_turn=cancellable_model_turn(scoped_model_turn(help_adapter.lead_research_turn), cancelled), source_reader=child.source_reader,
                        source_spaces=spaces).compile()
                    result = graph.invoke({}, {**help_config, "recursion_limit": 16})["guidance"]
                    emit({**task_event, "event": "progress", "status": "lead_guidance_received", "objective": result["next_action"]})
                    return result
                # A fresh provider history and read-only MCP lifecycle per child.
                adapter = DeepSeekStructuredAgentAdapter.from_config(config=configured, api_key=api_key,
                    audit_sink=research_audit, private_audit_sink=private_sink, context_editing=profile.get("context_editing"),
                    dispatch_guards=research_guards(configured), source_access_check=source_access_check)
                try:
                    from .professional_roles import resolve_professional
                    from sec_agent.research_foundation.research_methods import get_research_method
                    professional = resolve_professional(task['professional'], reader=studio.method if studio else get_research_method) if task.get('professional') else None
                    with open_specialist_receipted_composition(run_id=research_id, run_invocation_id=invocation,
                            reader_observation=reader_observation,
                            plan_invocation_id=plan_invocation_id,
                            branch_id=task_binding_branch(task, first_branch), turn_source="provider_model", model_turn=visible_turn(adapter.specialist_model_turn, task["owner_role"], task["task_id"]),
                            role_method_reader=studio.method if studio else None,
                            role_method=professional['method'] if professional else studio.specialist_method(task['coverage_obligation_ids']) if studio else None,
                            environment=environment, source_read_enabled=True, live_web_read_enabled=live_web, **specialist_data,
                            max_model_turns=specialist_limits["model_calls"], max_tool_actions=specialist_limits["tool_calls"],
                            recovery_state=recoveries.get(task["task_id"]),
                            research_task=task, dependency_workpapers=dependencies,
                            subtask_runner=None if helper or professional else run_subtask,
                            working_state_enabled=True, lead_assistance=help_blocked_expert,
                            authoring_enabled=True if professional else profile.get('authoring', {}).get('enabled', False) and not helper,
                            authoring_domain=professional['domain'] if professional else studio.bindings['specialist'] if studio else 'finance',
                            research_question=(task["objective"] + "\n你负责这个独立子问题；提交前自检数字、引用及正文的一致性，报告限制，不再委派。") if helper or professional else request["question"]) as child:
                        output = child.graph.invoke(child.graph_input.model_dump(mode="json"), {**child_config, "recursion_limit": 200})
                except Exception as exc:
                    from .task_outcome import task_outcome
                    emit({**task_event, "event": "outcome", "status": "error", "error_type": type(exc).__name__,
                          "task_outcome": task_outcome({"run_id": research_id, "run_invocation_id": invocation},
                              assignment=task, error_type=type(exc).__name__, cancelled=cancelled.is_set()),
                          "recorded_at": datetime.now(timezone.utc).isoformat()})
                    raise
                from .task_outcome import task_outcome
                emit({**task_event, "event": "outcome", "status": output["phase"],
                      "task_outcome": task_outcome(output, assignment=task),
                      "recorded_at": datetime.now(timezone.utc).isoformat()})
                return output
            graph = build_lead_research_graph(expected_input=bootstrap.graph_input, research_question=request["question"],
                hierarchical=True,
                source_reader=bootstrap.source_reader,
                branch_catalog=branches, allowed_branch_ids=tuple(b["branch_id"] for b in branches), seed_workpapers=seeds,
                model_turn=cancellable_model_turn(scoped_model_turn(lead_adapter.lead_research_turn), cancelled), run_child=worker,
                require_all_branches=execution.require_all_branches or execution.mode == 'selected',
                open_task_scope=contract_version != 'legacy' and execution.mode in {'auto', 'standard'},
                public_progress=emit, require_execution_plan=True,
                recovery_tasks=request.get("unfinished_tasks", []),
                role_method=studio.method(studio.bindings["lead"]) if studio else None,
                max_lead_turns=profile["nodes"]["lead"]["limits"]["model_calls"], max_tasks=profile["max_tasks"],
                max_lead_tool_actions=profile["nodes"]["lead"]["limits"]["tool_calls"],
                max_parallel_tasks=profile["max_parallel_tasks"], turn_source="provider_model", unfinished_only=unfinished_only).compile()
            return await graph.ainvoke(bootstrap.graph_input.model_dump(mode="json"), {**config, "recursion_limit": 240})

    @asynccontextmanager
    async def tools_for(state, artifacts_override=None):
        artifacts = artifacts_override if artifacts_override is not None else artifact_reader(state)
        with data_factory(run_invocation_id=invocation, environment=environment,
                source_read_enabled=True, live_web_read_enabled=live_web, case_artifacts=artifacts,
                role_method_reader=studio.method if studio else None) as data:
            if organization is not None:
                artifacts = data.case_artifacts
            if any(left != right for left, right in (
                (artifacts.case_id, data.foundation_binding.case_id), (artifacts.research_as_of, data.foundation_binding.research_as_of),
                (artifacts.snapshot_id, data.foundation_binding.snapshot_id), (artifacts.foundation_digest, data.foundation_binding.foundation_digest),
                (artifacts.owner_data_gate_decision_digest, data.decision_digest), (artifacts.inventory_snapshot_digest, data.inventory_snapshot_digest),
                (artifacts.source_route_catalog_digest, data.source_route_catalog_digest))):
                raise ValueError("research_session_task_data_binding_mismatch")
            async with Client(data.mcp_server, raise_exceptions=False, read_timeout_seconds=120) as client:
                binding = await client.call_tool("get_research_source_binding", {
                    "branch_ids": [row["branch_id"] for row in case["branch_topics"]],
                    "research_as_of": artifacts.research_as_of, "data_snapshot_id": artifacts.snapshot_id, "execution_attempt_id": invocation,
                    **({'source_policy':'organization_fixed_inputs_only'} if organization is not None else {})})
                if binding.is_error:
                    raise ValueError("research_session_data_method_binding_failed")
                # Host binds the frozen data scope; models read current role methods,
                # not an old top-level audit question via the legacy method tool.
                tools = await case_mcp_tools(client, run_scope=binding.structured_content["run_scope"])
                yield artifacts, tools

    from sec_agent.research_foundation.project_asset_access import task_access_check
    source_check = ((lambda: organization.reader._after(organization.grant)) if organization is not None
                    else personal_data.check if personal_data else task_access_check(environment))
    def source_access_check():
        if run_access_check:
            run_access_check()
        if source_check:
            source_check()

    def native_agent(role, tools, artifacts, *, feedback=None, paper_id=None, interactive=False, revising=False, actor_override=None, confirmation=None, incomplete_reviewers=None, review_execution_control=None, operation=None):
        if role == "repair" and execution.mode == "selected":
            branch = next((p["branch_id"] for p in artifacts.catalog()["papers"] if p["paper_id"] == paper_id), None)
            if branch not in execution.branch_ids:
                raise ValueError("所需修订超出所选研究方向；请扩大范围后发起新运行")
        profile_role = "synthesis" if role in {"lead_decision", "prepare"} else role
        method_instructions = studio.instructions(profile_role) if studio else ""
        if operation is not None:
            # Default role textbooks remain callable methods, not inherited
            # mandatory stage instructions. Preserve explicit studio edits.
            from sec_agent.research_foundation.research_methods import get_research_method
            if studio:
                selected_method = studio.bindings.get(profile_role, profile_role)
                custom_method = studio.method(selected_method)['content']
                method_instructions = custom_method if custom_method != get_research_method(selected_method)['content'] else ''
            else:
                method_instructions = ''
        if operation is None and profile.get('authoring', {}).get('enabled') and role in {'prepare', 'writer'} and not interactive:
            from .authoring_context import stage_methods
            from sec_agent.research_foundation.research_methods import get_research_method
            def authoring_method_reader(method_id):
                selected = studio.bindings.get(method_id, method_id) if studio else method_id
                return studio.method(selected) if studio else get_research_method(selected)
            method_instructions = json.dumps(stage_methods('prepare_report' if role == 'prepare' else 'report',
                reader=authoring_method_reader), ensure_ascii=False)
        if role == 'writer' and not interactive:
            # Replace packaged writing/review methods; preserve explicit customization.
            from sec_agent.research_foundation.research_methods import get_research_method
            selected = studio.bindings['writer'] if studio else 'writer'
            custom = studio.method(selected)['content'] if studio else None
            method_instructions = custom if custom is not None and custom != get_research_method(selected)['content'] else ''
        async def report_progress(message: str):
            emit({"kind": "stage", "actor": actor_override or ("author_" + paper_id if paper_id else role),
                "event": "progress", "objective": message})
            return "进展已展示给研究者；不是证据或阶段完成。"
        progress_tool = StructuredTool.from_function(coroutine=report_progress, name="report_research_progress",
            description="Send a concise public progress update in the user's language (Chinese for a Chinese question) at a meaningful change of work. Do not expose private chain of thought, repeat every tool result, or claim unverified completion.", args_schema=ResearchProgress)
        tools = [*tools, progress_tool]
        if organization is None and environment.get('FINSIGHT_TASK_ATTACHMENTS_ROOT'):
            from sec_agent.research_foundation.task_asset_updates import task_asset_view
            from .ongoing_research_tools import personal_tools
            tools.extend(g.tool for g in personal_tools(task_asset_view(environment), thread_id))
        method_instructions += "\nUse report_research_progress to briefly tell the researcher your approach before substantial work, and significant findings or a changed plan. Keep it concise and public; do not narrate hidden reasoning or call it after every tool."
        model_profile, basis, limits = model_values(profile_role)
        if role == 'prepare':
            basis = basis.model_copy(update={
                'node_purpose': 'Research Lead prepares version-bound public judgment, argument plan, decisions, conditions and remaining issues before personally drafting.',
                'required_outputs': ('AuthoringBrief for current reviewed workpapers; ready=false if material research remains.',),
                'input_scale': 'Current public decision state, reviews and versioned workpapers read on demand; no child conversation histories.'})
        elif role == 'writer' and profile.get('authoring', {}).get('enabled') and not interactive:
            basis = basis.model_copy(update={
                'node_purpose': 'The responsible Research Lead authors the report from its explicit preparation and current evidence, preserving cross-topic judgment.',
                'input_scale': 'Version-bound authoring_context, current evidence navigation and scoped writing skill; no private research transcripts.'})
        if role == "lead_decision":
            basis = basis.model_copy(update={
                "node_purpose": "Research Lead inspects current paper versions and independent findings before final judgment; assign targeted repairs, substantiate disagreements, discover missed issues or stop unresolved work.",
                "required_outputs": ("One disposition per original finding and explicit new findings, responsible papers, source-bound reasons, requested changes and expected progress; no final report or automatic acceptance.",),
                "input_scale": "Current question, compact version/issue navigation, independent findings, and current papers/original sources read on demand; no specialist private histories."})
            if incomplete_reviewers is not None:
                basis = basis.model_copy(update={
                    'node_purpose': 'Lead diagnoses incomplete review from saved public findings and exact tool errors, without restarting research or accepting the paper.',
                    'required_outputs': ('Choose a bounded review continuation, targeted author repairs followed by completion of independent review, or explicit stop. No final report or acceptance of unfinished review.',)})
        if operation is not None:
            basis = basis.model_copy(update={
                'node_purpose': operation['purpose'],
                'required_outputs': ('Return the requested '+operation['action']+' result to the parent; no automatic successor or financial approval.',),
                'input_scale': 'Current version-bound objects and authorized source readers; no inherited whole-case route or private peer histories.'})
        audit = CaseModelAudit(actor=actor_override or ("author_"+paper_id if paper_id else role), profile=model_profile, basis=basis,
            public_sink=public_sink, private_sink=private_sink, stream_public=True,
            dispatch_guard=budget_scope.guard(profile_role, model_profile) if budget_scope else None, source_access_check=source_access_check)
        audit.review_execution_control = review_execution_control
        if role == 'writer' and not interactive:
            audit.working_note_context = lambda: ''
        if any(t.name == "consult_research_specialist" for t in tools):
            from langchain.agents.middleware import ToolCallLimitMiddleware
            audit.extra_middlewares = [ToolCallLimitMiddleware(tool_name="consult_research_specialist", run_limit=2, exit_behavior="error")]
        model = case_chat_model(model_profile, basis, base, api_key, context_editing=profile.get("context_editing"))
        summary = profile.get("context_summarization")
        if summary and summary["enabled"] and role != "quick_writer":
            from .model_context import RequestSummaryMiddleware
            summary_config = summary["profile"]
            if sponsored:
                summary_config = dict(summary_config, model=sponsored.get('model', 'deepseek-flash'))
            summary_profile = DeepSeekModelProfile.model_validate_json(json.dumps(summary_config))
            summary_basis = TokenBudgetBasis.model_validate_json(json.dumps(summary["budget"]))
            summary_model = case_chat_model(summary_profile, summary_basis, base, api_key)
            summary_audit = CaseModelAudit(actor="context_summary:" + audit.actor, profile=summary_profile,
                basis=summary_basis, public_sink=public_sink, private_sink=private_sink, stream_public=True,
                dispatch_guard=budget_scope.guard('context_summary', summary_profile) if budget_scope else None, source_access_check=source_access_check)
            # Optional memory compression can fail without stopping a successful
            # sibling review. Its middleware retains the prior view and failure
            # receipt, never retries, and the main request still has its guard.
            audit.context_summary = RequestSummaryMiddleware(model=summary_model,
                audited_model=summary_audit.model_runnable(summary_model), trigger_tokens=summary["trigger_tokens"],
                keep_tokens=summary["keep_tokens"], max_summaries=summary["max_summaries"])
        if role in {"counter", "verifier"}:
            return build_case_reviewer(role=role, model=model, tools=tools, artifacts=artifacts,
                max_model_calls=limits["model_calls"], max_tool_calls=limits["tool_calls"], audit=audit,
                method_instructions=method_instructions, confirmation=confirmation,
                require_inspection=(confirmation is None or bool(confirmation.get('complete_pending_case_review'))) if operation is None else False,
                operation_paper_id=operation['paper_id'] if operation and operation['action'] == 'review_workpaper' else None)
        output_role = ("prepare" if role == 'prepare' else "lead_writer" if role == 'writer' and profile.get('authoring', {}).get('enabled') and not interactive and operation is None else "verifier" if role in {"report_verifier", "research_verifier"} else "writer" if role in {"writer", "quick_writer"}
                       else "synthesis" if role == "synthesis" else "decision" if role == "lead_decision" else "repair")
        return build_case_output_agent(role=output_role, model=model, tools=tools, artifacts=artifacts,
            feedback=feedback, paper_id=paper_id, limits=limits, audit=audit, report_revision=interactive or revising,
            allow_answers=interactive and output_role == "writer", answer_only=role == "quick_writer",
            require_responsibility=role in {"report_verifier", "research_verifier"}, method_instructions=method_instructions,
            incomplete_reviewers=incomplete_reviewers,
            on_demand=operation is not None,
            review_scope='selected_claims' if operation and operation['review_scope'] == 'selected' else 'full_report')

    async def review(state, config: RunnableConfig):
        state = await with_guidance(state, "review")
        async with tools_for(state) as (artifacts, tools):
            from .review_execution import ReviewExecutionControl
            control = ReviewExecutionControl()
            confirmation = state.get('review_confirmation')
            if confirmation:
                confirmation = {**confirmation, 'complete_pending_case_review': True}
            reviewers = {role: native_agent(role, tools, artifacts, confirmation=confirmation, review_execution_control=control) for role in ("counter", "verifier")}
            graph = build_case_review_graph(reviewers=reviewers, artifacts=artifacts, question=state["question"],
                run_id=research_id, run_invocation_id=invocation,
                review_order=studio.review_order if studio else "parallel",
                research_handoff=state.get("research_handoff"), previous_review=state.get("previous_review"),
                confirmation=confirmation, recovery_instructions=state.get('review_recovery_instructions'), require_inspection=True).compile()
            return await graph.ainvoke({"run_id": research_id, "run_invocation_id": invocation}, config)

    async def triage_review(state, config: RunnableConfig):
        state = await with_guidance(state, 'lead_review_triage')
        from .review_recovery import review_recovery_handoff
        async with tools_for(state) as (artifacts, tools):
            handoff = review_recovery_handoff(state['case_review'], artifacts, state['question'])
            agent = native_agent('lead_decision', tools, artifacts, feedback=handoff['feedback'],
                actor_override='lead_review_triage', incomplete_reviewers=handoff['incomplete_reviewers'])
            result = await agent.ainvoke({'messages': [HumanMessage(content=json.dumps({
                'question': state['question'], 'catalog': artifacts.catalog(), 'incomplete_review_handoff': handoff,
                'previous_triage_decisions': [row['decision'] for row in state.get('review_triage_history', [])],
                'routing_notice': 'The native runtime can now execute repair before completing review. Reuse your prior source-bound dispositions when still valid; choose repair, resume_review or stop. No previous stop is silently changed into approval.'}, ensure_ascii=False))],
                'revisions': state.get('revisions', {})}, config)
            output = result.get('output')
            if not output or output.get('kind') != 'lead_issue_decision':
                return {'action': 'stop', 'decision_source':'runtime_incomplete_lead',
                    'summary': 'Lead did not submit a valid bounded review recovery decision; runtime stopped without report acceptance.',
                    'tool_feedback':[m.content for m in result.get('messages',[]) if isinstance(m,ToolMessage) and m.status=='error'][-4:]}
            return output

    async def execute_convergence(state, config, existing=None, operation=None):
        from .review_recovery import public_review
        if operation is None:
            state = await with_guidance(state, "convergence")
        else:
            from .research_operation import bind_operation
            # Fail before opening a source session, constructing an agent or
            # charging a provider. Historical guidance is not a current task.
            operation = bind_operation(operation, artifact_reader(state), state)
        async with tools_for(state) as (artifacts, tools):
            async def run_author(paper_id, convergence_state, child_config):
                from .author_revision import current_author_state, restore_author_history, native_revision_view, author_feedback
                from .task_outcome import task_outcome
                saved = current_author_state(artifacts, paper_id, convergence_state.get("revisions", {}))
                assignment = saved.get("task_context", {}).get("assignment")
                if not assignment:
                    raise ValueError("original_author_assignment_unavailable")
                if execution.mode == "selected" and saved["task"]["branch_id"] not in execution.branch_ids:
                    raise ValueError("author_revision_outside_selected_scope")
                repair_profile, basis, limits = model_values("repair")
                if operation is not None:
                    basis = basis.model_copy(update={
                        'node_purpose': operation['purpose'],
                        'required_outputs': ('Save and submit the requested original-author revision; return it without automatic confirmation or report writing.',)})
                configured = research_config().model_copy(update={
                    "model_profiles": {**research_config().model_profiles, "specialist": repair_profile},
                    "token_budget_basis": {**research_config().token_budget_basis, "specialist": basis.model_copy(update={"node_role": "specialist"})}})
                adapter = DeepSeekStructuredAgentAdapter.from_config(config=configured, api_key=api_key,
                    audit_sink=research_audit, private_audit_sink=private_sink, context_editing=profile.get("context_editing"),
                    dispatch_guards={"specialist": budget_scope.guard("repair", repair_profile)} if budget_scope else None,
                    source_access_check=source_access_check)
                paths = [*author_audit_paths, *(Path(settings["audit_root"]) / thread_id).glob("*/model-context-reasoning.private.jsonl")]
                restore_author_history(adapter, saved, paths)
                current = artifacts.with_revisions(convergence_state.get("revisions", {}))
                findings = author_feedback(convergence_state["pending_feedback"][paper_id], current,
                    original_findings=state.get('feedback', {}).get(paper_id, []))
                dependencies = {row["task"]["task_id"]: row for row in current._author_states.values()
                    if row["task"]["task_id"] in assignment.get("dependency_ids", [])}
                if set(dependencies) != set(assignment.get("dependency_ids", [])):
                    raise ValueError("original_author_dependency_handoff_unavailable")
                from .author_revision import revision_source_handoff
                findings, revision_sources = revision_source_handoff(findings, current, dependencies)
                from .revision_calculation_handoff import restore_revision_calculations
                saved = restore_revision_calculations(saved, convergence_state.get('lead_decision') or {},
                    current, paper_id)
                async def resume():
                    with open_specialist_receipted_composition(run_id=saved["run_id"], run_invocation_id=invocation,
                            reader_observation=reader_observation,
                            plan_invocation_id=plan_invocation_id, branch_id=saved["task"]["branch_id"],
                            turn_source="provider_model", model_turn=visible_turn(adapter.specialist_model_turn, saved["agent_id"], assignment["task_id"]),
                            environment=environment, source_read_enabled=True, live_web_read_enabled=live_web, **specialist_data,
                            research_task=assignment, dependency_workpapers=dependencies,
                            revision_source_workpapers=revision_sources,
                            research_question=state["question"], recovery_state=saved,
                            revision_feedback=findings, required_source_checks=saved.get("required_source_checks", []),
                            max_model_turns=limits["model_calls"], max_tool_actions=limits["tool_calls"],
                            working_state_enabled=True, role_method_reader=studio.method if studio else None,
                            authoring_enabled=profile.get('authoring', {}).get('enabled', False),
                            authoring_domain=studio.bindings['specialist'] if studio else 'finance') as opened:
                        return await opened.graph.ainvoke(opened.graph_input.model_dump(mode="json"), {**child_config, "recursion_limit": 200})
                output = await resume()
                emit({"kind": "task", "event": "outcome", "actor": saved["agent_id"], "task_id": assignment["task_id"],
                    "status": output["phase"], "task_outcome": task_outcome(output, assignment=assignment)})
                if output["phase"] != "specialist_submission_accepted":
                    raise ValueError("original_author_revision_incomplete:" + str(output.get("review_reason")))
                return native_revision_view(output, current, paper_id, findings)

            async def review_revisions(current, context, child_config):
                # A fresh data view is essential: MCP readers and calculators
                # must see the same current candidate the review validator sees.
                async with tools_for(state, current) as (current, current_tools):
                    from .review_execution import ReviewExecutionControl
                    from .review_recovery import review_after_author_changes
                    pending_case = state.get('case_review', {}).get('phase') == 'case_review_incomplete'
                    if pending_case:
                        context = {**context, 'complete_pending_case_review': True}
                    previous = review_after_author_changes(state['case_review'], artifacts, current,
                        state['question'], context) if pending_case else None
                    control = ReviewExecutionControl()
                    reviewers = {role: native_agent(role, current_tools, current, confirmation=context,
                        actor_override="confirmation_" + role, review_execution_control=control) for role in ("counter", "verifier")}
                    graph = build_case_review_graph(reviewers=reviewers, artifacts=current, question=state["question"],
                        run_id=research_id, run_invocation_id=invocation, confirmation=context,
                        previous_review=previous, require_inspection=pending_case,
                        review_order=studio.review_order if studio else "parallel").compile()
                    return await graph.ainvoke({"run_id": research_id, "run_invocation_id": invocation}, child_config)

            def make_agent(role, current, *, feedback=None, paper_id=None, correction_round=0, revising_report=False):
                if organization is not None:
                    async def invoke(candidate, config: RunnableConfig):
                        async with tools_for(state, current) as (validated, current_tools):
                            agent = native_agent(role, current_tools, validated, feedback=feedback, paper_id=paper_id,
                                revising=role == 'writer' and revising_report, operation=operation)
                            return await agent.ainvoke(candidate, config)
                    if operation is None:
                        return RunnableLambda(invoke)
                    # A native subgraph retains checkpoint/read progress across
                    # resource re-opening; a plain RunnableLambda has no state API.
                    from langgraph.graph import StateGraph, START, END
                    from .report_synthesis_agent import CaseOutputState
                    from .case_review_agent import CaseReviewerState
                    wrapper = StateGraph(CaseReviewerState if role in {'counter', 'verifier'} else CaseOutputState)
                    wrapper.add_node('execute', invoke)
                    wrapper.add_edge(START, 'execute')
                    wrapper.add_edge('execute', END)
                    return wrapper.compile()
                return native_agent(role, tools, current, feedback=feedback, paper_id=paper_id,
                    revising=role == "writer" and revising_report, operation=operation)
            if operation is not None:
                from .research_operation import ResearchOperation
                request = {k: operation[k] for k in ResearchOperation.model_fields}
                graph = build_research_convergence_graph(artifacts=artifacts, question=state['question'],
                    feedback={}, research_review_context={}, make_agent=make_agent, run_author=run_author,
                    operation=request, operation_state=state).compile()
                return await graph.ainvoke({}, config)
            feedback = state['feedback']
            if (not existing and not state.get('review_repair_decision') and all(
                    state.get('case_review', {}).get(role, {}).get('status') == 'review_submitted'
                    for role in ('counter', 'verifier'))):
                from .research_session import responsible_author_feedback
                # Lead sees advisory findings in the review context. Its
                # disposition tool must bind the same findings, not just the
                # legacy list of material items automatically sent to authors.
                feedback = responsible_author_feedback(state['case_review'], artifacts, include_advisory=True)
            graph = build_research_convergence_graph(artifacts=artifacts, question=state["question"], feedback=feedback,
                initial_revisions=state.get('revisions', {}),
                hierarchical=True, max_correction_rounds=2, authoring_stages=profile.get('authoring', {}).get('enabled', False),
                run_author=run_author, review_revisions=review_revisions,
                initial_lead_decision=state.get('review_repair_decision'),
                make_agent=make_agent, max_parallel_authors=profile["max_parallel_tasks"],
                research_review_context={**{r: public_review(state.get("case_review", {})[r].get("review") or {}) for r in ("counter", "verifier") if r in state.get("case_review", {})},
                    "lead_handoff": state.get("research_handoff"),
                    "incomplete_review_records": {r: {k: state['case_review'][r].get(k) for k in ('status', 'recorded_findings', 'incomplete_output')}
                        for r in ('counter', 'verifier') if state.get('case_review', {}).get(r, {}).get('status') not in (None, 'review_submitted')}}, existing_state=existing,
                execution_plan=(state.get("research_handoff") or {}).get("execution_plan"),
                human_feedback=existing.get("message") if existing else None).compile()
            return await graph.ainvoke({}, config)

    async def converge(state, config: RunnableConfig):
        return await execute_convergence(state, config)

    async def revise_research(state, config: RunnableConfig):
        return await execute_convergence({**state, "feedback": {}}, config, existing=state)

    async def operate(state, config: RunnableConfig):
        return await execute_convergence(state, config, operation=state['research_operation'])

    def interactive(role):
        async def execute(state, config: RunnableConfig):
            guidance = await read_guidance() if read_guidance else []
            if guidance:
                state = {**state, 'messages': [*state.get('messages', []), HumanMessage(content=
                    '\n'.join(row['message'] for row in guidance))]}
            async with tools_for(state) as (artifacts, tools):
                if execution.mode in {"auto", "selected", "standard"}:
                    allowed = [b for b in case["branch_topics"] if not execution.branch_ids or b["branch_id"] in execution.branch_ids]
                    research_tools = tools
                    @tool(response_format="content_and_artifact")
                    async def consult_research_specialist(objective: str, runtime: ToolRuntime, branch_id: str = ''):
                        """Ask an independent specialist a focused question. In general research branch_id is an optional topic tag, not a required category. Selected-expert mode requires a selected tag. Child returns source-bound findings, never private messages."""
                        if ((branch_id and branch_id not in {b["branch_id"] for b in allowed})
                                or (execution.mode == 'selected' and not branch_id) or not 10 <= len(objective) <= 4000):
                            raise ToolException("提供10–4000字符的具体问题；方向标签可省略，指定专家模式须使用已选方向")
                        actor = branch_id or 'research_specialist'
                        task_id = runtime.tool_call_id
                        emit({"kind": "task", "actor": actor, "task_id": task_id, "event": "started", "status": "running", "objective": objective})
                        # Reuse native create_agent, run config and checkpoints. The child has
                        # its own short history and no delegation tool, so no recursive fan-out.
                        child = native_agent("quick_writer", research_tools, artifacts, interactive=True, actor_override=actor)
                        output = await child.ainvoke({"messages": [HumanMessage(content=json.dumps({
                            "research_question": objective, "scope": next((b for b in allowed if b["branch_id"] == branch_id), {'objective': objective}),
                            "research_as_of": artifacts.research_as_of, "catalog": artifacts.catalog(),
                            "instruction": "核对所分配问题，必要时读当前资料，给出有来源的简短答复。"}, ensure_ascii=False))],
                            "report": state.get("report", {}), "revisions": state.get("revisions", {}),
                            "human_edits": state.get('human_edits', []), "conversation": [], "request_action": "ask"}, runtime.config)
                        result = output.get("output", {})
                        if result.get("kind") != "answer" or not result.get("citations"):
                            raise ToolException("专家没有提交有效的来源绑定回答；不能推定完成")
                        emit({"kind": "task", "actor": actor, "task_id": task_id, "event": "outcome", "status": "submitted", "objective": objective})
                        return json.dumps({"answer": result["answer_markdown"], "source_ids": list(result["citations"]), "notice": "专家结论仍需主研究者核对"}, ensure_ascii=False), {"citations": result["citations"]}
                    tools = [*tools, consult_research_specialist]
                    state = {**state, "messages": [*state.get("messages", []), HumanMessage(content=
                        "本次允许按需要调用 consult_research_specialist，每次聚焦一个子问题，专家只收到该问题和可回读资料。"
                        + ("只能使用用户指定的方向：" if execution.mode == 'selected' else "方向标签可省略；以下仅为参考目录，不限制研究问题，也不要求填满：")
                        + json.dumps(allowed, ensure_ascii=False))]}
                agent = native_agent(role, tools, artifacts, interactive=True)
                return await agent.ainvoke({key: value for key, value in state.items() if key != "case_papers"}, config)
        return guarded(role, execute)

    def guarded(name, function):
        async def invoke(state, config: RunnableConfig):
            try:
                from .organization_memory_scope import organization_memory_scope
                with organization_memory_scope(organization.reader) if organization is not None else nullcontext():
                    if source_access_check:
                        await asyncio.to_thread(source_access_check)
                    result = await function(state, config)
                    if source_access_check:
                        await asyncio.to_thread(source_access_check)
                    return result
            except asyncio.CancelledError:
                cancelled.set()
                raise
            except Exception as exc:
                import re
                # Publish domain error codes, never arbitrary provider payloads,
                # credentials, SQL, file paths or nested private agent messages.
                code = str(exc) if re.fullmatch(r"[a-z][a-z0-9_:]{0,180}", str(exc)) else type(exc).__name__
                emit({"kind": "stage", "actor": name, "event": "failure", "status": "error",
                    "error_type": type(exc).__name__, "objective": f"本阶段未完成。系统记录：{code}。已产生的候选输出和执行记录保留；这不是模型对失败原因的解释。"})
                raise
        return RunnableLambda(invoke)

    return {"hierarchical": True, "operate": guarded('research_operation', operate), "research": guarded("research", research), "review": guarded("review", review), "triage_review": guarded("lead_review_triage", triage_review), "converge": guarded("convergence", converge),
            "revise_research": guarded("research_revision", revise_research), "writer": interactive("writer"),
            "verifier": interactive("report_verifier"), "quick_writer": interactive("quick_writer")}


@asynccontextmanager
async def research_session_graph(config: RunnableConfig, runtime: ServerRuntime):
    if runtime.execution_runtime is None:
        # Agent Server uses this graph to decode persisted checkpoints too.
        # A legacy-only schema silently hides continuous-work channels on reads.
        from .on_demand_research import OnDemandResearchState
        from .research_session import ResearchSessionState
        class ReadableResearchState(ResearchSessionState, OnDemandResearchState):
            # Read channels must not manufacture empty reducer values from the
            # other contract: admission compares exact persisted state.
            messages: list
            conversation: list
            model_events: list
        def unavailable(_):
            raise RuntimeError("schema_only_execution_unavailable")
        phases = {key: RunnableLambda(unavailable) for key in ("research", "review", "converge", "writer", "verifier", "quick_writer", "revise_research")}
        graph = build_research_session_graph(**phases, state_schema=ReadableResearchState)
        graph.add_node('admitted_input', unavailable)
        graph.add_node('work', unavailable)
        yield graph.compile(name="research_session")
        return
    from .agent_server_entry import _require_langsmith_execution_environment
    _require_langsmith_execution_environment(config)
    if os.environ.get("FINSIGHT_RESEARCH_SESSION_ENABLED") != "1":
        raise ValueError("fresh_research_deployment_not_enabled")
    ids = config["configurable"]
    thread_id, run_id = str(UUID(str(ids["thread_id"]))), str(UUID(str(ids["run_id"])))
    # Organization runs have a separate opt-in admission before host secrets,
    # budgets or models. They never fall through to the personal composition.
    from langgraph_sdk import get_client
    native = get_client()
    from .native_thread_header import thread_header
    initial_thread = await thread_header(native, thread_id)
    initial_metadata = initial_thread.get('metadata', {})
    if (initial_metadata.get('organization_execution') is not None
            or initial_metadata.get('surface') == 'organization_research_workbench'
            or str(initial_metadata.get('owner_id', '')).startswith('organization:')):
        if os.environ.get('FINSIGHT_ORGANIZATION_START_ENABLED') != '1':
            raise ValueError('organization_research_runtime_not_enabled')
        from .organization_native_runtime import organization_graph
        try:
            async with organization_graph(config, native, initial_thread) as graph:
                yield graph
        finally:
            await native.http.client.aclose()
        return
    root = Path(os.environ["FIN_REPO_ROOT"])
    settings = json.loads(Path(os.environ["FINSIGHT_REPORT_SESSION_SETTINGS"]).read_text(encoding="utf-8"))
    profile, case = load_research_runtime_profile(root)
    studio = configuration_from_native(config)
    public, private = session_audit_sinks(Path(settings["audit_root"]) / thread_id / run_id)
    execution = execution_from_config(config).validate_catalog(case["branch_topics"])
    if execution.runtime_profile:
        raise ValueError("organization_profile_requires_organization_project")
    public({"kind": "stage", "actor": "research_configuration", "event": "applied", "status": "loaded",
        "objective": "本次运行已固定：" + {"normal": "普通研究（单 Agent + 独立复核）", "auto": "自由调度", "selected": "指定专家", "single": "单 Agent", "standard": "完整研究"}[execution.mode]
            + "；模型：" + ("按角色配置" if execution.model == "default" else execution.model)
            + ("；所选方向：" + "、".join(b["objective"] for b in case["branch_topics"] if b["branch_id"] in execution.branch_ids) if execution.branch_ids else ""),
        "recorded_at": datetime.now(timezone.utc).isoformat(), "run_id": run_id})
    if studio:
        public({"kind": "stage", "actor": "research_configuration", "event": "applied", "status": "loaded",
            "objective": f"已固定配置：{studio.title} · {studio.digest[:12]} · 专家并行 {studio.max_parallel_tasks} · 审查 {studio.review_order}",
            "recorded_at": datetime.now(timezone.utc).isoformat(), "run_id": run_id})
    asset_view = None
    if os.environ.get('FINSIGHT_TASK_ATTACHMENTS_ROOT'):
        from sec_agent.research_foundation.task_asset_updates import TaskAssetUpdates, TaskAssetView, asset_update_prompt
        updates = TaskAssetUpdates(os.environ['FINSIGHT_TASK_ATTACHMENTS_ROOT'])
        updates.pin(thread_id, run_id, ids.get('finsight_asset_revision', 0))
        asset_view = TaskAssetView(updates.store.root, thread_id, run_id)
        if asset_view.binding:
            public({'kind': 'stage', 'actor': 'asset_inputs', 'event': 'applied', 'status': 'requires_reassessment',
                'objective': f"本次运行采用资料输入 r{asset_view.binding['revision']}；已有研究结果仍须核查影响，未自动更新。",
                'recorded_at': datetime.now(timezone.utc).isoformat(), 'run_id': run_id})
    async def read_guidance():
        thread = await native.threads.get(thread_id)
        from .user_context import user_context_prompt
        metadata = thread.get('metadata', {})
        current = user_context_prompt(metadata.get('owner_id','local-pilot'),thread_id) + desk_text
        from sec_agent.research_foundation.asset_workspace import asset_context_prompt
        assets = asset_update_prompt(asset_view) if asset_view and asset_view.binding else asset_context_prompt(metadata)
        return [*([{'message':assets}] if assets else []), *metadata.get("research_guidance", []), *([{'message':current}] if current else [])]
    try:
        from .research_budget import budget_from_host
        thread = await native.threads.get(thread_id)
        budget_scope = await asyncio.to_thread(budget_from_host, settings, thread_id=thread_id,
            metadata=thread.get('metadata', {}), environment=os.environ)
        feedback_thread = thread
        exclude_history = initial_metadata.get('exclude_research_history', False)
        if type(exclude_history) is not bool or thread.get('metadata', {}).get('exclude_research_history', False) is not exclude_history:
            raise ValueError('research_history_scope_changed')
        if not initial_metadata.get('owner_id') or thread.get('metadata', {}).get('owner_id') != initial_metadata['owner_id']:
            raise ValueError('personal_research_owner_changed')
        from .supervisor_context import supervisor_context
        desk_text, correction_gate = await supervisor_context(
            native, asset_view, thread_id, initial_metadata, run_id, public,
            as_of=ids.get('finsight_research_as_of'))
        if ids.get('finsight_desk'):
            from sec_agent.research_foundation.research_desk import runtime_context
            desk_text+=await runtime_context(native,asset_view,thread_id,initial_metadata,ids['finsight_desk'],public=public,run_id=run_id)
        saved = await native.threads.get_state(thread_id)
        saved_values = saved.get('values') or {}
        # Continue old checkpoints with their original identities. Fresh runs
        # and all subsequent runs on v2 threads bind the new task contract.
        contract_version = saved_values.get('runtime_contract_version') or (
            'legacy' if saved_values.get('initialized') or saved_values.get('research_tasks') else 'research_session.v2')
        from .personal_research_keys import personal_research_key, requires_personal_key
        from .research_budget import service_flash_key
        from .model_choices import RATES
        if execution.model in RATES and not initial_metadata.get('sponsorship'):
            raise ValueError('responses_project_grant_required')
        if initial_metadata.get('reasoning_effort') != thread['metadata'].get('reasoning_effort'):
            raise ValueError('reasoning_effort_changed')
        managed = service_flash_key(settings, os.environ, thread_id, initial_metadata, budget_scope, execution.model)
        if initial_metadata.get('sponsorship'):
            if not os.environ.get('FINSIGHT_RESEARCH_LIBRARY_PATH') and not settings.get('research_library'):
                raise ValueError('private_project_library_required')
            if (execution.mode != 'normal' or execution.runtime_profile or studio
                    or initial_metadata['sponsorship'] != thread['metadata'].get('sponsorship')
                    or ids.get('finsight_research_as_of') != initial_metadata.get('research_as_of')
                    or (initial_metadata.get('research_as_of') or '')[:10] != initial_metadata['sponsorship']['as_of']):
                raise ValueError('private_project_research_configuration_changed')
        api_key = managed or personal_research_key(initial_metadata)
        personal_key = managed is not None or initial_metadata.get("personal_provider_key") or requires_personal_key(initial_metadata.get("owner_id", "local-pilot"))
        if personal_key and load_deepseek_structured_agent_config(root / profile["model_config"]).base_url != "https://api.deepseek.com":
            raise ValueError("personal_key_requires_official_deepseek_endpoint")
        session_environment = dict(os.environ)
        if personal_key:
            # Model clients receive the secret directly. Tool subprocesses must
            # never inherit a user's key or fall back to host image-model billing.
            session_environment.pop("DEEPSEEK_API_KEY", None)

        # The first integrity scan can read several GB. Do not block the native event loop.
        library_path = settings.get('research_library') or session_environment.get('FINSIGHT_RESEARCH_LIBRARY_PATH')
        if library_path and contract_version == 'research_session.v2':
            from sec_agent.research_foundation.research_library import open_library
            await asyncio.to_thread(open_library, library_path)
        phases = create_research_phase_runnables(root=root, settings=settings, profile=profile, case=case,
            contract_version=contract_version, personal_sdk=native, exclude_history=exclude_history,
            reasoning_effort=initial_metadata.get('reasoning_effort'),
            feedback_owner=feedback_thread.get('metadata', {}).get('owner_id', 'local-pilot'),
            thread_id=thread_id, run_id=run_id, api_key=api_key, personal_api_key=bool(personal_key), public_sink=public,
            private_sink=private, run_access_check=correction_gate, read_guidance=read_guidance, studio=studio, execution=execution,
            blocked_model_inputs=tuple(ids.get('finsight_blocked_model_inputs', ())),
            plan_invocation_id=ids.get('finsight_plan_invocation_id'), budget_scope=budget_scope,
            environment={**session_environment, **({'FINSIGHT_RESEARCH_AS_OF': ids['finsight_research_as_of']}
                if ids.get('finsight_research_as_of') else {})})
        from .working_memory_tools import native_memory_scope
        thread = await native.threads.get(thread_id)
        with native_memory_scope(thread.get('metadata', {}).get('owner_id', 'local-pilot'), thread_id):
            yield build_research_session_graph(**phases).compile(name="research_session").with_config({"recursion_limit": 280})
    except Exception as exc:
        from langgraph.errors import GraphInterrupt
        if not isinstance(exc, GraphInterrupt):
            import re
            code = str(exc).split(":", 1)[0]
            code = code if re.fullmatch(r"[a-z_]{3,96}", code) else type(exc).__name__
            # Persist parent/handoff errors too, so starting a later native run
            # does not erase the previous attempt's public failure explanation.
            public({"kind": "stage", "actor": "research", "event": "failure", "status": "error",
                "error_type": type(exc).__name__, "objective": f"运行未完成。系统错误代码：{code}。已产生的候选输出与执行记录保留；这不是模型对失败原因的解释。",
                "recorded_at": datetime.now(timezone.utc).isoformat(), "run_id": run_id})
        raise
    finally:
        await native.http.client.aclose()
