"""Small authorized projections shared by the two research history surfaces.

The server selects named fields so a list never downloads message histories,
reasoning, citations or a full checkpoint. No account or authorization cache.
"""
import asyncio
from datetime import datetime, timezone
from time import perf_counter
from uuid import UUID

from fastapi import HTTPException
import httpx
from sec_agent.research_foundation import research_questions as questions


# LangGraph allows ten extracted paths. Only the presence of a nonempty report
# body is returned. A version counter or a task title alone proves nothing.
FIELDS = {
    'question': 'values.question', 'phase': 'values.phase',
    'body': 'values.report.narrative_markdown', 'version': 'values.report_version',
    'outcome_phase': 'values.task_outcome.phase', 'artifact_kind': 'values.task_outcome.artifact_kind',
    'artifact_status': 'values.task_outcome.artifact_status',
    'execution_status': 'values.task_outcome.execution_status',
}
HEADERS = ['thread_id', 'metadata', 'status', 'updated_at']


def text(value):
    return value if isinstance(value, str) and value.strip() else None


def summary(row, *, draft, question=None):
    data = row.get('extracted')
    if not isinstance(data, dict) or 'body' not in data:
        raise HTTPException(502, '原生服务未返回报告摘要字段，请重新读取')
    body = bool(text(data.get('body'))) and not draft
    version = data.get('version')
    return dict(summary_available=True, status=row.get('status'), is_draft=draft,
                question=text(question) or text(data.get('question')) or text(row['metadata'].get('pending_question')),
                phase='draft' if draft else text(data.get('phase')) or text(data.get('outcome_phase')),
                has_report=body, report_version=version if body and type(version) is int and version > 0 else None,
                **{k: None if draft else text(data.get(k))
                   for k in ('artifact_kind', 'artifact_status', 'execution_status')})


def unavailable(item, reason):
    return dict(item, summary_available=False, summary_unavailable_reason=reason,
                status=None, phase=None, is_draft=None,
                question=None, has_report=None, report_version=None, artifact_kind=None,
                artifact_status=None, execution_status=None)


async def personal_page(sdk, surface, owner, offset, limit, *, directory=None, ids=None):
    # The legacy local pilot owns both missing owner_id and explicit local-pilot.
    # Apply its offset *after* the ownership filter, even across empty visible pages.
    local = owner == 'local-pilot'
    filters = dict(surface=surface, **({} if local else {'owner_id': owner}))
    cursor, skip = (0, offset) if local else (offset, 0)
    selected = []
    seen = set()
    while len(selected) < limit:
        size = 100 if local and not ids else limit - len(selected)
        page = await sdk.threads.search(metadata=filters, offset=cursor, limit=size, **({'ids': ids} if ids else {}),
            select=HEADERS, extract={**FIELDS, 'edits': 'values.human_edits', 'as_of': 'values.research_as_of'},
            sort_by='created_at', sort_order='desc')
        if not page:
            break
        if all(t['thread_id'] in seen for t in page):
            raise HTTPException(502, '原生历史分页没有前进')
        for row in page:
            tid, meta = row['thread_id'], row.get('metadata') or {}
            if tid in seen:
                continue
            seen.add(tid)
            if ids and tid not in ids:
                continue
            if meta.get('surface') != surface or meta.get('owner_id', 'local-pilot') != owner:
                continue
            if skip:
                skip -= 1
                continue
            selected.append(row)
            if len(selected) == limit:
                break
        cursor += len(page)
        if len(page) < size:
            break

    gate = asyncio.Semaphore(5)
    async def describe(row):
        tid, meta = row['thread_id'], row['metadata']
        draft = False
        if meta.get('pending_question'):
            # A failed first generation can have empty values yet a real run.
            async with gate:
                draft = not await sdk.runs.list(tid, limit=1)
        fields = summary(row, draft=draft)
        edits = row['extracted'].get('edits')
        item = dict(thread_id=tid, updated_at=row['updated_at'], title=meta.get('title', '研究任务'),
                    human_edit_count=len(edits) if isinstance(edits, list) else 0,
                    studio_assistant_id=meta.get('studio_assistant_id'),
                    business_task_id=(meta.get('business_intake') or {}).get('task_id'), **fields)
        if directory is None:
            return item
        identity = questions.personal(owner, directory.assignments, tid, meta, fields['question'],
                                      meta.get('research_as_of') or row['extracted'].get('as_of'))
        return directory.add(item, identity, activity=row['updated_at'])
    return list(await asyncio.gather(*(describe(row) for row in selected)))


async def organization_page(sdk, project, listing, authorize, validate, *, reader=None, timings=None, directory=None):
    # Java lists only visible drafts, checking every frozen input. Recheck that
    # same page after loading the native summaries. Never hydrate an arbitrary
    # browser-supplied execution ID, nor send the grant to the browser.
    initial = await listing()
    items = initial['items']
    public = {'items': items, 'next_offset': initial['next_offset']}
    bindings = initial.get('read_bindings')
    if not items:
        return public
    ids = [str(UUID(i['execution_id'])) for i in items]
    if len(set(ids)) != len(ids):
        raise HTTPException(502, '组织执行列表含重复记录')
    lookup_failed = False
    started = perf_counter()
    try:
        rows = await sdk.threads.search(ids=ids, select=HEADERS, extract=FIELDS, limit=len(ids))
    except (httpx.HTTPError, TimeoutError):
        lookup_failed = True
        rows = []
    if timings is not None:
        timings['native'] = (perf_counter()-started)*1000
    by_id = {r['thread_id']: r for r in rows if r.get('thread_id') in ids}
    verified = {}
    gate = asyncio.Semaphore(3)
    async def describe(item):
        ident = item['execution_id']
        row = by_id.get(ident)
        if not row:
            # A matching grant still identifies the original question. Missing
            # native data always stays unknown, including on transport failure.
            grant = (bindings or {}).get(ident)
            if (grant and reader and grant.get('reader') == reader
                    and grant.get('project_id') == str(project) and grant.get('thread_id') == ident
                    and all(grant.get(k) == item.get(k) for k in ('execution_id', 'draft_id', 'title', 'run_id'))):
                verified[ident] = grant
            return unavailable(item, 'native_unavailable' if lookup_failed else 'native_thread_missing')
        try:
            async with gate:
                if 'read_bindings' in initial:
                    grant = bindings[ident]
                    if (not reader or grant['reader'] != reader or grant['project_id'] != str(project)
                            or grant['execution_id'] != ident or grant['thread_id'] != ident
                            or grant['title'] != item['title']):
                        return unavailable(item, 'binding_mismatch')
                else:
                    # Older business services return only the visible page.
                    grant = await authorize(project, ident)
                if grant['draft_id'] != item['draft_id'] or grant['run_id'] != item.get('run_id'):
                    return unavailable(item, 'binding_mismatch')
                checked = validate(row, grant)
                if checked['configuration_digest'] != grant['configuration_digest']:
                    return unavailable(item, 'binding_mismatch')
                verified[ident] = grant
                if not grant['run_id'] and (row.get('status') != 'idle' or grant.get('execution_closed')):
                    # A missing linkage during dispatch or after closure is not
                    # proof that no run has occurred.
                    return unavailable(item, 'run_link_pending')
                return {**item, **summary(row, draft=not grant['run_id'], question=grant['question'])}
        except HTTPException as exc:
            if exc.status_code in (401, 403, 404):
                raise
            return unavailable(item, 'summary_unavailable')
        except (KeyError, ValueError, TypeError):
            return unavailable(item, 'binding_mismatch')
        except (httpx.HTTPError, TimeoutError):
            return unavailable(item, 'summary_unavailable')
    enriched = await asyncio.gather(*(describe(item) for item in items))
    # Page identity, current linked runs and immutable resource visibility all
    # have to survive the lookup. A changed list must be fetched anew.
    async def recheck():
        if await listing() != initial:
            raise HTTPException(409, '研究列表或可见范围已变化，请刷新')
    await recheck()
    if directory is not None:
        directory.rechecks.append(recheck)
        published = []
        for item in enriched:
            ident = item['execution_id']
            grant = verified.get(ident, {})
            native = by_id.get(ident, {}) if grant else {}
            cutoff = item.get('research_as_of') or (native.get('metadata') or {}).get('research_as_of')
            identity = questions.organization(reader, project, ident, item.get('draft_id'),
                                              grant.get('question'), cutoff)
            published.append(directory.add(item, identity, closed=grant.get('execution_closed'),
                                           activity=native.get('updated_at')))
        enriched = published
    return {**public, 'items': enriched}


ACTIVITY_FIELDS = frozenset(('sequence', 'error_code', 'error_phase', 'http_status_code', 'estimated_time', 'kind', 'actor', 'call_id', 'run_id', 'event', 'status',
    'recorded_at', 'elapsed_ms', 'tool', 'model', 'task_id', 'paper_id', 'activity_index',
    'objective', 'error_type', 'execution_source', 'provider_call_attempted'))


def merge_activity(checkpoint, audit):
    """Prefer the host-bound run on a duplicated checkpoint event.

    A recorded call can have several phases. Anonymous rows and ambiguous
    run matches remain separate rather than inventing a correlation.
    """
    def identity(e):
        if not e.get('call_id') or not e.get('event'):
            return None
        return tuple(e.get(k) for k in ('kind', 'actor', 'call_id', 'event', 'status', 'activity_index'))

    candidates = {}
    for row in audit:
        key = identity(row)
        if key and row.get('run_id'):
            candidates.setdefault(key, set()).add(row['run_id'])
    result, positions = [], {}
    for original in [*checkpoint, *audit]:
        row = {k: v for k, v in original.items() if k in ACTIVITY_FIELDS
               and isinstance(v, (str, int, float, bool, type(None)))}
        if isinstance(row.get('objective'), str) and len(row['objective']) > 1600:
            row['objective'] = row['objective'][:1600]
            row['summary_truncated'] = True
        key = identity(row)
        possible = candidates.get(key, ())
        run = row.get('run_id') or (next(iter(possible)) if len(possible) == 1 else None)
        if not key or not run:
            result.append(row)
        elif (key, run) in positions:
            index = positions[key, run]
            result[index] = {**result[index], **row}
        else:
            positions[key, run] = len(result)
            result.append(dict(row, run_id=run))
    def order(row):
        try:
            dt = datetime.fromisoformat(row['recorded_at'].replace('Z', '+00:00'))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (AttributeError, KeyError, ValueError):
            return datetime.max.replace(tzinfo=timezone.utc)
    return sorted(result, key=order)
