"""Operator-configured retrieval transport; never model-supplied proxies."""
from collections import OrderedDict
import json
import os
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit, unquote


_dns_cache = OrderedDict()
_dns_lock = Lock()


def public_dns_proxy():
    """Enable a public resolver only on the operator's existing HTTPS egress."""
    mode = os.environ.get('FIN_PUBLIC_DNS_MODE', 'system')
    if mode == 'system':
        return None
    if mode != 'google_doh' or not (proxy := proxy_url()):
        raise ValueError('public_dns_mode_requires_configured_proxy')
    return proxy


def resolve_public_dns(host, proxy):
    import httpx

    key = (host, proxy)
    with _dns_lock:
        cached = _dns_cache.get(key)
        if cached and cached[0] > monotonic():
            _dns_cache.move_to_end(key)
            return cached[1]
    addresses, ttl = [], 300
    with httpx.Client(proxy=proxy, trust_env=False, follow_redirects=False, timeout=4) as client:
        for kind in (1, 28):  # A and AAAA
            with client.stream('GET', 'https://dns.google/resolve', params={'name':host,'type':kind},
                               headers={'Accept':'application/dns-json'}) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes():
                    payload.extend(chunk)
                    if len(payload) > 64 * 1024:
                        raise ValueError('public_dns_response_too_large')
            result = json.loads(payload)
            [question] = result['Question']
            if question['name'].rstrip('.').casefold() != host.casefold() or question['type'] != kind or result.get('TC'):
                raise ValueError('public_dns_question_mismatch')
            if result['Status'] == 3:
                return ()
            if result['Status'] != 0:
                raise ValueError('public_dns_resolution_unsuccessful')
            for answer in result.get('Answer', ()):
                if answer['type'] in (5, kind):
                    ttl = min(ttl, int(answer['TTL']))
                if answer['type'] == kind:
                    addresses.append(answer['data'])
    addresses = tuple(dict.fromkeys(addresses))
    if addresses and ttl > 0:
        with _dns_lock:
            _dns_cache[key] = (monotonic() + ttl, addresses)
            _dns_cache.move_to_end(key)
            while len(_dns_cache) > 256:
                _dns_cache.popitem(last=False)
    return addresses


def proxy_url():
    value = os.environ.get('FIN_PUBLIC_HTTPS_PROXY', '').strip()
    return _validated_proxy(value)


def _validated_proxy(value):
    if not value:
        return None
    p = urlsplit(value)
    if p.scheme not in {'http', 'https', 'socks5', 'socks5h'} or not p.hostname or not p.port or p.path not in {'','/'} or p.query or p.fragment:
        raise ValueError('public_proxy_configuration_invalid')
    return value


def forbidden_retry_options():
    """One alternate transport, only when the initial route was not explicit."""
    if proxy_url():
        return None
    value = os.environ.get('FIN_PUBLIC_403_PROXY', '').strip()
    if not value and os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
                enabled = winreg.QueryValueEx(key, 'ProxyEnable')[0]
                server = winreg.QueryValueEx(key, 'ProxyServer')[0]
            if enabled:
                entries = dict(part.split('=', 1) for part in server.split(';') if '=' in part)
                value = entries.get('https', entries.get('http', server if not entries else ''))
                if value and '://' not in value:
                    value = 'http://' + value
        except OSError:
            return None
    value = _validated_proxy(value)
    if not value:
        return None
    # Do not label the same environment proxy as a new route.
    initial = os.environ.get('HTTPS_PROXY', os.environ.get('https_proxy',
        os.environ.get('ALL_PROXY', os.environ.get('all_proxy', ''))))
    if initial.rstrip('/') == value.rstrip('/'):
        return None
    return {'proxy': value, 'trust_env': False}


def http_options():
    value = proxy_url()
    return {'proxy': value, 'trust_env': False} if value else {}


def browser_options():
    value = proxy_url()
    if not value:
        return {}
    p = urlsplit(value)
    host = f'[{p.hostname}]' if ':' in p.hostname else p.hostname
    proxy = {'server': f'{p.scheme}://{host}:{p.port}'}
    if p.username:
        proxy['username'] = unquote(p.username)
    if p.password:
        proxy['password'] = unquote(p.password)
    return {'proxy': proxy}


def network_feedback():
    return {'kind':'public_network_route',
        'route':'configured_proxy' if proxy_url() else 'default_network',
        'meaning':'公开 HTTP、DDGS、Playwright 和 DS Search/Fetch 支持宿主配置的代理。公开网页HTTP 403在尚未使用已配置代理时，自动通过本机代理重试一次；Windows可读取启用的系统代理，容器使用宿主配置。已走代理不重复同一路径；代理后仍403继续返回访问障碍。429不触发该重试。连接、DNS、TLS、超时可请求宿主核验代理通道；模型不能自行指定代理地址。'}
