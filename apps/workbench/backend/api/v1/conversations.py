"""Local general-conversation BFF. Native server owns runs and checkpoints."""
from typing import Literal
import asyncio
import inspect
from uuid import UUID, uuid4
from urllib.parse import unquote
import json
import re
import os

from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import StreamingResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from ... import generation_view
from ...application import workspace_index as idx
from .report_sessions import public_run_usage, public_cost_estimate, public_event
from ...application.context_usage import request_context_usage
from ...application.conversation_context import context_status, context_messages
from ...authentication import current_owner
from ... import private_funding
from . import project_work, research_desk as desk
from sec_agent.research_foundation.project_work_sources import public_messages, delivery_issue
from sec_agent.agent_runtime.model_choices import Effort
from sec_agent.agent_runtime.project_sponsorship import FLASH, SponsorshipRequest, public_scope
from sec_agent.agent_runtime.conversation_handoff import public_history, observed_sources

SURFACE = "finsight_general_conversation"
GRAPH = "conversation_session"


def interrupted_reads(state):
    """Carry a failed parallel read step into a NEW question, never execute it.

    The latest native state includes successful pending writes. Starting with
    just user input can discard them. Re-append with their original message
    IDs so add_messages preserves or deduplicates them. Only close gaps in a
    known read-only batch. Approval, write and side-effect recovery stay manual.
    """
    pending = state.get("next")
    if not isinstance(pending, (list, tuple)) or not pending or any(node != "tools" for node in pending):
        return []
    tasks = state.get("tasks") or []
    if not any(t.get("error") for t in tasks) or any(t.get("interrupts") for t in tasks):
        return []
    ms = state["values"]["messages"]
    i = next((i for i in range(len(ms)-1,-1,-1) if ms[i].get("type")!="tool"),None)
    if i is None or ms[i].get("type")!="ai":
        return []
    calls = ms[i].get("tool_calls") or []
    allowed = {"read_public_source","read_company_library","read_statement_rows","read_saved_result",
               "browse_context","read_context_turn","get_research_method","calculate_research_metric",
               "read_project_history","SearchWorkingNotes","ReadWorkingNote","find_related_research",
               "read_project_asset","search_project_assets","read_sec_facts"}
    if not calls or any(t.get("name") not in allowed for t in calls):
        return []
    names = {t.get("id"):t["name"] for t in calls}
    replies = ms[i+1:]
    ids = {m.get("tool_call_id") for m in replies}
    if (len(names)!=len(calls) or not all(names) or len(ids)!=len(replies)
            or any(not m.get("id") or m.get("name")!=names.get(m.get("tool_call_id")) for m in replies)
            or not ids.issubset(names)):
        raise HTTPException(409,"上一轮读取编号无法核对，已保留原记录并停止。")
    return [*replies,*[dict(type="tool",id=str(uuid4()),name=name,tool_call_id=key,status="error",
        content="上一轮只读工具中断，未取得完整回执。此项仅标记缺失，不可作为证据。未重放。")
        for key,name in names.items() if key not in ids]]


class Direction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    text: str = Field(min_length=1, max_length=1000)


class ConversationMessage(BaseModel):
    workbook_access: bool = Field(False, strict=True)
    reasoning_effort: Effort | None = None
    personal_project_id: UUID | None = None
    desk_refs: desk.Refs | None = None
    exclude_research_history: bool = Field(False, strict=True)
    sponsorship: SponsorshipRequest | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=16000)
    model: Literal["deepseek-v4-flash", "deepseek-v4-pro"] = "deepseek-v4-flash"
    permission_mode: Literal["request_standard", "approve_for_me", "full_access"] = "request_standard"
    harness: Literal['native','hermes'] = 'native'


class ConversationDraft(BaseModel):
    workbook_access: bool = Field(False, strict=True)
    reasoning_effort: Effort | None = None
    personal_project_id: UUID | None = None
    desk_refs: desk.Refs | None = None
    exclude_research_history: bool = Field(False, strict=True)
    sponsorship: SponsorshipRequest | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="新对话", min_length=1, max_length=80)
    harness: Literal['native','hermes'] = 'native'
    asset_context_id: UUID | None = None


class ConversationHandoff(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    checkpoint_id: UUID
    note: str = Field(min_length=1, max_length=2000)


class ConversationApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint_id: UUID
    interrupt_id: str = Field(min_length=1, max_length=100)
    decisions: list[Literal["approve", "reject"]] = Field(min_length=1, max_length=12)


class AssetDiscussionHandoff(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    checkpoint_id: UUID
    question: str = Field(min_length=10, max_length=4000)


def pending_approvals(state):
    return [{"id": item["id"], "value": item["value"]}
        for task in state.get("tasks", []) for item in task.get("interrupts", [])
        if isinstance(item.get("value"), dict) and item["value"].get("action_requests")]


def public_message_delta(data):
    """Native messages-tuple projection: assistant text only, never reasoning/tools."""
    if not isinstance(data, list) or len(data) != 2 or not isinstance(data[0], dict):
        return None
    chunk = data[0]
    if chunk.get("type") not in {"AIMessageChunk", "ai"} or not chunk.get("id"):
        return None
    content = chunk.get("content", "")
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return {"id": chunk["id"], "text": content} if isinstance(content, str) and content else None


async def conversation_key_binding(metadata, current_owner_id):
    from sec_agent.agent_runtime.personal_research_keys import ResearchKeys, requires_personal_key
    owner = metadata.get("owner_id", "local-pilot")
    if owner != current_owner_id:
        raise HTTPException(404, "对话不存在")
    store = ResearchKeys.configured()
    configured = bool(store and await run_in_threadpool(store.contains, owner))
    required = requires_personal_key(owner) or metadata.get("personal_provider_key") or configured
    if metadata.get("harness") == "hermes" and required:
        raise HTTPException(409, "Hermes 尚不支持个人密钥，请使用当前 Agent 新建对话")
    if required and not configured:
        raise HTTPException(409, "请先在对话页的“个人模型密钥”中保存自己的 DeepSeek API Key")
    return {"personal_provider_key": True} if required else {}


async def bind_conversation_run(service, thread, owner):
    metadata = thread["metadata"]
    if metadata.get("surface") != SURFACE or metadata.get("graph") != GRAPH:
        raise HTTPException(404, "对话不存在")
    if metadata.get('sponsorship'):
        if metadata.get('owner_id') != owner:
            raise HTTPException(404, '对话不存在')
        await private_funding.ensure(thread)
        return
    binding = await conversation_key_binding(metadata, owner)
    if binding and not metadata.get("personal_provider_key"):
        await service.sdk.threads.update(str(thread["thread_id"]), metadata=binding)


def set_history_scope(metadata, body: ConversationMessage | ConversationDraft):
    if body.workbook_access:
        if (not body.personal_project_id or body.exclude_research_history or body.harness != "native"
                or getattr(body, "asset_context_id", None)
                or (body.sponsorship and body.sponsorship.preferred_execution_id)):
            raise HTTPException(409, "工作簿授权仅限允许项目历史的新项目会话。")
        from datetime import datetime, timezone
        metadata["workbook_scope"] = dict(project=str(body.personal_project_id),
                                           before=datetime.now(timezone.utc).isoformat())
    if not body.exclude_research_history:
        return
    if (body.harness != 'native' or getattr(body, 'asset_context_id', None)
            or (body.sponsorship and body.sponsorship.preferred_execution_id)):
        raise HTTPException(409, '不查历史研究时，请从空白的当前 Agent 对话开始，不带入前题或资料交接。')
    metadata['exclude_research_history'] = True


def require_handoff_allowed(thread):
    if thread.get('metadata', {}).get('exclude_research_history'):
        raise HTTPException(409, '本对话已关闭历史研究，不能通过交接在新窗口重新开放。请新建空白对话。')


def verify_created_scope(thread, body):
    if body.exclude_research_history and thread.get('metadata', {}).get('exclude_research_history') is not True:
        raise HTTPException(409, '无法确认新对话的历史限制，未启动模型。请勿继续使用该草稿。')


def build_conversations_router(service):
    router = APIRouter(prefix="/conversations")
    def browser_write(request):
        if request.headers.get("x-workbench-request") != "1":
            raise HTTPException(403, "缺少本地工作台请求标识")
    def checked(thread, request):
        metadata = thread.get("metadata", {})
        if (metadata.get("surface") != SURFACE or metadata.get("graph") != GRAPH
                or metadata.get("owner_id", "local-pilot") != current_owner(request)):
            raise HTTPException(404, "对话不存在")
        return thread
    async def owned(thread_id, request):
        return checked(await service.sdk.threads.get(str(thread_id)), request)

    async def owned_header(thread_id, request):
        # Older SDK adapters may only implement get. Never fall back after a denial.
        search = getattr(service.sdk.threads, "search", None)
        if not search or "select" not in inspect.signature(search).parameters:
            return await owned(thread_id, request)
        rows = await search(ids=[str(thread_id)], limit=1, select=["thread_id", "metadata", "status"])
        if len(rows) != 1 or str(rows[0].get("thread_id")) != str(thread_id):
            raise HTTPException(404, "对话不存在")
        return checked(rows[0], request)

    from ...application.reader_evidence import install, audit_reads
    install(router, service, chat=True, owned=owned_header)

    async def invoke(thread_id, body, owner):
        if not service.research_profile:
            raise HTTPException(503, "本部署未启用模型运行")
        thread=await service.sdk.threads.get(str(thread_id))
        scope = public_scope(thread['metadata'])
        if body.personal_project_id and str(body.personal_project_id) != await project_work.current(service, owner, thread_id):
            raise HTTPException(409, '请从会话归属中调整个人项目。')
        if body.workbook_access and not thread["metadata"].get("workbook_scope"):
            raise HTTPException(409, "工作簿授权在创建时固定，请新建会话。")
        if ('exclude_research_history' in body.model_fields_set and
                body.exclude_research_history != thread['metadata'].get('exclude_research_history', False)):
            raise HTTPException(409, '历史研究范围在新建时固定。需要更改时，请新建空白对话。')
        if body.reasoning_effort is not None and body.reasoning_effort != private_funding.effort(thread['metadata']):
            raise HTTPException(409, '本对话已固定思考强度，请新建对话切换。')
        proposed = body.sponsorship.model_dump(mode='json', exclude={'session_limit_micros'}, exclude_none=True) if body.sponsorship else {}
        if scope and proposed.get('reasoning_effort') == 'default':
            from sec_agent.agent_runtime.model_choices import effort_for
            proposed['reasoning_effort'] = effort_for(scope['model'], 'default')
        if body.sponsorship and (not scope or any(scope[k] != v for k, v in proposed.items())):
            raise HTTPException(409, '不能在已有对话中切换资助项目，请新建对话。')
        if scope and (body.model not in ('deepseek-v4-flash', scope['model']) or body.harness != 'native'):
            raise HTTPException(409, '组织资助需沿用本对话的模型和原生执行方式。')
        await bind_conversation_run(service, thread, owner)
        if thread.get('metadata', {}).get('asset_context'):
            if thread['metadata'].get('asset_context_status') != 'ready':
                raise HTTPException(409, '资产资料尚未准备完成，不能启动模型')
            from sec_agent.research_foundation.project_asset_access import require_task_assets, ProjectAssetUnavailable
            try: await run_in_threadpool(require_task_assets, service.attachment_store, thread_id)
            except ProjectAssetUnavailable as exc: raise HTTPException(409, str(exc)) from None
        harness=thread.get('metadata',{}).get('harness','native')
        from ...application.asset_conversation import submission_context
        asset_input = await run_in_threadpool(submission_context, service, thread)
        saved=thread['metadata'].get('desk_selection')
        if saved and body.desk_refs is None and not await service.sdk.runs.list(str(thread_id),limit=1):
            picked=await desk.verified(service,thread,saved)
        else:
            picked=await desk.selection(service,owner,None,thread['metadata'],body.desk_refs,thread_id)
        # An explicit one-turn source restriction follows the run through approval
        # resumes. It cannot add tools or relax the permanent history boundary.
        if body.message.lstrip().startswith('【仅用本对话和公开资料】'):
            if (picked.get('refs') or harness != 'native' or any(thread['metadata'].get(k)
                    for k in ('asset_context', 'working_note_target', 'handoff'))):
                raise HTTPException(409, '本轮限定仅用对话和公开资料，不能同时带入项目选材、交接或指定底稿。')
            asset_input['finsight_dialogue_and_public_only'] = True
        else:
            asset_input['finsight_dialogue_and_public_only'] = False
        message_id=str(uuid4())
        asset_input=dict(asset_input,finsight_desk=picked)
        recovered = []
        if harness == "native" and thread.get("status") == "error":
            recovered = interrupted_reads(await service.sdk.threads.get_state(str(thread_id)))
        return await service.sdk.runs.create(str(thread_id), GRAPH,
            input={"messages": [*recovered,{"role": "user", "content": body.message, "id":message_id}]},
            config={"configurable": {"conversation_model": scope['model'] if scope else body.model, "permission_mode": body.permission_mode,'conversation_harness':harness, **asset_input}},
            stream_mode=["custom", "messages-tuple"], stream_resumable=True, multitask_strategy="reject",
            metadata={"surface": SURFACE, "request_message": body.message, "request_message_id":message_id,"desk_refs":picked.get("refs",[]), "model": scope['model'] if scope else body.model, "permission_mode": body.permission_mode, 'asset_input': asset_input})
    from .working_notes import WorkingNoteRevision, revise_working_note
    @router.post('/{thread_id}/working-notes/revise')
    async def revise_note(thread_id: UUID, body: WorkingNoteRevision, request: Request):
        browser_write(request)
        thread = await owned(thread_id,request)
        if thread.get('metadata', {}).get('sponsorship'):
            raise HTTPException(409, '独立修订会另开个人付费对话。请在原会话内说明修改意见，沿用当前资助。')
        if thread.get('status') == 'busy':
            raise HTTPException(409,'当前运行尚未完成，请等待或停止后再修订底稿')
        target=thread.get('metadata',{}).get('working_note_target')
        if target:
            parent=await service.sdk.threads.get(target['workspace'])
            if parent.get('metadata',{}).get('owner_id','local-pilot')!=current_owner(request):
                raise HTTPException(404,'底稿不存在')
            thread_id=target['workspace']
        return await revise_working_note(service,thread_id,current_owner(request),body,
            personal_provider_key=bool(thread.get('metadata',{}).get('personal_provider_key')))
    @router.get("")
    async def list_conversations(request: Request, offset:int=Query(0,ge=0), limit:int=Query(100,ge=1,le=100)):
        owner = current_owner(request)
        filters = {"surface": SURFACE, **({"owner_id": owner} if owner != "local-pilot" else {})}
        search = service.sdk.threads.search
        options = {"offset": offset} if offset else {}
        if "select" in inspect.signature(search).parameters:
            options["select"] = ["thread_id", "metadata", "status"]
        threads = await search(metadata=filters, limit=limit, **options)
        assigned = await run_in_threadpool(project_work.assignments,service,owner)
        threads = [t for t in threads if t.get("metadata", {}).get("owner_id", "local-pilot") == owner]
        return [{"thread_id": t["thread_id"], "title": t.get("metadata", {}).get("title"), "status": t.get("status"),
                 'personal_project_id':assigned.get(str(t['thread_id'])) or None,
                 'harness':t.get('metadata',{}).get('harness','native'),
                 'asset_project_id': next(iter(t.get('metadata', {}).get('asset_context', {}).get('refs', [])), {}).get('project_id')}
                for t in threads]

    from sec_agent.research_foundation.task_asset_updates import TaskAssetUpdates, AssetUpdateRequest

    async def asset_thread(thread_id, request):
        thread = await owned(thread_id, request)
        if not getattr(service, 'attachment_store', None) or thread.get('metadata', {}).get('asset_context_status') != 'ready':
            raise HTTPException(409, '此对话没有就绪的资产交接')
        return thread

    @router.get('/{thread_id}/asset-updates')
    async def asset_updates(thread_id: UUID, request: Request):
        thread = await asset_thread(thread_id, request)
        from ...application.task_asset_updates import update_status
        return await run_in_threadpool(update_status, service.attachment_store.root, current_owner(request), thread_id, thread['metadata'])

    @router.post('/{thread_id}/asset-updates')
    async def prepare_asset_update(thread_id: UUID, body: AssetUpdateRequest, request: Request):
        browser_write(request)
        thread = await asset_thread(thread_id, request)
        try:
            result = await run_in_threadpool(TaskAssetUpdates(service.attachment_store.root).prepare,
                current_owner(request), thread_id, thread['metadata'], body)
        except KeyError:
            raise HTTPException(404, '资产或版本不存在') from None
        except (ValueError, OSError):
            raise HTTPException(409, '资料准备未确认完成，请刷新检查版本、权限及更新记录；不会自动重试') from None
        return {'revision': result['revision'], 'state': result['state']}

    @router.post('/{thread_id}/asset-updates/{revision}/abandon')
    async def abandon_asset_update(thread_id: UUID, revision: int, request: Request):
        browser_write(request)
        await asset_thread(thread_id, request)
        try:
            await run_in_threadpool(TaskAssetUpdates(service.attachment_store.root).abandon_preparation, thread_id, revision)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {'state': 'abandoned'}

    @router.post('/{thread_id}/research-context')
    async def research_context(thread_id: UUID, body: AssetDiscussionHandoff, request: Request):
        browser_write(request)
        thread = await asset_thread(thread_id, request)
        state = await service.sdk.threads.get_state(str(thread_id))
        if thread.get('status') == 'busy' or pending_approvals(state):
            raise HTTPException(409, '请先结束本轮并处理待批准操作')
        if (state.get('checkpoint') or {}).get('checkpoint_id') != str(body.checkpoint_id):
            raise HTTPException(409, '讨论已变化，请刷新核对交接版本')
        from ...application.asset_conversation import discussion_context
        try:
            return await run_in_threadpool(discussion_context, service, current_owner(request),
                {**thread, 'thread_id': str(thread_id)}, state, body.question)
        except (ValueError, KeyError, OSError):
            raise HTTPException(409, '交接未完成，请检查来源权限、项目容量与讨论范围；原对话保留，不会截断或启动研究') from None
    @router.post("")
    async def create(body: ConversationMessage, request: Request):
        return await create_session(body, request)

    async def create_session(body: ConversationMessage, request: Request, catalog=None):
        browser_write(request)
        await project_work.validate_target(service,current_owner(request),body.personal_project_id,supported=body.harness=='native')
        if not service.research_profile:
            raise HTTPException(503, "本部署未启用模型运行")
        if body.harness=='hermes' and not os.environ.get('FINSIGHT_HERMES_URL'):
            raise HTTPException(503,'本部署尚未连接 Hermes')
        metadata = {"surface": SURFACE, "graph": GRAPH, "title": body.message[:80], "owner_id": current_owner(request), "harness":body.harness}
        set_history_scope(metadata, body)
        if catalog and body.workbook_access:
            metadata["workbook_scope"]["before"] = catalog["before"]
        if catalog and not body.exclude_research_history:
            metadata["cycle_catalog"] = catalog
        if body.sponsorship and body.model not in ('deepseek-v4-flash', body.sponsorship.model):
            raise HTTPException(409, '所选模型与资助请求不一致。')
        private_funding.bind_effort(metadata, body)
        creation = await private_funding.bind(metadata, body.sponsorship)
        if not body.sponsorship:
            metadata.update(await conversation_key_binding(metadata, current_owner(request)))
        # Validate the actual deployed graph before creating a paid-capable thread.
        await service.sdk.assistants.get_graph(GRAPH)
        if body.desk_refs:
            metadata['desk_selection']=await desk.selection(service,current_owner(request),body.personal_project_id,metadata,body.desk_refs)
        thread = await service.sdk.threads.create(metadata=metadata, **creation)
        desk.require_created(thread,metadata)
        private_funding.verify_selection(metadata, thread)
        verify_created_scope(thread, body)
        await project_work.bind(service,current_owner(request),body.personal_project_id,thread['thread_id'])
        run = await invoke(thread["thread_id"], body, current_owner(request))
        return {"thread_id": thread["thread_id"], "run_id": run["run_id"]}
    @router.post("/drafts")
    async def draft(body: ConversationDraft, request: Request):
        browser_write(request)
        if body.harness=='hermes':
            raise HTTPException(422,'Hermes 工作底稿试用尚不支持上传资料，请直接发送消息或选择当前 Agent')
        metadata={"surface": SURFACE, "graph": GRAPH, "title": body.title, "owner_id": current_owner(request),'harness':body.harness}
        set_history_scope(metadata, body)
        if body.asset_context_id:
            from ...application.asset_handoff import load_asset_context, copy_context_materials
            context = await run_in_threadpool(load_asset_context, service, current_owner(request), body.asset_context_id)
            metadata.update(asset_context=context, asset_context_status='preparing')
        await project_work.validate_target(service,current_owner(request),body.personal_project_id,
            other=context['refs'][0]['project_id'] if body.asset_context_id else None)
        private_funding.bind_effort(metadata, body)
        creation = await private_funding.bind(metadata, body.sponsorship, draft=True)
        if body.desk_refs:
            metadata['desk_selection']=await desk.selection(service,current_owner(request),body.personal_project_id,metadata,body.desk_refs)
        thread = await service.sdk.threads.create(metadata=metadata, **creation)
        desk.require_created(thread,metadata)
        private_funding.verify_selection(metadata, thread)
        verify_created_scope(thread, body)
        if not body.asset_context_id:
            await project_work.bind(service,current_owner(request),body.personal_project_id,thread['thread_id'])
        if body.asset_context_id:
            try:
                financial = await run_in_threadpool(copy_context_materials, service, current_owner(request), context, thread['thread_id'])
                from sec_agent.research_foundation.project_library import ProjectLibrary
                await run_in_threadpool(ProjectLibrary(service.attachment_store.root.parent / 'project-library').assign_new_thread,
                    current_owner(request), context['refs'][0]['project_id'], thread['thread_id'])
                await service.sdk.threads.update(thread['thread_id'], metadata={'asset_context_status': 'ready', **({'project_financial_data': financial} if financial else {})})
            except Exception:
                raise HTTPException(409, f"对话草稿 {thread['thread_id']} 已保留，资料准备尚未确认完成；未调用模型，请先检查草稿。") from None
        return {"thread_id": thread["thread_id"], "model_calls": 0}
    @router.post("/{thread_id}/attachments")
    async def upload(thread_id: UUID, request: Request):
        browser_write(request)
        thread = await owned(thread_id, request)
        if thread.get('metadata',{}).get('harness')=='hermes':
            raise HTTPException(422,'Hermes 工作底稿试用尚不支持读取上传资料')
        if thread.get("status") == "busy":
            raise HTTPException(409, "请等待本轮完成后再补充资料")
        if service.attachment_store is None:
            raise HTTPException(503, "本部署未配置对话资料存储")
        from sec_agent.research_foundation.task_attachments import MAX_BYTES
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "单文件上限20MiB")
            body.extend(chunk)
        try:
            return await run_in_threadpool(service.attachment_store.add, thread_id,
                unquote(request.headers.get("x-filename", "")), bytes(body))
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            raise HTTPException(422, "文件解析失败；未启动模型，请检查格式或文件内容") from None
    @router.post("/{thread_id}/messages")
    async def message(thread_id: UUID, body: ConversationMessage, request: Request):
        browser_write(request)
        thread = await owned(thread_id, request)
        if thread.get("status") == "busy":
            raise HTTPException(409, "当前轮次仍在运行，请等待或停止后再发送")
        state = await service.sdk.threads.get_state(str(thread_id))
        if any(t.get("interrupts") for t in state.get("tasks", [])):
            raise HTTPException(409, "请先处理当前等待批准的操作")
        run = await invoke(thread_id, body, current_owner(request))
        return {"thread_id": str(thread_id), "run_id": run["run_id"]}
    @router.post("/{thread_id}/approvals")
    async def approve(thread_id: UUID, body: ConversationApproval, request: Request):
        browser_write(request)
        thread = await owned(thread_id, request)
        if thread.get("status") == "busy":
            raise HTTPException(409, "本轮已在运行，请刷新操作状态")
        state = await service.sdk.threads.get_state(str(thread_id))
        pending = next((item for item in pending_approvals(state) if item["id"] == body.interrupt_id), None)
        if (state.get("checkpoint") or {}).get("checkpoint_id") != str(body.checkpoint_id) or not pending:
            raise HTTPException(409, "待批准操作已变化或已处理，请刷新后核对")
        if len(body.decisions) != len(pending["value"]["action_requests"]):
            raise HTTPException(422, "每个待执行动作都需要明确的决定")
        sources = observed_sources(state)
        for action, decision in zip(pending["value"]["action_requests"], body.decisions):
            if decision == "approve" and action.get("name") == "save_sources_to_knowledge":
                ids = action.get("args", {}).get("source_ids")
                if not isinstance(ids, list) or not ids or any(not isinstance(key, str) or key not in sources for key in ids):
                    raise HTTPException(422, "待保存来源不在本对话已读凭证中；请拒绝后让模型修正，不会猜测编号")
        runs = await service.sdk.runs.list(str(thread_id), limit=1)
        # Agent Server can complete a run successfully at an intentional graph
        # interrupt. The current thread/checkpoint/action is the approval gate.
        if thread.get("status") != "interrupted" or not runs or runs[0]["status"] not in {"interrupted", "success"}:
            raise HTTPException(409, "原运行当前不在等待批准状态")
        previous = runs[0].get("metadata", {})
        await bind_conversation_run(service, thread, current_owner(request))
        selected = ConversationMessage(message="批准恢复", model=('deepseek-v4-flash' if thread['metadata'].get('sponsorship') else previous["model"]), permission_mode=previous["permission_mode"])
        await desk.verified(service,thread,previous.get('asset_input',{}).get('finsight_desk'))
        run = await service.sdk.runs.create(str(thread_id), GRAPH,
            command={"resume": {body.interrupt_id: {"decisions": [{"type": d} for d in body.decisions]}}},
            config={"configurable": {"conversation_model": thread['metadata']['sponsorship'].get('model', FLASH) if thread['metadata'].get('sponsorship') else selected.model, "permission_mode": selected.permission_mode, **previous.get('asset_input', {})}},
            stream_mode=["custom", "messages-tuple"], stream_resumable=True, multitask_strategy="reject",
            metadata={"surface": SURFACE, "desk_refs":previous.get("desk_refs",[]),"request_message_id":previous.get("request_message_id"),"model": (public_scope(thread['metadata']) or {}).get('model', selected.model), "permission_mode": selected.permission_mode,
                'asset_input': previous.get('asset_input', {}),
                "approval": {"checkpoint_id": str(body.checkpoint_id), "interrupt_id": body.interrupt_id, "decisions": body.decisions}})
        return {"thread_id": str(thread_id), "run_id": run["run_id"]}
    @router.get("/{thread_id}/handoff-preview")
    async def handoff_preview(thread_id: UUID, request: Request):
        thread = await owned(thread_id, request)
        require_handoff_allowed(thread)
        if thread.get("status") == "busy":
            raise HTTPException(409, "本轮运行中，请先等待完成或停止再交接")
        state = await service.sdk.threads.get_state(str(thread_id))
        if not (state.get("checkpoint") or {}).get("checkpoint_id"):
            raise HTTPException(409, "当前没有可交接的已保存对话")
        messages = public_history(state)
        return {"source_thread": str(thread_id), "title": thread.get("metadata", {}).get("title"),
            "checkpoint_id": state["checkpoint"]["checkpoint_id"], "message_count": len(messages),
            "evidence_count": len(observed_sources(state)), "status": thread.get("status"),
            "latest_user_request": next((m["content"][:2000] for m in reversed(messages) if m["role"] == "user"), ""),
            "notice": "新窗口按需读取这个固定版本的公开对话和原始工具凭证；不复制全部历史，不把摘要或旧回答当已核实事实。上传资料按交接时目录从旧窗口只读回读，之后新增的文件不自动纳入。"}
    @router.post("/{thread_id}/handoff")
    async def handoff(thread_id: UUID, body: ConversationHandoff, request: Request):
        browser_write(request)
        source = await owned(thread_id, request)
        require_handoff_allowed(source)
        if source.get("status") == "busy":
            raise HTTPException(409, "请先等待本轮完成或停止")
        state = await service.sdk.threads.get_state(str(thread_id))
        if (state.get("checkpoint") or {}).get("checkpoint_id") != str(body.checkpoint_id):
            raise HTTPException(409, "对话已变化，请重新查看交接内容")
        if any(t.get("interrupts") for t in state.get("tasks", [])):
            raise HTTPException(409, "请先处理待批准的操作；新窗口不会继承待执行授权")
        metadata = source.get("metadata", {})
        from sec_agent.agent_runtime.working_memory_tools import memory_enabled, memory_for
        notes, memory_notice = [], None
        if memory_enabled():
            import sqlite3
            try:
                notes = await run_in_threadpool(lambda: memory_for({}, "handoff", owner=current_owner(request),
                    workspace=str(thread_id)).manifest())
            except (OSError, sqlite3.Error):
                memory_notice = "工作底稿索引暂不可读取，未纳入本次交接；原底稿未删除。"
        attachments = await run_in_threadpool(service.attachment_store.list,str(thread_id)) if getattr(service,'attachment_store',None) else []
        target_meta = {"surface": SURFACE, "graph": GRAPH,
            "owner_id": metadata.get("owner_id", "local-pilot"),
            **({"personal_provider_key": True} if metadata.get("personal_provider_key") else {}),
            "title": ("接续 · " + (metadata.get("title") or "对话"))[:80],
            "handoff": {"source_thread": str(thread_id), "checkpoint_id": str(body.checkpoint_id), "note": body.note,
                        **({"working_notes": notes} if notes else {}),
                        **({'attachments':attachments} if attachments else {}),
                        **({"working_memory_notice": memory_notice} if memory_notice else {})}}
        creation = {}
        if metadata.get('reasoning_effort'):
            target_meta['reasoning_effort'] = metadata['reasoning_effort']
        if scope := public_scope(metadata):
            creation = await private_funding.bind(target_meta, SponsorshipRequest(
                project_id=scope['project_id'], model=scope['model'], reasoning_effort=scope['reasoning_effort'], preferred_execution_id=scope['preferred_execution_id']), draft=True)
        target = await service.sdk.threads.create(metadata=target_meta, **creation)
        private_funding.verify_selection(target_meta, target)
        return {"thread_id": target["thread_id"], "model_calls": 0,
                **({"working_notes_count": len(notes)} if notes else {}),
                **({"notice": memory_notice} if memory_notice else {})}
    @router.get("/{thread_id}/context")
    async def browse_memory(thread_id: UUID, request: Request, region: Literal['conversation','numbers','sources']='conversation', query: str='', offset: int=0):
        await owned(thread_id, request)
        from sec_agent.agent_runtime.context_navigation import browse_checkpoint
        from langchain_core.tools import ToolException
        state = await service.sdk.threads.get_state(str(thread_id))
        try:
            return browse_checkpoint(context_messages(state),region,query,offset)
        except ToolException as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.get("/{thread_id}/context/read")
    async def read_memory(thread_id: UUID, request: Request, key: str, region: Literal['conversation','numbers','sources']='conversation', offset: int=0):
        await owned(thread_id, request)
        from sec_agent.agent_runtime.context_navigation import read_checkpoint_turn, checkpoint_index
        from sec_agent.agent_runtime.conversation_tools import conversation_tools
        from langchain_core.tools import ToolException
        from types import SimpleNamespace
        messages = context_messages(await service.sdk.threads.get_state(str(thread_id)))
        try:
            if region=='conversation':
                return read_checkpoint_turn(messages,key,offset)
            rows = checkpoint_index(messages)
            if not any(r['region']==region and r['key']==key and r.get('read_tool')=='read_saved_result' for r in rows):
                raise ToolException('本分区没有这条可读原始凭证')
            reader = next(g.tool for g in conversation_tools(thread_id=str(thread_id)) if g.tool.name=='read_saved_result')
            result = reader.func(tool_call_id=key,runtime=SimpleNamespace(state={'messages':messages}),offset=offset)
            return {**result,'text':result['content']}
        except ToolException as exc:
            raise HTTPException(404,str(exc)) from exc

    def read_run_activity(thread_id, runs, hermes):
        events, public_runs = [], []
        results = audit_reads.map(
            lambda run: public_run_usage(service.audit_root, thread_id, run["run_id"]), runs)
        for run, (activity, usage) in zip(runs, results):
            events.extend(activity)
            public_runs.append({"run_id": run["run_id"], "status": run["status"], "created_at": run.get("created_at"),
                # Hermes owns its individual call receipts. This sink contains
                # stage events only; absence of native calls is not zero usage.
                "usage": None if hermes else usage, "context_usage": request_context_usage(activity),
                "cost_estimate": None if hermes else public_cost_estimate(activity)})
            metadata=run.get('metadata') or {}
            public_runs[-1].update(request_message=metadata.get('request_message'),
                                   request_message_id=metadata.get('request_message_id'),
                                   desk_refs=metadata.get('desk_refs',[]))
        return events, public_runs

    def projection(state, thread):
        approvals = pending_approvals(state)
        return {
            "context_memory": context_status(
                state, thread.get("metadata", {}).get("harness", "native")
            ),
            "messages": public_messages(state),
            "checkpoint_id": (state.get("checkpoint") or {}).get("checkpoint_id"),
            "approvals": approvals,
            "approval_sources": {
                key: {
                    "title": item.get("title")
                    or " / ".join(
                        str(item[k])
                        for k in ("ticker", "metric_id", "period_end", "unit")
                        if item.get(k)
                    )
                    or "已读来源",
                    "preview": str(
                        item.get("passage")
                        or item.get("value_decimal")
                        or item.get("expression")
                        or ""
                    )[:1200],
                    "source_url": item.get("source_url")
                    or next(iter(item.get("citation_urls") or []), None),
                    "source_role": item.get("source_role") or item.get("result_state"),
                    "unit": item.get("unit"),
                    "period_start": item.get("period_start"),
                    "period_end": item.get("period_end"),
                    "accession_numbers": item.get("accession_numbers", []),
                }
                for key, item in (observed_sources(state) if approvals else {}).items()
                if any(
                    key in action.get("args", {}).get("source_ids", [])
                    for pending in approvals
                    for action in pending["value"]["action_requests"]
                    if action.get("name") == "save_sources_to_knowledge"
                    and isinstance(action.get("args", {}).get("source_ids"), list)
                )
            },
        }

    @router.get("/{thread_id}")
    async def get_conversation(
        thread_id: UUID,
        request: Request,
        response: Response,
        view: Literal["full", "latest", "turn", "run"] = "full",
        run_id: UUID | None = None,
        turn_index: int | None = None,
        snapshot: str | None = None,
    ):
        from ...application.reader_evidence import authorize

        response.headers["Cache-Control"] = "private, no-store"
        thread = await owned_header(thread_id, request)
        tid = str(thread_id)
        owner = current_owner(request)
        project = await project_work.current(service, owner, thread_id)
        index = idx.Index(owner)

        async def check_access(row):
            try:
                await authorize(service, row)
            except HTTPException:
                idx.discard(owner, [tid])
                raise

        if view != "full":
            await check_access(thread)

        async def load():
            state = await service.sdk.threads.get_state(tid)
            result = await run_in_threadpool(projection, state, thread)
            if project and not thread.get("metadata", {}).get("exclude_research_history"):
                from ...application.workbook_evidence import attach_workbooks
                from sec_agent.research_foundation.conversation_judgments import attach_judgments
                if view == "full":
                    await check_access(thread)
                await run_in_threadpool(attach_workbooks, state.get("values", {}).get("messages", []),
                                        result["messages"], thread["metadata"], str(project))
                await run_in_threadpool(attach_judgments, state.get("values", {}).get("messages", []),
                                        result["messages"], project)
            return result

        projected, runs = await asyncio.gather(
            index.chat(dict(thread, judgment_project=project), load, turn_index if view == "turn" else None)
            if view != "full"
            else load(),
            idx.run_headers(service.sdk.runs, tid)
            if view != "full"
            else service.sdk.runs.list(tid, limit=100),
        )
        hermes = thread.get("metadata", {}).get("harness") == "hermes"
        revision = None
        if view == "full":
            events, public_runs = await run_in_threadpool(
                read_run_activity, thread_id, runs, hermes
            )
        else:
            events, public_runs, revision = await run_in_threadpool(
                idx.activity,
                index,
                service.audit_root,
                tid,
                projected["messages"],
                runs,
                turn_index if view == "turn" else None,
                lambda run: read_run_activity(thread_id, [run], hermes),
                str(run_id) if view == "run" else None,
            )
        await generation_view.details(service, thread_id, thread, runs, events)
        desk.order(events)
        result = await run_in_threadpool(
            present_conversation,
            thread_id,
            thread,
            projected,
            runs,
            events,
            public_runs,
            project,
        )
        if view != "full":
            fresh = await owned_header(thread_id, request)
            await check_access(fresh)
            if fresh != thread or project != await project_work.current(
                service, owner, thread_id
            ):
                raise HTTPException(409, "会话或项目已变化，请刷新。")
            await index.finish()
        from sec_agent.research_foundation.research_outline import present
        return await run_in_threadpool(
            lambda: present(idx.conversation(result, view, turn_index, snapshot, revision, str(run_id)))
        )

    def present_conversation(
        thread_id, thread, projected, runs, events, public_runs, project
    ):
        directions = direction_store(thread_id, thread)
        asset_context = thread.get("metadata", {}).get("asset_context")
        attachment_store = getattr(service, "attachment_store", None)
        if asset_context and attachment_store:
            from sec_agent.research_foundation.task_asset_updates import TaskAssetView

            attachment_store = TaskAssetView(
                attachment_store.root, thread_id, validate=False
            )
            if attachment_store.binding:
                asset_context = attachment_store.binding["body"]["context"]
        return {
            "thread_id": str(thread_id),
            "title": thread.get("metadata", {}).get("title"),
            "status": thread.get("status"),
            "desk_refs": (thread.get("metadata", {}).get("desk_selection") or {}).get(
                "refs", []
            ),
            "asset_input": runs[0].get("metadata", {}).get("asset_input")
            if runs
            else None,
            "asset_context": asset_context,
            "asset_context_status": thread.get("metadata", {}).get(
                "asset_context_status"
            ),
            "harness": thread.get("metadata", {}).get("harness", "native"),
            "reasoning_effort": private_funding.effort(thread.get("metadata", {})),
            "sponsorship": public_scope(thread.get("metadata", {})),
            "exclude_research_history": thread.get("metadata", {}).get(
                "exclude_research_history"
            )
            is True,
            "personal_project_id": project,
            **projected,
            "events": events,
            "runs": public_runs,
            "directions": directions.read() if directions else None,
            "attachments": attachment_store.list(thread_id) if attachment_store else [],
            "handoff": thread.get("metadata", {}).get("handoff"),
            "permissions_notice": "资料和财务快照只读。部署启用隔离Python时，请求标准逐次批准；代我批准/完全访问仅在空白临时容器内执行。各档均未开放用户原文件、宿主终端或服务器写入。",
        }

    def direction_store(thread_id, thread):
        metadata = thread.get("metadata", {})
        if metadata.get("harness", "native") != "native":
            return None
        from sec_agent.agent_runtime.conversation_steering import RunDirections
        return RunDirections.configured(metadata.get("owner_id", "local-pilot"), thread_id)

    async def direction_access(thread_id, request):
        from ...application.reader_evidence import authorize
        thread = await owned_header(thread_id, request)
        await authorize(service, thread)
        store = await run_in_threadpool(direction_store, thread_id, thread)
        if not store:
            raise HTTPException(409, "当前执行方式不支持中途补充")
        return store

    @router.get("/{thread_id}/runs/{run_id}/directions")
    async def direction_status(thread_id: UUID, run_id: UUID, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        store = await direction_access(thread_id, request)
        return await run_in_threadpool(store.read, str(run_id))

    @router.post("/{thread_id}/runs/{run_id}/directions")
    async def direct(thread_id: UUID, run_id: UUID, body: Direction, request: Request):
        browser_write(request)
        store = await direction_access(thread_id, request)
        runs = await service.sdk.runs.list(str(thread_id), limit=10)
        if not any(str(r["run_id"]) == str(run_id) and r["status"] in ("pending", "running")
                   for r in runs):
            raise HTTPException(409, "本轮已经结束，补充内容仍在输入框，可作为追问发送。")
        try:
            return await run_in_threadpool(store.submit, str(run_id), str(body.id), body.text)
        except ValueError as exc:
            if str(exc) == "direction_limit":
                raise HTTPException(409, "本轮已有 5 条补充，请在下一轮继续。") from None
            raise HTTPException(422, "请核对补充内容，最多 1000 字。") from None

    @router.post("/{thread_id}/stop")
    async def stop(thread_id: UUID, request: Request):
        browser_write(request)
        await owned(thread_id, request)
        runs = await service.sdk.runs.list(str(thread_id), limit=100)
        for run in runs:
            if run["status"] in {"pending", "running"}:
                await service.sdk.runs.cancel(str(thread_id), run["run_id"], action="interrupt")
        return {"status": "interrupt_requested"}
    @router.get("/{thread_id}/messages/{message_id}/export/{format}")
    async def export_answer(thread_id: UUID, message_id: str, format: Literal["md", "pdf", "docx"], checkpoint_id: UUID, request: Request):
        thread = await owned(thread_id, request)
        state = await service.sdk.threads.get_state(str(thread_id), checkpoint={"checkpoint_id": str(checkpoint_id), "checkpoint_ns": ""})
        messages = state.get("values", {}).get("messages", [])
        index = next((i for i, m in enumerate(messages) if m.get("id") == message_id), None)
        if index is None:
            raise HTTPException(404, "这个保存版本中没有该回答")
        chosen = public_messages({"values": {"messages": [messages[index]]}})
        if not chosen or not chosen[0]["final_answer"]:
            raise HTTPException(409, "请选择一条已保存的完整回答，不能导出工具活动或私有推理")
        from sec_agent.agent_runtime.conversation_handoff import answer_sources
        sources = answer_sources(messages[:index], chosen[0]['content'])
        citations = {key: {"sources": [{**item, "source_id": key,
            "title": item.get("title") or " / ".join(str(item[k]) for k in ("ticker", "metric_id", "period_end", "unit") if item.get(k)) or "已读取凭证",
            **({"calculation": item} if key.startswith("CALC::") else {})}]} for key, item in sources.items()}
        # Thread titles may be clipped prompts, not document titles. Preserve the
        # saved answer verbatim and use a compact neutral cover heading.
        from sec_agent.agent_runtime.conversation_handoff import answer_charts
        report = {"title": "FinSight · 已保存回答",
            "narrative_markdown": chosen[0]["content"], "citations": citations, "charts": answer_charts(messages[:index])}
        from ...application.report_delivery import export_report
        data, mime = await run_in_threadpool(export_report, report, format,
            review_status="已保存回答的固定版本；来源目录列出本轮读取或正文明确引用的历史凭证，不代表逐句引用或金融结论已核验。")
        return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="finsight-answer.{format}"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
    @router.get("/{thread_id}/runs/{run_id}/stream")
    async def stream(thread_id: UUID, run_id: UUID, request: Request):
        thread = await owned(thread_id, request)
        model = (thread.get("metadata", {}).get("sponsorship") or {}).get("model") or ""
        snapshots = model.startswith("gpt-")
        last_id = request.headers.get("last-event-id") or "0-0"
        if not re.fullmatch(r"[0-9]+-[0-9]+", last_id):
            raise HTTPException(422, "无效的续读位置")
        async def events():
            async for part in service.sdk.runs.join_stream(str(thread_id), str(run_id), last_event_id=last_id):
                if part.event.split("|", 1)[0] in {"messages", "messages-tuple"}:
                    if snapshots:
                        continue
                    delta = public_message_delta(part.data)
                    if delta:
                        prefix = f"id: {part.id}\n" if part.id and re.fullmatch(r"[0-9]+-[0-9]+", part.id) else ""
                        yield prefix + "event: assistant_delta\ndata: " + json.dumps(delta, ensure_ascii=False) + "\n\n"
                    continue
                if part.event.split("|", 1)[0] != "custom":
                    continue
                if isinstance(part.data,dict) and part.data.get('kind')=='assistant_delta':
                    if snapshots:
                        continue
                    value=part.data
                    if isinstance(value.get('text'),str) and isinstance(value.get('id'),str):
                        prefix = f"id: {part.id}\n" if part.id and re.fullmatch(r"[0-9]+-[0-9]+", part.id) else ""
                        yield prefix+'event: assistant_delta\ndata: '+json.dumps({'id':value['id'],'text':value['text']},ensure_ascii=False)+'\n\n'
                    continue
                event = public_event(part.data)
                if event is not None:
                    await generation_view.live(service, thread_id, run_id, event,
                                               owner=thread.get("metadata", {}).get("owner_id"))
                    prefix = f"id: {part.id}\n" if part.id and re.fullmatch(r"[0-9]+-[0-9]+", part.id) else ""
                    yield prefix + "event: custom\ndata: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    @router.get("/{thread_id}/working-notes")
    async def notes(thread_id: UUID, request: Request, query: str = "", note_id: str | None = None,
                    version: int | None = None, offset: int = 0, download: bool = False):
        thread=await owned(thread_id, request)
        target=thread.get('metadata',{}).get('working_note_target')
        if target:
            parent=await service.sdk.threads.get(target['workspace'])
            if parent.get('metadata',{}).get('owner_id','local-pilot')!=current_owner(request):
                raise HTTPException(404,'底稿不存在')
            thread_id=target['workspace']
        from .working_notes import working_notes_view
        return await working_notes_view(thread_id, current_owner(request), query=query, note_id=note_id,
                                        version=version, offset=offset, download=download)

    from .working_notes import install_edit_routes
    install_edit_routes(router,'',owned,service.sdk)
    if getattr(service, "research_cycles", None) is not None:
        service.research_cycles.bind(create_session, get_conversation)
    return router
