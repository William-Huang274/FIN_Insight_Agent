"""Owner-scoped views of immutable tool receipts and explicit in-text citations."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import logging
import os
import re
import sqlite3
from uuid import UUID

from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from sec_agent.agent_runtime import reader_evidence as evidence
from sec_agent.agent_runtime.reader_activity import saved_actions
from sec_agent.research_foundation.project_asset_access import (
    project_store_path, task_source_dependencies,
)
from .reader_originals import attach_originals


def missing():
    return HTTPException(404, '该版本没有这条可回读的记录。')


def denied():
    return HTTPException(403, '当前无法核实资料使用权限。请检查原项目、历史研究和资料的访问状态。')


def _origins(store, tid, owner, refs, shape=None):
    if shape is None:
        from sec_agent.research_foundation.project_asset_access import directory_dependencies
        shape=directory_dependencies(store,[tid])
    deps=shape[tid] if tid in shape else task_source_dependencies(store,tid)
    personal, projects, native = set(), set(), set()
    for ref in refs:
        parts = ref.split('.')
        if len(parts)<3 or not evidence.uuid_text(parts[1]):
            raise denied()
        if parts[0]=='n':
            native.add(parts[1])
        elif (parts[0]=='w' and len(parts)==5) or (parts[0]=='c' and len(parts)==7):
            if not any(d.get('asset_kind') in ('project_selection','project_turn') and d.get('owner')==owner
                       and d.get('scope_project')==parts[1] and d.get('reference')==ref
                       for d in deps):
                raise denied()
        elif parts[0]=='o':
            projects.add(parts[1])
        elif parts[0]=='p':
            personal.add(ref)
        else:
            raise denied()
    if personal:
        from sec_agent.research_foundation.project_library import project_scope_id
        path=project_store_path(store,tid)
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute('SELECT body FROM project_indexes WHERE owner=?',(owner,)).fetchone()
            visible={str(x['id']) for x in json.loads(row[0])['projects']} if row else set()
        for dep in deps:
            pid=dep.get('project_id')
            if pid in visible and dep.get('source_scope')==project_scope_id(owner,pid):
                key=str(dep.get('document_id'))+'/'+str(dep.get('raw_body_sha256'))
                personal.discard('p.'+pid+'.'+hashlib.sha256(key.encode()).hexdigest())
        if personal:
            raise denied()
    return native,projects,deps


async def authorize(service, thread, references=(), *, shape=None, grants=None, source_headers=None, funding=None):
    """Check source rights at the time of *each* listing/read. No billing or dispatch."""
    tid=str(thread['thread_id'])
    meta=thread['metadata']
    owner=meta.get('owner_id','local-pilot')
    store=getattr(service,'attachment_store',None)
    scope=meta.get('sponsorship')
    # permitted() checks this exact owner/organization/project tuple. Share only
    # within one authorization pass. Every source still validates its own policy.
    checked_grants = set() if grants is None else grants
    async def check_grant(metadata, source):
        from ..private_funding import policy, permitted, identity
        # Thread signatures and membership are per thread. Only the file read is
        # shared inside one pass. The final pass always starts with a fresh dict.
        settings = {} if funding is None else funding
        if 'policy' not in settings:
            settings['policy'] = await run_in_threadpool(policy.settings_from, os.environ)
        row=policy.for_thread(metadata, source, settings['policy'], os.environ)
        key=tuple(sorted(identity(row).items()))
        if key not in checked_grants:
            await permitted(row)
            checked_grants.add(key)
    try:
        if scope:
            await check_grant(meta,tid)
        if references and meta.get('exclude_research_history'):
            raise denied()
        if not store:
            if references or meta.get('asset_context') or scope:
                raise denied()
            return
        if not references and shape is not None and shape.get(tid)==[]:
            return []
        native,projects,deps=await run_in_threadpool(_origins,store,tid,owner,references,shape)
        checked=set()
        for dep in deps:
            if dep.get('asset_kind') in ('project_selection','project_turn') or (dep.get('asset_kind')=='desk_reference' and dep.get('source_thread')):
                from sec_agent.research_foundation.project_work_sources import header
                original=dep['source_thread']
                if dep['owner']!=owner:
                    raise denied()
                if original not in checked:
                    if source_headers is not None and original in source_headers:
                        from sec_agent.research_foundation.project_work_sources import kind
                        old = source_headers[original]['metadata']
                        kind(old, owner)
                    else:
                        row = await header(service.sdk, owner, original)
                        old = row['metadata']
                        if source_headers is not None:
                            source_headers[original] = row
                    if old.get('sponsorship'):
                        await check_grant(old,original)
                    checked.add(original)
            grant=dep.get('scope') or {}
            if (dep.get('asset_kind')=='sponsored_history' and scope and
                    all(grant.get(k)==scope.get(k) for k in ('owner_id','organization_id','project_id'))):
                projects.difference_update(x['execution_id'] for x in dep['dependencies'])
        if projects:
            raise denied()
        for source in native:
            old=(await service.sdk.threads.get(source)).get('metadata') or {}
            if (old.get('owner_id')!=owner or old.get('surface')!='research_workbench'
                    or any(old.get(k) for k in ('organization_id','organization_project_id',
                                                'organization_grant','organization_execution'))):
                raise denied()
            await run_in_threadpool(task_source_dependencies,store,source)
            if old.get('sponsorship'):
                await check_grant(old,source)
        return deps
    except Exception:
        raise denied() from None


def _explicit_sources(values, actions):
    links=evidence.report_links(evidence.mapping(values.get('report')))
    # Citation previews are often only 100 characters. Never expand by matching
    # prose, file names, or a reused source ID in another version.
    originals={}
    for a in actions:
        for i in a['items']:
            if i['stage']=='read' and i['kind']=='document' and i.get('sha256') and i.get('document_id') and i.get('node_id'):
                key=(i['document_id'],i['node_id'],i['sha256'])
                if key in originals and originals[key]!=i['_text']:
                    originals[key]=None
                else:
                    originals[key]=i['_text']
    report=evidence.mapping(values.get('report'))
    for link in links:
        raw=report['citations'][link['citation_id']]['sources']
        for entry,src in zip(link['sources'],evidence.rows(raw)):
            if entry['kind']=='calculation':
                continue
            body=originals.get((entry['document_id'],entry['node_id'],entry['sha256']))
            start=entry.get('source_offset') or 0
            if body and (not entry['_text'] or body.startswith(entry['_text'],start)):
                entry.update(_text=body,characters=len(body),source_offset=0,
                             partial=bool(src.get('truncated') or (src.get('captured_characters') or 0)>len(body)))
            elif src.get('next_offset') is not None:
                # A partial archive remains a partial archive.
                entry['partial']=True
    return links



def _stored_identity(entry):
    # Enrich old records without changing their existing checkpoint links.
    return {k: v for k, v in entry.items() if k != "public_url"}


def _items_digest(items):
    return evidence.digest([_stored_identity(i) for i in items])


def _identity(row):
    return (row.get('_attempt') or row.get('call_id'),_items_digest(row['items']))


def combine(values, journal, *, chat, include_live):
    messages=evidence.rows(values.get('messages'))
    actions=evidence.conversation(messages) if chat else evidence.research(values)
    links=evidence.chat_links(messages,actions) if chat else _explicit_sources(values,actions)
    # New actions have a native run ID in the private journal. Older records
    # with no unique identity stay unassigned, even if their order looks right.
    matches=defaultdict(list)
    for a in journal:
        matches[_identity(a)].append(a)
    used=set()
    for a in actions:
        key=_identity(a)
        if key[0] and len(matches[key])==1:
            exact=matches[key][0]
            if not a.get('run_id') or a['run_id']==exact['run_id']:
                a.update(run_id=exact['run_id'],recorded_at=exact['recorded_at'])
                used.add(id(exact))
    if include_live:
        actions.extend(dict(a,_live=True) for a in journal if id(a) not in used)
    return actions,links


_ITEM_FIELDS=('kind','stage','title','version','source_id','document_id','node_id','period_start','period_end',
                'unit','value','publication_date','page','sha256','source_offset','characters','partial','history_kind',
                'accession','entity_id','record_id','public_url')
_ACTION_FIELDS=('run_id','tool','operation','status','recorded_at','task_id','message_id','call_id','request_message_id')


def present(tid, checkpoint, actions, links, *, chat, version=None, run=None):
    base='/api/v1/'+('conversations' if chat else 'research-sessions')+'/'+tid+'/evidence/'
    texts={}
    references=set()
    def project(entry,action_id=None,live=None):
        # Hash includes the exact source content, thread and version. Treat the
        # digest only as a locator; the caller has already been scoped to this thread.
        where='run_id='+live if live else ('checkpoint_id='+checkpoint if checkpoint else None)
        identifier=evidence.digest([tid,where,action_id,_stored_identity(entry)])
        result={k:entry.get(k) for k in _ITEM_FIELDS}
        result.update(id=identifier,action_id=action_id,read_url=None,original=None)
        if entry.get('_reference'):
            references.add(entry['_reference'])
        if where and entry.get('_text'):
            result['read_url']=base+identifier+'?'+where
            texts[identifier]=(result,entry['_text'])
        if 'quotes' in entry:
            result['quotes']=entry['quotes']
        return result

    groups=[]
    for index,a in enumerate(actions):
        if run and a['run_id']!=run:
            continue
        live=a['run_id'] if a.get('_live') else None
        key=evidence.digest([tid,live or checkpoint,a.get('_attempt'),a['call_id'],a.get('message_id'),
                             a.get('recorded_at') if live else None,_items_digest(a['items']),None if live else index])
        public={k:a.get(k) for k in _ACTION_FIELDS}
        public.update({k:a[k] for k in ("reconciliation","warnings","signals","project_reads","project_capture","parameters","result_fields") if k in a})
        public.update(id=key)
        groups.append((public,[project(i,key,live) for i in a['items']]))
    citations=[dict(link,sources=[project(i) for i in link['sources']]) for link in links]
    return groups,citations,texts,references


async def _runs(service,tid):
    if not getattr(service,'audit_root',None):
        return []
    offset=0
    ids=[]
    while True:
        page=await service.sdk.runs.list(tid,limit=100,offset=offset)
        for run in page:
            rid=evidence.uuid_text(run.get('run_id'))
            if not rid or rid in ids or str(run.get('thread_id',tid))!=tid:
                raise missing()
            ids.append(rid)
        if len(page)<100:
            return ids
        offset+=len(page)


def attach_delivery(root, tid, groups):
    """Join successful transport audits to authorized receipts in this run only.

    Missing audit data stays unknown. Never infer reading or citation from order.
    """
    from pathlib import Path
    if not root or not evidence.uuid_text(tid):
        return
    by_run = defaultdict(list)
    for action, items in groups:
        rid = evidence.uuid_text(action.get('run_id'))
        if rid and action.get('call_id') and items:
            by_run[rid].append((action,items))
    for rid, rows in by_run.items():
        file = Path(root) / str(tid) / rid / 'model-call-events.jsonl'
        if not file.resolve().is_relative_to(Path(root).resolve()):
            continue
        sent = defaultdict(set)
        known = False
        try:
            with file.open(encoding='utf8') as lines:
                for line in lines:
                    if '"receipt_visibility"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if (not isinstance(e,dict) or e.get('actor') != 'conversation'
                            or e.get('event') != 'outcome' or e.get('status') != 'success'
                            or e.get('run_id',rid) != rid or not isinstance(e.get('receipt_visibility'),list)):
                        continue
                    known = True
                    for mark in e['receipt_visibility']:
                        if isinstance(mark,dict) and isinstance(mark.get('call_id'),str) and isinstance(mark.get('passages'),list):
                            sent[mark['call_id']].update(v for v in mark['passages'] if isinstance(v,str))
        except OSError:
            continue
        if not known:
            continue
        counts = defaultdict(int)
        for a, _ in rows:
            counts[a['call_id']] += 1
        for a, items in rows:
            key = a['call_id']
            if counts[key] != 1:
                continue
            matched = 0
            for item in items:
                if item.get('stage') == 'read' and item.get('source_id') in sent.get(key, ()):
                    item['sent_passage'] = True
                    matched += 1
            a['sent_passages'] = matched


# A single small pool per process bounds parallel reads on shared volumes.
# Each request still opens the current files. Preserve native order on ties.
audit_reads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="public-audit")


def _journal(root,tid,ids):
    batches = audit_reads.map(lambda rid: saved_actions(root,tid,rid), ids)
    return sorted((a for batch in batches for a in batch),
                  key=lambda a:(a['recorded_at'],a['run_id'],a.get('call_id') or ''))


async def snapshot(service, thread, *, chat, checkpoint=None, run=None, live=False, only_live=False):
    tid=str(thread['thread_id'])
    root=getattr(service,'audit_root',None)
    if only_live:
        if not run or run not in await _runs(service,tid):
            raise missing()
        journal=await run_in_threadpool(saved_actions,root,tid,run)
        actions=[dict(a,_live=True) for a in journal]
        links=[]; version=None; current=None
    else:
        opts={} if not checkpoint or live else {'checkpoint':{'checkpoint_id':checkpoint,'checkpoint_ns':''}}
        try:
            state=await service.sdk.threads.get_state(tid,**opts)
        except Exception as exc:
            if getattr(getattr(exc,'response',None),'status_code',None)==404:
                raise missing() from None
            raise HTTPException(503,'暂时无法读取会话记录。') from None
        cp=state.get('checkpoint') or {}
        current=evidence.uuid_text(cp.get('checkpoint_id'))
        if str(cp.get('thread_id',tid))!=tid or cp.get('checkpoint_ns'):
            raise missing()
        if checkpoint and current!=checkpoint:
            if live:
                raise HTTPException(409,'会话已更新，请从第一页读取。')
            raise missing()
        values=state.get('values') or {}
        version=values.get('report_version') if not chat else None
        ids=await _runs(service,tid) if (live or chat) else []
        journal=await run_in_threadpool(_journal,root,tid,ids)
        actions,links=await run_in_threadpool(combine,values,journal,chat=chat,include_live=live)
    groups,citations,texts,refs=await run_in_threadpool(present,tid,current,actions,links,
                                                        chat=chat,version=version,run=run)
    if chat:
        await run_in_threadpool(attach_delivery,root,tid,groups)
    warnings=[]
    if not actions:
        warnings.append('没有可核实的工具回执。旧归档或尚未完成的动作可能没有记录。')
    if any(not a.get('run_id') for a in actions):
        warnings.append('部分旧回执缺少可核实的运行编号，按运行筛选时不计入。')
    if any(i.get('partial') for c in citations for i in c['sources']):
        warnings.append('部分引用只保留了原先截取的片段。')
    return dict(checkpoint_id=current,report_version=version,citations=citations,warnings=warnings),groups,texts,refs


async def enrich(service,items):
    path=getattr(service,'intake_library_path',None) or os.environ.get('FINSIGHT_RESEARCH_LIBRARY_PATH')
    try:
        await run_in_threadpool(attach_originals,path,items)
        return True
    except Exception as exc:
        logging.getLogger(__name__).warning('Public original unavailable (%s)',type(exc).__name__)
        return False


def install(router,service,*,chat,owned):
    prefix=('/{thread_id}' if chat else '/research-sessions/{thread_id}')+'/evidence'
    async def owner(thread_id,request):
        thread=await owned(thread_id,request) if chat else await owned(thread_id)
        if str(thread.get('thread_id'))!=str(thread_id):
            raise missing()
        return thread

    @router.get(prefix)
    async def list_reading(thread_id: UUID, request: Request, checkpoint_id: UUID | None=None,
                           run_id: UUID | None=None, include_live: bool | None=None,
                           offset: int=Query(0,ge=0), limit: int=Query(50,ge=1,le=100)):
        thread=await owner(thread_id,request)
        data,groups,_,refs=await snapshot(service,thread,chat=chat,checkpoint=str(checkpoint_id) if checkpoint_id else None,
            run=str(run_id) if run_id else None,live=(checkpoint_id is None if include_live is None else include_live))
        page=groups[offset:offset+limit]
        data.update(actions=[g[0] for g in page],items=[i for g in page for i in g[1]],
                    next_offset=offset+limit if offset+limit<len(groups) else None)
        if not await enrich(service,data['items']+[i for c in data['citations'] for i in c['sources']]):
            data['warnings'].append('暂时无法核实公开库原件，仍可查看已保存的回执。')
        response=JSONResponse(data,headers={'Cache-Control':'private, no-store'})
        await authorize(service,await owner(thread_id,request),refs)
        return response

    @router.get(prefix+'/{item_id}')
    async def read_evidence(thread_id: UUID, item_id: str, request: Request,
                            checkpoint_id: UUID | None=None, run_id: UUID | None=None,
                            offset: int=Query(0,ge=0)):
        if not re.fullmatch(r'[a-f0-9]{64}',item_id) or bool(checkpoint_id)==bool(run_id):
            raise missing()
        thread=await owner(thread_id,request)
        _,_,texts,refs=await snapshot(service,thread,chat=chat,checkpoint=str(checkpoint_id) if checkpoint_id else None,
                                   run=str(run_id) if run_id else None,only_live=bool(run_id))
        if item_id not in texts:
            raise missing()
        item,body=texts[item_id]
        await enrich(service,[item])
        if offset>len(body):
            raise HTTPException(422,'阅读位置超出记录。')
        end=min(offset+16000,len(body))
        response=JSONResponse(dict(item=item,text=body[offset:end],offset=offset,
                                 next_offset=end if end<len(body) else None),
                            headers={'Cache-Control':'private, no-store'})
        await authorize(service,await owner(thread_id,request),refs)
        return response
