"""Read-only history projections. Synthetic identities, actual native binding validation."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from apps.workbench.backend import organization_history as history
from sec_agent.agent_runtime.organization_native_contract import context, digest
from sec_agent.agent_runtime.studio_configuration import default_configuration


def example(owner, project, organization, *, eid=None, studio=None, question='示例议题',
            title='示例历史', as_of='2025-09-30', updated='2025-10-01T03:20:10+00:00',
            messages=None, report=None, demand=True):
    """Return a full read-access binding and a matching SDK field projection."""
    eid = eid or str(uuid4())
    execution = dict(mode='normal', model='deepseek-v4-flash', branch_ids=[])
    grant = dict(read_contract='organization_research_read.v1', reader=owner, project_id=project,
                 organization_id=organization, execution_id=eid, thread_id=eid, draft_id=str(uuid4()),
                 run_id=str(uuid4()), prepare_operation_id=str(uuid4()), title=title, question=question,
                 manifest_digest=digest([eid, as_of]), manifest_text=json.dumps(dict(research_as_of=as_of)),
                 prepare_request_digest=digest([eid, 'prepare']), execution_closed=False,
                 prepare_request=dict(contract_version='organization_native_preparation.v2' if demand
                                      else 'organization_native_preparation.v1', execution=execution))
    config = dict(configurable=dict(finsight_execution=execution, finsight_research_as_of=as_of,
                  finsight_organization_execution=context(grant),
                  finsight_studio=studio or default_configuration().model_dump(mode='json')))
    grant['configuration_digest'] = digest(config)
    grant['run_ids'] = [grant['run_id']]
    meta = dict(surface='organization_research_workbench', owner_id='organization:' + organization,
                graph='research_session', organization_prepared=True, native_execution_enabled=False,
                organization_execution=context(grant), title=title, pending_question=question,
                organization_run_configuration=config, configuration_digest=digest(config), research_as_of=as_of)
    data = dict(messages=messages or [], report=report, version=1 if report else None,
                conversation=[], artifact_status='submitted',artifact_kind='report' if report else 'answer')
    return grant, dict(thread_id=eid, metadata=meta, updated_at=updated, status='idle', extracted=data)


def page_of(grants, following=None):
    bindings = {}
    items = []
    for grant in grants:
        items.append({k: grant[k] for k in ('draft_id', 'run_id', 'execution_id', 'title')})
        item = {k: grant[k] for k in (*history._IDENTITY, 'manifest_text')}
        item['prepare_request'] = {'execution': grant['prepare_request']['execution']}
        bindings[grant['execution_id']] = item
    return dict(items=items, read_bindings=bindings, next_offset=following)


@pytest.fixture
def env(monkeypatch):
    owner, project, org = 'oidc:reader', str(uuid4()), str(uuid4())
    messages = [dict(type='human', content='原问题'), dict(type='ai', content='机密工具调用', tool_calls=[{}]),
                dict(type='tool', content='机密回执'),
                dict(type='ai', content='机密标记', additional_kwargs={'finsight_runtime_receipt': True}),
                dict(type='ai', content='<｜｜DSML｜｜invoke 机密指令'),
                dict(type='ai', content='公开回复，毛利率下降。', additional_kwargs={'reasoning_content': '机密推理'})]
    studio = default_configuration().model_dump(mode='json')
    first, a = example(owner, project, org, messages=messages, report='年报' * 160 + '利润率', studio=studio)
    second, b = example(owner, project, org, studio=studio, demand=False, messages=messages)
    b['extracted']['conversation'] = [dict(role='assistant', content='另一份可以阅读的问答')]
    v = SimpleNamespace(owner=owner, membership=dict(id=project, organization_id=org, role='manager', archived=False),
                        grants={first['execution_id']: first, second['execution_id']: second},
                        rows={a['thread_id']: a, b['thread_id']: b}, first=a['thread_id'], second=b['thread_id'],
                        extracts=0, reads=0, revoke=False)

    async def authority(pid, eid):
        v.reads += 1
        if str(pid) != project or eid not in v.grants:
            raise HTTPException(403)
        return deepcopy(v.grants[eid])

    async def business(reader, method, path):
        assert reader == owner and method == 'GET'
        if path == 'projects/' + project:
            return v.membership
        assert path.startswith('projects/' + project + '/research-executions?include_read_bindings=true&offset=')
        offset = int(path.split('offset=')[-1])
        grants = list(v.grants.values())
        return page_of(grants[offset:offset+1], offset+1 if offset+1 < len(grants) else None)

    async def search(*, ids, select, limit, extract=None):
        v.extracts += int(bool(extract))
        if v.revoke:
            v.grants.pop(v.first, None)
        return [{k: deepcopy(row[k]) for k in [*select, *(['extracted'] if extract else [])]}
                for eid, row in v.rows.items() if eid in ids]

    monkeypatch.setattr(history, 'service_owner', lambda: v.owner)
    monkeypatch.setattr(history, 'space_business_request', business)
    monkeypatch.setattr(history, 'read_authority', authority)
    v.scope = dict(owner_id=owner, project_id=project, organization_id=org)
    v.sdk = SimpleNamespace(threads=SimpleNamespace(search=search))

    def query(op='search', preferred=None, **payload):
        return asyncio.run(history.query_organization_history(dict(operation=op, **payload), sdk=v.sdk,
                           preferred_execution_id=preferred, **v.scope))
    v.query = query
    return v


def test_visible_only_preferred_across_pages_and_cached_projection(env):
    first = env.query(preferred=env.second, limit=1)
    assert first['items'][0]['preview'].endswith('另一份可以阅读的问答')
    assert first['next_offset'] == 1
    before = env.extracts
    other = env.query(preferred=env.second, offset=1)
    assert env.extracts == before
    assert {r['kind'] for r in other['items']} == {'organization_report', 'organization_dialogue'}
    assert '机密' not in json.dumps(other, ensure_ascii=False)
    assert len(other['dependencies']) == 1
    assert not env.query(query='机密')['items']
    assert env.query(query='利润率')['items'][0]['match_offset'] == 320
    assert env.query(query='毛利率')['items'][0]['execution_id'] == env.first


def test_terms_can_span_title_and_public_body_but_not_documents_or_hidden_content(env):
    found=env.query(query='示例历史 利润率',as_of='2025-10-01')
    hit,=found['items']
    assert hit['match_kind']=='all_terms' and hit['match_offset']==320
    assert hit['preview'].endswith('利润率')
    assert env.query('read',reference=hit['reference'])['items'][0]['text'].endswith('利润率')
    for term in ('毛利率 利润率','示例历史 机密','利润率 另一份'):
        assert not env.query(query=term)['items']
    assert not env.query(query='示例历史 利润率',as_of='2025-09-30')['items']
    query='示例历史 利润率 译名'
    assert not env.query(query=query)['items']
    partial=env.query(query=query,preferred=env.first)
    candidate,=partial['items']
    assert candidate['match_kind']=='selected_source_partial'
    assert candidate['matched_terms']==['示例历史','利润率'] and 'No full match' in partial['notice']
    assert not env.query(query=query,preferred=env.second)['items']
    assert not env.query(query=query,preferred=env.first,as_of='2025-09-30')['items']


def test_read_rejects_changed_text_and_late_versions(env):
    hit = env.query(query='利润率', as_of='2025-10-01')['items'][0]
    ref = hit['reference']
    assert len(ref) < 320
    result = env.query('read', reference=ref, max_chars=200)
    assert result['next_offset'] == 200
    last = env.query('read', reference=ref, offset=200)
    assert last['items'][0]['text'].endswith('利润率') and last['next_offset'] is None
    assert not env.query(as_of='2025-09-30')['items']
    with pytest.raises(HTTPException):
        env.query('read', reference=ref, as_of='2025-09-30')
    env.rows[env.first]['extracted']['report'] = '已修改'
    with pytest.raises(HTTPException):
        env.query('read', reference=ref)


def test_member_identity_and_project_enforced_even_on_warm_path(env):
    env.query()
    env.membership['archived'] = True
    with pytest.raises(HTTPException):
        env.query()
    env.membership.update(archived=False, role='viewer')
    with pytest.raises(HTTPException):
        env.query()
    env.membership.update(role='researcher', organization_id=str(uuid4()))
    with pytest.raises(HTTPException):
        env.query()
    env.membership.update(organization_id=env.scope['organization_id'])
    env.owner = 'oidc:other'
    with pytest.raises(HTTPException):
        env.query()


def test_revoke_stops_search_read_and_both_dispatch_checks_without_native_roundtrip(env):
    hits = env.query()
    deps = hits['dependencies']
    ref = next(x['reference'] for x in hits['items'] if x['execution_id'] == env.first)
    asyncio.run(history.check_organization_history_batch(deps, sdk=None, **env.scope))
    one = next(d for d in deps if d['execution_id'] == env.first)
    asyncio.run(history.check_organization_history(one, sdk=None, **env.scope))
    env.grants.pop(env.first)
    assert not env.query(query='毛利率')['items']
    with pytest.raises(HTTPException):
        env.query('read', reference=ref)
    with pytest.raises(HTTPException):
        asyncio.run(history.check_organization_history(one, sdk=None, **env.scope))
    with pytest.raises(HTTPException):
        asyncio.run(history.check_organization_history_batch(deps, sdk=None, **env.scope))


def test_revoke_during_search_and_changed_binding(env):
    deps = env.query()['dependencies']
    env.grants[env.second]['run_id'] = str(uuid4())
    with pytest.raises(HTTPException):
        asyncio.run(history.check_organization_history_batch(deps, sdk=None, **env.scope))
    env.revoke = True
    with pytest.raises(HTTPException):
        env.query()


def test_missing_session_is_not_an_answer_and_scope_is_not_a_model_argument(env):
    del env.rows[env.first]
    result = env.query()
    assert 'organization_native_thread_missing' in result['warnings']
    assert all(item['execution_id'] != env.first for item in result['items'])
    with pytest.raises(ValueError):
        env.query(owner_id='other')
    env.rows[env.second]['metadata']['owner_id'] = 'organization:' + str(uuid4())
    with pytest.raises(ValueError):
        env.query()


def test_discover_without_preselection_reads_version_and_protects_even_titles(env):
    body = 'ß' * 1399 + ' Acme gross margin fell in FY2025. A one-off contract expired.'
    env.rows[env.first]['extracted']['report'] = body
    env.rows[env.second]['extracted']['conversation'] = [
        dict(role='assistant', content='OtherCo 毛利率。AcmePlus 的营收。')]
    query = dict(query='示例企业去年的毛利率为什么下降，营收还好吗？',
                 aliases=['示例企业', 'ACME'], as_of='2025-10-01')
    result = env.query('discover', **query)
    hit, = result['items']
    assert hit['kind'] == 'organization_report' and hit['match_kind'] == 'related'
    assert {'acme', 'gross margin'} <= set(hit['matched_terms'])
    assert 'text' not in hit and 'preview' not in hit and 'expired' not in str(result)
    assert hit['match_offset'] == 1400 and 0 < hit['read_offset'] <= 1400
    read = env.query('read', reference=hit['reference'], offset=hit['read_offset'], as_of=query['as_of'])
    assert read['items'][0]['text'] == body[hit['read_offset']:]
    assert read['dependencies'] == result['dependencies']
    assert not env.query('discover', **{**query, 'as_of': '2025-09-30'})['items']
    assert not env.query('discover', query='机密')['items']
    env.grants.pop(env.first)
    assert not env.query('discover', **query)['items']
    with pytest.raises(HTTPException):
        asyncio.run(history.check_organization_history_batch(result['dependencies'], sdk=None, **env.scope))


def test_discovery_excludes_question_only_and_ignores_unrelated_preference(env):
    env.rows[env.first]['extracted'].update(report=None, messages=[])
    result = env.query('discover', query='示例议题', preferred=env.first)
    assert [item['execution_id'] for item in result['items']] == [env.second]
    assert 'organization_question' in {item['kind'] for item in env.query()['items']}


def test_discovery_uses_current_question_even_with_cached_text(env, tmp_path):
    from sec_agent.research_foundation import research_questions as questions
    project, org = env.scope['project_id'], env.scope['organization_id']
    g, row = example(env.owner, project, org, question='另一问题', title='示例历史',
                     report='示例议题也有另一种判断')
    third = g['execution_id']
    env.grants[third], env.rows[third] = g, row

    def discover(**kwargs):
        return asyncio.run(history.query_organization_history(
            dict(operation='discover',query='示例议题',**kwargs), sdk=env.sdk,
            attachments_root=tmp_path, **env.scope))
    def identity(eid):
        grant = env.grants[eid]
        return questions.organization(env.owner, project, eid, grant['draft_id'], grant['question'],
                                      env.rows[eid]['metadata']['research_as_of'])

    found = discover(limit=2)
    assert len({i['question_group_id'] for i in found['items']}) == 2
    assert third in {i['execution_id'] for i in found['items']}
    all_hits = found['items'] + discover(offset=found['next_offset'])['items']
    assert {i['execution_id'] for i in all_hits} == {env.first,env.second,third}
    by_id = {i['execution_id']:i for i in all_hits}
    assert by_id[env.first]['question_group_id'] == by_id[env.second]['question_group_id']
    ref = by_id[third]['reference']
    questions.assign(tmp_path,env.owner,identity(third),'link',identity(env.first))
    questions.assign(tmp_path,env.owner,identity(third),'pin')
    updated = discover()['items']
    assert len({i['question_group_id'] for i in updated}) == 1
    assert len({i['question_edition_id'] for i in updated[:2]}) == 2
    assert next(i for i in updated if i['execution_id']==third)['is_reference']
    assert env.query('read',reference=ref)['items'][0]['text']=='示例议题也有另一种判断'
    assert not discover(as_of='2025-09-29')['items']
    env.grants.pop(third)
    assert all(not i['is_reference'] for i in discover()['items'])
    with pytest.raises(HTTPException):
        env.query('read',reference=ref)
