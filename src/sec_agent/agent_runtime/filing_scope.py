"""Turn-local source limits for explicitly single, dated financial reports."""
from datetime import date
import json
import re
from urllib.parse import urlsplit

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, ToolMessage


_ONLY = re.compile(r"只(?:看|用|查|根据|依据|参考|允许使用)|仅(?:看|用|查|根据|依据|限于?|参考|使用)|"
                   r"\b(?:only|solely|exclusively)\b", re.I)
_FORM = re.compile(r"季报|季度报告|年报|年度报告|半年报|中期报告|10[-‑ ]?[qk]\b|20[-‑ ]?f\b|"
                   r"(?:quarterly|annual|interim) report", re.I)
_DATE = re.compile(r"(?<!\d)(20\d\d)\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})(?!\d)\s*日?")
_SEC_NAME = re.compile(r"[-_](20\d\d)(\d\d)(\d\d)\.html?$", re.I)
_TOOLS = {"read_company_library", "read_public_source"}


def requested_end(question):
    """Do not lock comparisons, publication cutoffs or an ambiguous period."""
    if not question or not _ONLY.search(question):
        return None
    if re.search(r"多份|两份|两家|两期|两季|历年|各年|各季|各期|分别查|filings\b|reports\b", question, re.I):
        return None
    clauses = re.split(r"[。；;\n!?！？]", question)
    ends = set()
    for clause in clauses:
        if not (_ONLY.search(clause) and _FORM.search(clause)):
            continue
        if len(_FORM.findall(clause)) > 1 or re.search(r"几份|和其他|对比两", clause):
            continue
        for m in _DATE.finditer(clause):
            if re.match(r"\s*(?:前|以前|之前|发布|披露|公告|提交|申报|可得|可见)", clause[m.end():]):
                return None
            if not re.search(r"截至|截止|期末|报告期|财季|ended|ending|period end", clause, re.I):
                continue
            try:
                ends.add(date(*map(int, m.groups())).isoformat())
            except ValueError:
                return None
    return next(iter(ends)) if len(ends) == 1 else None


def _period(item):
    reported = re.search(r"(?:report date|period end|报告期末?)\s*[:：]?\s*(20\d\d-\d\d-\d\d)",
                         str(item.get("title", "")), re.I)
    if reported:
        return reported[1]
    try:
        url = urlsplit(str(item.get("source_url") or ""))
    except ValueError:
        return None
    if url.hostname in ("www.sec.gov", "sec.gov") and "/edgar/data/" in url.path.lower():
        match = _SEC_NAME.search(url.path)
        if match:
            return "-".join(match.groups())
    return None


def _identity(item):
    return item.get("source_url") or item.get("document_id")


def single_filing(messages):
    for index in range(len(messages)-1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            break
    else:
        return None
    end = requested_end(messages[index].text)
    if not end:
        return None
    for msg in messages[index+1:]:
        if (isinstance(msg, ToolMessage) and msg.name in _TOOLS and msg.status == "success"
                and isinstance(msg.artifact, dict)):
            for item in msg.artifact.get("items") or ():
                if (isinstance(item, dict) and item.get("result_state") == "source_bound_passage"
                        and item.get("writer_citable") is True and item.get("document_id")
                        and _period(item) == end):
                    return end, msg.name, item
    return end, None, None


def scoped_inputs(messages, observed):
    """Apply the same boundary to row handles and transitive CALC inputs."""
    scope = single_filing(messages)
    if not scope:
        return observed
    end, _, original = scope
    admitted = {}
    for key, value in observed.items():
        if value.get("result_state") == "source_bound_passage":
            if (_period(value) == end and (not original or _identity(value) == _identity(original))):
                admitted[key] = value
        elif value.get("result_state") == "non_authoritative_metric":
            operands = value.get("operands") or {}
            if operands and all(isinstance(op, dict) and op.get("source_id") in admitted
                                for op in operands.values()):
                admitted[key] = value
    return admitted


def _prior_reads(messages, snapshot):
    if not snapshot:
        return
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            break
        if (not isinstance(msg, ToolMessage) or msg.name != "read_company_library"
                or msg.status != "success" or not isinstance(msg.artifact, dict)
                or msg.artifact.get("source_snapshot_sha256") != snapshot):
            continue
        for item in msg.artifact.get("items") or ():
            if (isinstance(item, dict) and item.get("writer_citable") is True and item.get("passage")
                    and item.get("result_state") == "source_bound_passage" and item.get("passage_id")):
                yield item


def _read_view(message, messages, start=None):
    """Only compact the model view. Authorization and exact original receipts stay intact."""
    if not isinstance(message, ToolMessage) or message.status != "success":
        return message
    body = message.artifact
    if not isinstance(body, dict) or body.get("operation") != "read":
        return message
    previous = list(_prior_reads(messages, body.get("source_snapshot_sha256")))
    changed = False
    items = []
    for item in body.get("items") or ():
        items.append(item)
        if not isinstance(item, dict) or not item.get("writer_citable") or not item.get("document_id"):
            continue
        text = item.get("passage") or ""
        if not text or not item.get("node_id"):
            continue
        # A display offset addresses the requested node only, never its separately
        # cited continuation. An explicit rewind also reopens the requested node only.
        offset = None if item.get("continues_node") else start
        skip, ref = offset or 0, None
        if offset is None:
            parent = item.get("parent_node_id") or item["node_id"]
            for old in previous:
                if (old.get("document_id") != item["document_id"]
                        or old.get("source_url") != item.get("source_url")
                        or (old.get("parent_node_id") or old.get("node_id")) != parent):
                    continue
                prior = old["passage"]
                size = 0
                if item["node_id"] == old.get("node_id") and text == prior:
                    size = len(text)
                elif (old.get("parent_node_id") == item["node_id"] and old.get("source_char_start") == 0
                      and text.startswith(prior)):
                    size = len(prior)
                elif (item.get("parent_node_id") == old.get("node_id")
                      and isinstance(item.get("source_char_start"), int)
                      and prior.startswith(text, item["source_char_start"])):
                    size = len(text)
                if size > skip:
                    skip, ref = size, old["passage_id"]
        if skip:
            changed = True
            items[-1] = {**item, "passage": text[skip:], "visible_from": min(skip,len(text)),
                         "original_length": len(text), "earlier_passage": ref,
                         "read_status": ("continuation" if skip < len(text) else
                                         "already_read" if ref else "end_of_node")}
    if not changed:
        return message
    view = {**body, "items":items, "read_guidance":
            "Only the new text is displayed. Earlier citations remain valid. "
            "Use read_statement_rows for numbers, character_offset=0 for a deliberate full reread."}
    return message.model_copy(update={"content":json.dumps(view, ensure_ascii=False, separators=(",",":"))})


def _public_call(request):
    """Accept one unambiguous envelope. Never guess operations, merge scopes or drop filters."""
    call=request.tool_call
    name=call["name"]
    args=call.get("args") or {}
    if name not in {"read_public_source","query_official_research_data"} or not isinstance(args,dict):
        return request
    if 'request' not in args and not (name=='read_public_source' and 'engine' in args):
        return request
    params=dict(args)
    error=False
    if 'request' in params:
        if len(params)!=1 or not isinstance(params['request'],dict):
            error=True
        else:
            params=dict(params['request'])
    if name=='read_public_source' and 'engine' in params:
        if 'search_backend' in params and params['engine']!=params['search_backend']:
            error=True
        else:
            params['search_backend']=params.pop('engine')
    tool=getattr(request,'tool',None)
    schema=getattr(tool,'tool_call_schema',None)
    fields=getattr(schema,'model_fields',None)
    if fields is None:
        return request
    required='operation' if name=='read_public_source' else 'source'
    if name=='read_public_source' and params.get('operation') not in ('search','read'):
        error=True
    if error or required not in params or not params.keys()<=fields.keys():
        guidance=('For web search pass operation="search", query and optionally search_backend '
                  'at the top level. For reading use operation="read" and document_id.'
                  if name=='read_public_source' else 'Pass source, identifier and period at the top level.')
        return ToolMessage(name=name,tool_call_id=call['id'],status='error',
                           content=guidance+' No request wrapper. Remove unsupported or conflicting keys. '
                           'No network call was made. Do not repeat the same shape.')
    return request.override(tool_call={**call,"args":params})


class SingleFiling(AgentMiddleware):
    """Keep discovery open until a matching original has actually been read."""

    async def awrap_tool_call(self, request, handler):
        request = _public_call(request)
        if isinstance(request, ToolMessage):
            return request
        call = request.tool_call
        name = call["name"]
        from .source_toolkit import CAPABILITIES
        if name not in _TOOLS | {"query_financial_data"} and name not in CAPABILITIES:
            return await handler(request)
        messages = request.state.get("messages", [])
        scope = single_filing(messages)
        end, reader, original = scope or (None, None, None)
        args = call.get("args") or {}
        selection = args.get("request")
        if name == "read_company_library" and isinstance(selection, dict) and "as_of" in selection:
            cutoff = selection["as_of"]
            if "as_of" in args and args["as_of"] != cutoff:
                return ToolMessage(name=name, tool_call_id=call["id"], status="error",
                                   content="conflicting_as_of: 两处披露截止日期不一致。请核实后只填外层 as_of。")
            selection = {k:v for k,v in selection.items() if k != "as_of"}
            args = {**args, "as_of":cutoff, "request":selection}
            call = {**call, "args":args}
            request = request.override(tool_call=call)
        query = args.get("request") or args
        doc = query.get("document_id") if isinstance(query, dict) else None
        start = None
        if (name == "read_company_library" and isinstance(query, dict) and query.get("operation") == "read"
                and query.get("source_space", "library") == "library" and query.get("node_id")
                and not query.get("offset") and type(query.get("character_offset")) is int
                and query["character_offset"] >= 0):
            # A library read returns an immutable complete node. Apply the requested
            # display offset after a fresh, authorized read, not as a row offset.
            start = query["character_offset"]
            if start:
                request = request.override(tool_call={**call,"args":{**args,
                    "request":{**query,"character_offset":0}}})

        def blocked(text):
            return ToolMessage(name=name, tool_call_id=call["id"], status="error",
                               content=f"single_filing_scope {end}。{text}")

        if scope and name in CAPABILITIES and name not in _TOOLS:
            return blocked("用户限定单份报告。请用原件读取工具定位并核对该份报告，不能用其他接口的数据替代。")
        if original and (reader != name or doc != original["document_id"]):
            return blocked(f"用户限定单份报告。仅可续读 {reader} document_id={original['document_id']}。"
                           "只用该表同一截止日的累计与单季列相减推算前段可加流量，保留原始操作数。"
                           "不要另查其他报告做交叉核对。若不足，说明缺项。")
        if scope and not original and name == "read_company_library" and args.get("as_of") == end:
            return blocked("as_of 是可见披露截止日，报告期末不等于披露日。"
                           "遵守用户规定的可见日期，无额外截止限制时用今天查询，再按报告期选原件。")
        result = await handler(request)
        if (scope and isinstance(result, ToolMessage) and result.status == "success"
                and isinstance(result.artifact, dict)):
            for item in result.artifact.get("items") or ():
                if not isinstance(item, dict) or item.get("result_state") != "source_bound_passage":
                    continue
                if (_period(item) not in (None, end)
                        or original and _identity(item) != _identity(original)):
                    return blocked("回读结果含其他报告。请按报告期选定单份原件及 document_id，再在该件内搜索。")
        return _read_view(result, messages, start) if name == "read_company_library" else result
