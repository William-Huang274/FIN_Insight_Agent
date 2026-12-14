"""Persist completed tool results before the enclosing parallel task exits.

LangGraph owns the receipts, namespace and retry boundary. No secondary tool
cache, automatic retry, audit-log reconstruction or cross-task reuse is added.
Outer grant/access middleware still runs when a native receipt is reused.
"""
from contextvars import ContextVar
from hashlib import sha256
import json

from langchain.agents.middleware import AgentMiddleware
from langgraph.func import task


tool_result_reused = ContextVar('native_tool_result_reused', default=False)


def _shape(request):
    """Only lossless normalizations on registered read tools. Never rewrite mutations."""
    call=request.tool_call
    args=call.get("args")
    name=call.get("name","")
    if (not isinstance(args,dict) or not args or
        not (name.startswith(("read_","query_","search_","find_","list_","browse_","inspect_","diagnose_"))
             or name=="calculate_research_metric")):
        return request
    if name in {"read_public_source","query_official_research_data"}:
        from .filing_scope import _public_call
        return _public_call(request)
    schema=getattr(getattr(request,"tool",None),"tool_call_schema",None)
    fields=getattr(schema,"model_fields",{})
    if set(fields)=={"request"} and "request" not in args:
        candidate={"request":args}
    elif "request" not in fields and set(args)=={"request"} and isinstance(args["request"],dict):
        candidate=args["request"]
        if not fields or not candidate.keys()<=fields.keys():
            return request
    else:
        return request
    try:
        parsed=schema.model_validate(candidate)
        if set(fields)=={"request"}:
            inner=getattr(parsed,"request",None)
            if not args.keys()<=getattr(type(inner),"model_fields",{}).keys():
                return request
    except (ValueError,TypeError,AttributeError):
        return request
    return request.override(tool_call={**call,"args":candidate})


def _failure_kind(message):
    if getattr(message,"status",None)!="error":
        return
    txt=message.text
    try:
        payload=json.loads(txt)
    except ValueError:
        payload={}
    code=payload.get("code","") if isinstance(payload,dict) else ""
    if "unknown_or_forward_input:" in txt or code=="formula_reference_error":
        return ("formula",None)
    if isinstance(code,str) and code.startswith("source_id_not_observed"):
        return ("source",str(payload.get("source_id","")))
    if isinstance(code,str) and code.startswith(("numeric_literal","compound_amount","operand_quote")):
        return ("literal",str(payload.get("operand","")))
    if any(t in txt for t in ("Error invoking tool", "Field required","No request wrapper","Extra inputs")):
        return ("shape",None)


def repeated_failures(messages):
    """Only terminal parameter mistakes since the last new evidence in this turn."""
    from langchain_core.messages import HumanMessage, ToolMessage
    counts={}
    for msg in reversed(messages):
        if isinstance(msg,HumanMessage):
            break
        if not isinstance(msg,ToolMessage):
            continue
        if msg.status=="success":
            break
        kind=_failure_kind(msg)
        if kind:
            key=(msg.name,kind)
            counts[key]=counts.get(key,0)+1
    return {name for (name,_),count in counts.items() if name and count>=2}


def _guard_model(request):
    from langchain_core.messages import SystemMessage
    if getattr(request,"tool_choice",None) not in (None,"auto") or not getattr(request,"tools",None):
        return request
    blocked=repeated_failures(request.state.get("messages",[]))
    tools=[t for t in request.tools if getattr(t,"name",None) not in blocked]
    if len(tools)==len(request.tools):
        return request
    content=request.system_message.content if request.system_message else ""
    blocks=list(content) if isinstance(content,list) else [dict(type="text",text=content)]
    blocks.append(dict(type="text",text="相同参数或来源校验连续失败，暂时停用对应工具。先取得新的原文证据、可计算单元格或改用其他已授权入口。若无可行路径，保留已核实部分并列出具体缺项。"))
    return request.override(tools=tools,system_message=SystemMessage(content=blocks))


def _correct_receipt(request,result):
    from langchain_core.messages import ToolMessage
    if (not isinstance(result,ToolMessage) or result.name!="calculate_research_metric"
            or not (kind:=_failure_kind(result))):
        return result
    if kind[0]=="formula":
        import ast
        args=request.tool_call.get("args",{})
        args=args.get("request",args)
        functions=set()
        for row in (args.get("rows") or []) if isinstance(args,dict) else []:
            if not isinstance(row,dict) or not isinstance(row.get("expression"),str):
                continue
            try:
                tree=ast.parse(row["expression"][:1000],mode="eval")
            except (SyntaxError,ValueError,RecursionError):
                continue
            functions.update(n.func.id[:30] for n in ast.walk(tree) if isinstance(n,ast.Call)
                             and isinstance(n.func,ast.Name))
        body=dict(code="formula_reference_error",calculation_executed=False,
                  original=result.text[:240],unsupported_functions=sorted(functions)[:8],
                  next_step=("只支持四则运算，不能套用表格函数。工作簿问题请读已有诊断值及版本，"
                             "或使用已授权的工作簿计算入口。无法复算时明确说明，切勿用其他公式代替。"
                             if functions else "仅引用本批 inputs 的键或前面已完成的行键，检查拼写和顺序。"))
        return result.model_copy(update={"content":json.dumps(body,ensure_ascii=False)})
    if kind[0]!="source":
        return result
    import re
    if not re.fullmatch(r"[0-9a-fA-F-]{36}",kind[1]):
        return result
    history=request.state.get("messages",[])
    if not any(isinstance(m,ToolMessage) and m.status=="success" and
               m.name in ("find_model_workbooks","inspect_model_workbook","diagnose_model_workbook")
               and kind[1] in m.text for m in history):
        return result
    body=json.loads(result.text)
    body.pop("readback",None)
    body.update(feedback_kind="workbook_reference_not_operand",calculation_executed=False,
                next_step="工作簿编号只标识文件，不是计算来源。请用已授权工具回读带版本、工作表和单元格位置的可计算来源。没有来源时请直接引用工作簿诊断已返回的值，列明无法重算，不要重复提交同一编号。")
    return result.model_copy(update={"content":json.dumps(body,ensure_ascii=False)})


class NativeToolResultMiddleware(AgentMiddleware):
    def wrap_tool_call(self, request, handler):
        identity = sha256(json.dumps(request.tool_call, sort_keys=True,
            ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        executed = False

        @task(name='execute_admitted_tool', retry_policy=())
        def execute_admitted_tool(proposal):
            nonlocal executed
            executed = True
            from langchain_core.messages import ToolMessage
            normalized=_shape(request)
            result=normalized if isinstance(normalized,ToolMessage) else handler(normalized)
            return {'identity': identity, 'result': _correct_receipt(request,result)}

        saved = execute_admitted_tool(request.tool_call).result()
        if saved['identity'] != identity:
            raise ValueError('native_tool_receipt_proposal_mismatch')
        tool_result_reused.set(not executed)
        return saved['result']

    async def awrap_tool_call(self, request, handler):
        identity = sha256(json.dumps(request.tool_call, sort_keys=True,
            ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        executed = False

        @task(name='execute_admitted_tool', retry_policy=())
        async def execute_admitted_tool(proposal):
            nonlocal executed
            executed = True
            from langchain_core.messages import ToolMessage
            normalized=_shape(request)
            result=normalized if isinstance(normalized,ToolMessage) else await handler(normalized)
            return {'identity': identity, 'result': _correct_receipt(request,result)}

        saved = await execute_admitted_tool(request.tool_call)
        if saved['identity'] != identity:
            raise ValueError('native_tool_receipt_proposal_mismatch')
        tool_result_reused.set(not executed)
        return saved['result']
