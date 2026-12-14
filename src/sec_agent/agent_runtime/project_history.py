"""Read selected work from the current personal project through the ordinary history tools."""
import asyncio
from uuid import UUID
import httpx

from sec_agent.research_foundation import project_work as work, project_work_sources as sources
from sec_agent.research_foundation.project_asset_access import project_store_path, ProjectAssetUnavailable


def _scope(meta):
    s = meta.get('sponsorship') or {}
    return s.get('organization_id'), s.get('project_id')


def _reference(pid, row):
    return f"w.{pid}.{row['id']}.{row['revision']}.{row['sha256']}"


def _authority(meta,owner,tid,caller,deps):
    """Carry the signed source scope into the existing pre-dispatch checks."""
    if not meta.get('sponsorship'):
        return deps
    scope=meta['sponsorship']
    if (_scope(meta)!=_scope(caller) or scope.get('owner_id')!=owner
            or scope.get('thread_id')!=tid or not all(_scope(meta))):
        raise work.Unavailable()
    return [*deps,dict(asset_kind='sponsored_history',scope=scope,dependencies=[])]


def _match(item, info, text, req, discovery):
    labels = ' '.join([item['title'], *item['tags'], item['note']])
    if discovery:
        score = discovery.match(info, text, question=labels)
        if score is None:
            return None
        # A preference may break a close tie. It cannot create a match.
        return score[0] + 2*int(item['important']), score[1], item['important']
    if req.reference or req.query.casefold() in (labels+' '+text).casefold():
        return ()
    return None


async def _turns(sdk, store, owner, pid, tid, caller, req, discovery, checkpoint,covered):
    from .personal_history import Hit, _in_time
    info,text,deps,meta=await sources.source(sdk,store.root,owner,tid,'dialogue',checkpoint)
    if (_scope(meta) not in ((None,None),_scope(caller)) or meta.get('harness','native')!='native'
            or not _in_time(req.as_of,info['updated_at'],info['research_as_of']) or not info['checkpoint_id']):
        return []
    deps=_authority(meta,owner,tid,caller,deps)
    cid=info['checkpoint_id']
    result=[]
    for turn,keys in sources.turn_keys(text,info['ranges']):
        if not covered.isdisjoint(keys):
            continue
        start,end=turn['start'],turn['end']
        body=text[start:end]
        sha=work.digest(body)
        ref=f'c.{pid}.{tid}.{cid}.{start}.{end}.{sha}'
        if req.reference and req.reference!=ref:
            continue
        url=(f'/workspace/projects?project={pid}&view=work&turn={tid}&checkpoint={cid}'
             f'&start={start}&end={end}&digest={info["sha256"]}')
        candidate=dict(reference=ref,kind='project_turn',title=turn['question'][:160] or '项目会话',
                       version=cid,sha256=sha,url=url,updated_at=info['updated_at'],
                       research_as_of=info['research_as_of'],phase=info.get('phase'),
                       has_answer=bool(turn['last_answer']),start=start,end=end,
                       question_group_id=work.digest('turn/'+pid+'/'+tid),question_edition_id=cid)
        if discovery:
            score=discovery.match(candidate,body)
            if score is None:
                continue
        elif req.query.casefold() not in body.casefold():
            continue
        else:
            score=()
        if discovery:
            from sec_agent.research_foundation.history_discovery import reading_priority
            answer = text[next((r['content_start'] for r in info['ranges']
                                if start <= r['start'] < end and r['role'] == 'assistant'), end):end]
            score = (score[0] + reading_priority(candidate, answer, local=True), *score[1:])
        dep=dict(asset_kind='project_turn',owner=owner,scope_project=pid,source_thread=tid,
                 checkpoint_id=cid,reference=ref,keys=keys)
        result.append(Hit(candidate,[*deps,dep],body,rank=score,
                          title_match=req.query.casefold() in candidate['title'].casefold(),
                          source_thread=tid,assigned_project=pid,
                          correction_target=dict(thread_id=tid, checkpoint_id=cid, part='dialogue',
                                                 sha256=info['sha256'], start=start, end=end)))
    return result


async def selected(sdk, store, owner, thread, caller, req, discovery):
    from .personal_history import Hit, _in_time
    path=await asyncio.to_thread(project_store_path,store,thread)
    pid=await asyncio.to_thread(work.assigned,path,owner,thread)
    if not pid:
        return [],set(),None,[]
    data=await asyncio.to_thread(work.snapshot,path,owner,pid)
    if data['assignments'].get(thread)!=pid or data['project'].get('archived'):
        return [],set(),None,[]
    if req.reference and not req.reference.startswith(('w.'+pid+'.','c.'+pid+'.')):
        return [],set(),None,[]
    muted=set(data['curated'])
    results, warnings=[],[]
    tids=[tid for tid,p in data['assignments'].items() if p==pid and tid!=thread]
    checkpoint=None
    if req.reference:
        parts=req.reference.split('.')
        if len(parts)==7 and parts[0]=='c' and parts[2] in tids:
            tids=[parts[2]]
            checkpoint=str(UUID(parts[3]))
        else:
            tids=[]
    # Never put an entire mixed-topic transcript in a model request. Only the
    # matching turn is addressable here, including for a subsequent paged read.
    async def fetch(tid):
        try:
            hits=await _turns(sdk,store,owner,pid,tid,caller,req,discovery,checkpoint,data['curated'].get(tid,set()))
            results.extend(hits)
        except (work.Unavailable,ProjectAssetUnavailable,KeyError,httpx.HTTPError):
            warnings.append('有项目会话的原版或权限无法核实。')
    for i in range(0,len(tids),4):
        await asyncio.gather(*(fetch(tid) for tid in tids[i:i+4]))
    for item in data['items'].values():
        ref=_reference(pid,item)
        if not item['recall'] or (req.reference and ref!=req.reference):
            continue
        if not _in_time(req.as_of,item['updated_at']):
            continue
        try:
            info,text,deps,meta=await sources.resolve(sdk,store.root,owner,pid,data['assignments'],item)
            if _scope(meta)!=(None,None) and _scope(meta)!=_scope(caller):
                continue
            deps=_authority(meta,owner,item['thread_id'],caller,deps)
            if not (_in_time(req.as_of,item['updated_at'],info['research_as_of'])
                    and _in_time(req.as_of,info['updated_at'])):
                continue
        except (work.Unavailable,ProjectAssetUnavailable,KeyError,httpx.HTTPError):
            warnings.append('有项目记录的原版或权限无法核实。')
            continue
        role={'important':item['important'],'tracking':item['tracking'],
              'adopted':item['adopted'],'tags':item['tags'],'note':item['note'],
              'part':item['part'],'start':item['start'],'end':item['end'],
              'checkpoint_id':item['checkpoint_id']}
        candidate=dict(reference=ref,kind='project_selection',title=item['title'],
                       version=str(item['revision'])+'@'+item['checkpoint_id'],sha256=work.digest(text),
                       updated_at=item['updated_at'],research_as_of=info['research_as_of'],
                       url=f"/workspace/projects?project={pid}&view=work&item={item['id']}&revision={item['revision']}",
                       reader_decision=role,question_group_id=work.digest('selected/'+pid+'/'+item['thread_id']),
                       question_edition_id=item['checkpoint_id'],is_reference=item['important'])
        score=_match(item,candidate,text,req,discovery)
        if score is None:
            continue
        if discovery:
            from sec_agent.research_foundation.history_discovery import reading_priority
            score = (score[0] + reading_priority(candidate, text, local=True), *score[1:])
        dep=dict(work.dependency(owner,pid,item),reference=ref)
        results.append(Hit(candidate,[*deps,dep],text,rank=score,
                           title_match=req.query.casefold() in item['title'].casefold(),
                           source_thread=item['thread_id'],assigned_project=pid,correction_target=item))
    current=await asyncio.to_thread(work.snapshot,path,owner,pid)
    if any(current[k]!=data[k] for k in ('assignments','items','project','goals','curated')):
        raise ValueError('project_work_changed')
    # The project brief accompanies relevant results only. A later goal cannot
    # silently leak into an earlier as-of study.
    goals=[g for g in data['goals'] if _in_time(req.as_of,g['at'])]
    brief=None
    if results and goals:
        brief=dict(goal=goals[-1]['text'][:500],goal_at=goals[-1]['at'],
                   origin=goals[-1]['mode'])
        if len(goals)>1:
            brief.update(original_goal=goals[0]['text'][:500],change_reason=goals[-1]['reason'][:500])
    return results,muted,brief,list(dict.fromkeys(warnings))
