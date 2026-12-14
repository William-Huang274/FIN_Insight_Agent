"""Persist only the reader projection of completed actions, before the next checkpoint.

These records are never model input, execution receipts for retry, or a grant to read.
"""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import tempfile

from .reader_evidence import chat_action, observation, digest, uuid_text


def records_path(root, thread, run):
    root = Path(root).resolve()
    tid, rid = uuid_text(thread), uuid_text(run)
    if not tid or not rid:
        raise ValueError('invalid_evidence_scope')
    folder = (root / tid / rid / 'reader-results.private').resolve()
    if not folder.is_relative_to(root):
        raise ValueError('invalid_evidence_path')
    return folder


def saved_actions(root, thread, run):
    if not root:
        return []
    folder = records_path(root, thread, run)
    records = []
    for path in folder.glob('*.json'):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            row = json.loads(path.read_bytes())
            if (isinstance(row,dict) and row.get('run_id') == str(run)
                    and isinstance(row.get('items'),list) and digest(row)==path.stem):
                records.append(row)
        except (ValueError,OSError,RecursionError):
            continue
    return sorted(records,key=lambda r:(r['recorded_at'],r['call_id'] or ''))


def recorder(root, thread, run, emit):
    def save(build):
        # A UI or filesystem failure must never turn an already completed tool into a retry.
        try:
            row = build()
            row['recorded_at'] = datetime.now(timezone.utc).isoformat()
            folder = records_path(root,thread,run)
            folder.mkdir(parents=True,exist_ok=True,mode=0o700)
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as tmp:
                tmp.write(json.dumps(row,ensure_ascii=False).encode())
            try:
                os.replace(tmp.name,folder/(digest(row)+'.json'))
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            stages = [i['stage'] for i in row['items']]
            summary = '、'.join(f'{name} {stages.count(stage)} 项' for stage,name in (
                ('candidate','候选'),('read','原文或历史片段'),('data','数据'),('calculated','计算'))
                if stage in stages)
            emit(dict(kind='stage',actor='evidence',event='tool_result',status=row['status'],
                      call_id=row['call_id'],task_id=row['task_id'],run_id=str(run),
                      recorded_at=row['recorded_at'],objective=row['tool'] + ('，'+summary if summary else '')))
        except Exception as exc:
            logging.getLogger(__name__).warning('Reader activity unavailable (%s)',type(exc).__name__)
    return save


def specialist_recorder(root, thread, run, emit):
    save = recorder(root,thread,run,emit)
    def record(result, call, task_id):
        save(lambda: observation(result.model_dump(mode='json'),call=call.model_dump(mode='json'),
                                 task_id=task_id,run_id=run))
    return record


def conversation_recorder(root, thread, run, emit):
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.messages import ToolMessage
    from .native_tool_results import tool_result_reused
    save = recorder(root,thread,run,emit)
    class ReaderActivity(AgentMiddleware):
        async def awrap_tool_call(self,request,handler):
            result = await handler(request)
            if isinstance(result,ToolMessage) and not tool_result_reused.get():
                save(lambda: chat_action(result.model_dump(mode='python'),request.tool_call,run_id=run))
            return result
    return ReaderActivity()
