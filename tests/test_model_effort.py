"""Offline wire qualification. No real provider request, login, or production writes."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from langchain.agents import create_agent
from langchain.agents.middleware.types import ModelResponse, ModelRequest
from langchain_core.messages import HumanMessage, ToolMessage
from pydantic import SecretStr

from sec_agent.adapters import model_controls as controls
from sec_agent.adapters.model_dispatch_store import ModelDispatchStore, DispatchBlocked
from sec_agent.agent_runtime import model_choices as mc, openai_research as transport
from sec_agent.agent_runtime import project_sponsorship as policy, model_dispatch_guard as guard
from sec_agent.agent_runtime.case_review_agent import case_chat_model, CaseModelAudit
from sec_agent.agent_runtime.deepseek_structured_agents import DeepSeekModelProfile, TokenBudgetBasis

ROOT = Path(__file__).resolve().parents[1]
SOL='gpt-6.2-sol'


def build(name=SOL, effort='high'):
    spec=json.loads((ROOT/'configs/research/runtime/conversation.json').read_text(encoding='utf8'))
    mc.configure_node(spec,effort,model=name)
    profile=DeepSeekModelProfile.model_validate(spec['profile'])
    basis=TokenBudgetBasis.model_validate_json(json.dumps(spec['budget']))
    model=case_chat_model(profile,basis,SimpleNamespace(base_url='https://api.deepseek.com'),
                          SecretStr('offline'),context_editing=spec['context_editing'],streaming=True)
    return model,profile,basis


@pytest.mark.parametrize("name", [SOL, "gpt-6.3-astra"])
def test_cache_layout_preserves_prefix_and_counts_dynamic_guidance(name, monkeypatch):
    from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
    from langchain.agents.middleware import ModelRequest
    from sec_agent.agent_runtime.context_navigation import ContextOrientationMiddleware
    model, _, _ = build(name)
    call = AIMessage(content="", tool_calls=[dict(name="query", id="r", args={})])
    result = ToolMessage(name="query", content="user-data-canary-91f7", tool_call_id="r")
    before = [HumanMessage(id="question", content="source?"), call, result]
    after = before + [AIMessage(id="answer", content="done"), HumanMessage(id="followup", content="next")]
    def wire(seq):
        req = ModelRequest(model=model, messages=seq, state=dict(messages=seq), tools=[],
                           system_message=SystemMessage(content="Stable research boundaries"))
        req = ContextOrientationMiddleware.orient(req)
        memo = AIMessage(content="unverified " + str(len(seq)), additional_kwargs={"fin_judgments":True})
        return model._get_request_payload([req.system_message, memo, *seq])
    first, second = wire(before), wire(after)
    assert first["input"][:4] == second["input"][:4]
    assert first["input"][3]["type"] == "function_call_output"
    assert first["input"][-1] == dict(role="assistant", content="unverified 3")
    assert "Context regions" in first["instructions"] and first["instructions"] != second["instructions"]
    assert "user-data-canary-91f7" not in first["instructions"]
    assert first["input"][3]["output"] == result.content
    assert "unverified 3" not in first["instructions"]
    sent = {}
    monkeypatch.setattr(type(model), "_post", lambda _, path, body: sent.update(body) or {"input_tokens": 128})
    assert model.count(first) == 128 and sent["instructions"] == first["instructions"]
    assert sent["input"] == first["input"] and first["store"] is False
    assert "instructions" not in model._get_request_payload(before)


@pytest.mark.parametrize('name', [*mc.RATES,'deepseek-flash','deepseek-v4-pro'])
def test_wire(name):
    for level in [None,*mc.efforts(name)]:
        model,profile,basis=build(name,level)
        payload=model._get_request_payload([HumanMessage(content='ordinary request')])
        assert payload['model']==name and model.max_retries==0
        if name in mc.RATES:
            assert payload['reasoning']['effort']==(level or 'medium')
            assert payload['store'] is False and payload['max_output_tokens']==basis.max_output_tokens
            assert 'extra_body' not in payload
            with pytest.raises(DispatchBlocked):
                model.invoke('no admission')
        else:
            assert payload['extra_body']['thinking']['type']==('enabled' if level and level!='none' else 'disabled')
            if level and level!='none':
                assert payload['reasoning_effort']==level
            else:
                assert not payload.get('reasoning_effort')
    with pytest.raises(ValueError):
        build(name,'unsupported')


def test_signed_thread_and_account_rotation():
    row=dict(owner_id='a',payer_id='payer',budget_id='old',organization_id=str(uuid4()),
             project_id=str(uuid4()),prices=[dict(model=policy.FLASH)],roles={'lead':dict(delivery=False)})
    env={'FINSIGHT_ORGANIZATION_RUNTIME_SECRET':'test'*12}
    settings=dict(project_sponsorships=[row])
    def issue(**kwargs):
        return policy.issue(row,thread_id=str(uuid4()),surface='research_workbench',as_of=None,
                            preferred=None,env=env,**kwargs)
    old=issue()
    draft=issue(model=SOL,reasoning_effort='max')
    assert not mc.funded(row)
    row['openai_account']=dict(budget_id=mc.usd_budget_id(row))
    assert mc.funded(row)
    assert mc.usd_budget_id(dict(row,project_id=str(uuid4())))==mc.usd_budget_id(row)
    for scope in [old,draft]:
        assert policy.verified(scope,settings,env)==row
    with pytest.raises(DispatchBlocked):
        policy.verified(dict(draft,reasoning_effort='low'),settings,env)
    with pytest.raises(ValueError):
        issue(model=SOL,reasoning_effort='none')
    assert not mc.funded(dict(row,openai_account=dict(budget_id='old')))


def receipt(tool=False):
    return dict(id='resp_offline',status='completed',model=SOL,usage=dict(input_tokens=1000,output_tokens=100,
        input_tokens_details=dict(cached_tokens=200,cache_write_tokens=300),output_tokens_details=dict(reasoning_tokens=60)),
        output=[dict(type='reasoning',encrypted_content='sealed',summary=[]),
                dict(type='function_call',call_id='c1',name='read_value',arguments='{"year":2025}')]
        if tool else [dict(type='message',content=[dict(type='output_text',text='finished')])])


def test_usage_and_replay_inputs():
    model,_,_=build()
    first=transport.decode(receipt(True),SOL).generations[0].message
    second=model._get_request_payload([HumanMessage(content='q'),first,ToolMessage(content='v',tool_call_id='c1')])
    assert [x.get('type') for x in second['input']]==[None,'reasoning','function_call','function_call_output']
    assert second['input'][1]['encrypted_content']=='sealed'
    edited=first.model_copy(update={'content':'replacement'})
    assert 'sealed' not in str(model._get_request_payload([edited]))
    prices=guard.TokenPrices(**mc.price(SOL))
    assert prices.cost(ModelResponse(result=[first]))==2770
    del first.response_metadata['fin_openai_usage']['input_tokens_details']['cache_write_tokens']
    assert prices.cost(ModelResponse(result=[first])) is None
    assert mc.charge(SOL,272000,0,0,10)==544100
    assert mc.charge(SOL,272001,0,0,10)==1088154
    with pytest.raises(ValueError):
        mc.charge(SOL,500,400,200,0)


@pytest.fixture
def funded():
    dsn=os.getenv('FIN_DISPOSABLE_MODEL_CONTROL_DSN')
    if not dsn:
        pytest.skip('requires disposable PostgreSQL')
    db=ModelDispatchStore(dsn)
    db.install()
    owner=str(uuid4())
    db.create_budget(owner,'usd','USD',10000000,0)
    db.create_budget(owner,'cny','CNY',20000000,0)
    auth=[]
    g=guard.ModelDispatchGuard(db,owner=owner,budget='usd',prices=guard.TokenPrices(**mc.price(SOL)),
        reservation_micros=1,reservation_basis='offline qualification',delivery=False,serial=True,
        authorize=lambda:auth.append(True),sponsored_usage={'member':'a','thread':'t'})
    return db,owner,g,auth


def mock_wire(monkeypatch, tool=False, fail=False):
    sent=[]
    def post(self,request):
        url=str(request.url)
        assert request.headers['Authorization']=='Bearer offline'
        assert url.startswith('https://api.openai.com/v1/responses')
        sent.append((url,json.loads(request.content)))
        if url.endswith('input_tokens'):
            return httpx.Response(200,json={'input_tokens':1000})
        if fail:
            raise httpx.ReadTimeout('offline')
        assert sent[-1][1]['stream'] is True
        event=dict(type='response.completed',response=receipt(tool and len(sent)==2))
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
                              text='data: '+json.dumps(event)+'\n\n')
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',post)
    return sent


def test_reconnect_keeps_one_reservation(funded,monkeypatch):
    import ssl
    db,owner,g,_=funded
    model,profile,basis=build()
    calls=[]
    def handle(self,r):
        calls.append(r.url.path)
        if r.url.path.endswith('input_tokens'):
            return httpx.Response(200,json={'input_tokens':1000})
        if len(calls)==2:
            r.extensions['trace']('connection.start_tls.started',{})
            raise httpx.ConnectError('mock') from ssl.SSLEOFError()
        event=dict(type='response.completed',response=receipt(False))
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
                              text='data: '+json.dumps(event)+'\n\n')
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',handle)
    monkeypatch.setattr('time.sleep',lambda _:None)
    monkeypatch.setattr(guard,'get_config',lambda:{'configurable':{'thread_id':'t','__pregel_task_id':'step'}})
    req=ModelRequest(model=model,messages=[HumanMessage(content='q')],state={})
    for _ in range(2):
        prior=g.prepare(req,actor='lead',basis=basis,profile=profile)
        g.run_sync(prior,lambda _:ModelResponse(result=[model.invoke('q')]),replay_sink=lambda _:None)
    scope=controls.snapshot(db,owner,'usd').scope()
    assert scope['used_micros']==2770 and scope['held_micros']==0 and len(calls)==3


def test_agent_calls_tool_under_real_db_ceiling(funded,monkeypatch):
    db,owner,g,auth=funded
    sent=mock_wire(monkeypatch,tool=True)
    model,profile,basis=build()
    public=[]
    audit=CaseModelAudit(actor='conversation',profile=profile,basis=basis,public_sink=public.append,
                         private_sink=lambda x:None,dispatch_guard=g)
    def read_value(year:int)->str:
        """Read the requested year."""
        return str(year)
    agent=create_agent(model=model,tools=[read_value],middleware=[audit])
    result=asyncio.run(agent.ainvoke({'messages':[HumanMessage(content='q')]},
                        config={'configurable':{'thread_id':'t'}}))
    assert result['messages'][-1].content=='finished'
    assert len(sent)==4 and auth
    assert sent[-1][1]['input'][-1]['output']=='2025'
    assert 'sealed' not in str(public)
    assert controls.snapshot(db,owner,'usd').scope('a','t')['used_micros']==5540
    assert controls.snapshot(db,owner,'cny').scope()['available_micros']==20000000


@pytest.mark.parametrize('fail',[False,True])
def test_preflight_replay_and_unknown(funded,monkeypatch,fail):
    db,owner,g,_=funded
    sent=mock_wire(monkeypatch,fail=fail)
    model,profile,basis=build()
    msgs=[HumanMessage(content='q')]
    req=ModelRequest(model=model,messages=msgs,state={})
    monkeypatch.setattr(guard,'get_config',lambda:{'configurable':{'thread_id':'t','__pregel_task_id':'step'}})
    def prepare():
        return g.prepare(req,actor='lead',basis=basis,profile=profile)
    def run(prior,change=False):
        return g.run_sync(prior,lambda _:ModelResponse(result=[model.invoke('changed' if change else msgs)]),
                          replay_sink=lambda x:None)
    floor=mc.charge(SOL,3048,0,3048,basis.max_output_tokens)
    def set_limit(value,revision):
        controls.write(db,owner,'usd',actor='a',scope='thread',target='t',revision=revision,limit=value)
    set_limit(floor-1,0)
    with pytest.raises(DispatchBlocked):
        prepare()
    assert len(sent)==1 and sent[0][0].endswith('input_tokens')
    set_limit(floor,1)
    first=prepare()
    assert controls.snapshot(db,owner,'usd').scope()['held_micros']==floor
    if fail:
        with pytest.raises(DispatchBlocked):
            run(first)
        with pytest.raises(DispatchBlocked):
            prepare()
        assert controls.snapshot(db,owner,'usd').scope()['held_micros']==floor
    else:
        assert run(first).result[0].content=='finished'
        assert run(prepare()).result[0].content=='finished'
        assert controls.snapshot(db,owner,'usd').scope()['used_micros']==2770
    assert len(sent)==3


def test_unknown_is_local_to_one_request_and_limited_to_owner(funded,monkeypatch):
    db,owner,g,_=funded
    model,profile,basis=build()
    request=ModelRequest(model=model,messages=[HumanMessage(content='q')],state={})
    step={'thread_id':'t','__pregel_task_id':'old'}
    monkeypatch.setattr(guard,'get_config',lambda:{'configurable':step})
    def prepare():
        return g.prepare(request,actor='lead',basis=basis,profile=profile)
    def run(call):
        return g.run_sync(call,lambda _:ModelResponse(result=[model.invoke('q')]),replay_sink=lambda _:None)
    sent=mock_wire(monkeypatch,fail=True)
    first=prepare()
    with pytest.raises(DispatchBlocked,match='read_timeout'):
        run(first)
    with pytest.raises(DispatchBlocked,match='unresolved_no_retry'):
        prepare()
    assert len(sent)==2
    held=controls.snapshot(db,owner,'usd').scope()['unknown_micros']
    assert held>0
    calls=controls.unsettled_calls(g,'a','t','USD')
    assert len(calls)==1 and calls[0]['call_id']==first['call_id'] and calls[0]['held_micros']==held
    assert not controls.unsettled_calls(g,'other','t','USD')
    assert not controls.unsettled_calls(g,'a','other','USD')
    sent=mock_wire(monkeypatch)
    step['__pregel_task_id']='new'
    call=prepare()
    pending=controls.snapshot(db,owner,'usd').scope()
    assert pending['pending_micros']==held and pending['available_micros']==10000000-2*held
    assert run(call).result[0].content=='finished'
    assert run(prepare()).result[0].content=='finished' and len(sent)==2
    state=controls.snapshot(db,owner,'usd')
    assert state.scope()['available_micros']==10000000-held-2770
    assert state.scope()['unknown_micros']==held and state.scope()['pending_micros']==0


@pytest.mark.parametrize('failure,charge',[('connect',0),('rejected',0),('failed_usage',2770)])
def test_known_failure_reconciles_without_becoming_replayable(funded,monkeypatch,failure,charge):
    db,owner,g,_=funded
    model,profile,basis=build()
    req=ModelRequest(model=model,messages=[HumanMessage(content='q')],state={})
    monkeypatch.setattr(guard,'get_config',lambda:{'configurable':{'thread_id':'t','__pregel_task_id':'step'}})
    sent=[]
    def respond(self,request):
        sent.append(request.url.path)
        if request.url.path.endswith('input_tokens'):
            return httpx.Response(200,json={'input_tokens':1000})
        if failure=='connect':
            raise httpx.ConnectTimeout('offline')
        if failure=='rejected':
            return httpx.Response(401,json={'error':{'code':'invalid_api_key'}})
        event=dict(type='response.failed',response=dict(receipt(False),status='failed'))
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
                              text='data: '+json.dumps(event)+'\n\n')
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',respond)
    def run():
        prior=g.prepare(req,actor='lead',basis=basis,profile=profile)
        return g.run_sync(prior,lambda _:ModelResponse(result=[model.invoke('q')]),replay_sink=lambda _:None)
    with pytest.raises(DispatchBlocked):
        run()
    with pytest.raises(DispatchBlocked,match='prior_dispatch_failed_no_retry'):
        run()
    scope=controls.snapshot(db,owner,'usd').scope()
    assert scope['used_micros']==charge and scope['held_micros']==0 and len(sent)==2


def test_parallel_sponsored_requests_respect_remaining_member_cap(funded):
    from concurrent.futures import ThreadPoolExecutor
    db,owner,g,_=funded
    controls.write(db,owner,'usd',actor='a',scope='member',target='a',revision=0,limit=150)
    def reserve(key):
        return db.reserve(owner,'usd',key,key,50,dict(sponsored_usage=dict(member='a',thread=key)),currency='USD')
    reserve('old')
    db.unknown(owner,'usd','old')
    def race(i):
        try:
            reserve(str(i))
            return True
        except DispatchBlocked as exc:
            assert 'member_limit_insufficient' in str(exc)
            return False
    with ThreadPoolExecutor(max_workers=5) as pool:
        assert sum(pool.map(race, range(5)))==2
    state=controls.snapshot(db,owner,'usd')
    assert state.scope('a')['available_micros']==0 and state.scope('a')['pending_micros']==100
    assert state.scope('b')['available_micros']==10000000-150


def test_real_http_graph_and_public_reader_before_terminal(funded,monkeypatch,tmp_path):
    """The HTTP server cannot finish until the graph consumer reads the public preview."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from apps.workbench.backend import generation_view
    from apps.workbench.backend.api.v1.report_sessions import public_event, public_run_usage
    from sec_agent.agent_runtime.report_session import session_audit_sinks
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore

    db,owner,g,_=funded
    model,profile,basis=build()
    thread,run=str(uuid4()),str(uuid4())
    g.sponsored_usage['thread']=thread
    allow=threading.Event()
    arrivals=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            arrivals.append(self.path)
            self.send_response(200)
            if self.path.endswith('input_tokens'):
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(b'{"input_tokens":1000}')
                return
            assert payload['stream'] and not payload['store']
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            result=receipt(False)
            def send(kind,**kw):
                self.wfile.write(('event: '+kind+'\ndata: '+json.dumps(dict(type=kind,**kw))+'\n\n').encode())
                self.wfile.flush()
            send('response.created',response=dict(id=result['id']))
            send('response.output_item.added',output_index=0,item=dict(type='message',role='assistant',id='msg'))
            send('response.output_text.delta',output_index=0,item_id='msg',delta='finish')
            if allow.wait(15):
                send('response.output_text.delta',output_index=0,item_id='msg',delta='ed')
                send('response.completed',response=result)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    monkeypatch.setattr(transport,'_endpoint','http://127.0.0.1:'+str(server.server_port))
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    pub,priv=session_audit_sinks(tmp_path/thread/run)
    audit=CaseModelAudit(actor='conversation',profile=profile,basis=basis,public_sink=pub,
                         private_sink=priv,dispatch_guard=g,stream_public=True)
    agent=create_agent(model=model,tools=[],middleware=[audit])
    async def running(*args):
        return dict(status='running')
    store=TaskAttachmentStore(tmp_path/'attachments')
    service=SimpleNamespace(attachment_store=store,audit_root=tmp_path,
                            sdk=SimpleNamespace(runs=SimpleNamespace(get=running)))

    async def run_graph():
        seen=[]
        async for value in agent.astream({'messages':[HumanMessage(content='q')]},
                config={'configurable':{'thread_id':thread}},stream_mode='custom'):
            if value.get('event')!='generation':
                continue
            event=public_event(value)
            async def allowed(*_): return True
            monkeypatch.setattr(generation_view, 'allowed', allowed)
            await generation_view.live(service,thread,run,event,owner='a')
            seen.append(event['status'])
            if event['status']=='writing':
                if not allow.is_set():
                    assert event.get('preview_text')=='finish'
                    assert controls.snapshot(db,owner,'usd').scope()['pending_micros']>0
                    allow.set()
                else:
                    # A slow ledger read can cross the preview throttle interval.
                    # Only the second delta may be visible after the barrier.
                    assert event.get('preview_text')=='finished'
        assert seen in (['connecting','accepted','writing','completed'],
                        ['connecting','accepted','writing','writing','completed'])
    try:
        asyncio.run(run_graph())
    finally:
        allow.set()
        server.shutdown()
        server.server_close()
        worker.join(3)
    events,usage=public_run_usage(tmp_path,thread,run)
    assert usage['recorded_requests']==1 and usage['reported_requests']==1
    assert [e['status'] for e in events if e['event']=='generation']==['completed']
    assert len(arrivals)==2 and controls.snapshot(db,owner,'usd').scope()['used_micros']==2770


def test_prior_signed_chat_upgrades_only_the_output_allowance():
    from hashlib import sha256
    from apps.workbench.backend.model_access import reserve
    row=dict(owner_id='a',payer_id='payer',budget_id='old',organization_id=str(uuid4()),
             project_id=str(uuid4()),prices=[dict(model=policy.FLASH)],roles={'conversation':dict(delivery=False)})
    env={'FINSIGHT_ORGANIZATION_RUNTIME_SECRET':'test'*12}
    settings=dict(project_sponsorships=[row])
    surface='finsight_general_conversation'
    scope=policy.issue(row,thread_id=str(uuid4()),surface=surface,as_of=None,preferred=None,
                       env=env,model=SOL,reasoning_effort='high')
    scope.pop('signature')
    legacy=mc.openai_offer(row,SOL,legacy_signature=True)
    assert legacy['roles']['conversation']['reservation_micros']==35120
    scope['policy']=sha256(policy.encoded(legacy)).hexdigest()
    scope['signature']=policy.sign(b'thread',policy.encoded(scope),env)
    assert policy.verified(scope,settings,env)==row
    _,_,basis=build()
    assert basis.max_output_tokens==mc.CHAT_OUTPUT_TOKENS==32768
    assert reserve(row,SOL,surface)==mc.charge(SOL,2048,0,2048,basis.max_output_tokens)
    row['payer_id']='different'
    with pytest.raises(DispatchBlocked):
        policy.verified(scope,settings,env)


@pytest.mark.parametrize('reason',[None,'max_output_tokens','content_filter'])
def test_long_tool_and_answer_or_incomplete_stops_once(funded,monkeypatch,reason):
    from sec_agent.agent_runtime.generation_activity import failure_fields
    db,owner,g,_=funded
    sent=[]
    executed=[]
    long='核对每一行金额和期间。'*1200
    def post(self,request):
        if str(request.url).endswith('input_tokens'):
            return httpx.Response(200,json={'input_tokens':24000})
        payload=json.loads(request.content)
        assert payload['max_output_tokens']==32768 and payload['stream']
        sent.append(True)
        data=receipt(len(sent)==1)
        data['usage'].update(input_tokens=24000,output_tokens=32768 if reason else 16000)
        if len(sent)==1:
            data['output'][-1].update(name='write_note',arguments=json.dumps({'body':long},ensure_ascii=False))
        else:
            data['output'][-1]['content'][0]['text']=long
        if reason:
            data.update(status='incomplete',incomplete_details={'reason':reason})
            if reason=='max_output_tokens':
                data['output'][-1]['arguments']=data['output'][-1]['arguments'][:-2]
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
            text='data: '+json.dumps(dict(type='response.'+data['status'],response=data))+'\n\n')
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',post)
    model,profile,basis=build()
    events=[]
    audit=CaseModelAudit(actor='conversation',profile=profile,basis=basis,public_sink=events.append,
                         private_sink=lambda x:None,dispatch_guard=g)
    def write_note(body:str)->str:
        """Save one complete note."""
        executed.append(body)
        return 'saved'
    agent=create_agent(model=model,tools=[write_note],middleware=[audit])
    def invoke():
        return asyncio.run(agent.ainvoke({'messages':[HumanMessage(content='q')]},
                           config={'configurable':{'thread_id':'t'}}))
    if reason:
        with pytest.raises(ValueError) as err:
            invoke()
        assert len(sent)==1 and not executed
        fields=failure_fields(err.value)
        assert (fields['error_code']=='max_output_tokens')==(reason=='max_output_tokens')
        if reason=='max_output_tokens':
            assert '32,768' in fields['objective']
    else:
        assert invoke()['messages'][-1].content==long
        assert len(sent)==2 and executed==[long]
    assert controls.snapshot(db,owner,'usd').scope('a','t')['used_micros']>0
