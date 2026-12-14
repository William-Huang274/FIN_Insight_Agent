"""Read only documented provider metadata. No inference probes or browser credentials."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import re
import threading
import time

import httpx

from sec_agent.adapters.model_dispatch_store import DispatchBlocked

ENDPOINTS = {'deepseek': 'https://api.deepseek.com/models', 'openai': 'https://api.openai.com/v1/models'}
DEEPSEEK = frozenset({'deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-pro'})
_cache = {}
_locks = [threading.Lock() for _ in range(32)]


def _money(value):
    if not isinstance(value, str) or not re.fullmatch(r'-?[0-9]{1,24}(?:[.][0-9]{1,16})?', value):
        raise ValueError('balance')
    return value


def _balance(data):
    rows = data['balance_infos']
    if type(data['is_available']) is not bool or not isinstance(rows, list) or not rows:
        raise ValueError('balance')
    amounts = []
    for r in rows:
        if r['currency'] not in ('CNY', 'USD') or any(v['currency'] == r['currency'] for v in amounts):
            raise ValueError('currency')
        amounts.append(dict(currency=r['currency'], total=_money(r['total_balance']),
                            granted=_money(r['granted_balance']), topped_up=_money(r['topped_up_balance'])))
    return data['is_available'] and any(Decimal(a['total']) > 0 for a in amounts), amounts


def _read(client, url):
    with client.stream('GET', url) as response:
        if (response.status_code in (408, 502, 503, 504)
                and 'location' not in response.headers and 'retry-after' not in response.headers):
            raise httpx.ReadError("metadata temporarily unavailable")
        if response.status_code in (401, 403):
            expired = False
            if response.status_code == 401:
                try:
                    response.read()
                    expired = 'expired' in str(response.json()['error']['message']).lower()
                except Exception:
                    pass
            raise PermissionError('服务商提示凭据已过期，请管理员更新。' if expired else '服务商拒绝鉴权或目录访问，请核对凭据和权限。')
        if response.status_code != 200:
            raise ValueError('metadata unavailable')
        content = bytearray()
        for block in response.iter_bytes():
            if len(content) + len(block) > 4_000_000:
                raise ValueError('metadata too large')
            content.extend(block)
        import json
        return json.loads(content)


def _empty(provider):
    return dict(id=provider, auth='api_key', status='unavailable', reason='暂时无法核对服务商模型目录。',
                checked_at=datetime.now(timezone.utc).isoformat(), models=[], balances=[],
                balance_status='unsupported' if provider == 'openai' else 'unavailable')


def fetch(provider, credential, transport=None):
    result = _empty(provider)
    # Never follow a redirect, send a prompt, forward cookies, or echo arbitrary error bodies.
    with httpx.Client(timeout=httpx.Timeout(20, connect=12), trust_env=False, follow_redirects=False,
                      headers={'Authorization': 'Bearer ' + credential}, transport=transport) as client:
        try:
            # Only public model metadata GETs can reconnect. No generation, balance
            # mutation, credential rejection or rate limit is retried here.
            for delay in (0.4, 1.2, None):
                try:
                    data = _read(client, ENDPOINTS[provider])['data']
                    break
                except httpx.TransportError:
                    if delay is None:
                        raise
                    time.sleep(delay)
            if not isinstance(data, list):
                raise ValueError('models')
            ids = {entry['id'] for entry in data}
            if not all(isinstance(name, str) and re.fullmatch(r'[a-zA-Z0-9_./:@+-]{1,256}', name) for name in ids):
                raise ValueError('model id')
            result.update(status='ok', reason='', models=sorted(ids))
        except PermissionError as exc:
            result.update(status='denied', reason=str(exc))
        except httpx.TimeoutException:
            result['reason'] = '连接服务商或读取模型目录超时，请稍后刷新。'
        except httpx.TransportError:
            result['reason'] = '暂时无法连接服务商，请核对网络后刷新。'
        except Exception:
            pass
        if provider == 'deepseek' and result['status'] != 'denied':
            try:
                ok, amounts = _balance(_read(client, 'https://api.deepseek.com/user/balance'))
                result.update(balance_status='ok', balances=amounts, provider_available=ok,
                              balance_checked_at=datetime.now(timezone.utc).isoformat())
            except Exception:
                result['balance_status'] = 'unavailable'
    return result


def read(row, provider, env, *, refresh=False):
    from .project_sponsorship import key_path
    try:
        secret = key_path(row, env, provider).read_text('ascii').strip()
        if not secret or any(ch.isspace() for ch in secret):
            raise ValueError('credential')
    except (OSError, ValueError, KeyError, DispatchBlocked):
        return dict(_empty(provider), status='missing', reason='组织尚未配置可读的服务商凭据。')
    return cached(('organization', row['organization_id'], provider), provider, secret, refresh)


_balance_attempt = {}


def renew_balance(snapshot, credential, transport=None):
    """Refresh only balance fields. Call under the same credential lock as catalog reads."""
    result=dict(snapshot)
    try:
        with httpx.Client(timeout=httpx.Timeout(6,connect=4),trust_env=False,follow_redirects=False,
                          headers={"Authorization":"Bearer "+credential},transport=transport) as client:
            ok, amounts=_balance(_read(client,'https://api.deepseek.com/user/balance'))
        result.update(balance_status="ok",balances=amounts,provider_available=ok,
                      balance_checked_at=datetime.now(timezone.utc).isoformat())
    except Exception:
        result.update(balance_status="unavailable",balances=[])
        result.pop("balance_checked_at",None)
        result.pop("provider_available",None)
    return result


def cached(key, provider, secret, refresh):
    fingerprint = hashlib.sha256(secret.encode()).digest()
    with _locks[hash(key) % len(_locks)]:
        known, checked, value = _cache.get(key, (None, 0, {}))
        ttl = 2 if refresh else (300 if value.get('status') == 'ok' else 30)
        if fingerprint != known or time.monotonic() - checked >= ttl:
            value = fetch(provider, secret)
            _cache[key] = (fingerprint, time.monotonic(), value)
            _balance_attempt[key]=time.monotonic()
        elif provider=="deepseek" and value.get("status")=="ok" and time.monotonic()-_balance_attempt.get(key,checked)>=20:
            value=renew_balance(value,secret)
            _cache[key]=(fingerprint,checked,value)
            _balance_attempt[key]=time.monotonic()
        return deepcopy(value)


def personal(owner, env, refresh):
    from .personal_research_keys import ResearchKeys
    from .research_budget import personal_budget_status, budget_from_host
    from .project_sponsorship import settings_from
    keys = ResearchKeys.configured()
    if not keys or not keys.contains(owner):
        return []
    value = cached(('personal', owner, 'deepseek'), 'deepseek', keys.read(owner).get_secret_value(), refresh)
    scopes = personal_budget_status(owner, env)
    view = public(value, [], admin=True)
    for item in view['models']:
        eligible = []
        if item['executable']:
            for purpose, info in scopes.items():
                if info['status'] == 'unmetered':
                    eligible.append(purpose)
                elif info['status'] == 'available':
                    meta = dict(owner_id=owner, surface='research_workbench')
                    if purpose == 'conversation':
                        meta.update(surface='finsight_general_conversation', graph='conversation_session')
                    budget = budget_from_host({**settings_from(env), 'model_budget_bindings': {}},
                                              thread_id='', metadata=meta, environment=env)
                    wire = 'deepseek-v4-flash' if item['id'] == 'deepseek-flash' else item['id']
                    if budget and wire in budget.prices:
                        eligible.append(purpose)
            why = unavailable(value, item['id']) or ('' if eligible else '请核对个人用途授权及可用额度。')
            item.update(funded=bool(eligible), authorized=bool(eligible), enabled=not why, reason=why, purposes=eligible)
    return [view]


def unavailable(snapshot, model):
    if snapshot['status'] != 'ok':
        return snapshot['reason']
    if model not in snapshot['models']:
        return '当前服务商目录没有列出这个模型。'
    if snapshot.get('provider_available') is False:
        return '服务商返回余额不可用。'
    return ''


def public(snapshot, allowed, *, admin, blocked=''):
    view = deepcopy(snapshot)
    if not admin and view['balance_status'] != 'unsupported':
        view.update(balance_status='private', balances=[])
    rows = []
    for name in snapshot['models']:
        from . import model_choices as choices
        executable = bool(choices.efforts(name)) and choices.provider(name) == snapshot['id']
        funded = executable and name in allowed
        reason = unavailable(snapshot, name)
        if not executable:
            reason = '当前个人问答和研究入口还没有该模型的执行适配。'
        elif not funded:
            reason = '本项目经费尚未授权该模型或未配置计价。'
        reason = reason or blocked
        rows.append(dict(id=name, listed=True, primary=executable,
                         reasoning_efforts=choices.efforts(name) if executable else [],
                         default_reasoning_effort=choices.effort_for(name, None) if executable else None,
                         currency='USD' if snapshot['id']=='openai' else 'CNY', funded=funded, can_draft=executable, executable=executable, authorized=funded, enabled=not reason,
                         purposes=['conversation', 'research'] if executable else [], reason=reason))
    return dict(view, models=rows)
