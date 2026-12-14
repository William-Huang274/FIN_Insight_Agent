"""Host-owned binding of one research root to role budgets; no model authority."""
from .model_dispatch_guard import ModelDispatchGuard, TokenPrices
from sec_agent.adapters.model_dispatch_store import DispatchBlocked, ModelDispatchStore


class ResearchBudget:
    def __init__(self, store, *, owner, budget, prices, roles, serial=False):
        self.serial = serial
        self.sponsorship = self.authorize = None
        self.store, self.owner, self.budget = store, owner, budget
        self.prices, self.roles = dict(prices), dict(roles)

    def guard(self, role, profile):
        policy = self.roles.get(role)
        prices = self.prices.get(profile.model)
        if not isinstance(policy, dict) or prices is None:
            raise DispatchBlocked('research_role_budget_not_authorized')
        if set(policy) != {'reservation_micros', 'reservation_basis', 'delivery'} or type(policy['delivery']) is not bool:
            raise DispatchBlocked('research_role_budget_policy_invalid')
        target = (dict(member=self.sponsorship['owner_id'], thread=self.sponsorship['thread_id'])
                  if self.sponsorship else None)
        return ModelDispatchGuard(self.store, owner=self.owner, budget=self.budget, prices=prices,
                                  sponsored_usage=target,
                                  serial=self.serial, authorize=self.authorize, **policy)


def _personal_surface(metadata):
    if (any(metadata.get(k) for k in ('organization_id', 'organization_project_id', 'organization_grant',
                                      'organization_execution')) or str(metadata.get('owner_id', '')).startswith('organization:')):
        return None
    surface = metadata.get('surface')
    if surface == 'research_workbench':
        return 'research'
    if surface == 'finsight_general_conversation' and metadata.get('graph') == 'conversation_session':
        return 'conversation'
    return None


def service_flash_key(settings, environment, thread_id, metadata, budget, model):
    """A server operator may sponsor one service principal's exact funded execution.

    This never signs in as an organization or changes the thread's data permissions.
    No ordinary personal account, owner-wide budget, or caller-supplied path can use it.
    """
    if 'sponsorship' in metadata:
        from .project_sponsorship import sponsored_key
        return sponsored_key(settings, environment, thread_id, metadata, budget, model)
    grant = settings.get('service_flash_bindings', {}).get(thread_id)
    if grant is None:
        return None
    from pathlib import Path
    from uuid import UUID
    from pydantic import SecretStr
    exact = settings.get('model_budget_bindings', {}).get(thread_id) or {}
    owner = metadata.get('owner_id', '')
    surface = _personal_surface(metadata)
    if (not surface or not owner.startswith('service:') or metadata.get('personal_provider_key')
            or not budget or not budget.budget or budget.owner != owner
            or exact.get('owner_id') != owner or exact.get('budget_id') != budget.budget
            or model != 'deepseek-flash' or set(budget.prices) != {model}
            or grant.get('owner_id') != owner or grant.get('surface') != surface
            or grant.get('budget_id') != budget.budget):
        raise DispatchBlocked('service_flash_binding_mismatch')
    root = Path(environment['FINSIGHT_ORGANIZATION_MODEL_KEYS']).resolve(strict=True)
    path = root / str(UUID(grant['sponsor_organization_id'])) / 'deepseek.key'
    if path.resolve(strict=True) != path or not path.is_file() or not 0 < path.stat().st_size <= 4096:
        raise DispatchBlocked('service_flash_credential_unavailable')
    return SecretStr(path.read_text(encoding='ascii').strip())


def budget_from_host(settings, *, thread_id, metadata, environment):
    """Only mounted host settings bind thread/owner/root. Native input cannot mint money.

    Budgets must already exist in PostgreSQL. Enabling bindings makes missing or
    mismatching threads fail closed; there is no local-pilot owner fallback.
    """
    if 'sponsorship' in metadata:
        from .project_sponsorship import sponsored_budget
        return sponsored_budget(settings, thread_id=thread_id, metadata=metadata, environment=environment)
    bindings = settings.get('model_budget_bindings')
    personal = settings.get('personal_model_budget_bindings')
    if bindings is None and personal is None:
        return None
    binding = bindings.get(thread_id) if isinstance(bindings, dict) else None
    # A malformed explicit binding must never fall through to another account or pool.
    surface = _personal_surface(metadata)
    if (surface and isinstance(personal, dict) and isinstance(bindings or {}, dict)
            and thread_id not in (bindings or {})):
        pools = personal.get(metadata.get('owner_id'), {})
        binding = pools.get(surface) if isinstance(pools, dict) else None
    if not isinstance(binding, dict) or not metadata.get('owner_id') or binding.get('owner_id') != metadata['owner_id']:
        raise DispatchBlocked('research_budget_owner_binding_missing')
    dsn = environment.get('FIN_MODEL_BUDGET_POSTGRES_URI')
    if not dsn:
        raise DispatchBlocked('dedicated_model_budget_database_required')
    store = ModelDispatchStore(dsn)
    store.require_runtime_role()
    snapshot = store.snapshot(binding['owner_id'], binding['budget_id'])
    prices = {row['model']: TokenPrices(**row) for row in binding['prices']}
    if not prices or any(price.currency != snapshot['currency'] for price in prices.values()):
        raise DispatchBlocked('research_budget_price_currency_mismatch')
    return ResearchBudget(store, owner=binding['owner_id'], budget=binding['budget_id'],
                          prices=prices, roles=binding['roles'],
                          serial=thread_id in settings.get('service_flash_bindings', {}))


def personal_budget_status(owner, environment):
    """New-session guidance only. Never disclose other budgets or authorize a dispatch here."""
    import json
    from pathlib import Path

    labels = {
        'unmetered': '此部署未启用统一模型账本，模型服务仍可能收费。',
        'available': '已绑定账号额度。具体模型、角色和可用金额在发送前复核。',
        'unbound': '新会话尚未绑定此用途的账号额度。可先保存草稿，已有单独额度的会话不受此提示影响。',
        'insufficient': '账号可用额度不足以预留首次调用。可先保存草稿。',
        'unavailable': '暂时无法核实新会话额度，请检查服务配置。',
    }
    def check(purpose):
        try:
            path = environment.get('FINSIGHT_REPORT_SESSION_SETTINGS')
            settings = json.loads(Path(path).read_text(encoding='utf-8')) if path else {}
            if all(settings.get(k) is None for k in ('model_budget_bindings', 'personal_model_budget_bindings')):
                return 'unmetered'
            if not settings.get('personal_model_budget_bindings', {}).get(owner, {}).get(purpose):
                return 'unbound'
            metadata = dict(owner_id=owner, surface='research_workbench')
            if purpose == 'conversation':
                metadata.update(surface='finsight_general_conversation', graph='conversation_session')
            # No execution ID has been allocated yet. Only inspect the owner's explicit pool.
            pool = budget_from_host({**settings, 'model_budget_bindings': {}}, thread_id='',
                                    metadata=metadata, environment=environment)
            snapshot = pool.store.snapshot(owner, pool.budget)
            roles = ['conversation'] if purpose == 'conversation' else ['lead', 'specialist']
            available = snapshot['available_micros'] - snapshot.get('delivery_floor_micros', 0)
            return ('available' if all(0 < pool.roles[r]['reservation_micros'] <= available for r in roles)
                    else 'insufficient')
        except Exception:
            return 'unavailable'

    statuses = {purpose: check(purpose) for purpose in ('conversation', 'research')}
    return {purpose: dict(status=s, message=labels[s]) for purpose, s in statuses.items()}
