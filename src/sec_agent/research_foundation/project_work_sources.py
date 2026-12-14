"""Resolve one immutable public range from its original, subject to current access."""
import asyncio
from pathlib import Path
import httpx

from .project_work import Unavailable, digest
from .project_asset_access import task_source_dependencies
from .task_attachments import TaskAttachmentStore


def delivery_issue(content):
    """Protocol text is not a delivered answer; never interpret it as a tool."""
    if '<｜｜DSML' in content or '<||DSML' in content:
        return '模型返回了工具协议文本，尚未交付这条回答。该文本未被当作工具执行；已有底稿与查询结果保留，可继续要求模型据此作答或人工修订。'
    if content.startswith('Tool call limit reached:'):
        return '本轮工具调用达到上限，尚未交付完整回答。已取得结果保留，可继续要求整理已有结果；未完成的检查仍需明确说明。'
    return None


def public_messages(state):
    result = []
    for message in state.get("values", {}).get("messages", []):
        role = {"human": "user", "ai": "assistant", "user": "user", "assistant": "assistant"}.get(message.get("type") or message.get("role"))
        if not role:
            continue
        content = message.get("content", "")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
        if isinstance(content, str) and content:
            issue = delivery_issue(content) if role == 'assistant' else None
            flags = message.get("additional_kwargs") or {}
            provisional = (flags.get("financial_review_draft") is True
                           or "progress_original" in flags)
            result.append({"id": message.get("id"), "role": role, "content": issue or content,
                           **({'delivery_status':'needs_attention'} if issue else {}),
                           "final_answer": role == "assistant" and not message.get("tool_calls")
                           and not issue and not provisional})
    return result


def kind(meta, owner):
    if not owner or meta.get('owner_id', 'local-pilot') != owner or any(meta.get(k) for k in (
            'organization_id','organization_project_id','organization_grant','organization_execution','business_intake')):
        raise Unavailable()
    if meta.get('surface') == 'research_workbench':
        return 'research'
    if meta.get('surface') == 'finsight_general_conversation' and meta.get('graph') == 'conversation_session':
        return 'conversation'
    raise Unavailable()


def texts(values, surface, meta):
    if surface == 'conversation':
        messages = public_messages({'values': values})
        report = ''
    else:
        messages = [m for m in values.get('conversation') or [] if isinstance(m, dict)
                    and m.get('role') in ('user','assistant') and isinstance(m.get('content'), str)]
        question = values.get('question') or ''
        if isinstance(question,str) and question and (not messages or messages[0].get('content')!=question):
            messages.insert(0, dict(role='user', content=question))
        report = (values.get('report') or {}).get('narrative_markdown') or ''
    blocks, ranges, pos = [], [], 0
    for msg in messages:
        if not msg['content'].strip():
            continue
        label = '用户' if msg['role']=='user' else '助手'
        block = label + '\n' + msg['content']
        ranges.append(dict(role=msg['role'], start=pos, content_start=pos+len(label)+1,
                           end=pos+len(block), message_id=msg.get('id'),
                           final_answer=msg['role']=='assistant' and bool(msg.get('final_answer',True))))
        blocks.append(block)
        pos += len(block)+2
    return '\n\n'.join(blocks), report, ranges


def turns(text, ranges):
    """Use the very same public transcript for navigation, indexing and quoting."""
    result = []
    for r in ranges:
        content = text[r['content_start']:r['end']]
        if r['role']=='user' or not result:
            result.append(dict(question=content if r['role']=='user' else '', last_answer='',
                               start=r['start'], end=r['end']))
        result[-1]['end'] = r['end']
        if r['final_answer']:
            result[-1]['last_answer'] = content[:240]
    return result


def turn_keys(text,ranges):
    """Match the same turn after an append or a reordering, without storing its text."""
    result=[]
    for index,turn in enumerate(turns(text,ranges)):
        keys=[f'position/{index}', 'content/'+digest(text[turn['start']:turn['end']])]
        result.append((turn,keys))
    i=-1
    for r in ranges:
        if i<0 or r['role']=='user':
            i+=1
        if r.get('message_id'):
            result[i][1].append('message/'+digest(str(r['message_id'])))
    return result


async def header(sdk, owner, tid):
    rows = await sdk.threads.search(ids=[tid], limit=1,
                                    select=['thread_id','metadata','status','updated_at','created_at'])
    if len(rows)!=1 or str(rows[0].get('thread_id'))!=tid:
        raise Unavailable()
    row = rows[0]
    kind(row.get('metadata') or {}, owner)
    return row


async def source(sdk, root, owner, tid, part, checkpoint=None, authorize=None):
    row = await header(sdk, owner, tid)
    meta = row['metadata']
    surface = kind(meta, owner)
    if authorize:
        await authorize(row)
    store = TaskAttachmentStore(Path(root))
    deps = await asyncio.to_thread(task_source_dependencies, store, tid)
    return await project_version(sdk, row, surface, part, checkpoint, deps)


async def project_version(sdk, row, surface, part, checkpoint, deps):
    # Discard native tool payloads after projection.
    tid = str(row['thread_id'])
    meta = row['metadata']
    args = {'checkpoint':dict(checkpoint_id=checkpoint, checkpoint_ns='')} if checkpoint else {}
    try:
        state = await sdk.threads.get_state(tid, **args)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (403,404,410):
            raise Unavailable() from None
        raise
    cid = (state.get('checkpoint') or {}).get('checkpoint_id')
    if checkpoint and str(cid) != checkpoint:
        raise Unavailable()
    values = state.get('values') or {}
    dialogue, report, ranges = texts(values, surface, meta)
    text = report if part=='report' else dialogue
    first = next((dialogue[r['content_start']:r['end']] for r in ranges if r['role']=='user'), '')
    info = dict(thread_id=tid, checkpoint_id=str(cid) if cid else None, kind=surface,
                title=str(meta.get('title') or values.get('question') or first or '未命名')[:240],
                part=part, characters=len(text), sha256=digest(text), status=row.get('status'),
                has_dialogue=bool(dialogue), has_report=bool(report),
                research_as_of=values.get('research_as_of') or meta.get('research_as_of'),
                updated_at=str(state.get('created_at') or row.get('updated_at') or ''),
                phase=values.get('phase'),report_version=values.get('report_version'),
                ranges=ranges if part=='dialogue' else [])
    return info, text, deps, meta


async def resolve(sdk, root, owner, pid, assignments, item, authorize=None):
    tid = item['thread_id']
    if assignments.get(tid) not in (None,'',pid):
        raise Unavailable()
    info, body, deps, meta = await source(sdk, root, owner, tid, item['part'], item['checkpoint_id'], authorize)
    return selected(item, info, body, deps, meta)


def selected(item, info, body, deps, meta):
    if (not item['checkpoint_id'] or info['sha256'] != item['sha256']
            or not 0 <= item['start'] < item['end'] <= len(body)):
        raise Unavailable()
    if item['part']=='dialogue' and 'id' not in item:
        info = dict(info)
        info['covered_turns']=[key for turn,keys in turn_keys(body,info['ranges'])
                               if turn['start']<item['end'] and item['start']<turn['end'] for key in keys]
    return info, body[item['start']:item['end']], deps, meta
