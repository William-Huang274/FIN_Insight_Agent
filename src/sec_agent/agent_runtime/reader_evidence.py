"""Public reading records derived from tool results and explicit citation marks.

Never walk arbitrary model payloads. Underscore fields stay on the server.
A returned value is not a verified fact, and an opened document is not a citation.
"""
import hashlib
import json
import re
from types import SimpleNamespace
from uuid import UUID


def digest(value):
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(body.encode()).hexdigest()


def uuid_text(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        return None


def scalar(x, limit=320):
    if type(x) in (str, int, float) and str(x).strip():
        return str(x).strip()[:limit]
    return None


def identifier(x):
    s = scalar(x, 256)
    return s if s and re.fullmatch(r'[\w.:@+-]+', s) else None


def mapping(x):
    return x if isinstance(x, dict) else {}


def rows(x):
    return [r for r in x if isinstance(r, dict)] if isinstance(x, list) else []


def text(x):
    return x if isinstance(x, str) and x.strip() else None


def _number(x):
    return x if type(x) is int and x >= 0 else None


def _calculation(calc):
    # Only arithmetic and source bindings. No generated rationale or provider payload.
    keys = ('calculation_id', 'expression', 'value_decimal', 'result_unit', 'unit')
    result = {k: scalar(calc[k], 2000) for k in keys if scalar(calc.get(k))}
    for k in ('arithmetic_verified', 'financial_semantics_verified'):
        if type(calc.get(k)) is bool:
            result[k] = calc[k]
    from sec_agent.research_foundation.period_calculations import table_fields
    table = table_fields(calc)
    if table:
        result["table"] = table
    operands = {}
    for name, v in mapping(calc.get('operands')).items():
        if not identifier(name):
            continue
        # Keep historical single-result text (and its permanent URL digest) byte stable.
        fields = ('source_id', 'value', 'value_decimal', 'unit', 'period', 'quote', 'source_quote',
                  'period_start', 'period_end', 'label')
        if table:
            fields += ('authority', 'assumption_note', 'accession', 'filed_at', 'literal', 'metric_id')
        operands[name] = {k: scalar(v[k], 4000 if table else 1200) for k in fields if scalar(mapping(v).get(k))}
        if table:
            provenance = mapping(v.get("source_provenance"))
            operands[name].update({k: scalar(provenance[k], 240) for k in (
                "publication_date", "content_sha256", "period_start", "period_end", "unit"
            ) if scalar(provenance.get(k))})
    if operands:
        result['operands'] = operands
    return result


def _publisher(row, doc, body, locator):
    """Only link a captured public passage. Never turn a proposed link into a read."""
    from urllib.parse import parse_qsl, urlsplit

    if not (body and doc and doc.startswith("WEB::") and locator.get("document_id") == doc
            and row.get("result_state") == "source_bound_passage"
            and re.fullmatch("[0-9a-f]{64}", str(locator.get("capture_receipt_digest")))
            and locator.get("content_sha256") == hashlib.sha256(body.encode()).hexdigest()):
        return None
    url = locator.get("source_url")
    if (not isinstance(url, str) or len(url) > 2048 or row.get("source_url") != url
            or re.search(r"[\x00-\x20\x7f\\]", url)):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.netloc.lower() not in (host, host + ":443")
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
                or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".arpa"))):
            return None
        for key, _ in parse_qsl(parts.query, keep_blank_values=True) + parse_qsl(parts.fragment, keep_blank_values=True):
            if re.search(r"token|secret|password|signature|credential|authorization|api.?key|session|^(sig|key|auth|code)$", key, re.I):
                return None
        return url
    except ValueError:
        return None


def item(row, *, cited=False, history=False, material=False):
    state = row.get('result_state')
    if not cited and state in ('typed_gap', 'tool_failure', 'denied'):
        return None
    locator = mapping(row.get('source_locator'))
    ref = scalar(row.get('reference'), 320) if history else None
    source = identifier(row.get('source_id') or row.get('passage_id'))
    doc = identifier(row.get('document_id') or locator.get('document_id'))
    calc = mapping(row.get('calculation')) or row
    passage = text(row.get('passage'))
    value = scalar(row.get('value_decimal')) or scalar(row.get('value'))
    unit = scalar(row.get('unit') or row.get('result_unit'))
    label = scalar(row.get('title') or row.get('label') or row.get('name') or row.get('heading'))
    version = scalar(row.get('version') or row.get('accession') or row.get('revision'))
    sha = scalar(row.get('content_sha256') or row.get('sha256') or row.get('digest'))
    sha = sha if sha and re.fullmatch(r'[a-fA-F0-9]{64}', sha) else None
    published = scalar(row.get('publication_date') or row.get('filed_at') or row.get('published_at'))
    page = scalar(row.get('parser_page_start') or row.get('page') or locator.get('page') or locator.get('evidence_pdf_page') or locator.get('verified_printed_page') or locator.get('parser_page_start'))
    if not page and isinstance(row.get('pages'), list):
        page = next((scalar(p) for p in row['pages'] if scalar(p)), None)
    body = None
    stage = 'candidate'
    kind = 'document'
    if history:
        kind = 'history'
        body = text(row.get('text')) if ref and state != 'retrieval_candidate' else None
        if body:
            stage = 'read'
    elif calc.get('calculation_id') or state == 'non_authoritative_metric':
        kind = 'calculation'
        fields = _calculation(calc)
        if fields.get("table"):
            meta = fields["table"]
            label = meta["label"] + " · " + meta["period"]
            if meta["check"]:
                label += " · " + ("算术相符" if meta["check"] == "matched" else "未对平，请复核")
        if fields.get('expression') and fields.get('value_decimal') is not None:
            body = json.dumps(fields, ensure_ascii=False, indent=2)
            stage = 'calculated'
        source = source or identifier(calc.get('calculation_id'))
    elif state == 'source_bound_passage' or cited:
        body = passage or text(row.get('text'))
        if body:
            stage = 'read'
    elif value is not None and unit and (row.get('period_end') or row.get('accession') or row.get('metric_id')):
        kind, stage = 'financial', 'data'
        source = source or identifier(row.get('id'))
        doc = doc or identifier(mapping(row.get('original_lookup')).get('document_id'))
        fields = {k: scalar(row[k]) for k in ('entity_id','ticker','label','concept','metric_id','value',
                  'value_decimal','unit','period_start','period_end','fiscal_year','fiscal_period',
                  'form','accession','filed_at','revision') if scalar(row.get(k))}
        body = json.dumps(fields, ensure_ascii=False, indent=2)
    elif material and state != 'retrieval_candidate' and (doc or source):
        body = passage or text(row.get('text'))
        if body:
            stage = 'read'
    elif not (doc or source or label or state == 'retrieval_candidate'):
        return None
    if cited:
        stage = 'cited'
    if kind == 'document' and not (doc or source or body):
        kind = 'other'
    fallback = {'history':'历史研究', 'document':'资料原文', 'financial':'财务记录',
                'calculation':'计算记录', 'other':'检索候选'}
    title = label or scalar(row.get('company')) or doc or source or fallback[kind]
    return dict(kind=kind, stage=stage, title=title, version=version, source_id=source,
                document_id=doc, node_id=identifier(row.get('node_id') or locator.get('node_id')),
                period_start=scalar(row.get('period_start')), period_end=scalar(row.get('period_end')),
                unit=unit, value=value, publication_date=published, page=page, sha256=sha,
                source_offset=_number(row.get('offset',locator.get('character_start'))), characters=len(body) if body else 0,
                partial=bool(row.get('truncated') or row.get('more_text') or row.get('earlier_text_omitted')
                             or (kind != 'calculation' and body and (row.get('next_offset') is not None
                                 or (_number(row.get('captured_characters')) or 0) > len(body)))),
                accession=scalar(row.get('accession')), entity_id=identifier(row.get('entity_id')),
                record_id=identifier(row.get('id')) if kind=='financial' else None,
                history_kind=identifier(row.get('history_kind') or row.get('kind')) if history else None,
                _text=body, _reference=ref, public_url=_publisher(row, doc, body, locator))


_READERS = frozenset({
    'read_research_archive', 'read_company_library', 'read_source_document', 'read_task_material', 'list_task_materials',
    'read_public_source', 'query_financial_data', 'query_company_financial_facts',
    'calculate_research_metric', 'read_research_history', 'read_project_history',
    'find_related_research', 'query_public_data', 'read_market_prices', 'read_legislation',
    'read_regional_disclosures', 'read_daily_market_observations', 'read_market_expectations',
})
_HISTORY = {'read_research_history', 'read_project_history', 'find_related_research'}


def _items(payload, tool, operation):
    # Known receipt envelopes only. A preview, proposal or readback argument is not a read.
    result = []
    body = mapping(payload)
    raw = rows(payload) if isinstance(payload, list) else rows(body.get('items')) if 'items' in body else [body]
    if tool == 'read_research_archive':
        # Directory previews and a key alone grant no access to a citation.
        record = mapping(body.get('record'))
        read = mapping(body.get('item'))
        loc = mapping(read.get('source_locator'))
        if (operation != 'read' or not read.get('passage_id') or not record.get('key') or loc.get('project_archive_key') != record['key']
                or body.get('source_id') != read.get('passage_id') or not read.get('writer_citable')
                or read.get('result_state') != 'source_bound_passage'):
            return []
        raw = [read]
    for row in raw:
        h = mapping(row.get('history')) if row.get('source_space') == 'history' else {}
        entry = item(h or row, history=bool(h) or tool in _HISTORY,
                     material=tool == 'read_task_material' and operation == 'read')
        if entry:
            result.append(entry)
    lookup = mapping(mapping(body.get('question_history_lookup')).get('result'))
    for row in rows(lookup.get('items')):
        entry = item(row, history=True)
        if entry:
            result.append(entry)
    return result


def action(tool, operation, status, items, *, call_id=None, task_id=None, run_id=None,
           message_id=None, attempt=None, at=None):
    return dict(tool=identifier(tool) or 'tool', operation=identifier(operation), status=status,
                run_id=uuid_text(run_id), call_id=identifier(call_id), task_id=identifier(task_id),
                message_id=identifier(message_id), recorded_at=at, items=items, _attempt=identifier(attempt))


def _payload(message):
    value = message.get('content')
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            value = None
    if isinstance(value, list) and len(value)==1 and mapping(value[0]).get('type')=='text':
        return _payload({'content':value[0].get('text')})
    return value if isinstance(value, (dict,list)) else {}


def project_reads(body):
    """Rebuild only known, same-workspace links from the saved read receipt."""
    from urllib.parse import urlencode
    project = uuid_text(body.get("project_id"))
    if not project or body.get("operation") != "read":
        return []
    result = []
    seen = set()
    for raw in rows(body.get("items")) + rows(body.get("calculation_inputs")):
        row = mapping(raw)
        key, rev = uuid_text(row.get("id")), row.get("revision")
        kind = row.get("kind")
        if kind in ("sec", "external", "formula", "assumption"):
            kind = "field"
        if not key or type(rev) is not int or rev < 1 or kind not in ("item","model","question","field"):
            continue
        if (kind,key,rev) in seen:
            continue
        seen.add((kind,key,rev))
        view = dict(item="work",model="scenarios",question="network",field="database")[kind]
        args = {"project":project, "view":view, kind:key, "revision":rev}
        if kind == "item" and row.get("url") == "/workspace/projects?" + urlencode(
                {"project":project, "view":"network", "document":key}):
            args = {"project":project,"view":"network","document":key}
        result.append(dict(project=project, kind=kind, title=scalar(row.get("title")) or "项目记录",
                           revision=rev, url="/workspace/projects?"+urlencode(args)))
    return result


def public_receipt(name, call, message, status):
    """Small display projection only. Never persist prompts, arbitrary args or raw failures."""
    books = {"find_model_workbooks", "inspect_model_workbook", "diagnose_model_workbook", "backtest_model_copy"}
    readers = {"read_statement_rows", "read_company_library", "read_public_source", "query_financial_data",
               "read_source_document", "search_project_assets", "read_project_asset", "calculate_research_metric",
               "find_related_research", "read_research_history", "read_project_history", "discover_source_tools"}
    if name not in books | readers or mapping(call).get("name") != name:
        return {}
    args = mapping(call.get("args"))
    q = mapping(args.get("request")) or args
    inputs, outputs = {}, {}
    def field(dest, label, raw, limit=140):
        value = scalar(raw, limit + 1)
        if not value or len(value) > limit or re.search(
            r"(?i)(?:[\x00-\x1f]|://|[/\\]{2}|[a-z]:\\|(?:token|bearer|password|secret|api[-_]?key|cookie|authorization)\b|sk-[a-z0-9_-]{10}|<|>)", value
        ):
            return
        dest[label] = value
    for key, label in (("ticker","证券代码"),("entity","主体"),("operation","操作"),("period","期间"),
                       ("as_of","信息截止日"),("query","检索词"),("form","报表类型"),("limit","条数上限"),
                       ("offset","起始位置"),("revision","版本")):
        field(inputs, label, q.get(key))
    if name in books:
        for key, label in (("sheet","工作表"),("start","首格"),("end","末格"),("periods","回看期数"),
                           ("actual","实际值首格"),("driver","驱动项"),("unit","单位"),("target_label","目标")):
            field(inputs, label, q.get(key))
        formula = q.get("replacement")
        if isinstance(formula,str) and re.fullmatch(r"=[A-Za-z0-9$(),.:+*/% ^-]{1,599}",formula):
            field(inputs,"首期替代公式",formula,600)
        cells = q.get("cells")
        if isinstance(cells,list):
            field(inputs,"读取单元格","、".join(k for k in cells[:36] if isinstance(k,str) and re.fullmatch(r"[A-Z]{1,4}\d{1,5}",k)),360)
        if status == "completed":
            data = mapping(_payload(message))
            if isinstance(data.get("workbooks"),list):
                outputs["找到工作簿"] = str(len(data["workbooks"])) + " 份"
                for i, book in enumerate(data["workbooks"][:4],1):
                    field(outputs, f"工作簿 {i}",mapping(book).get("title"))
            dx = mapping(data.get("diagnosis"))
            field(outputs,"目标",dx.get("target"))
            field(outputs,"实际值公式",dx.get("actual_formula"))
            dates=dx.get("periods")
            if isinstance(dates,list) and dates:
                field(outputs,"首期",dates[0])
                field(outputs,"末期",dates[-1])
            if isinstance(data.get("cells"),list):
                outputs["返回单元格"] = str(len(data["cells"])) + " 个"
                for cell in data["cells"][:8]:
                    key=mapping(cell).get("cell")
                    if isinstance(key,str) and re.fullmatch(r"[A-Z]{1,4}\d{1,5}",key):
                        field(outputs,key,cell.get("value"))
            field(outputs,"回测期数",data.get("periods"))
            field(outputs,"单位",data.get("unit"))
            for k, label in (("baseline","原方案"),("proposed","候选")):
                field(outputs,label+" MAE",mapping(data.get(k)).get("mae"))
                field(outputs,label+" RMSE",mapping(data.get(k)).get("rmse"))
            field(outputs,"副本版本",mapping(data.get("copy")).get("revision"))
        elif status=="failed":
            text=message.get("content")
            match=re.fullmatch(r"未保存副本，请核对：([A-Z]{1,4}\d{1,5}) 引用了当期或未来值 ([A-Z]{1,4}\d{1,5})", text) if isinstance(text,str) else None
            if match:
                outputs["未保存副本"] = f"{match[1]} 引用了当期或未来值 {match[2]}。预测只能使用此前已知的数据。"
    return {"parameters":inputs,"result_fields":outputs} if inputs or outputs else {}


def chat_action(message, call=None, *, run_id=None):
    name = identifier(message.get('name')) or identifier(mapping(call).get('name'))
    payload = _payload(message) if name in _READERS or name == "read_project_asset" else {}
    args = mapping(mapping(call).get('args'))
    op = mapping(payload).get('operation') or mapping(args.get('request')).get('operation') or args.get('operation')
    status = {'success':'completed','error':'failed'}.get(message.get('status','success'), 'unknown')
    items = _items(payload, name, op) if status == 'completed' and name in _READERS else []
    summary = {}
    if status == 'completed' and name == 'read_project_asset':
        summary["project_reads"] = project_reads(mapping(payload))
    if status == 'completed' and name == 'calculate_research_metric':
        from sec_agent.research_foundation.period_calculations import public_summary
        summary = public_summary(mapping(payload))
        summary.pop('operation', None)
    summary.update(public_receipt(name,call,message,status))
    capture=mapping(mapping(message.get("artifact")).get("project_capture"))
    if status=="completed" and capture:
        summary["project_capture"]={k:capture[k] for k in ("added","duplicate","review","blocked","files","failed")
                                    if type(capture.get(k)) is int and capture[k]>=0}
    return action(name, op, status, items, run_id=run_id, call_id=message.get('tool_call_id'),
                  message_id=message.get('id')) | summary


def conversation(messages):
    result, calls = [], {}
    question=None
    for m in rows(messages):
        role = m.get('type') or m.get('role')
        if role in ('human','user'):
            question=identifier(m.get('id'))
            calls={}
        if role in ('ai','assistant'):
            calls = {c.get('id'):c for c in rows(m.get('tool_calls')) if isinstance(c.get('id'),str)}
        if role == 'tool':
            call = calls.get(identifier(m.get('tool_call_id')))
            entry=chat_action(m,call)
            if question and call:
                entry['request_message_id']=question
            result.append(entry)
    return result


def _research_run(invocation):
    prefix = 'invocation:research-session:'
    return uuid_text(invocation[len(prefix):]) if isinstance(invocation,str) and invocation.startswith(prefix) else None


def _calls(notebook, paper):
    """Join only via the executor's exact attempt identity. Never zip lists or guess by arguments."""
    from .specialist_graph import _action_attempt_id, _validate_action, SpecialistAgenticGraphError
    result = {}
    for record in rows(notebook.get('model_turn_records')):
        decision = mapping(record.get('action'))
        turn = record.get('turn_index')
        invocation = mapping(paper.get('model_turn_invocations')).get(str(turn), notebook.get('run_invocation_id'))
        for call in rows(decision.get('tool_calls')):
            try:
                choice = _validate_action(call['args'])
                key = _action_attempt_id(dict(run_invocation_id=invocation, agent_id=notebook['agent_id']),
                    notebook=SimpleNamespace(task_id=notebook['task_id']), action=choice, turn_index=turn)
            except (KeyError, ValueError, TypeError, SpecialistAgenticGraphError):
                continue
            # Ambiguous duplicates keep their evidence, without an invented call link.
            result[key] = None if key in result else (call, invocation)
    return result


def observation(row, *, call=None, task_id=None, run_id=None):
    call = mapping(call)
    args = mapping(call.get('args'))
    op = mapping(args.get('selection')).get('operation')
    status = {'success':'completed','empty':'completed','denied':'failed',
              'tool_failure':'failed'}.get(row.get('status'),'unknown')
    items = _items(row.get('content'), call.get('name'), op) if status=='completed' and not row.get('failure') else []
    summary = {}
    if status == 'completed':
        from sec_agent.research_foundation.period_calculations import public_summary
        for entry in rows(row.get('content')):
            summary = public_summary(mapping(mapping(entry).get('table_summary')))
            if summary:
                op = summary.pop('operation', None) or op
                break
    return action(call.get('name') or row.get('kind'), op, status, items, task_id=task_id, run_id=run_id,
                  call_id=call.get('id'), attempt=row.get('action_attempt_id')) | summary


def research(values):
    result, seen = [], set()
    papers = rows(values.get('case_papers')) + [mapping(x.get('agent_state')) for x in rows(values.get('research_failed_workpapers'))]
    for paper in papers:
        notebook = mapping(paper.get('notebook'))
        calls = _calls(notebook, paper) if notebook.get('model_turn_records') else {}
        for obj in rows(notebook.get('observations')):
            attempt = identifier(obj.get('action_attempt_id'))
            key = (attempt, digest(obj))
            if attempt and key in seen:
                continue
            seen.add(key)
            call, invocation = calls.get(attempt) or (None, None)
            result.append(observation(obj, call=call, task_id=notebook.get('task_id'),
                                      run_id=_research_run(invocation)))
    return result


# Positions are Unicode code point offsets into the original field, never rendered HTML.
_MARK = re.compile(r'(?ms)^[ \t]*(?:~~~[^\n]*\n.*?^~~~[^\n]*|\x60\x60\x60[^\n]*\n.*?^\x60\x60\x60[^\n]*)|\x60[^\x60\n]*\x60|(?<![\\!])\[(?P<key>[\w.:@+\-]+)\](?!\()')


def _marks(field, body, message=None):
    for m in _MARK.finditer(text(body) or ''):
        if m.group('key'):
            yield dict(citation_id=m.group('key'), field=field, message_id=message,
                       start=m.start(), end=m.end(), marker=m.group(0))


def report_links(report):
    result = []
    for field in ('title','narrative_markdown'):
        for link in _marks(field, report.get(field)):
            citation = mapping(mapping(report.get('citations')).get(link['citation_id']))
            if not citation:
                continue
            claim = mapping(citation.get('claim'))
            quotes = mapping(claim.get('citation_quotes'))
            sources = []
            for source in rows(citation.get('sources')):
                entry = item(source, cited=True)
                matching = quotes.get(source.get('source_id'))
                entry['quotes'] = [s for s in matching if text(s)] if isinstance(matching,list) else []
                sources.append(entry)
            result.append(dict(link, claim=scalar(claim.get('statement'),4000), sources=sources))
    return result


def compact_marker(call_id, entry):
    """A local alias, never a new permission or financial source ID."""
    if not call_id or not entry.get('_text') or entry.get('stage') not in ('read','calculated','data'):
        return None
    return 'ref.'+digest([call_id,entry.get('document_id'),entry.get('source_id'),
                          entry.get('source_offset'),entry.get('_text')])[:12]


def citation_index(messages):
    """Use the same visible receipt as the reader, not a hidden provider artifact."""
    result={}
    for msg in messages:
        if getattr(msg,'type','')!='tool' or getattr(msg,'status','')!='success':
            continue
        if msg.name not in ('read_public_source','read_research_archive','read_company_library',
                            'read_source_document','calculate_research_metric'):
            continue
        rec=chat_action(dict(name=msg.name,content=msg.content,tool_call_id=msg.tool_call_id))
        for entry in rec['items']:
            key=compact_marker(msg.tool_call_id, entry)
            if key:
                result[key]=entry
    return result


def chat_links(messages, actions):
    # Plain links, overlapping passages and similarly worded claims are not enough.
    # Bind an exact bracketed source ID only to a unique, already returned receipt.
    available, result = {}, []
    by_call = {}
    for a in actions:
        if a.get('call_id'):
            by_call.setdefault(a['call_id'], []).append(a)
    for m in rows(messages):
        role = m.get('type') or m.get('role')
        if role == 'tool':
            linked = by_call.get(m.get('tool_call_id'), [])
            if len(linked)==1:
                for entry in linked[0]['items']:
                    short = compact_marker(m.get('tool_call_id'), entry)
                    if short:
                        available.setdefault(short,{})[digest(entry)] = entry
                    key = entry.get('source_id')
                    if key and entry.get('_text'):
                        available.setdefault(key,{})[digest(entry)] = entry
        elif role in ('ai','assistant') and not m.get('tool_calls') and m.get('id'):
            body=m.get('content')
            if isinstance(body,list):
                body='\n'.join(p['text'] for p in rows(body) if p.get('type')=='text' and text(p.get('text')))
            for link in _marks('content',body,identifier(m['id'])):
                choices = available.get(link['citation_id'],{})
                if len(choices)==1:
                    result.append(dict(link,claim=None,sources=[dict(next(iter(choices.values())),stage='cited',quotes=[])]))
    return result
