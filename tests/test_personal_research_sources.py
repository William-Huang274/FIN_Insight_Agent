"""Personal source access at the graph/transport boundary. No model or external database."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError
from langgraph.graph import StateGraph, START, END

from sec_agent.agent_runtime import personal_data_composition as personal
from sec_agent.agent_runtime import research_budget as budgets
from sec_agent.agent_runtime import research_session_runtime as runtime
from sec_agent.agent_runtime.execution_options import ExecutionOptions
from sec_agent.agent_runtime.lead_research_graph import lead_tool_models
from sec_agent.agent_runtime.research_orientation import observation_scope, orientation_system_prompt
from sec_agent.agent_runtime.specialist_composition import open_specialist_receipted_composition
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest as Request, SourceDocumentResult

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("kind,source_surface", [
    ("bookmarks", "finsight_general_conversation"), ("memory", "research_workbench")
])
def test_research_reads_only_authorized_saved_versions(tmp_path, monkeypatch, kind, source_surface):
    from sec_agent.agent_runtime import conversation_knowledge

    caller, original = str(uuid4()), str(uuid4())
    owner = "same-owner"
    meta = {caller: dict(owner_id=owner, surface="research_workbench"),
            original: dict(owner_id=owner, surface=source_surface, graph="conversation_session")}
    ref = dict(title="prior", source_thread=original, checkpoint_id="v1", source_id="a", admission="approved",
               report_version=1, authority="reviewed", scope="prior research")
    checkpoint = dict(checkpoint={"checkpoint_id": "v1"},
                      values={"report": {"narrative_markdown": "prior body"}})
    async def headers(*, ids, **kwargs):
        return [dict(thread_id=ids[0], metadata=meta[ids[0]])]
    async def state(thread, **kwargs):
        assert thread == original and kwargs["checkpoint"]["checkpoint_id"] == "v1"
        return checkpoint
    async def search(namespace, **kwargs):
        assert namespace[-1] == owner
        return dict(items=[dict(key="pointer", value=ref)])
    async def get(namespace, key):
        assert namespace[-1] == owner and key == "pointer"
        return dict(value=ref)
    sdk = SimpleNamespace(threads=SimpleNamespace(search=headers, get_state=state),
                          store=SimpleNamespace(search_items=search, get_item=get))
    monkeypatch.setattr(conversation_knowledge, "observed_sources", lambda _: {"a": {"text": "prior body"}})
    def nav(**kwargs):
        return asyncio.run(personal.history_navigation(Request(**kwargs), owner_id=owner,
                            thread_id=caller, root=tmp_path, native=sdk))
    def listing():
        return nav(source_space="history", operation="catalog", history_kind=kind)
    selector = listing().items[0]["readback"]
    row = nav(**selector).items[0]
    assert "prior body" in row["history"]["text"] and row["historical_context_only"]
    assert not row["writer_citable"] and not row["numeric_fact_authority"]
    checkpoint["checkpoint"]["checkpoint_id"] = "later"
    with pytest.raises(ValueError, match="personal_history_unavailable_or_access_changed"):
        nav(**selector)
    meta[original]["owner_id"] = "other-owner"
    assert not listing().items
    with pytest.raises(ValueError, match="personal_history_unavailable_or_access_changed"):
        nav(**selector)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from sec_agent.research_foundation import research_library
    path = tmp_path / 'library.sqlite'
    path.touch()
    env = dict(FINSIGHT_TASK_THREAD_ID=str(uuid4()), FINSIGHT_TASK_RUN_ID=str(uuid4()),
               FINSIGHT_TASK_ATTACHMENTS_ROOT=str(tmp_path / 'attachments'),
               FINSIGHT_TASK_AUDIT_ROOT=str(tmp_path), FINSIGHT_RESEARCH_LIBRARY_PATH=str(path),
               FINSIGHT_RESEARCH_AS_OF='2025-05-01T00:00:00Z')
    class Library:
        manifest = {'sha256': 'a' * 64}
        def navigate(self, req, day):
            assert day == '2025-05-01'
            return SourceDocumentResult(operation=req.operation, items=({'result_state': 'retrieval_candidate',
                'period': 'FY24', 'unit': 'USD'},), next_offset=None, total_matches=1, notice='fixture',
                source_snapshot_sha256=self.manifest['sha256'])
        def catalog(self, day):
            return []
    db = Library()
    monkeypatch.setattr(personal, 'open_library', lambda path: db)
    monkeypatch.setattr(research_library, 'open_library', lambda path: db)
    monkeypatch.setattr(research_library, 'ResearchLibrary', lambda *a, **k: db)
    return env, db


def test_history_navigation_is_explicit():
    old = Request(operation='catalog').model_dump()
    assert 'history_kind' not in old and 'memory_region' not in old
    for kw in (dict(source_space='organization', history_kind='memory', operation='catalog'),
               dict(source_space='history', operation='read', document_id='x', query='extra'),
               dict(source_space='history', operation='search', query='x', history_kind='bookmarks'),
               dict(source_space='history', operation='data', entity_id='test'),
               dict(source_space='library', operation='read', document_id='x' * 201)):
        with pytest.raises(ValidationError):
            Request(**kw)
    assert Request(source_space='history', operation='read', document_id='x' * 300)
    for space, enabled in [('library', False), ('organization', False), ('library', True)]:
        action = lead_tool_models(orientation_only=True, source_read_enabled=True,
            orientation_source_space=space, include_history=enabled)['RequestSourceAction']
        selection = action.model_fields['selection'].annotation
        if enabled:
            assert selection(source_space='history', operation='catalog')
            assert 'history' in orientation_system_prompt(space, include_history=True)
        else:
            with pytest.raises(ValidationError):
                selection(source_space='history', operation='catalog')


def test_real_reader_loop_and_version(setup, monkeypatch):
    from sec_agent.agent_runtime import personal_history
    env, library = setup
    _, case = runtime.load_research_runtime_profile(ROOT)
    async def run():
        loop = asyncio.get_running_loop()
        sdk = object()
        async def history(request, **kw):
            assert asyncio.get_running_loop() is loop
            assert kw['sdk'] is sdk and kw['owner_id'] == 'test-owner'
            assert kw['thread_id'] == env['FINSIGHT_TASK_THREAD_ID']
            return {'items': [{'reference': 'p.42', 'text': 'Old view'}], 'next_offset': 99}
        monkeypatch.setattr(personal_history, 'query_history', history)
        factory = personal.PersonalDataFactory(environment=env, owner_id='test-owner', profile=case, native=sdk)
        def exercise():
            with open_specialist_receipted_composition(run_id='test', run_invocation_id='test-run',
                    branch_id=case['branch_topics'][0]['branch_id'], turn_source='saved_response_replay',
                    model_turn=lambda _: pytest.fail('unexpected model'), environment=env,
                    source_read_enabled=True, research_question='Check the dated original.',
                    data_composition_factory=factory) as data:
                caps = data.graph_input.l0_context.capability_summaries
                assert any(c.get('source_spaces') == ['library', 'uploads', 'history'] and c['history_usage'] for c in caps)
                assert not any(c.get('capability_ref') == 'capability:research:financial-fact-query' for c in caps)
                original = data.source_reader(Request(source_space='library', operation='catalog'))
                assert original['items'][0]['unit'] == 'USD'
                result = data.source_reader(Request(source_space='history', operation='read', document_id='p.42'))
                assert result['items'][0]['history']['text'] == 'Old view'
                assert result['items'][0]['writer_citable'] is False
                assert result['items'][-1]['navigation']['next_offset'] == 99
                assert not observation_scope(dict(selection={'operation': 'read'}, result=result))['eligible_finding_reference']
            library.manifest['sha256'] = 'b' * 64
            with pytest.raises(ValueError, match='version_changed'):
                factory.check()
        await asyncio.to_thread(exercise)
    asyncio.run(run())


class BeforeSend(Exception):
    pass


def test_sponsored_gpt_normal_research_reaches_exact_reserved_wire(setup, monkeypatch):
    from sec_agent.agent_runtime import model_choices as mc, openai_research
    from sec_agent.adapters import model_controls
    env, _ = setup
    profile, case = runtime.load_research_runtime_profile(ROOT)
    model = 'gpt-6.2-sol'
    thread = env['FINSIGHT_TASK_THREAD_ID']
    scope = dict(owner_id='test-owner', thread_id=thread, model=model, reasoning_effort='xhigh',
                 as_of=env['FINSIGHT_RESEARCH_AS_OF'][:10])
    seen = []
    monkeypatch.setattr(model_controls, 'snapshot', lambda *a: model_controls.Snapshot('USD',10000000,0,{},[]))

    class Store:
        def lookup(self,*args):
            return None
        def reserve(self,*args,**kwargs):
            seen.append(('reserve',args[-1]))
            return dict(status='dispatched',call_id=str(uuid4()))
        def unknown(self,*args):
            seen.append(('unknown',None))

    def capture(self,path,payload):
        seen.append((path,payload))
        if path.endswith('input_tokens'):
            return dict(input_tokens=8000)
        raise BeforeSend()

    monkeypatch.setattr(openai_research.ResearchResponses,'_post',capture)
    row=dict(roles={r:dict(delivery=False) for r in profile['nodes']},organization_id='org',
             payer_id='p',budget_id='b')
    budget=budgets.ResearchBudget(Store(),owner='p',budget='usd',serial=True,
        prices={model:budgets.TokenPrices(**mc.price(model))},roles=mc.openai_offer(row,model)['roles'])
    budget.sponsorship=scope
    budget.authorize=lambda:None
    phases=runtime.create_research_phase_runnables(root=ROOT,settings={'audit_root':env['FINSIGHT_TASK_AUDIT_ROOT']},
        profile=profile,case=case,run_id=env['FINSIGHT_TASK_RUN_ID'],thread_id=thread,
        api_key=SecretStr('offline'),feedback_owner='test-owner',personal_api_key=True,environment=env,
        public_sink=lambda _:None,private_sink=lambda _:None,execution=ExecutionOptions(mode='normal',model=model),
        budget_scope=budget)
    graph=StateGraph(dict)
    graph.add_node('research',phases['research'])
    graph.add_edge(START,'research')
    graph.add_edge('research',END)
    expected = ['/responses/input_tokens','reserve','/responses','unknown']
    try:
        outcome = asyncio.run(graph.compile().ainvoke({'question':'Compare disclosures.','research_stage':'full'},
            {'configurable':{'thread_id':thread}}))
    except Exception:
        if [x[0] for x in seen]!=expected:
            raise
    else:
        # Some runtimes expose a stopped native task instead of raising at the graph boundary.
        assert [x[0] for x in seen]==expected, str(outcome)[-1400:]
    wire=seen[2][1]
    assert wire['model']==model and wire['reasoning']['effort']=='xhigh'
    assert wire['tools']==seen[0][1]['tools']
    assert 'RequestSourceAction' in [t['name'] for t in wire['tools']]
    assert seen[1][1]['price']['currency']=='USD'


@pytest.mark.parametrize('mode,stage', [('normal','full'), ('auto','full'), ('auto','orientation')])
def test_first_model_input_without_archived_case(setup, mode, stage):
    env, _ = setup
    profile, case = runtime.load_research_runtime_profile(ROOT)
    received = []
    class Stop:
        def guard(self, role, profile):
            price = budgets.TokenPrices('fixture', profile.model, 'CNY', 1, 1, 1)
            guard = budgets.ModelDispatchGuard(self, owner='owner', budget='test', prices=price,
                reservation_micros=1, reservation_basis='offline')
            prepare = guard.prepare
            def capture(request, **kwargs):
                received.append((request, kwargs))
                return prepare(request, **kwargs)
            guard.prepare = capture
            return guard

        def reserve(self, *args, **kwargs):
            raise BeforeSend()
    phases = runtime.create_research_phase_runnables(root=ROOT, settings={'audit_root': env['FINSIGHT_TASK_AUDIT_ROOT']},
        profile=profile, case=case, run_id=env['FINSIGHT_TASK_RUN_ID'], thread_id=env['FINSIGHT_TASK_THREAD_ID'],
        api_key=SecretStr('unused'), feedback_owner='test-owner', personal_api_key=True, environment=env,
        public_sink=lambda _: None, private_sink=lambda _: None, execution=ExecutionOptions(mode=mode,model='deepseek-flash'),
        budget_scope=Stop())
    graph = StateGraph(dict)
    graph.add_node('research', phases['research'])
    graph.add_edge(START,'research')
    graph.add_edge('research',END)
    # FastMCP task groups and the specialist wrap transport failures differently.
    with pytest.raises(Exception) as stopped:
        asyncio.run(graph.compile().ainvoke({'question':'Check a prior report against the original.', 'research_stage':stage},
            {'configurable': {'thread_id':env['FINSIGHT_TASK_THREAD_ID']}}))
    error = stopped.value
    while not isinstance(error, BeforeSend):
        if isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        elif error.__cause__ or error.__context__:
            error = error.__cause__ or error.__context__
        else:
            raise error
    request, _ = received[0]
    assert 'history' in str(request.messages) and 'library' in str(request.messages)
    assert 'RequestSourceAction' in str(request.tools)
    assert ('prior_work' in str(request.tools)) == (mode == 'normal' and stage == 'full')


@pytest.mark.parametrize('excluded', [False, True])
def test_original_question_uses_separate_native_receipt_or_no_history(setup, monkeypatch, excluded):
    from functools import partial
    env, _ = setup
    _, case = runtime.load_research_runtime_profile(ROOT)
    question = 'How did the business change?'
    seen = []

    async def previous(request, **kwargs):
        seen.append(request)
        return SourceDocumentResult(operation='search', items=(dict(result_state='retrieval_candidate',
            source_space='history', history_access='body_window', writer_citable=False, numeric_fact_authority=False,
            history={'text': 'Testable earlier interpretation'}),), next_offset=None, total_matches=1,
            notice='Earlier views only', source_snapshot_sha256='b'*64)

    monkeypatch.setattr(personal, 'history_navigation', previous)
    factory = personal.PersonalDataFactory(environment=env, owner_id='test-owner', profile=case,
                                           exclude_history=excluded)
    with open_specialist_receipted_composition(run_id='test', run_invocation_id='test-run',
            branch_id=case['branch_topics'][0]['branch_id'], turn_source='saved_response_replay',
            model_turn=lambda _: pytest.fail('no model'), environment=env, source_read_enabled=True,
            research_question=question, data_composition_factory=partial(factory, discovery_question=question)) as data:
        selection = Request(source_space='library', operation='search', query='keywords', prior_work='compare')
        first = data.source_reader(selection)
        second = data.source_reader(selection)
        assert first['items'][0]['unit'] == 'USD'
        assert 'Testable earlier' not in str(second)
        if excluded:
            assert not seen and 'Testable earlier' not in str(first)
            assert not any('history' in c.get('source_spaces', []) for c in data.graph_input.l0_context.capability_summaries)
            denied = data.source_reader(Request(source_space='history', operation='search', query='x'))
            assert not seen and 'Testable earlier' not in str(denied)
            return
        assert len(seen) == 1 and seen[0].query == question and str(seen[0].date_end) == '2025-05-01'
        earlier = next(x for x in first['items'] if x.get('source_space')=='history')
        assert earlier['question_history_lookup'] and earlier['writer_citable'] is False
        assert earlier['mcp_receipt_chain'][-1]['call_id'] != first['items'][0]['mcp_receipt_chain'][-1]['call_id']


def test_owner_pool_and_service_funding(monkeypatch, tmp_path):
    t, org = str(uuid4()), str(uuid4())
    owner = 'service:' + str(uuid4())
    meta = dict(owner_id=owner, surface='research_workbench')
    env = dict(FIN_MODEL_BUDGET_POSTGRES_URI='unused', FINSIGHT_ORGANIZATION_MODEL_KEYS=str(tmp_path))
    price = dict(model='deepseek-flash', currency='CNY', version='fixture', input_hit=1, input_miss=1, output=1)
    pool = dict(owner_id=owner, budget_id='shared', prices=[price], roles={})
    settings = dict(model_budget_bindings={}, personal_model_budget_bindings={owner: {'research':pool}})
    monkeypatch.setattr(budgets, 'ModelDispatchStore', lambda _: SimpleNamespace(
        require_runtime_role=lambda: None, snapshot=lambda *args: {'currency':'CNY'}))
    def lookup(m):
        return budgets.budget_from_host(settings, thread_id=t, metadata=m, environment=env)
    budget = lookup(meta)
    assert budget.budget == 'shared'
    for other in [dict(owner_id='other'), dict(organization_id=org), dict(surface='organization_research_workbench')]:
        with pytest.raises(budgets.DispatchBlocked):
            lookup({**meta, **other})
    settings['model_budget_bindings'][t] = None
    with pytest.raises(budgets.DispatchBlocked):
        lookup(meta)
    settings['service_flash_bindings'] = {t:dict(owner_id=owner, surface='research', budget_id='shared',
                                                    sponsor_organization_id=org)}
    with pytest.raises(budgets.DispatchBlocked):
        budgets.service_flash_key(settings, env, t, meta, budget, 'deepseek-flash')
    settings['model_budget_bindings'][t] = pool
    (tmp_path / org).mkdir()
    (tmp_path / org / 'deepseek.key').write_text('fixture')
    assert budgets.service_flash_key(settings, env, t, meta, budget, 'deepseek-flash').get_secret_value() == 'fixture'
    with pytest.raises(budgets.DispatchBlocked):
        budgets.service_flash_key(settings, env, t, meta, budget, 'deepseek-v4-pro')
    assert budgets.service_flash_key(settings, env, 'different-thread', meta, budget, 'deepseek-flash') is None


def test_new_session_and_frozen_execution_funding_cannot_cross(monkeypatch, tmp_path):
    from apps.workbench.backend.organization_research_commands import organization_funding
    scope = dict(organization_id=str(uuid4()), project_id=str(uuid4()), draft_id=str(uuid4()), manifest_digest='fixed')
    tid = str(uuid4())
    owner = 'organization:' + scope['organization_id']
    settings = dict(model_budget_bindings={tid:dict(owner_id=owner)}, organization_flash_bindings={tid:scope})
    balance = dict(available_micros=100, delivery_floor_micros=1)
    role = dict(reservation_micros=99)
    store = SimpleNamespace(snapshot=lambda *args:balance)
    bound = SimpleNamespace(store=store,budget='ledger',roles=dict(lead=role, specialist=role))
    monkeypatch.setattr(budgets,'budget_from_host',lambda *a,**kw:bound)
    assert organization_funding(settings,{},scope,tid)['status']=='available'
    for key in scope:
        assert organization_funding(settings,{},dict(scope,**{key:'other'}),tid)['status']=='unbound'
    assert organization_funding(settings,{},scope,str(uuid4()))['status']=='unbound'
    balance['available_micros']-=1
    assert organization_funding(settings,{},scope,tid)['status']=='insufficient'
    path=tmp_path/'settings.json'
    env={'FINSIGHT_REPORT_SESSION_SETTINGS':str(path)}
    settings['personal_model_budget_bindings']={'me':dict(research={'owner_id':'me'})}
    path.write_text(json.dumps(settings))
    assert budgets.personal_budget_status('me',env)['research']['status']=='insufficient'
    assert budgets.personal_budget_status('other',env)['research']['status']=='unbound'
    assert budgets.personal_budget_status('me',env)['conversation']['status']=='unbound'
    assert budgets.personal_budget_status('me',{})['research']['status']=='unmetered'


def test_sponsored_research_web_is_scoped_and_separate_from_history(setup, monkeypatch):
    from sec_agent.agent_runtime import conversation_web
    env, db = setup
    _, case = runtime.load_research_runtime_profile(ROOT)
    seen = []

    def reader(**options):
        assert options["thread_id"] == env["FINSIGHT_TASK_THREAD_ID"]
        assert options["research_as_of"][:10] == "2025-05-01"
        assert not options.get("paid_search")
        async def call(*, request, branch_id, run_scope):
            seen.append((request.query, run_scope.research_as_of.date().isoformat()))
            return SourceDocumentResult(operation="search", items=(), next_offset=None, total_matches=0,
                                        notice="No matching public release.", source_snapshot_sha256="b" * 64)
        return call, None, None

    monkeypatch.setattr(conversation_web, "public_reader", reader)
    factory = personal.PersonalDataFactory(environment=env, owner_id="tester", profile=case,
                                           sponsorship={"as_of": "2025-05-01"}, exclude_history=True)

    def open_task():
        return open_specialist_receipted_composition(
            run_id="test", run_invocation_id="test-run", branch_id=case["branch_topics"][0]["branch_id"],
            turn_source="provider_model", model_turn=lambda _: pytest.fail("unexpected model"), environment=env,
            source_read_enabled=True, live_web_read_enabled=True, research_question="Check the latest release.",
            data_composition_factory=factory)

    with open_task() as data:
        assert any(c.get("source_spaces") == ["library", "uploads", "web"]
                   for c in data.graph_input.l0_context.capability_summaries)
        data.source_reader(Request(source_space="web", operation="search", query="company filings"))
        assert seen == [("company filings", "2025-05-01")]
    factory.sponsorship["as_of"] = "2025-04-30"
    with pytest.raises(ValueError, match="sponsored_public_scope_mismatch"), open_task():
        pytest.fail("a different date must not open the reader")


@pytest.mark.parametrize("as_of", [None, "2024-02-15"])
def test_sponsored_chat_only_adds_free_public_reader(monkeypatch, tmp_path, as_of):
    from datetime import date, datetime, timezone
    from sec_agent.agent_runtime import conversation_web
    seen = {}
    def reader(**options):
        seen.update(options)
        return object(), None, None
    monkeypatch.setattr(conversation_web, "public_reader", reader)
    grants = conversation_web.sponsored_public_tools(
        thread_id=str(uuid4()), run_id=str(uuid4()), method_digest="a" * 64, cache_root=tmp_path,
        as_of=as_of, contact=None)
    assert [g.tool.name for g in grants] == ["discover_source_tools", "read_public_source"]
    assert all(g.effect == "read" for g in grants)
    assert date.fromisoformat(seen["research_as_of"]) == (
        date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date())
    assert seen["paid_search"] is None
