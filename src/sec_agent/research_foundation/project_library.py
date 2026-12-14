"""Owner-bound project organization and document copies on existing SQLite/parser.

Literal matches take priority. Related candidates use the knowledge library's query planner.
Projects do not grant access to native research threads or promote source truth.
"""
import json
import os
from uuid import UUID, uuid5, NAMESPACE_URL

from .task_attachments import TaskAttachmentStore
from .project_asset_access import access_state


class ProjectConflict(ValueError):
    pass


def project_scope_id(owner, project_id):
    """Storage namespace only. Callers must first check the owner's project index."""
    return str(uuid5(NAMESPACE_URL, json.dumps(['fin-project', owner, str(UUID(str(project_id)))])))


class ProjectLibrary:
    def __init__(self, root):
        max_files = int(os.environ.get('FINSIGHT_PROJECT_MAX_VERSIONS', '2000'))
        max_bytes = int(os.environ.get('FINSIGHT_PROJECT_MAX_BYTES', str(2 * 1024**3)))
        if not 1 <= max_files <= 10000 or not 20 * 1024**2 <= max_bytes <= 1024**4:
            raise ValueError('invalid_project_storage_limits')
        self.documents = TaskAttachmentStore(root, max_files=max_files, max_bytes=max_bytes)
        with self.documents.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            from .project_text_index import ensure_index
            ensure_index(db)
            db.execute("""CREATE TABLE IF NOT EXISTS intake_status(
                scope TEXT NOT NULL, job TEXT NOT NULL, stage TEXT NOT NULL,
                changed INTEGER NOT NULL, PRIMARY KEY(scope,job))""")
            db.execute('CREATE TABLE IF NOT EXISTS project_asset_access(scope TEXT,kind TEXT,asset TEXT,revoked INTEGER,updated_at TEXT DEFAULT CURRENT_TIMESTAMP)')
            db.execute('CREATE TABLE IF NOT EXISTS project_indexes(owner TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS project_access_lookup ON project_asset_access(scope,kind,asset)')

    def receive(self, scope, filename, body, *, revision=None):
        """Record observed phases only. Never retain failed file bytes or user names."""
        from uuid import uuid4
        job = uuid4().hex
        phase = "recognition"

        def update(stage):
            nonlocal phase
            with self.documents.connect() as db:
                db.execute("INSERT OR REPLACE INTO intake_status VALUES(?,?,?,unixepoch())",
                           (scope, job, stage))
                db.execute("DELETE FROM intake_status WHERE scope=? AND changed < unixepoch()-86400", (scope,))
            phase = stage

        update(phase)
        try:
            result = self.documents.add(scope, filename, body, revision=revision, progress=update)
        except Exception:
            update("failed_"+phase)
            raise
        try:
            with self.documents.connect() as db:
                db.execute("DELETE FROM intake_status WHERE scope=? AND job=?", (scope,job))
        except Exception:
            # The document transaction already committed. A stale progress
            # notice must not provoke an upload retry.
            import logging
            logging.getLogger(__name__).warning("intake status retirement failed")
        return result

    def intake(self, owner, project_id):
        """Read scoped receipts only. No OCR, embedding, reranking or network on a status GET."""
        scope = self.scope(owner, project_id)
        with self.documents.connect() as db:
            jobs = [dict(stage=phase,age=max(0,age)) for phase,age in db.execute(
                "SELECT stage,unixepoch()-changed FROM intake_status WHERE scope=? AND changed>=unixepoch()-86400 "
                "ORDER BY changed DESC,rowid DESC LIMIT 8",(scope,))]
            ids = [r[0] for r in db.execute("SELECT id FROM attachments WHERE thread=? ORDER BY rowid DESC LIMIT 10",(scope,))]
            entries = list(db.execute("SELECT a.id, i.id IS NOT NULL, EXISTS(SELECT 1 FROM project_text_index t "
                "WHERE t.object_id=a.id AND trim(t.text)<>'') FROM attachments a LEFT JOIN project_text_indexed i "
                "ON a.id=i.id WHERE a.thread=? ORDER BY a.rowid DESC LIMIT 10",(scope,)))
            indexed = {k: bool(mark and text) for k, mark, text in entries}
            saved = db.execute("SELECT 1 FROM sqlite_master WHERE name='research_text'").fetchone()
        docs = []
        for row in self.documents.list(scope,ids=ids) if ids else ():
            if row["access_status"]!="active":
                continue
            key=row["document_id"]
            docs.append(dict(name=row["name"],kind=row["kind"],at=row["created_at"],
                             sections=row["sections"],needs_vision=row["needs_vision"],
                             lexical=indexed.get(key,False),vector="local_only"))
        docs.sort(key=lambda r:r["at"],reverse=True)
        reports=[]
        if saved:
            from .research_archive import Archive
            book=Archive(self,owner,project_id)
            directory=book.path.parent/"report-search"/book.s
            try:
                policy=json.loads((directory/"approved.json").read_text(encoding="utf8"))
            except (OSError,ValueError):
                policy={}
            page=book.page("documents","",limit=6,reusable=True,reports_only=True)
            for record in page["rows"]:
                info=dict(name=record["title"],at=record["at"],kind="report",vector="local_only")
                try:
                    key=record["key"]
                    row=book.detail(key,cutoff=None)
                    if not row["allowed"]:
                        continue
                    with self.documents.connect() as db:
                        info["lexical"]=bool(db.execute("SELECT 1 FROM project_text_index WHERE object_id=? LIMIT 1",
                            ("archive:"+book.s+":"+key,)).fetchone())
                    if isinstance(policy,dict) and policy.get("allow_body") is True and key in policy.get("windows",{}):
                        info.update(report_readiness(directory,book.s,key,row,policy))
                except (OSError,ValueError,LookupError,TypeError):
                    info.update(vector="unconfirmed")
                reports.append(info)
        return dict(jobs=jobs,documents=docs,reports=reports)

    def usage(self, owner, project_id):
        scope = self.scope(owner, project_id)
        with self.documents.connect() as db:
            count, size = db.execute('SELECT count(*),coalesce(sum(s.bytes),0) FROM attachments a '
                                    'JOIN attachment_summaries s ON s.object_id=a.id WHERE a.thread=?', (scope,)).fetchone()
        return {'versions':count, 'original_bytes':size, 'max_versions':self.documents.max_files,
                'max_original_bytes':self.documents.max_bytes, 'automatic_history_deletion':False}

    def set_access(self, owner, project, kind, asset, revoked):
        scope = self.scope(owner, project)
        with self.documents.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if kind == 'document':
                exists = db.execute('SELECT 1 FROM attachments WHERE thread=? AND id=?', (scope, asset)).fetchone()
            elif kind == 'sec':
                exists = db.execute('SELECT 1 FROM project_sec_versions WHERE scope=? AND version=?', (scope, asset)).fetchone()
            else:
                raise KeyError('asset_kind_invalid')
            if not exists:
                raise KeyError('asset_not_in_project')
            state = 'revoked' if revoked else 'active'
            if access_state(db, scope, kind, asset) != state:
                db.execute('INSERT INTO project_asset_access(scope,kind,asset,revoked) VALUES(?,?,?,?)', (scope, kind, asset, int(revoked)))
        return {'access_status': state}

    def index(self, owner):
        with self.documents.connect() as db:
            row=db.execute('SELECT revision,body FROM project_indexes WHERE owner=?',(owner,)).fetchone()
        return {'revision':row['revision'],**json.loads(row['body'])} if row else {
            'revision':0,'projects':[],'assignments':{},'pinned':[]}

    def save(self, owner, revision, body):
        with self.documents.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT revision,body FROM project_indexes WHERE owner=?',(owner,)).fetchone()
            if (row['revision'] if row else 0) != revision:
                raise ProjectConflict('项目已在其他窗口更新，请重新载入后再整理。')
            old=json.loads(row['body']) if row else {'projects':[]}
            # Older clients only send id/name. Preserve additive project settings.
            previous={p['id']:p for p in old['projects']}
            body={**body,'projects':[{**previous.get(p['id'],{}),**p} for p in body['projects']]}
            if {p['id'] for p in old['projects']} - {p['id'] for p in body['projects']}:
                raise ProjectConflict('本切片保留已有项目及资料，不支持移除项目。')
            from .project_work import preserve_goals
            preserve_goals(db, owner, old['projects'], body['projects'])
            db.execute('INSERT INTO project_indexes VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET revision=excluded.revision,body=excluded.body',
                       (owner,revision+1,json.dumps(body,ensure_ascii=False)))
        return {'revision':revision+1,**body}

    def scope(self, owner, project_id):
        project_id=str(UUID(str(project_id)))
        if not any(p['id']==project_id for p in self.index(owner)['projects']):
            raise KeyError('项目不存在')
        # Separate owner/project namespace, even if two owners choose the same UUID.
        return project_scope_id(owner, project_id)

    def search(self, owner, project_id, query='', offset=0, limit=50):
        scope=self.scope(owner,project_id)
        from .project_asset_versions import document_versions
        if not 0 <= offset or not 1 <= limit <= 100:
            raise ValueError('invalid_project_page')
        # Keep exact Unicode substring semantics. Only search requests inspect text;
        # browsing uses summaries and only a bounded result page is materialized.
        candidates = None
        if len(query.casefold()) >= 3:
            with self.documents.connect() as db:
                candidates = [r[0] for r in db.execute('SELECT id FROM attachments WHERE thread=? AND id IN '
                    '(SELECT object_id FROM project_text_index WHERE project_text_index MATCH ?)',
                    (scope,'"'+query.casefold().replace('"','""')+'"'))]
        active = [r['document_id'] for r in self.documents.list(scope,ids=candidates) if r['access_status']=='active'] if query else []
        with self.documents.connect() as db:
            db.create_function('casefold', 1, lambda value: (value or '').casefold(), deterministic=True)
            db.execute('BEGIN')
            if query:
                db.execute('CREATE TEMP TABLE searchable_ids(id TEXT PRIMARY KEY)')
                db.executemany('INSERT INTO searchable_ids VALUES(?)', [(i,) for i in active])
            clause = " AND (instr(casefold(name),?)>0 OR (id IN (SELECT id FROM searchable_ids) AND EXISTS(SELECT 1 FROM json_each(pages) WHERE instr(casefold(json_extract(value,'$.text')),?)>0)))" if query else ''
            args = (scope, query.casefold(), query.casefold()) if query else (scope,)
            if len(query.casefold()) >= 3:
                clause += ' AND id IN (SELECT object_id FROM project_text_index WHERE project_text_index MATCH ?)'
                args += ('"'+query.casefold().replace('"','""')+'"',)
            total = db.execute('SELECT count(*) FROM attachments WHERE thread=?'+clause, args).fetchone()[0]
            ids = [r[0] for r in db.execute('SELECT id FROM attachments WHERE thread=?'+clause+' ORDER BY rowid LIMIT ? OFFSET ?', (*args,limit,offset))]
        related={}
        if not total and (len(query.split())>=2 or len(query)>=4 and not query.isascii()):
            from .project_text_index import ranked
            allowed={r['document_id']:dict(title=r['name']) for r in self.documents.list(scope)
                     if r['access_status']=='active'}
            with self.documents.connect() as db:
                from .project_text_index import projection
                related=ranked(query,allowed,projection(db))
            ids=list(related)[offset:offset+limit]
            total=len(related)
        items=document_versions(self.documents,scope,ids=ids)
        if related:
            items=sorted(items,key=lambda r:ids.index(r['document_id']))
        result=[]
        for item in items:
            if item['access_status'] != 'active':
                if not query or query.casefold() in item['name'].casefold():
                    result.append({**item, 'excerpt': '', 'matched_sections': 0, 'text_status': item['access_status']})
                continue
            if not query:
                result.append({**item,'matched_sections':item['sections'],
                               'text_status':'needs_vision' if item['needs_vision'] else 'searchable',
                               'source_role':item.get('project_origin',{}).get('source_role','user_upload_unverified')})
                continue
            row=self.documents.get(scope,item['document_id'])
            sections=json.loads(row['pages'])
            matching=[s for s in sections if query.casefold() in s['text'].casefold()]
            title_match=query.casefold() in row['name'].casefold()
            if query and not matching and not title_match:
                lead=related.get(item['document_id'])
                if not lead:
                    continue
                matches=lead['matched_terms']
                matching=[s for s in sections if any(w in s['text'].casefold() for w in matches)]
                if not matching and not any(w in row['name'].casefold() for w in matches):
                    continue
                item={**item,**lead}
            chosen=matching or sections
            text=(chosen[0]['text'] if chosen else '')
            at=max(0,text.casefold().find(query.casefold())-100) if query else 0
            if item.get('matched_terms'):
                at=max(0,min((text.casefold().find(w) for w in item['matched_terms'] if w in text.casefold()),
                             default=0)-100)
            result.append({**item,'excerpt':text[at:at+600],'matched_sections':len(matching),
                           'text_status':'needs_vision' if item['needs_vision'] else 'searchable',
                           'source_role':row.get('project_origin', {}).get('source_role','user_upload_unverified')})
        # Keep upload IDs, counts and cursors separate from revocable archive keys.
        extra={}
        if query:
            with self.documents.connect() as db:
                available=db.execute("SELECT 1 FROM sqlite_master WHERE name='research_text'").fetchone()
            if available:
                from .research_archive import Archive
                reports=Archive(self,owner,project_id).page("documents",query,offset=offset,limit=limit,
                                                           reusable=True,reports_only=True)
                if reports["rows"]:
                    extra["saved_originals"]=reports
        return {**extra,'items':result,'query':query,'search_mode':'related' if related else 'saved_text_substring','search_index':'sqlite_fts5_trigram' if len(query.casefold())>=3 else 'scoped_scan','total':total,
                'offset':offset,'next_offset':offset+limit if offset+limit<total else None,
                'usage':self.usage(owner,project_id)}

    def assign_new_thread(self, owner, project_id, thread_id, *, active_only=False):
        """Merge a server-created thread without overwriting concurrent UI edits."""
        with self.documents.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT revision,body FROM project_indexes WHERE owner=?', (owner,)).fetchone()
            body = json.loads(row['body']) if row else {}
            if not any(p['id'] == str(project_id) and (not active_only or not p.get('archived')) for p in body.get('projects', [])):
                raise ValueError('project_not_found')
            current=body['assignments'].get(str(thread_id))
            if current==str(project_id):
                return
            if active_only and current:
                raise ValueError('project_assignment_changed')
            if not current and str(thread_id) not in body['assignments'] and len(body['assignments']) >= 1000:
                raise ValueError('project_assignment_limit_1000')
            body['assignments'][str(thread_id)] = str(project_id)
            db.execute('UPDATE project_indexes SET revision=?,body=? WHERE owner=?',
                       (row['revision'] + 1, json.dumps(body, ensure_ascii=False), owner))

    def detail(self, owner, project_id, document_id):
        row=self.documents.get(self.scope(owner,project_id),document_id)
        return {'document_id':row['id'],'name':row['name'],'digest':row['digest'],
                'sections':json.loads(row['pages']),'source_role':row.get('project_origin', {}).get('source_role','user_upload_unverified'),
                **({'project_origin':row['project_origin']} if row.get('project_origin') else {})}


def report_readiness(directory, scope, key, row, policy):
    """Report completion from a version-bound receipt, never infer from the presence of a key."""
    from hashlib import sha256
    grant=policy["windows"][key]
    sha=row["item"].get("project_text_sha256")
    if not sha or grant.get("sha")!=sha or sha not in policy.get("hashes",[]) or row["grade"]!="disclosure":
        return dict(vector="changed")
    if policy.get("allow_query") is not True:
        return dict(vector="disabled")
    from .project_text_index import active_report_index
    directory,model=active_report_index(directory,policy)
    receipt=directory/"body-readiness.json"
    if not receipt.is_file():
        return dict(vector="unconfirmed")
    data=json.loads(receipt.read_text(encoding="utf8"))
    fingerprint=sha256(json.dumps(grant,sort_keys=True).encode()).hexdigest()
    if data.get("embedding_model")!=model or data.get("rerank_model")!="qwen3-rerank":
        return dict(vector="changed")
    item=data.get("records",{}).get(key,{})
    if data.get("scope")!=scope or item.get("grant")!=fingerprint:
        return dict(vector="changed")
    if not (directory/"vectors"/"records-v1.sqlite").is_file():
        return dict(vector="missing")
    from .project_text_index import cached_vectors
    keys=item["keys"]
    if not keys or not isinstance(keys,list):
        return dict(vector="unconfirmed")
    import sqlite3
    try:
        ready=cached_vectors(directory,keys)
    except sqlite3.Error:
        return dict(vector="unconfirmed")
    return dict(vector="ready" if ready==len(keys) else "partial",ready=ready,
                planned=len(keys),whole=item.get("whole") is True)
