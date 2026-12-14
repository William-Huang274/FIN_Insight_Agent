import asyncio
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi import HTTPException
from test_project_work import Desk, OWNER
from apps.workbench.backend.api.v1.research_cycles import ResearchCycles, Mandate
from sec_agent.research_foundation import analyst_workspace as aw
from sec_agent.agent_runtime.project_asset_tools import workspace_records, Read, Search


def test_cycle_catalog(tmp_path):
    d=Desk(tmp_path)
    engine=ResearchCycles(tmp_path/'project-library')
    ids=[str(uuid4()) for _ in range(2)]
    for origin,ident in zip(('assistant','manual'),ids):
        engine.store.save(OWNER,d.pid,aw.Edit(id=ident,base=0,
            card=dict(kind='document',title='Amazon 研究',origin=origin),
            data={'markdown':'review '*2000}))
    grant=dict(owner_id=OWNER,cycle_catalog=dict(project=d.pid,before='2099-01-01'))
    desk=SimpleNamespace(lib=engine.lib,owner=OWNER,pid=d.pid,cutoff=None,scope=lambda **kw:kw)
    hits,_=asyncio.run(workspace_records(desk,grant,Search(query='AMZN')))
    assert len(hits)==1 and hits[0]['ref']['id']==ids[0] and 'text' not in hits[0]
    q=Read(refs=[hits[0]['ref']])
    rows,deps=asyncio.run(workspace_records(desk,grant,q))
    assert rows[0]['next_offset']==4800 and deps[0]['workspace_id']==ids[0]
    from sec_agent.research_foundation.workspace_catalog import authorized
    with engine.lib.documents.connect() as db:
        db.row_factory = None
        _, assigned = aw.work.project(db, OWNER, d.pid)
        assert authorized(db, OWNER, d.pid, assigned, ids[0], 1, '2099-01-01')
        assert not authorized(db, OWNER, d.pid, assigned, ids[0], 2, '2099-01-01')
        assert db.row_factory is None
    for blocked in ({},dict(grant,exclude_research_history=True),dict(grant,owner_id='different')):
        assert asyncio.run(workspace_records(desk,blocked,Search()))==([],[])
        with pytest.raises(aw.work.Unavailable):
            asyncio.run(workspace_records(desk,blocked,q))
    engine.store.save(OWNER,d.pid,aw.Edit(id=ids[0],base=1,
        card=dict(kind='document',title='Amazon 研究',origin='assistant',archived=True)))
    with pytest.raises(aw.work.Unavailable):
        asyncio.run(workspace_records(desk,grant,q))


@pytest.mark.parametrize('mode',['success','unknown','uncertain','pause','resume'])
def test_cycle_worker(tmp_path,mode):
    d=Desk(tmp_path)
    ids=[d.src,d.chat,d.research]
    runner=ResearchCycles(tmp_path/'project-library')
    mandate=Mandate(id=uuid4(),project=uuid4(),question='What has changed since our last model?',
        stages=[dict(model=m,limit=5000000) for m in ('gpt-6.3-astra','gpt-6.2-sol','gpt-6.3-astra')],
        catalog=True,workbook_access=True,confirm=True)
    calls=[]
    async def create(body,request,grant):
        i=len(calls)
        calls.append(body.message)
        assert bool(grant)==(i==0)
        assert body.workbook_access==(i==0)
        assert body.exclude_research_history==(i!=0)
        if mode=='uncertain':raise TimeoutError
        return dict(thread_id=ids[i],run_id=ids[i])
    async def runs(tid,limit):
        return [dict(status='error' if mode=='resume' and tid==ids[1] else 'success',run_id=tid,
                     usage={'unknown_or_pending_requests':int(mode=='unknown')})]
    async def read(tid,request,response,view):
        return dict(thread_id=str(tid),personal_project_id=d.pid,runs=await runs(str(tid),1),
            checkpoint_id=str(uuid4()),messages=[dict(role='assistant',content='draft-'+str(tid))])
    runner.enqueue(OWNER,d.pid,mandate)
    key=(OWNER,d.pid,str(mandate.id))
    with pytest.raises(HTTPException):
        runner.enqueue(OWNER,d.pid,mandate)
    if mode=='pause':runner.status(key,True)
    for i in range(7):
        runner=ResearchCycles(tmp_path/'project-library')
        runner.sdk=SimpleNamespace(runs=SimpleNamespace(list=runs))
        runner.bind(create,read)
        with runner.lib.documents.connect() as db:
            db.execute('update research_cycles set due=0')
        job=runner.claim()
        if not job:break
        assert not runner.claim()
        asyncio.run(runner.process(*job))
    assert runner.status(key)['status']==dict(pause='paused',success='done').get(mode,'blocked')
    if mode=='success':
        assert len(calls)==3 and ids[0] not in calls[1] and ids[0] in calls[2] and ids[1] in calls[2]
    elif mode=='resume':
        assert len(calls)==2
        rev=runner.status(key)['revision']
        with pytest.raises(HTTPException):
            asyncio.run(runner.continue_failed(key,rev-1,None))
        new=asyncio.run(runner.continue_failed(key,rev,None))
        with pytest.raises(HTTPException):
            asyncio.run(runner.continue_failed(key,rev,None))
        copy=runner.store.read(OWNER,d.pid,new['id'])
        assert [s['state'] for s in copy['data']['researchCycle']['stages']]==['done','ready','ready']
        assert {r['id'] for r in copy['sources']}=={ids[0]}
        assert runner.status(key)['status']=='blocked'
    else:
        assert len(calls)==int(mode!='pause')


def test_directory_reconnect_is_read_only(monkeypatch):
    import httpx
    from sec_agent.agent_runtime import provider_catalog as pc
    monkeypatch.setattr(pc.time,'sleep',lambda _:None)
    seen=[]
    def get(request):
        seen.append(request.method)
        if len(seen)==1:
            raise httpx.ConnectError('test')
        if len(seen)==2:
            return httpx.Response(503)
        return httpx.Response(200,json={'data':[{'id':'test-model'}]})
    assert pc.fetch('openai','test',httpx.MockTransport(get))['models']==['test-model']
    assert seen==['GET']*3
    def deny(request):
        seen.append(request.method)
        return httpx.Response(403)
    assert pc.fetch('openai','test',httpx.MockTransport(deny))['status']=='denied'
    assert len(seen)==4
