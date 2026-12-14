"""Project-funded personal work. Browser selects a project, never a payer or identity."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hmac
import json
import os
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from sec_agent.agent_runtime import project_sponsorship as policy
from sec_agent.agent_runtime.sponsored_sources import PATH, install_local_check
from .authentication import _request_owner, service_owner

MESSAGES = {
    'unbound': '此账号在这个项目没有个人研究资助。原有组织执行的额度只属于原题。',
    'unavailable': '暂时无法核实项目权限、模型或额度，请稍后检查。',
    'insufficient': '共用余额不足以预留一次调用，不能启动。不会自动充值。',
    'busy': '共用额度还有未结算的请求，待结清后再启动。',
    'available': '组织承担本次费用，内容仅本人可见。聊天和研究共用余额，每次发送按剩余额度核验。',
}


def identity(row):
    return {k: row[k] for k in ('owner_id', 'project_id', 'organization_id')}


def details(row):
    policy.key_path(row, os.environ)
    budget, snap = policy.account(row, os.environ)
    from .model_access import reserve as admission
    reserve = admission(row, policy.FLASH)
    available = snap['available_micros'] - snap.get('delivery_floor_micros', 0)
    status = 'insufficient' if available < reserve else 'available'
    return dict(status=status, message=MESSAGES[status], currency=snap['currency'],
                available_micros=max(0, available), held_micros=snap.get('held', 0), reservation_micros=reserve, model=policy.FLASH)


async def permitted(row):
    from .organization_history import require_project
    await require_project(**identity(row))


async def lookup(owner, project, *, preferred=None, require_balance=False):
    try:
        settings = policy.settings_from(os.environ)
        row = policy.matching(settings, owner, project)
        await permitted(row)
        if preferred:
            from .organization_research_reads import read_authority
            if owner != service_owner():
                raise ValueError('owner')
            await read_authority(UUID(str(project)), UUID(str(preferred)))
        if require_balance:
            status = await asyncio.to_thread(details, row)
            if status['status'] != 'available':
                raise HTTPException(409, status['message'])
        return row
    except HTTPException as exc:
        if exc.status_code == 409 and exc.detail in MESSAGES.values():
            raise
        raise HTTPException(403, '此项目或原研究不可用，请检查当前账号和项目权限。') from None
    except Exception:
        raise HTTPException(403, '本账号尚无这项组织资助，或当前无法核实。') from None


def funding_router():
    router = APIRouter()

    @router.get('/personal-funding')
    async def projects():
        owner = service_owner()
        items = []
        try:
            settings = policy.settings_from(os.environ)
        except (KeyError, OSError, ValueError):
            settings = {}
        for candidate in settings.get('project_sponsorships', []):
            if candidate.get('owner_id') != owner:
                continue
            try:
                row = policy.matching(settings, owner, candidate['project_id'])
                await permitted(row)
            except Exception:
                continue
            try:
                value = await asyncio.to_thread(details, row)
            except Exception:
                value = dict(status='unavailable', message=MESSAGES['unavailable'])
            items.append(dict(project_id=row['project_id'], organization_id=row['organization_id'], **value))
        return JSONResponse(dict(items=items), headers={'Cache-Control': 'no-store'})

    @router.get('/organization-projects/{project_id}/personal-funding')
    async def project(project_id: UUID):
        owner = service_owner()
        try:
            settings = policy.settings_from(os.environ)
            if not any(x.get('owner_id') == owner and x.get('project_id') == str(project_id)
                       for x in settings.get('project_sponsorships', [])):
                value = dict(status='unbound', message=MESSAGES['unbound'])
            else:
                row = await lookup(owner, project_id)
                value = await asyncio.to_thread(details, row)
        except Exception:
            value = dict(status='unavailable', message=MESSAGES['unavailable'])
        return JSONResponse(value, headers={'Cache-Control': 'no-store'})

    return router


def bind_effort(metadata, body, *, supported=True):
    value = body.reasoning_effort
    if value in (None, 'default'):
        return
    if body.sponsorship or not supported or metadata.get('harness','native') != 'native':
        raise HTTPException(409, '请按所选通道设置思考强度。')
    from .model_access import checked_effort
    metadata['reasoning_effort'] = checked_effort(policy.FLASH, value)


def effort(metadata):
    return (metadata.get('sponsorship') or metadata).get('reasoning_effort', 'default')


def verify_selection(expected, thread):
    actual = thread.get('metadata', {})
    if any(actual.get(k) != expected.get(k) for k in ('reasoning_effort', 'sponsorship')):
        raise HTTPException(409, '未能固定指定模型和思考强度，已停止派发。')


async def bind(metadata, choice, *, draft=False):
    if not choice:
        return {}
    if (metadata.get('owner_id') != service_owner() or metadata.get('harness', 'native') != 'native'
            or metadata.get('graph') != policy.SURFACES.get(metadata['surface'])
            or metadata.get('business_intake') or metadata.get('personal_provider_key')):
        raise HTTPException(409, '组织资助仅支持本人新建的普通研究或原生对话。')
    row = await lookup(service_owner(), choice.project_id, preferred=choice.preferred_execution_id,
                       require_balance=False)
    tid = str(uuid4())
    from .model_access import select
    model, effort = await asyncio.to_thread(select, row, with_effort=True, reasoning_effort=choice.reasoning_effort, model=choice.model, thread_id=tid, surface=metadata['surface'],
                                    initial_limit=choice.session_limit_micros, draft=draft, creating=True)
    metadata['sponsorship'] = policy.issue(row, model=model, reasoning_effort=effort, thread_id=tid, surface=metadata['surface'],
        preferred=choice.preferred_execution_id, as_of=(metadata.get('research_as_of') or '')[:10],
        env=os.environ)
    if metadata['surface'] == 'research_workbench':
        metadata['execution'] = funded_research(metadata.get('execution'), model, creating=True)
    return {'thread_id': tid}


async def ensure(thread):
    meta = thread['metadata']
    if 'sponsorship' not in meta:
        return
    try:
        row = policy.for_thread(meta, thread['thread_id'], policy.settings_from(os.environ), os.environ)
        if row['owner_id'] != service_owner():
            raise ValueError('owner')
    except Exception:
        raise HTTPException(403, '这份资助已失效或与会话不符。') from None
    await lookup(row['owner_id'], row['project_id'],
                 preferred=meta['sponsorship']['preferred_execution_id'], require_balance=False)

    from .model_access import select
    await asyncio.to_thread(select, row, model=meta['sponsorship'].get('model', policy.FLASH),
                            thread_id=str(thread['thread_id']), surface=meta['surface'])


def funded_research(options, model, *, creating=False):
    from sec_agent.agent_runtime.execution_options import ExecutionOptions
    value = dict(options or {})
    accepted = {'default', model}
    if creating or model == policy.FLASH:
        accepted.update((policy.FLASH, 'deepseek-v4-flash'))
    if (value.get('mode', 'normal') != 'normal'
            or value.get('model', 'default') not in accepted
            or value.get('runtime_profile') or value.get('branch_ids') or value.get('require_all_branches')):
        raise HTTPException(409, '组织资助的个人研究使用普通模式，模型按本会话的授权选择。')
    return ExecutionOptions.model_validate({**value, 'mode': 'normal', 'model': model}).model_dump()


async def bridge(body, sdk=None, *, attachments_root=None):
    # No arbitrary business path, impersonation header, or write action.
    from .organization_history import check_organization_history_batch, query_organization_history
    if body.get("action")=="check_many":
        checks=body.get("checks")
        if not isinstance(checks,list) or not 1<=len(checks)<=64:
            raise ValueError("invalid_checks")
        settings=policy.settings_from(os.environ)
        groups={}
        for check in checks:
            row=policy.verified(check["scope"],settings,os.environ)
            who=identity(row)
            deps=check["dependencies"]
            if not isinstance(deps,list):
                raise ValueError("invalid_dependencies")
            groups.setdefault(tuple(sorted(who.items())),[]).extend(deps)
        for identity_key,deps in groups.items():
            who=dict(identity_key)
            token=_request_owner.set(who["owner_id"])
            try:
                if deps:
                    await check_organization_history_batch(deps,sdk=None,**who)
                else:
                    await permitted(who)
            finally:
                _request_owner.reset(token)
        return {"allowed":True}
    scope = body['scope']
    row = policy.verified(scope, policy.settings_from(os.environ), os.environ)
    who = identity(row)
    token = _request_owner.set(row['owner_id'])
    try:
        await permitted(row)
        if body['action'] == 'check':
            if body['dependencies']:
                await check_organization_history_batch(body['dependencies'], sdk=None, **who)
            return {'allowed': True}
        if body['action'] != 'query' or sdk is None:
            raise ValueError('private_read_only')
        query = dict(body['request'])
        ceiling = scope['as_of'] or datetime.now(timezone.utc).date().isoformat()
        if not query.get('as_of') or query['as_of'] > ceiling:
            raise ValueError('private_history_cutoff')
        result = await query_organization_history(query, sdk=sdk, preferred_execution_id=scope['preferred_execution_id'],
                                                  attachments_root=attachments_root, **who)
        await permitted(row)
        return result
    finally:
        _request_owner.reset(token)


def local_check(body):
    # Synchronous SQLite access checks also run in ASGI workers. Their authority
    # lookup uses only the business service, never a callback to this same loop.
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(bridge(body))
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(bridge(body))).result()


class ProjectReadBridge:
    def __init__(self, app, service):
        self.app, self.service = app, service
        install_local_check(local_check)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] != PATH:
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        try:
            if (request.method != 'POST' or not request.client or request.client.host not in ('127.0.0.1', '::1')
                    or request.url.query or 'cookie' in request.headers
                    or int(request.headers.get('content-length', '-1')) not in range(1, 2_000_001)):
                raise ValueError('invalid_request')
            payload = await request.body()
            if not hmac.compare_digest(request.headers.get('x-fin-project', ''), policy.sign(b'read', payload, os.environ)):
                raise ValueError('invalid_signature')
            frame = json.loads(payload)
            if type(frame['issued']) is not int or abs(time.time() - frame['issued']) > 60:
                raise ValueError('expired')
            store = getattr(self.service, 'attachment_store', None)
            value = await bridge(frame['body'], self.service.sdk, attachments_root=getattr(store, 'root', None))
            response = JSONResponse(value, headers={'Cache-Control': 'no-store'})
        except Exception:
            response = JSONResponse({'detail': 'project_read_unavailable'}, status_code=403)
        await response(scope, receive, send)
