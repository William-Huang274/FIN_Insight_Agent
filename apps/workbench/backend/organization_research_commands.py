"""Browser commands delegate to Java's durable commands; never dispatch the SDK here."""
import json
import os
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from sec_agent.agent_runtime.organization_model_profiles import host_settings, available_profiles
from pydantic import BaseModel, ConfigDict, Field

from .authentication import service_owner
from .business_transport import space_business_request
from .organization_research_reads import OrganizationReadScope
from sec_agent.agent_runtime.execution_options import ExecutionOptions
from sec_agent.agent_runtime.organization_continuation_contract import baseline_digest, validate_baseline
from sec_agent.agent_runtime.organization_report_action_contract import ReportCommand, review_interrupts
from sec_agent.agent_runtime.organization_report_action_contract import RootCommand
from sec_agent.agent_runtime.targeted_revision import report_digest


class Prepare(BaseModel):
    model_config = ConfigDict(extra='forbid')
    execution_id: UUID
    manifest_digest: str = Field(pattern=r'^sha256:[a-f0-9]{64}$')
    execution: ExecutionOptions


class Continue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    previous_run_id: UUID
    checkpoint_id: UUID
    state_digest: str = Field(pattern=r'^sha256:[a-f0-9]{64}$')


def organization_funding(settings, environment, scope, execution_id):
    """Expose only this authorized execution's admission status. No pooling by organization name."""
    from sec_agent.agent_runtime.research_budget import budget_from_host
    tid = str(execution_id)
    if settings.get('model_budget_bindings') is None:
        return dict(status='unmetered', message='此部署没有按执行设置模型账本，模型及授权仍在运行时核验。')
    missing = dict(status='unbound', message='本次执行尚无匹配的组织额度。请先准备研究，将执行编号和本题预算上限交给工作台维护者绑定。绑定后再启动，旧题余额不会自动转入。')
    owner = 'organization:' + scope['organization_id']
    binding = settings['model_budget_bindings'].get(tid)
    if not binding or binding.get('owner_id') != owner:
        return missing
    grants = [settings.get(key, {}).get(tid) for key in ('organization_profile_bindings','organization_flash_bindings')]
    if any(g is not None and g != scope for g in grants):
        return missing
    # Older installations can have a host-owned model and exact execution ledger
    # without a scoped profile. Do not disclose a different draft's funding by ID.
    if not any(grants):
        return dict(status='unavailable', message='此执行使用旧版授权，请在原执行中核实。')
    try:
        budget = budget_from_host(settings, thread_id=tid, metadata={'owner_id':owner}, environment=environment)
        snapshot = budget.store.snapshot(owner, budget.budget)
        role = budget.roles['lead']
        required = int(role['reservation_micros'])
        floor = 0 if role.get('delivery') else snapshot['delivery_floor_micros']
        if required <= 0:
            raise ValueError('invalid_reservation')
        if snapshot['available_micros'] < required + floor:
            return dict(status='insufficient', message='本次执行可用额度不足以预留首次调用。请先核对已有用量和预留。')
        return dict(status='available', message='已匹配本项目、草稿和执行的账本，余额可预留首次调用。权限和实际用量在运行时复核。')
    except Exception:
        return dict(status='unavailable', message='暂时无法核实本次组织执行的模型额度。')


def install_organization_command_routes(router, service, browser_write):
    prefix = '/organization-projects/{project_id}/research/{execution_id}'

    async def java(project, execution, method, suffix, body=None):
        return await space_business_request(service_owner(), method,
            f'projects/{project}/execution-bindings/{execution}/{suffix}', body)

    def response(value):
        return JSONResponse(value, headers={'Cache-Control': 'no-store'})

    @router.get('/organization-research-capabilities')
    async def capabilities():
        settings = host_settings(os.environ)
        return response({'on_demand': os.getenv('FINSIGHT_ON_DEMAND_ENABLED') == '1',
            **({'source_search': True} if os.getenv('FINSIGHT_ORGANIZATION_NAVIGATION_ENABLED') == '1' else {}),
            **({'model_profiles': True} if settings.get('organization_profile_bindings') else {})})

    async def model_profiles(project_id, draft_id, settings):
        if not settings.get('organization_profile_bindings') or os.getenv('FINSIGHT_ON_DEMAND_ENABLED') != '1':
            return []
        from .organization_research_inputs import validate_grant
        grant = await space_business_request(service_owner(), 'POST',
            f'projects/{project_id}/research-drafts/{draft_id}/material-access')
        org, _ = validate_grant(grant, project_id, draft_id)
        scope = dict(organization_id=org, project_id=str(project_id), draft_id=str(draft_id),
            manifest_digest=grant['manifest_digest'])
        return await run_in_threadpool(available_profiles, settings, os.environ, scope)

    @router.get('/organization-projects/{project_id}/research-drafts/{draft_id}/model-profiles')
    async def profiles(project_id: UUID, draft_id: UUID):
        return response(await model_profiles(project_id, draft_id, host_settings(os.environ)))

    @router.get('/organization-projects/{project_id}/research-drafts/{draft_id}/funding')
    async def funding(project_id: UUID, draft_id: UUID, execution_id: UUID):
        from .organization_research_inputs import validate_grant
        grant = await space_business_request(service_owner(), 'POST',
            f'projects/{project_id}/research-drafts/{draft_id}/material-access')
        org, _ = validate_grant(grant, project_id, draft_id)
        scope = dict(organization_id=org, project_id=str(project_id), draft_id=str(draft_id),
                     manifest_digest=grant['manifest_digest'])
        return response(await run_in_threadpool(organization_funding, host_settings(os.environ),
                                                os.environ, scope, execution_id))

    @router.get('/organization-projects/{project_id}/research-drafts/{draft_id}/executions')
    async def bindings(project_id: UUID, draft_id: UUID):
        return response(await space_business_request(service_owner(), 'GET',
            f'projects/{project_id}/research-drafts/{draft_id}/execution-bindings'))

    @router.post('/organization-projects/{project_id}/research-drafts/{draft_id}/prepare')
    async def prepare(project_id: UUID, draft_id: UUID, body: Prepare, request: Request):
        browser_write(request)
        settings = host_settings(os.environ)
        if body.execution.runtime_profile or str(body.execution_id) in settings.get('organization_profile_bindings', {}):
            choices = await model_profiles(project_id, draft_id, settings)
            expected = {'execution_id': str(body.execution_id), 'runtime_profile': body.execution.runtime_profile}
            if expected not in choices:
                raise HTTPException(409, '该草稿的模型组合、执行授权或预算已不可用')
        binding = await space_business_request(service_owner(), 'POST',
            f'projects/{project_id}/research-drafts/{draft_id}/execution-bindings',
            {'id': str(body.execution_id), 'manifest_digest': body.manifest_digest})
        if binding['status'] != 'bound':
            raise HTTPException(409, '原执行已关闭，请核对项目记录')
        return response(await java(project_id, body.execution_id, 'POST', 'prepare',
            {'execution': body.execution.model_dump(mode='json', exclude_unset=True),
             **({'runtime_contract': 'on_demand.v1'} if os.getenv('FINSIGHT_ON_DEMAND_ENABLED') == '1' else {})}))

    @router.get(prefix + '/control')
    async def control(project_id: UUID, execution_id: UUID):
        # A read-only member receives no creator-only command state.
        try:
            value = await java(project_id, execution_id, 'GET', 'control')
        except HTTPException as exc:
            if exc.status_code not in (403, 404, 409):
                raise
            scope = await OrganizationReadScope(service, project_id, execution_id).open()
            if exc.status_code == 409 and not scope.grant.get('execution_closed'):
                raise
            return await scope.response({'can_operate': False,
                **({'execution_closed': True} if scope.grant.get('execution_closed') else {})})
        value.pop('manifest_text', None)
        value.update(can_operate=True, enabled=os.getenv('FINSIGHT_ORGANIZATION_START_ENABLED') == '1'
            and (value.get('runtime_contract') != 'on_demand.v1' or os.getenv('FINSIGHT_ON_DEMAND_ENABLED') == '1'))
        return response(value)

    @router.post(prefix + '/start')
    async def start(project_id: UUID, execution_id: UUID, request: Request):
        browser_write(request)
        grant = await java(project_id, execution_id, 'GET', 'control')
        settings = host_settings(os.environ)
        if grant.get('start') == 'absent' and settings.get('model_budget_bindings') is not None:
            from .organization_research_reads import read_authority
            access = await read_authority(project_id, execution_id)
            scope = {k: access[k] for k in ('organization_id','project_id','draft_id','manifest_digest')}
            check = await run_in_threadpool(organization_funding, settings, os.environ, scope, execution_id)
            legacy = (str(execution_id) in settings['model_budget_bindings']
                      and all(str(execution_id) not in settings.get(k, {}) for k in
                              ('organization_profile_bindings','organization_flash_bindings')))
            if not legacy and check['status'] != 'available':
                raise HTTPException(409, check['message'])
        cutoff = json.loads(grant['manifest_text'])['research_as_of']
        # Fixed date semantics, independent of browser timezone and today's date.
        return response(await java(project_id, execution_id, 'POST', 'start',
            {'research_as_of': cutoff + 'T23:59:59+00:00'}))

    @router.get(prefix + '/continuation-preview')
    async def preview(project_id: UUID, execution_id: UUID):
        controls = await java(project_id, execution_id, 'GET', 'control')
        if controls['start'] != 'received' or controls['continuation'] != 'absent':
            raise HTTPException(409, '请核对已有命令，不能生成新的接续确认')
        scope = await OrganizationReadScope(service, project_id, execution_id).open()
        state = await scope.state()
        runs = await service.sdk.runs.list(str(execution_id), limit=2)
        if scope.thread.get('status') == 'busy' or len(runs) != 1 or runs[0]['run_id'] != scope.grant['run_id'] or runs[0]['status'] != 'success':
            raise HTTPException(409, '预研究尚未成功结束或存在其他运行')
        body = {'previous_run_id': scope.grant['run_id'],
                'checkpoint_id': state.get('checkpoint', {}).get('checkpoint_id'), 'state_digest': baseline_digest(state)}
        try:
            Continue.model_validate(body)
            validate_baseline(state, {**scope.grant, 'continuation_request': body})
        except (ValueError, KeyError, TypeError):
            raise HTTPException(409, '当前预研究状态不满足接续条件') from None
        from .api.v1.report_sessions import public_run_usage
        _, usage = public_run_usage(service.audit_root, str(execution_id), scope.grant['run_id'])
        if not usage or not usage['recorded_requests'] or usage['unknown_or_pending_requests'] or usage['partial_audit']:
            raise HTTPException(409, '前序用量未知或审计不完整，请先核对原运行')
        await java(project_id, execution_id, 'GET', 'control')
        return await scope.response(body)

    @router.post(prefix + '/continue')
    async def begin(project_id: UUID, execution_id: UUID, body: Continue, request: Request):
        browser_write(request)
        return response(await java(project_id, execution_id, 'POST', 'continue', body.model_dump(mode='json')))

    @router.post(prefix + '/reconcile/{stage}')
    async def reconcile(project_id: UUID, execution_id: UUID,
                        stage: Literal['preparation', 'start', 'continuation'], request: Request):
        browser_write(request)
        suffix = {'preparation': 'reconcile', 'start': 'start-reconcile', 'continuation': 'continuation-reconcile'}[stage]
        return response(await java(project_id, execution_id, 'POST', suffix, {}))

    @router.get(prefix + '/report-commands')
    async def report_commands(project_id: UUID, execution_id: UUID):
        result = await java(project_id, execution_id, 'GET', 'report-commands')
        result['enabled'] = bool(result['enabled'] and os.getenv('FINSIGHT_ORGANIZATION_REPORT_ACTIONS_ENABLED') == '1')
        return response(result)

    @router.get(prefix + '/report-action-preview')
    async def report_preview(project_id: UUID, execution_id: UUID):
        commands = await java(project_id, execution_id, 'GET', 'report-commands')
        if not commands['enabled'] or os.getenv('FINSIGHT_ORGANIZATION_REPORT_ACTIONS_ENABLED') != '1':
            raise HTTPException(503, '组织报告交互尚未启用')
        if commands['items'] and commands['items'][0]['status'] in {'ready', 'dispatching', 'unknown'}:
            raise HTTPException(409, '请先核对上一条报告操作')
        scope = await OrganizationReadScope(service, project_id, execution_id).open()
        from .organization_report_actions import completed_predecessor
        await completed_predecessor(service, scope.thread, scope.grant['run_id'])
        state = await scope.state()
        values = state.get('values') or {}
        if not values.get('report') or not review_interrupts(state) or tuple(state.get('next') or ()) != ('human_review',):
            raise HTTPException(409, '当前没有可交互的报告审阅检查点')
        result = {'previous_run_id': scope.grant['run_id'], 'checkpoint_id': state['checkpoint']['checkpoint_id'],
                  'state_digest': baseline_digest(state), 'report_version': values['report_version'],
                  'report_digest': report_digest(values['report'])}
        await java(project_id, execution_id, 'GET', 'report-commands')
        return await scope.response(result)

    @router.post(prefix + '/report-commands')
    async def report_command(project_id: UUID, execution_id: UUID, body: ReportCommand, request: Request):
        browser_write(request)
        if os.getenv('FINSIGHT_ORGANIZATION_REPORT_ACTIONS_ENABLED') != '1':
            raise HTTPException(503, '组织报告交互尚未启用')
        return response(await java(project_id, execution_id, 'POST', 'report-commands', body.model_dump(mode='json')))

    @router.post(prefix + '/report-commands/{command_id}/reconcile')
    async def report_reconcile(project_id: UUID, execution_id: UUID, command_id: UUID, request: Request):
        browser_write(request)
        return response(await java(project_id, execution_id, 'POST', f'report-commands/{command_id}/reconcile', {}))

    @router.get(prefix + '/task-commands')
    async def task_commands(project_id: UUID, execution_id: UUID):
        result = await java(project_id, execution_id, 'GET', 'task-commands')
        result['enabled'] = bool(result['enabled'] and os.getenv('FINSIGHT_ON_DEMAND_ENABLED') == '1')
        return response(result)

    @router.get(prefix + '/task-action-preview')
    async def task_preview(project_id: UUID, execution_id: UUID, action: Literal['continue', 'recover'] = 'continue'):
        from sec_agent.agent_runtime.organization_native_contract import on_demand
        from .organization_report_actions import completed_predecessor
        if os.getenv('FINSIGHT_ON_DEMAND_ENABLED') != '1':
            raise HTTPException(503, '按需工作入口尚未启用')
        commands = await java(project_id, execution_id, 'GET', 'task-commands')
        if not commands['enabled'] or (commands['items'] and commands['items'][0]['status'] in {'ready', 'dispatching', 'unknown'}):
            raise HTTPException(409, '请先核对原命令')
        scope = await OrganizationReadScope(service, project_id, execution_id).open()
        if not on_demand(scope.grant):
            raise HTTPException(409, '历史任务使用原恢复入口')
        preparation = await completed_predecessor(service, scope.thread, scope.grant['run_id'], recover=action == 'recover')
        state = await scope.state()
        if action == 'continue' and (state.get('next') or (state.get('values') or {}).get('task_outcome', {}).get('run_id') != scope.grant['run_id']):
            raise HTTPException(409, '任务仍有未结束动作，请核对执行状态')
        if action == 'recover' and not state.get('next') and not preparation:
            raise HTTPException(409, '当前没有属于失败运行的可恢复检查点')
        return await scope.response({'previous_run_id': scope.grant['run_id'],
            'checkpoint_id': state['checkpoint']['checkpoint_id'], 'state_digest': baseline_digest(state)})

    @router.post(prefix + '/task-commands')
    async def task_command(project_id: UUID, execution_id: UUID, body: RootCommand, request: Request):
        browser_write(request)
        if os.getenv('FINSIGHT_ON_DEMAND_ENABLED') != '1':
            raise HTTPException(503, '按需工作入口尚未启用')
        return response(await java(project_id, execution_id, 'POST', 'task-commands', body.model_dump(mode='json')))

    @router.post(prefix + '/task-commands/{command_id}/reconcile')
    async def task_reconcile(project_id: UUID, execution_id: UUID, command_id: UUID, request: Request):
        browser_write(request)
        return response(await java(project_id, execution_id, 'POST', f'task-commands/{command_id}/reconcile', {}))

    @router.post(prefix + '/stop')
    async def stop(project_id: UUID, execution_id: UUID, request: Request):
        browser_write(request)
        # Closing is durable and revokes all future model/source dispatches,
        # even if native cancellation loses its response. It is not pause/resume.
        closed = await java(project_id, execution_id, 'POST', 'close', {})
        pending = []
        for thread in closed.get('native_threads', [str(execution_id)]):
            thread = str(UUID(str(thread)))
            try:
                for run in await service.all_runs(thread):
                    if run['status'] in {'pending', 'running'}:
                        await service.sdk.runs.cancel(thread, run['run_id'], action='interrupt')
            except Exception:
                pending.append(thread)
        return response({'execution_closed': True, 'native_stop_pending': pending,
                         'new_model_requests_authorized': False})
