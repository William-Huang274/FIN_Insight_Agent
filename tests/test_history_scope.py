"""Offline tests for the immutable, opt-in cross-session history restriction."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.workbench.backend.api.v1 import conversations as chat, report_sessions as research
from sec_agent.agent_runtime import personal_research_keys as keys
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore

FLAG = 'exclude_research_history'
QUESTION = 'Compare the two fiscal years and explain the change.'


@pytest.fixture
def workbench(monkeypatch):
    rows = {}

    async def create(metadata, **kw):
        tid = str(uuid4())
        rows[tid] = dict(thread_id=tid, status='idle', metadata=dict(metadata))
        return rows[tid]

    async def get(tid):
        return rows[str(tid)]

    threads = SimpleNamespace(create=create, get=get, get_state=AsyncMock(return_value={'values': {}, 'next': []}))
    runs = SimpleNamespace(list=AsyncMock(return_value=[]),
                           create=AsyncMock(return_value=dict(run_id=str(uuid4()), status='pending')))
    sdk = SimpleNamespace(threads=threads, runs=runs, assistants=SimpleNamespace(get_graph=AsyncMock()))
    service = SimpleNamespace(sdk=sdk, audit_root=None, attachment_store=None, artifacts=None,
                              research_profile={'default_question': QUESTION}, owned_thread=get, all_runs=runs.list)
    monkeypatch.setenv('FINSIGHT_PERSONAL_RESEARCH_ENABLED', '1')
    monkeypatch.setattr(chat, 'current_owner', lambda request: 'local-pilot')
    monkeypatch.setattr(research, 'service_owner', lambda: 'local-pilot')
    monkeypatch.setattr(keys, 'requires_personal_key', lambda owner: False)
    monkeypatch.setattr(keys.ResearchKeys, 'configured', lambda: None)
    monkeypatch.setattr(chat, 'conversation_key_binding', AsyncMock(return_value={}))
    monkeypatch.setattr(chat, 'bind_conversation_run', AsyncMock())
    monkeypatch.setattr(chat.private_funding, 'bind', AsyncMock(return_value={}))
    monkeypatch.setattr(research, 'run_configuration', AsyncMock(return_value={
        'configurable': {'finsight_execution': {'mode': 'normal'}}}))
    app = FastAPI()
    app.state.test_service=service
    app.include_router(chat.build_conversations_router(service))
    app.include_router(research.build_report_sessions_router(service))
    with TestClient(app, headers={'x-workbench-request': '1'}) as client:
        yield client, rows, sdk


def test_research_cutoff_uses_utc_and_never_advances_past_creation():
    now = datetime(2026, 6, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert research.research_cutoff(None, now) == '2026-06-01T00:00:01Z'
    assert research.research_cutoff('2026-06-01', now) == '2026-06-01T00:00:01Z'
    assert research.research_cutoff('2024-02-29', now) == '2024-02-29T23:59:59.999999Z'
    with pytest.raises(HTTPException, match='UTC'):
        research.research_cutoff('2026-06-02', now)


@pytest.mark.parametrize('draft', [False, True])
def test_research_day_is_bound_before_dispatch_and_visible(workbench, monkeypatch, draft):
    from apps.workbench.backend.api.v1.research_studio import run_configuration
    from sec_agent.agent_runtime.agent_server_data_composition import task_research_as_of
    client, rows, sdk = workbench
    monkeypatch.setattr(research, 'run_configuration', run_configuration)
    config = client.get('/research-session-config').json()
    assert config['supports_research_as_of']
    assert datetime.fromisoformat(config['research_today']).date().isoformat() == config['research_today']
    question = 'Use only the disclosures then available.'
    result = client.post('/research-sessions', json=dict(mode='research', question=question,
                         research_as_of='2025-05-08', defer_start=draft))
    assert result.status_code == 200, result.text
    tid = result.json()['thread_id']
    expected = '2025-05-08T23:59:59.999999Z'
    assert rows[tid]['metadata']['research_as_of'] == expected
    path = '/research-sessions/' + tid
    detail = client.get(path).json()
    assert detail['research_as_of'] == expected
    if draft:
        assert detail['question'] == question
        sdk.runs.create.assert_not_awaited()
        assert client.post(path + '/start').status_code == 200
    sdk.runs.create.assert_awaited_once()
    cfg = sdk.runs.create.await_args.kwargs['config']['configurable']
    assert task_research_as_of({'FINSIGHT_RESEARCH_AS_OF':cfg['finsight_research_as_of']}) == expected


def test_reject_invalid_or_inapplicable_cutoff_before_creation(workbench):
    client, rows, sdk = workbench
    create = dict(mode='research', question=QUESTION, research_as_of='2025-01-01')
    for day in ('9999-12-31', '2025-02-29', '20250508', '2025-05-08T00:00Z', 0, True, ''):
        assert client.post('/research-sessions', json=dict(create, research_as_of=day)).status_code == 422
    for fields in (dict(mode='review'), dict(asset_context_id=str(uuid4())), dict(studio_assistant_id=str(uuid4()))):
        assert client.post('/research-sessions', json={**create, **fields}).status_code == 422
    assert not rows
    sdk.runs.create.assert_not_awaited()


def test_missing_saved_cutoff_stops_dispatch(workbench):
    client, _, sdk = workbench
    sdk.threads.create = AsyncMock(return_value=dict(thread_id=str(uuid4()), status='idle', metadata={}))
    result = client.post('/research-sessions', json=dict(mode='research', question=QUESTION, research_as_of='2025-05-08'))
    assert result.status_code == 409 and '截止日' in result.text
    sdk.runs.create.assert_not_awaited()


@pytest.mark.parametrize('study,draft', [(False,False),(False,True),(True,False),(True,True)])
def test_project_exists_before_first_dispatch(workbench,tmp_path,study,draft):
    from sec_agent.research_foundation.project_library import ProjectLibrary
    client,rows,sdk=workbench
    service=client.app.state.test_service
    service.attachment_store=TaskAttachmentStore(tmp_path/'attachments')
    library=ProjectLibrary(tmp_path/'project-library')
    pid=str(uuid4())
    library.save('local-pilot',0,dict(projects=[dict(id=pid,name='AI')],assignments={},pinned=[]))
    original=sdk.runs.create.return_value
    async def check(tid,*args,**kwargs):
        assert library.index('local-pilot')['assignments'][str(tid)]==pid
        return original
    sdk.runs.create.side_effect=check
    path='/research-sessions' if study else '/conversations'+('/drafts' if draft else '')
    params=(dict(mode='research',question=QUESTION,defer_start=draft) if study else
            {} if draft else dict(message=QUESTION))
    assert client.post(path,json=dict(params,personal_project_id=str(uuid4()))).status_code==409
    assert not rows and not sdk.runs.create.await_count
    response=client.post(path,json=dict(params,personal_project_id=pid))
    assert response.status_code==200,response.text
    tid=response.json()['thread_id']
    assert library.index('local-pilot')['assignments'][tid]==pid
    assert sdk.runs.create.await_count==int(not draft)
    if not study:
        sdk.threads.search=AsyncMock(return_value=list(rows.values()))
        data=client.get('/conversations?offset=100&limit=25').json()[0]
        assert data['personal_project_id']==pid and data['asset_project_id'] is None
        assert sdk.threads.search.call_args.kwargs['offset']==100


@pytest.mark.parametrize('draft', [True, False])
@pytest.mark.parametrize('restricted', [True, False])
@pytest.mark.parametrize('study', [True, False])
def test_creation_readback_and_resume(workbench, draft, restricted, study):
    client, rows, sdk = workbench
    root = '/research-sessions' if study else '/conversations'
    payload = (dict(mode='research', question=QUESTION, defer_start=draft) if study else
               {} if draft else dict(message=QUESTION))
    if restricted:
        payload[FLAG] = True
    response = client.post(root + ('/drafts' if draft and not study else ''), json=payload)
    assert response.status_code == 200, response.text
    tid = response.json()['thread_id']
    path = root + '/' + tid
    assert (FLAG in rows[tid]['metadata']) == restricted
    assert client.get(path).json()[FLAG] is restricted
    assert sdk.runs.create.await_count == int(not draft)
    if not study:
        assert client.post(path + '/messages', json={FLAG: not restricted, 'message': QUESTION}).status_code == 409
        assert client.post(path + '/messages', json={'message': QUESTION}).status_code == 200
        if restricted:
            assert client.get(path + '/handoff-preview').status_code == 409
            assert client.post(path + '/handoff', json={'checkpoint_id': str(uuid4()), 'note': 'continue'}).status_code == 409
    elif draft:
        assert client.post(path + '/start').status_code == 200
    assert client.get(path).json()[FLAG] is restricted
    assert sdk.runs.create.await_count == (1 if study else 1 + int(not draft))


def test_reject_inheritance_and_non_boolean_before_creation(workbench):
    client, rows, sdk = workbench
    original = dict(project_id=str(uuid4()), preferred_execution_id=str(uuid4()))
    for path, body in [('/conversations/drafts', {}), ('/conversations', {'message': QUESTION}),
                       ('/research-sessions', {'mode': 'research', 'defer_start': True})]:
        assert client.post(path, json={**body, FLAG: 'false'}).status_code == 422
        assert client.post(path, json={**body, FLAG: True, 'sponsorship': original}).status_code == 409
        if path != '/conversations':
            assert client.post(path, json={**body, FLAG: True, 'asset_context_id': str(uuid4())}).status_code == 409
    assert client.post('/research-sessions', json={FLAG: True, 'mode': 'research',
                       'studio_assistant_id': str(uuid4())}).status_code == 409
    assert not rows and not sdk.runs.create.await_count


def test_missing_persisted_restriction_stops_before_dispatch(workbench):
    client, rows, sdk = workbench
    sdk.threads.create = AsyncMock(return_value={'thread_id': str(uuid4()), 'metadata': {}})
    for path, body in [('/conversations/drafts', {}), ('/conversations', {'message': QUESTION}),
                       ('/research-sessions', {'mode': 'research'})]:
        assert client.post(path, json={**body, FLAG: True}).status_code == 409
    assert not sdk.runs.create.await_count


def test_plain_project_document_allowed_but_not_renamed_archives_or_captures(tmp_path):
    library = SimpleNamespace(documents=TaskAttachmentStore(tmp_path))
    scope = str(uuid4())

    def add(name, parent=None):
        revision = dict(parent=parent, change_kind='correction') if parent else None
        return library.documents.add(scope, name, b'Example content', revision=revision)['document_id']

    document = add('annual.txt')
    research.check_material_family(library, scope, document)
    research.check_material_family(library, scope, add('annual2.txt', document))
    archived = add('【历史题目】old.txt')
    for item in (archived, add('renamed.txt', archived)):
        with pytest.raises(HTTPException) as exc:
            research.check_material_family(library, scope, item)
        assert exc.value.status_code == 409
    for origin in [{'source_role': 'project_research_artifact'}, {'asset_capture': {}},
                   {'research_origin': {}}, {'ongoing_research': {}}]:
        with pytest.raises(HTTPException):
            research.check_fresh_material({'name': 'renamed.txt', 'project_origin': origin})


def test_dialogue_only_is_a_single_turn_restriction(workbench):
    client, rows, sdk = workbench
    assert client.post('/conversations', json={'message':'【仅用本对话和公开资料】独立复核'}).status_code == 200
    key='finsight_dialogue_and_public_only'
    args=sdk.runs.create.await_args.kwargs
    assert args['config']['configurable'][key] is True and args['metadata']['asset_input'][key] is True
    assert client.post('/conversations/'+next(iter(rows))+'/messages',json={'message':'普通下一轮'}).status_code==200
    assert sdk.runs.create.await_args.kwargs['config']['configurable'][key] is False
    from sec_agent.agent_runtime.conversation_runtime import dialogue_and_public_tools
    names=['read_company_library','read_public_source','read_saved_result','calculate_research_metric',
           'ReadWorkingNote','WriteWorkingNote','find_related_research','read_task_material','future_private_reader']
    tools=[SimpleNamespace(effect='read',tool=SimpleNamespace(name=x)) for x in names]
    assert dialogue_and_public_tools(tools)==tools[:4]
