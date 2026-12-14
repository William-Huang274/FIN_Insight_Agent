from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from datetime import date, datetime, timezone
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import socket
import time
from typing import Any, AsyncContextManager, Literal, Protocol
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

from sec_agent.research.reviewed_evidence_pack import canonical_digest
from sec_agent.research_foundation.contracts import ResearchRunScope
from .edinet_public_pdf import EdinetFiling, edinet_document_number, read_edinet_pdf
from .public_news_copies import PublicNewsCopy


class ConversationSourceScope(ResearchRunScope):
    """Same immutable locator binding without claiming a reviewed finance pool.

    Reuses scope digest/time/branch validation; only the honest source-policy
    identity differs for ordinary conversations. Not a second runtime registry.
    """
    schema_version: Literal["fin_ia_conversation_source_scope_v1_0"]
    source_policy: Literal["public_web_locator_only"]


DISCOVERY_RECEIPT_SCHEMA_VERSION = "fin_ia_external_discovery_receipt_v1_0"
RETRIEVAL_CANDIDATE_SCHEMA_VERSION = "fin_ia_retrieval_candidate_v1_0"
CAPTURE_RECEIPT_SCHEMA_VERSION = "fin_ia_external_capture_receipt_v1_0"
EXA_HOSTED_MCP_ENDPOINT = "https://mcp.exa.ai/mcp"

_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EXA_RESULT_SEPARATOR = re.compile(r"\n\s*---+\s*\n")
_EXA_FIELD = re.compile(r"^(Title|URL|Published|Author|Highlights):\s*(.*)$")
_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
}
_SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "auth",
    "key",
    "password",
    "secret",
    "sig",
    "signature",
    "token",
}


class ExternalSourceError(RuntimeError):
    """A bounded discovery or capture operation could not preserve its contract."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def public_address_failure(code):
    return isinstance(code, str) and (code in {'capture_resolved_address_forbidden', 'capture_dns_resolution_empty',
                    'capture_url_invalid_or_forbidden', 'capture_host_invalid'} or code.startswith('capture_dns_resolution_failed:'))


WEB_DISPATCH_RECONCILIATION_CODES = frozenset({
    'deepseek_web_response_unconfirmed', 'deepseek_web_prior_call_unresolved', 'deepseek_web_dispatch_blocked'
})


class ExternalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=3, max_length=600)
    branch_id: str = Field(min_length=1, max_length=96)
    run_scope: ResearchRunScope | ConversationSourceScope
    purpose: str = Field(min_length=3, max_length=500)
    max_results: int = Field(default=5, ge=1, le=8)
    include_domains: tuple[str, ...] = Field(default_factory=tuple, max_length=12)
    search_backend: Literal['auto', 'bing', 'bing_china', 'baidu', 'github', 'bilibili'] = 'auto'
    search_language: str | None = Field(default=None, pattern=r'^(all|[a-z]{2,3}(-[A-Za-z]{2,4})?)$')
    start_published_date: date | None = None
    end_published_date: date | None = None
    issuer: str | None = Field(default=None, min_length=2, max_length=160,
        description='Exact SEC issuer name, ticker or CIK for global disclosure lookup.')

    @model_serializer(mode='wrap')
    def preserve_legacy_digest(self, handler):
        body=handler(self)
        for key in ('issuer','search_backend','search_language','start_published_date','end_published_date'):
            if key not in self.model_fields_set:
                body.pop(key,None)
        return body

    @field_validator("query", "branch_id", "purpose")
    @classmethod
    def _strip_nonempty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("value_empty")
        return normalized

    @field_validator("include_domains")
    @classmethod
    def _normalize_domains(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized: list[str] = []
        for raw in values:
            host = str(raw).strip().lower().rstrip(".")
            if "://" in host:
                host = str(urlsplit(host).hostname or "").lower().rstrip(".")
            if not _valid_hostname(host):
                raise ValueError("include_domain_invalid")
            if host not in normalized:
                normalized.append(host)
        return tuple(normalized)

    @model_validator(mode="after")
    def validate_branch_scope(self) -> "ExternalSearchRequest":
        if self.branch_id not in self.run_scope.selected_branch_ids:
            raise ValueError("external_search_branch_outside_run_scope")
        if self.start_published_date and self.end_published_date and self.start_published_date > self.end_published_date:
            raise ValueError('search_publication_date_range_invalid')
        if self.end_published_date and self.end_published_date > self.run_scope.research_as_of.date():
            raise ValueError('search_end_after_research_cutoff')
        return self

    @property
    def execution_attempt_id(self) -> str:
        return self.run_scope.execution_attempt_id

    @property
    def as_of(self) -> datetime:
        return self.run_scope.research_as_of

    @property
    def source_policy(self) -> Literal["public_web_locator_only"]:
        return "public_web_locator_only"

    @property
    def request_digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json"))


class ProviderHit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str
    url: str
    snippet: str = ""
    published_at: str | None = None
    runtime_compatibility: str | None = None


class RetrievalCandidate(BaseModel):
    """A locator returned by discovery. It is deliberately not Evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["fin_ia_retrieval_candidate_v1_0"] = (
        RETRIEVAL_CANDIDATE_SCHEMA_VERSION
    )
    authority_state: Literal["retrieval_candidate"] = "retrieval_candidate"
    candidate_id: str
    provider_id: str
    branch_id: str
    case_id: str
    execution_attempt_id: str
    purpose: str
    research_as_of: str
    source_policy: Literal["public_web_locator_only"]
    data_snapshot_id: str
    method_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    run_scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    query_digest: str
    provider_rank: int = Field(ge=1)
    title: str
    canonical_url: str
    source_domain: str
    snippet: str
    published_at: str | None = None
    publisher_first_day: date | None = Field(default=None, exclude_if=lambda value: value is None)
    discovered_at: str
    candidate_is_not_evidence: Literal[True] = True
    search_snippet_is_not_source_text: Literal[True] = True
    original_pdf_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$",
                                           exclude_if=lambda value: value is None)
    attachment_release_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    public_news_copy: PublicNewsCopy | None = Field(default=None, exclude_if=lambda value: value is None)


class ProviderAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str
    status: Literal["ok", "zero_results", "tool_failure"]
    returned_hits: int = Field(ge=0)
    accepted_hits: int = Field(ge=0)
    failure_code: str | None = None
    runtime_compatibility: tuple[str, ...] = ()
    date_filter_counts: dict[str, int] = Field(default_factory=dict)
    engine_http: dict[str, int | str] = Field(default_factory=dict)
    issuer_navigation: dict | None = None
    legislation_navigation: list[dict] = Field(default_factory=list)
    candidate_filter_counts: dict[str, int] = Field(default_factory=dict)
    candidate_trace: list[dict] = Field(default_factory=list)
    verification_failures: dict[str, int] = Field(default_factory=dict)
    unresolved_originals: list[dict] = Field(default_factory=list)
    timing_ms: dict[str, int] = Field(default_factory=dict)
    candidate_timings: list[dict] = Field(default_factory=list)
    query_form: Literal['original', 'compact'] | None = None
    public_copy_for: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_serializer(mode='wrap')
    def preserve_archived_shape(self, handler):
        body=handler(self)
        if 'runtime_compatibility' not in self.model_fields_set:
            body.pop('runtime_compatibility',None)
        if 'date_filter_counts' not in self.model_fields_set:
            body.pop('date_filter_counts',None)
        if 'issuer_navigation' not in self.model_fields_set:
            body.pop('issuer_navigation', None)
        if 'engine_http' not in self.model_fields_set:
            body.pop('engine_http', None)
        for key in ('legislation_navigation', 'candidate_filter_counts', 'candidate_trace', 'verification_failures',
                    'unresolved_originals', 'timing_ms', 'candidate_timings', 'query_form'):
            if key not in self.model_fields_set:
                body.pop(key, None)
        return body


class DiscoveryReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["fin_ia_external_discovery_receipt_v1_0"] = (
        DISCOVERY_RECEIPT_SCHEMA_VERSION
    )
    status: Literal["ok", "zero_results", "tool_failure"]
    branch_id: str
    case_id: str
    execution_attempt_id: str
    purpose: str
    research_as_of: str
    source_policy: Literal["public_web_locator_only"]
    data_snapshot_id: str
    method_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    run_scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    query_digest: str
    requested_max_results: int
    attempted_providers: tuple[ProviderAttempt, ...]
    candidates: tuple[RetrievalCandidate, ...]
    started_at: str
    completed_at: str
    elapsed_ms: int = Field(ge=0)
    failure_is_not_public_information_gap: Literal[True] = True
    empty_result_is_not_public_information_gap: Literal[True] = True
    result_is_not_evidence: Literal[True] = True
    receipt_digest: str

    @model_validator(mode="after")
    def validate_receipt_and_candidates(self) -> "DiscoveryReceipt":
        body = self.model_dump(mode="json", exclude={"receipt_digest"})
        if self.receipt_digest != canonical_digest(body):
            raise ValueError("external_discovery_receipt_digest_mismatch")
        candidate_ids: set[str] = set()
        for candidate in self.candidates:
            if candidate.candidate_id in candidate_ids:
                raise ValueError("external_discovery_candidate_id_duplicate")
            candidate_ids.add(candidate.candidate_id)
            if (
                candidate.branch_id != self.branch_id
                or candidate.case_id != self.case_id
                or candidate.execution_attempt_id != self.execution_attempt_id
                or candidate.purpose != self.purpose
                or candidate.research_as_of != self.research_as_of
                or candidate.source_policy != self.source_policy
                or candidate.data_snapshot_id != self.data_snapshot_id
                or candidate.method_sha256 != self.method_sha256
                or candidate.run_scope_digest != self.run_scope_digest
                or candidate.query_digest != self.query_digest
            ):
                raise ValueError("external_discovery_candidate_lineage_mismatch")
        return self


class SearchProvider(Protocol):
    provider_id: str

    async def search(self, request: ExternalSearchRequest) -> Sequence[ProviderHit]: ...


class _MCPClient(Protocol):
    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Any: ...


class ExaTaskQuota:
    """A confirmed provider limit sticks to this task, including later runs."""

    def __init__(self, directory):
        self.marker = Path(directory) / 'exa_mcp_rate_limited'

    @property
    def limited(self):
        return self.marker.is_file()

    def record_limit(self):
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.touch(exist_ok=True)


def _quota_message(text):
    text = text.lower()
    return any(marker in text for marker in ("exa's free mcp rate limit", "rate limit exceeded",
                                             "rate limit reached", "quota exceeded"))


def _explicit_exa_limit(exc):
    pending = [exc]
    while pending:
        error = pending.pop()
        if (getattr(getattr(error, 'response', None), 'status_code', None) == 429
                or _quota_message(str(error))):
            return True
        pending.extend(getattr(error, 'exceptions', ()))
    return False


_anonymous_exa_retry_at = 0.0


def _note_anonymous_exa_limit(exc=None):
    """Share confirmed anonymous provider throttling within this worker."""
    global _anonymous_exa_retry_at
    delays = [120]
    pending = [exc] if exc is not None else []
    while pending:
        error = pending.pop()
        response = getattr(error,'response',None)
        retry = response.headers.get('retry-after','') if response is not None else ''
        if re.fullmatch(r'[0-9]{1,6}',str(retry)):
            delays.append(min(86400,int(retry)))
        pending.extend(getattr(error,'exceptions',()))
    _anonymous_exa_retry_at = max(_anonymous_exa_retry_at,time.monotonic()+max(delays))


async def _exa_call(open_client, name, arguments, quota, *, anonymous_endpoint=False):
    if quota and quota.limited:
        raise ExternalSourceError('exa_skipped_after_task_limit')
    if anonymous_endpoint and time.monotonic() < _anonymous_exa_retry_at:
        raise ExternalSourceError('exa_skipped_during_provider_cooldown')
    try:
        async with open_client() as client:
            result = await client.call_tool(name, arguments)
    except Exception as exc:
        if not _explicit_exa_limit(exc):
            raise
        if quota:
            quota.record_limit()
        if anonymous_endpoint:
            _note_anonymous_exa_limit(exc)
        raise ExternalSourceError('exa_mcp_rate_limited') from exc
    if (_read_attr(result, "is_error", "isError", default=False)
            and _quota_message(' '.join(_tool_result_text(result)))):
        if quota:
            quota.record_limit()
        if anonymous_endpoint:
            _note_anonymous_exa_limit()
        raise ExternalSourceError('exa_mcp_rate_limited')
    return result


class ExaHostedMCPProvider:
    """Thin Exa hosted-MCP discovery adapter; Exa output remains locator-only."""

    provider_id = "exa_hosted_mcp_web_search"

    def __init__(
        self,
        *,
        endpoint: str = EXA_HOSTED_MCP_ENDPOINT,
        client_factory: Callable[[], AsyncContextManager[_MCPClient]] | None = None,
        timeout_seconds: float = 30.0,
        on_response=None,
        quota: ExaTaskQuota | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds
        self._client_factory = client_factory
        self.on_response = on_response
        self.quota = quota

    def _client(self, *, advanced=False) -> AsyncContextManager[_MCPClient]:
        if self._client_factory is not None:
            return self._client_factory()
        try:
            from mcp import Client
        except ImportError as exc:  # pragma: no cover - dependency profile guard
            raise ExternalSourceError("exa_mcp_dependency_missing") from exc
        endpoint=self.endpoint
        if advanced and endpoint == EXA_HOSTED_MCP_ENDPOINT:
            endpoint += '?tools=web_search_exa,web_fetch_exa,web_search_advanced_exa'
        return Client(endpoint, read_timeout_seconds=self.timeout_seconds)

    async def search(self, request: ExternalSearchRequest) -> Sequence[ProviderHit]:
        advanced=bool(request.include_domains or request.start_published_date or request.end_published_date)
        arguments={'query':request.query,'numResults':request.max_results}
        if request.include_domains:
            arguments['includeDomains']=list(request.include_domains)
        for field, wire in [('start_published_date','startPublishedDate'),('end_published_date','endPublishedDate')]:
            if getattr(request,field):
                arguments[wire]=getattr(request,field).isoformat()
        try:
            # Include connection setup/teardown, not just MCP call read time.
            async with asyncio.timeout(self.timeout_seconds):
                result = await _exa_call(lambda: self._client(advanced=advanced),
                    'web_search_advanced_exa' if advanced else 'web_search_exa', arguments, self.quota,
                    anonymous_endpoint=self.endpoint == EXA_HOSTED_MCP_ENDPOINT and self._client_factory is None)
        except TimeoutError as exc:
            raise ExternalSourceError('exa_mcp_search_timeout') from exc
        except ExternalSourceError:
            raise
        except Exception as exc:
            raise ExternalSourceError("exa_mcp_search_failed") from exc

        if self.on_response is not None:
            self.on_response('web_search_advanced_exa' if advanced else 'web_search_exa',arguments,result)

        if bool(_read_attr(result, "is_error", "isError", default=False)):
            raise ExternalSourceError("exa_mcp_tool_error")
        structured = _read_attr(
            result,
            "structured_content",
            "structuredContent",
            default=None,
        )
        structured_hits = _parse_structured_search_hits(structured)
        if structured_hits:
            return tuple(structured_hits[: request.max_results])
        text = "\n".join(_tool_result_text(result)).strip()
        if not text:
            if isinstance(structured, Mapping) and structured.get('results') == []:
                return ()
            raise ExternalSourceError('exa_search_empty_unclassified_response')
        try:
            encoded=json.loads(text)
        except json.JSONDecodeError:
            encoded=None
        if isinstance(encoded, Mapping):
            hits=_parse_structured_search_hits(encoded)
            if hits:
                return tuple(h.model_copy(update={'runtime_compatibility':
                    'runtime_compatibility:json_text_to_structured_search_results'}) for h in hits[:request.max_results])
            if encoded.get('results') == []:
                return ()
            raise ExternalSourceError('exa_search_json_results_unrecognized')
        hits=_parse_exa_search_text(text)
        if hits:
            return tuple(hits[:request.max_results])
        if text.strip().lower().rstrip('.') in {'no results found', 'no search results found'}:
            return ()
        raise ExternalSourceError('exa_search_response_unrecognized_not_zero_results')


_engine_http: ContextVar[dict | None] = ContextVar("engine_http", default=None)


_BRAVE_CONFIRMATION_PATH = re.compile(r'/go/v1/[A-Za-z0-9_-]{40,2048}')


def brave_confirmation_destination(html):
    """Accept only the same HTTPS destination in Brave's two visible link controls."""
    from bs4 import BeautifulSoup

    page = BeautifulSoup(html, 'html.parser')
    title = page.title.get_text(' ', strip=True) if page.title else ''
    if title.casefold() != 'check this link - brave search':
        return None
    shown = set()
    buttons = set()
    for link in page.select('a[href]'):
        href = link['href'].strip()
        label = link.get_text(' ',strip=True)
        if href.startswith('https://') and label == href:
            shown.add(href)
        if label.casefold() == 'continue to this site' and href.startswith('https://'):
            buttons.add(href)
    if len(shown) != 1 or shown != buttons:
        return None
    return next(iter(shown))


async def resolve_brave_confirmation(url, client):
    """Read a public search result confirmation. No script decoding or redirect following."""
    if not _BRAVE_CONFIRMATION_PATH.fullmatch(url):
        return None
    import httpx
    try:
        async with client.stream('GET','https://search.brave.com'+url) as response:
            if response.status_code != 200:
                return None
            content = bytearray()
            async for part in response.aiter_bytes():
                content.extend(part)
                if len(content) > 128_000:
                    return None
        destination = brave_confirmation_destination(bytes(content))
        return _canonicalize_candidate_url(destination) if destination else None
    except (httpx.HTTPError, ExternalSourceError, ValueError):
        return None


class DDGSDiagnosticProvider:
    """Local diagnostic fallback; it is not an admission or citation authority."""

    provider_id = "ddgs_diagnostic_fallback"

    def __init__(
        self,
        *,
        search_callable: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    ) -> None:
        self._search_callable = search_callable

    def _search_sync(self, request: ExternalSearchRequest, observed: dict) -> Sequence[Mapping[str, Any]]:
        if self._search_callable is not None:
            return self._search_callable(
                request.query,
                max_results=request.max_results,
            )
        try:
            from ddgs.ddgs import DDGS
        except ImportError as exc:  # pragma: no cover - dependency profile guard
            raise ExternalSourceError("ddgs_dependency_missing") from exc
        # Use general web engines for source discovery, rather than encyclopedia
        # entries that the library's automatic mode also ranks.
        # DDGS 9.16 aggregates non-200 replies into "No results found".
        # Observe only this invocation's engine clients; retain its native ranking.
        class ObservedDDGS(DDGS):
            def _get_engines(self, category, backend):
                engines = super()._get_engines(category, backend)
                for engine in engines:
                    client = engine.http_client
                    request_http = client.request

                    def record(*args, call=request_http, name=engine.name, **kwargs):
                        try:
                            reply = call(*args, **kwargs)
                        except Exception:
                            observed[name] = "transport_error"
                            raise
                        observed[name] = reply.status_code
                        return reply

                    client.request = record
                return engines

        # Tool locale must reach the fallback too: DDGS otherwise defaults to
        # us-en even for an explicitly Chinese/Japanese/Korean research request.
        locale = (request.search_language or 'all').lower()
        if not request.search_language:
            if re.search(r'[\u3040-\u30ff]',request.query):
                locale = 'ja-jp'
            elif re.search(r'[\uac00-\ud7af]',request.query):
                locale = 'ko-kr'
            elif re.search(r'[\u3400-\u9fff]',request.query):
                locale = 'zh-tw' if any(domain.endswith('.tw') for domain in request.include_domains) else 'zh-cn'
        regions = {'zh-cn':'cn-zh', 'zh-tw':'tw-tzh', 'zh-hk':'hk-tzh',
                   'ja-jp':'jp-jp', 'ko-kr':'kr-kr', 'en-us':'us-en',
                   'en-gb':'uk-en', 'ru-ru':'ru-ru', 'all':'wt-wt'}
        region = regions.get(locale, 'wt-wt')
        from .public_network import proxy_url
        return list(ObservedDDGS(timeout=12, proxy=proxy_url()).text(request.query, backend="yahoo,brave,duckduckgo",
                                                   region=region, max_results=request.max_results))

    async def search(self, request: ExternalSearchRequest) -> Sequence[ProviderHit]:
        observed = _engine_http.get()
        if observed is None:
            observed = {}
        try:
            rows = await asyncio.to_thread(self._search_sync, request, observed)
        except ExternalSourceError:
            raise
        except Exception as exc:
            if type(exc).__name__ == 'DDGSException' and str(exc).strip() == 'No results found.':
                if any(status != 200 for status in observed.values()):
                    raise ExternalSourceError("ddgs_engines_unavailable_or_partial") from exc
                raise ExternalSourceError("ddgs_reported_no_results") from exc
            raise ExternalSourceError("ddgs_search_failed") from exc
        inputs = [(row, str(row.get("href") or row.get("url") or "").strip())
                  for row in rows[:request.max_results]]
        confirmations = list(dict.fromkeys(url for _,url in inputs
            if 'brave' in observed and observed['brave'] == 200 and _BRAVE_CONFIRMATION_PATH.fullmatch(url)))
        resolved = {}
        if confirmations:
            import httpx
            from .public_network import http_options
            async with httpx.AsyncClient(**http_options(),timeout=10,follow_redirects=False,
                                        limits=httpx.Limits(max_connections=3)) as client:
                destinations = await asyncio.gather(*(resolve_brave_confirmation(url,client) for url in confirmations))
            resolved = dict(zip(confirmations,destinations))
        hits: list[ProviderHit] = []
        for row, url in inputs:
            title = str(row.get("title") or "").strip()
            if not url or not title:
                continue
            destination = resolved.get(url)
            hits.append(
                ProviderHit(
                    title=title,
                    url=destination or url,
                    runtime_compatibility='brave_public_link_confirmation' if destination else None,
                    snippet=str(row.get("body") or row.get("snippet") or "").strip(),
                    published_at=(
                        str(row.get("date") or "").strip() or None
                    ),
                )
            )
        return tuple(hits)


class ExternalSourceDiscovery:
    def __init__(
        self,
        *,
        primary: SearchProvider,
        diagnostic_fallback: SearchProvider | None = None,
        frozen_candidate_provider: SearchProvider | None = None,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.primary = primary
        self.diagnostic_fallback = diagnostic_fallback
        self.frozen_candidate_provider = frozen_candidate_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic

    async def search(self, request: ExternalSearchRequest) -> DiscoveryReceipt:
        # Enforce an unambiguous site operator even if the engine ignores it.
        sites = re.findall(r'(?i)(?:^|\s)site:([a-z0-9.-]+)(?=\s|$)', request.query)
        if len(sites) == 1 and not request.include_domains and not re.search(r'(?i)\bOR\b|["()|]', request.query):
            request = request.model_copy(update={'include_domains':(sites[0].strip('.').lower(),)})
        started = self._clock()
        started_tick = self._monotonic()
        query_digest = request.request_digest
        attempts: list[ProviderAttempt] = []
        candidates: list[RetrievalCandidate] = []
        seen_urls: set[str] = set()

        providers: list[tuple[str, SearchProvider]] = []
        if self.frozen_candidate_provider is not None:
            providers.append(("frozen", self.frozen_candidate_provider))
        providers.append(("primary", self.primary))
        if self.diagnostic_fallback is not None:
            providers.append(("diagnostic", self.diagnostic_fallback))

        for provider_role, provider in providers:
            if len(candidates) >= request.max_results:
                break
            if provider_role == "diagnostic" and candidates:
                break
            from .source_search_planning import compact_discovery_query
            compact = compact_discovery_query(request.query) if provider.provider_id in {
                'exa_hosted_mcp_web_search', 'searxng',
            } else request.query
            dispatch = request if compact == request.query else request.model_copy(update={'query':compact})
            query_form = 'original' if dispatch is request else 'compact'
            engine_http = {}
            token = _engine_http.set(engine_http)
            search_started = time.perf_counter()
            try:
                hits = tuple(await provider.search(dispatch))
            except ExternalSourceError as exc:
                if exc.code == 'exa_skipped_after_task_limit':
                    continue  # No provider request took place.
                attempts.append(
                    ProviderAttempt(
                        provider_id=provider.provider_id,
                        status="zero_results" if exc.code == "ddgs_reported_no_results" else "tool_failure",
                        returned_hits=0,
                        accepted_hits=0,
                        failure_code=exc.code,
                        query_form=query_form,
                        timing_ms={'engine':round((time.perf_counter()-search_started)*1000)},
                        **({"engine_http": engine_http} if engine_http else {}),
                    )
                )
                continue
            except Exception:
                attempts.append(
                    ProviderAttempt(
                        provider_id=provider.provider_id,
                        status="tool_failure",
                        returned_hits=0,
                        accepted_hits=0,
                        failure_code="provider_unclassified_failure",
                        query_form=query_form,
                        timing_ms={'engine':round((time.perf_counter()-search_started)*1000)},
                    )
                )
                continue
            finally:
                _engine_http.reset(token)

            filter_started = time.perf_counter()
            accepted_before = len(candidates)
            rejected_domains = 0
            rejected_overlap = 0
            trace = []
            for provider_rank, hit in enumerate(hits, start=1):
                if len(candidates) >= request.max_results:
                    trace.append({'rank':provider_rank,'disposition':'outside_candidate_window'})
                    continue
                try:
                    canonical_url = _canonicalize_candidate_url(hit.url)
                except ExternalSourceError as exc:
                    trace.append({'rank':provider_rank,'disposition':'invalid_public_url',
                                  'reason':'brave_public_link_unresolved'
                                  if _BRAVE_CONFIRMATION_PATH.fullmatch(hit.url) else exc.code})
                    continue
                entry = {'rank':provider_rank,'url':canonical_url}
                host = str(urlsplit(canonical_url).hostname or "").lower()
                if provider.provider_id in {'ddgs_diagnostic_fallback', 'searxng'}:
                    from .search_result_quality import has_query_overlap
                    if not has_query_overlap(request.query, hit.title, hit.snippet, canonical_url):
                        rejected_overlap += 1
                        trace.append({**entry,'disposition':'no_query_term_overlap'})
                        continue
                if request.include_domains and not _host_in_domains(
                    host, request.include_domains
                ):
                    rejected_domains += 1
                    trace.append({**entry,'disposition':'outside_requested_domains'})
                    continue
                if canonical_url in seen_urls:
                    trace.append({**entry,'disposition':'duplicate_public_url'})
                    continue
                trace.append({**entry,'disposition':'queued_for_verification'})
                seen_urls.add(canonical_url)
                body = {
                    "provider_id": provider.provider_id,
                    "branch_id": request.branch_id,
                    "case_id": request.run_scope.case_id,
                    "execution_attempt_id": request.execution_attempt_id,
                    "data_snapshot_id": request.run_scope.data_snapshot_id,
                    "method_sha256": request.run_scope.method_sha256,
                    "run_scope_digest": request.run_scope.run_scope_digest,
                    "query_digest": query_digest,
                    "provider_rank": provider_rank,
                    "title": hit.title.strip()[:512],
                    "canonical_url": canonical_url,
                    "source_domain": host,
                }
                candidates.append(
                    RetrievalCandidate(
                        candidate_id=canonical_digest(body),
                        provider_id=provider.provider_id,
                        branch_id=request.branch_id,
                        case_id=request.run_scope.case_id,
                        execution_attempt_id=request.execution_attempt_id,
                        purpose=request.purpose,
                        research_as_of=_iso(request.as_of),
                        source_policy=request.source_policy,
                        data_snapshot_id=request.run_scope.data_snapshot_id,
                        method_sha256=request.run_scope.method_sha256,
                        run_scope_digest=request.run_scope.run_scope_digest,
                        query_digest=query_digest,
                        provider_rank=provider_rank,
                        title=hit.title.strip()[:512],
                        canonical_url=canonical_url,
                        source_domain=host,
                        snippet=hit.snippet.strip()[:3000],
                        published_at=hit.published_at,
                        discovered_at=_iso(started),
                    )
                )
            accepted = len(candidates) - accepted_before
            attempts.append(
                ProviderAttempt(
                    provider_id=provider.provider_id,
                    status="ok" if accepted else "zero_results",
                    returned_hits=len(hits),
                    accepted_hits=accepted,
                    candidate_trace=trace,
                    query_form=query_form,
                    timing_ms={'engine':round((filter_started-search_started)*1000),
                               'candidate_filter':round((time.perf_counter()-filter_started)*1000)},
                    **({'candidate_filter_counts':{
                        **({'outside_requested_domains':rejected_domains} if rejected_domains else {}),
                        **({'no_query_term_overlap':rejected_overlap} if rejected_overlap else {})}}
                       if rejected_domains or rejected_overlap else {}),
                    **({"engine_http": engine_http} if engine_http else {}),
                    **({'runtime_compatibility':tuple(sorted({h.runtime_compatibility for h in hits if h.runtime_compatibility}))}
                       if any(h.runtime_compatibility for h in hits) else {}),
                )
            )

        completed = self._clock()
        if candidates:
            status: Literal["ok", "zero_results", "tool_failure"] = "ok"
        elif attempts and all(row.status == "tool_failure" for row in attempts):
            status = "tool_failure"
        else:
            status = "zero_results"
        body = {
            "schema_version": DISCOVERY_RECEIPT_SCHEMA_VERSION,
            "status": status,
            "branch_id": request.branch_id,
            "case_id": request.run_scope.case_id,
            "execution_attempt_id": request.execution_attempt_id,
            "purpose": request.purpose,
            "research_as_of": _iso(request.as_of),
            "source_policy": request.source_policy,
            "data_snapshot_id": request.run_scope.data_snapshot_id,
            "method_sha256": request.run_scope.method_sha256,
            "run_scope_digest": request.run_scope.run_scope_digest,
            "query_digest": query_digest,
            "requested_max_results": request.max_results,
            "attempted_providers": [row.model_dump(mode="json") for row in attempts],
            "candidates": [row.model_dump(mode="json") for row in candidates],
            "started_at": _iso(started),
            "completed_at": _iso(completed),
            "elapsed_ms": max(0, round((self._monotonic() - started_tick) * 1000)),
            "failure_is_not_public_information_gap": True,
            "empty_result_is_not_public_information_gap": True,
            "result_is_not_evidence": True,
        }
        return DiscoveryReceipt(**body, receipt_digest=canonical_digest(body))


class ExternalCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    discovery_receipt: DiscoveryReceipt
    candidate_id: str = Field(min_length=1, max_length=128)
    branch_id: str = Field(min_length=1, max_length=96)
    run_scope: ResearchRunScope | ConversationSourceScope
    # None retains the bounded transport's entire extraction for subsequent
    # paginated navigation. It does not increase HTTP/PDF resource limits or
    # the window returned to a model. Existing bounded capture callers remain.
    max_characters: int | None = Field(default=12_000, ge=500, le=200_000)
    render_policy: Literal["auto", "static", "hosted", "browser"] = "auto"
    minimum_useful_characters: int = Field(default=200, ge=1, le=2_000)
    timeout_seconds: float = Field(default=20.0, ge=1.0, le=60.0)
    pdf_page: int | None = Field(default=None, ge=1, le=2000)
    transport_authority: Literal["qualification_only"] = "qualification_only"
    production_status: Literal["HOLD"] = "HOLD"

    @model_validator(mode="after")
    def validate_discovery_binding(self) -> "ExternalCaptureRequest":
        receipt = self.discovery_receipt
        if self.branch_id not in self.run_scope.selected_branch_ids:
            raise ValueError("external_capture_branch_outside_run_scope")
        if (
            receipt.status != "ok"
            or receipt.branch_id != self.branch_id
            or receipt.case_id != self.run_scope.case_id
            or receipt.execution_attempt_id
            != self.run_scope.execution_attempt_id
            or receipt.research_as_of != _iso(self.run_scope.research_as_of)
            or receipt.data_snapshot_id != self.run_scope.data_snapshot_id
            or receipt.method_sha256 != self.run_scope.method_sha256
            or receipt.run_scope_digest != self.run_scope.run_scope_digest
        ):
            raise ValueError("external_capture_discovery_scope_mismatch")
        matches = [
            row for row in receipt.candidates if row.candidate_id == self.candidate_id
        ]
        if len(matches) != 1:
            raise ValueError("external_capture_candidate_binding_invalid")
        return self

    @property
    def candidate(self) -> RetrievalCandidate:
        return next(
            row
            for row in self.discovery_receipt.candidates
            if row.candidate_id == self.candidate_id
        )

    @property
    def url(self) -> str:
        return self.candidate.canonical_url


class PDFWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    first_page: int = Field(ge=1)
    last_page: int = Field(ge=1)
    page_count: int = Field(ge=1)
    original_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    edinet_filing: EdinetFiling | None = Field(default=None, exclude_if=lambda value: value is None)
    page_starts: tuple[int, ...] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def ordered(self):
        if not self.first_page <= self.last_page <= self.page_count:
            raise ValueError("capture_pdf_invalid_window")
        if self.page_starts is not None and (
                len(self.page_starts) != self.last_page - self.first_page + 1
                or self.page_starts[0] != 0 or tuple(sorted(self.page_starts)) != self.page_starts):
            raise ValueError("capture_pdf_invalid_page_offsets")
        return self


class FetchedPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    final_url: str
    html: str = ""
    extracted_text: str | None = None
    extraction_method: Literal["sec_edgar_html", "x_public_embed", "deepseek_hosted_notice", "hosted_reader_html", "deepseek_hosted_publication", "arxiv_api_metadata", "playwright_browser", "pdfium_edinet_public_pdf"] | None = None
    origin_failure_code: str | None = None
    status_code: int | None = None
    content_type: str | None = None
    pdf_window: PDFWindow | None = None


class PageFetcher(Protocol):
    async def fetch(self, url: str, *, timeout_seconds: float) -> FetchedPage: ...


class CaptureAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    method: Literal[
        "arxiv_api_metadata",
        "hosted_reader_html", "deepseek_hosted_publication",
        "deepseek_hosted_notice",
        "x_public_embed",
        "sec_edgar_html",
        "pypdf_static",
        "pdfium_edinet_public_pdf",
        "trafilatura_static",
        "exa_hosted_web_fetch",
        "playwright_browser",
        "frozen_exact_url_candidate_replay",
        "cached_public_source_replay",
    ]
    status: Literal["ok", "empty", "tool_failure"]
    extracted_characters: int = Field(ge=0)
    failure_code: str | None = None


class CaptureReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["fin_ia_external_capture_receipt_v1_0"] = (
        CAPTURE_RECEIPT_SCHEMA_VERSION
    )
    status: Literal["captured", "tool_failure"]
    authority_state: Literal["captured_source_candidate", "tool_failure"]
    branch_id: str
    case_id: str
    execution_attempt_id: str
    purpose: str
    research_as_of: str
    source_policy: Literal["public_web_locator_only"]
    data_snapshot_id: str
    method_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    run_scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    discovery_receipt_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_id: str
    provider_id: str
    query_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    requested_url: str
    final_url: str | None
    source_domain: str | None
    capture_method: Literal[
        "arxiv_api_metadata",
        "hosted_reader_html", "deepseek_hosted_publication",
        "deepseek_hosted_notice",
        "x_public_embed",
        "sec_edgar_html",
        "pypdf_static",
        "pdfium_edinet_public_pdf",
        "trafilatura_static",
        "exa_hosted_web_fetch",
        "playwright_browser",
        "frozen_exact_url_candidate_replay",
        "cached_public_source_replay",
    ] | None
    attempts: tuple[CaptureAttempt, ...]
    text: str
    extracted_characters: int = Field(ge=0)
    truncated: bool
    decoded_html_utf8_sha256: str | None
    text_digest: str | None
    pdf_window: PDFWindow | None = Field(default=None, exclude_if=lambda value: value is None)
    captured_at: str
    elapsed_ms: int = Field(ge=0)
    captured_candidate_is_not_evidence: Literal[True] = True
    admission_required_before_citation: Literal[True] = True
    failure_is_not_public_information_gap: Literal[True] = True
    archive_grade: Literal[False] = False
    robots_enforced: Literal[False] = False
    source_capture_authority: Literal[False] = False
    transport_authority: Literal["qualification_only"] = "qualification_only"
    production_status: Literal["HOLD"] = "HOLD"
    receipt_digest: str

    @model_validator(mode="after")
    def validate_receipt_digest(self) -> "CaptureReceipt":
        body = self.model_dump(mode="json", exclude={"receipt_digest"})
        if self.receipt_digest != canonical_digest(body):
            raise ValueError("external_capture_receipt_digest_mismatch")
        return self


class PublicURLGuard:
    """Reject local/private destinations before each capture transport hop."""

    def __init__(
        self,
        *,
        resolver: Callable[[str], Sequence[str]] | None = None,
    ) -> None:
        self._resolver = resolver or _resolve_host

    def validate(self, raw_url: str, *, resolve: bool = True) -> str:
        try:
            canonical = _canonicalize_https_url(raw_url)
        except (ExternalSourceError, ValueError) as exc:
            raise ExternalSourceError("capture_url_invalid_or_forbidden") from exc
        host = str(urlsplit(canonical).hostname or "").lower()
        if not _valid_hostname(host) and not _is_ip_literal(host):
            raise ExternalSourceError("capture_host_invalid")
        if _is_ip_literal(host):
            _require_public_address(host)
        elif resolve:
            try:
                try:
                    addresses = tuple(self._resolver(host))
                except socket.gaierror as first:
                    # One transient resolver retry, before any HTTP request.
                    # NXDOMAIN and address-policy failures are not retryable.
                    if first.errno != socket.EAI_AGAIN:
                        raise
                    time.sleep(0.2)
                    addresses = tuple(self._resolver(host))
            except Exception as exc:
                raise ExternalSourceError("capture_dns_resolution_failed:" + json.dumps({
                    'host':host, 'resolver_code':getattr(exc,'errno',None),
                    'temporary':isinstance(exc,socket.gaierror) and exc.errno == socket.EAI_AGAIN,
                    'http_request_dispatched':False,
                    'meaning':'DNS lookup failed before page access; this is not missing disclosure. '
                              'Retain the candidate URL; retry after network recovery or discover an alternative original.'
                },ensure_ascii=False)) from exc
            if not addresses:
                raise ExternalSourceError("capture_dns_resolution_empty")
            for address in addresses:
                _require_public_address(address)
        return canonical


class StaticHTTPPageFetcher:
    """Bounded public HTTP transport for HTML and text-bearing PDF releases."""

    transport_authority = "qualification_only"
    production_status = "HOLD"

    def __init__(
        self,
        *,
        guard: PublicURLGuard,
        user_agent: str | None = None,
        maximum_redirects: int = 5,
        maximum_response_bytes: int = 20_000_000,
        session_factory: Callable[[], Any] | None = None,
        accept: str = 'text/html,application/xhtml+xml,application/pdf,text/plain,application/xml;q=0.9,*/*;q=0.8',
    ) -> None:
        self.guard = guard
        self.user_agent = user_agent
        self.maximum_redirects = maximum_redirects
        self.maximum_response_bytes = maximum_response_bytes
        self._session_factory = session_factory
        self.accept = accept

    @staticmethod
    def _decode(body, final_url, status_code, content_type, maximum_response_bytes, *, pdf_page=None):
        # Retain bytes only inside an eligible project read. The successful
        # receipt must still name this URL before the bytes can be committed.
        from .research_capture import collect
        collect(final_url, status_code, content_type, body)
        if pdf_page is not None and not body.startswith(b"%PDF-"):
            raise ExternalSourceError("capture_requested_page_is_not_an_original_pdf")
        from .spreadsheet_sources import XLSX_TYPE, spreadsheet_text
        if (content_type or '').split(';')[0] == XLSX_TYPE or urlsplit(final_url).path.lower().endswith('.xlsx'):
            return FetchedPage(final_url=final_url, extracted_text=spreadsheet_text(body,
                maximum_characters=maximum_response_bytes), status_code=status_code, content_type=XLSX_TYPE)
        if body.startswith(b"%PDF-"):
            document_number = edinet_document_number(final_url)
            if document_number:
                return read_edinet_pdf(body, final_url, status_code, document_number,
                                       maximum_response_bytes, pdf_page=pdf_page)
            from io import BytesIO
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(body))
            if reader.is_encrypted:
                raise ExternalSourceError("capture_pdf_not_readable_within_limits")
            page_count = len(reader.pages)
            if not 1 <= page_count <= 2000:
                raise ExternalSourceError("capture_pdf_page_tree_outside_limits")
            if pdf_page is not None and not 1 <= pdf_page <= page_count:
                raise ExternalSourceError("capture_pdf_page_outside_document")
            if pdf_page is not None or page_count > 250:
                first, last = (pdf_page, pdf_page) if pdf_page is not None else (1, 3)
            else:
                first, last = 1, page_count
            first_part = None
            if pdf_page is None and page_count > 250:
                from .public_evidence_focus import government_budget_intro
                first_part = reader.pages[0].extract_text() or ""
                if government_budget_intro(final_url, first_part):
                    last = min(12, page_count)
            parts = []
            starts = []
            characters = 0
            for index in range(first - 1, last):
                page = reader.pages[index]
                part = first_part if index == 0 and first_part is not None else page.extract_text() or ""
                starts.append(characters + 2 * len(parts))
                characters += len(part)
                if characters > maximum_response_bytes:
                    raise ExternalSourceError("capture_pdf_text_too_large")
                parts.append(part)
            joined = "\n\n".join(parts)
            trimmed = joined.strip()
            if not trimmed:
                raise ExternalSourceError("capture_pdf_window_no_text_check_ocr")
            leading = len(joined) - len(joined.lstrip())
            window = PDFWindow(first_page=first, last_page=last, page_count=page_count,
                               original_sha256=sha256(body).hexdigest(),
                               page_starts=tuple(max(0, min(value - leading, len(trimmed))) for value in starts))
            return FetchedPage(final_url=final_url, extracted_text=trimmed,
                               status_code=status_code, content_type="application/pdf", pdf_window=window)
        # Requests defaults text/html without a charset to Latin-1.
        # That fallback is not publisher metadata and corrupts Asian
        # pages. Let the maintained decoder inspect BOM/meta/bytes;
        # only an explicit HTTP charset takes precedence.
        from email.message import Message
        from bs4 import UnicodeDammit
        header = Message()
        header['content-type'] = content_type or ''
        charset = header.get_content_charset()
        decoded = UnicodeDammit(bytes(body), is_html=True,
            known_definite_encodings=[charset] if charset else [])
        if decoded.unicode_markup is None or decoded.contains_replacement_characters:
            raise ExternalSourceError('capture_text_encoding_unresolved')
        html = decoded.unicode_markup
        from .public_page_access import check_access_challenge
        check_access_challenge(html)
        return FetchedPage(
            final_url=final_url,
            html=html,
            status_code=status_code,
            content_type=content_type,
        )

    async def _fetch(self, raw_url: str, timeout_seconds: float, *, transport_options=None, pdf_page=None) -> FetchedPage:
        import httpx
        url = await asyncio.to_thread(self.guard.validate, raw_url)
        from .public_network import http_options
        factory = self._session_factory or (lambda: httpx.AsyncClient(**(
            transport_options if transport_options is not None else http_options())))
        async with factory() as session:
            for redirect_index in range(self.maximum_redirects + 1):
                target = urlsplit(url)
                public_wire_html = (target.hostname == 'www.theweek.in' and (
                    target.path == '/searchresults.html' or
                    target.path.startswith('/wire-updates/') and target.path.endswith('.html')))
                headers = {'Accept': 'text/html,application/xhtml+xml' if public_wire_html else self.accept}
                # The Week serves its public HTML to the standard HTTP client
                # profile. Use httpx's own identity on this route.
                if self.user_agent is not None or not public_wire_html:
                    headers['User-Agent'] = self.user_agent or 'FinSight/0.1 (public-source-reader)'
                async with session.stream('GET', url, follow_redirects=False,
                    timeout=timeout_seconds, headers=headers) as response:
                    status = int(response.status_code)
                    if status in (301, 302, 303, 307, 308):
                        if redirect_index >= self.maximum_redirects:
                            raise ExternalSourceError('capture_redirect_limit_exceeded')
                        location = str(response.headers.get('Location') or '').strip()
                        if not location:
                            raise ExternalSourceError('capture_redirect_location_missing')
                        url = await asyncio.to_thread(self.guard.validate, urljoin(url, location))
                        continue
                    if status < 200 or status >= 300:
                        from .public_page_access import ERROR_PAGE_LIMIT, access_error_code
                        if status in {401, 403} and response.headers.get('content-type', '').lower().startswith('text/html'):
                            prefix = bytearray()
                            try:
                                async with asyncio.timeout(0.8):
                                    async for chunk in response.aiter_bytes(chunk_size=2048):
                                        prefix.extend(chunk[:ERROR_PAGE_LIMIT - len(prefix)])
                                        if len(prefix) == ERROR_PAGE_LIMIT:
                                            break
                            except (TimeoutError, httpx.HTTPError):
                                pass  # Keep the original HTTP status if diagnostics cannot be read.
                            if code := access_error_code(status, response.headers, prefix):
                                raise ExternalSourceError(code)
                        raise ExternalSourceError(f'capture_http_status_{status}')
                    declared = str(response.headers.get('Content-Length') or '').strip()
                    if declared.isdigit() and int(declared) > self.maximum_response_bytes:
                        raise ExternalSourceError('capture_response_too_large')
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self.maximum_response_bytes:
                            raise ExternalSourceError('capture_response_too_large')
                    final_url = await asyncio.to_thread(self.guard.validate, str(response.url))
                    return await asyncio.to_thread(self._decode, body, final_url, status,
                        response.headers.get('Content-Type'), self.maximum_response_bytes, pdf_page=pdf_page)
        raise ExternalSourceError('capture_static_unreachable')

    async def fetch(self, url: str, *, timeout_seconds: float, pdf_page=None) -> FetchedPage:
        import httpx
        try:
            # Socket inactivity limits do not bound slow headers or trickling
            # bodies. This deadline covers the whole redirect/read lifecycle;
            # cancellation closes the async stream instead of leaking a blocked
            # requests thread. The caller may investigate other candidates.
            async with asyncio.timeout(timeout_seconds):
                try:
                    return await self._fetch(url, timeout_seconds, pdf_page=pdf_page)
                except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError) as exc:
                    # Exact, idempotent, non-metered GET under the original deadline.
                    # A certificate failure requires a corrected transport.
                    if 'certificate' in str(exc).casefold():
                        raise
                    await asyncio.sleep(0.15)
                    page = await self._fetch(url, timeout_seconds, pdf_page=pdf_page)
                    return page.model_copy(update={'origin_failure_code':
                        'capture_static_transport_interrupted;single_retry_succeeded'})
                except ExternalSourceError as exc:
                    from .public_network import forbidden_retry_options
                    options = forbidden_retry_options() if (exc.code == 'capture_http_status_403'
                        and self._session_factory is None) else None
                    if options is None:
                        raise
                    try:
                        page = await self._fetch(url, timeout_seconds, transport_options=options, pdf_page=pdf_page)
                    except ExternalSourceError as retry:
                        raise ExternalSourceError('capture_http_status_403;local_proxy:' + retry.code) from retry
                    return page.model_copy(update={'origin_failure_code':
                        'capture_http_status_403;local_proxy_retry_succeeded'})
        except ExternalSourceError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ExternalSourceError('capture_static_timeout') from exc
        except httpx.ConnectError as exc:
            raise ExternalSourceError('capture_static_connection_failed') from exc
        except httpx.HTTPError as exc:
            raise ExternalSourceError('capture_static_request_failed') from exc
        except Exception as exc:
            raise ExternalSourceError('capture_static_fetch_failed') from exc


class ExaHostedMCPPageFetcher:
    """Thin hosted full-text fallback over Exa's maintained ``web_fetch_exa``.

    Exa performs the cross-site retrieval and document-to-markdown conversion.
    FIN still validates the requested public URL before transmission and requires
    the returned document header to bind back to that exact canonical URL.  The
    returned text remains a capture candidate; it is not archive-grade source
    bytes and receives no Evidence authority here.
    """

    transport_authority = "qualification_only"
    production_status = "HOLD"

    def __init__(
        self,
        *,
        guard: PublicURLGuard,
        endpoint: str = EXA_HOSTED_MCP_ENDPOINT,
        client_factory: Callable[[], AsyncContextManager[_MCPClient]] | None = None,
        max_characters: int = 50_000,
        maximum_response_bytes: int = 2_000_000,
        quota: ExaTaskQuota | None = None,
    ) -> None:
        if max_characters < 1 or maximum_response_bytes < 1:
            raise ValueError("exa_hosted_fetch_limit_invalid")
        self.guard = guard
        self.quota = quota
        self.endpoint = endpoint
        self._client_factory = client_factory
        self.max_characters = max_characters
        self.maximum_response_bytes = maximum_response_bytes

    def _client(
        self,
        *,
        timeout_seconds: float,
    ) -> AsyncContextManager[_MCPClient]:
        if self._client_factory is not None:
            return self._client_factory()
        try:
            from mcp import Client
        except ImportError as exc:  # pragma: no cover - dependency profile guard
            raise ExternalSourceError("exa_mcp_dependency_missing") from exc
        return Client(self.endpoint, read_timeout_seconds=timeout_seconds)

    async def fetch(self, url: str, *, timeout_seconds: float) -> FetchedPage:
        requested_url = await asyncio.to_thread(self.guard.validate, url)
        try:
            async with asyncio.timeout(timeout_seconds):
                result = await _exa_call(lambda: self._client(timeout_seconds=timeout_seconds),
                    "web_fetch_exa", {"urls":[requested_url], "maxCharacters":self.max_characters}, self.quota)
        except TimeoutError as exc:
            raise ExternalSourceError('exa_mcp_web_fetch_timeout') from exc
        except ExternalSourceError:
            raise
        except Exception as exc:
            raise ExternalSourceError("exa_mcp_web_fetch_failed") from exc

        if bool(_read_attr(result, "is_error", "isError", default=False)):
            raise ExternalSourceError("exa_mcp_web_fetch_tool_error")
        text = "\n".join(_tool_result_text(result)).strip()
        if not text:
            raise ExternalSourceError("exa_mcp_web_fetch_empty")
        if len(text.encode("utf-8")) > self.maximum_response_bytes:
            raise ExternalSourceError("capture_response_too_large")

        returned_url = _first_exa_document_url(text)
        if returned_url is None:
            raise ExternalSourceError("exa_mcp_web_fetch_url_missing")
        try:
            returned_url = await asyncio.to_thread(
                self.guard.validate,
                returned_url,
            )
        except ExternalSourceError as exc:
            raise ExternalSourceError("exa_mcp_web_fetch_url_invalid") from exc
        if returned_url != requested_url:
            raise ExternalSourceError("exa_mcp_web_fetch_url_mismatch")
        return FetchedPage(
            final_url=returned_url,
            extracted_text=text,
            status_code=200,
            content_type="text/markdown; transport=exa_web_fetch",
        )


class PlaywrightPageFetcher:
    """Browser fallback for public, JavaScript-rendered pages."""

    transport_authority = "qualification_only"
    production_status = "HOLD"

    def __init__(
        self,
        *,
        guard: PublicURLGuard,
        maximum_response_bytes: int = 5_000_000,
    ) -> None:
        self.guard = guard
        if maximum_response_bytes < 1:
            raise ValueError("maximum_response_bytes_invalid")
        self.maximum_response_bytes = maximum_response_bytes

    def _require_bounded_html(self, html: str) -> str:
        if len(html.encode("utf-8")) > self.maximum_response_bytes:
            raise ExternalSourceError("capture_response_too_large")
        return html

    async def _route_public_only(self, route: Any, request: Any) -> None:
        request_url = str(request.url)
        if not request_url.startswith(("http://", "https://")):
            await route.abort()
            return
        try:
            await asyncio.to_thread(self.guard.validate, request_url)
        except ExternalSourceError:
            await route.abort()
            return
        await route.continue_()

    async def fetch(self, url: str, *, timeout_seconds: float) -> FetchedPage:
        try:
            async with asyncio.timeout(timeout_seconds):
                return await self._fetch_page(url, timeout_seconds=timeout_seconds)
        except TimeoutError as exc:
            raise ExternalSourceError('capture_browser_timeout') from exc

    async def _fetch_page(self, url: str, *, timeout_seconds: float) -> FetchedPage:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - dependency profile guard
            raise ExternalSourceError("playwright_dependency_missing") from exc

        canonical = await asyncio.to_thread(self.guard.validate, url)
        try:
            async with async_playwright() as playwright:
                from .public_network import browser_options
                browser = await playwright.chromium.launch(headless=True, **browser_options())
                try:
                    context = await browser.new_context(service_workers="block")

                    await context.route("**/*", self._route_public_only)
                    page = await context.new_page()
                    response = await page.goto(
                        canonical,
                        wait_until="domcontentloaded",
                        timeout=round(timeout_seconds * 1000),
                    )
                    if response is None:
                        raise ExternalSourceError(
                            "capture_browser_response_missing"
                        )
                    status_code = int(response.status)
                    if status_code < 200 or status_code >= 300:
                        raise ExternalSourceError(
                            f"capture_http_status_{status_code}"
                        )
                    # DOMContentLoaded precedes hydration. Wait for load within a
                    # bounded interval, then two stable visible-text observations.
                    # networkidle is unsuitable for pages with telemetry streams.
                    try:
                        await page.wait_for_load_state('load', timeout=min(8000, round(timeout_seconds * 500)))
                    except Exception:
                        pass  # The total deadline and content checks still apply.
                    previous = None
                    for _ in range(10):
                        await page.wait_for_timeout(500)
                        current = await page.locator('body').inner_text(timeout=2000)
                        if current == previous and len(current.strip()) >= 500:
                            from .public_origin import needs_render
                            from .publisher_state_metadata import hydration_incomplete
                            rendered = await page.content()
                            if not needs_render(rendered) and not hydration_incomplete(rendered, page.url):
                                break
                        previous = current
                    final_url = await asyncio.to_thread(self.guard.validate, page.url)
                    html = self._require_bounded_html(await page.content())
                    from .public_page_access import check_access_challenge
                    check_access_challenge(html)
                    return FetchedPage(
                        final_url=final_url,
                        html=html,
                        extraction_method='playwright_browser',
                        status_code=status_code,
                        content_type=await response.header_value("content-type"),
                    )
                finally:
                    await browser.close()
        except ExternalSourceError:
            raise
        except Exception as exc:
            if 'Executable doesn' in str(exc) or 'playwright install' in str(exc):
                raise ExternalSourceError('capture_browser_not_installed') from exc
            raise ExternalSourceError("capture_browser_fetch_failed") from exc


def trafilatura_extract_text(html: str) -> str:
    try:
        import trafilatura
    except ImportError as exc:  # pragma: no cover - dependency profile guard
        raise ExternalSourceError("trafilatura_dependency_missing") from exc
    try:
        text = str(
            trafilatura.extract(
                html,
                output_format="markdown",
                include_links=True,
                include_comments=False,
                include_tables=True,
                favor_recall=True,
                no_fallback=False,
            )
            or ""
        ).strip()
        # Scholarly publishers often expose the full text only in Highwire
        # metadata. Readability extraction can keep the filename but discard
        # its href. Preserve the declared route, not a guessed PDF filename.
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        pdf_urls = []
        for tag in soup.select('head meta[name="citation_pdf_url"][content]'):
            url = str(tag.get("content", "")).strip()
            parsed = urlsplit(url)
            if (parsed.scheme in {"http", "https"} and parsed.hostname
                    and not parsed.username and not parsed.password
                    and not any(char.isspace() or char in '<>"' for char in url)
                    and url not in text and url not in pdf_urls):
                pdf_urls.append(url)
        if text and pdf_urls:
            # Keep navigation before the extracted body: a malformed citation
            # code block in the publisher's export can swallow appended links.
            text = ("Publisher-declared full-text links (not yet read; dates not inherited):\n"
                    + "\n".join(f"<{url}>" for url in pdf_urls) + "\n\n" + text)
        return text
    except Exception as exc:
        raise ExternalSourceError("trafilatura_extract_failed") from exc


class ExternalSourceCapture:
    def __init__(
        self,
        *,
        guard: PublicURLGuard,
        static_fetcher: PageFetcher | None = None,
        pdf_fetcher: StaticHTTPPageFetcher | None = None,
        hosted_fetcher: PageFetcher | None = None,
        browser_fetcher: PageFetcher | None = None,
        extractor: Callable[[str], str] = trafilatura_extract_text,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.guard = guard
        self.static_fetcher = static_fetcher
        self.pdf_fetcher = pdf_fetcher
        self.hosted_fetcher = hosted_fetcher
        self.browser_fetcher = browser_fetcher
        self.extractor = extractor
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic

    @classmethod
    def with_default_transports(cls) -> "ExternalSourceCapture":
        guard = PublicURLGuard()
        return cls(
            guard=guard,
            static_fetcher=StaticHTTPPageFetcher(guard=guard),
            hosted_fetcher=ExaHostedMCPPageFetcher(guard=guard),
            browser_fetcher=PlaywrightPageFetcher(guard=guard),
        )

    async def capture(self, request: ExternalCaptureRequest) -> CaptureReceipt:
        captured_at = self._clock()
        started_tick = self._monotonic()
        attempts: list[CaptureAttempt] = []
        requested_url: str
        try:
            requested_url = await asyncio.to_thread(self.guard.validate, request.url)
        except ExternalSourceError as exc:
            return self._failure_receipt(
                request=request,
                requested_url=request.url,
                attempts=(
                    CaptureAttempt(
                        method="trafilatura_static",
                        status="tool_failure",
                        extracted_characters=0,
                        failure_code=exc.code,
                    ),
                ),
                captured_at=captured_at,
                started_tick=started_tick,
            )

        methods: list[
            tuple[
                Literal[
                    "pypdf_static",
                    "pdfium_edinet_public_pdf",
                    "trafilatura_static",
                    "exa_hosted_web_fetch",
                    "playwright_browser",
                ],
                PageFetcher,
            ]
        ] = []
        if request.render_policy in {"auto", "static"} and self.static_fetcher is not None:
            methods.append(("trafilatura_static", self.static_fetcher))
        if (
            request.render_policy in {"auto", "hosted"}
            and self.hosted_fetcher is not None
        ):
            methods.append(("exa_hosted_web_fetch", self.hosted_fetcher))
        if request.render_policy in {"auto", "browser"} and self.browser_fetcher:
            methods.append(("playwright_browser", self.browser_fetcher))
        edinet_document = edinet_document_number(requested_url)
        if edinet_document or request.pdf_page is not None:
            pdf_method = "pdfium_edinet_public_pdf" if edinet_document else "pypdf_static"
            pdf_origin = self.static_fetcher if edinet_document and request.pdf_page is None else self.pdf_fetcher
            methods = [(pdf_method, pdf_origin or StaticHTTPPageFetcher(guard=self.guard))]
        if request.render_policy in {"browser", "hosted"} and not methods:
            missing_method = (
                "playwright_browser"
                if request.render_policy == "browser"
                else "exa_hosted_web_fetch"
            )
            return self._failure_receipt(
                request=request,
                requested_url=requested_url,
                attempts=(
                    CaptureAttempt(
                        method=missing_method,
                        status="tool_failure",
                        extracted_characters=0,
                        failure_code=(
                            "capture_browser_fetcher_unavailable"
                            if request.render_policy == "browser"
                            else "capture_hosted_fetcher_unavailable"
                        ),
                    ),
                ),
                captured_at=captured_at,
                started_tick=started_tick,
            )

        last_page: FetchedPage | None = None
        last_text = ""
        selected_method: Literal[
            "arxiv_api_metadata",
            "hosted_reader_html", "deepseek_hosted_publication",
            "deepseek_hosted_notice",
            "x_public_embed",
            "sec_edgar_html",
            "pypdf_static",
            "pdfium_edinet_public_pdf",
            "trafilatura_static",
            "exa_hosted_web_fetch",
            "playwright_browser",
        ] | None = None
        from .public_posts import post_locator
        exact_public_post = post_locator(requested_url) is not None
        from .scholarly_sources import arxiv_locator
        scholarly_locator = arxiv_locator(requested_url)
        exact_scholarly_record = scholarly_locator is not None and scholarly_locator[0] == 'api'
        news_copy = request.candidate.public_news_copy
        if exact_public_post or exact_scholarly_record or news_copy:
            # Hosted page text cannot replace an unavailable/version-rejected
            # post while retaining the original post's identity and timestamp.
            methods = [(method, fetcher) for method, fetcher in methods if method == 'trafilatura_static']
        for method, fetcher in methods:
            try:
                page_args = {"pdf_page":request.pdf_page} if request.pdf_page is not None else {}
                page = await fetcher.fetch(requested_url, timeout_seconds=request.timeout_seconds, **page_args)
                if edinet_document and (page.final_url != requested_url or
                        page.extraction_method != "pdfium_edinet_public_pdf" or not page.pdf_window):
                    raise ExternalSourceError("capture_edinet_pdf_identity_unverified")
                if request.candidate.original_pdf_sha256 and (
                        not page.pdf_window or page.pdf_window.original_sha256 != request.candidate.original_pdf_sha256):
                    raise ExternalSourceError("capture_public_pdf_changed_since_discovery")
                if exact_public_post and page.extraction_method != 'x_public_embed':
                    raise ExternalSourceError('x_original_not_verified')
                if exact_scholarly_record and page.extraction_method != 'arxiv_api_metadata':
                    raise ExternalSourceError('arxiv_original_record_not_verified')
                if page.status_code is not None and not (
                    200 <= page.status_code < 300
                ):
                    raise ExternalSourceError(
                        f"capture_http_status_{page.status_code}"
                    )
                final_url = await asyncio.to_thread(self.guard.validate, page.final_url)
                page = page.model_copy(update={"final_url": final_url})
                if page.origin_failure_code:
                    attempts.append(CaptureAttempt(method=method, status='tool_failure',
                        extracted_characters=0, failure_code=page.origin_failure_code))
                if method == "trafilatura_static" and page.extraction_method in {"sec_edgar_html", "x_public_embed", "deepseek_hosted_notice", "hosted_reader_html", "deepseek_hosted_publication", "arxiv_api_metadata", "playwright_browser"}:
                    method = page.extraction_method
                if method == "trafilatura_static" and page.content_type == "application/pdf" and page.extracted_text is not None:
                    method = "pypdf_static"
                text = (
                    page.extracted_text.strip()
                    if page.extracted_text is not None
                    else self.extractor(page.html).strip()
                )
                if news_copy and (final_url != requested_url
                        or sha256(text.encode()).hexdigest() != news_copy.text_sha256):
                    raise ExternalSourceError("public_news_copy_changed_since_discovery")
            except ExternalSourceError as exc:
                attempts.append(
                    CaptureAttempt(
                        method=method,
                        status="tool_failure",
                        extracted_characters=0,
                        failure_code=exc.code,
                    )
                )
                text = ""
                page = None
                if exc.code in {'capture_browser_verification_required','capture_http_status_401', 'capture_http_status_402', 'capture_http_status_429',
                                'sec_http_401', 'sec_http_402', 'sec_http_429'} or public_address_failure(exc.code):
                    break
            except Exception:
                attempts.append(
                    CaptureAttempt(
                        method=method,
                        status="tool_failure",
                        extracted_characters=0,
                        failure_code="capture_unclassified_failure",
                    )
                )
                text = ""
                page = None

            if page is not None:
                last_page = page
                last_text = text
                attempts.append(
                    CaptureAttempt(
                        method=method,
                        status=(
                            "ok"
                            if len(text) >= request.minimum_useful_characters
                            else "empty"
                        ),
                        extracted_characters=len(text),
                        failure_code=(
                            None
                            if len(text) >= request.minimum_useful_characters
                            else "capture_extracted_text_below_minimum"
                        ),
                    )
                )
                if len(text) >= request.minimum_useful_characters:
                    selected_method = method
                    break

        if selected_method is None or last_page is None:
            return self._failure_receipt(
                request=request,
                requested_url=requested_url,
                attempts=tuple(attempts),
                captured_at=captured_at,
                started_tick=started_tick,
            )

        bounded_text = last_text[: request.max_characters]
        body = {
            "schema_version": CAPTURE_RECEIPT_SCHEMA_VERSION,
            "status": "captured",
            "authority_state": "captured_source_candidate",
            "branch_id": request.branch_id,
            "case_id": request.run_scope.case_id,
            "execution_attempt_id": request.run_scope.execution_attempt_id,
            "purpose": request.discovery_receipt.purpose,
            "research_as_of": _iso(request.run_scope.research_as_of),
            "source_policy": request.discovery_receipt.source_policy,
            "data_snapshot_id": request.run_scope.data_snapshot_id,
            "method_sha256": request.run_scope.method_sha256,
            "run_scope_digest": request.run_scope.run_scope_digest,
            "discovery_receipt_digest": request.discovery_receipt.receipt_digest,
            "candidate_id": request.candidate_id,
            "provider_id": request.candidate.provider_id,
            "query_digest": request.candidate.query_digest,
            "requested_url": requested_url,
            "final_url": last_page.final_url,
            "source_domain": str(urlsplit(last_page.final_url).hostname or "").lower(),
            "capture_method": selected_method,
            "attempts": [row.model_dump(mode="json") for row in attempts],
            "text": bounded_text,
            "extracted_characters": len(last_text),
            "truncated": len(last_text) > len(bounded_text),
            "decoded_html_utf8_sha256": (
                _utf8_sha256(last_page.html)
                if last_page.extracted_text is None
                else None
            ),
            "text_digest": _utf8_sha256(last_text),
            "captured_at": _iso(captured_at),
            "elapsed_ms": max(0, round((self._monotonic() - started_tick) * 1000)),
            "captured_candidate_is_not_evidence": True,
            "admission_required_before_citation": True,
            "failure_is_not_public_information_gap": True,
            "archive_grade": False,
            "robots_enforced": False,
            "source_capture_authority": False,
            "transport_authority": request.transport_authority,
            "production_status": request.production_status,
        }
        if last_page.pdf_window is not None:
            body["pdf_window"] = last_page.pdf_window.model_dump(mode="json")
        return CaptureReceipt(**body, receipt_digest=canonical_digest(body))

    def _failure_receipt(
        self,
        *,
        request: ExternalCaptureRequest,
        requested_url: str,
        attempts: tuple[CaptureAttempt, ...],
        captured_at: datetime,
        started_tick: float,
    ) -> CaptureReceipt:
        body = {
            "schema_version": CAPTURE_RECEIPT_SCHEMA_VERSION,
            "status": "tool_failure",
            "authority_state": "tool_failure",
            "branch_id": request.branch_id,
            "case_id": request.run_scope.case_id,
            "execution_attempt_id": request.run_scope.execution_attempt_id,
            "purpose": request.discovery_receipt.purpose,
            "research_as_of": _iso(request.run_scope.research_as_of),
            "source_policy": request.discovery_receipt.source_policy,
            "data_snapshot_id": request.run_scope.data_snapshot_id,
            "method_sha256": request.run_scope.method_sha256,
            "run_scope_digest": request.run_scope.run_scope_digest,
            "discovery_receipt_digest": request.discovery_receipt.receipt_digest,
            "candidate_id": request.candidate_id,
            "provider_id": request.candidate.provider_id,
            "query_digest": request.candidate.query_digest,
            "requested_url": requested_url,
            "final_url": None,
            "source_domain": None,
            "capture_method": None,
            "attempts": [row.model_dump(mode="json") for row in attempts],
            "text": "",
            "extracted_characters": 0,
            "truncated": False,
            "decoded_html_utf8_sha256": None,
            "text_digest": None,
            "captured_at": _iso(captured_at),
            "elapsed_ms": max(0, round((self._monotonic() - started_tick) * 1000)),
            "captured_candidate_is_not_evidence": True,
            "admission_required_before_citation": True,
            "failure_is_not_public_information_gap": True,
            "archive_grade": False,
            "robots_enforced": False,
            "source_capture_authority": False,
            "transport_authority": request.transport_authority,
            "production_status": request.production_status,
        }
        return CaptureReceipt(**body, receipt_digest=canonical_digest(body))


def _parse_exa_search_text(text: str) -> list[ProviderHit]:
    hits: list[ProviderHit] = []
    for block in _EXA_RESULT_SEPARATOR.split(text):
        fields: dict[str, str] = {}
        highlights: list[str] = []
        collecting_highlights = False
        for raw_line in block.splitlines():
            line = raw_line.strip()
            match = _EXA_FIELD.match(line)
            if match:
                key, value = match.groups()
                fields[key] = value.strip()
                collecting_highlights = key == "Highlights"
                if collecting_highlights and value.strip():
                    highlights.append(value.strip())
                continue
            if collecting_highlights and line:
                highlights.append(line)
        title = fields.get("Title", "").strip()
        url = fields.get("URL", "").strip()
        if title and url:
            published = fields.get("Published", "").strip()
            hits.append(
                ProviderHit(
                    title=title,
                    url=url,
                    snippet="\n".join(highlights).strip(),
                    published_at=(published if published and published != "N/A" else None),
                )
            )
    return hits


def _parse_structured_search_hits(value: Any) -> list[ProviderHit]:
    """Prefer hosted-provider structured results without depending on one schema."""

    queue: list[Any] = [value]
    hits: list[ProviderHit] = []
    seen_urls: set[str] = set()
    visited = 0
    while queue and visited < 100:
        current = queue.pop(0)
        visited += 1
        if isinstance(current, Mapping):
            url = str(current.get("url") or current.get("href") or "").strip()
            title = str(current.get("title") or current.get("name") or "").strip()
            if url and title and url not in seen_urls:
                seen_urls.add(url)
                snippet_value = (
                    current.get("snippet")
                    or current.get("text")
                    or current.get("highlights")
                    or current.get("content")
                    or ""
                )
                if isinstance(snippet_value, Sequence) and not isinstance(
                    snippet_value, (str, bytes)
                ):
                    snippet_value = "\n".join(str(row) for row in snippet_value)
                hits.append(
                    ProviderHit(
                        title=title,
                        url=url,
                        snippet=str(snippet_value).strip(),
                        published_at=(
                            str(
                                current.get("published_at")
                                or current.get("publishedDate")
                                or current.get("date")
                                or ""
                            ).strip()
                            or None
                        ),
                    )
                )
            queue.extend(current.values())
        elif isinstance(current, Sequence) and not isinstance(
            current, (str, bytes)
        ):
            queue.extend(current)
    return hits


def _tool_result_text(result: Any) -> list[str]:
    content = _read_attr(result, "content", default=())
    if not isinstance(content, Sequence) or isinstance(content, (str, bytes)):
        return []
    output: list[str] = []
    for item in content:
        item_type = _read_attr(item, "type", default=None)
        if item_type != "text":
            continue
        value = _read_attr(item, "text", default="")
        if value:
            output.append(str(value))
    return output


def _first_exa_document_url(text: str) -> str | None:
    """Read the bound URL header emitted for the first fetched Exa document."""

    for line in text.splitlines()[:12]:
        if line.startswith("URL:"):
            value = line.partition(":")[2].strip()
            return value or None
    return None


def _read_attr(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(value, Mapping) and name in value:
            return value[name]
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _canonicalize_candidate_url(raw_url: str) -> str:
    try:
        canonical = _canonicalize_https_url(raw_url)
    except (ExternalSourceError, ValueError) as exc:
        raise ExternalSourceError("discovery_candidate_url_invalid") from exc
    host = str(urlsplit(canonical).hostname or "").lower()
    if _is_ip_literal(host):
        _require_public_address(host)
    elif not _valid_hostname(host):
        raise ExternalSourceError("discovery_candidate_host_invalid")
    return canonical


def _canonicalize_https_url(raw_url: str) -> str:
    parts = urlsplit(str(raw_url).strip())
    if (
        parts.scheme.lower() != "https"
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ExternalSourceError("public_https_url_invalid")
    try:
        host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        port = parts.port
    except (UnicodeError, ValueError) as exc:
        raise ExternalSourceError("public_https_host_invalid") from exc
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ExternalSourceError("public_https_host_forbidden")
    if port not in {None, 443}:
        raise ExternalSourceError("public_https_port_forbidden")
    query: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.casefold()
        if (
            lowered.startswith("utm_")
            or lowered in _TRACKING_QUERY_KEYS
            or lowered in _SENSITIVE_QUERY_KEYS
        ):
            continue
        query.append((key, value))
    if _is_ip_literal(host) and ":" in host:
        netloc = f"[{host}]"
    else:
        netloc = host
    return urlunsplit(
        (
            "https",
            netloc,
            parts.path or "/",
            urlencode(sorted(query)),
            "",
        )
    )


def _valid_hostname(host: str) -> bool:
    if not host or len(host) > 253 or host.endswith(".local"):
        return False
    labels = host.split(".")
    return len(labels) >= 2 and all(_HOST_LABEL.fullmatch(label) for label in labels)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _require_public_address(raw_address: str) -> None:
    try:
        address = ipaddress.ip_address(raw_address)
    except ValueError as exc:
        raise ExternalSourceError("capture_resolved_address_invalid") from exc
    if not address.is_global:
        raise ExternalSourceError("capture_resolved_address_forbidden")


def _resolve_host(host: str) -> tuple[str, ...]:
    from .public_network import public_dns_proxy, resolve_public_dns
    if proxy := public_dns_proxy():
        return resolve_public_dns(host, proxy)
    rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return tuple(sorted({str(row[4][0]) for row in rows}))


def _host_in_domains(host: str, domains: Sequence[str]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _utf8_sha256(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


__all__ = [
    "CAPTURE_RECEIPT_SCHEMA_VERSION",
    "DISCOVERY_RECEIPT_SCHEMA_VERSION",
    "EXA_HOSTED_MCP_ENDPOINT",
    "RETRIEVAL_CANDIDATE_SCHEMA_VERSION",
    "CaptureReceipt",
    "DDGSDiagnosticProvider",
    "DiscoveryReceipt",
    "ExaHostedMCPProvider",
    "ExaHostedMCPPageFetcher",
    "ExternalCaptureRequest",
    "ExternalSearchRequest",
    "ExternalSourceCapture",
    "ExternalSourceDiscovery",
    "ExternalSourceError",
    "FetchedPage",
    "PlaywrightPageFetcher",
    "ProviderHit",
    "PublicURLGuard",
    "RetrievalCandidate",
    "StaticHTTPPageFetcher",
    "trafilatura_extract_text",
]
