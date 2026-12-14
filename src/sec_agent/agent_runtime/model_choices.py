"""Provider model capabilities for ordinary research and private conversations.

The official directory determines visibility. These tables describe the tested
wire format and Standard USD prices per million tokens, in currency micros.
"""
from typing import Literal

Effort = Literal['default', 'none', 'low', 'medium', 'high', 'xhigh', 'max']
GPT = Literal['gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.1-sol', 'gpt-6.1-terra',
              'gpt-6-sol', 'gpt-6-astra', 'gpt-6-luna']
DS = frozenset(('deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-pro'))
# Standard, 30 minute cache. Input, cached read, cache write, output.
# https://developers.openai.com/api/docs/pricing
RATES = {
    'gpt-6.3-astra': (8000000, 400000, 10000000, 40000000),
    'gpt-6.2-sol': (2000000, 100000, 2500000, 10000000),
    'gpt-6.2-astra': (8000000, 400000, 10000000, 40000000),
    'gpt-6.1-sol': (2000000, 100000, 2500000, 10000000),
    'gpt-6.1-terra': (1000000, 50000, 1250000, 5000000),
    'gpt-6-sol': (2000000, 200000, 2500000, 10000000),
    'gpt-6-astra': (10000000, 1000000, 12500000, 50000000),
    'gpt-6-luna': (100000, 10000, 125000, 500000),
}
RATE_VERSION = 'openai-standard-usd-30m-20261207'


def provider(model):
    return 'openai' if model in RATES else 'deepseek'


def efforts(model):
    if model in DS:
        return ['none', 'low', 'high', 'max']
    if model in RATES:
        off = ['none'] if model in ('gpt-6.1-terra', 'gpt-6-sol', 'gpt-6-luna') else []
        return off + ['low', 'medium', 'high', 'xhigh', 'max']
    return []


def effort_for(model, requested):
    if requested in (None, 'default'):
        return 'medium' if model in RATES else 'default'
    if requested not in efforts(model):
        raise ValueError('unsupported_reasoning_effort')
    return requested


def apply_effort(profile, requested):
    effort = effort_for(profile['model'], requested)
    if effort == 'default':
        return profile
    return dict(profile, thinking='disabled' if effort == 'none' else 'enabled',
                reasoning_effort='high' if effort == 'none' else effort)


def configure_node(node, requested, *, model=None):
    """Keep the recorded budget basis aligned with the actual role and provider."""
    if model is not None:
        node['profile'] = dict(node['profile'], model=model)
    name = node['profile']['model']
    effort = effort_for(name, requested)
    if effort == 'default':
        return
    node['profile'] = apply_effort(node['profile'], effort)
    budget = node['budget']
    budget['reasoning_profile'] = 'agentic_message_history_thinking_' + node['profile']['thinking']
    budget['comparable_run_evidence'] += (
        f' Thread selects {name}, reasoning effort {effort}. Keep role limits,'
        ' verify quality independently and stop on transport failure.')


def charge(model, inputs, hits, writes, outputs):
    if (any(type(v) is not int or v < 0 for v in (inputs, hits, writes, outputs))
            or hits + writes > inputs):
        raise ValueError('inconsistent_token_counts')
    miss, read, write, output = RATES[model]
    prompt = (inputs - hits - writes) * miss + hits * read + writes * write
    generated = outputs * output
    if inputs > 272000:
        prompt *= 2
        generated = generated * 3 // 2
    return (prompt + generated + 999999) // 1000000


def price(model):
    miss, hit, _, output = RATES[model]
    return dict(version=RATE_VERSION, model=model, currency='USD',
                input_miss=miss, input_hit=hit, output=output)


def usd_budget_id(row):
    from uuid import uuid5, NAMESPACE_URL
    return str(uuid5(NAMESPACE_URL, 'fin/openai/' + '/'.join(
        row[k] for k in ('organization_id', 'payer_id', 'budget_id'))))


def funded(row):
    return (row.get('openai_account') or {}).get('budget_id') == usd_budget_id(row)


# Reasoning, tool arguments and public text share one Responses output budget.
# The catalog and the wire must agree even when upgrading an older config mount.
CHAT_OUTPUT_TOKENS = 32768


def text_cost(price, inputs, outputs):
    """Round up once in ledger micros. Assume every prompt token misses the cache."""
    total = inputs * max(price['input_hit'], price['input_miss']) + outputs * price['output']
    return (total + 999999) // 1000000


def text_admission(price, legacy):
    # A planning threshold for exploration and writing. No money moves here.
    if not {"input_hit", "input_miss", "output"} <= price.keys():
        return legacy
    return min(legacy, max(1, 2 * text_cost(price, 32768, CHAT_OUTPUT_TOKENS)))


def text_reservation(price, payload):
    """Budget the serialized text, tool schemas and full generation cap at peak rates.

    UTF-8 bytes overestimate normal text token counts. Allow extra framing per
    container, including chat roles and tool parameters. Media and implicit
    output caps use the provider limits. Never use observed cache hits to admit.
    """
    import json
    window = 1048576
    if payload.get('max_tokens') is not None and payload.get('max_completion_tokens') is not None:
        raise ValueError('ambiguous_generation_limit')
    output = payload.get('max_tokens')
    if output is None:
        output = payload.get('max_completion_tokens')
    if output is None:
        output = 393216
    if type(output) is not int or output <= 0:
        raise ValueError('invalid_generation_limit')
    stack = [payload]
    frames = 0
    media = False
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            frames += 1
            if v.get('type') in ('image_url', 'input_image', 'file', 'audio', 'input_audio', 'video_url'):
                media = True
            stack.extend(v.values())
        elif isinstance(v, (list, tuple)):
            stack.extend(v)
    size = len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf8'))
    inputs = window if media else min(window, size + 4096 + 32 * frames)
    return dict(reservation_basis='deepseek_wire_v1', input_byte_count=size,
                input_allowance_tokens=inputs, output_cap_tokens=output,
                reservation_micros=max(1, text_cost(price, inputs, output)))


def conversation_budget(budget):
    limit = max(CHAT_OUTPUT_TOKENS, budget.get('max_output_tokens') or 0)
    return dict(budget, max_output_tokens=limit, comparable_run_evidence=(
        budget['comparable_run_evidence'][:700] +
        f' Main chat allows {limit} combined reasoning, arguments and prose tokens. '
        'Earlier high-effort calls exhausted a short tool output allowance. '
        'Stop on incomplete output, without replay.'))


def openai_offer(row, model, *, legacy_signature=False):
    # The project membership and the two original research scopes stay unchanged.
    # Pin the USD account independently of future DeepSeek tariff additions.
    # Stable even for an unfunded draft. Permission is independently checked at dispatch.
    return {**{k: v for k, v in row.items() if k not in ('additional_models','openai_account')},
            'budget_id': usd_budget_id(row), 'prices': [price(model)],
            'roles': {k: dict(delivery=v['delivery'],
                            reservation_micros=charge(model, 2048, 0, 2048, (3000 if legacy_signature else CHAT_OUTPUT_TOKENS) if k=='conversation' else 8000),
                            reservation_basis='Minimum admission only. Count the prepared Responses input, allow 2048 extra tokens, reserve full 30m cache writes and the role output ceiling at Standard rates including long-context uplift. Stop on failure.')
                      for k,v in row['roles'].items()}}
