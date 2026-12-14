"""Offline history contracts. No model, account data or service credentials."""
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.workbench.backend.api.v1 import report_sessions as personal
from apps.workbench.backend import organization_research_reads as org
from apps.workbench.backend.application.research_history import merge_activity


def test_method_limits_last_one_page_and_still_check_each_configuration(monkeypatch):
    from sec_agent.agent_runtime import studio_configuration as sc
    from collections import Counter
    reads=Counter()
    size=[4]
    def method(key):
        reads[key]+=1
        return {'content':'m'*size[0]}
    def directions():
        reads['directions']+=1
        return {'d':dict(name='direction',objective='check')}
    monkeypatch.setattr(sc,'get_research_method',method)
    monkeypatch.setattr(sc,'default_directions',directions)
    raw=dict(title='one',methods={k:'a' for k in sc.METHODS},bindings=sc.ROLE_METHODS,
             directions={'d':dict(name='direction',objective='check')})
    limits=sc.MethodValidationLimits()
    for i in range(21):
        sc.StudioConfiguration.model_validate(dict(raw,title=str(i)),context=limits)
    assert set(reads)==set(sc.METHODS)|{'directions'} and set(reads.values())=={1}
    key=next(iter(sc.METHODS))
    raw['methods'][key]='x'*2005
    with pytest.raises(ValueError):
        sc.StudioConfiguration.model_validate(raw,context=limits)
    size[0]=5
    sc.StudioConfiguration.model_validate(raw,context=sc.MethodValidationLimits())
    assert set(reads.values())=={2}
    with pytest.raises(ValueError):
        sc.StudioConfiguration.model_validate(dict(raw,directions={'wrong':raw['directions']['d']}),context=limits)
    size[0]=4
    with pytest.raises(ValueError):
        sc.StudioConfiguration.model_validate(raw)


def thread(**extra):
    fields = dict(question='original question', phase=None, body=None, version=None,
                  outcome_phase=None, artifact_kind=None, artifact_status=None,
                  execution_status=None, edits=[])
    return dict(thread_id=str(uuid4()), updated_at='2026-12-01T00:00:00Z', status='idle',
                metadata=dict(surface=personal.SURFACE), extracted={**fields, **extra})


class Native:
    def __init__(self, rows):
        self.rows, self.calls, self.runs_by_id, self.state = rows, [], {}, {'values': {}, 'next': []}
        self.service = SimpleNamespace(sdk=SimpleNamespace(threads=self, runs=self), audit_root=None,
                                       attachment_store=None, owned_thread=self.get, all_runs=self.list)
    async def search(self, **kw):
        self.calls.append(kw)
        assert 'values' not in kw['select'] and len(kw['extract']) <= 10
        selected = [t for t in self.rows if all(t['metadata'].get(k)==v for k,v in kw.get('metadata', {}).items())
                    and ('ids' not in kw or t['thread_id'] in kw['ids'])]
        start = kw.get('offset', 0)
        return selected[start:start+kw['limit']]
    async def list(self, tid, limit=100, **kw):
        return self.runs_by_id.get(str(tid), [])[:limit]
    async def get(self, tid):
        return next(t for t in self.rows if t['thread_id'] == str(tid))
    async def get_state(self, tid):
        return deepcopy(self.state)
    async def join_stream(self, tid, rid, **kw):
        yield SimpleNamespace(event='messages', id='0-1', data={'private':'never'})
        yield SimpleNamespace(event='custom', id='1-2', data={'kind':'tool','tool':'read',
            'event':'started','run_id':'wrong','call_id':'c','arguments':'never','thinking':'never'})


def client(native):
    app = FastAPI()
    app.include_router(personal.build_report_sessions_router(native.service))
    return TestClient(app)


def test_personal_groups_pages_editions_and_reversible_choices(tmp_path, monkeypatch):
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
    from sec_agent.research_foundation.project_library import ProjectLibrary
    from sec_agent.research_foundation.research_questions import question_digest
    monkeypatch.setattr(personal, "service_owner", lambda: "reader")
    a = thread(question="original", body="private report", version=1,
               artifact_kind="report", artifact_status="submitted")
    b = thread(question="original", artifact_kind="answer", artifact_status="submitted")
    c = thread(question="updated", body="next draft", version=1)
    failed = thread(question="changed later in the workflow")
    a["metadata"]["title"] = "old title"
    failed.update(status="error", updated_at="2026-12-04T00:00:00Z")
    failed["metadata"]["original_question_digest"] = question_digest("original")
    rows = [a] + [thread(question="other") for _ in range(100)] + [b, c, failed]
    for r in rows:
        r["metadata"].update(owner_id="reader", research_as_of="2026-12-01T03:00:00+08:00")
    c["metadata"]["research_as_of"] = "2026-12-03"
    n = Native(rows + [thread(question="invisible")])
    n.service.attachment_store = TaskAttachmentStore(tmp_path / "attachments")
    api = client(n)
    path = "/research-groups"
    def groups(**params):
        response = api.get(path, params=params)
        assert response.status_code == 200, response.text
        return response.json()
    def edit(row, action, target=None, **extra):
        body = dict(record_id=row["thread_id"], action=action, **extra)
        if target:
            body["target_record_id"] = target["thread_id"]
        return api.put(path+"/assignment", headers={"X-Workbench-Request":"1"}, json=body)
    first = groups(limit=1)
    assert first["total_records"] == 104 and first["total_groups"] == 3 and first["next_offset"] == 1
    assert len(groups(offset=1)["items"]) == 2
    hit, = groups(query="OLD TITLE")["items"]
    assert hit["record_count"] == 3 and hit["opening_count"] == 3 and hit["edition_count"] == 1
    assert hit["representative_record_id"] == a["thread_id"] and hit["latest_record_id"] == failed["thread_id"]
    assert hit["submitted_report_count"] == hit["submitted_answer_count"] == 1
    old = hit["question_group_id"]
    assert api.get("/research-sessions").json()[0]["question_group_id"] == old
    assert api.put(path+"/assignment",json=dict(record_id=b["thread_id"],action="pin")).status_code == 403
    assert edit(failed,"pin").status_code == 409
    assert edit(b,"pin").status_code == 200
    assert groups(query="old title")["items"][0]["reference_record_id"] == b["thread_id"]
    assert edit(c,"link",a,expected_target_group_id="0"*64).status_code == 409
    assert edit(c,"link",a).status_code == 200
    assert edit(b,"link",a).status_code == 200
    hit, = groups(query="old title")["items"]
    assert hit["edition_count"] == 3 and hit["record_count"] == 4 and hit["question_group_id"] == old
    assert edit(b,"unpin").status_code == 200
    assert edit(b,"separate").status_code == 200
    assert groups()["total_groups"] == 3
    assert edit(b,"reset").json()["question_group_id"] == old
    assert edit(c,"reset").status_code == 200
    assert edit(a,"link",a).status_code == 409
    assert edit(a,"link",n.rows[-1]).status_code == 404
    assert edit(a,"link").status_code == 422
    library = ProjectLibrary(tmp_path / "project-library")
    pid = str(uuid4())
    library.save("reader",0,dict(projects=[dict(id=pid,name="separate")],assignments={b["thread_id"]:pid}))
    assert edit(b,"link",a).status_code == 409
    assert groups(query="old title")["items"][0]["record_count"] == 2
    assert not n.runs_by_id


def test_organization_groups_authorized_across_pages_and_recheck(tmp_path, monkeypatch):
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
    project, draft = str(uuid4()), str(uuid4())
    a = thread(body="never in the directory", version=1, artifact_kind="report", artifact_status="submitted")
    b, c, missing = thread(), thread(), thread()
    b["status"] = "interrupted"
    c["status"] = "busy"
    n = Native([a,b,c])
    n.service.attachment_store = TaskAttachmentStore(tmp_path/"attachments")
    n.service.intake_enabled = True
    grants = {}
    for i, item in enumerate([a,b,c,missing]):
        eid = item["thread_id"]
        item["metadata"]["research_as_of"] = "2026-11-27"
        grants[eid] = dict(execution_id=eid,thread_id=eid,reader="reader",project_id=project,
                           title="same",draft_id=draft if i<2 else str(uuid4()),run_id=str(uuid4()),
                           question="question",configuration_digest="secret-digest",execution_closed=i==1)
    pages = [[a["thread_id"],c["thread_id"]],[b["thread_id"],missing["thread_id"]]]
    calls = []
    reads = []
    revoke = False
    async def read_authority(pid, eid):
        assert str(pid)==project
        reads.append(eid)
        if not any(eid in page for page in pages):
            raise HTTPException(404)
        if revoke and len(reads)>1:
            raise HTTPException(403)
        return dict(grants[eid])

    async def listing(reader,method,path):
        assert reader == "reader" and method == "GET"
        index = int(path.split("offset=")[1])
        calls.append(index)
        keys = pages[index] if not (revoke and index==0 and 1 in calls) else []
        items = [dict({k:grants[e][k] for k in ("execution_id","draft_id","title","run_id")},
                      research_as_of="2026-11-27") for e in keys]
        return dict(items=items,read_bindings={e:dict(grants[e]) for e in keys},next_offset=1 if not index else None)
    monkeypatch.setattr(org,"space_business_request",listing)
    monkeypatch.setattr(org,"read_authority",read_authority)
    monkeypatch.setattr(org,"service_owner",lambda:"reader")
    monkeypatch.setattr(org,"validate_thread",lambda *a,**kw:dict(configuration_digest="secret-digest"))
    api = client(n)
    base = "/organization-projects/"+project
    url = base+"/research-groups"
    response = api.get(url)
    assert response.status_code == 200, response.text
    assert "secret-digest" not in response.text and "never in the directory" not in response.text
    item, = response.json()["items"]
    assert item["opening_count"] == 3 and item["record_count"] == 4
    assert item["unknown_count"] == item["running_count"] == item["submitted_report_count"] == 1
    assert {r["record_state"] for r in item["records"]} == {"unknown","submitted_report","closed","running"}
    assert item["question_group_id"] == api.get(base+"/research").json()["items"][0]["question_group_id"]
    def edit(source,action,**extra):
        return api.put(url+"/assignment",json=dict(record_id=source["thread_id"],action=action,**extra),
                       headers={"X-Workbench-Request":"1"})
    assert edit(missing,"separate").status_code == 404
    assert edit(a,"link",target_record_id=b["thread_id"]).status_code == 409
    calls.clear()
    assert edit(a,"separate").status_code == 200
    assert not calls
    assert sorted(g["record_count"] for g in api.get(url).json()["items"]) == [2,2]
    assert edit(a,"reset").status_code == 200
    assert edit(a,"pin").status_code == 200
    pages[0].remove(a["thread_id"])
    assert api.get(url).json()["items"][0]["reference_record_id"] is None
    assert edit(a,"pin").status_code == 404
    calls.clear()
    revoke = True
    assert api.get(url).status_code == 409
    reads.clear()
    assert edit(c,"separate").status_code == 403


def test_legacy_filter_precedes_offset_and_bounds():
    hidden = [thread() for _ in range(109)]
    for item in hidden:
        item['metadata']['owner_id']='other'
    visible = [thread() for _ in range(104)]
    visible[3]['metadata']['owner_id']='local-pilot'
    n = Native(hidden + visible)
    api = client(n)
    pages = [api.get('/research-sessions'+suffix) for suffix in ('','?offset=50&limit=50','?offset=100','?offset=104')]
    assert [len(p.json()) for p in pages] == [50,50,4,0]
    assert [r['thread_id'] for p in pages for r in p.json()] == [t['thread_id'] for t in visible]
    assert 'no-store' in pages[0].headers['cache-control']
    for query in ('offset=-1','limit=0','limit=101'):
        assert api.get('/research-sessions?'+query).status_code == 422


def test_personal_state_and_owner(monkeypatch):
    monkeypatch.setattr(personal,'service_owner',lambda:'me')
    draft,failed,report,answer,old = (thread(question=None),thread(question=None),thread(
        body='full body hidden',version=2,phase='ready_for_human_review',edits=['private edit']),
        thread(artifact_kind='answer',artifact_status='submitted',version=9),thread())
    for r in (draft,failed,report,answer):
        r['metadata'].update(owner_id='me', pending_question='pending', title='title')
    failed['status']='error'
    n=Native([old,draft,failed,report,answer])
    for r in (failed,report,answer):
        n.runs_by_id[r['thread_id']]=[{'run_id':str(uuid4())}]
    response=client(n).get('/research-sessions')
    a,b,c,d=response.json()
    assert a['is_draft'] and a['phase']=='draft' and a['question']=='pending'
    assert not b['is_draft'] and not b['has_report'] and b['status']=='error'
    assert c['has_report'] and c['report_version']==2 and c['human_edit_count']==1
    assert c['artifact_status'] is None and c['question']=='original question'
    assert not d['has_report'] and d['report_version'] is None and d['artifact_kind']=='answer'
    assert 'full body hidden' not in response.text and 'private edit' not in response.text


def test_organization_page_and_withdrawal(monkeypatch):
    p=str(uuid4())
    a,b,c,d=thread(body='hidden',version=2,artifact_kind='report',artifact_status='submitted',
                    execution_status='submitted',outcome_phase='harness_result'),thread(),thread(),thread()
    n=Native([a,b,c])
    data={'items':[dict(execution_id=t['thread_id'],draft_id=str(uuid4()),title='title',
                        run_id=None if t==b else str(uuid4())) for t in [a,b,c,d]],'next_offset':30}
    reads=[]
    async def listing(owner, method, path):
        assert method=='GET' and path.endswith('offset=0')
        reads.append(True)
        return deepcopy(data)
    async def authorize(project,ident):
        item=next(i for i in data['items'] if i['execution_id']==ident)
        return dict(item,question='authorized',configuration_digest='bad' if ident==c['thread_id'] else 'ok')
    monkeypatch.setattr(org,'space_business_request',listing)
    monkeypatch.setattr(org,'read_authority',authorize)
    monkeypatch.setattr(org,'validate_thread',lambda row, grant,**kw:dict(configuration_digest='ok'))
    app=FastAPI()
    router=APIRouter()
    org.install_organization_read_routes(router,n.service)
    app.include_router(router)
    api=TestClient(app)
    path=f'/organization-projects/{p}/research'
    response=api.get(path)
    assert response.json()['next_offset']==30 and len(reads)==2 and len(n.calls)==1
    good,draft,mismatch,missing=response.json()['items']
    assert good['has_report'] and good['report_version']==2 and good['artifact_status']=='submitted'
    assert good['phase']=='harness_result' and good['question']=='authorized'
    assert draft['is_draft'] and draft['phase']=='draft'
    assert all(i['has_report'] is None and not i['summary_available'] for i in [mismatch,missing])
    assert missing['summary_unavailable_reason']=='native_thread_missing'
    assert mismatch['summary_unavailable_reason']=='binding_mismatch'
    assert 'hidden' not in response.text and 'no-store' in response.headers['cache-control']
    async def withdrawn(*args):
        return await listing(*args) if len(reads)==2 else dict(items=[],next_offset=None)
    monkeypatch.setattr(org,'space_business_request',withdrawn)
    assert api.get(path).status_code==409
    monkeypatch.setattr(org,'space_business_request',listing)
    async def denied(*args):
        raise HTTPException(403,'revoked')
    monkeypatch.setattr(org,'read_authority',denied)
    assert api.get(path).status_code==403


def test_batch_uses_verified_page_without_full_source_reads(monkeypatch):
    p, draft = uuid4(), str(uuid4())
    t=thread(body='private body',version=4)
    n=Native([t])
    item=dict(execution_id=t['thread_id'],draft_id=draft,title='title',run_id=str(uuid4()))
    grant=dict(item,reader='viewer',project_id=str(p),thread_id=t['thread_id'],
        question='public question',configuration_digest='matching',manifest_text='internal data')
    page=dict(items=[item],next_offset=None,read_bindings={t['thread_id']:grant})
    calls=[]
    async def listing(owner,method,path):
        assert owner=='viewer' and method=='GET' and 'include_read_bindings=true' in path
        calls.append(path)
        return deepcopy(page)
    async def unexpected(*args):
        pytest.fail('must not fetch full manifests for every row')
    monkeypatch.setattr(org,'service_owner',lambda:'viewer')
    monkeypatch.setattr(org,'space_business_request',listing)
    monkeypatch.setattr(org,'read_authority',unexpected)
    monkeypatch.setattr(org,'validate_thread',lambda row,g,**kw:dict(configuration_digest='matching'))
    app=FastAPI()
    router=APIRouter()
    org.install_organization_read_routes(router,n.service)
    app.include_router(router)
    api=TestClient(app)
    path=f'/organization-projects/{p}/research'
    response=api.get(path)
    assert len(calls)==2 and response.json()['items'][0]['report_version']==4
    assert all(k+';dur=' in response.headers['server-timing'] for k in
               ('visibility','native','projection','recheck','total'))
    assert 'viewer' not in response.headers['server-timing']
    assert all(k not in response.text for k in ('internal data','read_bindings','private body','matching'))
    for key in ('reader','project_id','thread_id','execution_id','draft_id','run_id','title'):
        old=grant[key]; grant[key]='wrong'
        unknown=api.get(path).json()['items'][0]
        assert unknown['summary_unavailable_reason']=='binding_mismatch' and unknown['question'] is None
        grant[key]=old
    page['read_bindings'].clear()
    assert api.get(path).json()['items'][0]['has_report'] is None
    async def failed(**kwargs):
        raise TimeoutError()
    monkeypatch.setattr(n,'search',failed)
    assert api.get(path).json()['items'][0]['summary_unavailable_reason']=='native_unavailable'
    page.update(items=[],read_bindings={'hidden':'internal data'})
    assert api.get(path).json()==dict(items=[],next_offset=None)


def test_saved_actions_and_sse_agree_without_touching_private_trace(tmp_path):
    t=thread()
    tid,rid=t['thread_id'],str(uuid4())
    n=Native([t])
    n.service.audit_root=tmp_path
    n.runs_by_id[tid]=[dict(run_id=rid,status='success')]
    path=tmp_path/tid/rid
    path.mkdir(parents=True)
    started=dict(kind='model',event='started',actor='writer',call_id='m',model='test')
    n.state['values']['model_events']=[started]
    rows=[started,dict(started,event='outcome',status='success',total_tokens=12),
          dict(kind='tool',event='started',tool='read',call_id='c',arguments='never'),
          dict(kind='tool',event='outcome',tool='read',call_id='c',status='success',elapsed_ms=5,
               execution_source='native_checkpoint',result='never')]
    (path/'model-call-events.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf8')
    (path/'research-activity.jsonl').write_text(json.dumps(dict(kind='stage',actor='research_partner',
        event='assistant_message',objective='public progress',content='never'))+'\n{',encoding='utf8')
    (path/'model-context-reasoning.private.jsonl').write_text('never',encoding='utf8')
    api=client(n)
    snapshot=api.get('/research-sessions/'+tid)
    assert snapshot.status_code==200 and 'never' not in snapshot.text
    events=snapshot.json()['activity_events']
    assert len(events)==5 and all(e['run_id']==rid for e in events)
    assert events[-1]['objective']=='public progress'
    assert snapshot.json()['cumulative_usage']['reported_requests']==1
    stream=api.get(f'/agent/threads/{tid}/runs/{rid}/stream')
    assert 'never' not in stream.text and 'id: 1-2' in stream.text
    row=json.loads(stream.text.split('data: ')[1])
    assert row['run_id']==rid and row['call_id']=='c' and row['event']=='started'


def test_identical_calls_on_two_runs_do_not_collapse_or_guess():
    event=dict(kind='tool',call_id='same',event='started')
    rows=merge_activity([event],[dict(event,run_id='r1'),dict(event,run_id='r2')])
    assert {row.get('run_id') for row in rows}=={None,'r1','r2'}


def test_incomplete_public_tail_and_summary_limits(tmp_path):
    tid, rid = str(uuid4()), str(uuid4())
    path = tmp_path / tid / rid
    path.mkdir(parents=True)
    raw = dict(kind='model', actor='lead', event='started', call_id='one',
               objective='x'*1900, thinking='private text', messages=['never'])
    (path/'model-call-events.jsonl').write_bytes(json.dumps(raw).encode()+b'\n{"partial":"\xe5')
    events, usage = personal.public_run_usage(tmp_path,tid,rid)
    assert usage['partial_audit'] and usage['unknown_or_pending_requests']==1
    assert 'thinking' not in events[0] and 'messages' not in events[0]
    [row] = merge_activity([],events)
    assert len(row['objective'])==1600 and row['summary_truncated']
    assert row['event']=='started' and 'elapsed_ms' not in row and 'status' not in row


def test_no_report_from_version_title_or_answer():
    r=thread(body='  ',version=5,artifact_kind='answer',artifact_status='submitted')
    r['metadata']['title']='formal report'
    n=Native([r])
    [item]=client(n).get('/research-sessions').json()
    assert item['summary_available'] and not item['has_report'] and item['report_version'] is None
    assert item['artifact_kind']=='answer' and item['artifact_status']=='submitted'
