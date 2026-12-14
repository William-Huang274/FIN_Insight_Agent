"""No provider access. The production entry points own account and thread selection."""
import asyncio
from copy import deepcopy
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import ValidationError

from apps.workbench.backend import organization_history as history, private_funding as bff
from apps.workbench.backend.api.v1.conversations import ConversationDraft, ConversationMessage
from apps.workbench.backend.api.v1.report_sessions import NewSession
from apps.workbench.backend.api.v1.research_studio import run_configuration
from sec_agent.adapters.model_dispatch_store import DispatchBlocked
from sec_agent.agent_runtime import project_sponsorship as policy, sponsored_sources as sources
from sec_agent.agent_runtime.research_budget import budget_from_host, service_flash_key
from sec_agent.research_foundation.project_asset_access import (
    ProjectAssetUnavailable, require_task_assets, remember_history_sources, task_source_dependencies)
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore


@pytest.fixture
def case(monkeypatch, tmp_path):
    row = dict(owner_id='oidc:member', payer_id='service:payer', budget_id='one',
               organization_id=str(uuid4()), project_id=str(uuid4()),
               prices=[dict(model=policy.FLASH)], roles={})
    settings = dict(project_sponsorships=[row], model_budget_bindings={})
    path = tmp_path / 'settings.json'
    path.write_text(json.dumps(settings))
    v = SimpleNamespace(row=row, settings=settings, path=path, allowed=True, logged=True,
                        root=tmp_path/'attachments', env=__import__('os').environ)
    monkeypatch.setenv('FINSIGHT_REPORT_SESSION_SETTINGS', str(path))
    monkeypatch.setenv('FINSIGHT_ORGANIZATION_RUNTIME_SECRET', 'test-signature-only-'*3)
    monkeypatch.setenv('FINSIGHT_TASK_ATTACHMENTS_ROOT', str(v.root))
    monkeypatch.setenv('FINSIGHT_ORGANIZATION_MODEL_KEYS', str(tmp_path))
    folder = tmp_path / row['organization_id']
    folder.mkdir()
    (folder/'deepseek.key').write_text('test-only')
    async def permitted(**kw):
        assert kw == bff.identity(row) and bff.service_owner() == row['owner_id']
        if not v.allowed:
            raise HTTPException(403)
    async def verify(deps, *, sdk, **kw):
        await permitted(**kw)
        if not v.logged or deps != [{'source': 'r1'}]:
            raise ValueError('revoked')
    monkeypatch.setattr(history, 'require_project', permitted)
    monkeypatch.setattr(history, 'check_organization_history_batch', verify)
    monkeypatch.setattr(bff, 'details', lambda r:dict(status='available', message='ok'))
    from apps.workbench.backend import model_access
    from sec_agent.agent_runtime import provider_catalog
    monkeypatch.setattr(model_access, 'select', lambda row, **kw: (kw.get('model') or policy.FLASH, 'default') if kw.get('with_effort') else kw.get('model') or policy.FLASH)
    monkeypatch.setattr(provider_catalog, 'read', lambda *a, **kw: dict(status='ok', models=[policy.FLASH]))
    monkeypatch.setattr(sources, '_local_check', bff.local_check)
    monkeypatch.setattr(sources, '_call', lambda body: asyncio.run(bff.bridge(body, object())))
    token = bff._request_owner.set(row['owner_id'])
    v.choice = policy.SponsorshipRequest(project_id=row['project_id'])
    v.meta = dict(owner_id=row['owner_id'], surface='research_workbench', graph='research_session',
                  research_as_of='2026-12-05T01:00:00Z')
    v.tid = asyncio.run(bff.bind(v.meta, v.choice))['thread_id']
    v.scope = v.meta['sponsorship']
    try:
        yield v
    finally:
        bff._request_owner.reset(token)


def test_only_project_is_client_selectable(case):
    for model, args in [(NewSession, dict(mode='research')), (ConversationDraft, {}),
                        (ConversationMessage, dict(message='test'))]:
        assert model(sponsorship=case.choice, **args).sponsorship == case.choice
        with pytest.raises(ValidationError):
            model(sponsorship=case.scope, **args)
    assert set(policy.public_scope(case.meta)) == {'project_id','organization_id','preferred_execution_id','model','reasoning_effort'}
    assert policy.public_scope(case.meta)['model'] == policy.FLASH
    assert policy.for_thread(case.meta, case.tid, case.settings, case.env) == case.row


@pytest.mark.parametrize('field,value', [
    ('owner_id','oidc:other'), ('graph','conversation_session'), ('surface','other'),
    ('organization_id','org'), ('personal_provider_key',True), ('harness','hermes')])
def test_identity_and_route_fail_closed(case, field, value):
    with pytest.raises(DispatchBlocked):
        policy.for_thread({**case.meta, field:value}, case.tid, case.settings, case.env)


def test_no_rebinding_and_no_fallback(case):
    for scope in ({**case.scope, 'project_id':str(uuid4())}, {**case.scope, 'as_of':'2099-01-01'}):
        with pytest.raises(DispatchBlocked):
            policy.verified(scope, case.settings, case.env)
    with pytest.raises(DispatchBlocked):
        policy.for_thread(case.meta, uuid4(), case.settings, case.env)
    case.settings['model_budget_bindings'][case.tid] = {'owner_id':case.row['owner_id']}
    with pytest.raises(DispatchBlocked):
        budget_from_host(case.settings, thread_id=case.tid, metadata=case.meta, environment=case.env)
    case.settings['project_sponsorships'].append(case.row)
    with pytest.raises(DispatchBlocked):
        policy.matching(case.settings, case.row['owner_id'], case.row['project_id'])


def test_shared_payer_and_live_revocation(case, monkeypatch):
    def account(row, env):
        return SimpleNamespace(owner=row['payer_id'],budget=row['budget_id']), {}
    monkeypatch.setattr(policy, 'account', account)
    TaskAttachmentStore(case.root)
    budget = budget_from_host(case.settings, thread_id=case.tid, metadata=case.meta, environment=case.env)
    chat = dict(owner_id=case.row['owner_id'],surface='finsight_general_conversation',graph='conversation_session')
    tid = asyncio.run(bff.bind(chat,case.choice))['thread_id']
    other = budget_from_host(case.settings,thread_id=tid,metadata=chat,environment=case.env)
    assert (budget.owner,budget.budget) == (other.owner,other.budget) == ('service:payer','one')
    assert service_flash_key(case.settings,case.env,tid,chat,other,policy.FLASH)
    with pytest.raises(DispatchBlocked):
        service_flash_key(case.settings,case.env,tid,chat,other,'other')
    budget.authorize()
    case.allowed=False
    with pytest.raises(HTTPException):
        budget.authorize()
    case.allowed=True
    case.path.write_text('{}')
    with pytest.raises(DispatchBlocked):
        other.authorize()


def test_draft_and_followup_require_active_funding(case):
    thread = dict(thread_id=case.tid, metadata=case.meta)
    opts = asyncio.run(run_configuration(object(),thread))['configurable']['finsight_execution']
    assert (opts['mode'],opts['model']) == ('normal',policy.FLASH)
    with pytest.raises(HTTPException):
        asyncio.run(run_configuration(object(),thread,{'model':'deepseek-v4-pro'}))
    case.allowed=False
    with pytest.raises(HTTPException):
        asyncio.run(run_configuration(object(),thread))


def test_read_and_transfer_require_live_original(case,monkeypatch):
    async def query(request, **kw):
        assert request['as_of']=='2026-12-05'
        return dict(items=[dict(reference='r1',text='prior view')], dependencies=[{'source':'r1'}])
    monkeypatch.setattr(history,'query_organization_history',query)
    result=asyncio.run(sources.project_history(dict(operation='read',reference='r1'),
        scope=case.scope,thread_id=case.tid,owner=case.row['owner_id'],root=case.root,as_of='2099-01-01'))
    assert result['items']==[dict(reference='r1',text='prior view')]
    assert result['history_as_of']=='2026-12-05'
    assert 'dependencies' not in result
    store=TaskAttachmentStore(case.root)
    target=str(uuid4())
    remember_history_sources(store,target,task_source_dependencies(store,case.tid))
    require_task_assets(store,target)
    case.logged=False
    for thread in [case.tid,target]:
        with pytest.raises(ProjectAssetUnavailable):
            require_task_assets(store,thread)


def test_history_window_is_explicit_without_probing_later_work(case,monkeypatch):
    dates=[]
    async def query(request, **kw):
        dates.append(request['as_of'])
        return dict(items=[],dependencies=[],notice='authorized project',warnings=[])
    monkeypatch.setattr(history,'query_organization_history',query)
    tool=sources.project_history_tool(scope=case.scope,thread_id=case.tid,
        owner=case.row['owner_id'],root=case.root)
    def search(**kwargs):
        return json.loads(asyncio.run(tool.tool.ainvoke(dict(operation='search',query='quarter',**kwargs))))
    early=search(as_of='2026-09-22')
    assert dates==['2026-09-22']
    assert early['history_as_of']==dates[0] and early['items']==[]
    assert all(x in early['notice'] for x in ('authorized project','版本','披露','省略单独','保持原截止日'))
    default=search()
    assert dates==['2026-09-22','2026-12-05']
    assert default['history_as_of']==dates[-1] and '省略单独' not in default['notice']
    assert search(as_of='2099-12-31')['history_as_of']==dates[-1]=='2026-12-05'


def test_research_project_readback_preserves_effective_window(case,monkeypatch):
    from sec_agent.agent_runtime.personal_data_composition import history_navigation
    from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest as Request
    dates=[]
    async def query(request, **kw):
        dates.append(request['as_of'])
        if request['as_of']<'2026-10-01':
            return dict(items=[],dependencies=[])
        return dict(items=[dict(reference='r1',title='prior')],dependencies=[{'source':'r1'}])
    monkeypatch.setattr(history,'query_organization_history',query)
    def nav(**kw):
        return asyncio.run(history_navigation(Request(**kw),owner_id=case.row['owner_id'],
            thread_id=case.tid,root=case.root,native=object(),sponsorship=case.scope))
    args=dict(source_space='history',history_kind='project',operation='catalog')
    assert not nav(**args,date_end='2026-09-22').items
    item=nav(**args,date_end='2026-10-02').items[0]
    assert item['readback']['date_end']=='2026-10-02' and not item['writer_citable']
    nav(**item['readback'])
    assert nav(**args,date_end='2099-01-01').items[0]['readback']['date_end']=='2026-12-05'
    assert dates==['2026-09-22','2026-10-02','2026-10-02','2026-12-05']
    for extra in [dict(date_start='2026-09-01'),dict(history_kind='memory',date_end='2026-09-22')]:
        with pytest.raises(ValidationError):
            Request(**{**args,**extra})


def test_bridge_signed_only_and_no_cutoff_expansion(case,monkeypatch):
    async def other(scope,receive,send):
        await Response(status_code=404)(scope,receive,send)
    bridge=bff.ProjectReadBridge(other,SimpleNamespace(sdk=object()))
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=bridge),base_url='http://localhost') as client:
            body=dict(action='check',scope=case.scope,dependencies=[])
            async def post(data,age=0,change=False,cookie=False):
                raw=policy.encoded(dict(body=data,issued=int(time.time())-age))
                headers={'X-Fin-Project':policy.sign(b'read',raw,case.env)}
                if cookie:headers['Cookie']='x=browser'
                return (await client.post(sources.PATH,content=raw+(b' ' if change else b''),headers=headers)).status_code
            assert await post(body)==200
            assert await post(body,age=100)==403
            assert await post(body,change=True)==403
            assert await post(body,cookie=True)==403
            assert await post(dict(body,action='query',request={'as_of':'2099-01-01'}))==403
            case.allowed=False
            assert await post(body)==403
    asyncio.run(check())


def test_unselected_discovery_both_routes_exact_read_and_revoke(case, monkeypatch):
    from sec_agent.agent_runtime import personal_history, related_research
    from sec_agent.agent_runtime.personal_data_composition import history_navigation
    from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest as Request

    async def personal(req, **kw):
        assert req['operation'] == 'discover' and req['as_of'] == '2026-09-30'
        return dict(items=[], next_offset=None, warnings=[])

    async def org(req, *, preferred_execution_id, **kw):
        assert preferred_execution_id is None
        assert req['as_of'] == '2026-09-30'
        item = dict(reference='org.exact', title='Old memo', version=2, read_offset=112,
                    matched_terms=['margin'], match_kind='related')
        if req['operation'] == 'read':
            assert req['offset'] == 112 and req['reference'] == item['reference']
            item.update(text='old claim', offset=112, end_offset=121)
        else:
            assert req['operation'] == 'discover' and req['query'] == 'How did margin change?'
        return dict(items=[item], dependencies=[{'source':'r1'}], next_offset=None, warnings=[])

    monkeypatch.setattr(personal_history, 'query_history', personal)
    monkeypatch.setattr(history, 'query_organization_history', org)
    kwargs = dict(owner_id=case.row['owner_id'],thread_id=case.tid,root=case.root)
    def nav(**kw):
        return asyncio.run(history_navigation(Request.model_validate_json(json.dumps(kw)),
                         sponsorship=case.scope,native=object(),**kwargs))
    query = 'How did margin change?'
    found = nav(source_space='history',history_kind='related',operation='search',
                query=query,date_end='2026-09-30')
    assert 'old claim' not in found.model_dump_json()
    action = found.items[0]['readback']
    assert action['history_kind'] == 'project'
    opened = nav(**action).items[0]
    assert opened['history_access']=='body_window' and not opened['writer_citable']
    assert opened['history']['text']=='old claim'
    find = related_research.discovery_tool(scope=case.scope, sdk=object(), **kwargs).tool
    picked = json.loads(asyncio.run(find.ainvoke(dict(query=query,as_of='2026-09-30',open_windows=False))))['items'][0]['read']
    read = sources.project_history_tool(scope=case.scope,owner=kwargs['owner_id'],
                                        thread_id=case.tid,root=case.root).tool
    assert picked['tool']==read.name
    assert set(picked['args']) == {'request'}
    assert 'old claim' in asyncio.run(read.ainvoke(picked['args']))
    assert 'old claim' in asyncio.run(read.ainvoke(picked['args']['request']))
    failed = asyncio.run(read.ainvoke(dict(type='tool_call', name=read.name, id='mixed',
        args={**picked['args'], 'as_of': '2025-01-01'})))
    assert failed.status == 'error' and not failed.artifact and 'old claim' not in failed.content
    assert 'request' in read.tool_call_schema['properties']
    case.logged=False
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(TaskAttachmentStore(case.root),case.tid)


def test_wrong_history_ref_is_a_failed_receipt_without_disclosure(case, monkeypatch):
    async def denied(*args, **kw):
        raise ValueError("private detail")

    monkeypatch.setattr(sources, "project_history", denied)
    tool = sources.project_history_tool(scope=case.scope, thread_id=case.tid,
        owner=case.row["owner_id"], root=case.root).tool
    for reference in ("00000000-0000-4000-8000-000000000001", "o.example.answer.old"):
        msg = asyncio.run(tool.ainvoke(dict(type="tool_call", name=tool.name, id="read",
            args=dict(request=dict(operation="read", reference=reference)))))
        assert msg.status == "error" and msg.tool_call_id == "read" and not msg.artifact
        assert "private detail" not in msg.content
        assert ("完整 reference" if not reference.startswith("o.") else "未取得") in msg.content
