from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from sec_agent.agent_runtime.organization_work_session import _ranked_originals, organization_source_tool
from pydantic import ValidationError

from sec_agent.research_foundation.organization_source_request import (
    OrganizationSourceBatchRead, OrganizationSourceRequest,
)
from sec_agent.research_foundation.organization_execution_access import (
    OrganizationExecutionReader, OrganizationExecutionUnavailable,
)
from sec_agent.research_foundation.organization_source_navigation import OrganizationSourceNavigation
from sec_agent.research_foundation.source_bound_calculator import sources_from_receipts


def candidate(node, accession):
    filing = f'https://www.sec.gov/Archives/edgar/data/1234/{accession}/report.htm'
    locator = {'document_id': 'document-' + accession, 'node_id': node}
    return {**locator, 'original_source': {'source_url': filing, 'source_digest': 'original-' + accession},
            'organization_source': {'manifest_digest': 'frozen'},
            'result_state': 'retrieval_candidate', 'preview': 'An irrelevant opening paragraph.',
            'retrieval': {'large_diagnostics': list(range(100))},
            'readback': {'operation': 'read', **locator}}


def original(row, *, truncated=False):
    return {**row, 'result_state': 'source_bound_passage', 'writer_citable': True,
            'numeric_fact_authority': False, 'truncated': truncated, 'passage_id': 'passage-' + row['node_id'],
            'passage': 'Full original passage.', 'source_locator': {'document_id': row['document_id']}}


def response(operation, items, **extra):
    return {'operation': operation, 'source_snapshot_sha256': 'fixed', 'items': items, **extra}


def test_answer_tool_reads_highest_per_verified_original_and_keeps_ranking_and_citations():
    first = candidate('first', '000000123426000001')
    same_filing = candidate('same-filing', '000000123426000001')
    other = candidate('other-period', '000000123425000001')
    out_of_scope = candidate('out-of-scope', '000000123424000001')
    rows = [first, same_filing, out_of_scope, other]
    scope = {'status': 'verified', 'basis': 'admitted_task_question',
             'filings': [{'original_filing_key': r['original_source']['source_url']} for r in (first, other)]}
    search = response('search', rows, organization_report_scope=scope)
    checks = []

    class Navigation:
        def navigate(self, request, *, task_question=None):
            checks.append((request.operation, request.node_id, task_question))
            assert request.operation == 'search'
            return search

        def read_ranked_originals(self, requests):
            checks.append(('read_batch', tuple(r.node_id for r in requests)))
            results = [response('read', [original(next(r for r in rows if r['node_id'] == request.node_id))])
                       for request in requests]
            return [SimpleNamespace(model_dump=lambda *, mode, body=body: body) for body in results]

    tool = organization_source_tool(Navigation(), lambda: checks.append('authority'), task_question='original question',
                                    answer_task=True)
    assert set(tool.tool_call_schema.model_json_schema()['properties']) == {'request'}
    wire, artifact = tool.func(OrganizationSourceRequest(operation='search', query='revenue'),
                               type('Runtime', (), {'state': {'messages': []}})())
    model_view = json.loads(wire)
    assert artifact['items'][:4] == rows
    assert 'retrieval' not in model_view['items'][0]
    assert [r['rank'] for r in artifact['ranked_original_reads']] == [1, 4]
    assert [c for c in checks if isinstance(c, tuple)] == [
        ('search', None, 'original question'), ('read_batch', ('first', 'other-period'))]
    assert checks.count('authority') == 4
    assert set(sources_from_receipts([{'status': 'success', 'name': 'read_source_document', 'artifact': artifact}])) == {
        'passage-first', 'passage-other-period'}


@pytest.mark.parametrize('condition', ['unverified', 'pagination', 'already_read', 'truncated', 'changed'])
def test_answer_keeps_regular_navigation_when_exact_readback_is_unavailable(condition):
    selected = candidate('first', '000000123426000001')
    scope = {'status': 'verified', 'basis': 'admitted_task_question',
             'filings': [{'original_filing_key': selected['original_source']['source_url']}]}
    messages = [HumanMessage(content='question')]
    if condition == 'unverified':
        scope['status'] = 'unresolved'
    if condition == 'already_read':
        messages.append(ToolMessage(content='', tool_call_id='read', name='read_source_document',
                                    artifact={'items': [original(selected)]}))
    reads = []

    class Navigation:
        def navigate(self, request):
            reads.append(request.node_id)
            row = original(selected, truncated=condition == 'truncated')
            if condition == 'changed':
                row['original_source'] = {**row['original_source'], 'source_digest': 'different'}
            return response('read', [row])

    search = response('search', [selected], organization_report_scope=scope)
    request = OrganizationSourceRequest(operation='search', query='revenue', offset=int(condition == 'pagination'))
    assert _ranked_originals(Navigation(), lambda: None, request, search, messages) == (search, search)
    assert reads == (['first'] if condition in {'truncated', 'changed'} else [])


def ranked_sources():
    before = {'approved': True}
    items = [{'resource_id': value, 'ref': {'digest': value}, 'title': value}
                 for value in ('older-filing', 'newer-filing')]
    manifest = {'project_id': 'project', 'inputs': items}
    bindings = {item['resource_id']: item for item in items}
    authority = SimpleNamespace(execution_id='execution', manifest_digest='sha256:' + 'a' * 64)
    reader = OrganizationExecutionReader(None, authority)
    calls = []

    def grant():
        calls.append('authority')
        return before.copy(), manifest, bindings

    def read(resource_id, supplied_manifest, supplied_bindings):
        assert (supplied_manifest, supplied_bindings) == (manifest, bindings)
        calls.append(resource_id)
        return {'text': 'Exact original text from ' + resource_id, 'truncated': False}

    reader._grant = grant
    reader._read_storage = read
    nav = OrganizationSourceNavigation(reader, workbench_url='https://localhost:48868')
    requests = []
    for item in items:
        document = nav._identity(item)
        requests.append(OrganizationSourceRequest(operation='read', document_id=document,
            node_id=document.replace('ORGDOC::', 'ORGSECTION::') + ':0:leaf'))
    return nav, requests, calls, before


def test_batched_navigation_preserves_individual_passages_and_reduces_grant_reads():
    nav, requests, calls, _ = ranked_sources()
    individual = tuple(nav.navigate(request) for request in requests)
    old_checks = calls.count('authority')
    calls.clear()
    assert nav.read_ranked_originals(requests) == individual
    assert [value for value in calls if value != 'authority'] == ['older-filing', 'newer-filing']
    assert calls.count('authority') < old_checks
    assert nav.read_ranked_originals([requests[0], requests[1].model_copy(update={'node_id': 'stale'})]) == (
        individual[0], None)


@pytest.mark.parametrize('explicit', [False, True])
def test_batch_revocation_does_not_publish_the_first_already_read_passage(explicit):
    nav, requests, _, before = ranked_sources()
    original_read = nav.reader._read_storage

    def revoke_after_first(resource_id, manifest, bindings):
        value = original_read(resource_id, manifest, bindings)
        before['approved'] = False
        return value

    nav.reader._read_storage = revoke_after_first
    observations = []
    nav.observed.remember = lambda *args: observations.append(args)
    with pytest.raises(OrganizationExecutionUnavailable):
        if explicit:
            readbacks = [r.model_dump(include={'document_id', 'node_id'}) for r in requests]
            nav.navigate({'operation': 'read_batch', 'readbacks': readbacks})
        else:
            nav.read_ranked_originals(requests)
    assert observations == []


def test_public_tool_batches_returned_locators_and_keeps_independent_citations():
    nav, requests, calls, _ = ranked_sources()
    originals = [nav.navigate(request) for request in requests]
    locators = [result.items[0]['readback'] for result in originals]
    tool = organization_source_tool(nav, lambda: None)
    schema = tool.tool_call_schema.model_json_schema()['properties']['request']
    assert len(schema['anyOf']) == 2
    graph = StateGraph(MessagesState)
    graph.add_node('tools', ToolNode([tool]))
    graph.add_edge(START, 'tools').add_edge('tools', END)
    readbacks = [locators[0], {**locators[1], 'node_id': 'stale'}, locators[1]]
    calls.clear()
    invocation = AIMessage(content='', tool_calls=[{'name': tool.name, 'id': 'batch',
        'args': {'request': {'operation': 'read_batch', 'readbacks': readbacks}}}])
    message = graph.compile().invoke({'messages': [invocation]})['messages'][-1]
    assert json.loads(message.content) == message.artifact
    result = message.artifact
    assert [x['status'] for x in result['readback_statuses']] == ['read', 'unavailable', 'read']
    assert [x.get('item_index') for x in result['readback_statuses']] == [0, None, 1]
    assert [call for call in calls if call != 'authority'] == ['older-filing', 'newer-filing']
    assert result['total_matches'] == 2
    for item, individual in zip(result['items'], originals, strict=True):
        expected = individual.items[0]
        for key in ('passage', 'passage_id', 'organization_source', 'source_locator', 'raw_body_sha256'):
            assert item[key] == expected[key]
        assert nav.source(item['passage_id']) == item


def test_batch_validation_and_windows_never_claim_a_partial_passage_is_complete():
    nav, requests, _, _ = ranked_sources()
    locators = [nav.navigate(request).items[0]['readback'] for request in requests]
    for invalid in (locators[:1], locators * 2, [locators[0], {**locators[1], 'source_space': 'web'}],
                    [locators[0], {**locators[1], 'organization_filter': {'form': '10-K'}}]):
        with pytest.raises(ValidationError):
            OrganizationSourceBatchRead(operation='read_batch', readbacks=invalid)
    body = 'Text with original words. ' * 90
    nav.reader._read_storage = lambda *args: {'text': body, 'truncated': False}
    first = nav.navigate({'operation': 'read_batch', 'readbacks': [
        {**locators[0], 'max_characters': 100}, locators[1]]})
    pending = first.items[0]
    assert first.readback_statuses[0]['status'] == 'window_required'
    assert not pending['writer_citable'] and 'passage' not in pending
    second = nav.navigate({'operation': 'read_batch', 'readbacks': [pending['readback'], locators[1]]})
    assert second.readback_statuses[0]['status'] == 'partial'
    assert second.items[0]['passage'] == body[:100]
    assert second.items[0]['next_readback']['character_offset'] == 100


def test_exact_document_search_keeps_other_publications_out_and_reports_filter_conflict(monkeypatch):
    from sec_agent.research_foundation import organization_source_navigation as module

    nav, requests, calls, _ = ranked_sources()
    monkeypatch.setattr(module, 'original_source_metadata', lambda bundle: {'form': '10-K'})
    args = {'operation': 'search', 'source_space': 'organization', 'query': 'original',
            'organization_retrieval_mode': 'bm25', 'document_id': requests[0].document_id}
    short = nav.navigate(args)
    matching = nav.navigate({**args, 'organization_filter': {'form': '10-K'}})
    conflict = nav.navigate({**args, 'organization_filter': {'form': '10-Q/A'}})
    assert [x['node_id'] for x in short.items] == [x['node_id'] for x in matching.items]
    assert short.items and {x['document_id'] for x in short.items} == {requests[0].document_id}
    assert 'newer-filing' not in calls
    assert conflict.items == () and conflict.organization_filter_receipt.mismatched_sources == 1
    assert 'document_id conflicts' in conflict.notice


def test_batch_adds_only_exact_same_original_table_context():
    nav, _, _, _ = ranked_sources()
    def node(identifier, start, body, kind='text'):
        return {'node_id': identifier, 'node_kind': kind, 'parent_document_id': 'filing',
                'content': body, 'original_source': {'source_id': 'source', 'source_digest': 'fixed',
                    'source_char_start': start, 'source_char_end': start + len(body)}}
    parts = ('FY2025 | FY2024\n', 'USD millions\n', 'Revenue (1) | 47 | 41\n', '(1) Continuing operations.')
    offset = 0
    nodes = []
    for index, part in enumerate(parts):
        nodes.append(node(f'chunk-{index}', offset, part))
        offset += len(part)
    row = {**nodes[2], 'document_id': 'filing', 'source_structure': {
        'status': 'verified_original_coordinates',
        'table_dependencies': [{'required': [
            {'role': role, 'source_char_start': nodes[i]['original_source']['source_char_start'],
             'source_char_end': nodes[i]['original_source']['source_char_end'],
             'content_sha256': sha256(parts[i].encode()).hexdigest()}
            for i, role in ((0, 'header_band'), (1, 'unit_statement'), (3, 'marked_footnote'))],
            'unresolved': ['marked_footnote:2']}],
    }}
    [table] = nav._batch_table_context([row], nodes)
    assert table['status'] == 'incomplete'
    assert table['unresolved'] == ['marked_footnote:2']
    assert [x['text'] for x in table['contexts']] == [parts[i] for i in (0, 1, 3)]
    assert [x['readbacks'][0]['node_id'] for x in table['contexts']] == ['chunk-0', 'chunk-1', 'chunk-3']
    [missing] = nav._batch_table_context([row], nodes[:-1])
    assert 'context_unavailable:marked_footnote' in missing['unresolved']


def test_split_agent_tools_recover_old_selection_from_checkpoint(tmp_path):
    import asyncio
    asyncio.run(_check_split_agent_tools(tmp_path))


async def _check_split_agent_tools(tmp_path):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from mcp import Client
    from sec_agent.agent_runtime.continuous_context_surface import consumed_source_searches, continuous_surface
    from sec_agent.agent_runtime.conversation_agent import GrantedTool
    from sec_agent.agent_runtime.conversation_tools import conversation_tools
    from sec_agent.agent_runtime.harness_business_tools import HarnessBusinessTools
    from sec_agent.agent_runtime.organization_work_session import organization_source_actions

    nav, _, calls, permission = ranked_sources()
    grants = [GrantedTool(action, 'read', 'fixed originals') for action in organization_source_actions(nav, lambda: None)]
    grants.extend(g for g in conversation_tools(thread_id='checkpoint') if g.tool.name in {'browse_context', 'read_saved_result'})
    db = str(tmp_path / 'receipts.sqlite')

    async def invoke(client, name, **args):
        result = await client.call_tool(name, args)
        return json.loads(result.content[0].text)

    async with AsyncSqliteSaver.from_conn_string(db) as checkpoint:
        bridge = HarnessBusinessTools(grants=grants, checkpointer=checkpoint, thread_id='checkpoint', check=lambda: None)
        async with Client(bridge.server) as client:
            catalog = (await client.list_tools()).tools
            assert {t.name for t in catalog} == {'find_source_documents', 'search_source_content',
                'read_source_passages', 'browse_context', 'read_saved_result'}
            reader = next(t for t in catalog if t.name == 'read_source_passages')
            assert set(reader.input_schema['properties']) == {'locations'}
            catalog_receipt = (await invoke(client, 'find_source_documents'))['result']
            followup_tools = ['find_source_documents', 'search_source_content']
            assert catalog_receipt['search_coverage']['available_followup_tools'] == followup_tools
            bound = {item['title']:item['document_id'] for item in catalog_receipt['items']}
            empty = (await invoke(client, 'search_source_content', document_id=bound['older-filing'],
                                  query='nonexistent unmatched term'))['result']
            assert empty['items'] == []
            assert empty['search_coverage']['available_followup_tools'] == followup_tools
            assert empty['search_coverage']['issuer_non_disclosure_established'] is False
            old = await invoke(client, 'search_source_content', document_id=bound['older-filing'], query='original')
            assert old['result']['search_coverage']['available_followup_tools'] == ['read_source_passages', *followup_tools]
            old_location = old['result']['items'][0]['read_location']
            assert consumed_source_searches((await bridge.state())['messages'], [old['receipt_id']]) == []
            full = await invoke(client, 'read_saved_result', tool_call_id=old['receipt_id'], json_pointer='/items/0')
            full_candidate = json.loads(full['result']['content'])
            assert full_candidate['read_location'] == old_location
            assert 'organization_source' in full_candidate and 'organization_source' not in old['result']['items'][0]
            assert 'original_source' not in old['result']['items'][0]
            for i in range(14):
                later = await invoke(client, 'search_source_content', document_id=bound['newer-filing'],
                                     query=f'text {i}')
            assert old_location != later['result']['items'][0]['read_location']
            visible = continuous_surface((await bridge.state())['messages'],
                                         trigger_tokens=1, saved_result_reader=True)
            compacted = next(m for m in visible if isinstance(m, ToolMessage) and m.tool_call_id == old['receipt_id'])
            assert json.loads(compacted.content)['items'][0]['read_location'] == old_location
            assert 'preview' not in json.loads(compacted.content)['items'][0]

    async with AsyncSqliteSaver.from_conn_string(db) as checkpoint:
        bridge = HarnessBusinessTools(grants=grants, checkpointer=checkpoint, thread_id='checkpoint', check=lambda: None)
        async with Client(bridge.server) as client:
            browse = await invoke(client, 'browse_context', region='sources', query='older-filing')
            receipt = next(r for r in browse['result']['items'] if r['tool'] == 'search_source_content')
            assert receipt['key'] == old['receipt_id']
            assert receipt['files'][0]['document_id'] == bound['older-filing']
            saved = await invoke(client, 'read_saved_result', tool_call_id=receipt['key'], json_pointer='/items/0')
            location = json.loads(saved['result']['content'])['read_location']
            calls.clear()
            result = await invoke(client, 'read_source_passages', locations=[location])
            [passage] = result['result']['items']
            assert passage['document_id'] == bound['older-filing']
            assert 'older-filing' in passage['passage']
            assert [x for x in calls if x != 'authority'] == ['older-filing']
            assert nav.source(passage['passage_id'])['passage'] == passage['passage']
            state = await bridge.state()
            recent = state['messages'][-1]
            assert set(sources_from_receipts([{'status': recent.status, 'name': recent.name,
                                               'artifact': recent.artifact}])) == {passage['passage_id']}
            [retired] = consumed_source_searches(state['messages'], [old['receipt_id'], later['receipt_id']])
            archived = retired['receipt']['result']
            assert retired['receipt_id'] == old['receipt_id'] and archived['context_state'] == 'consumed_source_search'
            assert archived['items'][0]['read_location'] == old_location and 'preview' not in archived['items'][0]
            saved = await invoke(client, 'read_saved_result', tool_call_id=old['receipt_id'], json_pointer='/items/0')
            assert json.loads(saved['result']['content']) == full_candidate

            calls.clear()
            conflict = await invoke(client, 'read_source_passages', locations=[location, 'elsewhere:1'])
            assert conflict['status'] == 'error' and not conflict['execution_stop']
            assert not calls
            permission['approved'] = False
            # The real navigation permission check runs on opened originals. The
            # fixture has no remote grant service, so simulate a grant withdrawal.
            previous_grant = nav.reader._grant
            def revoked():
                if not permission['approved']:
                    raise OrganizationExecutionUnavailable('test_permission_revoked')
                return previous_grant()
            nav.reader._grant = revoked
            with pytest.raises(OrganizationExecutionUnavailable, match='test_permission_revoked'):
                await bridge.execute('read_source_passages', {'locations': [location]})


def test_sec_company_stem_reuses_verified_scope_and_preserves_report_version():
    from retrieval.sec_document_registration import register
    from sec_agent.research_foundation.organization_sec_catalog import enrich
    from sec_agent.research_foundation.organization_source_filter import OrganizationSourceFilter, select_documents

    rows = {}
    for year in ('24', '25'):
        end = '20' + year + '-06-30'
        accession = f'0000000123-{year}-000001'
        original = f'https://www.sec.gov/Archives/edgar/data/123/{accession.replace("-", "")}/annual.htm'
        published = {'registration': register(original, {'url':original, 'accession':accession,
            'form':'10-K', 'primary_document':'annual.htm', 'period_end':end}),
            'company_name': 'Example Systems Corporation', 'aliases':['EXAMP'], 'ref':{'version_id':year}}
        rows[year] = enrich({}, {'resource_id':year, 'ref':published['ref']}, {year:published}, original_url=original)
    for company in ('Example Systems Corporation','Example Systems','EXAMP'):
        constraint = OrganizationSourceFilter(company_name=company, form='10-K', period_end='2025-06-30')
        assert select_documents(rows,constraint)[0] == {'25'}
    assert select_documents(rows, OrganizationSourceFilter(company_name='Example'))[0] == set()


def test_catalog_keeps_available_files_and_distinguishes_missing_targets(monkeypatch):
    from sec_agent.agent_runtime.continuous_context_surface import continuous_surface
    from sec_agent.agent_runtime.organization_work_session import organization_source_actions
    from sec_agent.research_foundation import organization_document_catalog

    nav, _, _, _ = ranked_sources()
    _, manifest, bindings = nav.reader._grant()
    manifest['retrieval_index'] = {'release_id': 'frozen'}
    nav.hybrid = SimpleNamespace(root='catalog-fixture')
    descriptors = {name: {'ref': item['ref'], 'original_metadata': {
        'company_name': 'Example Systems', 'registrant_cik': '0000000123',
        'period_end': period, 'form': form, 'sec_accession': accession}}
        for (name, item), (period, form, accession) in zip(bindings.items(), [
            ('2024-06-30', '10-K', '0000000123-24-000001'),
            ('2025-06-30', '10-Q', '0000000123-25-000001')], strict=True)}
    monkeypatch.setattr(organization_document_catalog, 'load', lambda *_: descriptors)
    find, *_ = organization_source_actions(nav, lambda: None, public_web=True)

    overview, overview_record = find.func(company='Example Systems')
    overview = json.loads(overview)
    assert overview['company_coverage']['forms_by_period'] == [
        {'form': '10-K', 'recent_report_ends': ['2024-06-30'], 'distinct_report_ends': 1},
        {'form': '10-Q', 'recent_report_ends': ['2025-06-30'], 'distinct_report_ends': 1}]
    assert overview_record['items'][0]['organization_source']['ref']
    assert 'organization_source' not in overview['items'][0]

    from sec_agent.research_foundation.organization_source_request import OrganizationCatalogTarget
    target_args = [OrganizationCatalogTarget(report_end=period, form='10-K')
                   for period in ('2024-06-30', '2025-06-30', '2026-06-30')]
    visible, canonical = find.func(company='Example Systems', targets=target_args)
    visible = json.loads(visible)
    [available] = visible['items']
    assert available['targets'] == [1] and available['filing']['sec_accession'] == '0000000123-24-000001'
    assert 'organization_source' in canonical['items'][0]
    exact, missing_form, missing_period = visible['company_coverage']['targets']
    assert exact['status'] == 'available' and exact['next_action'] == 'search_returned_files'
    assert missing_form['status'] == 'no_verified_form_for_period'
    assert missing_form['verified_forms_at_period'] == ['10-Q']
    assert missing_period['status'] == 'no_verified_report_period'
    assert all(x['next_action'] == 'verify_target_then_check_official_source_for_this_target'
               for x in (missing_form, missing_period))

    metadata = descriptors['newer-filing']['original_metadata']
    metadata['form'] = None
    view, _ = find.func(company='Example Systems', targets=target_args)
    target = json.loads(view)['company_coverage']['targets'][1]
    assert target['unverified_candidate_records'] == 1 and target['next_action'] == 'check_catalog_metadata'
    metadata['registrant_cik'] = '0000000124'
    view, _ = find.func(company='Example Systems', targets=target_args)
    assert json.loads(view)['company_coverage']['company_status'] == 'ambiguous_company'
    legacy = nav.navigate(OrganizationSourceRequest(operation='catalog',
        organization_filter={'company_name': 'Example Systems'}))
    assert 'company_coverage' not in legacy.model_dump()

    first = ToolMessage(name='find_source_documents', tool_call_id='overview', content=json.dumps(overview))
    second = ToolMessage(name='find_source_documents', tool_call_id='targets', content=json.dumps(visible))
    following = AIMessage(content='Use returned file')
    folded = continuous_surface([first, second, following], trigger_tokens=1, saved_result_reader=True)
    first_view, second_view = (json.loads(result.content) for result in folded[:2])
    assert 'forms_by_period' not in first_view['company_coverage'] and 'forms_by_period' in json.loads(first.content)['company_coverage']
    assert second_view['company_coverage']['targets'] == visible['company_coverage']['targets']
    assert second_view['items'][0]['document_id'] == available['document_id']
