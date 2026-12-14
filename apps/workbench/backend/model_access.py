"""Authorized model directory and nested ceilings for private, organization-funded work."""
import asyncio
from hashlib import sha256
import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from sec_agent.adapters import model_controls as controls
from sec_agent.adapters.model_dispatch_store import DispatchBlocked
from sec_agent.agent_runtime import project_sponsorship as policy, provider_catalog as catalog
from sec_agent.agent_runtime import model_choices as mc
from .authentication import service_owner
from .business_transport import space_business_request
from . import private_funding as funding


def opaque(*fields):
    return sha256(policy.encoded(fields)).hexdigest()


def pool(row):
    return opaque(row['organization_id'], row['payer_id'], row['budget_id'])


def default_key(row):
    return opaque(row['owner_id'], row['project_id'])


def financials(row):
    budget, _ = policy.account(row, os.environ)
    return budget, controls.snapshot(budget.store, budget.owner, budget.budget)


def choices(row):
    return [policy.FLASH, *row.get('additional_models', {}), *(mc.RATES if mc.funded(row) else ())]


def ledger(row, provider):
    if provider == 'deepseek':
        return row
    if not mc.funded(row):
        raise HTTPException(409, '本项目尚无美元授权，可以保存草稿。')
    return policy.offer(row, next(iter(mc.RATES)))


def checked_effort(model, value):
    try:
        return mc.effort_for(model, value)
    except ValueError:
        raise HTTPException(409, '此模型不支持该思考强度。') from None


def preferred_effort(state, row, model):
    default, _ = preference(state, row)
    rule = state.rules.get(('default', default_key(row)), {})
    return checked_effort(model, rule.get('reasoning_effort') if model == default else None)


def reserve(row, model, surface=None):
    offer = policy.offer(row, model)
    roles = offer['roles']
    first = {'research_workbench': 'lead', 'finsight_general_conversation': 'conversation'}.get(surface)
    legacy = max(roles[r]['reservation_micros'] for r in ([first] if first else ['lead', 'conversation']))
    return mc.text_admission(offer['prices'][0], legacy) if model in mc.DS else legacy


def conversation_reserve_example(row, model):
    """A comparison scale, not a new spending floor or a ledger reservation."""
    if model not in mc.DS and model not in mc.RATES:
        return None
    offer = policy.offer(row, model)
    amount = offer['roles']['conversation']['reservation_micros']
    if model in mc.DS:
        price = offer['prices'][0]
        if not {'input_hit', 'input_miss', 'output'} <= price.keys():
            return None
        return max(mc.text_admission(price, amount),
                   2 * mc.text_cost(price, 131072, mc.CHAT_OUTPUT_TOKENS))
    return 2 * max(amount, mc.charge(model, 80000, 0, 80000, mc.CHAT_OUTPUT_TOKENS))


def preference(state, row):
    rule = state.rules.get(('default', default_key(row)), {})
    return rule.get('model') or policy.FLASH, rule.get('revision', 0)


def check_model(row, model):
    try:
        policy.offer(row, model)
    except DispatchBlocked:
        raise HTTPException(409, '当前资助没有授权这一模型。') from None


def select(row, *, model, thread_id, surface, initial_limit=None, draft=False, creating=False,
           reasoning_effort=None, with_effort=False):
    budget, defaults = financials(row)
    model = model or preference(defaults, row)[0]
    check_model(row, model)
    effort = (preferred_effort(defaults, row, model) if reasoning_effort is None
              else checked_effort(model, reasoning_effort))
    result = (model, effort) if with_effort else model
    state = defaults
    if model in mc.RATES:
        if draft and not mc.funded(row) and initial_limit is None:
            return result
        budget, state = financials(ledger(row, 'openai'))
    member = row['owner_id']
    available = state.scope(member, thread_id)['available_micros']
    if initial_limit is not None:
        if not creating or initial_limit > state.authorized:
            raise HTTPException(409, '会话限额超出原授权或不适用于已有会话。')
        available = min(initial_limit, available)
    if not draft:
        if available < reserve(row, model, surface):
            raise HTTPException(409, '共用、成员或会话可用额度低于该模型的启动门槛。可以先存草稿。')
        why = catalog.unavailable(catalog.read(row, mc.provider(model), os.environ), model)
        if why:
            raise HTTPException(409, why)
    if initial_limit is not None:
        controls.write(budget.store, budget.owner, budget.budget, actor=member, scope='thread',
                       target=thread_id, revision=0, limit=initial_limit)
    return result


async def membership(row):
    return await space_business_request(
        row['owner_id'], 'GET', 'organizations/' + row['organization_id'] + '/members'
    )


async def people(row, settings, provider='deepseek', *, members=None):
    owner = row['owner_id']
    if members is None:
        members = await membership(row)
    active = {m['subject']: m for m in members if m.get('active') is True}
    if owner not in active:
        raise HTTPException(403, '无法核实成员身份。')
    admin = active[owner].get('role') == 'admin'
    targets = {opaque('member', owner): (owner, '本人')}
    if admin:
        for other in settings.get('project_sponsorships', []):
            user = other['owner_id']
            if provider == 'openai' and not mc.funded(other):
                continue
            if user != owner and pool(ledger(other, provider)) == pool(ledger(row, provider)) and user in active:
                targets[opaque('member', user)] = (user, active[user].get('display_name') or '组织成员')
    return admin, targets


async def owned(service, tid, settings):
    try:
        thread = await service.sdk.threads.get(str(tid))
        meta = thread['metadata']
        if (str(thread['thread_id']) != str(tid) or meta.get('owner_id') != service_owner()):
            raise ValueError()
        row = policy.for_thread(meta, tid, settings, os.environ)
        await funding.permitted(row)
        return row, policy.public_scope(meta)
    except Exception:
        raise HTTPException(404, '没有可读的组织资助会话。') from None


def account_view(row, state, tid, admin, targets, provider):
    owner = row['owner_id']
    pool_id = pool(row)
    current = state.scope(owner, tid)
    limits = [dict(state.scope(), target_id=pool_id, label='组织共用账本', editable=admin, applies_to_me=True)]
    limits.extend(dict(state.scope(user), target_id=key, label=label, editable=admin, applies_to_me=user == owner)
                  for key, (user, label) in targets.items())
    if tid:
        limits.append(dict(current, target_id=tid, label='本会话', editable=True, applies_to_me=True))
    totals = controls.totals(state.rows)
    unattributed = controls.totals([r for r in state.rows if not r['member']])
    item = dict(provider=provider, funded=True, pool_id=pool_id,
                currency=state.currency, can_manage=admin, limits=limits,
                authorized_micros=state.authorized, used_micros=totals['used_micros'],
                held_micros=totals['held_micros'], unknown_micros=totals['unknown_micros'],
                pending_micros=totals['pending_micros'], unsettled_calls=[], available_micros=current['available_micros'],
                unattributed_micros=unattributed['used_micros'] + unattributed['held_micros'])
    return item, [dict(u, pool_id=pool_id) for u in state.usage(owner, tid)]


async def project_status(row, settings, tid, chosen, refresh):
    # Each read starts after project authorization. Do not serialize independent
    # currency checks behind a cold upstream catalog, share a grant across
    # requests, or mix balances when the two currencies use different payers.
    grants = {'deepseek': row}
    if mc.funded(row):
        grants['openai'] = ledger(row, 'openai')
    balances, *providers = await asyncio.gather(
        asyncio.gather(*(asyncio.to_thread(financials, grant) for grant in grants.values())),
        *(asyncio.to_thread(catalog.read, row, provider, os.environ, refresh=refresh)
          for provider in catalog.ENDPOINTS))
    by_provider = dict(zip(grants, balances, strict=True))
    _, state = by_provider['deepseek']
    # Check membership once after slow I/O and still compute provider-specific
    # visibility. Mutation routes obtain a new membership as before.
    members = await membership(row)
    default, revision = preference(state, row)
    selected = chosen['model'] if chosen else None
    active = mc.provider(selected)
    accounts, views, usage = {}, [], []
    for snapshot in providers:
        provider = snapshot['id']
        thread = tid if active == provider else None
        admin, targets = await people(row, settings, provider, members=members)
        if provider == 'openai' and provider not in grants:
            account = dict(provider=provider, funded=False, pool_id='', currency='USD', can_manage=False,
                           limits=[], authorized_micros=0, used_micros=0, held_micros=0,
                           pending_micros=0, unknown_micros=0, unsettled_calls=[],
                           available_micros=0, unattributed_micros=0)
        else:
            grant = grants[provider]
            budget, balance = by_provider[provider]
            account, charges = account_view(grant, balance, thread, admin, targets, provider)
            if thread and account['held_micros']:
                account['unsettled_calls'] = await asyncio.to_thread(
                    controls.unsettled_calls, budget, row['owner_id'], thread, balance.currency)
            if not tid or thread:
                usage.extend(charges)
        accounts[provider] = account
        view = catalog.public(snapshot, choices(row), admin=admin, blocked='')
        for model in view['models']:
            name = model['id']
            model.update(reservation_dynamic=name in mc.RATES or name in mc.DS,
                         can_draft=model['authorized'] or name in mc.RATES)
            if model['can_draft']:
                cost = reserve(row, name)
                model['reservation_micros'] = cost
                model['conversation_reserve_example_micros'] = conversation_reserve_example(row, name)
                if model['enabled'] and cost > account['available_micros']:
                    model.update(enabled=False, reason='可用额度低于启动门槛。实际按每次请求核算，长输入可能需要更多额度。')
        views.append(view)
    return dict(accounts[active], organization_id=row['organization_id'], project_id=row['project_id'],
                accounts=list(accounts.values()), providers=views, default_model=default,
                default_revision=revision, default_reasoning_effort=preferred_effort(state, row, default),
                selected_model=selected, selected_reasoning_effort=chosen and chosen['reasoning_effort']), usage


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project_id: UUID
    revision: int = Field(strict=True, ge=0, le=9007199254740991)


class Limit(Change):
    provider: Literal['deepseek','openai'] = 'deepseek'
    scope: Literal['pool', 'member', 'thread']
    target_id: str = Field(min_length=1, max_length=128)
    limit_micros: int | None = Field(strict=True, ge=0, le=9007199254740991)


class Default(Change):
    reasoning_effort: mc.Effort | None = None
    model: str | None = Field(min_length=1, max_length=256)


def response(**data):
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})


def settings_now():
    try:
        return policy.settings_from(os.environ) if os.environ.get('FINSIGHT_REPORT_SESSION_SETTINGS') else {}
    except (ValueError, OSError):
        raise HTTPException(503, '暂时无法核对模型配置。') from None


def router_for(service, browser_write):
    router = APIRouter(prefix='/model-access')
    from .model_connections import install
    install(router, browser_write)

    async def status(thread_id, refresh):
        settings = settings_now()
        owner = service_owner()
        chosen, failures = None, 0
        if thread_id:
            row, chosen = await owned(service, thread_id, settings)
            candidates = [row]
        else:
            candidates = [r for r in settings.get('project_sponsorships', []) if r.get('owner_id') == owner]
        items, usage = [], {}
        for candidate in candidates:
            try:
                row = await funding.lookup(owner, candidate['project_id'])
                item, costs = await project_status(row, settings, str(thread_id) if thread_id else None, chosen, refresh)
                items.append(item)
                for account in item['accounts']:
                    key = account['pool_id']
                    if key:
                        usage[key] = [c for c in costs if c['pool_id'] == key]
            except Exception:
                failures += 1
        if failures and not items:
            raise HTTPException(503, '无法核对当前项目的权限或账本，请刷新。')
        personal = []
        if not thread_id:
            try:
                personal = await asyncio.to_thread(catalog.personal, owner, os.environ, refresh)
            except Exception:
                failures += 1
        return response(items=items, usage=[c for rows in usage.values() for c in rows],
                        personal_providers=personal, partial=bool(failures))

    @router.get('')
    async def get(thread_id: UUID | None = None):
        return await status(thread_id, False)

    @router.post('/refresh')
    async def refresh(request: Request, thread_id: UUID | None = None):
        browser_write(request)
        return await status(thread_id, True)

    async def update(row, revision, **fields):
        def save():
            budget, _ = policy.account(row, os.environ)
            controls.write(budget.store, budget.owner, budget.budget, actor=row['owner_id'], revision=revision, **fields)
        try:
            await asyncio.to_thread(save)
        except DispatchBlocked:
            raise HTTPException(409, '设置已变更、不可用或超过原授权。请刷新核对。') from None
        return response(ok=True)

    @router.put('/limit')
    async def change_limit(request: Request, body: Limit):
        browser_write(request)
        row = await funding.lookup(service_owner(), body.project_id)
        settings = settings_now()
        grant = ledger(row, body.provider)
        if body.scope == 'thread':
            try:
                tid = UUID(body.target_id)
            except ValueError:
                raise HTTPException(404, '会话不存在。') from None
            original, chosen = await owned(service, tid, settings)
            if original != row or mc.provider(chosen['model']) != body.provider:
                raise HTTPException(404, '会话不在本项目。')
            target = str(tid)
        else:
            admin, targets = await people(row, settings, body.provider)
            if not admin:
                raise HTTPException(403, '仅组织管理员可调整共用和成员限额。')
            if body.scope == 'pool' and body.target_id == pool(grant):
                target = '*'
            elif body.scope == 'member' and body.target_id in targets:
                target = targets[body.target_id][0]
            else:
                raise HTTPException(404, '不能调整这个目标。')
        return await update(grant, body.revision, scope=body.scope, target=target, limit=body.limit_micros)

    @router.put('/default')
    async def change_default(request: Request, body: Default):
        browser_write(request)
        row = await funding.lookup(service_owner(), body.project_id)
        if body.model is not None:
            check_model(row, body.model)
            ledger(row, mc.provider(body.model))
            checked_effort(body.model, body.reasoning_effort)
            snapshot = await asyncio.to_thread(catalog.read, row, mc.provider(body.model), os.environ)
            why = catalog.unavailable(snapshot, body.model)
            if why:
                raise HTTPException(409, why)
        return await update(row, body.revision, scope='default', target=default_key(row), model=body.model,
                            reasoning_effort=body.reasoning_effort if body.model else None)

    return router
