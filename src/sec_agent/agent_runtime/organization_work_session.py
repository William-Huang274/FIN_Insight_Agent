"""Admitted organization host for the shared continuous parent.

No dispatch or admission is performed here. The caller has validated a durable
command and keeps the existing organization data factory alive for this run.
"""
from contextlib import asynccontextmanager
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import date
import json
import re
from types import SimpleNamespace
from typing import Annotated

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool, ToolException
from langgraph.prebuilt import ToolRuntime
from langchain_core.runnables import RunnableConfig
from langgraph.graph import StateGraph, START, END
from pydantic import Field

from retrieval.filing_document_identity import original_filing_key
from sec_agent.research_foundation.organization_execution_access import OrganizationSourceSelectionError
from sec_agent.research_foundation.organization_source_request import (
    FIND_SOURCE_DOCUMENTS, READ_SOURCE_PASSAGES, SEARCH_SOURCE_CONTENT,
    OrganizationCatalogRequest, OrganizationCatalogTarget, OrganizationPassageReadback, OrganizationSourceBatchRead,
)

from .conversation_agent import GrantedTool
from .on_demand_research import OnDemandResearchState


FILING_SEARCH = 'search_filing_disclosure'
SOURCE_TOOL_NAMES = {'read_source_document', FILING_SEARCH}
_REPORT = re.compile(r'年报|季报|年度报告|季度报告|财报|管理层讨论|\b(?:annual report|quarterly report|10-[KQ]|20-F|MD&A)\b', re.I)
_DIRECT = re.compile(r'多少|分别|归因|驱动|原因|同比|\b(?:what|why|how much|how many|driven by|reported)\b', re.I)
_ANALYSIS = re.compile(r'预测|估值|推演|投资建议|假设|敏感性|建模|证伪|尽调|\b(?:forecast|valuation|scenario|sensitivity|thesis)\b', re.I)
_RATE = re.compile(r'(?<![\d.])\d+(?:\.\d+)?\s*[%％]')
_COST = re.compile(r'成本|费用|\bcosts?\b|\bexpenses?\b', re.I)
_ATTRIBUTION_ORDER = re.compile(r'为主[、，,；\s].{0,28}为辅|次要(?:贡献|驱动|因素)|首要贡献|最大贡献|贡献.{0,14}(?:更大|居首)|'
                               r'\b(?:secondary contributor|larger contribution|largest contributor)\b', re.I)
_EXPLICIT_ORDER = re.compile(r'次要贡献|最大贡献|贡献居首|\b(?:secondary contributor|largest contributor|'
                             r'largest contribution|accounted for most of|more than half of)\b', re.I)
_AMOUNT_RATE = re.compile(r'毛利率(?:的)?金额|\bgross margin (?:percentage|rate)\s+(?:dollars|amount)\b', re.I)
_POINT = re.compile(r'百分点|percentage points?', re.I)
_USAGE_COST = re.compile(r'(?:使用|用量|推理|服务)(?:的)?成本|\b(?:cost of (?:using|serving)|inference costs?|usage costs?)\b', re.I)


def focused_filing_question(question):
    return (isinstance(question, str) and 0 < len(question) <= 700
            and _REPORT.search(question) is not None and _DIRECT.search(question) is not None
            and _ANALYSIS.search(question) is None)


def latest_filing_sources(messages):
    """Only current-turn, citable original passages; never search previews."""
    scope, seen = None, False
    sources = {}
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if not isinstance(message, ToolMessage) or message.name not in SOURCE_TOOL_NAMES:
            continue
        seen = True
        if message.status != 'success' or not isinstance(message.artifact, dict):
            continue
        body = message.artifact
        binding = body.get('organization_report_scope') or {}
        if binding.get('status') == 'verified' and binding.get('basis') == 'admitted_task_question':
            if scope is None:
                scope = binding
        for row in body.get('items', ()):
            if (row.get('result_state') == 'source_bound_passage' and row.get('writer_citable') is True
                    and not row.get('truncated') and row.get('passage_id') and row.get('passage')):
                sources.setdefault(row['passage_id'], row)
    if scope is None:
        return seen, (), {}
    filings = tuple(row['original_filing_key'] for row in scope['filings'])
    sources = {key: row for key, row in sources.items()
               if original_filing_key((row.get('original_source') or {}).get('source_url')) in filings}
    return seen, filings, sources


def filing_source_url(item):
    return original_filing_key((item.get('original_source') or {}).get('source_url'))


def filing_completion_request(request, question):
    if not focused_filing_question(question):
        return request, None
    seen, filings, sources = latest_filing_sources(request.state.get('messages', ()))
    if not seen:
        available = [tool for tool in request.tools if tool.name == FILING_SEARCH]
        if available:
            return _with_instructions(request,
                'Search the admitted filing question once. Use one English query including every requested metric or line item. '
                'The tool binds the report versions and opens the originals. Do not draft an answer before seeing evidence.',
                tools=available, tool_choice='auto'), None
    if not filings or set(filings) != {filing_source_url(row) for row in sources.values()}:
        return request, None

    # A verified report locator by itself does not prove the passage contains
    # the requested fact. An explicit question-gap tool remains available once.
    gap_used = sum(isinstance(m, ToolMessage) and m.name == FILING_SEARCH
                   for m in current_filing_turn(request.state.get('messages', ()))) >= 2
    tools = [t for t in request.tools if t.name == FILING_SEARCH] if not gap_used else []
    draft = _with_instructions(request,
        'Deliver the requested filing answer now. A fixed original has been opened for each report. '
        'Only use the search tool if a specific unanswered clause in the exact user question requires a fact '
        'absent from the opened passages. Use requested_gap to quote that clause verbatim. A useful extra detail '
        'is never a gap. Otherwise output a single JSON object with key answers. Each answer has exactly '
        'passage_id (copy the full ID), quote (one exact contiguous original statement, or two consecutive '
        'sentences if needed), and answer (a short translation or statement confined to that quote and the '
        'asked subject). Output one item per requested business line or period, in question order. '
        'Give at most four items. Do not include additional sections, rankings of parallel drivers, '
        'comparative financial contributions, inferred costs or optional numbers. Separate gross margin '
        'percentage from gross margin dollars. Preserve the issuer’s term and the original numeric units. '
        'If there is a remaining genuine gap, add optional missing containing only the unanswered '
        'verbatim question clause. The host will attach exact filing citations.', tools=tools, tool_choice=None)
    return draft, (filings, sources)


def current_filing_turn(messages):
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        yield message


def _with_instructions(request, instruction, **updates):
    content = request.system_message.content if request.system_message else ''
    blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else list(content)
    return request.override(system_message=SystemMessage(content=[*blocks, {'type': 'text', 'text': instruction}]),
                            **updates)


def gap_already_answered(query, sources):
    # Reject repeated evidence phrases and repeated requests before navigation.
    query = ' '.join(re.findall(r'[\w%]+', query.lower()))
    return len(query) >= 12 and any(query in ' '.join(re.findall(r'[\w%]+', v['passage'].lower()))
                                    for v in sources.values())


def _grounded_translation(answer, quote):
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 260 or '\n' in answer:
        return False
    def rates(value):
        return {x.replace(' ', '').replace('％', '%') for x in _RATE.findall(value)}

    return (rates(answer) <= rates(quote) and not _AMOUNT_RATE.search(answer)
            and (not _COST.search(answer) or _COST.search(quote))
            and (not _USAGE_COST.search(answer) or _USAGE_COST.search(quote))
            and (not _ATTRIBUTION_ORDER.search(answer) or _EXPLICIT_ORDER.search(quote))
            and (not _POINT.search(answer) or _POINT.search(quote)))


def verified_filing_answer(response, context, question):
    """Render a short claim list with exact quotes and canonical citations."""
    final = response.result[-1]
    if final.tool_calls or final.invalid_tool_calls:
        return response
    filings, sources = context
    try:
        payload = json.loads(re.sub(r'^\s*```(?:json)?\s*|\s*```\s*$', '', final.text.strip(), flags=re.I))
    except ValueError:
        payload = {}
    rows, covered, used_quotes = [], set(), set()
    chinese = re.search(r'[\u4e00-\u9fff]', question) is not None
    answers = payload.get('answers', ()) if isinstance(payload, dict) else ()
    for item in answers[:4] if isinstance(answers, list) else ():
        if not isinstance(item, dict) or not isinstance(item.get('passage_id'), str):
            continue
        source = sources.get(item['passage_id'])
        quote = item.get('quote')
        if (source is None or not isinstance(quote, str) or not 20 <= len(quote.strip()) <= 1100):
            continue
        quote = ' '.join(quote.split())
        if quote in used_quotes or quote not in ' '.join(source['passage'].split()):
            continue
        filing = filing_source_url(source)
        supported = item.get('answer')
        header = supported.strip() + '\n\n' if _grounded_translation(supported, quote) else ''
        source_label = '申报原文' if chinese else 'Original filing'
        rows.append(f"{header}> {quote}\n\n[{source_label}]({filing}) · `{item['passage_id']}`")
        covered.add(filing)
        used_quotes.add(quote)
    missing = payload.get('missing') if isinstance(payload, dict) else None
    if isinstance(missing, str) and missing.strip() and missing.strip() in question:
        rows.append(('原文尚未核实：' if chinese else 'Unverified in the original: ') + missing.strip())
    for filing in filings:
        if filing not in covered:
            rows.append(f'仍需核对这份[申报原文]({filing})对应的回答。' if chinese
                        else f'The answer from this [original filing]({filing}) still needs verification.')
    text = '\n\n'.join(rows)
    return replace(response, result=[*response.result[:-1], final.model_copy(update={'content': text})])


class OrganizationAnswerTurn(AgentMiddleware):
    """Reserve the last existing model turn for delivery rather than another tool round."""

    def __init__(self, model_calls, question=''):
        super().__init__()
        self.model_calls = model_calls
        self.question = question

    def delivery_request(self, request):
        used = request.state.get('parent_calls', 0) + request.state.get('run_model_call_count', 0)
        if used < self.model_calls - 1:
            return request
        message = request.system_message
        content = message.content if message else ''
        blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else list(content)
        blocks.append({'type': 'text', 'text': 'This is the final authorized model turn. Answer the current '
            'question from the original evidence already read. Give supported parts with their citations and '
            'identify any specific missing evidence. Further tool calls are unavailable.'})
        return request.override(system_message=SystemMessage(content=blocks), tools=[], tool_choice=None)

    def wrap_model_call(self, request, handler):
        final_request = self.delivery_request(request)
        prepared, evidence = filing_completion_request(final_request, self.question)
        result = handler(prepared)
        return verified_filing_answer(result, evidence, self.question) if evidence else result

    async def awrap_model_call(self, request, handler):
        final_request = self.delivery_request(request)
        prepared, evidence = filing_completion_request(final_request, self.question)
        result = await handler(prepared)
        return verified_filing_answer(result, evidence, self.question) if evidence else result

    def public_prose(self, request, raw):
        _, context = filing_completion_request(request, self.question)
        if context and (raw.tool_calls or raw.invalid_tool_calls):
            return ''
        if context:
            return verified_filing_answer(ModelResponse(result=[raw]), context, self.question).result[-1].text
        return raw.text


def _ranked_originals(navigation, check, request, body, messages):
    """Open one ranked original per verified filing through the normal read path."""
    from sec_agent.research_foundation.organization_execution_access import OrganizationSourceSelectionError
    from sec_agent.research_foundation.organization_source_request import OrganizationSourceRequest
    from sec_agent.research_foundation.preparation_observability import preparation_span

    scope = body.get('organization_report_scope') or {}
    if (request.operation != 'search' or request.offset or scope.get('status') != 'verified'
            or scope.get('basis') != 'admitted_task_question'):
        return body, body
    filings = {filing['original_filing_key'] for filing in scope['filings']}
    if not 1 <= len(filings) <= 3:
        return body, body

    already_read = set()
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage) and message.name in SOURCE_TOOL_NAMES and message.status == 'success':
            artifact = message.artifact
            if isinstance(artifact, dict):
                already_read.update(item['node_id'] for item in artifact.get('items', ())
                                    if item.get('result_state') == 'source_bound_passage'
                                    and item.get('node_id') and not item.get('truncated'))

    locators = []
    for position, candidate in enumerate(body['items'], 1):
        original = candidate.get('original_source') or {}
        key = original_filing_key(original.get('source_url'))
        if key not in filings or candidate.get('result_state') != 'retrieval_candidate':
            continue
        filings.remove(key)
        if candidate['node_id'] not in already_read:
            locators.append((position, candidate, original, key,
                             OrganizationSourceRequest.model_validate(candidate['readback'])))
        if not filings:
            break
    if not locators:
        return body, body
    if len(locators) == 1:
        position, _, _, _, readback = locators[0]
        try:
            with preparation_span('answer_ranked_original_read') as timing:
                timing['rank'] = position
                _, result = read_authorized_source(navigation, check, readback)
        except OrganizationSourceSelectionError:
            return body, body
        results = (result,)
    else:
        with preparation_span('answer_ranked_original_batch') as timing:
            timing['reads'] = len(locators)
            check()
            results = navigation.read_ranked_originals([row[-1] for row in locators])
            check()
            results = tuple(result.model_dump(mode='json') if result is not None else None for result in results)
    original_items, opened = [], []
    for (position, candidate, original, key, _), result in zip(locators, results, strict=True):
        # A stale locator can still be diagnosed using the ordinary search result.
        if result is None:
            continue
        if (result.get('operation') != 'read' or
                result.get('source_snapshot_sha256') != body.get('source_snapshot_sha256')):
            continue
        for item in result['items']:
            if (item.get('result_state') == 'source_bound_passage' and item.get('writer_citable') is True
                    and item.get('numeric_fact_authority') is False
                    and not item.get('truncated') and item.get('node_id') == candidate['node_id']
                    and item.get('original_source') == original
                    and (item.get('source_locator') or {}).get('document_id') == candidate['document_id']
                    and (item.get('organization_source') or {}).get('manifest_digest')
                        == (candidate.get('organization_source') or {}).get('manifest_digest')):
                original_items.append(item)
                opened.append({'rank': position, 'node_id': candidate['node_id'], 'filing': key})
                break
    if not opened:
        return body, body

    # Keep all candidates and original reads in the saved tool artifact. The
    # model gets the same ranks and locators without repetitive rank diagnostics.
    receipt = {**body, 'items': [*body['items'], *original_items], 'ranked_original_reads': opened}
    candidate_keys = ('result_state', 'candidate_id', 'document_id', 'node_id',
                      'title', 'fiscal_period', 'preview', 'readback')
    previews = [{key: item[key] for key in candidate_keys if key in item} for item in body['items']]
    notice = ('Ranked originals below are exact readbacks. If they support every requested item, answer now '
              'using those citations. Search or read again only for a specific missing requested item. '
              'Candidate previews alone are not citable.')
    view = {**receipt, 'notice': notice, 'items': [*previews, *original_items]}
    return receipt, view


def organization_source_tool(navigation, check, *, public_web=False, task_question=None, answer_task=False):
    """Only model selection errors become ordinary paired tool feedback."""
    from sec_agent.research_foundation.organization_source_request import OrganizationSourceToolInput
    from sec_agent.research_foundation.organization_execution_access import OrganizationSourceSelectionError
    from sec_agent.research_foundation.preparation_observability import preparation_span

    @tool(response_format='content_and_artifact')
    def read_source_document(request: OrganizationSourceToolInput, runtime: ToolRuntime):
        """Search and read fixed organization originals within the admitted research scope.

        Search inside a known document with its exact returned document_id and the new query.
        When discovering files, use verified issuer, report end and form as filters.
        Use read_batch with two or three returned readback objects to read several originals together.
        Copy next_readback for continuation. Cite original passages, not search previews.
        """
        try:
            with preparation_span('source_tool_' + request.operation) as timing:
                _, body = read_authorized_source(navigation, check, request, task_question=task_question)
                timing['results'] = len(body.get('items', ()))
            from .source_search_scope import search_scope
            body = search_scope(body, request, public_web=public_web)
            view = body
            if answer_task:
                body, view = _ranked_originals(navigation, check, request, body, runtime.state.get('messages', ()))
            return json.dumps(view, ensure_ascii=False), body
        except OrganizationSourceSelectionError as exc:
            raise ToolException(str(exc)) from exc

    read_source_document.handle_tool_error = True
    return read_source_document


def read_authorized_source(navigation, check, request, *, task_question=None):
    """Shared business boundary, callable without starting an old agent loop."""
    from sec_agent.research_foundation.organization_execution_access import OrganizationSourceSelectionError
    check()
    try:
        result = navigation.navigate(request, task_question=task_question) if task_question else navigation.navigate(request)
    except OrganizationSourceSelectionError:
        check()
        raise
    body = result.model_dump(mode='json') if hasattr(result, 'model_dump') else result
    check()
    return json.dumps(body, ensure_ascii=False), body


Company = Annotated[str | None, Field(max_length=300, description='Company name, ticker or SEC CIK.')]
Form = Annotated[str | None, Field(max_length=40, description='Exact filing type, such as 10-K or 10-Q/A.')]
Offset = Annotated[int, Field(ge=0, description='Use next_arguments only when more results are needed.')]


def _source_filter(company, report_end, form):
    conditions = {}
    if company:
        value = company.strip()
        if cik := re.fullmatch(r'(?i)(?:CIK\s*[:#-]?\s*)?([0-9]{1,10})', value):
            conditions['issuer_id'] = cik[1]
        elif value.startswith('COMPANY::'):
            conditions['issuer_id'] = value
        elif value:
            conditions['company_name'] = value
    if report_end is not None:
        conditions['period_end'] = report_end
    if form:
        conditions['form'] = form
    return conditions or None


def _selection_feedback(message):
    return ToolException(json.dumps({
        'code': 'organization_source_location_selection_required',
        'message': message,
        'read_options': [{'tool': 'browse_context', 'arguments': {'region': 'sources'}}],
    }, ensure_ascii=False))


def _read_location(location, messages, snapshot):
    receipt, _, position = location.rpartition(':')
    rank, dot, neighbor = position.partition('.')
    if receipt and all(0 < len(n) <= 3 and n.isascii() and n.isdigit() and int(n) > 0
                       for n in ([rank, neighbor] if dot else [rank])):
        matches = [m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == receipt]
        if len(matches) == 1:
            saved = matches[0]
            if (saved.status == 'success' and saved.name in {SEARCH_SOURCE_CONTENT, READ_SOURCE_PASSAGES}
                    and isinstance(saved.artifact, dict) and saved.artifact.get('source_snapshot_sha256') == snapshot
                    and isinstance(saved.artifact.get('items'), list)):
                items = saved.artifact['items']
                if int(rank) <= len(items):
                    item = items[int(rank) - 1]
                    if dot:
                        neighbors = item.get('context_readbacks', ())
                        readback = neighbors[int(neighbor) - 1]['readback'] if int(neighbor) <= len(neighbors) else None
                    elif saved.name == SEARCH_SOURCE_CONTENT or item.get('read_status') == 'window_required':
                        readback = item.get('readback')
                    else:
                        readback = item.get('next_readback')
                    if readback is not None:
                        return OrganizationPassageReadback.model_validate(readback)
    raise _selection_feedback(
        'Use a location returned by a successful search or original read in this execution. '
        'Recover the intended source by title, period or search terms in browse_context. '
        'No other file or previous latest search was selected.')


def organization_source_actions(navigation, check, *, public_web=False, task_question=None):
    """Compact organization source actions over the same authorized reader."""
    from sec_agent.research_foundation.organization_source_request import OrganizationSourceRequest
    from .source_search_scope import search_scope
    from .source_evidence_progress import (current_user_question, evidence_progress,
        need_is_question_clause, source_need_status)

    def run(request):
        try:
            _, body = read_authorized_source(navigation, check, request, task_question=task_question)
        except OrganizationSourceSelectionError as exc:
            raise _selection_feedback(str(exc)) from exc
        followup = (FIND_SOURCE_DOCUMENTS, SEARCH_SOURCE_CONTENT)
        if request.operation == 'search' and any(item.get('readback') for item in body['items']):
            followup = (READ_SOURCE_PASSAGES, *followup)
        body = search_scope(body, request, public_web=public_web, followup_tools=followup)
        if request.operation == 'search' and request.offset == 0 and not body['items']:
            scope = body['search_coverage']
            receipt = body.get('organization_filter_receipt') or {}
            scope['next_action'] = ('verify_catalog_scope' if receipt.get('matched_sources') == 0 or not request.document_id
                                    else 'refine_query_in_file')
        return body

    def present(body, *, receipt_id=None, next_arguments=None):
        view = dict(body)
        if body['operation'] == 'catalog':
            view.pop('organization_filter_receipt', None)
            view['notice'] = 'Catalog labels locate originals. Keep available files and check gaps per target.'
            if coverage := view.get('company_coverage'):
                coverage = {**coverage, 'targets': [dict(target) for target in coverage.get('targets', ())]}
                for target in coverage['targets']:
                    status = target['status']
                    if status == 'available':
                        action = 'search_returned_files'
                    elif (not status.startswith('no_verified_') or target.get('unverified_candidate_records')):
                        action = 'check_catalog_metadata'
                    elif public_web:
                        action = 'verify_target_then_check_official_source_for_this_target'
                    else:
                        action = 'report_catalog_gap_if_target_is_correct'
                    target['next_action'] = action
                if not coverage['targets']:
                    coverage.pop('targets')
                view['company_coverage'] = coverage
        # Preserve the exact source and citation fields in the checkpoint artifact.
        view['items'] = []
        for rank, item in enumerate(body['items'], 1):
            projected = {k: v for k, v in item.items() if k not in {'readback', 'next_readback', 'context_readbacks'}}
            if body['operation'] == 'catalog':
                projected = {k: v for k, v in projected.items() if k in {'title','document_id','result_state','targets'}}
                metadata = item.get('organization_metadata') or {}
                projected['filing'] = {k: v for k, v in metadata.items() if v is not None and k in {
                    'registrant_cik','period_end','form','sec_accession','sec_document_role','company_name'}}
            if receipt_id:
                location = f'{receipt_id}:{rank}'
                if ((body['operation'] == 'search' and item.get('readback'))
                        or item.get('next_readback') or item.get('read_status') == 'window_required'):
                    projected['read_location'] = location
                if item.get('context_readbacks'):
                    projected['context_locations'] = [
                        {**{k: v for k, v in neighbor.items() if k != 'readback'}, 'read_location': f'{location}.{index}'}
                        for index, neighbor in enumerate(item['context_readbacks'], 1)]
            view['items'].append(projected)
        if next_arguments is not None and body.get('next_offset') is not None:
            view['next_arguments'] = {**next_arguments, 'offset': body['next_offset']}
        return json.dumps(view, ensure_ascii=False), body

    @tool(FIND_SOURCE_DOCUMENTS, response_format='content_and_artifact')
    def find_source_documents(company: Company = None, report_end: date | None = None,
                              form: Form = None, offset: Offset = 0,
                              targets: Annotated[list[OrganizationCatalogTarget] | None, Field(max_length=3)] = None):
        """Use when the exact filing is unknown. Company alone shows observed report ends by form.
        For several exact filings of one company, use targets instead of top-level report_end/form.
        Keep available files and follow each missing target separately. Dates are report closing days.
        """
        if targets and (not company or report_end is not None or form):
            raise _selection_feedback('Use targets with one company and omit top-level report_end and form.')
        body = run(OrganizationCatalogRequest(offset=offset, targets=tuple(targets or ()),
            organization_filter=_source_filter(company, report_end, form)))
        return present(body, next_arguments={'company': company, 'report_end': report_end.isoformat() if report_end else None,
            'form': form, **({'targets':[target.model_dump(mode='json') for target in targets]} if targets else {})})

    @tool(SEARCH_SOURCE_CONTENT, response_format='content_and_artifact')
    def search_source_content(query: Annotated[str, Field(min_length=1, max_length=600)], runtime: ToolRuntime,
                              document_id: Annotated[str | None, Field(pattern=r'^[A-Za-z0-9_:.-]{1,200}$')] = None,
                              company: Company = None, report_end: date | None = None,
                              form: Form = None, english_terms: Annotated[str | None, Field(max_length=600)] = None,
                              offset: Offset = 0, evidence_need: Annotated[str | None, Field(max_length=160)] = None):
        """Search authorized organization files for passages. Keep the question in query.
        Reuse the exact document_id to stay in a selected filing. Otherwise use known company, report end (YYYY-MM-DD)
        and/or form. When a selected filing has no hit, refine the query inside it. Optional English terms supplement
        a scoped search. Each hit gives a read_location for read_source_passages. Use the location attached to the intended version, even after unrelated searches.
        For multipart questions, evidence_need is the exact unanswered clause from the user's question.
        """
        messages = runtime.state.get('messages', ())
        question = current_user_question(messages, task_question)
        if not (document_id or company or report_end or form):
            document_id = prior_filing_reference(question, messages, navigation.execution_scope['manifest_digest'].removeprefix('sha256:'))
        if evidence_need:
            evidence_need = ' '.join(evidence_need.split())
            if not need_is_question_clause(evidence_need, question):
                raise _selection_feedback('Copy the clause this search supports from the current user question.')
        if not (document_id or report_end) and relative_fiscal_period(question or query):
            check()
            return present({'operation':'search','items':[], 'total_matches':0,'next_offset':None,
                'scope_resolution':{'status':'fiscal_anchor_required',
                    'next_action':'Resolve the reference filing from earlier evidence or the authorized catalog. '
                        'Reuse its document_id for guidance in that filing, or specify the verified report end. '
                        'If several periods still fit, ask which one the user means.'}})
        body = run(OrganizationSourceRequest(operation='search', query=query, document_id=document_id,
            organization_filter=_source_filter(company, report_end, form),
            organization_lexical_query=english_terms, offset=offset))
        if evidence_need:
            body['evidence_need'] = evidence_need
            body['evidence_progress'] = evidence_progress(messages,
                [{'need':evidence_need,**source_need_status(body)}])
        return present(body, receipt_id=runtime.tool_call_id,
                       next_arguments={'query': query, 'document_id': document_id, 'company': company,
                                       'report_end': report_end.isoformat() if report_end else None,
                                       'form': form, 'english_terms': english_terms,
                                       **({'evidence_need':evidence_need} if evidence_need else {})})

    @tool(READ_SOURCE_PASSAGES, response_format='content_and_artifact')
    def read_source_passages(locations: Annotated[list[Annotated[str, Field(min_length=3, max_length=180)]],
                                                 Field(min_length=1, max_length=3)],
                             runtime: ToolRuntime):
        """Open one to three exact read_location values returned by search_source_content or a previous read.
        A location stays bound to the original search result and filing version. After a long gap, use
        browse_context(region='sources') then read_saved_result to recover the old location. Keep each passage's citation.
        """
        check()
        snapshot = navigation.execution_scope['manifest_digest'].removeprefix('sha256:')
        messages = runtime.state.get('messages', ())
        locators = tuple(_read_location(loc, messages, snapshot) for loc in locations)
        request = (locators[0].as_request() if len(locators) == 1
                   else OrganizationSourceBatchRead(operation='read_batch', readbacks=locators))
        body = run(request)
        saved = {}
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                break
            if isinstance(message, ToolMessage) and message.name == SEARCH_SOURCE_CONTENT:
                artifact = message.artifact
                if isinstance(artifact, dict) and artifact.get('evidence_need'):
                    saved[message.tool_call_id] = artifact['evidence_need']
        rows = []
        for location, locator in zip(locations, locators, strict=True):
            if need := saved.get(location.rpartition(':')[0]):
                matched = [item for item in body['items'] if item.get('document_id') == locator.document_id
                           and item.get('node_id') == locator.node_id]
                rows.append({'need':need,**source_need_status({},original_items=matched)})
        if rows:
            body['evidence_progress'] = evidence_progress(messages, rows)
        return present(body, receipt_id=runtime.tool_call_id)

    actions = find_source_documents, search_source_content, read_source_passages
    for action in actions:
        action.handle_tool_error = True
    return actions


def relative_fiscal_period(question):
    return bool(re.search(r'(?:上|下|本|当|這|这)(?:一|个|個)?(?:财季|財季|季度)|'
                          r'\b(?:next|previous|last|this|current)\s+(?:fiscal\s+)?quarter\b',
                          question, re.I))


def prior_filing_reference(question, messages, snapshot):
    # An explicit reference to the same filing can reuse one uniquely opened
    # original from the preceding turn. Search candidates cannot set this anchor.
    if not question or not re.match(r'^\s*(?:请)?(?:这份|該份|该份|同一份)(?:申报|报告|年报|季报)[中里，,：:]|'
                                   r'^\s*(?:in|from) (?:that|the same) (?:filing|report)\b', question, re.I):
        return None
    previous_turn, documents = False, set()
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            if previous_turn:
                break
            previous_turn = True
        if previous_turn and isinstance(message, ToolMessage) and message.status == 'success' and isinstance(message.artifact, dict):
            if message.artifact.get('source_snapshot_sha256') != snapshot:
                continue
            documents.update(item['document_id'] for item in message.artifact.get('items', ())
                             if item.get('result_state') == 'source_bound_passage'
                             and item.get('writer_citable') and item.get('document_id'))
    return next(iter(documents)) if len(documents) == 1 else None


def filing_source_tool(source_tool, question):
    """A focused search uses the admitted scope instead of duplicating its filters."""
    from typing import Annotated
    from pydantic import Field
    from sec_agent.research_foundation.organization_source_request import OrganizationSourceRequest

    @tool(FILING_SEARCH, response_format='content_and_artifact')
    def search_filing_disclosure(
        query: Annotated[str, Field(min_length=3, max_length=600)],
        runtime: ToolRuntime,
        requested_gap: Annotated[str, Field(max_length=200)] = '',
    ):
        """Search one admitted SEC filing task with exact report scope. Use one English query with all requested metrics.

        After original passages arrive, search again only for an unanswered literal clause of the user question.
        For that search, copy the unanswered clause verbatim into requested_gap and query just the missing evidence.
        """
        messages = runtime.state.get('messages', ())
        seen, _, sources = latest_filing_sources(messages)
        batch = next((m for m in reversed(messages) if hasattr(m, 'tool_calls')), None)
        if batch and sum(call['name'] == FILING_SEARCH for call in batch.tool_calls) != 1:
            raise ToolException('Use one search with all requested metrics, rather than parallel filing searches.')
        if seen:
            if (not requested_gap.strip() or requested_gap.strip() not in question
                    or gap_already_answered(query, sources) or sum(
                        isinstance(m, ToolMessage) and m.name == FILING_SEARCH
                        for m in current_filing_turn(messages)) >= 2):
                raise ToolException('Use the cited originals already opened. A follow-up requires a new missing '
                                    'fact from the exact question; optional context is outside its scope.')
        elif requested_gap:
            raise ToolException('The first filing search does not take requested_gap.')
        view, artifact = source_tool.func(OrganizationSourceRequest(operation='search', query=query, limit=5), runtime)
        if seen:
            artifact['requested_gap'] = requested_gap
        return view, artifact

    search_filing_disclosure.handle_tool_error = True
    return search_filing_disclosure


def artifact_reader(data, navigation, question_state, *, source_ids=None, allow_public_sources=False):
    """Revalidate native tool artifacts, never model prose or browser records."""
    sources = select_observed_sources(question_state, source_ids=source_ids)
    return artifact_reader_from_sources(data, navigation, sources, allow_public_sources=allow_public_sources)


def select_observed_sources(question_state, *, source_ids=None, calculation_source_lookup=None, chapter_sources=None, selected_source_lookup=None):
    """Resolve model selections before entering data-provider context managers."""
    from .conversation_handoff import observed_sources
    sources = observed_sources({'values': {'messages': [m.model_dump(mode='json') if hasattr(m, 'model_dump') else m
                                                       for m in question_state.get('messages', [])]}})
    if chapter_sources:
        from .chapter_citations import same_source
        for ref, item in chapter_sources.items():
            if ref in sources and not same_source(sources[ref], item):
                raise ValueError('chapter_source_identity_conflict:' + ref)
            sources[ref] = item
    if source_ids is not None or calculation_source_lookup is not None:
        selected = {}
        def include(source_id, *, dependency=False):
            if source_id in selected:
                return
            lookup = calculation_source_lookup if dependency else selected_source_lookup
            if source_id not in sources and lookup is not None:
                original = lookup(source_id)
                if original is not None:
                    sources[source_id] = original
            if source_id not in sources:
                readback = {'tool': 'browse_context', 'arguments': {'region': 'sources'}}
                if re.fullmatch(r'WEB::[0-9a-f]{64}', source_id):
                    readback = {'tool': 'read_public_source', 'arguments': {'operation': 'read', 'document_id': source_id}}
                elif re.fullmatch(r'fin-tool-[0-9a-f-]{36}', source_id):
                    readback = {'tool': 'read_saved_result', 'arguments': {'tool_call_id': source_id}}
                raise ToolException(json.dumps({
                    'code': 'source_not_observed_read_current_source_catalog',
                    'requested_source_id': source_id,
                    'meaning': 'This exact ID is not in the observed source receipts; this does not establish that the document is unavailable.',
                    'readback': readback,
                    'next_step': 'The indicated reader validates the exact requested ID within this task. This routing suggestion does not establish access or source availability. Do not reconstruct a passage suffix or repeat discovery before trying the existing readback.'
                }, ensure_ascii=False))
            selected[source_id] = sources[source_id]
            for operand in sources[source_id].get('operands', {}).values():
                if operand.get('source_id'):
                    include(operand['source_id'], dependency=True)
        for source_id in source_ids if source_ids is not None else list(sources):
            include(source_id)
        sources = selected
    return sources


def artifact_reader_from_sources(data, navigation, sources, *, allow_public_sources=False):
    """Restore host-selected receipts from this execution's authenticated checkpoint.

    ``sources`` must come from select_observed_sources, never model-supplied
    content. Pure assumption calculations use this checkpoint provenance while
    restore still recomputes their receipt and checks any explicit scope.
    """
    from .case_artifacts import CaseArtifacts
    from .public_source_restore import validated_public_source
    validated = navigation.restore([{'status': 'success', 'content': list(sources.values())}],
        execution_calculation_lookup=lambda key: sources.get(key),
        **({'external_source_lookup': lambda key: validated_public_source(sources[key])} if allow_public_sources else {}))
    result = CaseArtifacts.from_observed_sources(validated, case_id=data.foundation_binding.case_id,
                                                 research_as_of=data.foundation_binding.research_as_of)
    for key in ('snapshot_id', 'foundation_digest'):
        setattr(result, key, getattr(data.foundation_binding, key))
    result.owner_data_gate_decision_digest = data.decision_digest
    result.source_route_catalog_digest = data.source_route_catalog_digest
    result.inventory_snapshot_digest = data.inventory_snapshot_digest
    return result


def observed_source_tool(reader, check):
    """Reuse exact authorized source paging without an agent-loop dependency."""
    @tool
    def read_research_source(source_id: str, runtime: ToolRuntime, offset: int = 0, max_characters: int = 4000):
        """Read an observed evidence passage or CALC source. For WEB document IDs use read_public_source(operation='read'); for fin-tool receipt IDs use read_saved_result. offset is nonnegative; request at least 100 characters. Each page returns up to 12000 characters; use next_offset to continue."""
        from .case_artifacts import read_source_window
        if offset < 0 or max_characters < 100:
            raise ToolException('invalid_source_read_window: use offset >= 0 and max_characters >= 100. '
                                'Each page returns at most 12000 characters. Continue at next_offset.')
        check()
        sources = reader(runtime.state, source_ids=[source_id]).source_snapshot()
        if source_id not in sources:
            raise ToolException('source_not_observed_read_current_source_catalog')
        result = read_source_window(source_id, sources[source_id], offset, min(max_characters, 12000))
        if max_characters > 12000:
            result['page_limit_characters'] = 12000
        check()
        return result
    read_research_source.handle_tool_error = True
    return GrantedTool(read_research_source, 'read', '已观察来源的当前授权回读')


def _history_wire_value(value):
    """Compare artifact strings in the native API's JSON transport domain.

    PostgreSQL-backed Agent Server replaces NUL with U+FFFD in its JSON state
    projection. Typed checkpoints retain the original artifact. Do not mutate
    either record or apply this to message content/identity or current inputs.
    """
    if isinstance(value, str):
        return value.replace('\x00', '\ufffd')
    if isinstance(value, dict):
        return {key: _history_wire_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_history_wire_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_history_wire_value(item) for item in value)
    return value


def _history_message_identity(message):
    from langchain_core.messages import message_to_dict
    result = message_to_dict(message)
    if result['type'] == 'tool' and result['data'].get('artifact') is not None:
        result['data']['artifact'] = _history_wire_value(result['data']['artifact'])
    return result


def validate_work_input(state, *, check, grant, admitted_values, expected_input):
    check()
    # Inputs are frozen at the business command. The saved history may
    # grow, but callers cannot replace the task or inject source objects.
    if state.get('question') != grant['question']:
        raise ValueError('organization_work_question_mismatch')
    messages = state.get('messages', [])
    # A forged native input must not replace saved reports, findings,
    # observations or task status while retaining a plausible question.
    for key in set(state) | set(admitted_values):
        if key not in {'messages', 'question'} and state.get(key) != admitted_values.get(key):
            raise ValueError('organization_work_state_injection:' + key)
    if expected_input is None:
        from langchain_core.messages import convert_to_messages, messages_from_dict
        before = [messages_from_dict([{'type': m['type'], 'data': m}])[0]
                  if isinstance(m, dict) and m.get('type') in {'human', 'ai', 'system', 'tool', 'function', 'chat'}
                  else convert_to_messages([m])[0] for m in admitted_values.get('messages', [])]
        if ([_history_message_identity(m) for m in messages[:-1]] !=
                [_history_message_identity(m) for m in before]):
            raise ValueError('organization_work_history_injection')
    if expected_input is not None and (len(messages) != 1 or messages[0].content != grant['question']
            or getattr(messages[0], 'type', None) != 'human'):
        raise ValueError('organization_work_initial_input_mismatch')
    if expected_input is None and (not messages or getattr(messages[-1], 'type', None) != 'human'
            or messages[-1].content != grant['report_action_request']['message']):
        raise ValueError('organization_work_continuation_input_mismatch')
    return {}


@asynccontextmanager
async def organization_work_session(*, native, resources, authority, check, organization, phase_arguments,
                                    config, grant, expected_input, environment):
    from . import research_session_runtime as host
    from .conversation_tools import conversation_tools
    from .case_review_agent import CaseModelAudit, case_chat_model
    from .deepseek_structured_agents import DeepSeekModelProfile, TokenBudgetBasis
    from .conversation_summary import summary_middleware
    from .delegated_task_host import admitted_delegation_tools
    from .delegated_task_graph import current_work_catalog
    from .working_memory import WorkingMemory
    from .working_memory_tools import native_memory_scope, working_memory_tools
    from sec_agent.research_foundation.organization_source_navigation import OrganizationSourceNavigation

    tid, rid = phase_arguments['thread_id'], phase_arguments['run_id']
    checkpoint = grant.get('report_action_request', {}).get('checkpoint_id')
    admitted_values = (await native.threads.get_state(tid, **({'checkpoint_id': checkpoint} if checkpoint else {}))).get('values') or {}
    owner = 'organization:' + grant['organization_id']
    execution = phase_arguments['execution']
    admitted_execution = phase_arguments.get('admitted_execution', execution)
    if checkpoint:
        # Only the current Java-signed user command can select a new deliverable;
        # source scope, model configuration and budget remain inherited.
        from .execution_options import ExecutionOptions
        current = grant['report_action_request']
        execution = ExecutionOptions.model_validate({**execution.model_dump(mode='json'),
            'delivery_intent': current['delivery_intent'], 'require_report_review': current['require_report_review']})
    spec = json.loads((phase_arguments['root'] / 'configs/research/runtime/conversation.json').read_text(encoding='utf8'))
    spec = deepcopy(spec)
    answer_task = execution.delivery_intent == 'answer'
    if answer_task:
        evidence_context = json.loads((phase_arguments['root'] /
            'configs/research/runtime/continuous_context_baseline.json').read_text(encoding='utf8'))
        spec.update(evidence_context)
    # Parent and professional operations share the configured research model;
    # conversation's optional summary remains independently budgeted.
    node = execution.apply_profile(phase_arguments['profile'])['nodes']['lead']
    spec['profile'] = node['profile']
    spec['budget'] = {**node['budget'], 'node_purpose': 'Continuous research partner: answer the current question, maintain working results and choose optional operations only as needed.',
        'input_scale': 'Current native task, scoped source windows, saved work versions and optional operation receipts.',
        'required_outputs': ['Requested answer, saved working paper or report; preserve evidence, periods and units.',
                             'Use optional delegation/checking/composition when it advances the current question.']}
    profile = DeepSeekModelProfile.model_validate(spec['profile'])
    basis = TokenBudgetBasis.model_validate_json(json.dumps(spec['budget']))
    budget = phase_arguments['budget_scope']
    if budget is None:
        raise ValueError('on_demand_requires_shared_root_budget')
    audit = CaseModelAudit(actor='research_partner', profile=profile, basis=basis,
        public_sink=phase_arguments['public_sink'], private_sink=phase_arguments['private_sink'],
        stream_public=True, source_access_check=check, dispatch_guard=budget.guard('lead', profile))
    model = case_chat_model(profile, basis, SimpleNamespace(base_url='https://api.deepseek.com'),
        phase_arguments['api_key'], streaming=True, context_editing=spec.get('context_editing'))
    memory = WorkingMemory(environment['FINSIGHT_WORKING_MEMORY_PATH'], owner=owner, workspace=tid,
        actor='research_partner', access_check=check, allow_remote_search=False)
    navigation = (organization.retrieval.navigation() if organization.retrieval else
        OrganizationSourceNavigation(organization.reader, workbench_url=organization.workbench_url))
    grants = conversation_tools(thread_id=tid)
    from .ongoing_research_tools import organization_tools
    grants.extend(organization_tools(organization.reader, organization.grant))

    read_source_document = organization_source_tool(navigation, check, task_question=grant['question'],
                                                     answer_task=answer_task)
    grants.append(GrantedTool(read_source_document, 'read', '当前组织任务的固定资料及当前权限'))
    if answer_task and focused_filing_question(grant['question']):
        grants.append(GrantedTool(filing_source_tool(read_source_document, grant['question']),
                                  'read', '原问已要求的 SEC 申报资料，按固定来源权限检索'))
    grants.extend(GrantedTool(t, 'working_note_write' if t.name == 'WriteWorkingNote' else 'read',
        '当前组织任务的版本化工作笔记') for t in working_memory_tools('research_partner', owner=owner, workspace=tid))
    grants.extend(await admitted_delegation_tools(sdk=native, resources=resources, run_authority=authority,
        root_thread_id=tid, root_run_id=rid, specification=spec, settings=phase_arguments['settings'], environment=environment))
    summary = summary_middleware(spec, api_key=phase_arguments['api_key'], public=phase_arguments['public_sink'], private=phase_arguments['private_sink'],
        access_check=check, budget_scope=budget)
    if grant.get('report_action_request', {}).get('action') == 'recover':
        summary.authorized_recovery_id = grant['report_command_id']
    audit.working_note_context = lambda: current_work_catalog(memory)
    with organization(run_invocation_id='on-demand:' + rid, source_read_enabled=True) as data:
        reader = lambda state, **kwargs: artifact_reader(data, navigation, state, **kwargs)
        grants.append(observed_source_tool(reader, check))
        task_context = 'Research as of: '+organization.research_as_of+'.'
        middleware = [summary, audit]
        if answer_task:
            task_context += (" When the question names an issuer and report periods, make your first tool call "
                'read_source_document search with five results. Search in the language of the filing. The tool '
                "can resolve the task's exact report scope and return ranked original passages in the same call. "
                'Read the highest-ranked relevant candidate only if the needed original has not been returned. '
                'When verified originals support all requested parts, answer immediately with their citations. '
                'Only gather more evidence for a specific requested fact still missing, not for optional detail. '
                'Report disclosed causes at the level of specificity stated in each original. Do not infer a '
                'mechanism from a general disclosure or reinterpret separate relative growth rates as additive '
                'percentage-point contributions. Keep dollar amounts (e.g. gross margin dollars) separate from '
                'percentages (e.g. gross margin percentage). Omit independent calculations and background unless '
                'needed to answer the current question.')
            answer_turn = OrganizationAnswerTurn(spec['limits']['model_calls'], grant['question'])
            audit.public_prose = answer_turn.public_prose
            middleware.insert(0, answer_turn)
        else:
            task_context += ' Use read_source_document to discover the authorized source catalog.'
        parent = host.create_on_demand_research_agent(model=model, grants=grants, execution=execution,
            phase_arguments={k: v for k, v in phase_arguments.items() if k not in {'execution', 'admitted_execution'}},
            artifact_reader=reader, permission_mode='request_standard',
            middleware=middleware, working_memory=memory, server_managed_persistence=True,
            task_context=task_context,
            **spec['limits'])

        async def guard(state, config: RunnableConfig):
            return validate_work_input(state, check=check, grant=grant,
                                       admitted_values=admitted_values, expected_input=expected_input)

        async def work(state, config: RunnableConfig):
            # Admission validates the immutable native configuration. A signed
            # continuation may change only the requested deliverable/review;
            # all nested operations must receive that same effective selection.
            # Do not rewrite the persisted native request or relax phase checks.
            if host.execution_from_config(config) != admitted_execution:
                raise ValueError('organization_work_execution_configuration_mismatch')
            effective = {**config, 'configurable': {**config.get('configurable', {}),
                'finsight_execution': execution.model_dump(mode='json')}}
            from .native_subgraph_config import native_subgraph_config
            return await parent.ainvoke(state, native_subgraph_config(effective))

        graph = StateGraph(OnDemandResearchState)
        graph.add_node('admitted_input', guard)
        graph.add_node('work', work)
        graph.add_edge(START, 'admitted_input')
        graph.add_edge('admitted_input', 'work')
        graph.add_edge('work', END)
        from retrieval.query_embeddings import authorized_query_recovery
        recovering = grant.get('report_action_request', {}).get('action') == 'recover'
        recovery = authorized_query_recovery(owner, grant['report_command_id']) if recovering else nullcontext()
        with native_memory_scope(owner, tid, access_check=check, allow_remote_search=False), recovery:
            yield graph.compile(name='research_session')
