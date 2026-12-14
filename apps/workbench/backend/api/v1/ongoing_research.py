"""Authenticated research maintenance. No here-to-run, spend, or publication side effects."""
import os
from pathlib import Path
import subprocess
from uuid import UUID
from urllib.parse import quote, unquote

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field

from sec_agent.research_foundation.asset_workspace import AssetContextRequest, AssetWorkspace, AssetConflict
from sec_agent.research_foundation.ongoing_research import Content, Decision, Note, Record, Revision, Suggestion
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_asset_versions import RevisionConflict
from sec_agent.research_foundation.project_library import ProjectConflict
from sec_agent.research_foundation.research_collection import Collection
from sec_agent.research_foundation.research_inbox import Inbox, organization_key
from sec_agent.research_foundation import research_recall
from sec_agent.research_foundation.research_workbook import import_book, export_book
from starlette.concurrency import run_in_threadpool


class NewAsset(Content):
    reason: Note


class Edit(Revision):
    reason: Note


class Alias(Record):
    phrase: str = Field(min_length=1, max_length=250)
    remove: bool = False


class Pin(Record):
    version: int = Field(ge=1)
    question: str = Field(min_length=10, max_length=4000)
    memory_version: int = Field(ge=0)


def call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (ProjectAssetUnavailable, KeyError) as exc:
        raise HTTPException(404, '项目、研究版本或建议不可访问') from exc
    except (ProjectConflict, RevisionConflict, AssetConflict) as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)[:500]) from exc


def build_router(library, owner):
    router = APIRouter(prefix='/{project_id}/ongoing', tags=['持续研究'])
    workspace = AssetWorkspace(library.documents.root)

    def access(project_id: UUID, request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        return call(Collection, library, owner(request, request.method != 'GET'), project_id)

    current = Depends(access)

    @router.get('')
    def find(q: str = Query('', max_length=250), limit: int = Query(20, ge=1, le=100), c=current):
        if os.environ.get('FINSIGHT_REME_PYTHON'):
            try:
                return call(c.search, q, rank=research_recall.rank, limit=limit)
            except (OSError, subprocess.SubprocessError):
                return dict(call(c.search, q, limit=limit), warning='ReMe 暂不可用，本次仅按项目文字查找')
        return call(c.search, q, limit=limit)

    @router.post('')
    def create(body: NewAsset, c=current):
        return call(c.create, Content.model_validate(body.model_dump(exclude={'reason'})), body.reason)

    @router.post('/suggestions')
    def import_proposal(body: Suggestion, c=current):
        return call(c.propose, body)

    @router.post('/workbooks')
    async def import_workbook(request: Request, c=current):
        name = unquote(request.headers.get('x-file-name', ''))
        data = bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data) > 5 * 1024**2:
                raise HTTPException(413, '请先选出需要跟踪的表，最多 5 MiB')
        original = bytes(data)
        content = await run_in_threadpool(call, import_book, name, original)
        return await run_in_threadpool(call, c.create, content, '从原始工作簿迁入', book=(name, original))

    @router.get('/{asset}/workbook')
    def download(asset: UUID, version: int = Query(..., ge=1), original: bool = False, c=current):
        edition, name, data = call(c.workbook, asset, version)
        if not original:
            data = call(export_book, edition, data)
            name = name[:-5] + f'-v{version}.xlsx'
        return Response(data, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Cache-Control':'no-store', 'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name)})

    @router.get('/{asset}')
    def read(asset: UUID, version: int | None = Query(None, ge=1), c=current):
        return call(c.read, asset, version)

    @router.get('/{asset}/history')
    def history(asset: UUID, c=current):
        return call(c.history, asset)

    @router.get('/{asset}/dependents')
    def dependents(asset: UUID, c=current):
        return call(c.dependents, asset)

    @router.post('/{asset}/aliases')
    def alias(asset: UUID, body: Alias, c=current):
        return call(c.alias, asset, body.phrase, body.remove)

    @router.post('/{asset}/preview')
    def simulate(asset: UUID, body: Revision, c=current):
        return call(c.simulate, asset, body)

    @router.post('/{asset}/edit')
    def edit(asset: UUID, body: Edit, c=current):
        return call(c.edit, asset, Revision(base=body.base, changes=body.changes), body.reason)

    @router.get('/{asset}/suggestions')
    def reviews(asset: UUID, c=current):
        return call(c.reviews, asset)

    @router.post('/{asset}/suggestions/{ident}/preview')
    def review_selection(asset: UUID, ident: str, body: Decision, c=current):
        return call(c.decide, asset, ident, body, commit=False)

    @router.post('/{asset}/suggestions/{ident}/decide')
    def decide(asset: UUID, ident: str, body: Decision, c=current):
        return call(c.decide, asset, ident, body, commit=True)

    @router.post('/{asset}/context')
    def pin(asset: UUID, body: Pin, c=current):
        ref = call(c.read, asset, body.version)['ref']
        return call(workspace.create_context, c.owner, AssetContextRequest(
            schema_version='asset_context.v1', question=body.question, refs=[ref], memory_version=body.memory_version))

    return router


def organization_proposals(workspace, business, actor, project, draft, execution, offset):
    from ...organization_navigation import UserExecutionAuthority
    from ...organization_research_inputs import validate_grant
    from sec_agent.research_foundation.organization_execution_access import (
        OrganizationExecutionReader, OrganizationExecutionUnavailable)
    directory = os.environ.get('FINSIGHT_RESEARCH_INBOX')
    if not directory:
        raise HTTPException(503, '组织研究建议尚未启用')
    frozen = from_thread.run(business, actor, 'POST', f'projects/{project}/research-drafts/{draft}/material-access')
    validate_grant(frozen, project, draft)
    reader = OrganizationExecutionReader(workspace, UserExecutionAuthority(
        actor, project, draft, execution, frozen, business))
    try:
        from sec_agent.research_foundation.research_inbox import selected_inputs
        before, manifest, inputs = reader._grant()
        inputs = selected_inputs(manifest, inputs)
        items = Inbox(Path(directory)).list(organization_key(before), offset)
        if any(i['resource'] not in inputs for i in items):
            raise HTTPException(409, '建议与执行材料不一致')
        reader._after(before)
        return items
    except OrganizationExecutionUnavailable as exc:
        raise HTTPException(403, '当前执行或所选材料不可用') from exc
