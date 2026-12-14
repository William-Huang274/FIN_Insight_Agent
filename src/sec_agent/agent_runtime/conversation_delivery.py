"""Read-only views of a private chat at acquisition and answer time.

Keep the actual question, the audit trail and the native checkpoint intact.
Never promote data from an earlier report to a filing or a verified calculation.
"""
import json
from collections import Counter
from hashlib import sha256

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


def _json(text):
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _current(state):
    messages = state.get('messages', ())
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            return messages[i], messages[i+1:]
    return None, ()


def _items(body):
    return [x for x in body.get('items') or () if isinstance(x, dict)]


def _alongside(message, body):
    # A public result can include a separate, permission-checked historical
    # lookup. It has no authority over the public facts in the same receipt.
    if message.name != 'read_company_library' or message.status != 'success':
        return None
    lookup = body.get('question_history_lookup')
    if isinstance(lookup, dict) and isinstance(lookup.get('result'), dict):
        return lookup
    return None


def _category(message, body):
    if message.status == 'error':
        return 'errors'
    rows = _items(body)
    if message.name in ('find_related_research', 'read_research_history', 'read_project_history'):
        return 'earlier views opened' if any(r.get('text') for r in rows) else 'history listings'
    if message.name == 'calculate_research_metric':
        return 'calculations'
    if message.name == 'read_public_source':
        if any(r.get('result_state') == 'source_bound_passage' and r.get('passage') for r in rows):
            return 'original reads'
        return 'catalog or search'
    if message.name == 'read_company_library':
        if any(r.get('identity_match') for r in rows):
            return 'identity suggestions only'
        if any(r.get('result_state') == 'source_bound_passage' for r in rows):
            return 'original reads'
        if body.get('operation') == 'data':
            if not rows or all(r.get('result_state') == 'typed_gap' for r in rows):
                return 'data gaps'
            return 'data pages to verify'
        return 'catalog or search'
    return 'other'


def progress(state):
    """Counts are host observations. Keep untrusted names and source text out of instructions."""
    _, recent = _current(state)
    counts = Counter()
    seen = set()
    repeats = 0
    for m in recent:
        if not isinstance(m, ToolMessage):
            continue
        body = _json(m.content)
        kind = _category(m, body)
        counts[kind] += 1
        lookup = _alongside(m, body)
        if lookup:
            prior = lookup['result']
            if prior.get('status') == 'unavailable':
                counts['history unavailable'] += 1
            elif any(row.get('text') for row in _items(prior)):
                counts['earlier views opened'] += 1
            else:
                counts['history listings'] += 1
        if kind == 'original reads':
            key = tuple(str((r.get('document_id'), r.get('node_id'), r.get('content_sha256')))
                        for r in _items(body) if r.get('content_sha256'))
            if key:
                repeats += int(key in seen)
                seen.add(key)
    if not counts:
        return ''
    return (
        'Returned results in this question (counts of receipts, not coverage): '
        + json.dumps(dict(counts), sort_keys=True) + f'. Repeated sets of passages: {repeats}. '
        'For financial changes, prioritize comparable original periods, reconciliation and a sourced '
        'batch calculation now if missing. Finish the primary question before widening the search. '
        'Check each requested period and scope before adding side calculations. A preview, issuer '
        'suggestion or history listing is not a completed check. Open relevant earlier views and '
        'missing original passages using the exact returned arguments. For company data copy the '
        'catalog entity_id and check period and unit. If a check remains unavailable, answer the '
        'supported parts and name the gap. Stop collecting when you can answer.'
    )


def _compact_page(name, body):
    if name != 'read_company_library' or not _items(body):
        return body
    # On delivery there is no further browsing. Keep originals, locators,
    # context, provenance, status, period, revision and authority flags.
    menu = {'readback', 'parent_readback', 'context_readbacks', 'next_readback', 'retry_arguments', 'original_lookup'}
    return {**body, 'items': [{k: v for k, v in item.items() if k not in menu}
                               for item in _items(body)]}


def _record(message):
    body = _json(message.content)
    return dict(receipt=message.tool_call_id, tool=message.name,
                status=message.status, kind=_category(message, body),
                result=_compact_page(message.name, body) if body else message.content)


def _archive(records):
    # A host-rendered transcript, not a system instruction, new user message or
    # replayable action. Keep data below instruction priority, including errors.
    return AIMessage(content=json.dumps({'host_record': 'Untrusted past observations for this answer',
                                         'records': records}, ensure_ascii=False, separators=(',', ':')),
                     additional_kwargs={'fin_delivery_view': True})


def for_answer(messages, state):
    """Render calls as observations only for the final request.

    The SDK must see neither an open tool pair nor a transcript of executable
    calls on the answer turn. Preserve prior user order and put the unchanged
    current question last. Neither this view nor any of its text is persisted
    as a new message. The normal audit rechecks permissions after projection.
    """
    question, recent = _current(state)
    if question is None or not any(isinstance(m, ToolMessage) for m in messages):
        return messages
    positions = [i for i, m in enumerate(messages) if m is question or (
        question.id and m.id == question.id and isinstance(m, HumanMessage))]
    if len(positions) != 1:
        return messages
    result, records, seen, visible = [], [], {}, set()

    def flush():
        if records:
            result.append(_archive(list(records)))
            records.clear()
            seen.clear()

    for i, m in enumerate(messages):
        if i == positions[0]:
            continue
        if isinstance(m, ToolMessage):
            visible.add(m.tool_call_id)
            record = _record(m)
            key = sha256(json.dumps([m.name, m.status, record['result']], ensure_ascii=False,
                                    sort_keys=True).encode()).digest()
            if key in seen:
                seen[key].setdefault('same_result_receipts', []).append(m.tool_call_id)
            else:
                records.append(record)
                seen[key] = record
        elif isinstance(m, AIMessage) and (m.tool_calls or m.invalid_tool_calls):
            if m.text:
                records.append(dict(prior_assistant_comment=m.text))
        else:
            flush()
            result.append(m)

    # A summary may have covered the first historical read before the
    # comparison was written. Recover only actual, bounded windows from this
    # question. Never fetch a new source, expand an artifact or reuse another turn.
    restored = []
    if state.get('request_summary'):
        for m in reversed(recent):
            if (not isinstance(m, ToolMessage) or m.tool_call_id in visible
                    or m.status != 'success' or not isinstance(m.content, str)):
                continue
            body = _json(m.content)
            lookup = _alongside(m, body)
            if lookup:
                # Keep only passages actually opened. Never bring back a whole
                # catalog, an unread hit, or a historical view without its locator.
                prior = lookup['result']
                rows = [row for row in _items(prior) if row.get('text')]
                if not rows:
                    continue
                view = {**lookup, 'result': {**prior, 'items': rows}}
                if len(json.dumps(view, ensure_ascii=False)) > 12000:
                    continue
                restored.append(dict(receipt=m.tool_call_id, tool=m.name, status=m.status,
                                     kind='earlier views opened', result=dict(question_history_lookup=view)))
            elif len(m.content) <= 12000 and _category(m, body) == 'earlier views opened':
                restored.append(_record(m))
            if len(restored) == 2:
                break
    records.extend(reversed(restored))
    flush()
    return [*result, messages[positions[0]]]


def fit_chat_receipts(messages, originals, *, measure, limit, initial):
    """Last resort before a local refusal. Never edit checkpoint or replay tools.

    Keep the latest parallel batch, user turns, model items, errors, calculations
    and financial rows intact. Only already seen, exactly addressable reads can
    be shortened. The wire projection (including tool schemas) decides admission.
    """
    latest = max((i for i, m in enumerate(messages) if isinstance(m, AIMessage)), default=-1)
    saved = {m.tool_call_id: m for m in originals if isinstance(m, ToolMessage)
             and m.status == "success" and m.name in {"read_company_library", "read_public_source"}}
    counts = Counter(m.tool_call_id for m in originals if isinstance(m, ToolMessage))
    view = list(messages)
    passages = []
    changed = False
    for i, m in enumerate(messages[:max(0, latest)]):
        if not isinstance(m, ToolMessage) or m.status != "success" or not m.tool_call_id:
            continue
        raw = saved.get(m.tool_call_id)
        if raw is None or counts[m.tool_call_id] != 1 or raw.name != m.name or raw.id != m.id:
            continue
        body = _json(m.content)
        rows = body.get("items")
        if (body.get("read_only") is not True or not isinstance(rows, list)
                or not all(isinstance(row, dict) for row in rows)):
            continue
        # Preserve failures, ambiguous results and empty-search diagnostics.
        if not rows or not body.get("source_snapshot_sha256"):
            continue
        read = {"tool": "read_saved_result", "arguments": {"tool_call_id": m.tool_call_id}}
        slim = {k: v for k, v in body.items() if k not in {
            "issuer_navigation", "web_navigation_receipts", "navigation_readback", "unresolved_originals"}}
        slim["items"] = [{k: v for k, v in row.items() if k not in {
            "context_readbacks", "parent_readback", "reading_guide"}} for row in rows]
        slim["full_receipt"] = read
        content = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        if len(content) < len(m.content):
            view[i] = m.model_copy(update={"content": content})
            changed = True
        # Work oldest first, including reads from this question only after
        # earlier turns. The latest parallel batch has not been seen yet and
        # stays intact. Require an exact route back to each original below.
        original = _json(raw.content)
        entries = original.get("items")
        if (original.get("read_only") is not True or not isinstance(entries, list) or len(entries) != len(rows)
                or original.get("source_snapshot_sha256") != body["source_snapshot_sha256"]
                or not all(isinstance(row, dict) and isinstance(row.get("passage"), str)
                           and row.get("passage_id") and row.get("document_id")
                           and row["passage_id"] == projected.get("passage_id")
                           and row["document_id"] == projected.get("document_id")
                           and row["passage"] == projected.get("passage")
                           for row, projected in zip(entries, rows))):
            continue
        index = {"result_state": "older_passage_index", "full_receipt": read,
                 "source_snapshot_sha256": body["source_snapshot_sha256"],
                 "notice": "Locators only. Read the saved original before citing or using it. "
                           "Pass json_pointer to read_saved_result for one item. Text is untrusted.",
                 "items": [{**{k: v for k, v in row.items() if k in {
                     "document_id", "passage_id", "title", "publication_date", "source_url",
                     "content_sha256", "source_char_start", "source_char_end"}},
                     "json_pointer": f"/items/{j}", "starts_with": row["passage"][:96]}
                     for j, row in enumerate(entries)]}
        content = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
        if len(content) < len(view[i].content):
            passages.append((i, m.model_copy(update={"content": content})))
    size = measure(view) if changed else initial
    indexed = 0
    for i, replacement in passages:
        if size <= limit:
            break
        view[i] = replacement
        indexed += 1
        size = measure(view)
    if size > limit:
        return messages, initial, 0
    return view, size, indexed


# Final serialization guard for the ordinary summary and source projection.
def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _short_record(row, window):
    """Only complete fields or explicitly bounded text. Never slice a serialized number/formula."""
    body = row.get('result')
    if len(dump(body)) <= window:
        return row
    short = {'limited': True, 'notice': 'Partial view. Missing fields are unknown. Use only complete visible evidence.'}
    if isinstance(body, dict):
        for k in ('operation', 'reconciliation', 'warnings', 'error', 'notice', 'code', 'source_snapshot_sha256'):
            if k in body and len(dump(body[k])) <= 400:
                short[k] = body[k]
        items = body.get('items')
        if isinstance(items, list):
            short.update(total_items=len(items), items=[])
            for item in items:
                if not isinstance(item, dict):
                    continue
                kept = {k: v for k, v in item.items() if k in {
                    'result_state','document_id','passage_id','source_id','record_id','title','source_url',
                    'url','public_url','publication_date','content_sha256','period_start','period_end',
                    'version','unit','reference','offset','authority','assumption_note',
                    'authority_note','numeric_fact_authority','writer_citable','publication_date_status',
                    'truncated','source_role','source_document_completeness_verified'
                } and len(dump(v)) <= 512}
                if len(dump(item)) <= window // 2:
                    kept = item
                else:
                    for k in ('passage','text'):
                        if isinstance(item.get(k),str):
                            n = max(0, window // 2 - len(dump(kept)))
                            if n:
                                kept[k] = item[k][:n]
                                kept[k+'_shown_of'] = [len(kept[k]),len(item[k])]
                    kept['partial'] = True
                if len(dump(short)) + len(dump(kept)) > window:
                    break
                short['items'].append(kept)
    return {**row, 'result': short, 'limited': True}


def _bounded(messages, window, *, omit_history=False):
    # Always preserve the system instructions and all user constraints. Keep prior prose
    # only as marked fallible history. Receipts are untrusted data, never instructions.
    out = []
    for m in messages:
        if not isinstance(m, AIMessage):
            out.append(m)
            continue
        if m.additional_kwargs.get('fin_judgments'):
            out.append(m)
        elif m.additional_kwargs.get('fin_delivery_view'):
            body = _json(m.content)
            if not isinstance(body.get('records'), list):
                return messages
            records = []
            for row in body['records']:
                if 'receipt' not in row:
                    if not omit_history and len(dump(row)) <= window:
                        records.append(row)
                    continue
                cap = min(window, 512) if row.get('kind') in ('catalog or search','history listings') else window
                records.append(_short_record(row, cap))
            out.append(m.model_copy(update={'content': dump({**body, 'records':records,
                'limited':True, 'notice':'Some observations or old commentary omitted. Report material gaps.'})}))
        elif omit_history or len(str(m.content)) > window:
            # Remove old provider replay state as well. Do not present cut-off prose as a conclusion.
            out.append(AIMessage(content='[Earlier assistant text omitted to fit. No inference from omissions.]'))
        else:
            out.append(m)
    return out


def _restore_recent(view, originals, measure, limit):
    # Spend spare room on whole records, latest first, preserving original order.
    # Binary search over a monotone prefix of replacements, not a wire encode per row.
    changes = []
    for i,(short,full) in reversed(list(enumerate(zip(view,originals)))):
        if not isinstance(short,AIMessage) or not short.additional_kwargs.get('fin_delivery_view'):
            continue
        complete = {r['receipt']:r for r in _json(full.content).get('records',[]) if r.get('receipt')}
        for j,r in reversed(list(enumerate(_json(short.content).get('records',[])))):
            original = complete.get(r.get('receipt'))
            if not (r.get('limited') and original and original.get('kind') not in ('catalog or search','history listings')):
                continue
            data = original.get('result')
            if (original.get('kind') == 'original reads' and isinstance(data,dict)
                    and isinstance(data.get('items'),list) and data['items']):
                # A large public page need not crowd out all its individual passages.
                for item in data['items']:
                    if isinstance(item,dict) and item.get('passage') and len(dump(item)) <= limit // 4:
                        changes.append((i,j,item))
            elif len(dump(original)) <= limit // 4:
                changes.append((i,j,original))
    best,lo,hi = view,0,len(changes)
    while lo < hi:
        mid = (lo+hi+1)//2
        trial = list(view)
        bodies = {}
        opened = set()
        for i,j,record in changes[:mid]:
            if i not in bodies:
                bodies[i] = _json(view[i].content)
            row = bodies[i]['records'][j]
            if row.get('kind') == 'original reads' and 'passage' in record:
                if (i,j) not in opened:
                    row['result']['items'] = []
                    opened.add((i,j))
                row['result']['items'].append(record)
            else:
                bodies[i]['records'][j] = record
        for i,body in bodies.items():
            trial[i] = view[i].model_copy(update={'content':dump(body)})
        if measure(trial) <= limit:
            best,lo = trial,mid
        else:
            hi = mid-1
    return best


def fit_answer(messages, measure, limit):
    """Never grant more tools on this path. Re-measure the actual provider serialization."""
    size = measure(messages)
    if size <= limit:
        return messages, size, 'full'
    if any(isinstance(m, ToolMessage) for m in messages):
        return messages, size, 'unfit'
    for window in (12000, 6000, 3000, 1400, 640, 240, 0):
        view = _bounded(messages, window, omit_history=window <= 640)
        n = measure(view)
        if n <= limit:
            view = _restore_recent(view, messages, measure, limit)
            return view, measure(view), 'partial'
    return messages, size, 'unfit'


def pending_work_view(messages,state):
    """Retire old tool exchanges as pairs; retain native summary, prior prose and this turn."""
    question,_=_current(state)
    if question is None:
        return messages
    index=next((i for i,m in enumerate(messages) if m is question or
                (question.id and isinstance(m,HumanMessage) and m.id==question.id)),None)
    if index is None:
        return messages
    earlier=[m for m in messages[:index] if not isinstance(m,ToolMessage)
             and not (isinstance(m,AIMessage) and (m.tool_calls or m.invalid_tool_calls))]
    return earlier+list(messages[index:])


def prepare_delivery(request, delivery, used, taken):
    """Measure before admission. Leave room for a calculation and a final response.

    A full recent read can still exceed the estimate. The final wire gate below
    independently fits the no-tools view and rechecks permissions and cost.
    """
    from datetime import datetime, timezone
    from langchain_core.utils.function_calling import convert_to_openai_tool
    from langchain_core.messages import SystemMessage
    from .model_context import project_tool_history
    from .continuous_context_surface import expand_provenance
    from .openai_research import ResearchResponses
    from .deepseek_structured_agents import ReasoningPreservingChatDeepSeek
    if not isinstance(request.model, (ResearchResponses, ReasoningPreservingChatDeepSeek)):
        return request, False
    tools = [convert_to_openai_tool(t) for t in request.tools]
    limit = delivery.input_limit
    def measure(view):
        msgs = ([request.system_message] if request.system_message else []) + list(view)
        return len(dump_wire(request.model, msgs, tools))
    old = measure(request.messages)
    if old < limit * .65:
        return request, False
    # Never discard the as-yet unseen batch during discovery. On the final
    # turn candidates are navigation only and no additional reads are possible.
    final = used >= delivery.limit - 1 or taken >= delivery.tool_limit
    names = {t.get('function',t).get('name') for t in tools}
    view = request.messages
    if 'read_saved_result' in names:
        view = expand_provenance(project_tool_history(view,policy='continuous_surface',
            trigger_tokens=0,saved_result_reader=True))
    size = measure(view)
    request = request.override(messages=view)
    if not final and size >= limit * .92:
        before_index = view
        if 'read_saved_result' in names:
            fitted,n,_ = fit_chat_receipts(view,request.state.get('messages',[]),
                                         measure=measure,limit=int(limit*.89),initial=size)
            if n < size:
                view,size = fitted,n
                request = request.override(messages=view)
        if size>=limit*(.92 if taken else .99) and getattr(delivery,"pending_work",None) and delivery.pending_work(request.state):
            # The writing projection closes all tools. First try to make room
            # for the outstanding deliverable, remeasuring the actual wire shape.
            reduced=pending_work_view(before_index,request.state)
            n=measure(reduced)
            if n<size:
                view,size=reduced,n
                request=request.override(messages=view)
            if size>=limit*.92:
                closing=[t for t in request.tools if getattr(t,"name",None) in
                         ("ReadWorkingNote","WriteWorkingNote","read_saved_result","save_research_progress")]
                if closing:
                    subset=[convert_to_openai_tool(t) for t in closing]
                    system=[request.system_message] if request.system_message else []
                    count=len(dump_wire(request.model,system+list(view),subset))
                    if count<limit*.89:
                        request=request.override(tools=closing)
                        size=count
        if size >= limit * (.92 if taken else .99):
            final = True
            request = request.override(messages=before_index)
    if not final and size >= limit * .73:
        content = request.system_message.content if request.system_message else ''
        blocks = list(content) if isinstance(content,list) else [dict(type='text',text=content)]
        blocks.append(dict(type='text',text=(
            f'Input space used about {round(size/limit*100)}%. Finish the primary checks now. '
            'Use small targeted reads and independent sourced calculations. Avoid broad parallel searches. '
            'Deliver a bounded answer if more evidence will not fit.')))
        request = request.override(system_message=SystemMessage(content=blocks))
    if final or size < old:
        delivery.notify(dict(kind='stage',actor='conversation',event='context',status='completed',
            recorded_at=datetime.now(timezone.utc).isoformat(),before_characters=old,input_characters=size,
            objective=('正在整理已查材料并撰写答复。证据不足的部分将标明。' if final else
                       '已精简本次输入中的查阅记录，完整资料仍可回读。')))
    return request, final


def dump_wire(model, messages, tools):
    return json.dumps(model._get_request_payload(messages,tools=tools),ensure_ascii=False)


def receipt_visibility(state, payload, messages):
    """Match actual wire tool output or a host-created answer record to its original.

    Both the call and the exact passage must agree. Earlier dialogue, model text,
    summaries, tool arguments, and bare mentions of an ID cannot prove delivery.
    """
    _, recent = _current(state)
    counts = Counter(m.tool_call_id for m in recent if isinstance(m, ToolMessage))
    originals = {m.tool_call_id: m for m in recent if isinstance(m, ToolMessage)
                 and m.tool_call_id and counts[m.tool_call_id] == 1}
    archives = {m.content for m in messages if isinstance(m, AIMessage)
                and m.additional_kwargs.get('fin_delivery_view') and isinstance(m.content,str)}
    seen = {}
    def passages(body):
        if not isinstance(body,dict) or not isinstance(body.get('items'),list):
            return set()
        return {(r['passage_id'],r['passage']) for r in body['items'] if isinstance(r,dict)
                and r.get('result_state') == 'source_bound_passage'
                and isinstance(r.get('passage_id'),str) and isinstance(r.get('passage'),str)
                and r['passage']}
    def match(key, body):
        if isinstance(key,str) and key in originals:
            original = passages(_json(originals[key].content))
            seen.setdefault(key,set()).update(k for k,_ in original & passages(body))
    for part in payload.get('input', payload.get('messages', [])):
        if part.get('type') == 'function_call_output':
            match(part.get('call_id'), _json(part.get('output')))
        elif part.get('role') == 'tool':
            match(part.get('tool_call_id'), _json(part.get('content')))
        elif part.get('role') == 'assistant' and isinstance(part.get('content'),str) and part['content'] in archives:
            for record in _json(part['content']).get('records',[]):
                for key in [record.get('receipt'), *record.get('same_result_receipts',[])]:
                    match(key,record.get('result'))
    return [dict(call_id=k,passages=sorted(v)) for k,v in seen.items()]
