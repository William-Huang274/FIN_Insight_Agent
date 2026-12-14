"""No inference or production credentials. The integration test needs a disposable Postgres."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest

from apps.workbench.backend import model_access as api, private_funding as funding
from sec_agent.adapters import model_controls as controls
from sec_agent.adapters.model_dispatch_store import DispatchBlocked, ModelDispatchStore
from sec_agent.agent_runtime import project_sponsorship as grants, provider_catalog as catalog

PRO = 'deepseek-v4-pro'
FLASH = grants.FLASH


def test_directory_and_separate_currency_balances():
    paths = []
    def serve(req):
        assert req.method == 'GET' and req.url.host == 'api.deepseek.com'
        assert req.headers['authorization'] == 'Bearer fixture'
        paths.append(req.url.path)
        if req.url.path == '/models':
            return httpx.Response(200, json={'data': [{'id': PRO}, {'id': FLASH}]})
        return httpx.Response(200, json=dict(is_available=True, balance_infos=[
            dict(currency=c,total_balance=n,granted_balance='0',topped_up_balance=n)
            for c,n in [('CNY','12.034'), ('USD','0')]]))
    result = catalog.fetch('deepseek','fixture',httpx.MockTransport(serve))
    assert paths == ['/models','/user/balance']
    assert [r['total'] for r in result['balances']] == ['12.034','0']
    visible = catalog.public(result,[FLASH],admin=False)
    assert visible['balances']==[] and visible['balance_status']=='private'
    assert [r['id'] for r in visible['models'] if r['enabled']] == [FLASH]
    assert not catalog.public(dict(result,provider_available=False),[FLASH],admin=True)['models'][0]['enabled']


def test_openai_lists_all_ids_and_never_guesses_money_or_capability():
    ids=['gpt-example','ft:gpt-example:alpha::abc','text-embedding-3-large']
    def serve(req):
        assert str(req.url)=='https://api.openai.com/v1/models' and req.method=='GET'
        return httpx.Response(200,json={'data':[dict(id=m) for m in ids]})
    snap=catalog.fetch('openai','fixture',httpx.MockTransport(serve))
    assert snap['balance_status']=='unsupported' and not snap['balances']
    result=catalog.public(snap,ids,admin=True)
    assert {m['id'] for m in result['models']}==set(ids)
    assert not any(m['enabled'] for m in result['models'])


@pytest.mark.parametrize('status', [301,401,403,429,503])
def test_denials_redirects_and_redaction(status):
    seen=[]
    def serve(req):
        seen.append(req.url.host)
        return httpx.Response(status,headers={'location':'https://example.invalid/'},
                              json={'error':{'message':'credential marker-private expired'}})
    result=catalog.fetch('openai','fixture',httpx.MockTransport(serve))
    assert seen==['api.openai.com'] and 'marker-private' not in str(result)
    assert result['status']==('denied' if status in (401,403) else 'unavailable')
    assert result['models']==[]


def test_cache_isolation_and_rotation(monkeypatch):
    n=[]
    def fake(provider,secret):
        n.append(provider)
        return dict(status='ok',models=['one'])
    monkeypatch.setattr(catalog,'fetch',fake)
    owner=str(uuid4())
    for scope,secret in [(owner,'a'),(owner,'a'),(owner,'b'),(str(uuid4()),'b')]:
        catalog.cached(('organization',scope,'openai'),'openai',secret,False)['models'].clear()
    assert len(n)==3
    assert catalog.cached(('organization',owner,'openai'),'openai','b',False)['models']==['one']


def example():
    return dict(owner_id='member-a',payer_id='org',organization_id=str(uuid4()),project_id=str(uuid4()),
                budget_id='pool',prices=[dict(model=FLASH,currency='CNY')],roles={r:dict(reservation_micros=10,delivery=False)
                for r in ('lead','conversation','specialist')})


def test_tariff_extension_does_not_invalidate_old_signature():
    row=example()
    settings={'project_sponsorships':[row]}
    env={'FINSIGHT_ORGANIZATION_RUNTIME_SECRET':'fixture'*7}
    def sign(m):
        return grants.issue(row,thread_id=str(uuid4()),surface='research_workbench',as_of=None,
                            preferred=None,env=env,model=m)
    old=sign(FLASH)
    with pytest.raises(DispatchBlocked):
        sign(PRO)
    row['additional_models']={PRO:dict(price=dict(model=PRO,currency='CNY'),roles=row['roles'].copy())}
    assert grants.verified(old,settings,env)==row
    chosen=sign(PRO)
    assert grants.verified(chosen,settings,env)==row
    with pytest.raises(DispatchBlocked):
        grants.verified(dict(old,model=PRO),settings,env)
    row['additional_models'][PRO]['price']['version']='changed'
    assert grants.verified(old,settings,env)==row
    with pytest.raises(DispatchBlocked):
        grants.verified(chosen,settings,env)
    assert funding.funded_research({'mode':'normal'},PRO)['model']==PRO
    with pytest.raises(HTTPException):
        funding.funded_research({'mode':'normal','model':PRO},FLASH)


def test_scope_intersection_and_legacy_costs():
    charges=[dict(member=m,thread=t,used_micros=u,held_micros=h,model=FLASH,calls=1)
             for m,t,u,h in [(None,None,15,0),('a','t',3,4),('a','s',9,0),('b','v',2,0)]]
    state=controls.Snapshot('CNY',100,0,{('pool','*'):dict(limit_micros=50),
        ('member','a'):dict(limit_micros=22),('thread','t'):dict(limit_micros=8)},charges)
    assert state.scope()['available_micros']==17
    assert state.scope('b')['available_micros']==17
    assert state.scope('a')['available_micros']==6
    assert state.scope('a','t')['available_micros']==1
    assert state.usage('a','t')[0]['held_micros']==4 and state.usage('a')[0]['calls']==2


@pytest.fixture
def routes(monkeypatch):
    row=example()
    settings={'project_sponsorships':[row]}
    v=SimpleNamespace(row=row, owner=row['owner_id'], admin=True,writes=[],tid=str(uuid4()))
    state=controls.Snapshot('CNY',100,0,{},[])
    async def lookup(owner,project,**kw):
        if owner!=row['owner_id'] or str(project)!=row['project_id']:
            raise HTTPException(403)
        return row
    async def members(*args):
        return [dict(subject=row['owner_id'],active=True,role='admin' if v.admin else 'member')]
    async def thread(tid):
        return dict(thread_id=tid,metadata=dict(owner_id=row['owner_id'],sponsorship=dict(project_id=row['project_id'],
            organization_id=row['organization_id'],preferred_execution_id=None)))
    async def ok(*args):
        pass
    def browser(req):
        if req.headers.get('x-workbench-request')!='1':
            raise HTTPException(403)
    monkeypatch.setattr(api,'service_owner',lambda:v.owner)
    monkeypatch.setattr(api,'settings_now',lambda:settings)
    monkeypatch.setattr(api,'space_business_request',members)
    monkeypatch.setattr(funding,'lookup',lookup)
    monkeypatch.setattr(funding,'permitted',ok)
    monkeypatch.setattr(grants,'for_thread',lambda *a:row)
    budget=SimpleNamespace(store=None,owner='pool-owner',budget='budget')
    monkeypatch.setattr(grants,'account',lambda *a:(budget,{}))
    monkeypatch.setattr(api,'financials',lambda r:(budget,state))
    monkeypatch.setattr(catalog,'personal',lambda *a:[])
    monkeypatch.setattr(catalog,'read',lambda r,p,e,**kw:dict(catalog._empty(p),status='ok',
        models=[FLASH,PRO] if p=='deepseek' else ['gpt-example']))
    monkeypatch.setattr(controls,'write',lambda *a,**kw:v.writes.append(kw))
    app=FastAPI()
    app.include_router(api.router_for(SimpleNamespace(sdk=SimpleNamespace(threads=SimpleNamespace(get=thread))),browser))
    with TestClient(app) as client:
        v.client=client
        yield v


def test_live_identity_required_for_limit_and_usage(routes):
    v=routes
    c=v.client
    status=c.get('/model-access?thread_id='+v.tid)
    assert status.headers['cache-control']=='no-store'
    item=status.json()['items'][0]
    assert item['selected_model']==FLASH and not item['providers'][1]['models'][0]['enabled']
    assert [m['scope'] for m in item['limits']]==['pool','member','thread']
    body=dict(project_id=v.row['project_id'],scope='pool',target_id=item['pool_id'],limit_micros=0,revision=0)
    assert c.put('/model-access/limit',json=body).status_code==403
    c.headers['x-workbench-request']='1'
    assert c.put('/model-access/limit',json=body).status_code==200
    v.admin=False
    assert c.put('/model-access/limit',json=body).status_code==403
    assert c.put('/model-access/limit',json=dict(body,scope='thread',target_id=v.tid)).status_code==200
    assert c.put('/model-access/limit',json=dict(body,limit_micros=True)).status_code==422
    v.owner='other'
    assert c.get('/model-access?thread_id='+v.tid).status_code==404
    assert len(v.writes)==2


def test_status_overlaps_independent_ledgers_and_rechecks_membership(routes, monkeypatch):
    from threading import Barrier
    from sec_agent.agent_runtime import model_choices as mc

    row = routes.row
    row['openai_account'] = dict(budget_id=mc.usd_budget_id(row))
    entered = Barrier(2, timeout=4)
    membership_checks = []

    def read(grant):
        entered.wait()
        usd = grant['budget_id'] != row['budget_id']
        return None, controls.Snapshot('USD' if usd else 'CNY', 42 if usd else 81, 0, {}, [])

    async def members(*_):
        membership_checks.append(1)
        if len(membership_checks) > 1:
            return []
        return [dict(subject=row['owner_id'], active=True, role='admin')]

    monkeypatch.setattr(api, 'financials', read)
    monkeypatch.setattr(api, 'space_business_request', members)
    item = routes.client.get('/model-access').json()['items'][0]
    assert [(a['currency'], a['available_micros']) for a in item['accounts']] == [('CNY', 81), ('USD', 42)]
    assert len(membership_checks) == 1
    assert routes.client.get('/model-access').status_code == 503
    assert len(membership_checks) == 2


def test_defaults_and_zero_draft(routes):
    v=routes
    v.client.headers['x-workbench-request']='1'
    body=dict(project_id=v.row['project_id'],model=PRO,revision=0)
    assert v.client.put('/model-access/default',json=body).status_code==409
    assert v.client.put('/model-access/default',json=dict(body,model=FLASH)).status_code==200
    opts=dict(model=FLASH,thread_id=v.tid,surface='research_workbench',initial_limit=0,creating=True)
    with pytest.raises(HTTPException):
        api.select(v.row,**opts)
    assert api.select(v.row,draft=True,**opts)==FLASH
    assert v.writes[-1]['limit']==0


def test_postgres_shared_ceiling_concurrency_and_replay():
    dsn=os.getenv('FIN_DISPOSABLE_MODEL_CONTROL_DSN')
    if not dsn:
        pytest.skip('requires disposable PostgreSQL')
    store=ModelDispatchStore(dsn)
    store.install()
    owner=str(uuid4())
    store.create_budget(owner,'one','CNY',100,0)
    def change(scope,target,limit,revision=0):
        controls.write(store,owner,'one',actor='admin',scope=scope,target=target,revision=revision,limit=limit)
    change('member','a',50)
    change('pool','*',80)
    change('thread','v',0)
    with pytest.raises(DispatchBlocked):
        change('member','a',70)
    with pytest.raises(DispatchBlocked):
        change('member','a',101,1)
    def reserve(member,thread,key,n=30):
        return store.reserve(owner,'one',key,'fingerprint',n,dict(price=dict(model=PRO),
            sponsored_usage=dict(member=member,thread=thread)),currency='CNY')
    def compete(key):
        try:
            reserve('a',key,key)
            return key
        except DispatchBlocked as error:
            assert str(error)=='model_member_limit_insufficient'
    with ThreadPoolExecutor(max_workers=2) as executor:
        winners=[k for k in executor.map(compete,['first','second']) if k]
    assert len(winners)==1
    key=winners[0]
    store.received(owner,'one',key,{},10)
    assert reserve('a',key,key)['status']=='received'
    with pytest.raises(DispatchBlocked):
        reserve('b','v','no')
    change('thread','v',None,1)
    reserve('b','v','yes',60)
    store.unknown(owner,'one','yes')
    with pytest.raises(DispatchBlocked):
        reserve('b','v','yes',60)
    with pytest.raises(DispatchBlocked):
        reserve('a','t','overflow',11)
    state=controls.snapshot(store,owner,'one')
    assert state.scope('a')['available_micros']==10 and state.scope('b')['held_micros']==60
    assert store.snapshot(owner,'one')['authorized_micros']==100


@pytest.mark.parametrize('study,draft', [(False,False),(False,True),(True,False),(True,True)])
@pytest.mark.parametrize('model,effort', [(PRO,'default'),(PRO,'none'),('gpt-6.2-sol','max'),('gpt-6-luna','default')])
def test_sponsored_model_reaches_native_config_without_paid_dispatch(routes, monkeypatch, study, draft,model,effort):
    from unittest.mock import AsyncMock
    from apps.workbench.backend.api.v1 import conversations as chat, report_sessions as research
    row=routes.row
    row['additional_models']={PRO:dict(price=dict(model=PRO,currency='CNY'),roles=row['roles'])}
    from sec_agent.agent_runtime import model_choices as mc
    row['openai_account'] = dict(budget_id=mc.usd_budget_id(row))
    monkeypatch.setattr(catalog,'read',lambda r,p,e,**kw:dict(catalog._empty(p),status='ok',
        models=[FLASH,PRO] if p=='deepseek' else list(mc.RATES)))
    state=controls.Snapshot('USD',10000000,0,{},[])
    monkeypatch.setattr(api,'financials',lambda r:(None,state))
    owner=row['owner_id']
    monkeypatch.setenv('FINSIGHT_ORGANIZATION_RUNTIME_SECRET','fixture-'*6)
    monkeypatch.setenv('FINSIGHT_PERSONAL_RESEARCH_ENABLED','1')
    monkeypatch.setattr(grants,'settings_from',lambda env:dict(project_sponsorships=[row]))
    monkeypatch.setattr(funding,'service_owner',lambda:owner)
    monkeypatch.setattr(chat,'current_owner',lambda r:owner)
    monkeypatch.setattr(research,'service_owner',lambda:owner)
    rows={}
    async def create(metadata,thread_id):
        rows[thread_id]=dict(thread_id=thread_id,status='idle',metadata=metadata)
        return rows[thread_id]
    async def get(tid):
        return rows[str(tid)]
    sdk=SimpleNamespace(threads=SimpleNamespace(create=create,get=get,get_state=AsyncMock(return_value={'values':{},'next':[]})),
        runs=SimpleNamespace(list=AsyncMock(return_value=[]),create=AsyncMock(return_value=dict(run_id=str(uuid4()),status='pending'))),
        assistants=SimpleNamespace(get_graph=AsyncMock()))
    service=SimpleNamespace(sdk=sdk,owned_thread=get,all_runs=sdk.runs.list,audit_root=None,
        attachment_store=None,artifacts=None,research_profile={'default_question':'A research question'})
    app=FastAPI()
    app.include_router(chat.build_conversations_router(service))
    app.include_router(research.build_report_sessions_router(service))
    root='/research-sessions' if study else '/conversations'
    prompt='Compare two dated financial disclosures.'
    args=(dict(mode='research',question=prompt,defer_start=draft,execution={'mode':'normal','model':FLASH},
               research_as_of='2025-05-08' if draft else None)
          if study else {} if draft else dict(message=prompt))
    with TestClient(app,headers={'x-workbench-request':'1'}) as c:
        r=c.post(root+('/drafts' if draft and not study else ''),json=dict(args,
            sponsorship=dict(project_id=row['project_id'],model=model,reasoning_effort=effort)))
        assert r.status_code==200,r.text
        tid=r.json()['thread_id']
        detail=c.get(root+'/'+tid).json()
        assert detail['sponsorship']['model']==model
        assert detail['reasoning_effort']==detail['sponsorship']['reasoning_effort']==mc.effort_for(model,effort)
        if draft:
            assert not sdk.runs.create.await_count
            r=c.post(root+'/'+tid+('/start' if study else '/messages'),json=None if study else dict(message=prompt))
            assert r.status_code==200,r.text
        assert sdk.runs.create.await_count==1
        cfg=sdk.runs.create.await_args.kwargs['config']['configurable']
        assert (cfg['finsight_execution']['model'] if study else cfg['conversation_model'])==model
        if study:
            cutoff = cfg['finsight_research_as_of']
            assert detail['research_as_of'] == cutoff
            assert rows[tid]['metadata']['sponsorship']['as_of'] == cutoff[:10]
            if draft:
                assert cutoff == '2025-05-08T23:59:59.999999Z'


def test_currency_specific_authority_and_unfunded_draft(routes,monkeypatch):
    from sec_agent.agent_runtime import model_choices as mc
    row=routes.row
    c=routes.client
    c.headers['x-workbench-request']='1'
    name='gpt-6.2-sol'
    monkeypatch.setattr(catalog,'read',lambda r,p,e,**kw:dict(catalog._empty(p),status='ok',
        models=[FLASH] if p=='deepseek' else [name,'gpt-6.2-sol-healthcare','gpt-5']))
    def status():
        item=c.get('/model-access').json()['items'][0]
        view=item['providers'][1]['models']
        assert [m['id'] for m in view if m['primary']]==[name]
        return item,view[0]
    item,view=status()
    assert view['can_draft'] and not view['enabled'] and not item['accounts'][1]['funded']
    opts=dict(model=name,thread_id=routes.tid,surface='research_workbench')
    assert api.select(row,draft=True,**opts)==name
    with pytest.raises(HTTPException):
        api.select(row,**opts)
    body=dict(project_id=row['project_id'],revision=0,model=name,reasoning_effort='high')
    assert c.put('/model-access/default',json=body).status_code==409
    row['openai_account']=dict(budget_id=mc.usd_budget_id(row))
    rules={('default',api.default_key(row)):dict(model=name,reasoning_effort='high',revision=1)}
    yuan=controls.Snapshot('CNY',0,0,rules,[])
    dollars=controls.Snapshot('USD',10000000,0,{},[])
    monkeypatch.setattr(api,'financials',lambda r:(None,yuan if r['budget_id']=='pool' else dollars))
    item,view=status()
    assert view['enabled'] and item['default_reasoning_effort']=='high'
    assert [a['available_micros'] for a in item['accounts']]==[0,10000000]
    assert c.put('/model-access/default',json=body).status_code==200
    assert c.put('/model-access/default',json=dict(body,reasoning_effort='none')).status_code==409
    assert api.select(row,with_effort=True,**dict(opts,model=None))==(name,'high')
    assert api.select(row,with_effort=True,reasoning_effort='default',**opts)==(name,'medium')
    limit=dict(project_id=row['project_id'],revision=0,provider='openai',scope='pool',
               target_id=item['pool_id'],limit_micros=0)
    assert c.put('/model-access/limit',json=limit).status_code==404
    assert c.put('/model-access/limit',json=dict(limit,target_id=item['accounts'][1]['pool_id'])).status_code==200
    assert c.put('/model-access/limit',json=dict(limit,scope='thread',target_id=routes.tid)).status_code==404

def test_two_request_reference_is_not_an_admission_or_ledger_change(monkeypatch):
    row=example()
    assert api.conversation_reserve_example(row,FLASH) is None
    row['prices'][0].update(input_hit=50000,input_miss=2000000,output=8000000)
    row['roles']['conversation']['reservation_micros']=2500000
    amount=api.reserve(row,FLASH,'finsight_general_conversation')
    reference=api.conversation_reserve_example(row,FLASH)
    assert 0<amount<reference
    assert reference==2*api.mc.text_cost(row['prices'][0],131072,32768)
    assert api.reserve(row,FLASH,'finsight_general_conversation')==amount
    monkeypatch.setattr(grants,'offer',lambda row,model:row)
    row['roles']['conversation']['reservation_micros']=1
    assert api.conversation_reserve_example(row,'gpt-6.3-astra')==4221440
