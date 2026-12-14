"""No provider, deployment, private archive or fixed subject required."""
import asyncio
from datetime import date
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from sec_agent.agent_runtime import personal_history, related_research as related
from sec_agent.agent_runtime.case_artifacts import CaseArtifacts
from sec_agent.agent_runtime.conversation_tools import history_tool
from sec_agent.agent_runtime.deepseek_structured_agents import _agentic_semantic_value
from sec_agent.agent_runtime.personal_data_composition import history_navigation
from sec_agent.agent_runtime.report_authoring import authoring_catalog, previous_research_page
from sec_agent.agent_runtime.research_orientation import PersonalOrientationSelection, observation_scope
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest as Request


def test_names_are_hints_and_not_product_or_sector_expansion(monkeypatch):
    rows = [dict(id='a', name='Example Systems', alias='NVDA'),
            dict(id='a', name='Example Systems', alias='Shared sector'),
            dict(id='b', name='Other', alias='Shared sector')]
    monkeypatch.setattr(related, 'open_library', lambda p: SimpleNamespace(
        _query=lambda sql: [] if 'sqlite_master' in sql else rows))
    assert set(related.issuer_aliases('英伟达的增长呢？', 'release')) == {'NVDA', '英伟达', 'Example Systems'}
    assert not related.issuer_aliases('XNVDA2 and Shared sector', 'release')
    assert '英伟达' in related.issuer_aliases('ＮＶＤＡ这期怎样', 'release')
    assert set(related.issuer_aliases('Example Systems and Other', 'release')) >= {'NVDA', 'Other'}
    rows.append(dict(id='b', name='Other', alias='NVDA'))
    assert 'Example Systems' not in related.issuer_aliases('英伟达', 'release')


def test_non_watchlist_authoritative_ticker_and_ambiguous_english(monkeypatch):
    def lookup(sql):
        if 'sqlite_master' in sql:
            return [1]
        if 'FROM company_cards' in sql:
            return [dict(entity_id='x', ticker='ON'), dict(entity_id='y', ticker='ZENX')]
        return [dict(id='x', name='Other Systems', alias=None), dict(id='y', name='Zen Systems', alias=None)]
    monkeypatch.setattr(related, 'open_library', lambda p: SimpleNamespace(_query=lookup))
    assert set(related.issuer_aliases('more on ZENX margins?', 'db')) == {'ZENX', 'Zen Systems'}
    assert 'ZENX' in related.issuer_aliases('Zen Systems', 'db')


def test_bilingual_names_and_current_unique_cards_only(monkeypatch):
    cards = [dict(entity_id='d', ticker='DELL')]
    names = ['Dell Technologies', '联想 Lenovo', 'Alphabet / Google', 'Other / Google']

    def lookup(sql):
        if 'sqlite_master' in sql:
            return [1]
        if 'FROM company_cards' in sql:
            return cards
        return [dict(id=key, name=name, alias=None) for key, name in zip('dlgo', names)]

    monkeypatch.setattr(related, 'open_library', lambda p: SimpleNamespace(_query=lookup))
    get = lambda q: set(related.issuer_aliases(q, 'release'))
    assert {'DELL', 'Dell Technologies'} <= get('戴尔利润')
    assert '戴尔' in get('Dell 如何')
    assert 'Lenovo' in get('联想份额')
    assert not get('Google 最近如何')
    assert not get('Technologies')
    cards.append(dict(entity_id='o', ticker='DELL'))
    assert not get('戴尔利润')


def test_related_is_bounded_search_with_explicit_version_reads():
    request = dict(operation='search', source_space='history', history_kind='related', query='a' * 220)
    assert PersonalOrientationSelection(**request).history_kind == 'related'
    for patch in [dict(query=''), dict(offset=1), dict(operation='catalog'), dict(operation='read', document_id='x'),
                  dict(source_space='library'), dict(history_kind='project')]:
        with pytest.raises(ValueError):
            Request(**{**request, **patch})
    assert 'history_kind' not in Request(operation='catalog').model_dump()


def test_related_groups_are_local_to_returned_windows_and_do_not_replace_references():
    def hit(ref, group, edition):
        return dict(title='same', reference=ref, read_offset=20, question_group_id=group,
                    question_edition_id=edition, is_reference=ref=='a')
    rows=related._candidates('project',[hit('a','private-key','early'),hit('b','other','early'),
                                        hit('c','private-key','late'),hit('d','private-key','early')], '2026-02-01')
    assert [(r['question_no'],r['edition_no']) for r in rows]==[(1,1),(2,1),(1,2),(1,1)]
    assert 'private-key' not in json.dumps(rows) and rows[0]['reader_reference']
    assert [r['reference'] for r in rows]==list('abcd')
    assert related._read_args(rows[2],20)==dict(operation='read',reference='c',offset=20,as_of='2026-02-01')


@pytest.fixture
def scoped(tmp_path, monkeypatch):
    seen = []
    async def access(request, **kwargs):
        r = personal_history.HistoryRequest.model_validate(request)
        seen.append(r)
        assert kwargs['owner_id'] == 'reader'
        record = dict(reference='p.ref', title='Earlier thesis', version=2, characters=700, url='/workspace/example',
                      match_kind='related', matched_terms=['margin'], match_offset=423, read_offset=320)
        if r.operation == 'read':
            assert r.offset == 320 and r.reference == record['reference']
            record.update(text='Compare the two renewal cohorts.', offset=320, end_offset=352)
        else:
            record['preview'] = 'not for automatic transfer'
        return dict(items=[record], warnings=[], next_offset=None)
    monkeypatch.setattr(personal_history, 'query_history', access)
    monkeypatch.setattr('sec_agent.agent_runtime.conversation_tools.query_history', access)
    return dict(sdk=object(), owner_id='reader', thread_id=str(uuid4()), root=tmp_path), seen


def test_chat_native_find_then_read_and_content_free_activity(scoped):
    cfg, seen = scoped
    events = []
    find = related.discovery_tool(**cfg, audit=events.append).tool
    read = history_tool(sdk=cfg['sdk'], owner_id=cfg['owner_id'], thread_id=cfg['thread_id'],
                        attachments_root=cfg['root'], audit=events.append).tool
    assert not seen  # Merely opening the chat must not send a private title.
    data = asyncio.run(find.ainvoke(dict(query='How have margins changed?', as_of='2024-06-30', open_windows=False)))
    assert 'not for automatic transfer' not in data
    action = json.loads(data)['items'][0]['read']
    assert action['tool'] == read.name
    text = asyncio.run(read.ainvoke(action['args']))
    assert 'renewal cohorts' in text
    assert [r.as_of for r in seen] == ['2024-06-30'] * 2
    assert [e['event'] for e in events] == ['discovery', 'read']
    public = json.dumps(events)
    assert all(term not in public for term in ('margin','Earlier thesis','cohorts','p.ref','reader'))
    assert '32' in events[-1]['objective']


def test_research_projection_and_handoff_read_only_exact_opened_windows(scoped):
    cfg, seen = scoped
    def nav(**kw):
        return asyncio.run(history_navigation(Request(**kw), native=cfg['sdk'], owner_id='reader',
                                             thread_id=cfg['thread_id'], root=cfg['root'], ceiling='2025-04-06'))
    hits = nav(source_space='history', operation='search', history_kind='related', query='margin',
               date_end=date(2030,1,1))
    hit = hits.items[0]
    prev = _agentic_semantic_value(hit)
    assert prev['history_access'] == 'candidate'
    assert prev['readback']['date_end'] == '2025-04-06'
    result = nav(**prev['readback'])
    row = result.items[0]
    assert seen[-1].as_of == '2025-04-06'
    assert _agentic_semantic_value(row)['history']['text'].startswith('Compare')
    assert not observation_scope(dict(selection=hit['readback'], result=result.model_dump()))['eligible_finding_reference']
    assert not row['numeric_fact_authority'] and not row['writer_citable']
    artifacts = CaseArtifacts.from_observed_sources({}, case_id='case', research_as_of='2025-04-06')
    artifacts._papers = {'P01': dict(task={'branch_id':'one'},author='a',workpaper=dict(thesis='test', claims=[]),sources={})}
    obs = [dict(status='success', content=[hit]), dict(status='denied', content=[row])]
    artifacts._author_states = {'P01': {'notebook': {'observations':obs}}}
    assert 'prior_work' not in authoring_catalog(artifacts)['papers'][0]
    obs.append(dict(status='success',content=[row,row]))
    menu = authoring_catalog(artifacts)['papers'][0]['prior_work']
    assert menu['opened_windows'] == 1 and menu['read']['arguments']['section'] == 'history'
    windows = previous_research_page(artifacts, 'P01', 0, 2)
    assert windows['windows'][0]['text'] == row['history']['text']
    assert not windows['writer_citable'] and not windows['numeric_fact_authority']
    assert not artifacts._sources


def test_discovery_reads_real_version_and_marks_only_the_opened_range(scoped):
    cfg, seen = scoped
    events = []
    find = related.discovery_tool(**cfg, audit=events.append).tool
    result = json.loads(asyncio.run(find.ainvoke(dict(query='margin', as_of='2024-06-30'))))
    hit = result['items'][0]
    assert hit['text'] == 'Compare the two renewal cohorts.' and hit['opened_with_search']
    assert [r.operation for r in seen] == ['discover', 'read']
    assert all(r.as_of == '2024-06-30' for r in seen)
    assert hit['next_read']['args']['request'] == dict(
        operation='read', reference='p.ref', offset=352, as_of='2024-06-30')
    assert hit['from_start']['args']['request']['offset'] == 0
    assert [r['event'] for r in events] == ['discovery', 'read']
    assert '随检索读回个人' in events[1]['objective'] and '32' in events[1]['objective']
    assert 'cohorts' not in str(events)
    page = asyncio.run(history_navigation(
        Request(source_space='history', operation='search', history_kind='related', query='margin'),
        native=cfg['sdk'], owner_id=cfg['owner_id'], thread_id=cfg['thread_id'], root=cfg['root'],
        ceiling='2024-06-30', open_first=True))
    item = _agentic_semantic_value(page.items[0])
    assert item['history_access'] == 'body_window' and item['history']['text'] == hit['text']
    assert item['next_readback']['offset'] == 352 and item['next_readback']['date_end'] == '2024-06-30'
    assert item['from_start']['offset'] == 0
    assert not item['numeric_fact_authority'] and not item['writer_citable']


@pytest.mark.parametrize('changed', [dict(version=3), dict(sha256='different'), dict(reference='other'),
                                     dict(offset=3), dict(end_offset=20), dict(text='')])
def test_never_count_a_changed_or_invalid_window_as_read(changed):
    hit = dict(reference='r', version=1, sha256='a', characters=4, read_offset=0)
    with pytest.raises(ValueError):
        related._join_window(hit, {'items': [{**hit, 'text': 'abcd', 'offset': 0, 'end_offset': 4, **changed}]})
    assert 'opened_with_search' not in hit


def test_library_character_zero_is_exact_node_start_only():
    req = dict(operation='read', source_space='library', document_id='doc', node_id='node')
    assert Request(**req, character_offset=0).node_id == 'node'
    for patch in [dict(character_offset=1), dict(character_offset=0, offset=1),
                  dict(character_offset=0, node_id=None)]:
        with pytest.raises(ValueError):
            Request(**{**req, **patch})


def test_financial_lookup_requires_unique_card_and_alias_and_preserves_query(tmp_path, monkeypatch):
    from sec_agent.research_foundation import industry_data, research_library as library

    path = tmp_path/'example.sqlite'
    path.touch()
    db = object.__new__(library.ResearchLibrary)
    db.path = path
    db._release_stat = library._file_identity(path)
    db.manifest = {'sha256': '1'*64}
    monkeypatch.setattr(industry_data, 'installed', lambda path: True)
    monkeypatch.setattr(db, 'entities', lambda: [dict(id='COMPANY::one', name='One', kind='company')])
    cards = [dict(entity_id='COMPANY::one')]
    aliases = [dict(alias='AAA', entity_id='COMPANY::one')]
    monkeypatch.setattr(db, '_query', lambda sql, args=(): (
        aliases if 'FROM aliases' in sql else [1] if 'sqlite_master' in sql else cards if args == ('AAA',) else []))
    requests = []

    def page(path, issuer, **kwargs):
        requests.append((issuer, kwargs))
        return dict(items=[dict(value='17', unit='USD')], total=1, next_offset=None)

    monkeypatch.setattr(industry_data, 'data_page', page)
    req = Request(source_space='library', operation='data', entity_id='AAA', query='Revenue',
                  fiscal_year=2023, fiscal_period='FY', data_kind='financial')
    def run(request=req):
        return db.navigate(request, '2024-01-03')

    hit = run()
    assert 'resolved to COMPANY::one' in hit.notice and req.entity_id == 'AAA'
    assert requests[0][0] == 'COMPANY::one'
    assert requests[0][1]['as_of'] == '2024-01-03' and requests[0][1]['fiscal_year'] == 2023
    assert not hit.items[0]['numeric_fact_authority']
    canonical = run(req.model_copy(update={'entity_id':'COMPANY::one'}))
    assert canonical.execution_receipt.provider_receipt_digest == hit.execution_receipt.provider_receipt_digest
    cards.append(dict(entity_id='COMPANY::two'))
    assert 'unknown_entity' in run().notice
    cards.pop()
    aliases.append(dict(alias='aaa',entity_id='COMPANY::two'))
    assert 'unknown_entity' in run().notice
    assert len(requests) == 2


def test_authority_mismatch_and_failed_discovery_are_never_empty_results(scoped, monkeypatch):
    cfg, seen = scoped
    with pytest.raises(ValueError,match='scope_mismatch'):
        asyncio.run(related.discover('topic',scope=dict(owner_id='other'),**cfg))
    assert not seen
    async def broken(*a, **kw):
        raise ValueError('unavailable')
    monkeypatch.setattr(personal_history, 'query_history', broken)
    with pytest.raises(ValueError,match='unavailable'):
        asyncio.run(related.discover('topic',**cfg))
