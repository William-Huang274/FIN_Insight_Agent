"""Ordinary conversation tool over existing Exa discovery/capture and SQLite records."""
from datetime import datetime, timezone
from collections import Counter
import json
import httpx
import re
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field

from langchain_core.tools import tool, ToolException
from langgraph.prebuilt import ToolRuntime

from sec_agent.research_foundation.contracts import canonical_sha256
from sec_agent.research_foundation.dated_web_discovery import SearchReadOrigin, is_url_query, public_source_recovery_query
from sec_agent.research_foundation.external_sources import (
    ConversationSourceScope, ExaHostedMCPProvider, ExaHostedMCPPageFetcher,
    ExternalSourceDiscovery, ExternalSourceCapture, ExternalSourceError, PublicURLGuard,
    DDGSDiagnosticProvider, StaticHTTPPageFetcher, ExaTaskQuota, WEB_DISPATCH_RECONCILIATION_CODES,
    public_address_failure,
)
from sec_agent.research_foundation.source_capture_cache import ScopedSourceCaptureCache
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest
from sec_agent.research_foundation.web_source_navigation import WebSourceReader
from .conversation_agent import GrantedTool


def compact_search_navigation(visible):
    """One lossless navigation projection; immutable artifacts keep full receipts."""
    from copy import deepcopy
    result = deepcopy(visible)
    attempts = (result.get('execution_receipt') or {}).get('attempts', [])
    rows = list(result.get('unresolved_originals', []))
    for attempt in attempts:
        rows.extend(attempt.pop('unresolved_originals', []))
    # Older saved results embedded a repr of all attempts in the human notice.
    prefix = 'Public web discovery. Snippets are not citations. Read a WEB document_id in this branch; an empty result or tool failure is not a public-information gap.'
    if result.get('notice', '').startswith(prefix):
        result['notice'] = prefix
    unique = {}
    for row in rows:
        row = deepcopy(row)
        # Keep all observed URLs and flags, but express the identical read action
        # once. No titles/content from unadmitted pages are introduced here.
        for nav in row.get('observed_navigation', []):
            expected = {'tool':'read_public_source', 'arguments':{'operation':'search', 'query':nav['url']}}
            if nav.get('readback') == expected:
                nav.pop('readback')
        if public_address_failure(row.get('reason', '')):
            row.pop('publisher_search', None)
        identity = json.dumps(row, sort_keys=True, ensure_ascii=False)
        unique[identity] = row
    if unique:
        result['unresolved_originals'] = list(unique.values())
        if any(not public_address_failure(row.get('reason', '')) or row.get('observed_navigation') for row in unique.values()):
            result['navigation_readback'] = {'tool':'read_public_source',
                'arguments_template':{'operation':'search', 'query':'<selected exact url>'},
                'meaning':'Choose an observed alternate. If an original failed address validation, use a different observed link. Locators are not dated evidence.'}
    return result


def _source_schema_feedback(arguments):
    """Validate caller fields before invoking discovery, persistence or capture."""
    from pydantic import ValidationError
    parameters = {key:arguments[key] for key in ('operation','query','document_id','offset','max_characters',
        'search_backend','search_language','start_published_date','end_published_date') if key in arguments}
    try:
        SourceDocumentRequest(source_space='web',**parameters)
    except ValidationError as exc:
        return {'feedback_kind':'public_source_request_validation','code':'invalid_source_request_parameters',
            'request_dispatched':False,'request_modified':False,'submitted_arguments':dict(arguments),
            'invalid_fields':[{'field':'.'.join(map(str,e['loc'])),'type':e['type'],'message':e['msg']}
                              for e in exc.errors(include_url=False,include_input=False,include_context=False)],
            'next_step':'Choose the intended operation. For a public URL use operation=search, query=URL, '
                'without document_id. A document_id must be copied from a returned source directory. '
                'For in-document search use that ID and keywords. Correct invalid fields before resubmitting; no query was sent.'}
    return None


def _exact_repository_request(query, backend):
    """GitHub keyword backends must not discard an explicit repository and record key."""
    if backend not in {'github', 'github_issues'} or not query.strip().lower().startswith('tech:'):
        return False
    from .technical_endpoints import resolve
    spec = resolve(query.strip()[5:].strip())
    return bool(spec and spec.kind in {'issue', 'release', 'compare'})


def public_web_request_feedback(arguments):
    """Describe a correctable operation/parameter mismatch without executing it."""
    operation, document = arguments.get('operation'), arguments.get('document_id')
    fields = []
    if operation == 'read' and arguments.get('query'):
        fields.append('query')
    if operation != 'search' or document:
        fields += [key for key in ('issuer', 'search_language', 'start_published_date', 'end_published_date')
                   if arguments.get(key) is not None]
        if arguments.get('include_domains'):
            fields.append('include_domains')
        if arguments.get('search_backend', 'auto') != 'auto':
            fields.append('search_backend')
    if not fields:
        return _source_schema_feedback(arguments)
    if (operation == 'read' and not document and fields == ['query']
            and re.fullmatch(r'https?://[^\s]+', arguments['query'], flags=re.I)):
        return {'feedback_kind':'public_source_request_validation',
                'code':'url_requires_search', 'request_dispatched':False, 'request_modified':False,
                'read_options':[{'tool':'read_public_source','operation':'search','query':arguments['query']}],
                'next_step':'Search this URL first. Read only the returned document_id.'}
    return {'feedback_kind': 'public_source_request_validation',
        'code': 'parameters_not_applicable_to_operation', 'request_dispatched': False,
        'request_modified': False, 'submitted_arguments': dict(arguments),
        'inapplicable_fields': fields,
        'read_options': [{'tool': 'read_public_source', 'operation': operation,
            'document_id': document, 'remove_fields': fields}],
        'next_step': 'Resubmit your intended operation without these fields. '
            'Search backend, language and publication filters apply only to global search '
            '(operation=search without document_id). Read uses document_id, offset and max_characters. '
            'To search inside this document use operation=search, document_id and query. '
            'No source selection or research judgment was changed.'}


def search_execution_faults(result):
    """Metering/dispatch faults must not masquerade as a researched absence."""
    fatal = WEB_DISPATCH_RECONCILIATION_CODES
    found = set()
    for attempt in (result.get('execution_receipt') or {}).get('attempts', []):
        code = attempt.get('failure_code')
        if code in fatal:
            found.add(code)
        for failure in attempt.get('verification_failures', {}):
            code = failure.split(':', 1)[-1]
            if code in fatal:
                found.add(code)
    return sorted(found)


def _navigation_once(rows):
    """Preserve unique navigation records and their parent links in the model view."""
    seen, output = {}, []
    for row in rows:
        links = row.get("observed_navigation")
        if not links:
            output.append(row)
            continue
        local, shared = [], {}
        for link in links:
            marker = json.dumps(link, ensure_ascii=False, sort_keys=True)
            if marker in seen and seen[marker][0] != row["url"]:
                parent, index = seen[marker]
                shared.setdefault(parent, []).append(index)
            else:
                seen[marker] = (row["url"], len(local))
                local.append(link)
        current = dict(row, observed_navigation=local)
        if shared:
            current["also_observed_navigation"] = [
                {"from_url": parent, "zero_based_indices": indices}
                for parent, indices in shared.items()]
        output.append(current)
    return output


def web_read_feedback(result):
    """Explain only recorded obstacles, without exposing excluded candidate data."""
    verification = Counter()
    for attempt in (result.get('execution_receipt') or {}).get('attempts', []):
        verification.update(attempt.get('verification_failures', {}))
    details = ([{'kind':'source_verification_failures','stages':dict(verification),
        'meaning':'搜索与读取分开计。original_read 是原站访问；deepseek_fetch 是 DS 网页抓取；date_verification 是日期核验/备用读取。这些失败不表示 DS Search 没有返回候选，也不表示信息不存在。'}]
        if verification else [])
    from sec_agent.research_foundation.public_network import network_feedback
    route_failures = list(verification) + [str(a.get('failure_code', '')) for a in
        (result.get('execution_receipt') or {}).get('attempts', [])]
    route_feedback = ([network_feedback()] if any(any(marker in failure.lower()
        for marker in ('connection', 'timeout', 'tls', 'dns', 'connecterror'))
        for failure in route_failures) else [])
    if any('browser:' in failure for failure in verification):
        details.append({'kind':'browser_read_incomplete',
            'meaning':'已尝试浏览器读取，仍未取得可用正文。not_installed 是部署缺少浏览器；content_incomplete 是动态内容仍未加载；access_challenge 是访问验证。保留网址，修复工具或改读发布者其他原件，不得当作未披露。'})
    if result.get('items'):
        return details + route_feedback
    counts = Counter()
    codes = set()
    engines = {}
    returned = 0
    no_overlap = 0
    for attempt in (result.get('execution_receipt') or {}).get('attempts', []):
        counts.update(attempt.get('date_filter_counts', {}))
        codes.add(attempt.get('failure_code'))
        engines.update(attempt.get('engine_http', {}))
        returned += attempt.get('returned_hits', 0)
        no_overlap += attempt.get('candidate_filter_counts', {}).get('no_query_term_overlap', 0)
    feedback = []
    if no_overlap:
        feedback.append({'kind':'fallback_query_mismatch','count':no_overlap,
            'meaning':'备用搜索返回的这些候选与查询词没有可见对应，未当作有效结果。此检查不是语义相关性判断，也不证明资料不存在；可改用产品名、同义表达或明确发布者的站内查询。'})
    if returned and counts:
        feedback.append({'kind':'candidates_not_admitted', 'returned_hits':returned, 'reasons':dict(counts),
            'meaning':'检索找到了候选，当前没有可读的已核定版本。若已有公开 HTTPS 原件或出版页网址，可将完整网址作为 query 直接核查。'})
    if any(status != 200 for status in engines.values()):
        feedback.append({'kind':'search_engine_health', 'engine_http':engines,
            'meaning':'部分搜索引擎未提供正常结果。429 表示限流，202 表示请求被接受但未返回标准结果页。已知的公开网址可直接核查；已有材料仍可使用。'})
    if counts['after_cutoff']:
        feedback.append({'kind':'after_cutoff','count':counts['after_cutoff'],
            'meaning':'部分候选晚于研究截止日。按发布日历倒推当时最近已公布的一期，再找当期归档。',
            'method_readback':{'tool':'get_research_method','arguments':{
                'method_id':'macro_valuation','section':'数据版本与当前研究入口'}}})
    if counts['origin_403'] or 'capture_http_status_403' in codes:
        feedback.append({'kind':'origin_403','meaning':'原站拒绝了本次访问（HTTP 403）。可查同一发布者的其他公开原件或正式转载，核对版本和出处。'})
    if counts['origin_access_challenge']:
        feedback.append({'kind':'origin_access_challenge','meaning':'原站返回安全验证页（可能是 HTTP 200），没有取得原文；这不是日期缺失或未披露。可查同发布者的产品文档、官方 API 或同版原件，不要把挑战脚本当正文。'})
    if counts['scholarly_metadata_unavailable']:
        feedback.append({'kind':'scholarly_metadata_unavailable','meaning':'论文官方版本元数据尚未取得，不能据此认定论文不存在。可用准确 arXiv ID/版本链接核查；版本日期与全文读取分别计。'})
    origin_http = {key[7:]:n for key,n in counts.items() if key.startswith('origin_') and key[7:].isdigit() and key != 'origin_403'}
    if origin_http:
        feedback.append({'kind':'origin_http','http_status_counts':origin_http,
            'meaning':'原站读取返回以下 HTTP 状态。404 表示这个地址未找到，429 表示限流，5xx 表示服务故障。'})
    if counts['date_unverified'] or counts['date_lookup_unavailable'] or counts['origin_unavailable'] or counts['redirect']:
        feedback.append({'kind':'date_not_established','meaning':'有候选未能核定公开日期。可改查有明确发布日期的公告或历史归档。'})
    x_failures = {k:v for k,v in counts.items() if k.startswith('x_') or k.startswith('public_data_')}
    if x_failures:
        feedback.append({'kind':'public_post_access', 'outcomes':x_failures,
            'meaning':'公开帖读取未完成或版本不符合截止时点。不能据此认定作者未发言。可查该机构官网同步公告或准确注明来源的同期转述；蓝 V 不等于身份及内容已核实。',
            'method_readback':{'tool':'get_research_method','arguments':{'method_id':'event_policy','section':'发言原件与账号身份'}}})
    if any(str(code).startswith('searxng_') for code in codes):
        feedback.append({'kind':'regional_search_fault', 'codes':sorted(str(c) for c in codes if str(c).startswith('searxng_')),
            'meaning':'所选检索通道未正常完成。not_configured 是部署未配置，CAPTCHA 是访问验证，timeout/TLS 是连接问题；均不表示没有资料。可选其他已配置通道或已知原件网址，不自动重复故障请求。'})
    if 'searxng_selected_engines_disabled_use_auto_or_other_backend' in codes:
        from sec_agent.research_foundation.regional_search import search_availability
        feedback.append({'kind': 'disabled_search_backend', **search_availability()})
    if 'exa_mcp_rate_limited' in codes:
        feedback.append({'kind':'search_rate_limited','meaning':'Exa 本次限流；备用通道的结果另计。'})
    if 'deepseek_query_exceeds_128_characters' in codes:
        feedback.append({'kind':'query_length','meaning':'DeepSeek Search 单次最多 128 个字符；本次未向它发送截短的查询，其余通道另计。'})
    if any(str(code).startswith('deepseek_') and code != 'deepseek_query_exceeds_128_characters' for code in codes):
        feedback.append({'kind':'search_backup_unavailable','meaning':'DeepSeek 搜索未成功，具体错误在通道回执里；DDGS 另行尝试。这不能证明有关资料不存在。'})
    if 'ddgs_reported_no_results' in codes:
        feedback.append({'kind':'fallback_empty','meaning':'DDGS 报告未返回结果，原因未明。可换资料产品或参考期间；本次未检得不能证明没有披露。'})
    elif 'ddgs_search_failed' in codes:
        feedback.append({'kind':'fallback_failed','meaning':'DDGS 搜索调用失败，本次没有完成备用检索。'})
    return details + feedback + route_feedback


def public_source_recovery(result, arguments):
    """One typed next step, derived from the observed source failure."""
    receipt = result.get('execution_receipt') or {}
    if result.get('items') or receipt.get('status') in {'coverage_boundary','scope_ineligible'}:
        return None
    attempts = receipt.get('attempts', ())
    codes = {a['failure_code'] for a in attempts if a.get('failure_code')}
    codes.update(key.split(':', 1)[-1] for a in attempts for key in a.get('verification_failures', {}))
    outcomes = {key for a in attempts for key,count in a.get('date_filter_counts', {}).items() if count}
    codes.update(outcomes)
    if search_execution_faults(result):
        return {'status':'host_dispatch_reconciliation',
                'guidance':'调用或计费尚未确认。保留已有证据，等待宿主核对。'}
    if codes & {'capture_url_invalid_or_forbidden','capture_host_invalid'}:
        return {'status':'locator_rejected',
                'guidance':'该地址不在允许的公开网址范围。请沿已经观察到的准确官方入口核查，同一地址无需重发。'}
    if any(public_address_failure(c) for c in codes):
        return {'status':'host_network_repair',
                'guidance':'已选网址未通过公网地址或 DNS 校验。保留网址和已有证据，跳过当前地址的重发。'
                           '当前出口需由宿主核对；若已有另一条官方入口，可只补查未核实的事项。'}
    query = arguments.get('query', '')
    if 'capture_browser_verification_required' in codes:
        return {'status':'publisher_browser_verification_required',
                'guidance':'保留已定位的原刊地址、缺项和其他已读证据。原站返回浏览器验证页。'
                           '如有允许的出版方入口可补读该项；同一地址无需重发，摘要只能用于定位。'}
    if is_url_query(query) and codes & {'origin_401', 'origin_402', 'capture_http_status_401',
                                       'capture_http_status_402'}:
        return {'status':'publisher_access_restricted',
                'guidance':'已定位所选原刊网址，原站拒绝当前请求。保留原刊线索及已经读到的其他证据。'
                           '同一网址无需重发。若有发布方公开版或合法授权，可补读这一项；搜索摘要不能充当原文。'}
    if (arguments.get('operation') == 'search' and not arguments.get('document_id')
            and not is_url_query(query) and arguments.get('search_backend', 'auto') != 'auto'
            and any(c.startswith('searxng_') for c in codes)):
        next_arguments = {k:arguments[k] for k in ('operation','query','start_published_date',
                          'end_published_date','search_language') if arguments.get(k) is not None}
        return {'status':'alternate_search_route', 'next_call':{'tool':'read_public_source','arguments':next_arguments},
                'guidance':'显式搜索通道失败。按给出的原查询和发布日期范围走一次自动通道，保留此前取得的证据。'}
    if (any('rate_limited' in c or c in {'origin_429','capture_http_status_429','sec_http_429'} for c in codes)
            or any(429 in a.get('engine_http', {}).values() for a in attempts)):
        return {'status':'rate_limited',
                'guidance':'此次通道已限流。保留已有证据，按已配置的备用通道回执继续，或等待服务恢复。跳过对同一通道的立即重发。'}
    if codes & {'origin_403','origin_access_challenge','origin_404','capture_access_challenge',
                'capture_http_status_403','capture_http_status_404','origin_render_failed'} or any(
                    'browser:' in c or c.startswith('capture_http_status_403;') for c in codes):
        recovery = {'status':'alternate_public_original',
                    'guidance':'当前原站拒绝、需要验证或未取得正文。沿已观察的官方原件、版本归档或监管入口核对同一事项。'}
        regulatory = (result.get('issuer_navigation') or {}).get('regulatory_readback')
        if regulatory:
            recovery['next_call'] = regulatory
        elif is_url_query(query) and (alternative := public_source_recovery_query(query)).startswith('"10.'):
            recovery['next_call'] = {'tool':'read_public_source','arguments':{'operation':'search','query':alternative}}
        if 'next_call' in recovery:
            call = recovery['next_call']
            recovery['next_call'] = {**call, 'arguments':{**call['arguments'], **{key:arguments[key] for key in
                ('start_published_date','end_published_date') if arguments.get(key) is not None}}}
        return recovery
    if 'publisher_date_conflict' in outcomes:
        return {'status':'verify_same_version_date',
                'guidance':'同一份文件的同类日期字段互相冲突。保留准确网址，沿发布方目录或版本档案核对；其它已核实来源继续可用。'}
    if outcomes & {'date_unverified','date_lookup_unavailable','after_cutoff','publisher_directory_not_dated_document',
                   'original_publication_range_unverified'}:
        return {'status':'verify_same_version_date',
                'guidance':'候选尚无合格发布日期。按截止日改查该版本的正式公告或档案，保留其它已核实证据。'}
    if any(any(word in c for word in ('timeout','connection','tls','request_failed','engines_unavailable'))
           or c.endswith('_search_failed') for c in codes):
        return {'status':'transport_unavailable',
                'guidance':'本次通道未完成。工具已处理可判定的自动恢复，请沿回执里其他可用入口仅补这一项；保留已读原文。'}
    return None


def disclosure_contact(environment, settings):
    """Resolve the server's SEC access identity without giving credentials to a model."""
    identity = environment.get("SEC_USER_AGENT")
    if not identity and environment.get("FINSIGHT_SEC_CONTACT_EMAIL"):
        from financial_facts.sec_snapshot import sec_user_agent_from_environment
        identity = sec_user_agent_from_environment(environment)
    if not identity and settings.get("sec_web_identity_file"):
        identity = Path(settings["sec_web_identity_file"]).read_text(encoding="utf8").strip()
    return identity or None


def public_reader(*, thread_id, cache_root, research_as_of, sec_user_agent=None, paid_search=None):
    """Use the same origin, date, discovery and capture rules on both personal surfaces."""
    from uuid import UUID
    thread_id = str(UUID(thread_id))
    quota = ExaTaskQuota(Path(cache_root).resolve() / thread_id)
    guard = PublicURLGuard()
    static_origin = StaticHTTPPageFetcher(guard=guard)
    from sec_agent.research_foundation.public_origin import PublicOriginFetcher
    from sec_agent.research_foundation.external_sources import PlaywrightPageFetcher
    origin = PublicOriginFetcher(static_origin, PlaywrightPageFetcher(guard=guard))
    from sec_agent.research_foundation.hosted_public_html import HostedPublicHTML
    origin = HostedPublicHTML(origin, guard=guard)
    from sec_agent.research_foundation.government_sources import GovernmentSourceFetcher
    origin = GovernmentSourceFetcher(origin, paid_search)
    if research_as_of:
        from sec_agent.research_foundation.company_disclosures import CompanySources
        companies = CompanySources(sec_user_agent, origin)
        origin = SearchReadOrigin(companies)
    from sec_agent.research_foundation.public_posts import PublicPostFetcher
    from .market_prices import task_cutoff
    origin = SearchReadOrigin(PublicPostFetcher(origin, cutoff=task_cutoff(research_as_of)))
    from sec_agent.research_foundation.scholarly_sources import ArxivSources
    scholarly = ArxivSources(origin)
    origin = scholarly
    capture = ExternalSourceCapture(guard=guard, static_fetcher=origin,
        hosted_fetcher=ExaHostedMCPPageFetcher(guard=guard,max_characters=200000,quota=quota))
    cached = ScopedSourceCaptureCache(root=cache_root,thread_id=thread_id,capture=capture,guard=guard)
    from sec_agent.research_foundation.regional_search import SearxNGProvider, SelectedSearchDiscovery
    regional_provider = SearxNGProvider()
    regional = ExternalSourceDiscovery(primary=regional_provider)
    fallback = DDGSDiagnosticProvider()
    discovery = ExternalSourceDiscovery(primary=ExaHostedMCPProvider(quota=quota), diagnostic_fallback=None if research_as_of else fallback)
    if research_as_of:
        from sec_agent.research_foundation.dated_web_discovery import DatedWebDiscovery
        discovery = DatedWebDiscovery(discovery, ExaHostedMCPPageFetcher(guard=guard,max_characters=8000,quota=quota),
            fallback_discovery=ExternalSourceDiscovery(primary=fallback), origin_fetcher=origin,
            search_backup=ExternalSourceDiscovery(primary=paid_search) if paid_search else None, companies=companies,
            scholarly=scholarly, regional_discovery=regional if regional_provider.endpoint else None,
            news_copy_fetcher=static_origin, exa_quota=quota)
    else:
        discovery = SelectedSearchDiscovery(discovery, regional)
    reader = WebSourceReader(discovery=discovery,capture=cached)
    return reader, quota, regional_provider


def sponsored_public_tools(*, thread_id, run_id, method_digest, cache_root, as_of, contact,
                           include_public_data=False):
    """Only grant public discovery and reading. An undated chat follows the day of the turn."""
    from .source_toolkit import source_catalog
    ceiling = datetime.now(timezone.utc).date()
    if as_of:
        ceiling = min(ceiling, datetime.fromisoformat(as_of.replace("Z", "+00:00")).date())
    if include_public_data:
        from .source_toolkit import source_tools
        return source_tools(thread_id=thread_id, run_id=run_id, method_digest=method_digest,
                            cache_root=cache_root, research_as_of=ceiling.isoformat(),
                            sec_user_agent=contact, public_only=True)
    web = public_web_tool(thread_id=thread_id, run_id=run_id, method_digest=method_digest,
                          cache_root=Path(cache_root) / "public-source-cache",
                          research_as_of=ceiling.isoformat(), sec_user_agent=contact)
    return [source_catalog([web]), web]


def public_source_scope(thread_id, run_id, method_digest, research_as_of):
    from uuid import UUID
    thread_id, run_id = str(UUID(thread_id)), str(UUID(run_id))
    cutoff = datetime.fromisoformat(research_as_of.replace('Z', '+00:00')) if research_as_of else datetime.now(timezone.utc)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    body = dict(schema_version="fin_ia_conversation_source_scope_v1_0", case_id=thread_id,
        research_as_of=cutoff.replace(hour=0,minute=0,second=0,microsecond=0).isoformat(),
        data_snapshot_id="dated-public-sources-v2" if research_as_of else "conversation-public-sources-v1",
        method_sha256=method_digest, selected_branch_ids=["conversation"], execution_attempt_id=run_id,
        source_policy="public_web_locator_only")
    # Pydantic canonical datetime serialization uses Z; hash the same representation.
    body["research_as_of"] = body["research_as_of"].replace("+00:00", "Z")
    return ConversationSourceScope(**body, run_scope_digest=canonical_sha256(body))


def public_web_tool(*, thread_id, run_id, method_digest, cache_root: Path, reader=None, research_as_of=None,
                    paid_search=None, sec_user_agent=None, imported_navigation=None, daily_market=None,
                    financial_source_lookup=None, technical_discovery=None, material_catalog=None,
                    technical_library=None):
    scope = public_source_scope(thread_id, run_id, method_digest, research_as_of)
    thread_id, run_id = str(scope.case_id), str(scope.execution_attempt_id)
    cutoff = scope.research_as_of
    from .technical_sources import TechnicalLibrary, PREFIX
    technical = technical_library or TechnicalLibrary(scope)
    if technical.scope.run_scope_digest != scope.run_scope_digest:
        raise ValueError("technical_scope_mismatch")
    quota = regional_provider = None
    if reader is None:
        reader, quota, regional_provider = public_reader(
            thread_id=thread_id, cache_root=cache_root, research_as_of=research_as_of,
            sec_user_agent=sec_user_agent, paid_search=paid_search)

    restored = set()
    # Exact receipts from a host-verified import, never model-supplied task IDs.
    imported_navigation = dict(imported_navigation or {})

    @tool(response_format="content_and_artifact")
    async def read_public_source(operation: Literal["search","read"], query: str = "",
            document_id: str | None = None, offset: int = 0, max_characters: int = 6000,
            pdf_page: int | None = None,
            start_published_date: str | None = None, end_published_date: str | None = None,
            search_backend: Literal['auto','bing','bing_china','baidu','github','bilibili'] = 'auto',
            search_language: str | None = None, runtime: ToolRuntime = None,
            evidence_need: Annotated[str | None, Field(max_length=160)] = None,
            issuer: Annotated[str | None, Field(min_length=2, max_length=160)] = None,
            include_domains: Annotated[list[str] | None, Field(max_length=12)] = None,
            market: str | None = None, variant: str | None = None):
        """Search public web sources, then read an exact returned WEB document ID.
        Track each requested source separately. For spoken remarks search the issuer,
        fiscal quarter and "earnings call transcript" together. Read the transcript
        even if the earnings release has the figures. For decisions and statutes
        verify the operative text. Preserve qualifiers such as over, up to and planned.
        For independent news coverage use a separate search with include_domains set to
        eligible publishers, no issuer, concise event terms and publication dates.
        Check publication_date and version_date separately. Do not treat a later update
        as proof of what the original version said. Read the returned article.
        For technical originals use tech: plus a short model or identifier. Use default
        backend, no domain filters. For MLPerf logs search "tech: MLPerf inference vX.Y
        CHIP SCENARIO performance summary" then search again with the exact matching
        choices[].query. All words filter file paths, remove words if no match.
        To inspect a GitHub submission use tech: github OWNER/REPO tree REF PATH_WORDS,
        then tech: github OWNER/REPO blob SHA from the matching entry.
        Optional market is a two-letter sales market, variant is a capacity or edition.
        Keep them separate from model and search_language. Verify the variant row.
        A listing proves only its displayed label and destination. Do not infer
        extra facts about codes or expand reference numbers from memory.
        For technical documents give the title,
        release or reference (PyPI name version, npm name version, RFC number,
        DOI, NCT number + results, FDA code, GitHub owner/repo issue number,
        Azure SKU region, TED notice). Keep region/version. Returned passages
        can be continued with document_id and next_offset. Null means stop, never use
        character_end as a cursor. Search within this document_id from offset 0 for
        a different term. A dated snapshot is not live.
        For a catalog miss use ordinary web search without the prefix.
        If a result has public_source_recovery, use its next_call once when present.
        Optional evidence_need tracks coverage only. Omit it unless copying an exact clause from the
        current user question. A paraphrase is ignored and never counted as question coverage.
        A host_network_repair or rate_limited receipt means stop repeating that route and keep earlier evidence.
        An exact ticker, trading day and close request can return an already read
        daily-market observation with requested_data_route. Use its source receipt.
        For published ETF duration or a Chinese interbank single-bond price, keep
        the exact ticker or bond code and observation date in the query. The tool
        verifies a fund's dated fact sheet or returns separately labelled SSE
        close, fund collateral valuation and interbank trade availability.
        Global discovery accepts search_backend=bing (international), bing_china,
        baidu (opt-in), github (repository search), bilibili (video discovery),
        or auto (existing providers plus configured regional fallback).
        search_language selects a locale such as zh-CN, zh-TW, ja-JP, ko-KR,
        en-US or ru-RU. Use local product names and native-language queries;
        Backend, language and publication filters apply only to global search,
        without document_id. Omit them when reading or searching inside a document.
        a site's location or a search result does not establish market coverage.
        site: can scope searches to zhihu.com, douyin.com, jimeng.jianying.com,
        eastmoney.com or 10jqka.com.cn. This is web discovery, not authenticated
        community search, video transcription or a financial database API.
        When publisher access fails, search can return a separately verified
        public news reprint. Read its document ID and cite its source_url with
        the recorded wire attribution. publisher_url is only the original locator.
        Engine availability is deployment-dependent; faults are reported, not
        silently replaced with a different paid engine. Search previews are not
        customer evidence until the actual content has been read and assessed.
        Thin JavaScript pages receive one bounded Playwright rendering attempt.
        Access challenges and incomplete rendering remain tool obstacles, not
        evidence of absent disclosure. Undated pages can return observed_navigation
        URLs in unresolved_originals: follow a chosen official documentation or
        pricing link through search(query=URL). These links are navigation only;
        they do not inherit a parent's date or prove historical availability.
        For a single known SEC issuer, optionally supply issuer as the exact name,
        ticker or CIK, e.g. "AMD" or "CIK:2488". Keep the metric and period in query.
        include_domains limits global search to acceptable publisher hostnames,
        including final page URLs. Omit to allow independently verified public reprints.
        A company name/ticker and earnings period can locate SEC filings, including
        6-K/20-F/40-F and amendments. An explicit SEC form selects that form from
        the issuer's inventory. Use YYYY-MM-DD start_published_date/end_published_date
        for publication dates (not financial reporting periods), on global search only.
        Filing indexes expose separate document/exhibit URLs; read a selected URL
        through search then its returned document ID. A 6-K is not always earnings.
        If the issuer site is blocked, use the returned regulatory_readback entry.
        For issuer
        websites search the company name plus "official website" and topic. Website
        roots in receipts are navigation only. Read documents before citing them.
        For a Congress.gov bill URL or explicit Congress/type/number, use
        read_legislation for official metadata, actions and text-version links;
        then read its selected official rendition here. Topic searches still use
        this search tool; Congress metadata is not a full-text keyword search.
        For government originals use site: with the issuing institution (e.g.
        gov.texas.gov, tceq.texas.gov, ercot.com, whitehouse.gov). Search receipts
        offer these scoped entries when the query names an institution. Read a
        release's observed links to find its directive or attachment; each linked
        document still needs its own date check. ERCOT notices may use a labelled
        hosted Fetch transcription when direct HTTP is unavailable.
        Public X posts can be found with site:x.com and author/topic, or a complete
        post URL. Read returned documents to see original embed text, author and
        timestamp; search coverage is incomplete. A badge does not establish
        identity or factual truth. event_policy provides optional news methods.
        arXiv abstract URLs resolve through its official versioned API record.
        The returned abstract is not the full paper: follow its versioned PDF
        or HTML link through search/read to inspect methods and results. A newer
        revision is not admitted under the original submission date.
        For a dated task, search with a complete public HTTPS URL as query to verify
        that original or its publisher's catalog page directly. Use the returned
        document ID and source URL; each accepted page has its own identity.
        To locate a section, search again with that document_id and keywords;
        this returns exact bounded passages from the captured original, which
        may be cited with their source locators. Only read adjacent character
        offsets if more context is needed. Global search previews are not verified evidence. Read original text before
        citing; assess publisher/date and preserve limitations. Only submit
        public search terms, never credentials or private uploaded content.
        For an original PDF, read one physical 1-based page with operation=read,
        document_id and pdf_page. Large PDFs initially cover only the introductory
        pages. Use their page navigation or the table of contents to read further.
        An offset with pdf_page refers to the text within that page.
        For Japanese EDINET reports, E plus five digits is an issuer code; an S-prefixed
        code identifies one filing. If no PDF URL is known, pass the original question
        to this tool with the issuer, report kind (annual or half-year), and exact
        reporting end month. Keep the month even if EDINET's list shows a full fiscal year.
        Leave the generic search engine and publication-date filters unset for this lookup.
        Alternatively use query_official_research_data with edinet_public_annual_reports
        or edinet_public_half_year_reports. With a known EDINET PDF URL, omit its query
        string, search for the URL, and read by document_id.
        For cross-listed issuers, where SEC material is acceptable, use SEC filing
        exhibits as an alternative, comparing issuer, report period and filing type.
        Foreign issuer interim statements may be 6-K exhibits even if no value is
        returned by SEC company facts. Keep the SEC filing and home-market filing
        as separate versions, and honor a request limited to the home regulator.
        For Korean numeric statements use read_korean_financial_statements. For the original
        ZIP or additional pages use search_korean_disclosures and its returned readback.
        Captures are cached within this thread; they are not automatically
        admitted to a shared knowledge base. A new round may need a new search.
        """
        feedback = public_web_request_feedback(dict(operation=operation, query=query,
            document_id=document_id, offset=offset, max_characters=max_characters,
            issuer=issuer, include_domains=include_domains,
            search_backend=search_backend, search_language=search_language,
            start_published_date=start_published_date, end_published_date=end_published_date))
        if feedback:
            raise ToolException(json.dumps(feedback, ensure_ascii=False))
        from .source_evidence_progress import (current_user_question, evidence_progress,
            need_is_question_clause, public_document_need, source_need_status)
        messages = runtime.state.get('messages', ()) if runtime is not None else ()
        if evidence_need is None and document_id:
            evidence_need = public_document_need(messages, document_id)
        # Coverage is optional metadata. An unbound label cannot grant access,
        # invalidate an otherwise valid lookup or mark a question as answered.
        evidence_need = ' '.join((evidence_need or '').split())
        # Direct tool clients supply their own label. In an Agent turn only the
        # actual current question can bind a label, including after a reread.
        unbound = bool(runtime is not None and evidence_need and
                       not need_is_question_clause(evidence_need, current_user_question(messages)))
        if unbound:
            evidence_need = None
        from .technical_requests import link_open_standard, technical_lookup, visible_receipt
        scoped = bool(market or variant)
        explicit = query.strip().lower().startswith("tech:")
        if scoped and (not explicit or operation != 'search' or document_id or issuer
                       or include_domains or search_backend != 'auto' or offset
                       or start_published_date or end_published_date or pdf_page is not None):
            raise ToolException("Use market and variant only for a new tech: search without web filters.")
        technical_result = None
        if document_id and document_id.startswith(PREFIX):
            bound = getattr(technical, 'opened', {}).get(document_id)
            at_statement = (operation=='read' and not query and pdf_page is None and bound
                            and offset in bound[0].get('statement_offsets', ()))
            technical_result = await technical.open_selected(
                document_id, offset, min(max_characters, 4200 if at_statement else 1600), pdf_page, query)
        elif (operation == 'search' and not document_id
              and (search_backend == 'auto' or _exact_repository_request(query, search_backend))
              and not issuer and not include_domains and (explicit or not search_language) and not offset
              and not start_published_date and not end_published_date and pdf_page is None):
            if explicit:
                technical_result = await technical_lookup(
                    technical, query, min(max_characters, 1200), market=market,
                    variant=variant, language=search_language, discover=technical_discovery, catalog=material_catalog)
            else:
                technical_result = await technical.search(query, max_characters)
        if technical_result is not None:
            if evidence_need:
                technical_result['evidence_need'] = evidence_need
                technical_result['evidence_progress'] = evidence_progress(messages,
                    [{'need':evidence_need, **source_need_status(technical_result)}])
            link_open_standard(technical, technical_result)
            return visible_receipt(technical_result), technical_result
        from .filing_scope import single_filing
        filing_only = single_filing(messages)
        if (not filing_only and financial_source_lookup is not None and operation == 'search' and not document_id
                and search_backend == 'auto' and not include_domains
                and start_published_date is None and end_published_date is None):
            historical_market = getattr(financial_source_lookup, 'historical_market', None)
            financial = await historical_market(query, reader, scope) if historical_market is not None else None
            if financial is None:
                financial = await financial_source_lookup(query, issuer)
            recover_edinet = getattr(financial_source_lookup, 'recover_edinet_scope', None)
            if financial is None and recover_edinet is not None:
                financial = await recover_edinet(query, evidence_need or current_user_question(messages))
            if financial is not None:
                result = {'web_search_performed':False,**financial,'operation':'search'}
                if evidence_need:
                    result['evidence_need'] = evidence_need
                    result['evidence_progress'] = evidence_progress(messages,
                        [{'need':evidence_need, **source_need_status(result)}])
                return json.dumps(result, ensure_ascii=False), result
        if (not filing_only and daily_market is not None and operation == 'search' and not document_id and search_backend == 'auto'
                and issuer is None and not include_domains
                and start_published_date is None and end_published_date is None):
            from .daily_market import daily_close_query
            if close := daily_close_query(query):
                symbol, day = close
                _, observation = await daily_market.coroutine(source_kind='provider_daily_close', symbol=symbol,
                                                               start_date=day, end_date=day)
                result = {**observation, 'operation': 'search', 'total_matches': len(observation['items']),
                          'requested_data_route': 'read_daily_market_observations',
                          'web_search_performed': False}
                if evidence_need:
                    result['evidence_need'] = evidence_need
                    result['evidence_progress'] = evidence_progress(messages,
                        [{'need':evidence_need, **source_need_status(result)}])
                return json.dumps(result, ensure_ascii=False), result
        if (research_as_of and operation == 'search' and not document_id and search_backend == 'auto'
                and issuer is None and not include_domains
                and start_published_date is None and end_published_date is None):
            from sec_agent.research_foundation.sec_concept_observations import sec_concept_query, read_sec_concept
            if concept := sec_concept_query(query):
                result = await read_sec_concept(concept, cutoff.date(), sec_user_agent)
                return json.dumps(result, ensure_ascii=False), result
        try:
            # Discovery candidates belong to this task, not a transient run.
            # Restore only host-saved tool artifacts; the model cannot register URLs.
            if runtime is not None and hasattr(reader, 'restore_navigation'):
                from sec_agent.research_foundation.external_sources import DiscoveryReceipt
                from sec_agent.research.reviewed_evidence_pack import canonical_digest
                for message in runtime.state.get('messages', []):
                    saved_artifact = getattr(message, 'artifact', None) or {}
                    if (getattr(message, 'name', None) != 'read_public_source'
                            or (getattr(message, 'status', None) != 'success'
                                and not saved_artifact.get('execution_stop'))):
                        continue
                    for raw in (getattr(message, 'artifact', None) or {}).get('web_navigation_receipts', []):
                        # These are immutable host-saved receipts. Each later
                        # observation may carry the same directory again; only
                        # validate/restore each identity once in this reader.
                        if raw.get('receipt_digest') in restored:
                            continue
                        receipt = DiscoveryReceipt.model_validate(raw)
                        if receipt.receipt_digest in restored:
                            continue
                        if (receipt.case_id != thread_id and
                                imported_navigation.get(receipt.receipt_digest) != receipt.case_id):
                            raise ValueError('public_source_restore_task_mismatch')
                        if receipt.data_snapshot_id != scope.data_snapshot_id or receipt.research_as_of[:10] != cutoff.date().isoformat():
                            continue
                        rebound = receipt.model_dump(mode='json', exclude={'receipt_digest'})
                        rebound.update(case_id=thread_id, execution_attempt_id=scope.execution_attempt_id,
                            run_scope_digest=scope.run_scope_digest, research_as_of=scope.research_as_of.astimezone(timezone.utc).isoformat(timespec='seconds'),
                            data_snapshot_id=scope.data_snapshot_id, method_sha256=scope.method_sha256)
                        lineage = {key: rebound[key] for key in ('case_id', 'execution_attempt_id', 'run_scope_digest',
                                   'research_as_of', 'data_snapshot_id', 'method_sha256')}
                        rebound['candidates'] = [{**candidate, **lineage} for candidate in rebound['candidates']]
                        reader.restore_navigation([{**rebound, 'receipt_digest': canonical_digest(rebound)}],
                            branch_id='conversation', run_scope=scope)
                        restored.add(receipt.receipt_digest)
            # SourceDocumentRequest owns the shared read-window bounds. Do not
            # impose an undisclosed, narrower limit in the conversation wrapper.
            previously_limited = quota and quota.limited
            date_filters = ({'end_published_date': scope.research_as_of.date()}
                            if operation == 'search' and not document_id else {})
            if issuer is not None:
                date_filters['issuer'] = issuer
            if include_domains:
                date_filters['include_domains'] = include_domains
            if search_backend != 'auto' or search_language:
                date_filters.update(search_backend=search_backend, search_language=search_language)
            if start_published_date is not None:
                date_filters['start_published_date'] = start_published_date
            if end_published_date is not None:
                date_filters['end_published_date'] = end_published_date
            result = await reader(request=SourceDocumentRequest(source_space="web",operation=operation,
                query=query,document_id=document_id,offset=offset,max_characters=max_characters,limit=5,
                pdf_page=pdf_page,
                **date_filters),
                branch_id="conversation",run_scope=scope)
            artifact = result.model_dump(mode="json")
            if unbound:
                artifact["question_binding"] = "Unlinked. Use these results normally. Do not repeat the lookup to add a label."
            visible = dict(artifact)
            if (operation == 'search' and not document_id and search_backend == 'auto'
                    and not include_domains and start_published_date is None and end_published_date is None
                    and (identify := getattr(financial_source_lookup, 'filing_identity', None))):
                structured_filing = await identify(query, issuer)
                if structured_filing:
                    visible['structured_filing'] = artifact['structured_filing'] = structured_filing
            # Keep complete directory receipts in the artifact; disclose a single
            # navigable directory view, not the same entries in every attempt.
            receipt = dict(visible.get('execution_receipt') or {})
            visible_attempts = []
            for attempt in receipt.get('attempts',[]):
                entry = dict(attempt)
                entry.pop('candidate_timings', None)
                if entry.get('issuer_navigation'):
                    entry['issuer_navigation'] = {k:v for k,v in entry['issuer_navigation'].items()
                                                 if k not in {'filing_documents','filing_indexes'}}
                visible_attempts.append(entry)
            receipt['attempts'] = visible_attempts
            visible['execution_receipt'] = receipt
            direct = bool(research_as_of and operation == 'search' and not document_id and is_url_query(query))
            attempts = (visible.get('execution_receipt') or {}).get('attempts', [])
            legislative = [nav for attempt in attempts for nav in attempt.get('legislation_navigation', [])]
            if legislative:
                visible['legislation_navigation'] = legislative
                visible['next_step'] = 'Official bill identities or version catalogs found; use the tool and arguments in each listed read entry to select a dated version and read its text. Empty WEB items does not mean no bills were found.'
            company_attempts = [a for a in attempts if a.get('issuer_navigation')]
            if company_attempts:
                # Take the latest site information (verified filings can supply new roots).
                nav = dict(company_attempts[-1]['issuer_navigation'])
                original_attempts = (artifact.get('execution_receipt') or {}).get('attempts',[])
                documents = {d['url']:d for a in original_attempts
                             for d in a.get('issuer_navigation',{}).get('filing_documents',[])}
                if documents:
                    nav['filing_documents'] = list(documents.values())[:24]
                    nav['filing_documents_available'] = len(documents)
                    nav['filing_documents_windowed'] = len(documents) > 24
                indexes = {d['url']:d for a in original_attempts
                           for d in a.get('issuer_navigation',{}).get('filing_indexes',[])}
                if indexes:
                    nav['filing_indexes'] = list(indexes.values())
                    nav['directory_readback'] = 'For any additional document, search the complete filing index URL, read it, then search the selected document URL. Directory entries are not read evidence.'
                visible['issuer_navigation'] = nav
                from urllib.parse import urlsplit
                from sec_agent.research_foundation.external_sources import _host_in_domains
                domains = [urlsplit(root).hostname.removeprefix('www.') for root in nav['websites']]
                for item in visible.get('items',[]):
                    host = urlsplit(item.get('source_url','')).hostname or ''
                    item['discovery_channel'] = ('SEC EDGAR' if host == 'www.sec.gov' else
                        'issuer website' if _host_in_domains(host,domains) else 'other publisher')
                visible['official_source_attempts'] = [
                    {'channel':a['provider_id'], 'failure':a.get('failure_code'),
                     'outcomes':a.get('date_filter_counts',{}),
                     'failed_originals':a['issuer_navigation'].get('filing_attempts',[])}
                    for a in company_attempts
                    if a['provider_id']=='sec_edgar_filings' or a['provider_id'].startswith('issuer_site_')]
            feedback = web_read_feedback(visible)
            unresolved = [row for attempt in attempts for row in attempt.get('unresolved_originals', [])]
            if unresolved:
                visible['unresolved_originals'] = _navigation_once({row['url']:row for row in unresolved}.values())
                feedback.append({'kind':'unresolved_original_navigation',
                    'meaning':'这些网址尚未取得符合截止日的正文，不能引用。可用出版者检索入口寻找有日期的公告、归档或同版原件；路径文字和网址日期不是已核实事实。晚于截止日的候选不在此列表。'})
            if operation == 'search' and not document_id:
                from sec_agent.research_foundation.government_sources import official_search_entries
                entries = official_search_entries(query)
                if entries:
                    visible['official_source_navigation'] = entries
            if legislative:
                feedback = [f for f in feedback if f['kind'] != 'candidates_not_admitted']
            rejected = sum(a.get('candidate_filter_counts',{}).get('outside_requested_domains',0) for a in attempts)
            if rejected:
                feedback.append({'kind':'provider_ignored_domain_constraint','count':rejected,
                    'meaning':'搜索通道返回了指定域名之外的网页，已排除；这些不算有效命中，也不能据此判断指定网站没有资料。可换搜索通道或使用已知官方入口。'})
            if quota and quota.limited and not direct:
                route = 'deepseek_search_then_ddgs' if paid_search and research_as_of else 'ddgs'
                visible['web_search_route'] = {'active_provider':route,'scope':'task','reason':'confirmed_exa_rate_limit'}
                if not previously_limited:
                    feedback = [hint for hint in feedback if hint['kind'] != 'search_rate_limited']
                    feedback.insert(0, {'kind':'search_route_changed','meaning':
                        f'Exa 已返回限流，本任务已切换至 {route}。后续搜索及恢复本任务时将跳过 Exa；继续使用 read_public_source 即可。'})
            if feedback:
                visible['read_feedback'] = feedback
            recovery = public_source_recovery(visible, dict(operation=operation, query=query, document_id=document_id,
                search_backend=search_backend, search_language=search_language, start_published_date=start_published_date,
                end_published_date=end_published_date))
            if recovery:
                if evidence_need and (call := recovery.get('next_call')) and call['tool'] == 'read_public_source':
                    call['arguments']['evidence_need'] = evidence_need
                visible['public_source_recovery'] = artifact['public_source_recovery'] = recovery
            if evidence_need:
                state = source_need_status(visible)
                artifact['evidence_need'] = evidence_need
                visible['evidence_progress'] = artifact['evidence_progress'] = evidence_progress(messages,
                    [{'need':evidence_need,**state}])
            if operation == 'search':
                visible['search_coverage'] = {'space': 'public_web', 'research_as_of': cutoff.isoformat().replace('+00:00', 'Z'),
                    'query': query, 'document_id': document_id,
                    'query_kind': ('captured_document_search' if document_id else
                                   'direct_public_url' if direct else 'provider_ranked_search'),
                    'issuer_non_disclosure_established': False,
                    'meaning': ('Dated discovery omits undated or post-cutoff results before display. '
                                'accepted_hits counts search candidates before date checks; date_filter_counts shows what passed and why others were omitted. '
                                if scope.data_snapshot_id == 'dated-public-sources-v2' else '') +
                               'Provider results/captured text only, not exhaustive public disclosure coverage.'}
            if hasattr(reader, 'export_navigation'):
                artifact['web_navigation_receipts'] = reader.export_navigation()
            visible = compact_search_navigation(visible)
            faults = search_execution_faults(artifact)
            if faults:
                visible['execution_stop'] = artifact['execution_stop'] = {
                    'codes': faults, 'reason': 'Search dispatch or usage is unresolved; host recovery is required. '
                    'Successful candidates remain recorded. Do not infer source absence from this failure.'}
                if runtime is not None and getattr(runtime, 'tool_call_id', None):
                    from langchain_core.messages import ToolMessage
                    # BaseTool validates content_and_artifact before formatting
                    # ToolOutputMixin. Preserve the error ToolMessage in the
                    # declared tuple, rather than returning a rejected Command.
                    return (ToolMessage(name='read_public_source',
                        tool_call_id=runtime.tool_call_id, status='error',
                        content=json.dumps(visible, ensure_ascii=False), artifact=artifact), artifact)
                raise ToolException(json.dumps(visible, ensure_ascii=False))
            return json.dumps(visible,ensure_ascii=False,separators=(',', ':')), artifact
        except httpx.TransportError as exc:
            # Keep failure local to this public read. Never expose transport
            # strings (URLs, headers), invent a source or reissue the request.
            from .response_stream import classify
            raise ToolException(json.dumps(dict(
                feedback_kind="public_source_transport", code=classify(exc),
                exception_type=type(exc).__name__, citable=False,
                next_step="This public lookup failed in transport. No evidence was returned by this call. "
                          "Use other admitted originals or report the gap and finish. "
                          "Do not infer non-disclosure or repeat the same failed request."
            ))) from None
        except (ValueError, ExternalSourceError) as exc:
            if str(exc) == 'web_document_not_discovered_in_this_scope_search_first':
                # A model-selected locator is not an execution/authority failure.
                # Point back to observed directories; never guess a replacement ID
                # or admit a URL that has not passed dated discovery.
                options = []
                messages = runtime.state.get('messages', []) if runtime is not None else []
                for message in reversed(messages):
                    artifact = getattr(message, 'artifact', None) or {}
                    if (getattr(message, 'name', None) == 'read_public_source'
                            and getattr(message, 'status', None) == 'success'
                            and artifact.get('operation') == 'search'
                            and getattr(message, 'tool_call_id', None)):
                        options.append({'tool': 'read_saved_result', 'arguments': {
                            'tool_call_id': message.tool_call_id}})
                        if len(options) == 3:
                            break
                raise ToolException(json.dumps({
                    'feedback_kind': 'public_source_selection', 'code': str(exc),
                    'submitted_document_id': document_id, 'request_dispatched': False,
                    'request_modified': False, 'read_options': options,
                    'next_step': 'This document ID is not in the current authorized discovery directory. '
                        'Reopen an observed search receipt and select its exact document_id. '
                        'Alternatively search using your public query or a known public HTTPS URL; '
                        'a failed locator does not establish source absence.',
                }, ensure_ascii=False)) from exc
            raise ToolException("公开来源读取未完成，不代表信息未披露：" + str(exc)) from exc
    read_public_source.handle_tool_error = True
    return GrantedTool(read_public_source,"read","公开网页搜索与原文读取；仅本对话缓存")


def technical_source_tool(**options):
    """Dedicated technical research profile. Use in place of the broad web grant."""
    from .technical_requests import TechnicalSelection, TECHNICAL_DESCRIPTION
    from .technical_sources import PREFIX, unavailable

    grant = public_web_tool(**options)
    underlying = grant.tool.coroutine

    async def select(identity="", market="", variant="", search_language="",
                     document_id="", within="", offset=0):
        if document_id:
            if not document_id.startswith(PREFIX) or identity or market or variant:
                response = unavailable("invalid_document_id_or_mixed_scope", [])
                return json.dumps(response), response
            return await underlying(operation="search" if within else "read", query=within,
                                    document_id=document_id, offset=offset, max_characters=850)
        if within or offset:
            response = unavailable("select_document_before_read", [])
            return json.dumps(response), response
        identity = re.sub(r"^tech:\s*", "", identity.strip(), flags=re.I)
        return await underlying(operation="search", query="tech: " + identity,
                                market=market or None, variant=variant or None,
                                search_language=search_language or None, max_characters=850)

    grant.tool.description = TECHNICAL_DESCRIPTION
    grant.tool.args_schema = TechnicalSelection
    grant.tool.coroutine = select
    return grant
