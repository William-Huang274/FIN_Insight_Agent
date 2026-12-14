"""Project-scoped maintenance. A decision and its ordinary document commit together."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from uuid import uuid4

from .ongoing_research import (PREFIX, Edition, Suggestion, calculate, decode, digest,
                               encode, portable, preview, wire)
from .project_asset_access import access_state, require_active, ProjectAssetUnavailable
from .project_asset_versions import register_revision
from .project_library import ProjectConflict


def now():
    return datetime.now(timezone.utc).isoformat()


class Collection:
    """Always constructed by the host after resolving an authenticated project."""
    def __init__(self, library, owner, project):
        self.store = library.documents
        self.project = str(project)
        self.owner = owner
        self.scope = library.scope(owner, project)
        with self.store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS research_editions(
                    scope TEXT, asset TEXT, version INTEGER, doc TEXT UNIQUE, title TEXT,
                    kind TEXT, saved TEXT, PRIMARY KEY(scope,asset,version));
                CREATE TABLE IF NOT EXISTS research_reviews(
                    scope TEXT, asset TEXT, id TEXT, body TEXT, origin TEXT, saved TEXT,
                    PRIMARY KEY(scope,asset,id));
                CREATE TABLE IF NOT EXISTS research_decisions(
                    scope TEXT, asset TEXT, id TEXT, item TEXT, choice TEXT, version INTEGER,
                    reason TEXT, saved TEXT, PRIMARY KEY(scope,asset,id,item));
                CREATE TABLE IF NOT EXISTS research_aliases(
                    scope TEXT, asset TEXT, alias TEXT, PRIMARY KEY(scope,asset,alias));
                CREATE TABLE IF NOT EXISTS research_books(
                    scope TEXT, digest TEXT, name TEXT, body BLOB, PRIMARY KEY(scope,digest));
                CREATE TABLE IF NOT EXISTS research_links(
                    scope TEXT, asset TEXT, version INTEGER, item TEXT, target TEXT,
                    target_version INTEGER, target_key TEXT, relation TEXT, condition TEXT);
                CREATE INDEX IF NOT EXISTS research_incoming ON research_links(scope,target);
            """)

    @contextmanager
    def transaction(self, write=False):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            if write:
                row = db.execute('SELECT body FROM project_indexes WHERE owner=?', (self.owner,)).fetchone()
                if not row or not any(p['id'] == self.project and not p.get('archived')
                                      for p in json.loads(row[0])['projects']):
                    raise ProjectConflict('项目不可写或已归档')
            yield db

    def _row(self, db, asset, version=None):
        row = db.execute('SELECT * FROM research_editions WHERE scope=? AND asset=? '
                         'AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1',
                         (self.scope, str(asset), version, version)).fetchone()
        if not row:
            raise KeyError('找不到该研究版本')
        require_active(access_state(db, self.scope, 'document', row['doc']))
        return row

    def _get(self, db, asset, version=None):
        row = self._row(db, asset, version)
        doc = db.execute('SELECT digest,body FROM attachments WHERE thread=? AND id=?',
                         (self.scope, row['doc'])).fetchone()
        if not doc or sha256(doc['body']).hexdigest() != doc['digest']:
            raise ProjectConflict('原件校验失败')
        edition = decode(doc['body'].decode())
        if str(edition.asset) != row['asset'] or edition.version != row['version']:
            raise ProjectConflict('版本身份不一致')
        first = db.execute('SELECT doc FROM research_editions WHERE scope=? AND asset=? AND version=1',
                           (self.scope, str(asset))).fetchone()
        ref = dict(project_id=self.project, kind='document', asset_id=first[0],
                   version_id=row['doc'], digest=doc['digest'])
        return edition, ref

    def _check_links(self, db, entries):
        for entry in entries.values():
            for link in entry.links:
                target, _ = self._get(db, link.asset, link.version)
                if link.key and link.key not in target.entries:
                    raise ValueError('所引版本没有这一项')

    def _save(self, db, edition):
        asset, v = str(edition.asset), edition.version
        self._check_links(db, edition.entries)
        doc = 'UPLOAD::' + uuid4().hex
        if v > 1:
            parent = self._row(db, asset)['doc']
            register_revision(db, self.scope, doc, dict(parent=parent, change_kind='correction',
                              note=edition.reason[:500]), research_edition=True)
        body = encode(edition)
        title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', edition.title)
        name = f'{PREFIX}{title} v{v}.txt'
        pages = [dict(page=None, heading=edition.title, text=body.decode(), needs_vision=False)]
        self.store.insert_document(db, self.scope, doc, name, 'document', body, pages)
        db.execute('INSERT INTO attachment_origins VALUES(?,?)', (doc, wire({
            'ongoing_research': {'asset': asset, 'version': v}, 'source_role': 'research_record'})))
        db.execute('INSERT INTO research_editions VALUES(?,?,?,?,?,?,?)',
                   (self.scope, asset, v, doc, edition.title, edition.kind, edition.saved_at))
        for key, entry in edition.entries.items():
            for link in entry.links:
                db.execute('INSERT INTO research_links VALUES(?,?,?,?,?,?,?,?,?)',
                           (self.scope, asset, v, key, str(link.asset), link.version,
                            link.key, link.relation, link.condition))
        return self._view(db, asset, v)

    def create(self, content, reason, *, book=None):
        with self.transaction(True) as db:
            workbook = None
            if book:
                name, data = book
                workbook = sha256(data).hexdigest()
                db.execute('INSERT OR IGNORE INTO research_books VALUES(?,?,?,?)',
                           (self.scope, workbook, name, data))
                size = db.execute('SELECT sum(length(body)) FROM research_books WHERE scope=?',
                                  (self.scope,)).fetchone()[0]
                if size > self.store.max_bytes:
                    raise ValueError('原表存储达到项目限额')
            return self._save(db, Edition(**content.model_dump(), asset=uuid4(), version=1,
                              saved_at=now(), reason=reason, origin='researcher',
                              results=calculate(content.entries), workbook=workbook))

    def workbook(self, asset, version):
        with self.transaction() as db:
            edition, _ = self._get(db, asset, version)
            row = db.execute('SELECT name,body FROM research_books WHERE scope=? AND digest=?',
                             (self.scope, edition.workbook)).fetchone()
            if not row or sha256(row['body']).hexdigest() != edition.workbook:
                raise KeyError('原表不可用')
            return edition, row['name'], row['body']

    def _view(self, db, asset, version=None):
        edition, ref = self._get(db, asset, version)
        data = edition.model_dump(mode='json')
        return dict(edition=data, ref=ref, digest=digest(data))

    def read(self, asset, version=None):
        with self.transaction() as db:
            return self._view(db, asset, version)

    def history(self, asset):
        with self.transaction() as db:
            rows = db.execute('SELECT doc,version,saved FROM research_editions WHERE scope=? AND asset=? '
                              'ORDER BY version DESC', (self.scope, str(asset)))
            return [dict(version=r['version'], saved_at=r['saved']) for r in rows
                    if access_state(db, self.scope, 'document', r['doc']) == 'active']

    def alias(self, asset, phrase, remove=False):
        with self.transaction(True) as db:
            self._row(db, asset)
            db.execute('DELETE FROM research_aliases WHERE scope=? AND asset=? AND alias=?' if remove
                       else 'INSERT OR IGNORE INTO research_aliases VALUES(?,?,?)',
                       (self.scope, str(asset), phrase))
        return {'saved': not remove}

    def search(self, query='', rank=None, limit=20):
        with self.transaction() as db:
            heads = db.execute('SELECT asset,max(version) FROM research_editions WHERE scope=? '
                               'GROUP BY asset ORDER BY max(saved) DESC', (self.scope,)).fetchall()
            rows, index = {}, {}
            for asset, v in heads:
                try:
                    e, _ = self._get(db, asset, v)
                except ProjectAssetUnavailable:
                    continue
                aliases = [r[0] for r in db.execute('SELECT alias FROM research_aliases WHERE scope=? AND asset=?',
                                                    (self.scope, asset))]
                index[asset] = '\n'.join([e.title, e.kind, *e.tags, *aliases,
                                          *(k + ' ' + x.text for k, x in e.entries.items())])
                rows[asset] = dict(asset=asset, version=v, title=e.title, kind=e.kind, tags=e.tags,
                                   saved_at=e.saved_at, aliases=aliases,
                                   reminders=[dict(key=k, date=x.review_on.isoformat(), text=x.text[:180])
                                              for k, x in e.entries.items() if x.review_on and x.state == 'open'])
        terms = query.casefold().split()
        hits = [a for a, text in index.items() if all(t in text.casefold() for t in terms)]
        method = 'literal'
        if rank and terms and index:
            extra = rank(query, index)
            hits.extend(a for a in extra if a in index and a not in hits)
            method = 'literal+reme_candidates'
        # Search returns pointers. Recheck access after a potentially slow ranker.
        with self.transaction() as db:
            items = []
            for asset in hits:
                try:
                    if self._row(db, asset)['version'] == rows[asset]['version']:
                        items.append(rows[asset])
                except ProjectAssetUnavailable:
                    continue
                if len(items) >= limit:
                    break
        return dict(method=method, items=items)

    def dependents(self, asset):
        with self.transaction() as db:
            current, _ = self._get(db, asset)
            rows = db.execute('SELECT * FROM research_links WHERE scope=? AND target=?',
                              (self.scope, str(asset)))
            result = []
            for row in rows:
                try:
                    if self._row(db, row['asset'])['version'] != row['version']:
                        continue
                    prior, _ = self._get(db, asset, row['target_version'])
                except ProjectAssetUnavailable:
                    continue
                key = row['target_key']
                changed = (prior.entries.get(key) != current.entries.get(key)
                           or prior.results.get(key) != current.results.get(key)) if key else prior.version != current.version
                result.append({k: row[k] for k in row.keys() if k != 'scope'} | {'needs_review': changed})
            return result

    def simulate(self, asset, revision):
        with self.transaction() as db:
            base, _ = self._get(db, asset, revision.base)
            entries, _, diff = preview(base, revision.changes)
            self._check_links(db, entries)
            return diff

    def _put(self, db, proposal, origin):
        asset = str(proposal.asset)
        base, _ = self._get(db, asset, proposal.base)
        if self._row(db, asset)['version'] != proposal.base or digest(base.model_dump(mode='json')) != proposal.base_digest:
            raise ProjectConflict('基线已变，请对照当前版本重新提出修改')
        entries, _, diff = preview(base, proposal.changes)
        self._check_links(db, entries)
        body = proposal.model_dump(mode='json')
        ident = digest([origin, body])
        db.execute('INSERT OR IGNORE INTO research_reviews VALUES(?,?,?,?,?,?)',
                   (self.scope, asset, ident, wire(body), origin, now()))
        return dict(id=ident, origin=origin, proposal=body, preview=diff)

    def propose(self, proposal: Suggestion, *, origin='imported_unverified'):
        with self.transaction(True) as db:
            return self._put(db, proposal, origin)

    def reviews(self, asset):
        with self.transaction() as db:
            current = self._row(db, asset)['version']
            result = []
            for row in db.execute('SELECT * FROM research_reviews WHERE scope=? AND asset=? ORDER BY saved DESC',
                                  (self.scope, str(asset))):
                proposal = json.loads(row['body'])
                choices = [dict(d) for d in db.execute(
                    'SELECT item,choice,version,reason,saved FROM research_decisions WHERE scope=? AND asset=? AND id=?',
                    (self.scope, str(asset), row['id']))]
                try:
                    base, _ = self._get(db, asset, proposal['base'])
                    for d in choices:
                        self._row(db, asset, d['version'])
                except ProjectAssetUnavailable:
                    continue
                pending = [c['key'] for c in proposal['changes'] if c['key'] not in {d['item'] for d in choices}]
                result.append(dict(id=row['id'], origin=row['origin'], proposal=proposal,
                                   decisions=choices, pending=pending, stale=current != base.version,
                                   saved_at=row['saved']))
            return result

    def _decide(self, db, asset, ident, decision, *, commit):
        base, _ = self._get(db, asset)
        if base.version != decision.expected_version:
            raise ProjectConflict('当前版本已变，请重新核对')
        row = db.execute('SELECT body,origin FROM research_reviews WHERE scope=? AND asset=? AND id=?',
                         (self.scope, str(asset), ident)).fetchone()
        if not row:
            raise KeyError('建议不存在')
        proposal = Suggestion.model_validate_json(row['body'])
        self._get(db, asset, proposal.base)
        choices = {k: 'accept' for k in decision.accept} | {k: 'reject' for k in decision.reject}
        done = {r[0] for r in db.execute('SELECT item FROM research_decisions WHERE scope=? AND asset=? AND id=?',
                                         (self.scope, str(asset), ident))}
        if choices.keys() & done or choices.keys() - {c.key for c in proposal.changes}:
            raise ProjectConflict('所选项已处置或不属于此建议')
        if decision.accept and proposal.base != base.version:
            raise ProjectConflict('剩余建议来自旧版，请在当前版本重新试算并提出')
        changes = [c for c in proposal.changes if c.key in decision.accept]
        entries, results, diff = preview(base, changes)
        self._check_links(db, entries)
        if not commit:
            return diff
        saved = now()
        if changes:
            updated = base.model_copy(update=dict(entries=entries, results=results, version=base.version+1,
                                      changes={c.key:c.why for c in changes}, saved_at=saved, reason=decision.reason,
                                      origin='researcher' if row['origin']=='researcher' else 'researcher_decision'))
            result = self._save(db, updated)
        else:
            result = self._view(db, asset)
        for k, choice in choices.items():
            db.execute('INSERT INTO research_decisions VALUES(?,?,?,?,?,?,?,?)',
                       (self.scope, str(asset), ident, k, choice, result['edition']['version'], decision.reason, saved))
        return result

    def decide(self, asset, ident, decision, *, commit):
        with self.transaction(commit) as db:
            return self._decide(db, asset, ident, decision, commit=commit)

    def edit(self, asset, revision, reason):
        from .ongoing_research import Decision
        with self.transaction(True) as db:
            base, _ = self._get(db, asset, revision.base)
            p = Suggestion.model_validate(portable(base, revision)['proposal'])
            receipt = self._put(db, p, 'researcher')
            choice = Decision(accept=[c.key for c in revision.changes], reason=reason, expected_version=revision.base)
            return self._decide(db, asset, receipt['id'], choice, commit=True)


def record_task_proposal(path, origin, thread, body):
    """Write back only to the host-bound original. An old task may still
    suggest a change against its old base, but cannot adopt or retarget it."""
    from contextlib import closing
    import sqlite3
    scope = origin['source_scope']
    proposal = Suggestion.model_validate(body)
    author = 'task:' + thread
    ident = digest([author, body])
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=15)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        doc = origin['document_id']
        require_active(access_state(db, scope, 'document', doc))
        row = db.execute('SELECT a.body,a.digest FROM research_editions e JOIN attachments a '
                         'ON a.id=e.doc AND a.thread=e.scope WHERE e.scope=? AND e.doc=? '
                         'AND e.asset=? AND e.version=?',
                         (scope, doc, str(proposal.asset), proposal.base)).fetchone()
        if (not row or sha256(row[0]).hexdigest() != row[1] or row[1] != origin['raw_body_sha256']
                or digest(decode(row[0].decode()).model_dump(mode='json')) != proposal.base_digest):
            raise ProjectConflict('任务材料与项目版本不一致')
        db.execute('INSERT OR IGNORE INTO research_reviews VALUES(?,?,?,?,?,?)',
                   (scope, str(proposal.asset), ident, wire(body), author, now()))
    return ident
