"""Java-admitted organization task -> ACP -> existing financial tools.

An explicit host binding selects this qualified execution path. It never falls
back to the old model loop. Native Agent Server still owns the public run,
checkpoint and cancel endpoint; the fixed upstream process owns conversation.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage, convert_to_messages, messages_from_dict
from langgraph.graph import StateGraph, START, END
from langgraph.config import get_stream_writer
from .checkpoint_objects import business_checkpointer

from .conversation_agent import GrantedTool, research_system_prompt
from .conversation_tools import conversation_tools, SAVED_RESULT_TOOLS
from .harness_acp_session import admitted_acp_session, completed_recovery, _persist
from .harness_business_tools import HarnessBusinessTools
from .harness_dispatch_host import HarnessDispatchHost
from .harness_provider_transport import HarnessProviderTransport, model_provider_proxy
from .harness_local_services import harness_local_services
from .harness_profile import profile_overlay
from .on_demand_research import OnDemandResearchState
from .organization_work_session import (organization_source_tool, organization_source_actions, observed_source_tool, validate_work_input,
    select_observed_sources, artifact_reader_from_sources)
from .research_graph_contracts import canonical_sha256
from .working_memory_tools import native_memory_scope, working_memory_tools


def native_messages(rows):
    return [messages_from_dict([{'type': m['type'], 'data': m}])[0]
            if isinstance(m, dict) and m.get('type') in {'human', 'ai', 'system', 'tool', 'function', 'chat'}
            else convert_to_messages([m])[0] if isinstance(m, dict) else m for m in rows]


def public_activity_writer(run_id, audit_sink):
    writer = get_stream_writer()
    index = 0
    def publish(activity):
        nonlocal index
        index += 1
        event = {**activity, 'actor': 'research_partner', 'run_id': run_id,
                 'activity_index': index, 'call_id': str(uuid4()), 'recorded_at': datetime.now(timezone.utc).isoformat()}
        audit_sink(event)
        writer(event)
    return publish


def admitted_model_matches(options, execution, selected):
    """A host may bind the product's default choice; explicit user choices remain authoritative."""
    host_default = options.get('default_model_profile')
    if host_default:
        return (getattr(execution, 'model', None) == 'default'
                and host_default == {'model':options['model'], 'reasoning':options['reasoning']})
    transition = options.get('native_model_transition')
    takeover = (transition and transition.get('from_model') == selected['model']
                and transition.get('to_model') == options['model'])
    return ((options['model'] == selected['model'] or takeover)
            and options['reasoning'] == selected['reasoning_effort'])


def review_command_text(command, messages, *, preparation_recovery=False):
    from .answer_review import PREFIX
    text = command.get('message', '')
    if command.get('action') == 'recover' and not preparation_recovery:
        historical = [m.content for m in messages if m.type == 'human']
        if historical and historical[-1].startswith(PREFIX):
            text = historical[-1]
    return text


def receipt_replay_identity(directory, tid, import_digest, clean_import, replay_id=None):
    """Host-only branch identity; repeat experiments never reuse later notes.

    No ID preserves the original deployment layout and normal recovery path.
    A branch still imports the exact pinned receipts, not edited model history.
    """
    from uuid import UUID, uuid5, NAMESPACE_URL
    session = directory / ('import-' + import_digest) if import_digest else directory
    identity = tid + ':' + str(import_digest)
    if replay_id is not None:
        if not clean_import or not import_digest:
            raise ValueError('harness_replay_id_requires_isolated_import')
        replay_id = str(UUID(replay_id))
        session = session / ('replay-' + replay_id)
        identity += ':' + replay_id
    workspace = str(uuid5(NAMESPACE_URL, identity)) if clean_import else tid
    return session, workspace, session if clean_import else directory


@asynccontextmanager
async def organization_harness_session(*, native, resources, authority, check, organization,
        phase_arguments, config, grant, expected_input, environment):
    """No browser-controlled paths, model identity, source authority or money."""
    from sec_agent.research_foundation.organization_source_navigation import OrganizationSourceNavigation
    tid, rid = phase_arguments['thread_id'], phase_arguments['run_id']
    options = phase_arguments['settings']['harness_execution_bindings'][tid]
    from .research_input_policy import method_input
    method_content = method_input(options['model'], options.get('research_depth', 'standard'),
        options.get('preloaded_research_methods', []), options.get('research_method_sections', []),
        include_text=options.get('include_method_section_text') is True)
    if options['manifest_digest'] != grant['manifest_digest']:
        raise ValueError('harness_deployment_manifest_mismatch')
    execution = phase_arguments['execution']
    selected = execution.apply_profile(phase_arguments['profile'])['nodes']['lead']['profile']
    if not admitted_model_matches(options, execution, selected):
        raise ValueError('harness_admitted_model_configuration_mismatch')
    budget = phase_arguments['budget_scope']
    if budget is None or options['model'] not in budget.prices:
        raise ValueError('harness_shared_task_budget_required')
    checkpoint = grant.get('report_action_request', {}).get('checkpoint_id')
    admitted = (await native.threads.get_state(tid, **({'checkpoint_id': checkpoint} if checkpoint else {}))).get('values') or {}
    admitted = {**admitted, 'messages': native_messages(admitted.get('messages', []))}
    binary = Path(options['binary']).resolve(strict=True)
    # Check the small pinned executable at launch, not every library object.
    from .model_execution_policy import file_sha256
    if await asyncio.to_thread(file_sha256, binary) != options['binary_sha256']:
        raise ValueError('harness_executable_release_mismatch')
    directory = Path(environment['FINSIGHT_HARNESS_STATE_ROOT']).resolve() / tid
    directory.mkdir(parents=True, exist_ok=True)
    # A host-declared legacy import starts a distinct native ACP lineage. The
    # old failed ACP attempt remains untouched; its empty handoff/error history
    # must not become the starting history for the corrected migration.
    import_digest = options.get('legacy_receipt_import', {}).get('sha256')
    if import_digest is not None and (len(import_digest) != 64 or any(c not in '0123456789abcdef' for c in import_digest)):
        raise ValueError('harness_legacy_import_digest_invalid')
    # Explicit operator replay starts before a faulty generation. Keep original
    # ledgers/notes intact, and do not seed this branch from a later outer answer.
    # This is a receipt handoff, not a fabricated native conversation fork.
    clean_import = options.get('isolated_receipt_replay', False)
    replay_origin_run = options.get('legacy_receipt_import', {}).get('source_checkpoint', {}).get('run_id') if clean_import else None
    if clean_import and not import_digest:
        raise ValueError('harness_isolated_replay_requires_pinned_checkpoint')
    session_directory, memory_workspace, business_directory = receipt_replay_identity(
        directory, tid, import_digest, clean_import, options.get('receipt_replay_id'))
    business_directory.mkdir(parents=True, exist_ok=True)
    authoring_phase = options.get('authoring_phase')
    authoring_entry = None
    if authoring_phase:
        if import_digest or clean_import or options.get('allow_agent_consultation') or options.get('allow_public_web'):
            raise ValueError('authoring_phase_requires_saved_only_isolated_configuration')
        from .authoring_phase import prepare_authoring_phase
        session_directory, memory_workspace, authoring_entry = await asyncio.to_thread(
            prepare_authoring_phase, authoring_phase, directory, tid=tid,
            question=grant['question'], as_of=organization.research_as_of)
        business_directory = session_directory
    run_directory = directory / rid
    run_directory.mkdir(exist_ok=True)
    owner = 'organization:' + grant['organization_id']
    imported = {}
    imported_navigation = {}
    if options.get('legacy_receipt_import'):
        from .harness_legacy_import import legacy_receipts, imported_web_navigation
        await asyncio.to_thread(check)
        imported = await asyncio.to_thread(legacy_receipts, options['legacy_receipt_import'], grant=grant)
        imported_navigation = await asyncio.to_thread(imported_web_navigation, imported)
    # Prepare the fixed release before the first paid turn. Otherwise the
    # first MCP search spends its request deadline loading cached proofs even
    # though no new original needs verification. The maintained lifecycle owns
    # reuse; do not introduce a second warm-up/cache implementation here.
    if organization.retrieval is not None:
        await asyncio.to_thread(organization.prepare_retrieval)
    navigation = (organization.retrieval.navigation() if organization.retrieval else
                  OrganizationSourceNavigation(organization.reader, workbench_url=organization.workbench_url))
    # Keep the existing paged receipt directory, not its old automatic
    # orientation/summary middleware. Recovery discovers saved effects here.
    grants = [g for g in conversation_tools(thread_id=tid)
              if g.tool.name in {'browse_context', 'read_context_turn', 'read_saved_result',
                                 'get_research_method', 'calculate_research_metric', 'create_report_chart'}]
    from .ongoing_research_tools import organization_tools
    grants.extend(organization_tools(organization.reader, organization.grant))
    public_web = options.get('allow_public_web', False)
    grants.extend(GrantedTool(action, 'read', '当前组织任务的固定来源') for action in
                  organization_source_actions(navigation, check, public_web=public_web,
                                              task_question=grant['question']))
    if grant.get('report_action_request', {}).get('action') == 'recover':
        # A persisted pre-split tool effect may still be awaiting reconciliation.
        grants.append(GrantedTool(organization_source_tool(navigation, check, public_web=public_web,
            task_question=grant['question']), 'read', '历史组织资料读取动作'))
    if public_web:
        from .source_toolkit import source_tools
        from .deepseek_web import DeepSeekWeb
        from sec_agent.research_foundation.external_sources import PublicURLGuard
        key = environment.get('DEEPSEEK_API_KEY')
        paid_search = DeepSeekWeb(api_key=key, budget=budget, thread_id=tid, guard=PublicURLGuard(),
            run_id=rid, recovery_authorized=grant.get('report_action_request', {}).get('action') == 'recover') if key else None
        agent_identity = environment.get('SEC_USER_AGENT')
        if not agent_identity and environment.get('FINSIGHT_SEC_CONTACT_EMAIL'):
            from financial_facts.sec_snapshot import sec_user_agent_from_environment
            agent_identity = sec_user_agent_from_environment(environment)
        identity_file = phase_arguments['settings'].get('sec_web_identity_file')
        if not agent_identity and identity_file:
            agent_identity = Path(identity_file).read_text(encoding='utf8').strip()
        from sec_agent.research_foundation.congress_api import CongressAPI
        grants.extend(source_tools(thread_id=tid, run_id=rid, paid_search=paid_search, sec_user_agent=agent_identity,
            imported_navigation=imported_navigation,
            method_digest=sha256(research_system_prompt(['read_public_source', 'get_research_method'], model=options['model']).encode('utf-8')).hexdigest(),
            cache_root=directory, research_as_of=organization.research_as_of,
            congress_api=CongressAPI(key=environment.get('CONGRESS_API_KEY', ''))))
    grants.extend(GrantedTool(t, 'working_note_write' if t.name == 'WriteWorkingNote' else 'read',
                  '当前组织任务的版本化工作笔记') for t in working_memory_tools('research_partner', owner=owner, workspace=memory_workspace))
    # The business receipt store is the single historical readback surface.
    # Exposing a second SDK handoff to the outer checkpoint would advertise an
    # empty source list when the old research lived in a nested graph.
    from .working_memory import WorkingMemory
    from .harness_artifact_tools import artifact_tools
    memory = WorkingMemory(environment['FINSIGHT_WORKING_MEMORY_PATH'], owner=owner, workspace=memory_workspace,
                           actor='research_partner', access_check=check, allow_remote_search=False)
    intent = grant.get('report_action_request', {}).get('delivery_intent', execution.delivery_intent)
    require_review = grant.get('report_action_request', {}).get('require_report_review', execution.require_report_review)
    if require_review:
        raise ValueError('harness_independent_review_not_yet_qualified')
    def artifacts(state, **kwargs):
        # Selection feedback must not cross a provider context whose teardown
        # can wrap ToolException in ExceptionGroup and hide it as an MCP 500.
        check()
        sources = select_observed_sources(state, calculation_source_lookup=workspace.calculation_source, **kwargs)
        with organization(run_invocation_id='harness:' + rid, source_read_enabled=True,
                          memory_workspace=memory_workspace) as data:
            return artifact_reader_from_sources(data, navigation, sources,
                allow_public_sources=public_web or bool(authoring_phase))
    grants.append(observed_source_tool(artifacts, check))
    from .quantitative_prose import quantitative_prose_tool, audit_changes, saved_note_wording
    # Use the same native branch and the last delivery, including a pinned fork.
    binding = {'execution_id': tid, 'manifest_digest': grant['manifest_digest'],
               'release': options['binary_sha256'], 'model': options['model']}
    last_delivery = session_directory / 'last-delivered-run.json'
    previous_run = (json.loads(last_delivery.read_text(encoding='utf8'))['run_id'] if last_delivery.exists()
                    else grant.get('report_action_request', {}).get('previous_run_id'))
    transition = options.get('native_model_transition')
    prior_turn = completed_recovery(session_directory, previous_run_id=previous_run, binding=binding,
                                   transition=transition) if previous_run else None
    prior_answer = prior_turn['text'] if prior_turn else ''
    if prior_turn and last_delivery.exists():
        delivered_version = json.loads(last_delivery.read_text(encoding='utf8')).get('answer_version')
        if delivered_version:
            prior_answer = next((m.content for m in reversed(admitted['messages']) if isinstance(m, AIMessage)
                and isinstance(m.content, str) and canonical_sha256(m.content) == delivered_version), '')
    prior_review = next((m.additional_kwargs.get('answer_review') for m in reversed(admitted['messages'])
                         if isinstance(m, AIMessage) and m.content == prior_answer), None)
    review_context = (prior_answer, prior_review['opinion']) if prior_review and prior_review.get('opinion') else None
    grants.append(quantitative_prose_tool(prior_answer, lambda: review_context))
    from .research_workpapers import ResearchWorkpapers
    from .research_workpaper_tools import workpaper_tools
    workspace = ResearchWorkpapers(business_directory/'research-workpapers.sqlite', root_id=tid,
        question=grant['question'], as_of=organization.research_as_of, check=check)
    if authoring_entry:
        workspace.authoring_question = authoring_entry['question']
        workspace.authoring_editorial = True
    grants.extend(workpaper_tools(workspace))
    grants.extend(artifact_tools(artifacts=artifacts, memory=memory, delivery_intent=intent,
                                 require_review=require_review, research_workspace=workspace))
    scope = lambda: native_memory_scope(owner, memory_workspace, access_check=check, allow_remote_search=False)
    # Same task's isolated replays share immutable payloads, not mutable
    # conversation/history or working-note state. Native ACP owns that history.
    async with business_checkpointer(business_directory / 'business-checkpoint.sqlite',
            object_path=directory / 'business-objects.sqlite') as saver:
        consultations = None
        if options.get('allow_agent_consultation'):
            from .answer_review import SUPPORTED_REVIEW_MODELS
            from .harness_consultations import HarnessConsultations
            delegate = options.get('research_delegate')
            reviewer = delegate['model'] if delegate else options.get('answer_review_model')
            native_delegate = None
            topic_delegate = None
            if delegate:
                from .harness_delegate import NativeResearchDelegate
                native_delegate = NativeResearchDelegate(options=delegate, parent_options=options,
                    binary=binary, root=phase_arguments['root'], grant=grant, authority=authority,
                    budget=budget, environment=environment, tid=tid, rid=rid,
                    directory=business_directory/'consultations'/'native', public_sink=phase_arguments['public_sink'])
                topic_delegate = NativeResearchDelegate(options=options, parent_options=options,
                    binary=binary, root=phase_arguments['root'], grant=grant, authority=authority,
                    budget=budget, environment=environment, tid=tid, rid=rid,
                    directory=business_directory/'consultations'/'topic-native',
                    public_sink=phase_arguments['public_sink'], decision_role=True)
            elif reviewer not in SUPPORTED_REVIEW_MODELS or reviewer not in budget.prices or not environment.get('OPENAI_API_KEY'):
                raise ValueError('consultation_provider_not_admitted')
            consultations = HarnessConsultations(directory=business_directory/'consultations', saver=saver,
                grants=list(grants), tid=tid, rid=rid, check=check, scope=scope, budget=budget,
                environment=environment, model=reviewer, basis=options['token_budget_basis'],
                as_of=organization.research_as_of, public_sink=phase_arguments['public_sink'],
                research_depth=options.get('research_depth', 'standard'), research_question=grant['question'],
                native_delegate=native_delegate, workspace=workspace if native_delegate else None, topic_delegate=topic_delegate,
                hold_submissions=options.get('hold_research_submissions') is True)
            grants.extend(consultations.tools())
        if authoring_phase:
            from .authoring_phase import authoring_grants
            grants = authoring_grants(grants)
        bridge = HarnessBusinessTools(grants=grants, checkpointer=saver, thread_id=tid, check=check, scope=scope,
            stop_on_tool_error=options.get('stop_on_tool_error') is True, note_versions=memory.export_markdown)
        bridge.input_model = options['model']
        if consultations:
            consultations.parent = bridge
        action = grant.get('report_action_request', {})
        failed_ids = None
        if options.get('stop_on_tool_error') is True and action.get('action') == 'recover':
            from uuid import UUID
            from .harness_business_tools import failed_run_receipts
            events = session_directory / str(UUID(action['previous_run_id'])) / 'events.private.jsonl'
            failed_ids = await asyncio.to_thread(failed_run_receipts, events)
        recovery_receipt = await bridge.initialize({**({} if clean_import or authoring_phase else admitted), 'question': grant['question']},
            recovering=action.get('action') == 'recover', failed_receipt_ids=failed_ids)
        if failed_ids is not None:
            from .harness_acp_session import native_tool_recovery
            from .harness_business_tools import completed_transport_reads
            completed_reads = completed_transport_reads((await bridge.state()).get('messages', []), events)
            if completed_reads:
                recovery_receipt = {**(recovery_receipt or {}), 'completed_transport_reads': completed_reads}
            native_failures = await asyncio.to_thread(native_tool_recovery, events, [g.tool.name for g in grants])
            if native_failures:
                recovery_receipt = {**(recovery_receipt or {}), 'native_tool_failures': native_failures}
        if recovery_receipt:
            _persist(run_directory / 'tool-recovery.json', recovery_receipt)
        if options.get('legacy_receipt_import'):
            await bridge.import_receipts(imported)
            # A pinned branch may begin at an earlier failed batch while Java
            # admits the new command against the latest outer checkpoint.
            # Validate the branch's own failed calls using its imported history.
            if replay_origin_run and action.get('action') == 'recover' and options.get('stop_on_tool_error') is True:
                from uuid import UUID
                from .harness_business_tools import failed_run_receipts, restored_batch_feedback
                branch_state = await bridge.state()
                if branch_state.get('harness_command_id') in (None, grant.get('report_command_id')):
                    origin_events = directory / str(UUID(replay_origin_run)) / 'events.private.jsonl'
                    origin_ids = await asyncio.to_thread(failed_run_receipts, origin_events)
                    if not origin_events.is_file() or not origin_ids.issubset({m.tool_call_id for m in imported['messages']
                            if isinstance(m, ToolMessage) and m.status == 'error'}):
                        raise ValueError('harness_replay_failed_batch_checkpoint_mismatch')
                    recovery_receipt = restored_batch_feedback(imported['messages'], origin_ids) or recovery_receipt
                    if recovery_receipt:
                        _persist(run_directory / 'tool-recovery.json', recovery_receipt)
        def active_authority():
            bridge.access()
            return authority()
        def dispatch_authority():
            bridge.model_access()
            return authority()
        token = secrets.token_urlsafe(32)
        role = budget.roles['lead']
        dispatch = HarnessDispatchHost(store=budget.store, owner=budget.owner, budget=budget.budget,
            execution_id=tid, run_id=rid, manifest_digest=grant['manifest_digest'], authority=dispatch_authority,
            prices=budget.prices[options['model']], provider=options['provider'], basis=options['token_budget_basis'],
            reservation_micros=role['reservation_micros'], reservation_basis=role['reservation_basis'],
            receipts=run_directory / 'wire', wire_usage=lambda _: None, public_sink=phase_arguments['public_sink'],
            dispatch_lane='author' if consultations else None)
        key = environment[options['provider_key_env']]
        transport = HarnessProviderTransport(dispatch, protocol=options['protocol'], endpoint=options['provider_endpoint'],
            provider_headers={'Authorization': 'Bearer ' + key}, token=token,
            proxy=model_provider_proxy(environment, options['protocol']))
        dispatch.wire_usage = transport.meter

        async def guard(state):
            return validate_work_input(state, check=check, grant=grant, admitted_values=admitted, expected_input=expected_input)

        from .answer_review import PREFIX, target, author_input, apply_response
        challenge = None
        command = grant.get('report_action_request', {})
        preparation_recovery = None
        if command.get('action') == 'recover':
            from sec_agent.adapters.explicit_run_recovery import verified_preparation_recovery
            preparation_recovery = verified_preparation_recovery(phase_arguments['settings']['audit_root'],
                tid, command['previous_run_id'], secret=environment.get('FINSIGHT_ORGANIZATION_RUNTIME_SECRET', ''))
        command_text = review_command_text(command, admitted.get('messages', []),
                                          preparation_recovery=bool(preparation_recovery) or bool(authoring_entry))
        if command_text.startswith(PREFIX):
            if intent not in ('answer', 'report') or not options.get('answer_review_model'):
                raise ValueError('selected_answer_review_not_enabled')
            author_binding = json.loads((session_directory / 'session-binding.json').read_text(encoding='utf8'))
            if author_binding['binding'] != binding:
                raise ValueError('selected_answer_author_binding_changed')
            current = await bridge.state()
            target_path = run_directory / 'review-target.json'
            if command.get('action') == 'recover':
                previous = directory / command['previous_run_id']
                pointer = previous / 'answer-review-origin.json'
                if pointer.exists():
                    previous = directory / json.loads(pointer.read_text(encoding='utf8'))['run_id']
                target_path = previous / 'review-target.json'
                if target_path.exists():
                    current = json.loads(target_path.read_text(encoding='utf8'))
            challenge = target(command_text, admitted['messages'], author_binding['session_id'],
                               report=current.get('report'), report_version=current.get('report_version'))
            if challenge[0].artifact != intent:
                raise ValueError('selected_review_artifact_intent_mismatch')
            if challenge[0].artifact == 'report' and not target_path.exists():
                _persist(target_path, {k: current[k] for k in ('report', 'report_version')})

        async def project(state, result):
            if consultations:
                await consultations.ensure_finished()
            business = await bridge.state()
            delivery = business.get('delivery')
            if delivery and delivery.get('artifact_kind') == 'report' and (
                    delivery.get('artifact_version') != business.get('report_version') or
                    delivery.get('artifact_digest') != canonical_sha256(business.get('report'))):
                raise RuntimeError('delivered_report_changed_before_projection')
            from .task_outcome import TaskOutcome
            from .source_references import render_answer_references
            delivered = result['text']
            annotations = {}
            if challenge:
                selected, original = challenge
                review = json.loads(opinion_path.read_text(encoding='utf8'))
                if selected.artifact == 'report':
                    response = {'artifact': 'report', 'reviewed_report_version': original.additional_kwargs['report_version'],
                                'revised_report_version': business.get('report_version'),
                                'author_response': delivered}
                else:
                    delivered, response = apply_response(original.content, delivered)
                annotations['answer_review'] = {**review, **response, 'version': selected.version,
                                                'quote': selected.quote, 'question': selected.question}
            text, citations, unresolved = render_answer_references(delivered, business)
            if challenge:
                citations = {**{k:v for k,v in original.additional_kwargs.get('citation_bindings', {}).items()
                                if k in text}, **citations}
            from .conversation_tools import calculator_observations
            messages = business.get('messages', [])
            advisory = audit_changes(original.content if challenge else prior_answer, text, calculator_observations(messages),
                                     earlier_notes=saved_note_wording(messages))
            output = AIMessage(content=text, additional_kwargs={**annotations, 'harness_session_id': result['session_id'],
                'citation_bindings': citations, 'unresolved_citations': unresolved, 'quantitative_change_check': advisory})
            # Financial observations stay in the existing export/readback
            # projection. They are not transplanted into native ACP history.
            before = {m.id for m in state.get('messages', []) if m.id}
            receipts = [m for m in business.get('messages', []) if m.id not in before]
            delivery = business.get('delivery')
            if result.get('status') == 'completed' and (result.get('text') or delivery):
                _persist(last_delivery, {'run_id': result.get('reused_from_run', rid),
                                         **({'answer_version': canonical_sha256(text)} if challenge and challenge[0].artifact == 'answer' else {})})
            submitted = bool(delivery) or (intent == 'answer' and bool(result['text']))
            return {**{k: business[k] for k in ('report', 'report_version', 'delivery') if k in business},
                'messages': [*receipts, output], 'task_outcome': TaskOutcome(task_id=tid, run_id=rid,
                execution_status='submitted' if submitted else 'incomplete', phase='harness_result',
                artifact_status='submitted' if submitted else 'none', artifact_kind=intent if submitted else None,
                artifact_digest=delivery['artifact_digest'] if delivery else canonical_sha256(delivered),
                author_note_status='missing').model_dump(mode='json')}

        review_command = command.get('previous_run_id') if challenge and command.get('action') == 'recover' else rid
        opinion_path = run_directory / 'answer-review.json'
        predecessor_opinion = directory / review_command / 'answer-review.json'
        async def work(state):
            nonlocal review_context
            binding = {'execution_id': tid, 'manifest_digest': grant['manifest_digest'],
                       'release': options['binary_sha256'], 'model': options['model']}
            action = grant.get('report_action_request', {})
            first_import_command=(await bridge.state()).get('harness_command_id') in (None,grant.get('report_command_id',rid))
            await bridge.begin_command(grant.get('report_command_id', rid),
                recovering=action.get('action') == 'recover')
            if action.get('action') == 'recover':
                if challenge and predecessor_opinion.exists() and not opinion_path.exists():
                    _persist(opinion_path,json.loads(predecessor_opinion.read_text(encoding='utf8')))
                recovered = completed_recovery(session_directory, previous_run_id=action['previous_run_id'], binding=binding)
                if recovered is not None:
                    _persist(run_directory / 'turn.private.json', {**recovered, 'reused_from_run': action['previous_run_id']})
                    return await project(state, {**recovered, 'reused_from_run': action['previous_run_id']})
                if consultations:
                    await consultations.recover_cancelled(action['previous_run_id'],phase_arguments['settings']['audit_root'])
            if challenge:
                selected, original = challenge
                pinned_review=imported.get('active_report_review') if clean_import and first_import_command else None
                if (pinned_review and selected.artifact=='report' and selected.version==pinned_review['reviewed_report_digest']
                        and not opinion_path.exists()):
                    _persist(opinion_path,{'reviewer':pinned_review['reviewer'],'opinion':pinned_review['opinion']})
                    _persist(run_directory/'imported-review-receipt.json',{
                        'source_checkpoint':options['legacy_receipt_import']['source_checkpoint'],
                        'review_checkpoint':options['legacy_receipt_import']['review_checkpoint'],
                        'reused_without_model_call':True})
                if not opinion_path.exists():
                    review_id = grant['report_command_id']
                    original_scope = None
                    if action.get('action') == 'recover':
                        predecessor = await native.runs.get(tid, action['previous_run_id'])
                        pointer = directory / action['previous_run_id'] / 'answer-review-origin.json'
                        if pointer.exists():
                            origin = json.loads(pointer.read_text(encoding='utf8'))
                            predecessor = await native.runs.get(tid, origin['run_id'])
                        elif not predecessor.get('kwargs', {}).get('input'):
                            # Rolling upgrade: legacy resume ran with input=None.
                            # Resolve only a unique matching, admitted command.
                            recent = await native.runs.list(tid, limit=20)
                            matches = []
                            for row in recent:
                                if row['created_at'] > predecessor['created_at']:
                                    continue
                                candidate = await native.runs.get(tid, row['run_id'])
                                ms = (candidate.get('kwargs', {}).get('input') or {}).get('messages') or []
                                if ms and ms[-1].get('content') == command_text:
                                    matches.append(candidate)
                            if len(matches) != 1:
                                raise ValueError('answer_review_origin_not_unique')
                            predecessor = matches[0]
                        review_id = predecessor['metadata']['organization_report_action']['report_command_id']
                        original_scope = tid + ':' + predecessor['run_id']
                    _persist(run_directory / 'answer-review-origin.json',
                             {'run_id': original_scope.split(':')[-1] if original_scope else rid})
                    from .answer_review_provider import independent_review
                    model = options['answer_review_model']
                    opinion = await independent_review(selected=selected, message=original, question=grant['question'],
                        bridge=bridge, budget=budget, environment=environment, model=model, scope=tid+':'+rid,
                        command_id=review_id, authority=dispatch_authority, basis=options['token_budget_basis'],
                        as_of=organization.research_as_of, public_sink=phase_arguments['public_sink'], previous_scope=original_scope,
                        audit_root=phase_arguments['settings']['audit_root'],
                        predecessor_scope=tid+':'+action['previous_run_id'] if action.get('action')=='recover' else None)
                    _persist(opinion_path, {'reviewer': model, 'opinion': opinion})
                review = json.loads(opinion_path.read_text(encoding='utf8'))
                review_context = (original.content, review['opinion'])
                if selected.artifact == 'report':
                    await bridge.set_report_review(report_digest=selected.version,
                        reviewer=review['reviewer'],opinion=review['opinion'])

            from .authoring_sections import project_research_and_authoring
            async def authoring_projection(candidates):
                return await project_research_and_authoring(workspace,bridge,candidates,check,consultations)

            readiness = (lambda: consultations.dispatch_ready(parent_dispatch=dispatch)) if consultations else None
            observation = options.get('authoring_observation')
            if observation and (not authoring_phase or observation not in {'chapter_material_input','chapter_saved'}):
                raise ValueError('unsupported_authoring_observation')
            if observation == 'chapter_saved':
                from .authoring_observation import SavedChapterObservation
                chapter_observer = SavedChapterObservation(workspace, run_directory / 'chapter-saved-observation.json')
                readiness = chapter_observer.ready
                bridge.before_tool = chapter_observer.before_tool
            elif observation:
                from .authoring_observation import ChapterInputObservation
                chapter_observer = ChapterInputObservation(workspace, bridge, run_directory / 'chapter-input-observation.json')
                readiness = chapter_observer.ready
                bridge.before_tool = chapter_observer.before_tool
            elif authoring_phase and authoring_phase.get('observe_first_outline'):
                from .authoring_phase import first_saved_outline

                async def readiness():
                    outline = await asyncio.to_thread(first_saved_outline, workspace, authoring_entry['understanding']['revision'])
                    if outline is None:
                        return {'status': 'ready'}
                    marker = run_directory / 'outline-observation.json'
                    if not marker.exists():
                        _persist(marker, outline)
                    # Wait outside paid admission until the operator interrupts the observed run.
                    await asyncio.sleep(5)
                    return {'status': 'waiting'}

            async with harness_local_services(business=bridge, dispatch=dispatch, transport=transport, token=token,
                    readiness=readiness,
                    context_projection=authoring_projection) as endpoint:
                from .source_acquisition_view import acquisition_snapshot
                start_state = await bridge.state()
                research_start = acquisition_snapshot(start_state.get('messages', []))
                from .research_actions import research_action_view
                action_view = research_action_view(start_state)
                research_start['research_actions'] = {
                    'pending_material': action_view['pending_material'],
                    'unstructured_results': len(action_view['unstructured_results']),
                    'readback': action_view['readback'], 'semantic_clearance': False}
                prompt = research_system_prompt(bridge.tools, 'Research as of: ' + organization.research_as_of +
                    '\nThis cutoff bounds admissible public information; it is not proof of current knowledge or completed research. '
                    'The current user command defines the decision objective; preserve useful prior evidence, investigate changes relevant to that objective.'+
                    '\nSource acquisition at run start (not a completeness verdict): ' + json.dumps(research_start, ensure_ascii=False) +
                    '\nRequested delivery: ' + intent + '. Save useful working understanding as needed; only deliver the requested artifact form.'+
                    '\nUse returned citation_handle values in source_id fields and [REF-...] citations. They bind exact observed originals/calculations; do not shorten them further. Original long IDs remain compatible.', model=options['model'],
                    stage='authoring' if authoring_entry else 'research') + method_content
                from .synthesis_guidance import final_author_guidance
                prompt += final_author_guidance(options)
                patch = profile_overlay(model=options['model'], protocol=options['protocol'], endpoint=endpoint,
                    prompt=prompt, context_window=options['context_window'], output_tokens=options['output_tokens'],
                    summary_tokens=options['summary_tokens'], reasoning=options['reasoning'],
                    compaction_threshold=options.get('compaction_threshold', .8),
                    dispatch_plugin=phase_arguments['root'] / 'integrations/deepseek-harness/dispatch.mjs',
                    wait_for_consultations=readiness is not None,
                    project_context=True,
                    restore_route=options.get('native_restore_route'),
                    business_mcp={'Authorization': 'Bearer ' + token})
                patch_path = run_directory / 'profile.patch.json'
                _persist(patch_path, patch)
                from .harness_storage import process_environment
                child_env = process_environment(environment, session_directory, token)
                servers = []  # Configured once via the upstream MCP profile plugin.
                new_session = not (session_directory / 'session-binding.json').exists()
                async with admitted_acp_session(binary=str(binary), arguments=['--profile', 'sdk-minimal', '--patch', str(patch_path)],
                        environment=child_env, directory=session_directory, binding=binding, run_id=rid,
                        authority=active_authority, stop=bridge.stop, mcp_servers=servers,
                        public=public_activity_writer(rid, phase_arguments['public_sink']), tool_names=bridge.tools,
                        workspace=directory if replay_origin_run else session_directory,
                        transition=transition, model_selection=(options['provider'], options['model'], options['reasoning'])
                        if options.get('native_model_transition') else None) as session:
                    request = (author_input(selected, original, review['opinion'],
                        current_report_version=(await bridge.state()).get('report_version'),
                        recovery_command=action.get('message') if action.get('action') == 'recover' else None)
                        if challenge else state['messages'][-1].content)
                    if authoring_entry:
                        # Outer checkpoint inputs remain historical on every recover,
                        # including an existing writing session resumed after a budget
                        # stop. Always take the admitted command before adding feedback.
                        request = command.get('message', '')
                        if not isinstance(request, str) or not request.strip():
                            raise ValueError('authoring_phase_requires_current_command')
                    if recovery_receipt and not (new_session and authoring_entry):
                        request = json.dumps({'current_command': request,
                            'runtime_recovery': recovery_receipt}, ensure_ascii=False)
                    if new_session and authoring_entry:
                        # Recovering the outer business thread can intentionally open a
                        # fresh writing phase. Its checkpoint messages still describe
                        # the previous task; the admitted command defines this phase.
                        request = json.dumps({'current_command':request,'authoring_handoff':authoring_entry,
                            **({'runtime_recovery':recovery_receipt} if recovery_receipt else {})},ensure_ascii=False)
                    elif new_session:
                        # Explicit lineage only: never insert an old summary or
                        # old assistant/tool messages into the new native log.
                        receipts = [m for m in (await bridge.state()).get('messages', []) if isinstance(m, ToolMessage)]
                        request = json.dumps({'original_question': grant['question'], 'current_command': request,
                            'handoff': {'kind': 'imported_fin_tool_records_not_native_acp_history', 'checkpoint_id': checkpoint,
                                'source_checkpoint': options.get('legacy_receipt_import', {}).get('source_checkpoint'),
                                'successful_receipts': [{'tool_call_id': m.tool_call_id, 'tool': m.name}
                                                       for m in receipts if m.status == 'success' and m.name in SAVED_RESULT_TOOLS],
                                'readback': 'browse_context for saved receipt keys; read_saved_result for exact contents; ReadWorkingNote/SearchWorkingNotes for saved understanding'}}, ensure_ascii=False)
                    result = await session.prompt(request)
                    if result['status'] != 'completed':
                        raise RuntimeError('harness_prompt_not_completed:' + result['stop_reason'])
                    return await project(state, result)
        graph = StateGraph(OnDemandResearchState)
        graph.add_node('admitted_input', guard)
        graph.add_node('work', work)
        graph.add_edge(START, 'admitted_input')
        graph.add_edge('admitted_input', 'work')
        graph.add_edge('work', END)
        try:
            yield graph.compile(name='research_session')
        finally:
            if consultations:
                await consultations.close()
