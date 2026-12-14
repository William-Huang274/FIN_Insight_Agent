"""Offline project lifecycle. The native double has immutable versions and no model transport."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.workbench.backend.api.v1.projects import build_projects_router
from apps.workbench.backend.application.reader_evidence import authorize
from sec_agent.agent_runtime.personal_history import query_history
from sec_agent.agent_runtime.related_research import discover, record_discovery
from sec_agent.research_foundation.project_asset_access import require_task_assets, ProjectAssetUnavailable
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore

OWNER='local-pilot'
QUESTION='微软云业务毛利率还需要核实什么？'
ANSWER='先核对微软云业务毛利率的比较期间📌，暂时搁置。'
OTHER='另一个消费股问题'
CHAT='finsight_general_conversation'


class Native:
    def __init__(self):
        self.rows={}
        self.states={}

    def add(self,values=None,surface=CHAT,**meta):
        tid=str(uuid4())
        self.rows[tid]=dict(thread_id=tid,status='idle',updated_at='2026-01-03T10:00:00Z',
            metadata=dict(owner_id=OWNER,surface=surface,graph='conversation_session',**meta))
        self.states[tid]={}
        if values:
            self.write(tid,values)
        return tid

    def write(self,tid,values):
        cid=str(uuid4())
        self.states[tid][cid]=dict(values=values,checkpoint=dict(checkpoint_id=cid),
                                   created_at='2026-01-03T10:00:00Z')
        return cid

    async def get(self,tid):
        return self.rows[str(tid)]

    async def get_state(self,tid,checkpoint=None):
        versions=self.states[str(tid)]
        if checkpoint:
            return versions[checkpoint['checkpoint_id']]
        return next(reversed(versions.values()),dict(values={}))

    async def search(self,ids=None,metadata=None,limit=50,offset=0,**kwargs):
        return [r for t,r in self.rows.items() if (not ids or t in ids) and all(
            r['metadata'].get(k)==v for k,v in (metadata or {}).items())][offset:offset+limit]


class Desk:
    def __init__(self,root):
        self.n=n=Native()
        self.src=n.add(dict(messages=[
            dict(type='human',content=QUESTION),dict(type='tool',content='HIDDEN_TOOL'),
            dict(type='ai',content=[dict(type='reasoning',text='HIDDEN_THOUGHT'),dict(type='text',text=ANSWER)]),
            dict(type='human',content=OTHER),dict(type='ai',content='消费股折扣')]))
        self.chat=n.add()
        self.research=n.add(surface='research_workbench',pending_question='新的研究问题')
        self.pid,self.other=str(uuid4()),str(uuid4())
        self.store=TaskAttachmentStore(root/'attachments')
        self.sdk=SimpleNamespace(threads=n)
        async def owned(tid):
            if n.rows[str(tid)]['metadata']['surface']==CHAT:
                raise HTTPException(404)
            return n.rows[str(tid)]
        self.service=SimpleNamespace(attachment_store=self.store,sdk=self.sdk,owned_thread=owned)
        app=FastAPI()
        app.include_router(build_projects_router(root/'project-library',self.service))
        self.http=TestClient(app,headers={'X-Workbench-Request':'1'})
        self.url=f'/projects/{self.pid}/work'
        self.index=dict(revision=0,projects=[dict(id=self.pid,name='人工智能'),dict(id=self.other,name='银行')],
                        assignments={t:self.pid for t in n.rows},pinned=[])
        self.save()

    def save(self):
        r=self.http.put('/projects',json=self.index)
        assert r.status_code==200,r.text
        self.index=r.json()

    def get(self,path=''):
        r=self.http.get(self.url+path)
        assert r.status_code==200,r.text
        return r.json()

    def select(self,**changes):
        data=self.get('/source/'+self.src)
        start=data['text'].index(ANSWER)
        body=dict(title='云业务比较',tags=['微软','口径，待核','微软'],tracking=True,important=True,
                  thread_id=self.src,checkpoint_id=data['checkpoint_id'],part='dialogue',sha256=data['sha256'],
                  start=start,end=start+len(ANSWER))
        r=self.http.post(self.url+'/items',json=body|changes)
        assert r.status_code==200,r.text
        return r.json()

    def find(self,thread=None,question=QUESTION,**args):
        return asyncio.run(discover(question,sdk=self.sdk,owner_id=OWNER,thread_id=thread or self.chat,
                                    root=self.store.root,open_first=True,**args))

    def read(self,ref,thread=None,**args):
        return asyncio.run(query_history(dict(operation='read',reference=ref,**args),sdk=self.sdk,
            owner_id=OWNER,thread_id=thread or self.chat,attachments_root=self.store.root))['items'][0]


@pytest.fixture
def d(tmp_path):
    return Desk(tmp_path)


def test_highlight_pins_authorized_message_and_filing_precedes_pagination(d):
    mid=str(uuid4())
    cp=d.n.write(d.src,dict(messages=[dict(type='human',content=QUESTION),
        dict(type='ai',id=mid,content='📊 原文金额，重复，重复')]))
    body=dict(thread_id=d.src,checkpoint_id=cp,message_id=mid,quote='原文金额')
    post=lambda **kw:d.http.post(d.url+'/highlights',json=body|kw)
    assert post(quote='重复').status_code==409
    assert post(message_id=str(uuid4())).status_code==409
    result=post()
    assert result.status_code==200,result.text
    item=result.json()
    assert item['anchor']==dict(message=mid,turn=1,quote='原文金额')
    assert not item['adopted'] and not item['recall']
    import sqlite3, json
    path=d.store.root.parent/'project-library'/'attachments.sqlite'
    assert not d.get('?view=items&highlights_only=true&thread_id='+d.chat)['items']
    assert d.get('?view=items&highlights_only=true&thread_id='+d.src)['items'][0]['id']==item['id']
    with sqlite3.connect(path) as db:
        saved=json.loads(db.execute('select body from project_work_log where id=?',(item['id'],)).fetchone()[0])
    assert not saved['covered_turns'] and saved['highlight_turns']
    assert d.get('?view=items&tag=会话高亮')['items'][0]['anchor']==item['anchor']
    dest=d.url+'/filing/'+d.src
    put=lambda before,after:d.http.put(dest,json=dict(previous=before,state=after))
    assert put('normal','pinned').status_code==200
    assert d.get('?view=records&limit=1')['records'][0]['thread_id']==d.src
    assert put('normal','archived').status_code==409
    assert put('pinned','archived').status_code==200
    assert all(x['thread_id']!=d.src for x in d.get('?view=records&shelf=active')['records'])
    assert d.get('?view=records&shelf=archived')['records'][0]['thread_id']==d.src
    assert put('archived','normal').status_code==200
    d.index['assignments'][d.src]=d.other
    d.save()
    assert post().status_code==404
    assert put('normal','pinned').status_code==404


def test_mixed_turns_bounded_context_version_and_link(d):
    overview=d.get()
    assert not overview['unavailable'] and not overview['items']
    rows={r['thread_id']:r for r in overview['records']}
    assert rows[d.research]['is_draft']
    src=rows[d.src]
    assert src['question_count']==src['answer_count']==len(src['turns'])==2
    assert src['checkpoint_id'] in src['evidence_url']
    text=d.get('/source/'+d.src)['text']
    assert 'HIDDEN' not in text
    data=d.find()
    first=data['items'][0]
    t=src['turns'][0]
    assert first['text']==text[t['start']:t['end']] and ANSWER in first['text']
    assert 'checkpoint='+src['checkpoint_id'] in first['url']
    assert 'digest='+src['dialogue_sha256'] in first['url']
    assert OTHER not in str(data) and 'HIDDEN' not in str(data)
    assert first['personal_project']['goal']=='人工智能'
    assert OTHER in d.find(question=OTHER)['items'][0]['text']
    d.n.write(d.src,dict(messages=[dict(type='human',content='改问电力')]))
    assert d.read(first['reference'])['text']==first['text']
    assert not d.find()['items']
    with pytest.raises(ValueError):
        d.read(first['reference'],as_of='2024-12-31')
    asyncio.run(authorize(d.service,d.n.rows[d.chat],[first['reference']]))
    with pytest.raises(HTTPException):
        asyncio.run(authorize(d.service,d.n.rows[d.chat],[first['reference']+'x']))


def test_classify_only_selection_recall_two_paths_and_revoke(d):
    item=d.select()
    assert item['tags']==['微软','口径，待核']
    assert not item['adopted']
    path='/items/'+item['id']
    assert d.get(path)['text']==ANSWER
    assert d.get(path+'?offset=2&limit=4')['text']==ANSWER[2:6]
    label=dict(revision=1,title='云业务比较',adopted=True)
    assert d.http.put(d.url+path,json=label).status_code==422
    label.update(note='仅用于列出下季要复核的问题')
    assert d.http.put(d.url+path,json=label).status_code==200
    assert d.http.put(d.url+path,json=label).status_code==409
    for tid in (d.chat,d.research):
        data=d.find(tid)
        assert len(data['items'])==1
        first=data['items'][0]
        assert first['kind']=='project_selection' and first['text']==ANSWER
        assert first['reader_decision']['note']==label['note']
        assert OTHER not in str(data)
        events=[]
        record_discovery(events.append,data,'offline')
        assert [e['event'] for e in events]==['discovery','read']
        assert str(len(ANSWER)) in events[1]['objective'] and ANSWER not in str(events)
        asyncio.run(authorize(d.service,d.n.rows[tid],[first['reference']]))
        require_task_assets(d.store,tid)
    assert d.http.delete(d.url+path+'?revision=1').status_code==409
    assert d.http.delete(d.url+path+'?revision=2').status_code==200
    assert not d.get()['items']
    for tid in (d.chat,d.research):
        with pytest.raises(ProjectAssetUnavailable):
            require_task_assets(d.store,tid)
    fresh=d.n.add()
    d.index['assignments'][fresh]=d.pid
    d.save()
    assert not d.find(fresh)['items']


def test_goal_change_keeps_earliest_and_does_not_move_unassigned_source(d):
    del d.index['assignments'][d.src]
    d.index['projects'][0]['name']='新名字'
    d.save()
    assert not d.find()['items']
    item=d.select()
    assert d.src not in d.http.get('/projects').json()['assignments']
    goal=dict(revision=0,text='电力约束',reason='扩大跟踪范围')
    assert d.http.put(d.url+'/goal',json=goal).status_code==200
    assert d.http.put(d.url+'/goal',json=goal).status_code==409
    overview=d.get()
    assert overview['original_goal']=='人工智能' and overview['current_goal']==goal['text']
    assert [g['mode'] for g in overview['goals']]==['created','user']
    assert d.find()['items'][0]['personal_project']['goal']==goal['text']
    d.index['assignments'][d.src]=d.other
    d.save()
    assert d.http.get(d.url+'/items/'+item['id']).status_code==404
    assert not d.get()['items']
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store,d.chat)


def test_scope_cutoff_original_change_and_immutable_exclusion(d):
    row=d.select()
    assert not d.find(as_of='2024-01-01')['items']
    d.index['assignments'][d.chat]=d.other
    d.save()
    assert not d.find()['items']
    d.n.rows[d.research]['metadata']['exclude_research_history']=True
    with pytest.raises(ValueError):
        d.find(d.research)
    d.n.states[d.src][row['checkpoint_id']]['values']['messages']=[]
    assert d.http.get(d.url+'/items/'+row['id']).status_code==404
    d.n.rows[d.src]['metadata']['owner_id']='somebody-else'
    assert d.http.get(d.url+'/source/'+d.src).status_code==404


def test_report_pin_and_original_hash(d):
    cid=d.n.write(d.research,dict(question='原问',report_version=1,report=dict(narrative_markdown=ANSWER)))
    original=d.get('/source/'+d.research+'?part=report')
    assert original['checkpoint_id']==cid and original['report_version']==1
    body=dict(thread_id=d.research,checkpoint_id=cid,part='report',start=0,end=len(ANSWER),title='待审稿')
    assert d.http.post(d.url+'/items',json=dict(body,sha256='0'*64)).status_code==404
    row=d.http.post(d.url+'/items',json=dict(body,sha256=original['sha256'])).json()
    d.n.write(d.research,dict(report_version=2,report=dict(narrative_markdown='新稿')))
    assert d.get('/items/'+row['id'])['text']==ANSWER
    assert d.get()['items'][0]['report_version']==1


def test_disabled_selection_suppresses_its_turn_only_including_later_appends(d):
    item=d.select(recall=False)
    assert not d.find()['items']
    assert OTHER in d.find(question=OTHER)['items'][0]['text']
    state=next(iter(d.n.states[d.src].values()))
    d.n.write(d.src,dict(messages=state['values']['messages']+[
        dict(type='human',content='核对电网扩建'),dict(type='ai',content='检查电网扩建周期')]))
    assert '电网扩建周期' in d.find(question='电网扩建')['items'][0]['text']
    assert not d.find()['items']
    assert d.get('/items/'+item['id'])['text']==ANSWER


def test_caller_move_blocks_inherited_project_context(d):
    result=d.find()['items'][0]
    assert result['kind']=='project_turn'
    d.index['assignments'][d.chat]=d.other
    d.save()
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store,d.chat)


def test_source_sponsorship_requires_same_project_and_live_permission(d,monkeypatch):
    from sec_agent.agent_runtime import sponsored_sources
    scope=dict(organization_id='o',project_id='p',owner_id=OWNER,thread_id=d.src)
    d.n.rows[d.src]['metadata']['sponsorship']=scope
    assert not d.find()['items']
    d.n.rows[d.chat]['metadata']['sponsorship']=dict(scope,thread_id=d.chat)
    checked=[]
    monkeypatch.setattr(sponsored_sources,'check_access',lambda s,deps:checked.append(s))
    assert ANSWER in d.find()['items'][0]['text']
    assert scope in checked
    def revoked(*_):
        raise ValueError('revoked')
    monkeypatch.setattr(sponsored_sources,'check_access',revoked)
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(d.store,d.chat)


def test_long_turn_bound_and_exact_paged_read(d):
    text=ANSWER+'甲'*5500
    d.n.write(d.src,dict(messages=[dict(type='human',content=QUESTION),dict(type='ai',content=text)]))
    row=d.find()['items'][0]
    assert len(row['text'])==2400 and row['more_text']
    tail=d.read(row['reference'],offset=row['end_offset'])
    assert (row['text']+tail['text']).endswith(text)


@pytest.mark.parametrize('route', ['', '/desk'])
def test_directory_reads_each_version_once_and_rechecks_access(d, monkeypatch, route):
    from apps.workbench.backend.api.v1 import project_work as api

    first = d.select()
    d.select(title='另一个片段', start=first['start'] + 1)
    if route:
        response = d.http.post(d.url + '/desk/questions', json=dict(
            title='云业务', hypothesis='云业务怎么变化？', revision=0))
        assert response.status_code == 200, response.text
    reads, checks = [], []
    native, guard = d.n.get_state, api.authorize

    async def version(tid, checkpoint=None):
        if checkpoint:
            reads.append((tid, checkpoint['checkpoint_id']))
        return await native(tid, checkpoint=checkpoint)

    async def check(service, row, **kwargs):
        if row['thread_id'] == d.src:
            checks.append(d.src)
        return await guard(service, row, **kwargs)

    monkeypatch.setattr(d.n, 'get_state', version)
    monkeypatch.setattr(api, 'authorize', check)
    d.get(route)
    assert reads == [(d.src, first['checkpoint_id'])]
    assert len(checks) == 2

    async def revoke(service, row, **kwargs):
        if row['thread_id'] == d.src and len(checks) == 3:
            raise HTTPException(403, 'withdrawn')
        return await check(service, row, **kwargs)

    monkeypatch.setattr(api, 'authorize', revoke)
    denied = d.http.get(d.url + route)
    assert denied.status_code == 403 and ANSWER not in denied.text
    assert len(reads) == 2


def test_flat_document_batch_checks_every_digest_scope_and_revocation(tmp_path):
    import sqlite3
    from sec_agent.research_foundation import project_asset_access as access

    store = TaskAttachmentStore(tmp_path/'attachments')
    library = TaskAttachmentStore(tmp_path/'project-library')
    with sqlite3.connect(library.path) as db:
        db.execute('CREATE TABLE project_asset_access(scope,kind,asset,revoked)')
        db.executemany('INSERT INTO attachments(id,thread,digest) VALUES (?,?,?)', [('a','p','aa'),('b','p','bb')])
    rows = [dict(project_id='p',source_scope='p',document_id=x,raw_body_sha256=x+x) for x in 'ab']
    tid = str(uuid4())
    access.remember_history_sources(store, tid, rows)
    access.require_task_assets(store, tid)
    for change in [dict(source_scope='other'),dict(raw_body_sha256='changed'),dict(document_id='missing')]:
        with pytest.raises(ProjectAssetUnavailable):
            access._require_documents(store, tid, [rows[0], dict(rows[1], **change)])
    with sqlite3.connect(library.path) as db:
        db.execute("INSERT INTO project_asset_access VALUES ('p','document','b',1)")
    with pytest.raises(ProjectAssetUnavailable):
        access.require_task_assets(store, tid)


def test_chat_header_projection_checks_owner_and_never_falls_back_on_denial(d):
    from unittest.mock import AsyncMock
    from apps.workbench.backend.api.v1.conversations import build_conversations_router

    d.service.audit_root = None
    d.sdk.runs = SimpleNamespace(list=AsyncMock(return_value=[]))
    search = d.n.search
    d.n.get = AsyncMock(side_effect=AssertionError('unexpected full thread read'))

    async def projected(*, select, **kwargs):
        assert set(select) == {'thread_id', 'metadata', 'status'}
        return [{key: row[key] for key in select} for row in await search(**kwargs)]

    d.n.search = projected
    d.http.app.include_router(build_conversations_router(d.service))
    assert d.http.get('/conversations').status_code == 200
    d.n.write(d.src, dict(messages=[dict(type='human', content=QUESTION)]))
    url = '/conversations/' + d.src
    assert d.http.get(url).status_code == 200
    d.n.rows[d.src]['metadata']['owner_id'] = 'different'
    assert d.http.get(url).status_code == 404
    d.n.get.assert_not_awaited()


def test_document_check_uses_scoped_metadata_and_falls_back_for_older_files(tmp_path):
    from sec_agent.research_foundation import project_asset_access as rights

    store = TaskAttachmentStore(tmp_path / 'files')
    origin = dict(document_id='doc', raw_body_sha256='v1', source_scope='s')
    with store.connect() as db:
        db.execute("INSERT INTO attachments(thread,id,digest,body,pages) VALUES('s','doc','v1',zeroblob(500000),'[]')")
        queries = []
        db.set_trace_callback(queries.append)
        assert rights._document_access(db, origin) == 'active'
        query = next(sql for sql in queries if 'FROM attachments ' in sql)
        assert 'COVERING INDEX attachments_metadata' in db.execute(
            'EXPLAIN QUERY PLAN ' + query
        ).fetchone()[3]
        assert rights._document_access(db, dict(origin, source_scope='t')) == 'unavailable'
        assert rights._document_access(db, dict(origin, raw_body_sha256='v2')) == 'unavailable'
        assert rights._document_access(db, dict(origin, source_scope=None)) == 'active'
        db.execute("CREATE TABLE project_asset_access(scope, kind, asset, revoked)")
        db.execute("INSERT INTO project_asset_access VALUES('s','document','doc',1)")
        assert rights._document_access(db, origin) == 'revoked'
        db.execute("DROP INDEX attachments_metadata")
        assert rights._document_access(db, origin) == 'revoked'
        db.execute("INSERT INTO project_asset_access VALUES('s','document','doc',0)")
        assert rights._document_access(db, origin) == 'active'
        assert rights._document_access(db, dict(origin, source_scope='t')) == 'unavailable'


def test_directory_checks_each_authority_once_per_pass_and_observes_revocation(tmp_path, monkeypatch):
    import json
    from sec_agent.research_foundation import project_asset_access as rights
    from sec_agent.research_foundation import project_work as work
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore

    store = TaskAttachmentStore(tmp_path / 'tasks')
    source = TaskAttachmentStore(tmp_path / 'sources')
    other = TaskAttachmentStore(tmp_path / 'other')
    with source.connect() as db:
        db.execute("INSERT INTO attachments(thread,id,digest,pages) VALUES('scope','file','sha','[]')")
    origin = dict(project_id='p', document_id='file', raw_body_sha256='sha', source_scope='scope')
    with store.connect() as db:
        db.execute('CREATE TABLE history_sources(thread TEXT, origin TEXT)')
        for tid, authority in [('a', source), ('b', source), ('c', other)]:
            rights.bind_project_store(db, tid, authority.path)
            db.execute("INSERT INTO history_sources VALUES(?,?)", (tid, json.dumps(origin)))

    opened = []
    native = work.readonly

    def record(path):
        opened.append(path)
        return native(path)

    monkeypatch.setattr(work, 'readonly', record)
    assert rights.directory_dependencies(store, ['a', 'b', 'c']) == {'a': [origin], 'b': [origin]}
    assert opened == [source.path, other.path]
    with source.connect() as db:
        db.execute("CREATE TABLE project_asset_access(scope, kind, asset, revoked)")
        db.execute("INSERT INTO project_asset_access VALUES('scope','document','file',1)")
    assert rights.directory_dependencies(store, ['a', 'b']) == {}
    assert opened == [source.path, other.path, source.path]


def test_pinned_history_tolerates_only_live_progress(monkeypatch):
    from apps.workbench.backend.api.v1 import project_work as api

    reads = api.DirectoryReads(None, 'owner', 'p', {})
    initial = {'thread_id': 't', 'status': 'busy', 'updated_at': '1', 'metadata': {'owner_id': 'owner'}}
    current = dict(initial, status='idle', updated_at='2')
    reads.headers = {'t': (initial, [])}

    async def batch(tids, *, final):
        assert final
        return {'t': (current, [])}

    monkeypatch.setattr(reads, 'batch', batch)
    asyncio.run(reads.recheck(fixed_history=True))
    with pytest.raises(api.work.Conflict):
        asyncio.run(reads.recheck())
    current['metadata'] = {'owner_id': 'different'}
    with pytest.raises(api.work.Conflict):
        asyncio.run(reads.recheck(fixed_history=True))

def test_directory_checks_duplicate_field_bytes_once_per_pass_and_rechecks_expected_digest(tmp_path, monkeypatch):
    import hashlib, json
    from sec_agent.research_foundation import project_asset_access as rights
    from sec_agent.research_foundation import financial_disclosures as fd
    from sec_agent.research_foundation import financial_register as fr
    from sec_agent.research_foundation import project_work as work
    from sec_agent.research_foundation.project_library import project_scope_id

    store = TaskAttachmentStore(tmp_path / 'tasks')
    library = TaskAttachmentStore(tmp_path / 'project-library')
    owner, project, version = OWNER, str(uuid4()), str(uuid4())
    scope = project_scope_id(owner, project)
    file = library.root / 'sec-snapshots' / scope / version / 'source.htm'
    file.parent.mkdir(parents=True)
    file.write_bytes(b'original')
    digest = hashlib.sha256(b'original').hexdigest()
    monkeypatch.setattr(work, 'project', lambda *_: ({}, dict.fromkeys(['a','b','c'],project)))
    monkeypatch.setattr(fr, 'one', lambda db, s, f, rev: dict(
        kind='sec', id=f, revision=rev,
        source=dict(version=version,cik='123',file='source.htm',filed='2025-02-01',
                    sha256='incorrect' if f=='c' else digest)))
    monkeypatch.setattr(fr, 'closure', lambda db, s, r: [r])
    with library.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS project_sec_versions(scope, version, body)')
        db.execute('INSERT INTO project_sec_versions(scope,version,body) VALUES (?,?,?)',
                   (scope, version, json.dumps(dict(status='complete',cik='123'))))
    with store.connect() as db:
        db.execute('CREATE TABLE history_sources(thread TEXT, origin TEXT)')
        for tid in 'abc':
            rights.bind_project_store(db, tid, library.path)
            dep = dict(asset_kind='desk_reference',owner=owner,scope_project=project,field=tid,revision=1)
            db.execute('INSERT INTO history_sources VALUES(?,?)', (tid,json.dumps(dep)))
    counts = []
    original = fd.digest
    def count(data):
        counts.append(len(data))
        return original(data)
    monkeypatch.setattr(fd, 'digest', count)
    assert set(rights.directory_dependencies(store,list('abc'))) == {'a','b'}
    assert len(counts)==1
    file.write_bytes(b'changed')
    assert not rights.directory_dependencies(store,list('abc'))
    assert len(counts)==2

def test_turn_index_is_scoped_rechecked_and_independent_of_sponsorship(tmp_path, monkeypatch):
    import json
    from sec_agent.agent_runtime import sponsored_sources as sources
    from sec_agent.research_foundation import project_asset_access as rights
    from sec_agent.research_foundation import project_work as work

    store = TaskAttachmentStore(tmp_path / 'tasks')
    library = TaskAttachmentStore(tmp_path / 'library')
    p, q = str(uuid4()), str(uuid4())
    rows = [('a', p, 's', 'x'), ('b', p, 's', 'y'), ('c', q, 't', 'x'), ('d', q, 's', 'x')]
    assigned = {'a': p, 'b': p, 'c': q, 'd': q, 's': p, 't': q}
    monkeypatch.setattr(work, 'project', lambda *_: ({}, assigned))
    with library.connect() as db:
        work._init(db)
        work._append(db, OWNER, p, 'note', 1, 'edit',
                     dict(updated_at=work.now(), thread_id='s', recall=False, covered_turns=['x']))
    with store.connect() as db:
        db.execute('CREATE TABLE history_sources(thread TEXT, origin TEXT)')
        for thread, project, src, key in rows:
            rights.bind_project_store(db, thread, library.path)
            dep = dict(asset_kind='project_turn', owner=OWNER, scope_project=project,
                       source_thread=src, keys=[key])
            db.execute('INSERT INTO history_sources VALUES (?,?)', (thread, json.dumps(dep)))
        dep = dict(asset_kind='sponsored_history', scope='grant', dependencies=[])
        db.execute('INSERT INTO history_sources VALUES (?,?)', ('b', json.dumps(dep)))

    builds = []
    original = work._excluded_turns
    def seen(db, owner, pid):
        builds.append((owner, pid))
        return original(db, owner, pid)
    monkeypatch.setattr(work, '_excluded_turns', seen)
    monkeypatch.setattr(sources, 'check_many', lambda checks: None)
    assert set(rights.directory_dependencies(store, list('abcd'))) == {'b', 'c'}
    assert builds == [(OWNER, p), (OWNER, q)]
    with library.connect() as db:
        work._append(db, OWNER, p, 'note', 2, 'edit',
                     dict(updated_at=work.now(), thread_id='s', recall=True, covered_turns=['x']))
    assert set(rights.directory_dependencies(store, list('abcd'))) == {'a', 'b', 'c'}
    def deny(checks):
        raise ValueError('revoked')
    monkeypatch.setattr(sources, 'check_many', deny)
    assert set(rights.directory_dependencies(store, list('abcd'))) == {'a', 'c'}
    assert len(builds) == 6

def test_exact_item_read_reuses_checked_selection_but_revalidates_native_version_and_access(d, tmp_path, monkeypatch):
    from apps.workbench.backend.application import workspace_index as idx

    item = d.select()
    cp = item['checkpoint_id']
    path = '/items/' + item['id']
    root = tmp_path / 'index'
    root.mkdir()
    monkeypatch.setattr(idx, 'directory', lambda: root)
    stamps = ['a']

    def versions(owner, pairs):
        assert owner == OWNER
        return {(tid, cid): (cid, stamps[0]) for tid, cid in pairs if cid}

    monkeypatch.setattr(idx, 'versions', versions)
    original = d.n.get_state
    bodies = []

    async def counted(tid, checkpoint=None):
        bodies.append((tid, checkpoint))
        return await original(tid, checkpoint)

    monkeypatch.setattr(d.n, 'get_state', counted)
    assert d.get('?view=items')['items'][0]['id'] == item['id']
    assert len(bodies) == 1
    assert d.get(path)['text'] == ANSWER
    assert d.get(path + '?revision=1&offset=1&limit=3')['text'] == ANSWER[1:4]
    assert len(bodies) == 1

    # Preserve the original, bounded range even if the latest turn advances.
    d.n.write(d.src, dict(messages=[dict(type='human', content='新问题')]))
    assert d.get(path)['text'] == ANSWER
    d.n.rows[d.src]['metadata']['owner_id'] = 'somebody-else'
    assert d.http.get(d.url + path).status_code == 404
    d.n.rows[d.src]['metadata']['owner_id'] = OWNER
    stamps[0] = 'b'
    d.n.states[d.src][cp]['values']['messages'] = []
    assert d.http.get(d.url + path).status_code == 404


def test_rechecking_item_rejects_a_version_change_while_reading(d, tmp_path, monkeypatch):
    from apps.workbench.backend.application import workspace_index as idx

    item = d.select()
    monkeypatch.setattr(idx, 'directory', lambda: tmp_path)
    sequence = iter(('before', 'after'))
    def changed(owner, pairs):
        return {p: (p[1], next(sequence)) for p in pairs}
    monkeypatch.setattr(idx, 'versions', changed)
    response = d.http.get(d.url + '/items/' + item['id'])
    assert response.status_code == 409
    assert ANSWER not in response.text
