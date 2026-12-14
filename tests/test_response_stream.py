"""Synthetic protocol and access checks. No external provider or persistent user data."""
import asyncio
import json
import socket
import threading
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from apps.workbench.backend import generation_view
from apps.workbench.backend.api.v1.report_sessions import public_event, public_run_usage
from sec_agent.agent_runtime import response_stream as wire
from sec_agent.agent_runtime.generation_activity import Generation, path_for
from sec_agent.agent_runtime.report_session import session_audit_sinks

URL = 'https://example.invalid/responses'
HEADERS = {'content-type': 'text/event-stream', 'x-request-id': 'req_test'}
CREATED = dict(type='response.created', response=dict(id='resp_test'))
FINAL = dict(type='response.completed', response=dict(id='resp_test', status='completed', output=[]))


def frame(data):
    return ('data: ' + json.dumps(data, ensure_ascii=False) + '\r\n\r\n').encode()


@pytest.mark.parametrize("mode",["recover","cancel","started","received","unknown"])
def test_tls_reconnect_boundary(monkeypatch,mode):
    attempts,delays,logs=[],[],[]
    class Observer:
        closed=False
        call_id="local"
        def diagnostic(self,fields):
            logs.append(fields)
        def __call__(self,*args,**kw):
            pass
    observer=Observer()
    def sleep(delay):
        delays.append(delay)
        observer.closed=mode=="cancel"
    def handle(self,r):
        attempts.append(r.content)
        trace=r.extensions["trace"]
        if len(attempts)==3:
            return httpx.Response(200,headers=HEADERS,content=frame(CREATED)+frame(FINAL))
        if mode=="started":
            trace("http11.send_request_headers.started",{})
        if mode=="received":
            trace("http11.receive_response_headers.complete",{})
        if mode!="unknown":
            trace("connection.start_tls.started",{})
            trace("connection.start_tls.failed",{})
        raise httpx.ConnectError("mock") from wire.ssl.SSLEOFError()
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',handle)
    monkeypatch.setattr('time.sleep',sleep)
    token=wire.progress.set(observer)
    try:
        if mode=="recover":
            assert wire.post(URL,{},'offline',30)==FINAL['response']
            assert len(attempts)==3 and len(set(attempts))==1 and delays==[1,3]
            assert [r['connection_attempt'] for r in logs]==[1,2,3]
        else:
            with pytest.raises(wire.ResponseFailure) as err:
                wire.post(URL,{},'offline',30)
            assert len(attempts)==1
            if mode in ('started','received','unknown'):
                assert not delays and not err.value.rejected
    finally:
        wire.progress.reset(token)


def test_single_dispatch_transport_reuse(monkeypatch):
    # The guard counts and executes in different workers. A fresh invocation
    # must never inherit connection state from a previous user's dispatch.
    seen = []
    def request(self, req):
        seen.append((self, req.headers.get("cookie"), req.extensions['timeout']['read']))
        if req.url.path.endswith('/input_tokens'):
            return httpx.Response(200, json={'input_tokens':2000},headers={'set-cookie':'temporary=yes; Path=/'})
        return httpx.Response(200, headers=HEADERS, content=frame(CREATED)+frame(FINAL))
    monkeypatch.setattr(httpx.HTTPTransport,'handle_request',request)
    async def run():
        for _ in range(2):
            with wire.dispatch_connection():
                await asyncio.to_thread(wire.post, URL+'/input_tokens', {}, 'offline', 30)
                await asyncio.to_thread(wire.post, URL, {}, 'offline', 30)
            assert wire._dispatch.get() is None
    asyncio.run(run())
    assert len(seen)==4 and all(cookie is None for _,cookie,_ in seen)
    assert seen[0][0] is seen[1][0] and seen[2][0] is seen[3][0] and seen[1][0] is not seen[2][0]
    assert [r for _,_,r in seen]==[30,240,30,240]


def install(monkeypatch, answer):
    sent = []

    def request(self, req):
        sent.append(req)
        return answer()
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', request)
    return sent


@pytest.mark.parametrize('exc,code', [
    (httpx.PoolTimeout, 'pool_timeout'), (httpx.ConnectTimeout, 'connect_timeout'),
    (httpx.WriteTimeout, 'write_timeout'), (httpx.ReadTimeout, 'read_timeout'),
    (httpx.ReadError, 'read'), (httpx.RemoteProtocolError, 'protocol'),
    (httpx.ConnectError, 'connect'), (httpx.ProxyError, 'proxy')])
def test_failure_type_and_no_retry(monkeypatch, caplog, exc, code):
    def fail():
        raise exc('NEVER_LOG_RAW')
    sent = install(monkeypatch, fail)
    with pytest.raises(wire.ResponseFailure) as err:
        wire.post(URL, {}, 'NEVER_LOG_KEY', 90)
    assert len(sent) == 1 and err.value.code == code and err.value.phase == 'await_headers'
    assert err.value.rejected == (code in ('connect_timeout', 'pool_timeout', 'connect'))
    assert 'NEVER_LOG' not in caplog.text + str(err.value.public())
    assert code in caplog.text and sent[0].headers['x-client-request-id'] in caplog.text
    assert sent[0].extensions['timeout']['read'] > 90


def test_dns_and_tls():
    for cause, expected in ((socket.gaierror(), 'dns'), (wire.ssl.SSLError(), 'tls')):
        e = httpx.ConnectError('private')
        e.__cause__ = cause
        assert wire.classify(e) == expected


@pytest.mark.parametrize('status,code', [(401, 'auth'), (403, 'forbidden'), (429, 'rate_limit'), (503, 'server')])
def test_http_failure(monkeypatch, caplog, status, code):
    install(monkeypatch, lambda: httpx.Response(status, json={'error':dict(code='insufficient_quota',
                                                                          message='NEVER_LOG')}))
    with pytest.raises(wire.ResponseFailure) as err:
        wire.post(URL, {}, 'test', 90)
    assert err.value.code == code and err.value.status_code == status and err.value.rejected == (status < 500)
    assert 'NEVER_LOG' not in caplog.text and 'insufficient_quota' in caplog.text


@pytest.mark.parametrize('body,code', [
    (frame(CREATED), 'truncated_stream'), (b'data: [DONE]\n\n', 'truncated_stream'),
    (frame(CREATED) + b'data: {broken}\n\n', 'json'),
    (frame(dict(type='response.failed', response=dict(status='failed'))), 'provider_failed'),
    (frame(dict(type='error', message='private')), 'provider_error'),
    (frame(dict(type='response.completed', response=dict(id='resp_test',status='in_progress'))), 'schema'),
    (frame(dict(CREATED, sequence_number=1)) + frame(dict(FINAL, sequence_number=1)), 'sequence'),
    (frame(CREATED) + frame(dict(FINAL, response=dict(FINAL['response'], id='resp_different'))), 'sequence')])
def test_never_promote_partial_response(monkeypatch, body, code):
    sent = install(monkeypatch, lambda: httpx.Response(200, headers=HEADERS, content=body))
    with pytest.raises(wire.ResponseFailure) as err:
        wire.post(URL, {}, 'test', 90)
    assert len(sent) == 1 and err.value.code == code


def test_count_is_still_json_and_distinct(monkeypatch):
    sent = install(monkeypatch, lambda: httpx.Response(200, json={'input_tokens': 42}))
    assert wire.post(URL+'/input_tokens', {}, 'test', 90)['input_tokens'] == 42
    assert 'stream' not in json.loads(sent[0].content)
    with pytest.raises(wire.ResponseFailure) as err:
        wire.post(URL, {}, 'test', 90)
    assert err.value.code == 'content_type'
    assert sent[0].headers['x-client-request-id'] != sent[1].headers['x-client-request-id']


def text_events(phase='final_answer'):
    return [CREATED, dict(type='response.output_item.added', item=dict(type='reasoning')),
            dict(type='response.reasoning_text.delta', delta='PRIVATE_REASONING'),
            dict(type='response.output_text.delta', output_index=0, item_id='not_public', delta='PRIVATE_OTHER'),
            dict(type='response.output_item.added', output_index=1,
                 item=dict(type='message', role='assistant', id='msg1', phase=phase)),
            dict(type='response.output_text.delta', output_index=1, item_id='msg1', delta='公开回答')]


@pytest.mark.parametrize('actor,phase,summary,visible', [
    ('conversation', None, False, True), ('lead', 'final_answer', False, True),
    ('lead', None, False, False), ('conversation', 'commentary', False, False),
    ('conversation', 'final_answer', True, False), ('reviewer', 'final_answer', False, False)])
def test_live_before_close_and_revoke(tmp_path, monkeypatch, actor, phase, summary, visible):
    from sec_agent.research_foundation import project_asset_access as access, task_asset_updates as updates
    thread, run, call = [str(uuid4()) for _ in range(3)]
    folder = tmp_path / thread / run
    sink, private = session_audit_sinks(folder)
    gate = threading.Event()
    writing = asyncio.Event()
    events = []
    service = SimpleNamespace(audit_root=tmp_path, attachment_store=SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(updates, 'TaskAssetView', lambda *a: object())
    monkeypatch.setattr(access, 'require_task_assets', lambda *a: None)

    def writer(event):
        events.append(event)
        if event['status'] in ('writing','generating') and len(events) >= 3:
            writing.set()
    monkeypatch.setattr('langgraph.config.get_stream_writer', lambda: writer)

    class Body(httpx.SyncByteStream):
        def __iter__(self):
            data = b': keepalive\r\n\r\n' + b''.join(map(frame, text_events(phase)))
            for byte in data:
                yield bytes([byte])
            assert gate.wait(10)
            raise httpx.ReadTimeout('PRIVATE_TIMEOUT')

    sent = install(monkeypatch, lambda: httpx.Response(200, headers=HEADERS, stream=Body()))

    async def exercise():
        audit = SimpleNamespace(actor=actor, activity_sink=sink, private_sink=private, stream_public=True)
        observer = Generation(audit, call, summary)
        task = asyncio.create_task(observer.execute(asyncio.to_thread, wire.post, URL, {}, 'test', 90))
        try:
            await asyncio.wait_for(writing.wait(), 5)
            for _ in range(100):
                if not visible or events[-1]['status'] == 'writing':
                    break
                await asyncio.sleep(.01)
            assert not task.done()
            rows, usage = public_run_usage(tmp_path, thread, run)
            assert len(rows) == 1 and usage['recorded_requests'] == 0
            saved = rows[0]
            generation_view.attach(service, thread, saved, 'running')
            assert saved.get('preview_text') == ('公开回答' if visible else None)
            assert 'preview_text' not in public_event(dict(saved,preview_text='PRIVATE_FAKE'))
            if visible:
                service.sdk = SimpleNamespace(runs=SimpleNamespace(get=active))
                live = public_event(events[-1])
                async def allowed(*_): return True
                monkeypatch.setattr(generation_view, 'allowed', allowed)
                await generation_view.live(service, thread, run, live,owner='a')
                assert live['preview_text'] == '公开回答'
                monkeypatch.setattr(access, 'require_task_assets', lambda *a: (_ for _ in ()).throw(PermissionError()))
                generation_view.attach(service, thread, saved, 'running')
                assert 'preview_text' not in saved
                generation_view.attach(service, thread, saved, 'error')
                assert saved['status'] == 'withdrawn'
        finally:
            gate.set()
            with pytest.raises(wire.ResponseFailure):
                await task
        assert len(sent)==1 and [e['sequence'] for e in events] == list(range(1, len(events)+1))
        assert '公开回答' not in str(events) and 'PRIVATE_' not in str(events)
        rows, _ = public_run_usage(tmp_path, thread, run)
        assert len(rows)==1 and rows[0]['status']=='failed' and rows[0]['error_phase']=='stream'
        assert not path_for(folder, call).exists()
        assert '公开回答' not in (folder/'model-call-events.jsonl').read_text(encoding='utf8')

    async def active(*_):
        return {'status':'running'}
    asyncio.run(exercise())


def test_legacy_projection_leaves_cause_unknown():
    start=dict(kind='model', call_id='one', event='started', recorded_at='2026-12-08T07:00:00+00:00')
    old=dict(start, event='outcome', status='provider_failed', model='gpt-6.2-sol',
             error_type='DispatchBlocked', elapsed_ms=90010)
    result=generation_view.compact([start, old, dict(event='failure', error_type='DispatchBlocked')])
    assert result[-1]['error_code']=='legacy_unclassified'
    assert result[1]['estimated_time'] and '07:01:30.010' in result[1]['recorded_at']


def test_cancel_and_late_worker_cannot_restore_preview(tmp_path, monkeypatch):

    folder = tmp_path / str(uuid4())
    sink, private = session_audit_sinks(folder)
    audit = SimpleNamespace(actor='writer', stream_public=True, activity_sink=sink, private_sink=private)
    events = []
    monkeypatch.setattr('langgraph.config.get_stream_writer', lambda: events.append)
    call = str(uuid4())

    async def run():
        generation = Generation(audit, call, False)
        waiting = asyncio.Event()
        async def action():
            generation.update('writing',dict(item_id='msg',phase='final_answer',delta='本轮草稿'))
            waiting.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(generation.execute(action))
        await waiting.wait()
        assert path_for(folder,call).exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        generation('writing', item_id='msg', phase='final_answer',delta='迟到内容')
        await asyncio.sleep(0)
        assert not path_for(folder,call).exists()
        assert events[-1]['status']=='withdrawn'
    asyncio.run(run())


def test_tool_and_control_syntax_clear_text(tmp_path, monkeypatch):
    folder = tmp_path / str(uuid4())
    sink, private = session_audit_sinks(folder)
    audit = SimpleNamespace(actor='conversation', stream_public=True, activity_sink=sink, private_sink=private)
    events = []
    monkeypatch.setattr('langgraph.config.get_stream_writer', lambda: events.append)
    async def run():
        for next_status in ('tool', 'writing'):
            call = str(uuid4())
            g = Generation(audit,call,False)
            g.update('writing',dict(item_id='msg',phase=None,delta='正文<'))
            assert json.loads(path_for(folder,call).read_text(encoding='utf8'))['preview_text']=='正文'
            g.update(next_status,dict(item_id='msg',phase=None,delta='||DSML||PRIVATE_TOOL'))
            assert not path_for(folder,call).exists() and 'PRIVATE_TOOL' not in str(events)
    asyncio.run(run())


def test_scope_rechecked_and_other_owner_denied(monkeypatch):
    from apps.workbench.backend import private_funding
    from sec_agent.agent_runtime import project_sponsorship as policy
    thread = str(uuid4())
    async def get(tid):
        return dict(thread_id=tid, metadata=dict(owner_id='a', sponsorship={'signed':True}))
    service = SimpleNamespace(sdk=SimpleNamespace(threads=SimpleNamespace(get=get)))
    monkeypatch.setattr(policy,'settings_from',lambda _: {})
    monkeypatch.setattr(policy,'for_thread',lambda *args: {})
    async def ok(row):
        return None
    async def revoked(row):
        raise PermissionError()
    monkeypatch.setattr(private_funding,'permitted',ok)
    assert asyncio.run(generation_view.allowed(service,thread,'a'))
    assert not asyncio.run(generation_view.allowed(service,thread,'b'))
    monkeypatch.setattr(private_funding,'permitted',revoked)
    assert not asyncio.run(generation_view.allowed(service,thread,'a'))
