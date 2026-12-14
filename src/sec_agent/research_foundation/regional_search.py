"""Thin discovery adapter to a maintained SearXNG service.

Engine parsing/ranking belongs to SearXNG. FIN still verifies publication dates,
reads originals and binds citations through the existing discovery/capture path.
"""
from __future__ import annotations

import os
import re
from typing import Literal
from urllib.parse import urlsplit

import httpx

from .external_sources import ExternalSourceError, ProviderHit, _engine_http, _host_in_domains

SearchBackend = Literal['auto', 'bing', 'bing_china', 'baidu', 'github', 'bilibili']
ENGINES = {'bing': 'bing', 'bing_china': 'bing china', 'baidu': 'baidu',
           'github': 'github', 'bilibili': 'bilibili', 'yahoo': 'yahoo',
           'yandex': 'yandex', 'naver': 'naver'}
_GENERAL_ENGINES = {'bing', 'bing_china', 'yahoo', 'yandex', 'naver'}


def _auto_engines():
    value = os.environ.get('FIN_SEARXNG_AUTO_ENGINES')
    if value is None:
        return ('bing', 'bing_china')
    configured = tuple(dict.fromkeys(name.strip() for name in value.split(',')))
    if any(name not in _GENERAL_ENGINES for name in configured):
        raise ExternalSourceError('searxng_auto_engines_invalid')
    return configured


def search_availability():
    """Deployment health overrides, not a claim that configured engines work."""
    disabled = {name.strip() for name in os.environ.get('FIN_SEARCH_DISABLED_BACKENDS', '').split(',')}
    return {'disabled_backends': [name for name in ENGINES if name in disabled],
            'reason': os.environ.get('FIN_SEARCH_DISABLED_REASON', 'deployment_health_check_failed'),
            'alternative': {'tool': 'read_public_source',
                            'arguments': {'operation': 'search', 'search_backend': 'auto'},
                            'instruction': 'Keep your original query; auto skips disabled engines. '
                                           'This is a retrieval fault, not evidence that information is absent.'}}


class SearxNGProvider:
    provider_id = 'searxng'
    filters_discovery_domains = True

    def __init__(self, endpoint: str | None = None, *, transport=None):
        self.endpoint = (endpoint or os.environ.get('FIN_SEARXNG_URL', '')).rstrip('/')
        self.transport = transport
        if self.endpoint:
            parsed = urlsplit(self.endpoint)
            if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.query or parsed.fragment or parsed.username:
                raise ValueError('searxng_endpoint_invalid')

    async def search(self, request):
        if not self.endpoint:
            raise ExternalSourceError('searxng_not_configured')
        backend = getattr(request, 'search_backend', 'auto')
        availability = search_availability()
        disabled = set(availability['disabled_backends'])
        selected = (backend,) if backend != 'auto' else _auto_engines()
        enabled = [name for name in selected if name not in disabled]
        if not enabled:
            observed = _engine_http.get()
            if observed is not None:
                for name in selected:
                    observed['searxng:' + ENGINES[name]] = 'disabled: ' + availability['reason'][:120]
            raise ExternalSourceError('searxng_selected_engines_disabled_use_auto_or_other_backend')
        requested_engines = {ENGINES[name] for name in enabled}
        engines = ','.join(ENGINES[name] for name in enabled)
        domains = getattr(request, 'include_domains', ())
        language = getattr(request, 'search_language', None)
        if not language:
            if backend in {'bing_china', 'baidu', 'bilibili'}:
                language = 'zh-CN'
            elif backend == 'auto' and re.search(r'[\u3040-\u30ff]', request.query):
                language = 'ja-JP'
            elif backend == 'auto' and re.search(r'[\uac00-\ud7af]', request.query):
                language = 'ko-KR'
            elif backend == 'auto' and re.search(r'[\u3400-\u9fff]', request.query):
                language = 'zh-TW' if any(domain.endswith('.tw') for domain in domains) else 'zh-CN'
            else:
                language = 'all'
        try:
            async with httpx.AsyncClient(timeout=30, transport=self.transport, follow_redirects=False) as client:
                response = await client.get(self.endpoint + '/search', params={
                    'q': request.query, 'engines': engines, 'language': language,
                    'format': 'json', 'safesearch': 1})
            if response.status_code != 200:
                raise ExternalSourceError(f'searxng_http_{response.status_code}')
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get('results'), list):
                raise ExternalSourceError('searxng_invalid_response')
        except httpx.TimeoutException as exc:
            raise ExternalSourceError('searxng_timeout') from exc
        except httpx.HTTPError as exc:
            raise ExternalSourceError('searxng_transport_error') from exc
        except ValueError as exc:
            raise ExternalSourceError('searxng_invalid_response') from exc
        observed = _engine_http.get()
        failures = data.get('unresponsive_engines') or []
        if observed is not None:
            for name, *details in failures:
                observed['searxng:' + str(name)] = str(details[0])[:160] if details else 'unavailable'
        hits = []
        # Enforce a single explicit site operator without altering the query.
        # Multiple/OR/negative operators need their original engine semantics.
        sites = re.findall(r'(?i)(?<!\S)site:([\w.-]+)(?=\s|$)', request.query)
        site = sites[0].lower().strip('.') if len(sites) == 1 and not re.search(r'(?i)\bOR\b', request.query) else None
        rejected_sites = 0
        for row in data['results']:
            if not isinstance(row, dict) or row.get('is_ad') or row.get('sponsored'):
                continue
            if not set(row.get('engines') or []) & requested_engines:
                continue  # Never present an unrequested engine as the selected one.
            url, title = str(row.get('url') or ''), str(row.get('title') or '')
            if not title or urlsplit(url).scheme not in {'http', 'https'}:
                continue
            host = (urlsplit(url).hostname or '').lower()
            if (site and not _host_in_domains(host, (site,))) or (domains and not _host_in_domains(host, domains)):
                rejected_sites += 1
                continue
            # Metadata such as a repository's updated_at is NOT publication
            # of the underlying content. Verify dates at the original as usual.
            if observed is not None:
                for engine in set(row['engines']) & requested_engines:
                    observed.setdefault('searxng:' + engine, 'result_received')
            hits.append(ProviderHit(title=title, url=url, snippet=str(row.get('content') or ''), published_at=None))
            if len(hits) >= request.max_results:
                break
        if not hits and failures:
            raise ExternalSourceError('searxng_engines_unavailable')
        if rejected_sites and observed is not None:
            observed['searxng:outside_requested_domains'] = str(rejected_sites)
        if not hits and rejected_sites:
            raise ExternalSourceError('searxng_site_constraint_ignored')
        return tuple(hits)


class SelectedSearchDiscovery:
    """Explicit engine selection must not silently run another paid provider."""
    def __init__(self, default, regional):
        self.default, self.regional = default, regional

    async def search(self, request):
        if request.issuer:
            raise ExternalSourceError('explicit_sec_issuer_requires_dated_disclosure_search')
        # The undated surface must preserve the same literal locator as dated reads.
        # Let normal capture check the URL again and apply its bounded read fallbacks.
        from .dated_web_discovery import PublicLocator, is_url_query
        from .external_sources import ExternalSourceDiscovery
        if is_url_query(request.query):
            return await ExternalSourceDiscovery(primary=PublicLocator()).search(request)
        target = self.regional if request.search_backend != 'auto' else self.default
        return await target.search(request)
