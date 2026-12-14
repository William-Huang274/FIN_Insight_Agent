"""Offline contract and handoff tests. No model or business account required."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.workbench.backend.api.v1.projects import build_projects_router
from sec_agent.agent_runtime.ongoing_research_tools import personal_tools, organization_tools
from sec_agent.research_foundation.asset_workspace import AssetWorkspace
from sec_agent.research_foundation.ongoing_research import Content, Decision, Revision, Suggestion, portable, decode
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_library import ProjectConflict
from sec_agent.research_foundation.research_collection import Collection
from sec_agent.research_foundation.research_inbox import Inbox, organization_key
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore


def variable(value):
    return dict(kind='assumption', text='retained customers', value=value, unit='accounts', period='FY1')


def model():
    return Content(kind='model', title='Renewal income', entries={
        'active': variable('100'), 'fee': dict(kind='assumption', text='price', value='4', unit='USD/account'),
        'income': dict(kind='forecast', text='renewals', expression='active*fee', unit='USD')})


def changes():
    return Revision(base=1, changes=[
        dict(key='active', entry=variable('80'), why='observed churn'),
        dict(key='fee', entry=dict(kind='assumption', text='price', value='5', unit='USD/account'), why='proposed increase')])


@pytest.fixture
def case(tmp_path):
    ws = AssetWorkspace(tmp_path/'project-library')
    project = str(uuid4())
    for owner in ('local-pilot', 'someone'):
        ws.library.save(owner, 0, dict(projects=[dict(id=project, name='coverage')], assignments={}, pinned=[]))
    c = Collection(ws.library, 'local-pilot', project)
    v = c.create(model(), 'opening')
    return ws, c, v, v['edition']['asset']


def copied(ws, c, v, root):
    row = ws.resolve(c.owner, v['ref'])[1]
    store, thread = TaskAttachmentStore(root), str(uuid4())
    store.copy_project_materials(thread, c.project, [row])
    return store, thread, {g.tool.name:g.tool for g in personal_tools(store, thread)}


def test_question_model_cross_thread_and_partial_choice(case, tmp_path):
    ws, c, v, asset = case
    question = c.create(Content(kind='question', title='Is growth durable?', entries={
        'doubt':dict(kind='alternative', text='Pricing or retention?', review_on='2030-01-01',
                     links=[dict(asset=asset, version=1, key='income', relation='depends on')])}), 'why')
    assert not c.dependents(asset)[0]['needs_review']
    store, thread, tools = copied(ws, c, v, tmp_path/'attachments')
    see, propose = tools['inspect_research_asset'], tools['propose_research_change']
    resource = see.invoke({'action':'find'})['items'][0]['resource']
    args = dict(resource=resource, revision=changes().model_dump(mode='json'))
    assert see.invoke(dict(action='try_changes', **args))['results']['income'] == '400'
    assert not c.reviews(asset)
    assert propose.invoke(args) == propose.invoke(args)
    [review] = c.reviews(asset)
    assert review['origin'] == 'task:'+thread
    assert c.read(asset) == v
    choice = Decision(accept=['active'], reject=['fee'], reason='only churn was observed', expected_version=1)
    assert c.decide(asset, review['id'], choice, commit=False)['results']['income'] == '320'
    assert c.read(asset) == v
    new = c.decide(asset, review['id'], choice, commit=True)
    assert new['ref']['asset_id'] == v['ref']['asset_id']
    assert new['edition']['results']['income'] == '320'
    assert len(c.reviews(asset)[0]['decisions']) == 2
    assert 'proposed increase' not in ws.read(c.owner,new['ref'])['text']
    assert c.dependents(asset)[0]['needs_review']
    assert c.read(question['edition']['asset']) == question
    assert see.invoke(dict(action='read',resource=resource))['version'] == 1
    again = Collection(AssetWorkspace(tmp_path/'project-library').library,c.owner,c.project)
    _, _, other = copied(ws,c,again.read(asset),tmp_path/'attachments')
    read = other['inspect_research_asset']
    rid = read.invoke({'action':'find'})['items'][0]['resource']
    assert read.invoke(dict(action='read',resource=rid,query='income'))['items'][0]['result']=='320'
    assert isinstance(read.invoke(dict(action='read',resource=resource)),str)
    assert not ws.read(c.owner, v['ref'])['editable']
    assert len(c.history(asset)) == 2
    with pytest.raises(ProjectConflict):
        c.decide(asset, review['id'], choice, commit=True)
    assert store.get(thread,resource)['project_origin']['document_id']==v['ref']['version_id']


def test_access_and_private_recall(case,tmp_path):
    ws,c,v,asset=case
    c.alias(asset,'last renewal table')
    assert c.search('last renewal')['items'][0]['asset']==asset
    assert 'last renewal' not in ws.read(c.owner,v['ref'])['text']
    other=Collection(ws.library,'someone',c.project)
    assert other.search(rank=lambda *_:[asset])['items']==[]
    with pytest.raises(KeyError):
        other.read(asset)
    _,_,tools=copied(ws,c,v,tmp_path/'attachments')
    read=tools['inspect_research_asset']
    rid=read.invoke({'action':'find'})['items'][0]['resource']
    def revoke(*_):
        ws.library.set_access(c.owner,c.project,'document',v['ref']['version_id'],True)
        return [asset,'not-authorized']
    assert not c.search('table',rank=revoke)['items']
    assert isinstance(read.invoke(dict(action='read',resource=rid)),str)
    with pytest.raises(ProjectAssetUnavailable):
        c.read(asset)


def test_conflicts_and_invalid_partial_decision_roll_back(case):
    ws,c,v,asset=case
    base=decode(ws.read(c.owner,v['ref'])['text'])
    rev=Revision(base=1,changes=[dict(key='n',entry=variable('2'),why='new'),
        dict(key='income',entry=dict(kind='estimate',text='new calc',unit='USD',expression='fee*n'),why='formula')])
    p=c.propose(Suggestion.model_validate(portable(base,rev)['proposal']))
    with pytest.raises(ValueError):
        c.decide(asset,p['id'],Decision(accept=['income'],reason='partial',expected_version=1),commit=True)
    assert not c.reviews(asset)[0]['decisions']
    def concurrent(_):
        try:
            return c.edit(asset,changes(),'direct')['edition']['version']
        except ProjectConflict:
            return 'blocked'
    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(concurrent,range(2)))=={2,'blocked'}
    with pytest.raises(ProjectConflict):
        c.decide(asset,p['id'],Decision(accept=['n'],reason='stale',expected_version=2),commit=True)
    assert len(c.history(asset))==2
    with pytest.raises(ValueError):
        ws.library.documents.add(c.scope,'fork.txt',b'fork',revision={'parent':c.read(asset)['ref']['version_id'],'change_kind':'correction'})


@pytest.mark.parametrize('expr',['income+1','missing*fee','active/0','active**2','active.foo','sum(active)'])
def test_no_unbound_or_unsafe_arithmetic(case,expr):
    _,c,v,asset=case
    with pytest.raises(ValueError):
        c.edit(asset,Revision(base=1,changes=[dict(key='income',entry=dict(kind='result',text='test',unit='USD',expression=expr),why='test')]),'try')
    assert c.read(asset)==v


def test_http_roundtrip_and_pin(case):
    ws,c,v,asset=case
    app=FastAPI()
    app.include_router(build_projects_router(ws.library.documents.root,None))
    client=TestClient(app)
    path=f'/projects/{c.project}/ongoing'
    headers={'X-Workbench-Request':'1'}
    assert client.post(path,json={'kind':'question','title':'x','reason':'first'}).status_code==403
    assert client.post(path,headers=headers,json={'kind':'question','title':'x','reason':'first'}).status_code==200
    assert client.get(path).headers['cache-control']=='no-store'
    pin=client.post(path+'/'+asset+'/context',headers=headers,json=dict(version=1,memory_version=0,question='Does retention support renewal growth?')).json()
    assert pin['refs']==[v['ref']]
    c.edit(asset,changes(),'changed')
    assert ws.context(c.owner,pin['context_id'])['refs']==[v['ref']]
    assert client.get(path+'/'+asset).json()['edition']['version']==2
    assert client.post(path+'/'+asset+'/edit',headers=headers,json=dict(**changes().model_dump(mode='json'),reason='late')).status_code==409


def test_workbook_api_preserves_original_and_clears_caches(case):
    from openpyxl import Workbook,load_workbook
    ws,c,_,_=case
    app=FastAPI()
    app.include_router(build_projects_router(ws.library.documents.root,None))
    client=TestClient(app)
    path=f'/projects/{c.project}/ongoing'
    h={'X-Workbench-Request':'1','X-File-Name':'book.xlsx'}
    book=Workbook()
    sheet=book.active
    sheet['A1']='source'
    sheet['A1'].hyperlink='https://example.com/filing'
    sheet['B1']=100
    sheet['B2']='=B1*2'
    sheet['B3']='=IF(B1=0,1,B1)'
    buf=BytesIO()
    book.save(buf)
    assert client.post(path+'/workbooks',headers=h,content=b'invalid').status_code==422
    res=client.post(path+'/workbooks',headers=h,content=buf.getvalue()).json()['edition']
    assert res['results']=={'s1_B2':'200'}
    assert res['entries']['s1_B3']['kind']=='excel_formula'
    p=path+'/'+res['asset']
    cell=res['entries']['s1_B1']
    cell['value']='0'
    update=dict(base=1,changes=[dict(key='s1_B1',entry=cell,why='scenario')],reason='revised')
    assert client.post(p+'/edit',headers=h,json=update).json()['edition']['results']=={'s1_B2':'0'}
    assert client.get(p+'/workbook?version=2&original=true').content==buf.getvalue()
    data=client.get(p+'/workbook?version=2').content
    saved=load_workbook(BytesIO(data)).active
    assert saved['B1'].value==0 and saved['B2'].value=='=B1*2'
    assert saved['A1'].hyperlink.target.endswith('filing')


def test_organization_only_selected_exact_grant(case,tmp_path,monkeypatch):
    ws,c,v,asset=case
    class Reader:
        revoked=False
        grant=dict(organization_id='o',project_id='p',draft_id='d',execution_id='e',manifest_digest='m')
        inputs={'selected':dict(title='FIN-Research Renewal',source_provenance={'ongoing_research':{'asset':asset}})}
        def _grant(self):
            if self.revoked:raise PermissionError
            return self.grant,{},self.inputs
        def _read(self,resource):
            self._grant()
            assert resource=='selected'
            return ws.read(c.owner,v['ref'])
        def _after(self,grant):
            assert self._grant()[0]==grant
    r=Reader()
    monkeypatch.setenv('FINSIGHT_RESEARCH_INBOX',str(tmp_path))
    assert organization_tools(r,{'inputs':[]})==[]
    gs=organization_tools(r)
    assert [g.effect for g in gs]==['read','working_note_write']
    proposal=gs[1].tool
    args=dict(resource='selected',revision=changes().model_dump(mode='json'))
    assert proposal.invoke(args)==proposal.invoke(args)
    box=Inbox(tmp_path)
    assert len(box.list(organization_key(r.grant),0))==1
    assert box.list(organization_key(dict(r.grant,manifest_digest='other')),0)==[]
    assert c.read(asset)==v and not c.reviews(asset)
    r.revoked=True
    with pytest.raises(PermissionError):
        proposal.invoke(args)


def test_published_version_roundtrip_with_real_reader(case, tmp_path, monkeypatch):
    import json
    from hashlib import sha256
    from apps.workbench.backend.space_assets import SpaceAssets
    from apps.workbench.backend.api.v1.ongoing_research import organization_proposals
    from sec_agent.research_foundation.organization_execution_access import OrganizationExecutionReader

    ws, c, v, asset = case
    shared = SpaceAssets(tmp_path/'org')
    org, project, draft, execution, space, first, other = [str(uuid4()) for _ in range(7)]
    scope = dict(organization_id=org, project_id=project, draft_id=draft)
    rows = [dict(resource_id=r, binding=shared.publish(ws, c.owner, r, org, space, v['ref']))
            for r in (first, other)]
    manifest = dict(**scope, contract_version='organization_research_inputs.v1',
                    visibility_policy='current_project_and_all_inputs', research_as_of='2026-12-01',
                    inputs=[dict(resource_id=r['resource_id'], space_id=space, ref=r['binding']['ref']) for r in rows],
                    input_selection=dict(contract_version='organization_input_selection.v1',
                                         selected_resource_ids=[first], retrieval_resource_ids=[first, other]))
    text = json.dumps(manifest)
    digest = 'sha256:' + sha256(text.encode()).hexdigest()
    grant = dict(**scope, contract_version='organization_execution_binding.v1', status='bound',
                 execution_id=execution, thread_id=execution, manifest_text=text, manifest_digest=digest, inputs=rows)

    def authority():
        return grant
    authority.execution_id, authority.manifest_digest = execution, digest
    monkeypatch.setenv('FINSIGHT_RESEARCH_INBOX', str(tmp_path/'inbox'))
    inspect, suggest = organization_tools(OrganizationExecutionReader(shared.workspace, authority), grant)
    assert [i['resource'] for i in inspect.tool.invoke(dict(action='find'))['items']] == [first]
    assert inspect.tool.invoke(dict(action='read', resource=first))['asset'] == str(asset)
    assert '请从本任务' in suggest.tool.invoke(dict(resource=other, revision=changes().model_dump()))
    ident = suggest.tool.invoke(dict(resource=first, revision=changes().model_dump()))['proposal_id']

    async def business(actor, method, path, body=None):
        assert actor == c.owner and method == 'POST'
        if path.endswith('/material-access'):
            return dict(**scope, id=draft, manifest=manifest, manifest_digest=digest, inputs=rows)
        assert path.endswith('/navigation-access')
        return dict(contract_version='organization_navigation_access.v1',
                    binding={k:v for k,v in grant.items() if k not in ('manifest_text','inputs')},
                    grant=grant if body['include_grant'] else None)

    app = FastAPI()
    @app.get('/read')
    def read():
        return organization_proposals(shared.workspace, business, c.owner, project, draft, execution, 0)
    assert [r['id'] for r in TestClient(app).get('/read').json()] == [ident]
    assert c.read(asset) == v and not c.reviews(asset)
