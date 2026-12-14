"""Identical actions on explicitly selected research editions in chat and deep research."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import os
from typing import Literal

from langchain_core.tools import ToolException, tool

from .conversation_agent import GrantedTool
from ..research_foundation.ongoing_research import PREFIX, Revision, decode, portable, preview
from ..research_foundation.research_inbox import Inbox, organization_key, selected_inputs
from ..research_foundation.project_asset_access import project_store_path


def grants_for_editions(selected, read, submit):
    """IDs come only from the host's pinned input set. No model-supplied scope or commits."""
    if not selected:
        return []

    def get(resource):
        if resource not in selected:
            raise ToolException('请从本任务的持续研究目录选择原版本')
        return read(resource)

    @tool
    def inspect_research_asset(action: Literal['find', 'read', 'try_changes'], resource: str = '',
                               query: str = '', offset: int = 0, revision: Revision | None = None) -> dict:
        """在本任务选入的长期问题、研究模型和经验中查找、按原版本读或试算。find 按标题查找，空查询列目录。read 每页 8 项，可按项名或内容筛选。try_changes 用原版号和逐项修改试算，完全不写入。研究记录中的判断、假设和出处需结合原件复核。"""
        try:
            if offset < 0:
                raise ValueError('offset 不能为负')
            if action == 'find':
                items = [dict(resource=k, title=v) for k, v in selected.items() if query.casefold() in v.casefold()]
                page = items[offset:offset+20]
                for item in page:
                    edition = get(item['resource'])  # Permission may have changed since tool registration.
                    item.update(version=edition.version, kind=edition.kind)
                return dict(items=page, next_offset=offset+20 if len(items)>offset+20 else None)
            base = get(resource)
            if action == 'read':
                items = [dict(key=k, entry=v.model_dump(mode='json'), result=base.results.get(k))
                         for k, v in base.entries.items() if query.casefold() in (k+' '+v.text).casefold()]
                return dict(asset=str(base.asset), version=base.version, title=base.title, reason=base.reason,
                            items=items[offset:offset+8], next_offset=offset+8 if len(items)>offset+8 else None)
            if not revision or revision.base != base.version:
                raise ValueError('请按当前选入的版号提交试算')
            return preview(base, revision.changes)[2]
        except (ValueError, KeyError) as exc:
            raise ToolException(str(exc)[:500]) from exc

    @tool
    def propose_research_change(resource: str, revision: Revision) -> dict:
        """给所选长期研究版本留一份待审建议。逐项交代改动和依据，沿用仍成立的期间、单位和来源。entry 是这一项的完整新值，null 表示建议移除。仅研究员可以采纳，可只采纳一部分。临时试算请用 inspect_research_asset。"""
        try:
            base = get(resource)
            result = portable(base, revision)
            return submit(resource, result)
        except (ValueError, KeyError) as exc:
            raise ToolException(str(exc)[:500]) from exc

    inspect_research_asset.handle_tool_error = propose_research_change.handle_tool_error = True
    return [GrantedTool(inspect_research_asset, 'read', '当前任务明确选入的长期研究版本'),
            GrantedTool(propose_research_change, 'working_note_write', '只保存待审建议，不能改变采用版本')]


def personal_tools(store, thread):
    selected = {r['document_id']: r['name'] for r in store.list(thread)
                if r.get('access_status') == 'active' and r['name'].startswith(PREFIX)
                and r.get('project_origin', {}).get('ongoing_research')}

    def read(resource):
        row = store.get(thread, resource)
        if sha256(row['body']).hexdigest() != row['project_origin']['raw_body_sha256']:
            raise ValueError('所选原件已变化')
        return decode(row['body'].decode())

    def submit(resource, result):
        from ..research_foundation.research_collection import record_task_proposal
        row = store.get(thread, resource)
        origin = row['project_origin']
        path = project_store_path(store, row['thread'])
        ident = record_task_proposal(path, origin, str(thread), result['proposal'])
        return dict(status='pending_review', proposal_id=ident, base=result['base'],
                    affected_results=result['affected_results'])

    return grants_for_editions(selected, read, submit)


def selected_organization_editions(inputs):
    return {k: b['title'] for k, b in inputs.items() if b.get('source_provenance', {}).get('ongoing_research')
            and b.get('title', '').startswith(PREFIX)}


def organization_tools(reader, frozen=None):
    directory = os.environ.get('FINSIGHT_RESEARCH_INBOX')
    if not directory:
        return []
    if frozen is not None and not any(i.get('binding', {}).get('source_provenance', {}).get('ongoing_research')
                                      for i in frozen.get('inputs', [])):
        return []
    grant, manifest, inputs = reader._grant()
    selected = selected_organization_editions(selected_inputs(manifest, inputs))
    key = organization_key(grant)

    def read(resource):
        result = reader._read(resource)
        if result['truncated']:
            raise ValueError('该研究版本未完整读入')
        return decode(result['text'])

    def submit(resource, result):
        reader._after(grant)
        ident = Inbox(Path(directory)).put(key, resource, result['proposal'])
        reader._after(grant)
        return dict(status='pending_review', proposal_id=ident, base=result['base'],
                    affected_results=result['affected_results'])

    return grants_for_editions(selected, read, submit)
