"""Project-local immutable observations with per-use provenance and revocable reuse.

Only host receipts enter this store. Search hits, unverified prose and independent
scenarios never become issuer facts. Original bytes and read windows are distinct.
"""

from hashlib import sha256
import json
import zlib
from urllib.parse import urlsplit
from . import project_work as work, financial_register as fin
from .project_library import project_scope_id
from .source_bound_calculator import source_items_from_tool
from .period_calculations import table_fields


def dump(x):
    return json.dumps(
        x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(b):
    return sha256(b).hexdigest()


def identity(row):
    return digest(dump(row).encode())


def describe_source(row):
    """Prefer captured intent. A topic inferred from a passage is not the user's intent."""
    item = row["item"]
    reason = str(item.get("context") or item.get("rationale") or "").strip()
    text = " ".join(str(v or "") for v in (row.get("title"), item.get("passage"),
                    item.get("metric_id"), item.get("section"))).casefold()
    topics = [
        ("租赁与交付", ("lease", "rent commencement", "交付", "租赁")),
        ("担保责任", ("guarantee", "backstop", "兜底", "credit support")),
        ("设备投入", ("capital expenditure", "property and equipment", "capex", "购建")),
        ("回款与现金流", ("cash flow", "operating activities", "receivable", "现金流")),
        ("合同义务", ("commitment", "contract", "purchase obligation", "合同")),
        ("收入与利润", ("revenue", "operating income", "营业收入", "利润")),
        ("融资与偿债", ("borrowings", "debt", "repayment", "贷款")),
    ]
    hits = [topic for topic, words in topics if any(w in text for w in words)]
    tags = list(dict.fromkeys(str(v)[:40] for v in (row.get("issuer"), item.get("form"), *hits) if v))
    if reason:
        return reason[:1200], tags[:10]
    if row.get("sid", "").startswith("FILE::"):
        return "取数依据 · 核对监管原表的科目、期间与单位", tags[:10]
    if hits:
        return "用途待确认 · 原文涉及" + "、".join(hits[:3]), tags[:10]
    return "用途待确认 · 请对照原会话", tags[:10]


def schema(db):
    for sql in (
        "CREATE TABLE IF NOT EXISTS research_records(s TEXT,k TEXT,kind TEXT,title TEXT,sid TEXT,at TEXT,policy TEXT,body TEXT,PRIMARY KEY(s,k))",
        "CREATE INDEX IF NOT EXISTS research_sid ON research_records(s,sid)",
        "CREATE INDEX IF NOT EXISTS research_capture_lookup ON research_records(s,json_extract(body,'$.item.source_locator.capture_receipt_digest'))",
        "CREATE INDEX IF NOT EXISTS research_page ON research_records(s,kind,at,k)",
        "CREATE TABLE IF NOT EXISTS research_series(s TEXT,series TEXT,k TEXT,PRIMARY KEY(s,series,k))",
        "CREATE TABLE IF NOT EXISTS research_uses(s TEXT,k TEXT,tid TEXT,run TEXT,call TEXT,at TEXT,PRIMARY KEY(s,k,tid,run,call))",
        "CREATE INDEX IF NOT EXISTS research_thread ON research_uses(s,tid,run,k)",
        "CREATE TABLE IF NOT EXISTS research_permissions(s TEXT,k TEXT,allowed INTEGER,at TEXT)",
        "CREATE INDEX IF NOT EXISTS research_grant ON research_permissions(s,k)",
        "CREATE TABLE IF NOT EXISTS archive_descriptions(s TEXT,k TEXT,purpose TEXT,tags TEXT,actor TEXT,at TEXT)",
        "CREATE INDEX IF NOT EXISTS archive_description_lookup ON archive_descriptions(s,k)",
        "CREATE TABLE IF NOT EXISTS research_text(s TEXT,sha TEXT,pages BLOB,PRIMARY KEY(s,sha))",
        "CREATE TABLE IF NOT EXISTS research_report_bindings(s TEXT,tid TEXT,run TEXT,doc TEXT,k TEXT,PRIMARY KEY(s,tid,run,doc))",
        "CREATE TABLE IF NOT EXISTS research_files(s TEXT,hash TEXT,bytes BLOB,PRIMARY KEY(s,hash))",
    ):
        db.execute(sql)


def visible_url(x):
    try:
        p = urlsplit(str(x))
        return (
            p.scheme == "https"
            and bool(p.hostname)
            and not p.username
            and not p.password
        )
    except ValueError:
        return False


def archive_link(pid, key, kind):
    return f"/workspace/projects?project={pid}&view={'library' if kind == 'document' else 'database'}&record={key}"


class Archive:
    def __init__(self, lib, owner, pid):
        self.lib, self.owner, self.pid = lib, owner, str(pid)
        self.path = lib.documents.path
        self.s = project_scope_id(owner, self.pid)
        with lib.documents.connect() as db:
            schema(db)

    def context(self, db, write=False):
        project, assigned = work.project(db, self.owner, self.pid, write=write)
        return dict(assigned=assigned, cache={}, verified_files={}, active=not project.get("archived"))

    def _verify_file(self, db, file, ctx):
        # Only share verification inside this database snapshot. Never cache
        # a permission or an attachment body across owners or transactions.
        sha = file["hash"]
        checked = ctx.setdefault("verified_files", {})
        if sha not in checked:
            data = db.execute(
                "SELECT bytes FROM research_files WHERE s=? AND hash=?", (self.s, sha)
            ).fetchone()
            if not data or not isinstance(data[0], bytes) or digest(data[0]) != sha:
                raise work.Unavailable()
            checked[sha] = len(data[0])
        if file.get("size", checked[sha]) != checked[sha]:
            raise work.Unavailable()

    def _store_file(self, db, sha, raw, *, existing=False):
        """Share verified bytes inside this scope only. Records and grants stay separate."""
        stored = db.execute(
            "SELECT bytes FROM research_files WHERE s=? AND hash=?", (self.s, sha)
        ).fetchone()
        if stored is not None:
            if stored[0] != raw:
                raise work.Unavailable()
            return False
        if existing:
            raise work.Unavailable()
        db.execute("INSERT INTO research_files VALUES(?,?,?)", (self.s, sha, raw))
        return True

    def inspect(self, db, key, ctx, stack=()):
        if key in ctx["cache"]:
            return ctx["cache"][key]
        if key in stack or len(stack) > 128:
            raise work.Unavailable()
        saved = db.execute(
            "SELECT body,at FROM research_records WHERE s=? AND k=?", (self.s, key)
        ).fetchone()
        if not saved or digest(saved[0].encode()) != key:
            raise work.Unavailable()
        row = json.loads(saved[0])
        origin = row["item"].get("project_origin")
        if origin:
            from .project_asset_access import access_state

            if (
                origin.get("project_id") != self.pid
                or origin.get("source_scope") != self.s
                or not origin.get("sec_version")
                or access_state(db, self.s, "sec", origin["sec_version"]) != "active"
            ):
                raise work.Unavailable()
        uses = [
            dict(thread=t, run=r, at=a)
            for t, r, a in db.execute(
                "SELECT tid,run,max(at) FROM research_uses WHERE s=? AND k=? GROUP BY tid,run ORDER BY 3 DESC",
                (self.s, key),
            )
            if ctx["assigned"].get(t) == self.pid
        ]
        if not uses:
            raise work.Unavailable()
        if row.get("file") and not ctx.get("revoke_only"):
            self._verify_file(db, row["file"], ctx)
        pin = row.get("pin")
        if pin and not fin.authorized(
            db,
            self.path,
            dict(
                owner=self.owner,
                scope_project=self.pid,
                field=pin["id"],
                revision=pin["revision"],
            ),
        ):
            raise work.Unavailable()
        parents = [self.inspect(db, k, ctx, stack + (key,)) for k in row["parents"]]
        grant = db.execute(
            "SELECT allowed FROM research_permissions WHERE s=? AND k=? ORDER BY rowid DESC LIMIT 1",
            (self.s, key),
        ).fetchone()
        permitted = bool(grant[0]) if grant else row["policy"] == "auto"
        allowed = bool(
            ctx["active"]
            and not ctx.get("revoke_only")
            and permitted
            and row["policy"] != "blocked"
            and all(x["allowed"] for x in parents)
        )
        row.update(
            key=key,
            at=saved[1],
            uses=uses,
            allowed=allowed,
            permitted=permitted,
            url=archive_link(self.pid, key, row["kind"]),
        )
        description = db.execute("SELECT purpose,tags FROM archive_descriptions WHERE s=? AND k=? ORDER BY rowid DESC LIMIT 1",(self.s,key)).fetchone()
        row["purpose"] = description[0] if description else ""
        row["tags"] = json.loads(description[1]) if description else []
        ctx["cache"][key] = row
        return row

    @classmethod
    def authorized(cls, db, path, owner, pid, key):
        self = object.__new__(cls)
        self.owner, self.pid, self.path, self.s = (
            owner,
            pid,
            path,
            project_scope_id(owner, pid),
        )
        try:
            return self.inspect(db, key, self.context(db))["allowed"]
        except (work.Unavailable, work.Conflict, KeyError, ValueError):
            return False

    @staticmethod
    def summary(row):
        return {
            k: row[k]
            for k in (
                "key",
                "kind",
                "title",
                "period",
                "unit",
                "value",
                "grade",
                "url",
                "at",
                "allowed",
                "permitted",
                "policy",
                "file",
                "issuer",
                "purpose",
                "tags",
                "publication",
                "origin",
            )
        }

    def page(
        self,
        group="",
        q="",
        tid="",
        run="",
        offset=0,
        limit=32,
        reusable=False,
        grade="",
        cutoff=None,
        reports_only=False,
    ):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN")
            ctx = self.context(db)
            sql = "SELECT k FROM research_records WHERE s=?"
            args = [self.s]
            if group:
                sql += (
                    " AND kind "
                    + ("=" if group == "documents" else "!=")
                    + " 'document'"
                )
            report = "json_extract(body,'$.item.project_text_sha256')"
            if reports_only:
                sql += f" AND {report} IS NOT NULL"
            natural = bool(q and q.strip() and reusable and group in ("", "documents") and not tid and not run)
            if q:
                sql += """ AND (instr(lower(title||' '||sid||' '||coalesce(json_extract(body,'$.issuer'),'')
                  ||' '||coalesce(json_extract(body,'$.period'),'')||' '||coalesce(json_extract(body,'$.origin'),'')
                  ||' '||coalesce((SELECT purpose||' '||tags FROM archive_descriptions a
                    WHERE a.s=research_records.s AND a.k=research_records.k ORDER BY a.rowid DESC LIMIT 1),'')),lower(?))>0"""
                args.append(q)
                # Use the existing project FTS index as a candidate filter only.
                sql += f" OR {report} IS NOT NULL AND 'archive:'||s||':'||k IN (SELECT object_id FROM project_text_index WHERE "
                if len(q.casefold())>=3:
                    sql += "project_text_index MATCH ? AND "
                    args.append('"'+q.casefold().replace('"','""')+'"')
                sql += "(instr(text,?)>0 OR instr(name,?)>0)))"
                args.extend([q.casefold(),q.casefold()])
            if grade:
                sql += " AND json_extract(body,'$.grade')=?"
                args.append(grade)
            if tid or run:
                sql += " AND k IN (SELECT k FROM research_uses WHERE s=?"
                args.append(self.s)
                if tid:
                    if ctx["assigned"].get(tid) != self.pid:
                        raise work.Unavailable()
                    sql += " AND tid=?"
                    args.append(tid)
                if run:
                    sql += " AND run=?"
                    args.append(run)
                sql += ")"
            found = []
            if natural:
                from .project_text_index import ranked
                # Only complete, currently reusable documents may participate
                # in alias inference, term frequencies and ranking.
                eligible = {}
                for (key,) in db.execute("SELECT k FROM research_records WHERE s=? AND "+report+
                                         " IS NOT NULL ORDER BY at DESC,k",(self.s,)):
                    try:
                        row=self.inspect(db,key,ctx)
                    except (work.Unavailable, work.Conflict):
                        continue
                    if (row["allowed"] and (not grade or row["grade"]==grade)
                            and (not cutoff or row["at"][:10]<=str(cutoff))):
                        eligible[key]=row
                from .project_text_index import projection
                from .project_text_index import public_names, report_cards, rerank_reports
                root=self.path.parent/'report-search'
                names=public_names(root,eligible)
                selected=[]
                ranked_rows=ranked(q,eligible,projection(db,"archive:"+self.s+":"),
                                   names=names,projection_ids=selected)
                config=root/self.s/'approved.json'
                if selected and config.is_file():
                    try:
                        policy=json.loads(config.read_text(encoding='utf8'))
                    except (OSError, ValueError):
                        policy=None
                    if (isinstance(policy,dict) and policy.get('allow_query') is True
                            and isinstance(policy.get('hashes'),list)):
                        cards=report_cards({k:eligible[k] for k in selected},names,policy['hashes'])
                        windows=policy.get('windows',{}) if policy.get('allow_body') is True else {}
                        use_body=isinstance(windows,dict) and any(c['node_id'] in windows for c in cards)
                        if use_body or sum(c['node_id'] in ranked_rows for c in cards)>1:
                            # Never block an archive writer during network I/O.
                            db.rollback()
                            try:
                                from .project_text_index import active_report_index, once_per_batch, rank_report_sections
                                selected_index=active_report_index(root/self.s,policy) if use_body else None
                                def rerank():
                                    if use_body:
                                        return rank_report_sections(self,q,cards,windows,ranked_rows,cutoff,selected=selected_index)
                                    return rerank_reports(root,self.s,q,cards,ranked_rows)
                                lookup=(str(root),self.s,str(cutoff),q,tuple(eligible),selected_index,
                                        json.dumps([policy,cards,ranked_rows],sort_keys=True))
                                ranked_rows=once_per_batch(lookup,rerank)
                            except Exception:
                                ranked_rows={k:dict(v,retrieval_mode="lexical_fallback")
                                             for k,v in ranked_rows.items()}
                            finally:
                                db.execute("BEGIN")
                            ctx=self.context(db)
                            try:
                                same_policy=json.loads(config.read_text(encoding='utf8'))==policy
                            except (OSError,ValueError):
                                same_policy=False
                            if not same_policy:
                                ranked_rows={}
                            checked={}
                            for k in ranked_rows:
                                try:
                                    fresh=self.inspect(db,k,ctx)
                                except (work.Unavailable,work.Conflict):
                                    continue
                                if fresh["allowed"] and fresh.get("item")==eligible[k].get("item") and (
                                    not grade or fresh["grade"]==grade) and (not cutoff or fresh["at"][:10]<=str(cutoff)):
                                    checked[k]=fresh
                            eligible=checked
                            ranked_rows={k:v for k,v in ranked_rows.items() if k in checked}
                found.extend(dict(self.summary(eligible[k]),**match) for k,match in ranked_rows.items())
                sql+=" AND "+report+" IS NULL"
            for (key,) in db.execute(sql + " ORDER BY at DESC,k", args):
                try:
                    row = self.inspect(db, key, ctx)
                except (work.Unavailable, work.Conflict):
                    continue
                if (
                    reusable
                    and not row["allowed"]
                    or cutoff
                    and row["at"][:10] > str(cutoff)
                ):
                    continue
                found.append(self.summary(row))
                if len(found) > offset + limit:
                    break
            return dict(
                rows=found[offset : offset + limit],
                next_offset=offset + limit if len(found) > offset + limit else None,
            )

    def report_text(self,key,cutoff=None):
        """Read only an authorized, cutoff-eligible record. Never trust index snippets."""
        with self.lib.documents.connect() as db:
            db.execute("BEGIN")
            ctx=self.context(db)
            row=self.inspect(db,key,ctx)
            self._reopened(row,ctx,cutoff)
            sha=row["item"].get("project_text_sha256")
            saved=db.execute("SELECT pages FROM research_text WHERE s=? AND sha=?",(self.s,sha)).fetchone()
            if not saved or not row["file"]:
                raise work.Unavailable()
            try:
                stream=zlib.decompressobj()
                raw=stream.decompress(saved[0],100_000_000)
                if not stream.eof or stream.unused_data or digest(raw)!=sha:
                    raise work.Unavailable()
                return row,json.loads(raw)
            except (zlib.error,ValueError,TypeError) as exc:
                raise work.Unavailable() from exc

    def reopen_many(self, keys, cutoff=None):
        """Resolve the visible pinned records of one history page in one snapshot."""
        found={}
        with self.lib.documents.connect() as db:
            db.execute("BEGIN")
            scope=self.context(db)
            for key in keys:
                ctx={**scope,"cache":{}}
                try:
                    row=self.inspect(db,key,ctx)
                    self._reopened(row,ctx,cutoff)
                except (work.Unavailable,work.Conflict):
                    continue
                found[key]=dict(title=row["title"],url=row["url"],status="pinned")
        return found

    @staticmethod
    def _reopened(row,ctx,cutoff):
        if not row["allowed"] or any(cutoff and x["at"][:10]>str(cutoff) for x in ctx["cache"].values()):
            raise work.Unavailable()
        sources={}
        for x in ctx["cache"].values():
            sid,item=x["sid"],x["item"]
            if sid in sources and sources[sid]!=item:
                raise work.Unavailable()
            sources[sid]=item
        return row,sources

    def detail(self, key, *, reopen=False, cutoff=None):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN")
            ctx = self.context(db)
            row = self.inspect(db, key, ctx)
            if reopen:
                return self._reopened(row,ctx,cutoff)
            parents = [self.summary(ctx["cache"][k]) for k in row["parents"]]
            versions = []
            for (other,) in db.execute(
                "SELECT k FROM research_series WHERE s=? AND series=(SELECT series FROM research_series WHERE s=? AND k=?) AND k<>?",
                (self.s, self.s, key, key),
            ):
                try:
                    candidate = self.inspect(db, other, ctx)
                except (work.Unavailable, work.Conflict):
                    continue
                if candidate["value"] != row["value"]:
                    versions.append(self.summary(candidate))
            return dict(
                row,
                inputs=parents,
                versions=sorted(versions, key=lambda x: x["publication"], reverse=True),
            )

    def fill_missing_descriptions(self):
        """Explicit idempotent migration. Never replace a user's descriptions or tags."""
        changed = 0
        with self.lib.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ctx = self.context(db, True)
            keys = db.execute("SELECT k FROM research_records WHERE s=? AND kind='document'", (self.s,))
            for (key,) in keys.fetchall():
                try:
                    row = self.inspect(db, key, ctx)
                except (work.Unavailable, work.Conflict):
                    continue
                if row["purpose"]:
                    continue
                purpose, tags = describe_source(row)
                db.execute("INSERT INTO archive_descriptions VALUES(?,?,?,?,?,?)",
                           (self.s, key, purpose, dump(row["tags"] or tags), "system", work.now()))
                changed += 1
        return changed

    def describe(self, key, purpose, tags):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.inspect(db,key,self.context(db,True))
            db.execute("INSERT INTO archive_descriptions VALUES(?,?,?,?,?,?)",(self.s,key,purpose,dump(tags),self.owner,work.now()))
        return self.detail(key)

    def upload_pdf(self, tid, title, raw, purpose, tags):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ctx = self.context(db, True)
            if ctx["assigned"].get(tid) != self.pid:
                raise work.Unavailable()
            sha,at = digest(raw),work.now()
            prior = db.execute("SELECT k FROM research_records WHERE s=? AND sid=?",(self.s,"upload:"+sha)).fetchone()
            self._store_file(db, sha, raw, existing=bool(prior))
            if prior:
                key = prior[0]
            else:
                row = record("upload:"+sha, {"title":title}, "document", title, "third_party", "review",file=dict(hash=sha,size=len(raw),mime="application/pdf"))
                key = identity(row)
                db.execute("INSERT INTO research_records VALUES(?,?,?,?,?,?,?,?)",(self.s,key,"document",title,row["sid"],at,"review",dump(row)))
            db.execute("INSERT OR IGNORE INTO research_uses VALUES(?,?,?,?,?,?)",(self.s,key,tid,"","user-upload",at))
            db.execute("INSERT INTO archive_descriptions VALUES(?,?,?,?,?,?)",(self.s,key,purpose,dump(tags),self.owner,at))
        return self.detail(key)

    def grant(self, key, allowed):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Damage must never prevent an owner from withdrawing a grant.
            ctx = self.context(db, True)
            ctx["revoke_only"] = not allowed
            row = self.inspect(db, key, ctx)
            if row["policy"] == "blocked" and allowed:
                raise work.Conflict("输入不完整，无法授权复用。")
            db.execute(
                "INSERT INTO research_permissions VALUES(?,?,?,?)",
                (self.s, key, int(allowed), work.now()),
            )
        if not allowed:
            return self.summary(dict(row, permitted=False, allowed=False))
        return self.summary(self.detail(key))

    def binary(self, key):
        with self.lib.documents.connect() as db:
            db.execute("BEGIN")
            file = self.inspect(db, key, self.context(db))["file"]
            if not file:
                raise work.Unavailable()
            data = db.execute(
                "SELECT bytes FROM research_files WHERE s=? AND hash=?",
                (self.s, file["hash"]),
            ).fetchone()
            if not data or digest(data[0]) != file["hash"]:
                raise work.Unavailable()
            return file, data[0]

    def save(self, tid, run, call, tool, body, downloads, observed, *, matched_at=None, purpose=""):
        name = {
            "read_company_library": "read_source_document",
            "query_financial_data": "query_company_financial_facts",
        }.get(tool, tool)
        # Exact URL searches can return both discovery hits and cited passages.
        # The shared receipt adapter checks each item's state and citation rights.
        items = source_items_from_tool(name, body)
        captures=getattr(downloads,"originals",{}) if name in ("read_public_source","query_official_research_data") else {}
        originals={}
        for entry in (body.get("items") or []) if captures else ():
            if not captures or not isinstance(entry,dict):
                continue
            doc=entry.get("document_id")
            if not doc or doc not in captures:
                continue
            url,sha,pages,raw,source,meta=captures[doc]
            loc=entry.get("source_locator") or {}
            if source=="technical_pdf":
                if not entry.get("writer_citable") or entry.get("result_state")!="source_bound_passage":
                    continue
            elif body.get("status")!="ok" or body.get("source")!=source:
                continue
            if (url!=entry.get("source_url") or not visible_url(url) or digest(raw)!=sha
                    or (entry.get("original_sha256") or loc.get("original_sha256"))!=sha):
                raise work.Unavailable()
            originals[doc]=(url,sha,pages,raw,source,meta)
        if not items and not originals:
            return {}
        at = work.now()
        counts = dict(
            added=0,
            duplicate=0,
            blocked=0,
            review=0,
            files=0,
            new_bytes=0,
            reused_bytes=0,
        )
        with self.lib.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ctx = self.context(db, True)
            if ctx["assigned"].get(tid) != self.pid:
                raise work.Unavailable()
            known = {}

            def put(row):
                key = identity(row)
                added = db.execute(
                    "INSERT OR IGNORE INTO research_records VALUES(?,?,?,?,?,?,?,?)",
                    (
                        self.s,
                        key,
                        row["kind"],
                        row["title"],
                        row["sid"],
                        at,
                        row["policy"],
                        dump(row),
                    ),
                ).rowcount
                db.execute(
                    "INSERT OR IGNORE INTO research_uses VALUES(?,?,?,?,?,?)",
                    (self.s, key, tid, run, call, at),
                )
                if added and row["kind"] == "document":
                    context, tags = describe_source(row)
                    if purpose and (not row["item"].get("rationale") and not row["item"].get("context")):
                        context = purpose[:1200]
                    db.execute("INSERT INTO archive_descriptions VALUES(?,?,?,?,?,?)",(self.s,key,str(context)[:1200],dump(tags),self.owner,at))
                counts["added" if added else "duplicate"] += 1
                if row["policy"] != "auto":
                    counts[row["policy"]] += 1
                known[row["sid"]] = (key, row)
                return key, row

            for doc,(url,sha,pages,raw,source,meta) in originals.items():
                from .project_text_index import index_document
                pdf=source.startswith("edinet_") or source=="technical_pdf"
                if not (raw.startswith(b"%PDF-") if pdf else raw.startswith(b"PK")):
                    raise work.Unavailable()
                serialized=dump(pages).encode()
                text_sha=digest(serialized)
                # Stable across grants and retries. Keep separate versions even for identical bytes.
                metadata=dict(meta,source_url=url,source=source,original_sha256=sha,
                              project_text_sha256=text_sha,page_count=len(pages) if pdf else None,
                              writer_citable=False,numeric_fact_authority=False)
                issuer=meta.get("issuer") or meta.get("issuer_name") or ""
                period=meta.get("report_period_end") or meta.get("period_end") or ""
                title=" · ".join(dict.fromkeys(str(t) for t in (issuer,meta.get("title"),period) if t))
                sid="REPORT::"+digest(dump(metadata).encode())
                mime="application/pdf" if pdf else "application/zip"
                # Retain review for third-party copies and technical publications.
                official=source in ("fca_nsm_annual_reports","edinet_public_annual_reports","edinet_public_half_year_reports")
                row=record(sid,metadata,"document",title,"disclosure" if official else "third_party",
                           "auto" if official else "review",issuer=issuer,period=period,origin=url,
                           publication=meta.get("filing_date") or meta.get("published_at") or "",
                           file=dict(hash=sha,size=len(raw),mime=mime))
                previous=db.execute("SELECT 1 FROM research_records WHERE s=? AND sid=?",(self.s,sid)).fetchone()
                if not previous:
                    versions,total=db.execute("SELECT count(*),coalesce(sum(length(bytes)),0) FROM research_files WHERE s=?",(self.s,)).fetchone()
                    new_bytes=not db.execute("SELECT 1 FROM research_files WHERE s=? AND hash=?",(self.s,sha)).fetchone()
                    if new_bytes and (versions>=self.lib.documents.max_files or total+len(raw)>self.lib.documents.max_bytes):
                        raise work.Conflict("项目原件存储空间不足")
                if self._store_file(db,sha,raw,existing=bool(previous)):
                    counts["files"]+=1
                    counts["new_bytes"]+=len(raw)
                else:
                    counts["reused_bytes"]+=len(raw)
                key,_=put(row)
                db.execute("INSERT OR IGNORE INTO research_text VALUES(?,?,?)",(self.s,text_sha,zlib.compress(serialized,3)))
                labels=" ".join(str(v) for v in meta.values() if isinstance(v,(str,int)))
                index_document(db,"archive:"+self.s+":"+key,labels,[dict(text=t) for t in pages])
                db.execute("INSERT OR IGNORE INTO research_report_bindings VALUES(?,?,?,?,?)",(self.s,tid,run,doc,key))
                bound=db.execute("SELECT k FROM research_report_bindings WHERE s=? AND tid=? AND run=? AND doc=?",
                                 (self.s,tid,run,doc)).fetchone()
                if not bound or bound[0]!=key:
                    raise work.Unavailable()

            def prior(sid):
                if sid in known:
                    return known[sid]
                src = observed.get(sid, {})
                pin = src.get("project_input")
                if pin:
                    if not fin.authorized(
                        db,
                        self.path,
                        dict(
                            owner=self.owner,
                            scope_project=self.pid,
                            field=pin["id"],
                            revision=pin["revision"],
                        ),
                    ):
                        return None
                    grade = (
                        "project_fact"
                        if pin["kind"] == "sec"
                        else "derived"
                        if pin["kind"] == "formula" and set(pin["flags"]) == {"sec"}
                        else "project_input"
                    )
                    return put(
                        record(
                            sid,
                            src,
                            "field",
                            pin["title"],
                            grade,
                            "auto",
                            pin=pin,
                            period=pin["period"],
                            unit=pin["unit"],
                        )
                    )
                matches = []
                for (key,) in db.execute(
                    "SELECT k FROM research_records WHERE s=? AND sid=?", (self.s, sid)
                ):
                    try:
                        row = self.inspect(db, key, ctx)
                    except (work.Unavailable, work.Conflict):
                        continue
                    if src and row["item"] == src:
                        matches.append((key, row))
                return matches[0] if len(matches) == 1 else None

            for sid, item in items.items():
                state = item.get("result_state")
                if state == "source_bound_passage":
                    url = item.get("source_url", "")
                    if not visible_url(url):
                        continue
                    link=db.execute("SELECT k FROM research_report_bindings WHERE s=? AND tid=? AND run=? AND doc=?",
                                    (self.s,tid,run,item.get("document_id"))).fetchone()
                    if link:
                        parent=self.inspect(db,link[0],ctx)
                        loc=item.get("source_locator") or {}
                        if parent["origin"]!=url or parent["file"]["hash"]!=loc.get("original_sha256"):
                            raise work.Unavailable()
                        put(record(sid,item,"document",parent["title"],parent["grade"],"auto",
                                   file=parent["file"],origin=url,issuer=parent["issuer"],period=parent["period"],
                                   publication=parent["publication"],parents=[link[0]]))
                        continue
                    file = None
                    captured = downloads.get(url.split("#")[0], [])
                    if not captured:
                        # Reopening a cached window may have no transport bytes. Use only
                        # a matching complete host observation, never just the URL.
                        receipt = (
                            (item.get("source_locator") or {}).get(
                                "capture_receipt_digest"
                            )
                            if isinstance(item.get("source_locator"), dict)
                            else None
                        )
                        for previous_key, previous in db.execute(
                            "SELECT k,body FROM research_records WHERE s=? AND "
                            "(sid=? OR json_extract(body,'$.item.source_locator.capture_receipt_digest')=?)",
                            (self.s, sid, receipt),
                        ):
                            if digest(previous.encode()) != previous_key:
                                raise work.Unavailable()
                            old = json.loads(previous)
                            same_capture = (
                                receipt
                                and old.get("origin") == url
                                and (old["item"].get("source_locator") or {}).get(
                                    "capture_receipt_digest"
                                )
                                == receipt
                                and item.get("document_id")
                                and old["item"].get("document_id")
                                == item["document_id"]
                            )
                            if old["file"] and (
                                old["item"] == item
                                or (same_capture and not old["file"].get("matched_at"))
                            ):
                                # An alternate passage of the same capture must
                                # not restore a withdrawn grant by iteration order.
                                prior_row = self.inspect(db, previous_key, ctx)
                                if not prior_row["allowed"] or (file and file != old["file"]):
                                    raise work.Unavailable()
                                file = old["file"]
                    if len({digest(raw) for _, raw in captured}) == 1:
                        mime, raw = captured[0]
                        sha = digest(raw)
                        if self._store_file(db, sha, raw):
                            counts["files"] += 1
                            counts["new_bytes"] += len(raw)
                        else:
                            counts["reused_bytes"] += len(raw)
                        file = dict(hash=sha, size=len(raw), mime=mime)
                        if matched_at:
                            # A later copy matched to the quoted window is not the
                            # original transport response from the earlier run.
                            file["matched_at"] = matched_at
                    official = urlsplit(url).hostname in {
                        "www.sec.gov",
                        "sec.gov",
                        "data.sec.gov",
                    }
                    title = item.get("context") or item.get("title") or url
                    if visible_url(title):
                        title = (
                            urlsplit(title).path.split("/")[-1]
                            or urlsplit(title).hostname
                        )
                    put(
                        record(
                            sid,
                            item,
                            "document",
                            title,
                            "disclosure" if official else "third_party",
                            "auto" if official else "review",
                            file=file,
                            origin=url,
                        )
                    )
                elif state == "sec_observation":
                    sha = item["content_sha256"]
                    raw = next(
                        raw
                        for _, raw in downloads[item["source_url"]]
                        if digest(raw) == sha
                    )
                    inserted = db.execute(
                        "INSERT OR IGNORE INTO research_files VALUES(?,?,?)",
                        (self.s, sha, raw),
                    ).rowcount
                    counts["files"] += inserted
                    counts["new_bytes" if inserted else "reused_bytes"] += len(raw)
                    file = dict(hash=sha, size=len(raw), mime="application/json")
                    doc = dict(source_url=item["source_url"], content_sha256=sha)
                    k, _ = put(
                        record(
                            "FILE::" + sha,
                            doc,
                            "document",
                            item["company"] + " · " + item["title"] + " · SEC 原表",
                            "disclosure",
                            "auto",
                            file=file,
                            origin=item["source_url"],
                            issuer=item["company"],
                        )
                    )
                    period = " 至 ".join(
                        filter(None, [item["period_start"], item["period_end"]])
                    )
                    number, _ = put(
                        record(
                            sid,
                            item,
                            "number",
                            item["title"],
                            "verified",
                            "auto",
                            parents=[k],
                            issuer=item["company"],
                            period=period,
                            origin=item["source_url"],
                        )
                    )
                    series = identity(
                        [
                            item[n]
                            for n in (
                                "issuer_id",
                                "metric_id",
                                "period_start",
                                "period_end",
                                "unit",
                            )
                        ]
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO research_series VALUES(?,?,?)",
                        (self.s, series, number),
                    )
                elif (
                    state == "numeric_fact"
                    and item.get("numeric_fact_authority") is True
                ):
                    valid = bool(
                        item.get("unit")
                        and item.get("period_end")
                        and item.get("metric_id")
                        and item.get("source_observation_ids")
                        and item.get("value_decimal") is not None
                    )
                    put(
                        record(
                            sid,
                            item,
                            "number",
                            item.get("metric_id") or "财务数据",
                            "verified" if valid else "check",
                            "auto" if valid else "review",
                        )
                    )
                elif state == "non_authoritative_metric":
                    parents = {}
                    complete = True
                    scenario = False
                    for op in item.get("operands", {}).values():
                        source = op.get("source_id") or op.get("based_on")
                        scenario |= op.get("authority") == "assumption"
                        if not source and op.get("authority") == "assumption":
                            continue
                        p = prior(source)
                        if not p:
                            complete = False
                        else:
                            parents[p[0]] = p[1]
                            if op.get("quote") and p[1]["kind"] == "document":
                                # Save only the observed token. Neither scale nor the
                                # economic meaning can be inferred from a quoted cell.
                                from .source_bound_calculator import (
                                    parse_calculation,
                                    run_calculation,
                                )

                                req = parse_calculation(
                                    dict(
                                        expression="v",
                                        operands={
                                            "v": dict(
                                                source_id=source,
                                                literal=op["literal"],
                                                quote=op["quote"],
                                            )
                                        },
                                        result_unit="原文单位待核",
                                        rationale="按原文取值，需核对列、正负号与单位。",
                                    )
                                )
                                token = run_calculation(req, observed.__getitem__)
                                put(
                                    record(
                                        token["calculation_id"],
                                        token,
                                        "number",
                                        op["quote"][:140],
                                        "quoted"
                                        if p[1]["grade"] == "disclosure"
                                        else "external_value",
                                        "review",
                                        parents=[p[0]],
                                        origin=p[1]["origin"],
                                    )
                                )
                    trusted = (
                        complete
                        and bool(parents)
                        and not scenario
                        and all(
                            x["grade"] in ("verified", "project_fact", "derived")
                            for x in parents.values()
                        )
                    )
                    meta = table_fields(item) or {}
                    grade = (
                        "derived"
                        if trusted
                        else "scenario"
                        if scenario
                        else "calculated"
                    )
                    policy = (
                        "blocked"
                        if not complete
                        or any(x["policy"] == "blocked" for x in parents.values())
                        else "auto"
                        if trusted
                        else "review"
                    )
                    if not complete:
                        # Unregistered private sources cannot be copied to project storage.
                        # Leave their full receipt on the guarded conversation only.
                        counts["blocked"] += 1
                        continue
                    put(
                        record(
                            sid,
                            item,
                            "number",
                            meta.get("label") or item["rationale"][:180],
                            grade,
                            policy,
                            parents=list(parents),
                            period=meta.get("period", ""),
                            issuer=meta.get("scope", ""),
                        )
                    )
        return counts


def record(sid, item, kind, title, grade, policy, **extra):
    result = dict(
        sid=sid,
        item=item,
        kind=kind,
        title=str(title)[:400],
        grade=grade,
        policy=policy,
        unit=item.get("result_unit") or item.get("unit") or "",
        value=item.get("value_decimal"),
        period=item.get("period_end") or "",
        issuer=item.get("ticker") or item.get("issuer_id") or "",
        publication=item.get("publication_date") or "",
        origin="",
        file=None,
        parents=[],
    )
    return {**result, **extra}
