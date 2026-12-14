"""A project can pay for a private thread. Its owner and its payer stay distinct."""
import hashlib
import hmac
import json
import os
from datetime import date
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sec_agent.adapters.model_dispatch_store import DispatchBlocked

from . import model_choices as choices

FLASH = 'deepseek-flash'
SURFACES = {'research_workbench': 'research_session',
            'finsight_general_conversation': 'conversation_session'}


class SponsorshipRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project_id: UUID
    preferred_execution_id: UUID | None = None
    model: str | None = Field(default=None, min_length=1, max_length=256)
    reasoning_effort: choices.Effort | None = None
    session_limit_micros: int | None = Field(default=None, strict=True, ge=0, le=9007199254740991)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sign(domain, data, env):
    key = env.get('FINSIGHT_ORGANIZATION_RUNTIME_SECRET', '').encode()
    if len(key) < 32:
        raise DispatchBlocked('project_sponsor_signing_unavailable')
    return hmac.digest(key, b'fin-private-project-v1/' + domain + b'\0' + data, 'sha256').hex()


def settings_from(env):
    return json.loads(Path(env['FINSIGHT_REPORT_SESSION_SETTINGS']).read_text(encoding='utf-8'))


def matching(settings, owner, project):
    rows = [x for x in settings.get('project_sponsorships', [])
            if x.get('owner_id') == owner and x.get('project_id') == str(project)]
    if len(rows) != 1 or not owner or owner == 'local-pilot' or owner.startswith(('organization:', 'service:')):
        raise DispatchBlocked('private_project_not_sponsored')
    row = rows[0]
    if (not row.get('payer_id') or not row.get('budget_id')
            or any(str(UUID(row[k])) != row[k] for k in ('organization_id', 'project_id'))
            or [p['model'] for p in row['prices']] != [FLASH]):
        raise DispatchBlocked('private_project_policy_invalid')
    return row


def offer(row, model):
    """Pin one tariff and its role reservations. Adding an offer preserves existing signatures."""
    from .provider_catalog import DEEPSEEK
    if model in choices.RATES:
        return choices.openai_offer(row, model)
    base = {k: v for k, v in row.items() if k not in ('additional_models', 'openai_account')}
    if model == FLASH:
        return base
    other = row.get('additional_models', {}).get(model)
    if (model not in DEEPSEEK or not isinstance(other, dict) or not isinstance(other.get('roles'), dict)
            or other.get('price', {}).get('model') != model
            or other['price'].get('currency') != row['prices'][0].get('currency')):
        raise DispatchBlocked('private_project_model_not_authorized')
    return dict(base, prices=[other['price']], roles=other['roles'])


def issue(row, *, thread_id, surface, preferred, as_of, env, model=FLASH, reasoning_effort=None):
    fields = dict(owner_id=row['owner_id'], project_id=row['project_id'], organization_id=row['organization_id'],
                  thread_id=str(UUID(str(thread_id))), surface=surface,
                  preferred_execution_id=str(UUID(str(preferred))) if preferred else None,
                  as_of=date.fromisoformat(as_of).isoformat() if as_of else None,
                  policy=hashlib.sha256(encoded(offer(row, model))).hexdigest())
    effort = choices.effort_for(model, reasoning_effort)
    if effort != 'default':
        fields['reasoning_effort'] = effort
    if model != FLASH:
        fields['model'] = model
    return {**fields, 'signature': sign(b'thread', encoded(fields), env)}


def verified(scope, settings, env):
    if not isinstance(scope, dict):
        raise DispatchBlocked('private_project_invalid_scope')
    body = dict(scope)
    supplied = body.pop('signature', '')
    if not hmac.compare_digest(sign(b'thread', encoded(body), env), supplied):
        raise DispatchBlocked('private_project_invalid_signature')
    row = matching(settings, scope['owner_id'], scope['project_id'])
    if scope['organization_id'] != row['organization_id'] or scope['surface'] not in SURFACES:
        raise DispatchBlocked('private_project_policy_changed')
    model = scope.get('model', FLASH)
    if scope['policy'] != hashlib.sha256(encoded(offer(row, model))).hexdigest():
        # Old authenticated threads signed the previous *admission floor*. Rebuild
        # that exact digest using today's row (including grants, rates and payer).
        # Dispatch always uses the current offer and full wire reservation.
        if model not in choices.RATES or scope['policy'] != hashlib.sha256(encoded(
                choices.openai_offer(row, model, legacy_signature=True))).hexdigest():
            raise DispatchBlocked('private_project_policy_changed')
    return row


def for_thread(metadata, thread_id, settings, env):
    scope = metadata['sponsorship']
    row = verified(scope, settings, env)
    if (scope['thread_id'] != str(thread_id) or scope['owner_id'] != metadata.get('owner_id')
            or scope['surface'] != metadata.get('surface') or SURFACES[scope['surface']] != metadata.get('graph')
            or metadata.get('harness', 'native') != 'native'
            or any(metadata.get(k) for k in ('organization_id', 'organization_project_id', 'organization_grant',
                                               'organization_execution', 'personal_provider_key', 'business_intake'))
            or str(thread_id) in (settings.get('model_budget_bindings') or {})
            or str(thread_id) in (settings.get('service_flash_bindings') or {})):
        raise DispatchBlocked('private_project_thread_mismatch')
    return row


def public_scope(metadata):
    scope = metadata.get('sponsorship')
    return ({**{k: scope[k] for k in ('project_id', 'organization_id', 'preferred_execution_id')},
             'model': scope.get('model', FLASH),
             'reasoning_effort': scope.get('reasoning_effort', 'default')}
            if scope else None)


def key_path(row, env, provider='deepseek'):
    if provider not in ('openai', 'deepseek'):
        raise DispatchBlocked('private_project_provider_unavailable')
    root = Path(env['FINSIGHT_ORGANIZATION_MODEL_KEYS']).resolve(strict=True)
    path = root / str(UUID(row['organization_id'])) / (provider + '.key')
    if path.resolve(strict=True) != path or not path.is_file() or not 0 < path.stat().st_size <= 4096:
        raise DispatchBlocked('private_project_credential_unavailable')
    return path


def account(row, env):
    from .research_budget import ResearchBudget, TokenPrices, ModelDispatchStore
    db = ModelDispatchStore(env['FIN_MODEL_BUDGET_POSTGRES_URI'])
    db.require_runtime_role()
    snap = db.snapshot(row['payer_id'], row['budget_id'])
    price = TokenPrices(**row['prices'][0])
    from .provider_catalog import DEEPSEEK
    valid = (row['prices'][0] == choices.price(price.model)
             if price.model in choices.RATES else price.model in DEEPSEEK)
    if snap['currency'] != price.currency or not valid:
        raise DispatchBlocked('private_project_price_mismatch')
    return ResearchBudget(db, owner=row['payer_id'], budget=row['budget_id'],
                          prices={price.model: price}, roles=row['roles'], serial=True), snap


def sponsored_budget(settings, *, thread_id, metadata, environment):
    from .sponsored_sources import check_access
    row = for_thread(metadata, thread_id, settings, environment)
    scope = metadata['sponsorship']
    model = scope.get('model', FLASH)
    def require_account(current):
        if model in choices.RATES and not choices.funded(current):
            raise DispatchBlocked('openai_account_not_authorized')
    require_account(row)

    def authorize():
        require_account(for_thread(metadata, thread_id, settings_from(environment), environment))
        check_access(scope)
        from sec_agent.research_foundation.project_asset_access import task_access_check
        check = task_access_check({**environment, 'FINSIGHT_TASK_THREAD_ID': str(thread_id)})
        if not check:
            raise DispatchBlocked('private_project_storage_required')
        check()
        from .provider_catalog import read, unavailable
        if unavailable(read(row, choices.provider(model), environment), model):
            raise DispatchBlocked("sponsored_provider_unavailable")
    # Recheck authority before every reservation, including summaries and repairs.
    check_access(scope)
    budget, _ = account(offer(row, model), environment)
    budget.sponsorship = scope
    budget.authorize = authorize
    return budget


def sponsored_key(settings, env, thread_id, metadata, budget, model):
    from pydantic import SecretStr
    row = for_thread(metadata, thread_id, settings, env)
    if (model != metadata['sponsorship'].get('model', FLASH) or getattr(budget, 'sponsorship', None) != metadata['sponsorship']
            or budget.owner != row['payer_id'] or budget.budget != offer(row, model)['budget_id']
            or (model in choices.RATES and not choices.funded(row))):
        raise DispatchBlocked('private_project_model_mismatch')
    return SecretStr(key_path(row, env, choices.provider(model)).read_text(encoding='ascii').strip())
