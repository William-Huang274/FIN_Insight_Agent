"""One summary policy for the main conversation and delegated native work."""
import json
from types import SimpleNamespace
from pydantic import SecretStr


def summary_middleware(specification, *, api_key: SecretStr, public, private, access_check, budget_scope, reasoning_effort=None):
    from .model_context import RequestSummaryMiddleware
    from .deepseek_structured_agents import DeepSeekModelProfile, TokenBudgetBasis
    from .case_review_agent import CaseModelAudit, case_chat_model
    spec = specification['summary']
    summary = spec['profile']
    if getattr(budget_scope, 'sponsorship', None):
        summary = dict(summary, model=budget_scope.sponsorship.get('model', 'deepseek-flash'))
    from .model_choices import configure_node
    node = dict(profile=summary, budget=dict(spec['budget']))
    scope = getattr(budget_scope, 'sponsorship', None)
    configure_node(node, (scope or {}).get('reasoning_effort', reasoning_effort))
    profile = DeepSeekModelProfile.model_validate(node['profile'])
    basis = TokenBudgetBasis.model_validate_json(json.dumps(node['budget']))
    audit = CaseModelAudit(actor='conversation_summary', profile=profile, basis=basis,
        public_sink=public, private_sink=private, source_access_check=access_check,
        dispatch_guard=budget_scope.guard('context_summary', profile) if budget_scope else None)
    audit.working_note_context = lambda: ''
    policy = specification.get('context_editing', {}).get('policy', 'legacy_window')
    model = case_chat_model(profile, basis, SimpleNamespace(base_url='https://api.deepseek.com'),
        api_key,
        # The middleware already selected and projected this bounded prefix.
        # At SDK serialization preserve the same lossless policy, without a
        # second navigation retirement or legacy release_history pass.
        context_editing={'policy': policy, 'trigger_tokens': None} if policy == 'continuous_surface' else None)
    return RequestSummaryMiddleware(model=model, audited_model=audit.model_runnable(model),
        trigger_tokens=spec['trigger_tokens'], keep_tokens=spec['keep_tokens'],
        max_summaries=4 if policy == 'continuous_surface' and spec.get('per_user_turn') else 2,
        per_user_turn=spec.get('per_user_turn', False),
        context_policy=policy,
        segment_tokens=spec.get('segment_tokens', 32000),
        segment_characters=spec.get('segment_characters', 120000),
        target_tokens=spec.get('target_tokens', 2000),
        audited_model_factory=lambda tools: audit.model_runnable(model, tools=tools),
        navigation_trigger_tokens=specification.get('context_editing', {}).get('trigger_tokens'))
