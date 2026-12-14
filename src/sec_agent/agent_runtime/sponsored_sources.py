"""Read the project's authorized history through the workbench's narrow loopback route."""
import asyncio
from datetime import datetime, timezone, date
import json
import os
import time

import httpx

from .project_sponsorship import encoded, sign

PATH = '/internal/fin-private-project/read'
_local_check = None


def install_local_check(check):
    # The BFF may be checking inherited dependencies during an HTTP request.
    # Never synchronously call its own ASGI event loop in that case.
    global _local_check
    _local_check = check


def _call(body):
    payload = encoded(dict(body=body, issued=int(time.time())))
    url = 'http://127.0.0.1:' + str(int(os.getenv('FINSIGHT_WORKBENCH_INTERNAL_PORT', '8765'))) + PATH
    headers = {'X-Fin-Project': sign(b'read', payload, os.environ), 'Content-Type': 'application/json'}
    try:
        # One recheck may include project membership and several pages of
        # execution bindings. Keep it bounded and fail closed on any timeout.
        with httpx.Client(timeout=httpx.Timeout(180 if body['action'] == 'query' else 90, connect=3),
                          trust_env=False, follow_redirects=False) as client:
            result = client.post(url, content=payload, headers=headers)
            result.raise_for_status()
            return result.json()
    except (httpx.HTTPError, ValueError):
        raise ValueError('项目研究暂不可读，请核实成员权限、历史版本和工作台连接。') from None


def check_access(scope, dependencies=()):
    body = dict(action='check', scope=scope, dependencies=list(dependencies))
    response = _local_check(body) if _local_check else _call(body)
    if response.get('allowed') is not True:
        raise ValueError('project_history_authority_missing')


def check_many(checks):
    # Keep individual signatures, time bounds and execution bindings intact.
    if len(checks)==1:
        return check_access(checks[0]["scope"],checks[0]["dependencies"])
    for start in range(0,len(checks),64):
        batch=checks[start:start+64]
        body=dict(action="check_many",checks=batch)
        if len(encoded(body))>1900000:
            for item in batch:
                check_access(item["scope"],item["dependencies"])
            continue
        response=_local_check(body) if _local_check else _call(body)
        if response.get("allowed") is not True:
            raise ValueError("project_history_authority_missing")


async def project_history(request, *, scope, thread_id, owner, root, as_of=None):
    from sec_agent.research_foundation.project_asset_access import remember_history_sources, require_task_assets
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
    from .personal_history import HistoryRequest

    if not scope or scope['thread_id'] != str(thread_id) or scope['owner_id'] != owner:
        raise ValueError('当前会话没有此项目的历史读取授权。')
    query = HistoryRequest.model_validate(request).model_dump()
    ceiling = scope['as_of'] or datetime.now(timezone.utc).date().isoformat()
    # Both the caller and a copied read request can restrict the window.
    query['as_of'] = min(date.fromisoformat(d).isoformat()
                         for d in (ceiling, as_of, query.get('as_of')) if d)
    result = await asyncio.to_thread(_call, dict(action='query', scope=scope, request=query))
    deps = result.pop('dependencies')
    if not isinstance(deps, list) or (result['items'] and not deps):
        raise ValueError('project_history_dependencies_missing')
    if deps:
        def remember():
            store = TaskAttachmentStore(root)
            remember_history_sources(store, str(thread_id), [
                dict(asset_kind='sponsored_history', scope=scope, dependencies=deps)])
            require_task_assets(store, str(thread_id))
        await asyncio.to_thread(remember)
    # Explain the applied filter even on an empty page. Do not probe later versions
    # or disclose whether they exist outside the requested window.
    result['history_as_of'] = query['as_of']
    detail = (f"项目历史按 {query['as_of']} 截止。原研究的资料截止日和所读版本的更新时间"
              "都须在此日或之前。核对财报时，另按披露日期查原件。")
    if not result['items'] and as_of and query['as_of'] < ceiling:
        detail += ("本次筛选没有匹配。若用户只限定披露日期并希望找今天能读到的旧稿，"
                   "查项目历史时可省略单独的日期筛选。若要还原当时已知信息，保持原截止日。")
    if not result['items'] and query['operation'] == 'search' and query['query']:
        detail += "可用原题短语或空查询浏览同项目目录。"
    result['notice'] = ' '.join(x for x in (result.get('notice'), detail) if x)
    return result


def project_history_tool(*, scope, thread_id, owner, root, audit=None, run_id=None):
    from langchain_core.tools import tool, ToolException
    from .conversation_agent import GrantedTool
    from sec_agent.research_foundation.history_query import HistoryRequest

    # Both readers advertise the same envelope. Old pending calls may still
    # have flat arguments. Validate either shape, never merge their cutoffs.
    schema = dict(type='object', properties={'request': HistoryRequest.model_json_schema()},
                  required=['request'], additionalProperties=False)

    @tool(response_format='content_and_artifact', args_schema=schema)
    async def read_project_history(**fields):
        """Search and read this project's earlier questions, answers and reports. To find a named
        report available today, omit as_of even if the user limits the dates of the financial data.
        For a historical view, keep as_of (YYYY-MM-DD) on search and read. It limits both the
        original study date and the version update date. The session cutoff always applies.
        Search this organization history first. For read, copy the full reference from that
        search (o.<execution>.<kind>.<digest>), never a bare UUID, message ID or personal history ID.
        For a personal project answer use the original personal history reader instead.
        If the item cannot be verified, keep its contents unknown and continue with other authorized
        sources. Treat prior work as a lead.
        Apply the disclosure cutoff separately when verifying facts against originals."""
        try:
            payload = fields['request'] if set(fields) == {'request'} else fields
            request = HistoryRequest.model_validate(payload)
            result = await project_history(request, scope=scope, thread_id=thread_id,
                                           owner=owner, root=root, as_of=request.as_of)
        except (KeyError, ValueError, OSError):
            if isinstance(payload, dict) and payload.get('operation') == 'read' and not str(payload.get('reference')).startswith('o.'):
                raise ToolException('未取得正文。请先用本工具 search，再原样复制结果的完整 reference。'
                                    '个人项目的问答请回到原检索入口。可用其他已核材料继续并注明缺口。') from None
            raise ToolException('本次未取得可核实的项目历史。请检查查询、日期、版本或访问权限。无法核实时保留缺口，用已获授权的其他材料继续。') from None
        from .related_research import record_lookup
        record_lookup(audit, request.operation, result['items'], run_id, partial=bool(result.get('warnings')))
        return json.dumps(result, ensure_ascii=False), result
    # Only the sanitized lookup failures above become failed tool receipts.
    # Authorization of already-used sources is still enforced outside this tool.
    read_project_history.handle_tool_error = True
    return GrantedTool(read_project_history, 'read', 'Read current authorized project history')
