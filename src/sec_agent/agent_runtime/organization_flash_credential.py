"""Use an organization-owned Flash credential for an explicitly funded execution."""
from pathlib import Path
from uuid import UUID


def bound_flash_key(settings, environment, grant, execution_id, execution, budget):
    binding = settings.get('organization_flash_bindings', {}).get(execution_id)
    if binding is None:
        return None
    scope = {field: grant[field] for field in ('organization_id', 'project_id', 'draft_id', 'manifest_digest')}
    owner = 'organization:' + scope['organization_id']
    if (binding != scope or execution.model not in {'default', 'deepseek-flash'} or execution.runtime_profile
            or budget is None or budget.owner != owner or 'deepseek-flash' not in budget.prices
            or 'lead' not in budget.roles):
        raise ValueError('organization_flash_binding_mismatch')
    root = Path(environment['FINSIGHT_ORGANIZATION_MODEL_KEYS']).resolve(strict=True)
    directory = root / str(UUID(scope['organization_id']))
    key = directory / 'deepseek.key'
    if (key.resolve(strict=True) != key or not key.is_file() or not 0 < key.stat().st_size <= 4096):
        raise ValueError('organization_flash_credentials_unavailable')
    return key.read_text(encoding='ascii').strip()
