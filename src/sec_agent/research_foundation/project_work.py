"""Personal project decisions. Store locators, never a second copy of private transcripts."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


class Conflict(ValueError):
    pass


class Unavailable(ValueError):
    pass


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def readonly(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=15))


def exists(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def index(db, owner):
    row = (db.execute('SELECT body FROM project_indexes WHERE owner=?', (owner,)).fetchone()
           if exists(db, 'project_indexes') else None)
    return json.loads(row[0]) if row else {}


def assigned(path, owner, thread):
    if not path or not Path(path).is_file():
        return None
    with readonly(path) as db:
        return (index(db, owner).get('assignments') or {}).get(str(thread)) or None


def project(db, owner, pid, *, write=False):
    data = index(db, owner)
    match = next((p for p in data.get('projects', []) if p['id'] == pid), None)
    if not match or not owner:
        raise Unavailable()
    if write and match.get('archived'):
        raise Conflict('归档项目仅可查看。')
    return match, data.get('assignments', {})


def _init(db):
    db.execute('CREATE TABLE IF NOT EXISTS project_work_log (owner TEXT NOT NULL, project TEXT NOT NULL, '
               'id TEXT NOT NULL, revision INTEGER NOT NULL, action TEXT NOT NULL, at TEXT NOT NULL, '
               'body TEXT NOT NULL, PRIMARY KEY(owner,project,id,revision))')


def _append(db, owner, pid, ident, rev, action, body):
    db.execute('INSERT INTO project_work_log VALUES (?,?,?,?,?,?,?)',
               (owner, pid, ident, rev, action, body['updated_at'], json.dumps(body, ensure_ascii=False)))


def preserve_goals(db, owner, before, after):
    """Keep the earliest observed brief even if the ordinary project editor later renames it."""
    _init(db)
    prior = {p['id']: p for p in before}
    for row in after:
        old = prior.get(row['id'])
        _baseline(db, owner, old or row, 'observed' if old else 'created')


def _baseline(db, owner, row, mode='observed'):
    if not db.execute('SELECT 1 FROM project_work_log WHERE owner=? AND project=? AND id=?',
                      (owner, row['id'], 'goal')).fetchone():
        _append(db, owner, row['id'], 'goal', 0, 'baseline',
                dict(text=row.get('description') or row['name'], name=row['name'],
                     reason='', updated_at=now(), mode=mode))


def _latest(db, owner, pid, ident):
    if not exists(db, 'project_work_log'):
        return None
    row = db.execute('SELECT body,action FROM project_work_log WHERE owner=? AND project=? AND id=? '
                     'ORDER BY revision DESC LIMIT 1', (owner, pid, ident)).fetchone()
    return json.loads(row[0]) if row and row[1] != 'remove' else None


def snapshot(path, owner, pid):
    with readonly(path) as db:
        db.execute('BEGIN')
        return snapshot_in(db, owner, pid)


def snapshot_in(db, owner, pid):
    """Read the project and its selections in the caller's existing transaction."""
    info, assignments = project(db, owner, pid)
    events, items, goals, curated = [], {}, [], {}
    if exists(db, 'project_work_log'):
        for ident, rev, action, at, raw in db.execute(
                'SELECT id,revision,action,at,body FROM project_work_log '
                'WHERE owner=? AND project=? ORDER BY rowid', (owner, pid)):
            body = json.loads(raw)
            if ident == 'goal':
                goals.append(dict(text=body['text'], at=at, reason=body['reason'],
                                  mode=body.get('mode', 'user'), revision=rev))
            elif action == 'remove':
                items.pop(ident, None)
            else:
                items[ident] = body
                curated.setdefault(body['thread_id'],set()).update(body.get('covered_turns',[]))
            if action != 'baseline':
                events.append(dict(id=ident, action=action, at=at, revision=rev,
                                   title=body.get('title', body.get('text', '')),
                                   reason=body.get('reason', body.get('note', '')),
                                   **{k: body[k] for k in ('tags','tracking','adopted','important','recall') if k in body}))
    if not goals:
        goals.append(dict(text=info.get('description') or info['name'], at=None, reason='',
                          mode='observed', revision=0))
    return dict(project=info, assignments=assignments, items=items, goals=goals,curated=curated,
                original_goal=goals[0]['text'], current_goal=goals[-1]['text'],
                revision=goals[-1]['revision'], events=events[::-1])


def edit(library, owner, pid, action, changes, *, ident=None, revision=None):
    with library.documents.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        info, assignments = project(db, owner, pid, write=True)
        _init(db)
        _baseline(db, owner, info)
        stamp = now()
        if action == 'goal':
            ident = 'goal'
        if action == 'create':
            ident, old, revision = str(uuid4()), dict(created_at=stamp, epoch=1), 0
        else:
            old = _latest(db, owner, pid, ident)
            if not old:
                raise Unavailable()
            if revision != old.get('revision', 0):
                raise Conflict('其他窗口已修改这条记录，请刷新后再整理。')
        body = dict(old, **changes, id=ident, revision=revision+1, updated_at=stamp)
        if ident == 'goal':
            body['mode']='user'
        else:
            if assignments.get(body['thread_id']) not in (None, '', pid):
                raise Conflict('原会话的归属已变化。')
            if old.get('recall') and not body['recall']:
                body['epoch'] += 1
        _append(db, owner, pid, ident, revision+1, action, body if action != 'remove' else {'updated_at':stamp})
        return body


def selection_active(path, dep, caller):
    """A removed or disabled selection cannot continue via a downstream checkpoint."""
    with readonly(path) as db:
        db.execute('BEGIN')
        return selection_in(db,dep,caller)


def _excluded_turns(db, owner, pid):
    """Build the latest opt-out index for this project in the current read."""
    blocked = {}
    if exists(db, 'project_work_log'):
        for raw, in db.execute(
                'SELECT body FROM project_work_log WHERE owner=? AND project=? AND id!=? AND rowid IN '
                '(SELECT MAX(rowid) FROM project_work_log WHERE owner=? AND project=? GROUP BY id)',
                (owner, pid, 'goal', owner, pid)):
            row = json.loads(raw)
            if not row.get('recall'):
                blocked.setdefault(row.get('thread_id'), set()).update(row.get('covered_turns', []))
    return blocked


def selection_in(db, dep, caller, project_info=None, *, turns=None):
    owner, pid = dep['owner'], dep['scope_project']
    info, assignments = project_info or project(db, owner, pid)
    if (info.get('archived') or assignments.get(str(caller))!=pid
            or assignments.get(dep['source_thread']) not in (None, '', pid)):
        return False
    if dep['asset_kind']=='project_turn':
        if assignments.get(dep['source_thread'])!=pid:
            return False
        # Previously read turns keep their original permission when a label
        # is added. An explicit opt-out prevents carrying them forward.
        if turns is None:
            turns = {}
        scope = owner, pid
        if scope not in turns:
            turns[scope] = _excluded_turns(db, owner, pid)
        blocked = turns[scope].get(dep['source_thread'], set())
        return blocked.isdisjoint(dep['keys'])
    item = _latest(db, owner, pid, dep['item'])
    return bool(item and item['recall'] and item['epoch'] == dep['epoch']
                and item['thread_id'] == dep['source_thread'])


def dependency(owner, pid, item):
    return dict(asset_kind='project_selection', owner=owner, scope_project=pid,
                source_thread=item['thread_id'], item=item['id'], epoch=item['epoch'])
