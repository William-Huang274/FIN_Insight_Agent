"""Project asset use rights on the existing SQLite store, checked at each read.

Revocation stops future use, not already delivered content or historical audit.
No distributed lease, deletion, or generic authorization engine is introduced.
"""
import json
from pathlib import Path
import sqlite3
from contextlib import closing


class ProjectAssetUnavailable(ValueError):
    pass


def access_state(db, scope, kind, asset):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_asset_access'").fetchone():
        return 'active'  # Existing stores predate the additive access table.
    row = db.execute('SELECT revoked FROM project_asset_access WHERE scope=? AND kind=? AND asset=? ORDER BY rowid DESC LIMIT 1',
                     (scope, kind, asset)).fetchone()
    return 'revoked' if row and row[0] else 'active'


def require_active(state):
    if state != 'active':
        raise ProjectAssetUnavailable('项目资料已撤销或使用状态不可核实；请在原项目恢复使用后再继续。')


def bind_project_store(db, thread, path):
    # Host-only location, separate from public provenance and browser fields.
    db.execute('CREATE TABLE IF NOT EXISTS task_project_stores(thread TEXT PRIMARY KEY, path TEXT NOT NULL)')
    prior = db.execute('SELECT path FROM task_project_stores WHERE thread=?', (thread,)).fetchone()
    path = str(Path(path).resolve())
    if prior and prior[0] != path:
        raise ValueError('task_project_store_mismatch')
    db.execute('INSERT OR IGNORE INTO task_project_stores VALUES(?,?)', (thread, path))


def project_store_path(store, thread):
    with store.connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='task_project_stores'").fetchone():
            row = db.execute('SELECT path FROM task_project_stores WHERE thread=?', (str(thread),)).fetchone()
            if row:
                return Path(row[0])
    # Existing product layout; missing authority never creates an empty database.
    return store.root.parent / 'project-library' / 'attachments.sqlite'


def _document_access(db, origin):
    asset = origin['document_id']
    # The body and pages precede digest in the table. On a mounted store even
    # reading *only* digest by primary key walks the overflow chain. Use the
    # existing covering index when the origin fixes the project scope. The id
    # remains unique. Older stores and references keep the original check.
    scope = origin.get("source_scope")
    if scope and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND tbl_name='attachments' "
        "AND name='attachments_metadata'"
    ).fetchone():
        rows = db.execute(
            "SELECT thread,digest FROM attachments INDEXED BY attachments_metadata "
            "WHERE thread=? AND id=?", (scope, asset)
        ).fetchall()
    else:
        rows = db.execute("SELECT thread,digest FROM attachments WHERE id=?", (asset,)).fetchall()
    if len(rows) != 1 or rows[0][1] != origin['raw_body_sha256']:
        return 'unavailable'
    scope = rows[0][0]
    if origin.get('source_scope') and origin['source_scope'] != scope:
        return 'unavailable'
    return access_state(db, scope, 'document', asset)


def _require_documents(store, thread, documents):
    """Reuse a read-only connection for flat origins in one check, never a prior grant."""
    try:
        path = project_store_path(store, thread)
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=15)) as db:
            db.execute("BEGIN")
            for origin in documents:
                require_active(_document_access(db, origin))
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        raise ProjectAssetUnavailable('无法核实项目资料，请检查原项目权限。') from exc


def origin_access(store, thread, origin, kind='document', source_path=None):
    if origin and origin.get('asset_kind') == 'desk_reference':
        from .research_desk import active
        try:
            return 'active' if active(project_store_path(store,thread), origin, thread) else 'dependency_unavailable'
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            return 'dependency_unavailable'
    if origin and origin.get('asset_kind') in ('project_selection','project_turn'):
        from .project_work import selection_active
        try:
            return 'active' if selection_active(project_store_path(store,thread), origin, thread) else 'dependency_unavailable'
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            return 'dependency_unavailable'
    if origin and origin.get('asset_kind') == 'sponsored_history':
        from sec_agent.agent_runtime.sponsored_sources import check_access
        try:
            check_access(origin['scope'], origin['dependencies'])
            return 'active'
        except Exception:
            return 'dependency_unavailable'
    if origin and origin.get('research_origin', {}).get('source_dependencies'):
        path = source_path or (project_store_path(store, thread) if origin.get('project_id') else store.path)
        for dependency in origin['research_origin']['source_dependencies']:
            if origin_access(store, thread, dependency, dependency.get('asset_kind', 'document'), path) != 'active':
                return 'dependency_unavailable'
    if not origin or not origin.get('project_id'):
        return 'active'
    asset = origin['document_id'] if kind == 'document' else origin['sec_version']
    try:
        path = source_path or project_store_path(store, thread)
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=15)) as db:
            if kind == 'document':
                return _document_access(db, origin)
            else:
                rows = db.execute('SELECT scope,body FROM project_sec_versions WHERE version=?', (asset,)).fetchall()
                if origin.get('source_scope'):
                    rows = [r for r in rows if r[0] == origin['source_scope']]
                if len(rows) != 1 or json.loads(rows[0][1])['status'] != 'complete':
                    return 'unavailable'
            scope = rows[0][0]
            if origin.get('source_scope') and origin['source_scope'] != scope:
                return 'unavailable'
            return access_state(db, scope, kind, asset)
    except (OSError, sqlite3.Error, ValueError, KeyError):
        return 'unavailable'


def remember_history_sources(store, thread, sources):
    """Keep only access dependencies for material returned to a model, never a text cache."""
    if not sources:
        return
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS history_sources '
                   '(thread TEXT, origin TEXT, PRIMARY KEY(thread, origin))')
        db.executemany('INSERT OR IGNORE INTO history_sources VALUES (?,?)',
                       [(str(thread), json.dumps(item, sort_keys=True)) for item in sources])


def _history_sources(store, thread):
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='history_sources'").fetchone():
            return []
        return [json.loads(row[0]) for row in db.execute(
            'SELECT origin FROM history_sources WHERE thread=? ORDER BY origin', (str(thread),))]


def task_source_dependencies(store, thread, *, _source_scope=False):
    if not _source_scope and not hasattr(store, 'binding'):
        from .task_asset_updates import TaskAssetView
        store = TaskAssetView(store.root, thread)
    if len(getattr(store, 'scopes', [])) > 1:
        from .task_attachments import TaskAttachmentStore
        base = TaskAttachmentStore(store.root)
        return [item for scope in store.scopes for item in task_source_dependencies(base, scope, _source_scope=True)]
    require_task_assets(store, thread)
    dependencies = [item['project_origin'] for item in store.list(thread) if item.get('project_origin')]
    with store.connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='task_financial_snapshots'").fetchone():
            row = db.execute('SELECT body FROM task_financial_snapshots WHERE thread=?', (str(thread),)).fetchone()
            if row:
                dependencies.append({**json.loads(row[0])['project_origin'], 'asset_kind': 'sec'})
    dependencies.extend(_history_sources(store, thread))
    return dependencies


def _check_refs(db, path, thread, refs, projects, *, checked=None, turns=None):
    from . import project_work as work, research_desk as desk
    for dep in refs:
        key = dep["owner"],dep["scope_project"]
        if key not in projects:
            projects[key] = work.project(db,*key)
        if dep["asset_kind"]=="desk_reference":
            valid = desk.active_in(db,path,dep,thread,projects[key],checked=checked)
        else:
            valid = work.selection_in(db, dep, thread, projects[key], turns=turns)
        if not valid:
            require_active("dependency_unavailable")


def _require_project_refs(store, thread, refs):
    # One consistent read per authority database. Do not hold a lock across network calls.
    from . import project_work as work, research_desk as desk
    try:
        path = project_store_path(store, thread)
        with work.readonly(path) as db:
            db.execute("BEGIN")
            _check_refs(db, path, thread, refs, {})
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        require_active("dependency_unavailable")


def require_task_assets(store, thread):
    """Also stops reuse of prior context before a new provider request."""
    if len(getattr(store, 'scopes', [])) > 1:
        from .task_attachments import TaskAttachmentStore
        base = TaskAttachmentStore(store.root)
        for scope in store.scopes:
            require_task_assets(base, scope)
        return
    projects = {}
    documents = []
    refs = []
    for item in _history_sources(store, thread):
        if item.get('asset_kind') == 'sponsored_history':
            group = projects.setdefault(json.dumps(item['scope'], sort_keys=True), {})
            for dep in item['dependencies']:
                group[json.dumps(dep, sort_keys=True)] = dep
        elif item.get('asset_kind') in ('desk_reference','project_selection','project_turn'):
            refs.append(item)
        elif (item.get('asset_kind', 'document') == 'document' and item.get('project_id')
              and not item.get('research_origin')):
            documents.append(item)
        else:
            require_active(origin_access(store, thread, item, item.get('asset_kind', 'document')))
    if not projects:
        return _require_local_assets(store, thread, refs, documents)
    # Overlap independent local and remote reads within this authorization only.
    # Neither result is shared across requests. Both checks must pass.
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    from sec_agent.agent_runtime.sponsored_sources import check_many
    checks=[dict(scope=json.loads(scope),dependencies=list(deps.values()))
            for scope,deps in projects.items()]
    with ThreadPoolExecutor(max_workers=1) as pool:
        remote=pool.submit(copy_context().run,check_many,checks)
        _require_local_assets(store, thread, refs, documents)
        try:
            remote.result()
        except Exception:
            require_active('dependency_unavailable')


def _require_local_assets(store, thread, refs, documents):
    if refs:
        _require_project_refs(store,thread,refs)
    if len(documents) == 1:
        require_active(origin_access(store, thread, documents[0]))
    elif documents:
        _require_documents(store, thread, documents)
    for item in store.list(thread):
        require_active(item['access_status'])
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_financial_snapshots'").fetchone():
            return
        row = db.execute('SELECT body FROM task_financial_snapshots WHERE thread=?', (str(thread),)).fetchone()
    if row:
        info = json.loads(row[0])
        if info['status'] != 'ready':
            raise ProjectAssetUnavailable('项目财务资料准备未完成，不能继续使用。')
        require_active(origin_access(store, thread, info['project_origin'], 'sec'))


def task_access_check(environment):
    if not environment.get('FINSIGHT_TASK_ATTACHMENTS_ROOT') or not environment.get('FINSIGHT_TASK_THREAD_ID'):
        return None
    from .task_asset_updates import task_asset_view
    store = task_asset_view(environment)
    thread = environment['FINSIGHT_TASK_THREAD_ID']
    return lambda: require_task_assets(store, thread)


def directory_dependencies(store, tids):
    """Batch the common flat document case in a fresh transaction.

    An omitted key requires the full task_source_dependencies check. Never reuse
    this mapping outside a single pass. Run IDs alone cannot bind extra inputs
    without a matching task_asset_updates row (TaskAssetView.binding).
    """
    from .task_attachments import TaskAttachmentStore

    if type(store) is not TaskAttachmentStore or not tids:
        return {}
    paths = {}
    history = {t: [] for t in tids}
    eligible = set(tids)
    origins = {t: [] for t in tids}
    with store.connect() as db:
        db.execute("BEGIN")
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"attachments", "attachment_origins", "attachment_summaries"} <= tables:
            return {}
        for start in range(0, len(tids), 400):
            batch = tids[start : start + 400]
            marks = ",".join("?" for _ in batch)
            if "task_project_stores" in tables:
                paths.update(db.execute(
                    f"SELECT thread,path FROM task_project_stores WHERE thread IN ({marks})", batch
                ))
            for table in ("task_financial_snapshots", "task_asset_updates"):
                if table in tables:
                    eligible.difference_update(
                        r[0]
                        for r in db.execute(
                            f"SELECT DISTINCT thread FROM {table} WHERE thread IN ({marks})",
                            batch,
                        )
                    )
            for tid, asset, origin, summary in db.execute(
                "SELECT a.thread,a.id,o.origin,s.object_id FROM attachments a "
                "LEFT JOIN attachment_origins o ON o.object_id=a.id "
                "LEFT JOIN attachment_summaries s ON s.object_id=a.id "
                f"WHERE a.thread IN ({marks}) ORDER BY a.rowid",
                batch,
            ):
                if not summary or access_state(db, tid, "document", asset) != "active":
                    eligible.discard(tid)
                if origin:
                    origins[tid].append(json.loads(origin))
            if "history_sources" in tables:
                for tid, raw in db.execute(
                    f"SELECT thread,origin FROM history_sources WHERE thread IN ({marks}) ORDER BY thread,origin",
                    batch,
                ):
                    history[tid].append(json.loads(raw))
    result, groups, remote = {}, {}, []
    for tid in sorted(eligible):
        # A flat task may have acquired additional project references during
        # research. Check these against the current store for *this pass*.
        docs = list(origins[tid])
        refs, sponsored = [], []
        for item in history[tid]:
            kind = item.get('asset_kind')
            if kind in ('desk_reference', 'project_selection', 'project_turn'):
                refs.append(item)
            elif kind == 'sponsored_history':
                sponsored.append(dict(scope=item['scope'], dependencies=item['dependencies']))
            else:
                docs.append(item)
        if any(
            not x.get("project_id")
            or x.get("asset_kind", "document") != "document"
            or x.get("research_origin")
            for x in docs
        ):
            continue
        if docs or refs:
            path = Path(paths.get(tid, store.root.parent / 'project-library' / 'attachments.sqlite'))
            groups.setdefault(path, []).append((tid, docs, refs))
        if sponsored:
            remote.extend(sponsored)
        result[tid] = origins[tid] + history[tid]

    if not remote:
        _check_directory_groups(groups, result)
        return result

    # The signed checks and the local store are independent authorities. Never
    # hold a database transaction waiting for a network response. This future
    # is consumed before returning and cannot be shared across passes.
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    from sec_agent.agent_runtime.sponsored_sources import check_many

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(copy_context().run, check_many, remote)
        _check_directory_groups(groups, result)
        try:
            pending.result()
        except Exception:
            # A failed batch is not a grant. The caller can fall back to a
            # fresh individual check without suppressing unrelated tasks.
            for tid in list(result):
                if any(x.get("asset_kind") == "sponsored_history" for x in history[tid]):
                    result.pop(tid)
    return result


def _check_directory_groups(groups, result):
    # One snapshot per authority and per pass. In particular, don't reopen
    # the same project database for each attachment on a shared filesystem.
    from . import project_work as work
    for path, rows in groups.items():
        try:
            with work.readonly(path) as db:
                db.execute("BEGIN")
                # This fresh, read-only transaction is the lifetime of the memo.
                # An origin with a different scope or digest must pass its own check.
                projects, checked, documents = {}, {}, set()
                turns = {}
                for tid, docs, refs in rows:
                    try:
                        for origin in docs:
                            key = (origin['document_id'], origin.get('source_scope'), origin['raw_body_sha256'])
                            if key not in documents:
                                require_active(_document_access(db, origin))
                                documents.add(key)
                        if refs:
                            _check_refs(db, path, tid, refs, projects, checked=checked, turns=turns)
                    except ProjectAssetUnavailable:
                        result.pop(tid, None)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            for tid, _, _ in rows:
                result.pop(tid, None)
