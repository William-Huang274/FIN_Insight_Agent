"""No network, deployed data or provider credentials required."""
import asyncio
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sec_agent.agent_runtime.personal_history import HistoryRequest, query_history
from sec_agent.research_foundation.project_asset_access import (
    ProjectAssetUnavailable, require_task_assets, task_source_dependencies,
)
from sec_agent.research_foundation.project_library import ProjectLibrary
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore


def uid():
    return str(uuid4())


class Threads:
    def __init__(self, caller):
        self.caller = caller
        self.rows = []
        self.meta = dict(owner_id='alice', graph='conversation_session', surface='finsight_general_conversation')

    async def search(self, **kw):
        if 'extract' not in kw:
            assert kw['ids'] == [self.caller]
            return [dict(thread_id=self.caller, metadata=self.meta)]
        assert kw['metadata'] == dict(owner_id='alice', surface='research_workbench')
        assert 'values.messages' not in kw['extract'].values()
        # Simulate a server returning unrelated rows too. Enforce ownership again locally.
        rows = [r for r in self.rows if not kw.get('ids') or r['thread_id'] in kw['ids']]
        return rows[kw['offset']:kw['offset'] + kw['limit']]


@pytest.fixture
def case(tmp_path):
    thread, project = uid(), uid()
    library = ProjectLibrary(tmp_path / 'project-library')
    store = TaskAttachmentStore(tmp_path / 'attachments')
    for owner in ('alice', 'bob'):
        library.save(owner, 0, dict(projects=[dict(id=project, name='archive')]))
    sdk = SimpleNamespace(threads=Threads(thread))
    args = dict(sdk=sdk, owner_id='alice', thread_id=thread, attachments_root=store.root)

    def add(name, body, owner='alice', *, report=True, dependencies=()):
        origin = dict(thread_id=uid(), report_version=3, report_digest=sha256(body.encode()).hexdigest(),
                      phase='draft', human_edit_count=0, source_dependencies=dependencies)
        return library.documents.add(library.scope(owner, project), name + '.md', body.encode(),
                                     research_origin=origin if report else None)['document_id']

    def ask(operation='search', **params):
        return asyncio.run(query_history(dict(operation=operation, **params), **args))

    return SimpleNamespace(**args, project=project, library=library, store=store, add=add, ask=ask)


def test_project_fts_short_terms_offsets_and_version(case):
    case.add('年度分析', 'ß' + 'x' * 220 + '利润 Revenue + "quote"' + 'y' * 300)
    case.add('【历史题目】研究', '只有题目', report=False)
    case.add('私人上传', '利润', report=False)
    case.add('other', '利润', owner='bob')
    first = case.ask(limit=1)
    second = case.ask(offset=first['next_offset'], limit=1)
    assert second['next_offset'] is None
    assert {r['kind'] for r in first['items'] + second['items']} == {'project_report', 'archived_question'}
    hit, = case.ask(query='利润')['items']
    assert hit['version'] == 3 and hit['phase'] == 'draft' and 'text' not in hit
    assert case.ask(query='revenue + "quote"')['items'][0]['reference'] == hit['reference']
    result = case.ask('read', reference=hit['reference'], offset=hit['match_offset'], max_chars=200)
    item, = result['items']
    assert item['text'].startswith('利润 Revenue') and len(item['text']) == 200
    assert item['pages'] and result['next_offset'] == item['end_offset']
    assert 'asset=UPLOAD%3A%3A' in item['url']
    assert not case.ask(query='私人')['items']
    with pytest.raises(ValueError, match='version_changed'):
        case.ask('read', reference=hit['reference'] + '0')


def test_discover_full_question_matches_alias_and_reads_body_without_preselecting(case):
    body = 'ß' * 1799 + ' Inventory and operating cash flow diverged when warranties changed.'
    doc = case.add('ACME 存货分析', body)
    case.add('同行库存比较', 'ACME 仅为同行，库存与营收都变了。')
    case.add('仅前缀相同', 'ACMEPLUS inventory')
    case.add('【历史题目】ACME 库存', 'ACME 库存', report=False)
    case.add('ACME 私人研究', body, owner='bob')
    params = dict(query='示例公司的存货和经营现金流最近有何变化，营收如何？', aliases=['示例公司', 'Acme'])
    result = case.ask('discover', limit=1, **params)
    item, = result['items']
    assert item['document_id'] == doc and item['match_kind'] == 'related'
    assert 'warranties' not in str(result) and 'text' not in item and 'preview' not in item
    assert 'inventory' in item['matched_terms'] and item['match_offset'] == 1800
    rest = case.ask('discover', offset=result['next_offset'], **params)
    assert len(rest['items']) == 1 and rest['items'][0]['title'].startswith('同行')
    assert rest['next_offset'] is None
    args = dict(reference=item['reference'], offset=item['read_offset'])
    read = case.ask('read', **args)['items'][0]
    assert read['text'] == body[args['offset']:] and read['sha256'] == item['sha256']
    assert not case.ask('discover', as_of='2000-01-01', **params)['items']
    with pytest.raises(ValueError, match='version_changed'):
        case.ask('read', as_of='2000-01-01', **args)
    case.library.set_access('alice', case.project, 'document', doc, True)
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(case.store, case.thread_id)
    with pytest.raises(ValueError):
        case.ask('read', **args)


def test_discover_native_respects_version_time_and_does_not_promote_questions(case):
    api = case.sdk.threads
    api.meta['research_as_of'] = '2025-03-01T11:17:00.000Z'
    def row(stamp, **fields):
        return dict(thread_id=uid(), metadata=dict(owner_id='alice', surface='research_workbench'),
                    extracted=fields, updated_at=stamp)
    api.rows = [
        row('2025-03-02T03:00:00+08:00', body='回购使每股收益上升。', version=2,
            as_of='2025-03-02T01:00:00+08:00'),
        row('2025-03-02T00:00:00Z', body='回购晚稿'),
        row('2025-03-01', body='回购晚期资料', as_of='2025-03-02'),
        row('2025-03-01', question='回购'),
        row('2025-03-01', dialogue=[dict(role='user', content='回购')]),
    ]
    hit, = case.ask('discover', query='回购对每股盈利有什么影响？', as_of='2030-12-31')['items']
    assert hit['kind'] == 'native_report' and hit['version'] == 2
    assert case.ask('read', reference=hit['reference'])['items'][0]['text'] == '回购使每股收益上升。'
    with pytest.raises(ValueError):
        case.ask('read', reference=hit['reference'], as_of='2025-02-28')
    api.rows[0]['extracted']['body'] = '另一版本'
    with pytest.raises(ValueError):
        case.ask('read', reference=hit['reference'])


def test_personal_question_diversity_is_shared_with_directory_and_exact_read(case):
    from sec_agent.research_foundation import research_questions as questions
    rows = case.sdk.threads.rows
    for i, (question,title) in enumerate([('回购', '标题甲'), ('回购', '标题乙'), ('另一问题','标题甲')]):
        rows.append(dict(thread_id=uid(),metadata=dict(owner_id='alice',surface='research_workbench',
                         title=title,research_as_of='2025-03-01T01:00:00Z'),
                         updated_at=f'2025-03-0{4-i}T11:00:00Z',
                         extracted=dict(question=question,body=f'回购的影响 {i}',version=i+1)))
    def ident(r):
        return questions.personal('alice',{},r['thread_id'],r['metadata'],r['extracted']['question'],
                                  r['metadata']['research_as_of'])
    def lookup(**kw):
        return case.ask('discover',query='回购',**kw)
    result = lookup(limit=2)
    assert len({i['question_group_id'] for i in result['items']}) == 2
    assert [i['version'] for i in result['items']] == [1,3]
    tail, = lookup(offset=result['next_offset'])['items']
    assert tail['version']==2
    ref = tail['reference']
    questions.assign(case.store.root,'alice',ident(rows[1]),'pin')
    top = lookup()['items'][0]
    assert top['reference']==ref and top['is_reference']
    questions.assign(case.store.root,'alice',ident(rows[2]),'link',ident(rows[0]))
    merged = lookup()['items']
    assert len({i['question_group_id'] for i in merged})==1
    assert len({i['question_edition_id'] for i in merged[:2]})==2
    assert case.ask('read',reference=ref)['items'][0]['text']=='回购的影响 1'
    assert all(not i['is_reference'] for i in lookup(as_of='2025-03-02')['items'])
    rows[1]['metadata']['owner_id']='bob'
    assert all(not i['is_reference'] for i in lookup()['items'])
    with pytest.raises(ValueError):
        case.ask('read',reference=ref)


def test_issuer_in_title_does_not_outweigh_the_requested_metric_in_another_language(case):
    follow = case.add('售后成本追踪', '示例制造的存货和经营现金流与维修准备金有关。')
    orders = case.add('Acme 订单跟踪', '订单增长，销售团队扩张。')
    case.add('同业盘点', 'Acme 只是可比公司，同行订单和经营现金流受渠道压货影响。')
    aliases = ['Acme', '示例制造']
    for query in ('Acme inventory and operating cash flow', 'Acme inventory', '示例制造的存货如何？'):
        hit = case.ask('discover', query=query, aliases=aliases)['items'][0]
        assert hit['document_id'] == follow
        assert case.ask('read', reference=hit['reference'], offset=hit['read_offset'])['items'][0]['text'].endswith('准备金有关。')
    # When the user actually asks about orders, the title remains useful.
    assert case.ask('discover', query='示例制造的订单表现如何？', aliases=aliases)['items'][0]['document_id'] == orders


def test_discovery_keeps_unmapped_subjects_distinct_from_common_metrics(case):
    case.add('软件行业', 'FY2025 营收增长，毛利率下降。Revenue growth and gross margin.')
    for query in ('椰子种植户的毛利率和营收最近怎么变了？',
                  'How did OtherCo revenue growth change in FY2025?'):
        assert not case.ask('discover', query=query)['items']
    # A sector-wide or metric-only question needs no issuer. English and Chinese
    # accounting terms still match, including when the subject is only in the body.
    assert case.ask('discover', query='近两年营收、毛利率为何下降？')['items']
    assert case.ask('discover', query='How did gross margin change?')['items']
    assert case.ask('discover', query='Which unusual factors drove revenue growth?')['items']
    doc = case.add('品类研究', '椰子种植户与 OtherCo 的收入。Revenue and gross margin.')
    for query in ('椰子种植户的毛利率和营收最近怎么变了？',
                  'How did OtherCo revenue growth change in FY2025?'):
        hit, = case.ask('discover', query=query)['items']
        assert hit['document_id'] == doc


def test_discovery_input_and_distinct_titles(case):
    for bad in (dict(query=' '), dict(query='回购', reference='x'), dict(query='回购', aliases=['name'] * 33),
                dict(query='回购', as_of='not-a-date'), dict(query='回购', project_id=uid())):
        with pytest.raises(ValidationError):
            HistoryRequest(operation='discover', **bad)
    case.add('【历史交付】回购 · 20250501 · 123abcd', '回购')
    case.add('【历史稿】回购 · 20250502 · 456bcde', '回购')
    case.add('不同观点', '回购')
    hits = case.ask('discover', query='回购')['items']
    assert [h['title'].split(' ·')[0] for h in hits] == ['【历史交付】回购', '不同观点.md', '【历史稿】回购']


def test_reader_rechecks_real_personal_project_and_document_on_every_open(case):
    from fastapi import HTTPException
    from apps.workbench.backend.application.reader_evidence import authorize
    doc = case.add('original', 'private')
    hit, = case.ask()['items']
    ref = hit['reference']
    case.ask('read', reference=ref)
    service = SimpleNamespace(attachment_store=case.store, sdk=case.sdk)
    thread = dict(thread_id=case.thread_id, metadata=case.sdk.threads.meta)

    def check(reference=ref):
        asyncio.run(authorize(service, thread, [reference]))

    check()
    with pytest.raises(HTTPException):
        check(ref[:-1] + ('0' if ref[-1] != '0' else '1'))
    thread['metadata']['owner_id'] = 'bob'
    with pytest.raises(HTTPException):
        check()
    thread['metadata']['owner_id'] = 'alice'
    case.library.set_access('alice', case.project, 'document', doc, True)
    with pytest.raises(HTTPException) as exc:
        check()
    assert exc.value.status_code == 403


def test_revocation_blocks_dispatch_and_export_and_transitive_reads(case):
    doc = case.add('original', 'private')
    hit, = case.ask()['items']
    case.ask('read', reference=hit['reference'])
    deps = task_source_dependencies(case.store, case.thread_id)
    assert [d['document_id'] for d in deps] == [doc]
    case.add('derived', 'derived', dependencies=deps)
    case.library.set_access('alice', case.project, 'document', doc, True)
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(case.store, case.thread_id)
    with pytest.raises(ProjectAssetUnavailable):
        task_source_dependencies(case.store, case.thread_id)
    with pytest.raises(ValueError):
        case.ask('read', reference=hit['reference'])
    # A fresh session sees neither the revoked original nor a report based on it.
    new_id = uid()
    assert not asyncio.run(query_history(dict(operation='search'), sdk=SimpleNamespace(threads=Threads(new_id)),
        owner_id='alice', thread_id=new_id, attachments_root=case.store.root))['items']
    case.library.set_access('alice', case.project, 'document', doc, False)
    require_task_assets(case.store, case.thread_id)


def test_native_latest_report_and_public_dialogue_only(case):
    api = case.sdk.threads
    api.meta = dict(surface='research_workbench', owner_id='alice')
    def row(owner, **fields):
        return dict(thread_id=uid(), metadata=dict(owner_id=owner, surface='research_workbench'),
                    extracted=fields, updated_at='2025-05-01')
    api.rows = [row('bob', body='foreign') for _ in range(50)]
    report = row('alice', body='current', version=2, dialogue=[
        dict(role='assistant', content='public answer', reasoning='private'),
        dict(role='system', content='internal'), dict(role='tool', content='internal')])
    api.rows.extend([row('organization:alice', body='org'), row(None, body='orphan'),
                     dict(row('alice', body='self'), thread_id=case.thread_id),
                     report, row('alice', question='unanswered')])
    items = {r['kind']: r for r in case.ask()['items']}
    assert set(items) == {'native_report', 'native_question', 'native_dialogue'}
    dialogue = case.ask('read', reference=items['native_dialogue']['reference'])['items'][0]
    assert dialogue['text'] == 'assistant\npublic answer'
    ref = items['native_report']['reference']
    assert case.ask('read', reference=ref)['items'][0]['text'] == 'current'
    report['extracted']['version'] += 1
    with pytest.raises(ValueError, match='version_changed'):
        case.ask('read', reference=ref)
    report['extracted']['version'] -= 1
    report['metadata']['owner_id'] = 'bob'
    with pytest.raises(ValueError, match='version_changed'):
        case.ask('read', reference=ref)


def test_caller_rechecked_and_request_cannot_choose_an_account(case):
    case.add('mine', 'text')
    ref = case.ask()['items'][0]['reference']
    for owner in ('bob', None, '', 'organization:alice'):
        case.sdk.threads.meta['owner_id'] = owner
        with pytest.raises(ValueError, match='access_denied'):
            case.ask('read', reference=ref)
    for fields in (dict(owner_id='bob'), dict(thread_id=uid()), dict(max_chars=8001),
                   dict(reference='../x'), dict(offset=-1), dict(limit=21)):
        with pytest.raises(ValidationError):
            HistoryRequest(operation='read', **fields)


def test_tool_contract_and_missing_library_are_explicit(case):
    from sec_agent.agent_runtime.conversation_tools import conversation_tools, history_tool
    case.add('report', 'published')
    tool = history_tool(sdk=case.sdk, owner_id='alice', thread_id=case.thread_id, attachments_root=case.store.root).tool
    assert set(tool.args) == {'request'}
    msg = asyncio.run(tool.ainvoke(dict(type='tool_call', id='test', name=tool.name,
                                      args={'request': {'operation': 'search'}})))
    assert json.loads(msg.content) == msg.artifact and len(msg.artifact['items']) == 1
    lib = next(g.tool for g in conversation_tools(thread_id=case.thread_id, attachment_store=case.store)
               if g.tool.name == 'read_company_library')
    msg = lib.invoke(dict(type='tool_call', id='missing', name=lib.name,
                          args=dict(request=dict(operation='catalog'), as_of='2025-01-01')))
    assert msg.status == 'error' and '未接入' in msg.content


@pytest.mark.parametrize('memory', [True, False])
def test_bookmarks_recheck_ownership_and_propagate_revocation(case, memory, monkeypatch):
    from sec_agent.agent_runtime import conversation_knowledge as knowledge
    from sec_agent.agent_runtime.research_memory import research_memory_tools

    doc = case.add('source', 'source material')
    case.ask()
    source = case.thread_id
    caller = uid()
    source_meta = dict(case.sdk.threads.meta)
    if memory:
        source_meta.update(surface='research_workbench', graph='research_session')
    ref = dict(source_thread=source, checkpoint_id='fixed', title='my source', report_version=1,
               authority='historical', scope='task', source_id='item', admission='approved')
    row = dict(key='one', value=ref)
    checkpoint = {'checkpoint_id': 'fixed'}

    async def search(**kw):
        tid, = kw['ids']
        return [dict(thread_id=tid, metadata=source_meta if tid == source else
                     dict(surface='research_workbench', owner_id='alice'))]

    async def get_state(tid, **kw):
        assert tid == source and kw['checkpoint']['checkpoint_id'] == 'fixed'
        return dict(checkpoint=checkpoint, values=dict(report=dict(narrative_markdown='original')))

    async def search_items(namespace, **kw):
        assert namespace[-1] == 'alice'
        return dict(items=[row])

    async def get_item(namespace, key):
        assert namespace[-1] == 'alice' and key == 'one'
        return row

    sdk = SimpleNamespace(threads=SimpleNamespace(search=search, get_state=get_state),
                          store=SimpleNamespace(search_items=search_items, get_item=get_item))
    params = dict(thread_id=caller, attachments_root=case.store.root)
    monkeypatch.setattr(knowledge, 'observed_sources', lambda _: {'item': {'passage': 'original'}})
    grants = (research_memory_tools(sdk, 'alice', **params) if memory else
              knowledge.knowledge_tools(sdk=sdk, owner_id='alice', **params))
    listing, reader = [g.tool for g in grants if g.effect == 'read']

    def read():
        args = {('memory_id' if memory else 'knowledge_id'): 'one'}
        return asyncio.run(reader.ainvoke(dict(type='tool_call', id='read', name=reader.name, args=args)))

    assert len(asyncio.run(listing.ainvoke({}))['items']) == 1
    assert 'original' in read().content
    checkpoint['checkpoint_id'] = 'wrong'
    assert read().status == 'error'
    checkpoint['checkpoint_id'] = 'fixed'
    source_meta['owner_id'] = 'bob'
    assert not asyncio.run(listing.ainvoke({}))['items']
    assert read().status == 'error'
    source_meta['owner_id'] = 'alice'
    case.library.set_access('alice', case.project, 'document', doc, True)
    assert read().status == 'error'
    with pytest.raises(ProjectAssetUnavailable):
        require_task_assets(case.store, caller)


def test_chat_reads_published_original_without_an_upload_and_honors_cutoff(tmp_path):
    from sec_agent.agent_runtime.conversation_tools import conversation_tools
    from sec_agent.research_foundation.research_library import publish_library

    path = tmp_path / 'published.sqlite'
    body = 'Example annual disclosure'
    digest = sha256(body.encode()).hexdigest()
    publish_library(path, [], public_sources_confirmed=True, public_nodes=[dict(
        parent_document_id='SRC::example', node_id='example', content=body, content_sha256=digest,
        title='Annual disclosure', stable_url='https://example.org/report', publication_date='2025-04-23')])
    tool = next(g.tool for g in conversation_tools(thread_id=uid(), research_library=path)
                if g.tool.name == 'read_company_library')

    def read(cutoff, space):
        args = dict(request=dict(operation='read', document_id='SRC::example', source_space=space), as_of=cutoff)
        return tool.invoke(dict(type='tool_call', id='read', name=tool.name, args=args))

    assert not read('2025-04-22', 'library').artifact['items']
    for space in ('library', 'local'):
        receipt = read('2025-04-23', space)
        assert receipt.status == 'success'
        item, = receipt.artifact['items']
        assert item['passage'] == body and item['content_sha256'] == digest
        assert item['source_url'] == 'https://example.org/report'
        assert item['readback']['source_space'] == 'library'
    # The public adapter rejects other spaces before it can open any source.
    with pytest.raises(ValidationError, match='source_space'):
        read('2025-04-23', 'organization')
    path.with_suffix('.sqlite.manifest.json').write_text('{}', encoding='utf-8')
    assert read('2025-04-23', 'library').status == 'error'


def test_compact_directories_preserve_rows_identity_coverage_and_full_receipts():
    from copy import deepcopy
    from sec_agent.agent_runtime.conversation_tools import compact_library_result

    meta = dict(accession='fixed', form='10-K', period_end='2025-06-30',
                routing_metadata_v1={'internal': 'long ' * 1000}, document_coverage={'complete_document': False})
    row = dict(id='one', document_id='one', url='https://example.org/report', eligible=False,
               published_at='2025-08-01', vintage='dated_original', metadata=json.dumps(meta))
    entity = dict(entity_id='issuer', entity_navigation={'sources': {'operation': 'company'}})
    receipt = dict(operation='catalog', items=[entity, row], next_offset=2, total_matches=30,
                   source_snapshot_sha256='snapshot', execution_receipt={'receipt_id': 'fixed'})
    original = deepcopy(receipt)
    compact = compact_library_result(receipt)
    assert receipt == original and compact_library_result(compact) == compact
    assert len(json.dumps(compact)) < len(json.dumps(receipt)) / 2
    assert compact['items'][0] == entity and compact['next_offset'] == 2
    projected = compact['items'][1]
    for field in ('document_id', 'url', 'eligible', 'published_at', 'vintage'):
        assert projected[field] == row[field]
    assert projected['metadata']['accession'] == 'fixed'
    assert not projected['document_coverage']['complete_document']
    assert compact['execution_receipt'] == receipt['execution_receipt']
    company = dict(operation='company', items=[dict(company_section='sources', sources=[dict(row, metadata=meta)],
                                                    section_navigation=[entity], card={'cik': '123', 'products': []})])
    menu = compact_library_result(company)['items'][0]
    assert menu['sources'][0]['document_id'] == 'one'
    assert menu['card']['cik'] == '123' and menu['section_navigation'] == [entity]
    for operation in ('search', 'read', 'data'):
        evidence = dict(receipt, operation=operation)
        assert compact_library_result(evidence) is evidence
