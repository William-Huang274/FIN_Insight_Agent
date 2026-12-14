"""Reader projections must distinguish retrieved, read, calculated and explicitly cited."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json

import pytest

from sec_agent.agent_runtime.reader_evidence import conversation, research, report_links, chat_links


def tool(name, payload, **extra):
    return dict(type='tool', name=name, tool_call_id='call_A', status='success',
                content=json.dumps(payload), **extra)


def test_only_typed_results_not_private_payload_or_candidate_text():
    data = dict(operation='search', items=[
        dict(result_state='retrieval_candidate', document_id='D1', preview='secret', text='secret'),
        dict(result_state='source_bound_passage', document_id='D2', passage='original',
             content_sha256='a'*64, reasoning='secret'),
        dict(result_state='typed_gap', value=1),
        dict(result_state='retrieval_candidate', value='0', unit='USD', period_end='2025-06-30',
             filed_at='2025-07-30', accession='filing', label='Sales', raw='secret')])
    msgs=[dict(type='ai', reasoning='secret'),tool('read_company_library', data),
          dict(tool('read_company_library',data),status='error'),
          tool('unrelated', dict(items=data['items']))]
    rows = conversation(msgs)
    assert [i['stage'] for i in rows[0]['items']] == ['candidate','read','data']
    assert rows[0]['items'][0]['_text'] is None
    assert rows[0]['items'][1]['_text']=='original'
    assert rows[0]['items'][2]['value']=='0'
    assert rows[1]['status']=='failed' and not rows[1]['items']
    assert not rows[2]['items'] and 'secret' not in json.dumps(rows)


def test_history_window_and_numeric_operation_do_not_imply_adoption():
    h=dict(reference='n.'+str(uuid4())+'.report.digest',title='earlier',version=4,offset=19,
           text='excerpt',sha256='d'*64,history_kind='reports')
    r=conversation([tool('read_company_library',dict(operation='data',items=[],
        question_history_lookup={'result':{'items':[h,dict(h,text=None)]}})),
        tool('calculate_research_metric',dict(calculation_id='C',expression='x/y',
           value_decimal='2',result_unit='ratio',rationale='secret',
           operands={'x':{'value':'2','source_id':'s','secret':'secret'}},arithmetic_verified=True))])
    assert [i['stage'] for i in r[0]['items']]==['read','candidate']
    assert r[0]['items'][0]['source_offset']==19
    assert 'x/y' in r[1]['items'][0]['_text'] and 'secret' not in json.dumps(r)
    assert not chat_links([dict(type='ai',content='No explicit source.')],r)


def test_bind_occurrences_not_similar_sentences_or_code():
    body='😀 A [P01:C1]. B [P01:C1] [P01:C2]. '+chr(96)+'[P01:C1]'+chr(96)
    c=dict(claim={'statement':'stated','citation_quotes':{'P01:S1':['quote']},
                  'reasoning_summary':'secret'},sources=[dict(source_id='P01:S1',text='a quote here',secret='secret')])
    links=report_links(dict(narrative_markdown=body,citations={'P01:C1':c}))
    assert len(links)==2 and links[0]['start']==4
    assert all(body[x['start']:x['end']]==x['marker']=='[P01:C1]' for x in links)
    assert links[1]['sources'][0]['quotes']==['quote'] and 'secret' not in json.dumps(links)


def test_no_invented_run_or_call_for_unmatched_paper_and_no_failed_leak():
    observation=dict(kind='evidence',status='success',action_attempt_id='unknown',
                     content=[dict(result_state='source_bound_passage',passage='read',document_id='D')])
    paper=dict(run_id=str(uuid4()),notebook={'observations':[observation]})
    row=research({'case_papers':[paper]})[0]
    assert row['call_id'] is None and row['run_id'] is None
    assert row['items'][0]['_text']=='read'
    observation.update(status='tool_failure')
    assert not research({'case_papers':[paper]})[0]['items']


@pytest.fixture
def service(tmp_path):
    from fastapi import FastAPI, APIRouter, HTTPException
    from fastapi.testclient import TestClient
    from apps.workbench.backend.application.reader_evidence import install
    tid, cp, rid = (str(uuid4()) for _ in range(3))
    state=dict(checkpoint=dict(thread_id=tid,checkpoint_id=cp,checkpoint_ns=''),values={})
    async def get_state(thread_id,**kwargs):
        assert thread_id==tid
        return state
    async def runs(thread_id,**kwargs):
        return [dict(run_id=rid,thread_id=tid)]
    s=SimpleNamespace(audit_root=tmp_path,sdk=SimpleNamespace(
        threads=SimpleNamespace(get_state=get_state),runs=SimpleNamespace(list=runs)),
        thread=dict(thread_id=tid,metadata={'owner_id':'a'}),state=state,run=rid,cp=cp,
        values=state['values'],attachment_store=None)
    app=FastAPI()
    for chat,name in [(True,'conversations'),(False,'research-sessions')]:
        router=APIRouter(prefix='/conversations' if chat else '')
        async def owned(thread_id,*unused):
            if str(thread_id)!=tid or s.thread['metadata']['owner_id']!='a':
                raise HTTPException(404)
            return s.thread
        install(router,s,chat=chat,owned=owned)
        app.include_router(router,prefix='/api/v1')
        setattr(s,'chat' if chat else 'research','/api/v1/'+name+'/'+tid+'/evidence')
    with TestClient(app) as client:
        s.get=client.get
        yield s


def test_authorized_read_pagination_pin_and_cross_thread(service):
    s=service
    body='𐀀'*16000+'尾'
    data={'items':[dict(result_state='source_bound_passage',document_id='doc',passage=body)]}
    s.values['messages']=[tool('read_company_library',data),tool('unknown',{})]
    resp=s.get(s.chat+'?limit=1')
    assert 'no-store' in resp.headers['cache-control']
    result=resp.json()
    assert result['next_offset']==1 and result['checkpoint_id']==s.cp
    assert '_text' not in resp.text and '尾' not in resp.text
    url=result['items'][0]['read_url']
    assert s.get(url).json()['next_offset']==16000
    assert s.get(url+'&offset=16000').json()['text']=='尾'
    assert s.get(url+'&offset=-1').status_code==422
    assert s.get(url+'&offset=16002').status_code==422
    assert s.get(url.replace(s.cp,str(uuid4()))).status_code==404
    assert s.get(url.replace(s.thread['thread_id'],str(uuid4()))).status_code==404
    assert s.get(url+'&run_id='+s.run).status_code==404
    assert s.get(s.chat+'?checkpoint_id='+str(uuid4())+'&include_live=true').status_code==409
    s.thread['metadata']['owner_id']='other'
    assert s.get(url).status_code==s.get(s.chat).status_code==404


def test_report_window_matches_exact_digest_and_offsets(service):
    s=service
    sha='a'*64
    raw=dict(document_id='d',node_id='n',result_state='source_bound_passage',content_sha256=sha)
    obs=dict(kind='evidence',status='success',content=[dict(raw,passage='abcde')])
    s.values.update(case_papers=[dict(notebook={'observations':[obs]})],report_version=3,
        report=dict(title='Title [C]',citations={'C':dict(claim={'statement':'claim'},
            sources=[dict(raw,source_id='s',text='a',next_offset=1),
                     dict(raw,source_id='second',text='a',next_offset=1,content_sha256='f'*64)])}))
    data=s.get(s.research).json()
    assert data['report_version']==3
    x,y=data['citations'][0]['sources']
    assert s.get(x['read_url']).json()['text']=='abcde'
    assert y['partial'] and s.get(y['read_url']).json()['text']=='a'
    s.values['report']['citations']['C']['sources'][0]['text']='b'
    assert s.get(x['read_url']).status_code==404


def test_new_live_record_checkpoint_join_and_recheck(service,monkeypatch):
    from sec_agent.agent_runtime.reader_activity import recorder
    from apps.workbench.backend.application import reader_evidence as reader
    s=service
    receipt=tool('read_company_library',dict(items=[dict(result_state='source_bound_passage',
        passage='read body',document_id='D')]))
    public=[]
    save=recorder(s.audit_root,s.thread['thread_id'],s.run,public.append)
    save(lambda:reader.evidence.chat_action(receipt,run_id=s.run))
    assert public[0]['call_id']=='call_A' and 'read body' not in str(public)
    first=s.get(s.chat).json()
    live_url=first['items'][0]['read_url']
    assert 'run_id=' in live_url and s.get(live_url).json()['text']=='read body'
    assert not s.get(s.chat+'?checkpoint_id='+s.cp).json()['items']
    assert not s.get(s.chat+'?run_id='+str(uuid4())).json()['actions']
    s.values['messages']=[receipt]
    joined=s.get(s.chat).json()
    assert len(joined['actions'])==1 and joined['actions'][0]['run_id']==s.run
    url=joined['items'][0]['read_url']
    assert 'checkpoint_id=' in url and s.get(url).status_code==200
    s.attachment_store=object()
    def revoked(*_):
        raise ValueError('do not publish owner or policy internals')
    monkeypatch.setattr(reader,'task_source_dependencies',revoked)
    for path in (url,live_url,s.chat):
        response=s.get(path)
        assert response.status_code==403 and 'policy internals' not in response.text


def test_unknown_history_authority_fails_closed(service):
    s=service
    s.values['messages']=[tool('read_research_history',dict(items=[
        dict(reference='n.'+str(uuid4())+'.report.digest',text='restricted')]))]
    response=s.get(s.chat)
    assert response.status_code==403 and 'restricted' not in response.text


def test_exact_chat_links_only_and_only_after_return():
    msg=tool('read_company_library',dict(items=[dict(result_state='source_bound_passage',
        passage_id='PASSAGE::a',passage='hello')]))
    answer=dict(type='ai',id='m',content='😀 [PASSAGE::a]')
    assert not chat_links([answer,msg],conversation([msg]))
    links=chat_links([msg,answer],conversation([msg]))
    assert len(links)==1 and links[0]['start']==2
    assert not chat_links([msg,msg,answer],conversation([msg,msg]))


def test_material_preview_cannot_be_promoted_to_a_read():
    row=dict(result_state='retrieval_candidate',document_id='doc',text='candidate')
    action,=conversation([tool('read_task_material',dict(operation='read',items=[row]))])
    assert action['items'][0]['stage']=='candidate'
    assert action['items'][0]['_text'] is None


def test_document_navigation_never_guesses_a_company():
    from apps.workbench.backend.application.reader_originals import _entity
    assert _entity(None,{'one'})=='one'
    assert _entity('two',{'one','two'})=='two'
    assert _entity(None,{'one','two'}) is None
    assert _entity('two',{'one'}) is None
    assert _entity(None,set()) is None


def test_organization_preview_expands_only_with_exact_saved_tool_receipt():
    from apps.workbench.backend.citation_snapshot_read import resolve_citation_snapshot, with_saved_passage
    from sec_agent.agent_runtime.case_artifacts import CaseArtifacts
    body='公开原文'*150
    sha=sha256(body.encode()).hexdigest()
    doc='WEB::sample'
    url='https://example.org/document'
    locator=dict(document_id=doc,content_sha256=sha,character_start=12,character_end=12+len(body),
                 source_url=url,capture_receipt_digest='a'*64)
    observation=dict(result_state='source_bound_passage',source_role='external_public_source_unverified',
        writer_citable=True,numeric_fact_authority=False,passage=body,source_locator=locator,
        document_id=doc,source_url=url,content_sha256=sha,passage_id=f'PASSAGE::{doc}::12::{sha[:16]}',
        private='do not expose')
    preview=dict(CaseArtifacts._source_summary('S',observation),text=body[:100],offset=0,
                 next_offset=100,captured_characters=len(body))

    def recover(item, *, role='tool', status='success', record=preview):
        msg=dict(type=role,status=status,artifact={'items':[item]})
        return resolve_citation_snapshot(with_saved_passage([record],[msg]))

    got=recover(observation)
    assert got['text']==body and got['next_offset'] is None and 'private' not in got
    assert recover(observation,role='ai')==preview
    assert recover(observation,status='error')==preview
    assert recover(dict(observation,passage=body+'!'))==preview
    assert recover(dict(observation,source_locator=dict(locator,capture_receipt_digest='b'*64)))==preview
    assert recover(dict(observation,source_id='different'))==preview
    with pytest.raises(ValueError):
        recover(observation,record=dict(preview,text='different'))


def test_chat_live_capture_keeps_handler_success_and_has_no_private_event(tmp_path):
    import asyncio
    from langchain_core.messages import ToolMessage
    from sec_agent.agent_runtime.reader_activity import conversation_recorder, saved_actions
    tid,rid=str(uuid4()),str(uuid4())
    events,calls=[],[]
    wrap=conversation_recorder(tmp_path,tid,rid,events.append)
    request=SimpleNamespace(tool_call=dict(id='one',name='read_company_library',args={'private':'hidden'}))
    message=ToolMessage(tool_call_id='one',name='read_company_library',content=json.dumps(dict(
        items=[dict(result_state='source_bound_passage',document_id='doc',passage='only in body')])) )

    async def handler(req):
        calls.append(req)
        return message

    assert asyncio.run(wrap.awrap_tool_call(request,handler)) is message
    saved,=saved_actions(tmp_path,tid,rid)
    assert saved['items'][0]['_text']=='only in body'
    assert events[0]['call_id']=='one' and 'only in body' not in str(events)
    assert 'hidden' not in str(saved)
    assert not saved_actions(tmp_path,tid,str(uuid4()))
    broken=conversation_recorder(tmp_path,'bad',rid,events.append)
    assert asyncio.run(broken.awrap_tool_call(request,handler)) is message
    assert len(calls)==2 and len(events)==1


@pytest.mark.parametrize("url,ok", [
    ("https://ir.example.com/filing?id=123#cash", True),
    ("https://localhost/report", False), ("https://127.0.0.1/report", False),
    ("https://someone@ir.example.com/", False), ("https://ir.example.com/?access_token=x", False),
    ("javascript:alert(1)", False), ("https://[malformed", False),
])
def test_web_publisher_is_separate_from_stable_captured_text(url, ok):
    from sec_agent.agent_runtime import reader_evidence as ev
    from apps.workbench.backend.application.reader_evidence import present
    body = "A published passage"
    doc = "WEB::" + "1" * 64
    locator = dict(source_url=url, document_id=doc, capture_receipt_digest="a" * 64,
                   content_sha256=sha256(body.encode()).hexdigest())
    row = dict(result_state="source_bound_passage", source_url=url, source_locator=locator,
               document_id=doc, passage=body)
    assert ev.item(dict(row, passage="other"))["public_url"] is None
    assert ev.item(dict(row, result_state="retrieval_candidate"))["public_url"] is None
    entry = ev.item(row)
    a = ev.action("read_public_source", "read", "completed", [entry])
    def get():
        groups, _, _, _ = present("t", "c", [a], [], chat=True)
        return groups[0][1][0]
    item = get()
    assert item["public_url"] == (url if ok else None)
    assert item["read_url"]
    entry.pop("public_url")
    assert get()["read_url"] == item["read_url"]
