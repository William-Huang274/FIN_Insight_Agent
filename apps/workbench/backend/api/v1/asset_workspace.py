"""Asset workspace transport; original project stores own content and versions."""
from uuid import UUID
from fastapi import APIRouter, HTTPException, Request, Response, Query
from pydantic import BaseModel, ConfigDict, Field

from ...authentication import current_owner
from sec_agent.research_foundation.asset_workspace import AssetWorkspace, AssetRef, AssetContextRequest, AssetConflict
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_asset_versions import RevisionConflict
from sec_agent.research_foundation.project_source_captures import CaptureRequest, save_capture, read_capture, render_capture
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest


from sec_agent.research_foundation.research_filing import FilingEdit, filing
from sec_agent.research_foundation import project_work


class ProfileEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    body: str = Field(max_length=4000)
    version: int = Field(ge=0, strict=True)


class DocumentEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project_id: UUID
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=100000)
    base_ref: AssetRef | None = None


class CaptureNoteEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    base_ref: AssetRef
    note: str = Field(max_length=10000)


class SpacePublication(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    space_id: UUID
    ref: AssetRef


def build_asset_workspace_router(root, *, attachments_root=None, fact_mart=None, research_library=None):
    workspace = AssetWorkspace(root)
    from ...space_assets import SpaceAssets
    from ...business_transport import space_business_request
    from starlette.concurrency import run_in_threadpool
    shared = SpaceAssets(root / 'organization-assets')
    from ...organization_navigation import OrganizationNavigationService
    navigation_service = OrganizationNavigationService(shared.workspace, space_business_request)
    router = APIRouter(prefix='/asset-workspace')

    def identity(request, response, write=False):
        owner = current_owner(request)
        response.headers['Cache-Control'] = 'no-store'
        if write and (request.headers.get('x-workbench-request') != '1' or
                      request.headers.get('origin', str(request.base_url).rstrip('/')) not in {
                          str(request.base_url).rstrip('/'), 'http://127.0.0.1:5173', 'http://localhost:5173'}):
            raise HTTPException(403, '拒绝跨站点资产写入')
        return owner

    def call(fn, *args):
        try: return fn(*args)
        except KeyError: raise HTTPException(404, '项目、资产或交接记录不存在') from None
        except (AssetConflict, ProjectAssetUnavailable, RevisionConflict) as exc: raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            retrieval_errors = {
                'organization_hybrid_search_requires_pinned_release': '混合检索需要绑定已发布的检索版本。当前执行可使用 BM25 关键词检索。',
                'organization_query_embedding_not_configured': '此问题没有预置查询向量，部署尚未启用查询 embedding。可使用 BM25 关键词检索。',
                'organization_graph_and_query_planning_require_hybrid_mode': '图关系和自动查询规划需要显式选择混合检索。',
            }
            message = str(exc)
            raise HTTPException(422, retrieval_errors.get(message, message if message.startswith('选择内容超过') else '资产内容或版本参数不适用')) from None
        except OSError: raise HTTPException(409, '保存的原件暂不可读取，请保留记录并检查存储') from None

    @router.post('/organization-projects/{project_id}/research-drafts/{draft_id}/executions/{execution_id}/navigate')
    async def organization_navigation(project_id: UUID, draft_id: UUID, execution_id: UUID,
                                     body: SourceDocumentRequest, request: Request, response: Response):
        import os
        actor = identity(request, response, True)  # Search may spend on query embeddings/rerank.
        if os.getenv('FINSIGHT_ORGANIZATION_NAVIGATION_ENABLED') != '1':
            raise HTTPException(503, '组织检索服务尚未启用')
        return await run_in_threadpool(call, navigation_service.navigate, actor, str(project_id),
            str(draft_id), str(execution_id), str(request.base_url).rstrip('/'), body)

    @router.get('/organization-projects/{project_id}/research-drafts/{draft_id}/executions/{execution_id}/suggestions')
    def execution_suggestions(project_id: UUID, draft_id: UUID, execution_id: UUID,
                              request: Request, response: Response, offset: int = 0):
        from .ongoing_research import organization_proposals
        if offset < 0:
            raise HTTPException(422, 'offset 不能为负')
        return organization_proposals(shared.workspace, space_business_request, identity(request, response),
                                      str(project_id), str(draft_id), str(execution_id), offset)

    def organize(project_id, request, response, body=None):
        owner = identity(request, response, body is not None)
        try:
            return filing(workspace.library, owner, project_id, body)
        except project_work.Unavailable:
            raise HTTPException(404, "项目或会话不可用") from None
        except project_work.Conflict as err:
            raise HTTPException(409, str(err)) from None
        except ValueError as err:
            raise HTTPException(422, str(err)) from None

    @router.get('/projects/{project_id}/filing')
    def folders(project_id: UUID, request: Request, response: Response):
        return organize(project_id, request, response)

    @router.put('/projects/{project_id}/filing')
    def file_assets(project_id: UUID, request: Request, response: Response, body: FilingEdit):
        return organize(project_id, request, response, body)

    @router.get('/projects/{project_id}')
    def catalog(project_id: UUID, request: Request, response: Response):
        return call(workspace.catalog, identity(request, response), project_id)

    @router.post('/spaces/publish')
    async def publish(body: SpacePublication, request: Request, response: Response):
        actor = identity(request, response, True)
        scope = await space_business_request(actor, 'POST', f'spaces/{body.space_id}/access', {'action': 'publish'})
        if str(scope.get('id')) != str(body.space_id):
            raise HTTPException(502, '空间授权结果不匹配')
        binding = await run_in_threadpool(call, shared.publish, workspace, actor, body.id, scope['organization_id'], body.space_id, body.ref)
        return await space_business_request(actor, 'POST', 'resources', {'id': str(body.id), 'space_id': str(body.space_id),
            'title': binding['title'], 'resource_type': binding['resource_type'], 'binding': binding})

    @router.get('/spaces/resources/{resource_id}')
    async def shared_read(resource_id: UUID, request: Request, response: Response):
        actor = identity(request, response)
        grant = await space_business_request(actor, 'POST', f'resources/{resource_id}/access')
        if str(grant.get('id')) != str(resource_id):
            raise HTTPException(502, '资料授权结果不匹配')
        result = await run_in_threadpool(call, shared.read, grant['binding'])
        after = await space_business_request(actor, 'POST', f'resources/{resource_id}/access')
        if after != grant:
            raise HTTPException(409, '读取期间资料授权已变化，请重新打开资料')
        return {**result, 'resource_id': str(resource_id), 'permission_revision': grant['revision']}

    @router.get('/organization-projects/{project_id}/resources/{resource_id}')
    async def project_shared_read(project_id: UUID, resource_id: UUID, request: Request, response: Response):
        actor = identity(request, response)
        grant = await space_business_request(actor, 'POST', f'projects/{project_id}/resources/{resource_id}/access')
        if (str(grant.get('id')) != str(resource_id) or str(grant.get('project_id')) != str(project_id)
                or str(grant.get('organization_id')) != str(grant.get('binding', {}).get('organization_id'))):
            raise HTTPException(502, '项目资料授权结果不匹配')
        result = await run_in_threadpool(call, shared.read, grant['binding'])
        after = await space_business_request(actor, 'POST', f'projects/{project_id}/resources/{resource_id}/access')
        if after != grant:
            raise HTTPException(409, '读取期间项目或资料授权已变化，请重新打开资料')
        return {**result, 'resource_id': str(resource_id), 'permission_revision': grant['revision']}

    @router.post('/organization-projects/{project_id}/research-drafts/{draft_id}/verify')
    async def verify_research_inputs(project_id: UUID, draft_id: UUID, request: Request, response: Response):
        from ...organization_research_inputs import verify_inputs
        return await verify_inputs(shared, space_business_request, identity(request, response, True), project_id, draft_id)

    @router.get('/organization-projects/{project_id}/research-drafts/{draft_id}/retrieval-releases/{release_id}/registration')
    async def read_registration(project_id: UUID, draft_id: UUID, release_id: UUID, request: Request, response: Response):
        from ...organization_index_registration import registration_status
        return await registration_status(space_business_request, identity(request, response),
                                         str(project_id), str(draft_id), str(release_id))

    @router.post('/organization-projects/{project_id}/research-drafts/{draft_id}/retrieval-releases/{release_id}/register')
    async def register_index(project_id: UUID, draft_id: UUID, release_id: UUID, request: Request, response: Response):
        import os
        from ...organization_research_inputs import validate_grant, verify_storage
        from sec_agent.research_foundation.organization_index_release import load_release
        actor = identity(request, response, True)
        project = await space_business_request(actor, 'GET', f'projects/{project_id}')
        if project.get('can_manage') is not True:
            raise HTTPException(403, '由项目管理员登记已准备的索引版本')
        path = f'projects/{project_id}/research-drafts/{draft_id}/material-access'
        before = await space_business_request(actor, 'POST', path)
        org, inputs = validate_grant(before, project_id, draft_id)
        try:
            _, _, _, contract = await run_in_threadpool(load_release,
                os.environ['FINSIGHT_ORGANIZATION_RETRIEVAL_ROOT'], org, str(release_id))
        except (OSError, KeyError, ValueError, TypeError):
            raise HTTPException(409, '索引尚未在服务器准备完成，未登记发布') from None
        await run_in_threadpool(verify_storage, shared, org, inputs,
            before['manifest']['research_as_of'], contract)
        if await space_business_request(actor, 'POST', path) != before:
            raise HTTPException(409, '索引发布期间资料授权发生变化')
        return await space_business_request(actor, 'POST', f'projects/{project_id}/retrieval-releases',
            {'id':str(release_id), 'source_draft_id':str(draft_id),
             **{k:v for k,v in contract.items() if k != 'release_id'}})

    @router.get('/catalog')
    def catalog_page(request: Request, response: Response, project_id: UUID | None = None,
                     query: str = Query('', max_length=200), role: str = Query('', pattern='^(document|report|database)?$'),
                     offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
        return call(workspace.catalog_page, identity(request, response), project_id, query, role, offset, limit)

    @router.post('/read')
    def read(ref: AssetRef, request: Request, response: Response):
        return call(workspace.read, identity(request, response), ref)

    @router.get('/profile')
    def profile(request: Request, response: Response):
        return call(workspace.profile, identity(request, response))

    @router.put('/profile')
    def save_profile(body: ProfileEdit, request: Request, response: Response):
        return call(workspace.save_profile, identity(request, response, True), body.body, body.version)

    @router.get('/profile/history')
    def profile_history(request: Request, response: Response, offset: int = Query(0, ge=0)):
        return call(workspace.profile_history, identity(request, response), offset)

    @router.post('/documents')
    def save_document(body: DocumentEdit, request: Request, response: Response):
        owner = identity(request, response, True)
        scope = call(workspace.library.scope, owner, body.project_id)
        revision = None
        if body.base_ref:
            if body.base_ref.kind != 'document' or body.base_ref.project_id != body.project_id:
                raise HTTPException(422, '修订必须属于当前项目文档')
            existing = call(workspace.read, owner, body.base_ref)
            if not existing['editable']:
                raise HTTPException(409, '此资产请通过原始资料或报告编辑入口维护')
            revision = {'parent': body.base_ref.version_id, 'change_kind': 'correction', 'note': '用户在资产工作区编辑'}
        filename = body.title if body.title.lower().endswith(('.md', '.txt', '.csv')) else body.title + '.md'
        return call(lambda: workspace.library.documents.add(scope, filename, body.text.encode(), revision=revision))

    @router.post('/contexts')
    def save_context(body: AssetContextRequest, request: Request, response: Response):
        return call(workspace.create_context, identity(request, response, True), body)

    @router.post('/captures')
    def capture(body: CaptureRequest, request: Request, response: Response):
        owner = identity(request, response, True)
        if attachments_root is None:
            raise HTTPException(503, '来源接入尚未配置')
        library = research_library or attachments_root / 'public-library' / 'research-library.sqlite'
        return call(save_capture, workspace, owner, body, attachments_root, fact_mart, library)

    @router.put('/captures/note')
    def note(body: CaptureNoteEdit, request: Request, response: Response):
        owner = identity(request, response, True)
        _, row = call(workspace.resolve, owner, body.base_ref)
        if not row:
            raise HTTPException(422, '所选资产不支持来源批注')
        captured = call(read_capture, workspace.library.documents, row)
        if not captured:
            raise HTTPException(422, '所选资产不是固定来源快照')
        manifest = row['project_origin']['asset_capture']
        return call(lambda: workspace.library.documents.add(row['thread'], row['name'],
            render_capture(captured['snapshot'], body.note).encode(),
            source_capture={'snapshot':captured['snapshot'],'note':body.note},
            revision={'parent':row['id'],'change_kind':'correction','note':'用户修改批注，原始来源保持不变',
                      'capture_digest':manifest['snapshot_digest']}))

    @router.get('/contexts/{context_id}')
    def context(context_id: UUID, request: Request, response: Response):
        owner = identity(request, response)
        value = call(lambda: workspace.context(owner, context_id, validate=False))
        changes = []
        for ref in value['refs']:
            try:
                workspace.resolve(owner, ref)
                group = next(r for r in workspace.catalog(owner, ref['project_id'])['items'] if r['asset_id'] == ref['asset_id'] and r['kind'] == ref['kind'])
                changes.append({'ref': ref, 'status': 'newer_version_available' if group['current']['ref']['version_id'] != ref['version_id'] else 'current'})
            except (KeyError, ValueError, OSError):
                changes.append({'ref': ref, 'status': 'unavailable'})
        return {**value, 'source_status': changes}

    return router
