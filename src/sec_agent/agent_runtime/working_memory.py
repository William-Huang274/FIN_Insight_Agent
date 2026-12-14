"""Local working papers: free prose, SQLite revisions, optional FTS5 navigation.

This is a task-artifact adapter, not an evidence admission or workflow engine.
Host-provided owner/workspace/actor identifiers never come from model arguments.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def review_links(chunks):
    """Resolve explicit dependencies after ordering by source position. Hints never imply causality."""
    import re
    from collections import defaultdict
    edits = [c for c in chunks if c["changed"]]
    keys, groups, shared = {}, defaultdict(list), defaultdict(list)
    for i,c in enumerate(edits):
        key = c.get("key","").strip()
        if key:
            if key in keys:
                raise ValueError("修改编号重复，请为每处指定不同编号。")
            keys[key] = i
        group = c.get("group","").strip()
        if group:
            groups[group].append(i)
        text = " ".join(c.get(k,"") for k in ("new","evidence","impact","reason"))
        for ref in sorted(set(re.findall(r"(?:CALC|NUMFACT|PASSAGE)::[a-zA-Z0-9_-]{8,}",text))):
            shared[ref].append(i)
        # Decimal rounding is only a review hint. Require an explicit scale or percentage.
        from decimal import Decimal, ROUND_HALF_UP
        for value,unit in set(re.findall(r"(?<![a-zA-Z0-9.])([+-]?\d[\d,]*(?:\.\d+)?)\s*\**\s*(亿|万|%|％)",text)):
            if len(value)>20:
                continue
            amount=Decimal(value.replace(",","")).to_integral_value(rounding=ROUND_HALF_UP)
            if abs(amount)>=10:
                shared[str(amount)+unit.replace("％","%")].append(i)
    links=[]
    for i,c in enumerate(edits):
        for key in dict.fromkeys(c.get("requires",[])):
            j=keys.get(key.strip())
            if j is None or j==i:
                raise ValueError("前置修改必须指向同批其他修改的有效编号。")
            links.append(dict(kind="requires",rows=[i,j],label="前置修改"))
    links.extend(dict(kind="group",rows=rows,label=k) for k,rows in groups.items() if len(rows)>1)
    for ref,rows in sorted(shared.items()):
        rows=sorted(set(rows))
        if len(rows)>1:
            label="共同引用 …"+ref[-6:] if "::" in ref else "出现相近数值，约 "+ref
            links.append(dict(kind="hint",rows=rows,label=label))
    return links


def check_choices(chunks,choices,acknowledge=False):
    for link in review_links(chunks):
        ids=link["rows"]
        chosen=[choices[i] for i in ids]
        if not any(chosen) or all(chosen):
            continue
        numbers="、".join(str(i+1) for i in ids)
        if link["kind"]=="group":
            raise ValueError("第 "+numbers+" 处需要一起接受或否决。")
        if link["kind"]=="requires" and chosen[0]:
            raise ValueError(f"接受第 {ids[0]+1} 处需要同时接受第 {ids[1]+1} 处。")
        if link["kind"]=="hint" and not acknowledge:
            raise ValueError("第 "+numbers+" 处可能相关，请核对后确认分开处理。")


def passage_chunks(before, edits):
    """Bind each edit against the same immutable text, never against earlier replacements."""
    matches=[]
    for edit in edits:
        start=before.find(edit.old)
        if (not edit.old.strip() or start<0 or before.find(edit.old,start+1)>=0
                or edit.old==edit.new or not all(s.strip() for s in (edit.reason,edit.evidence,edit.impact))):
            raise ValueError("请逐字引用唯一的原文，提供不同的建议和完整依据。重复句可多选上下文。")
        matches.append((start,edit))
    chunks=[]
    pos=0
    for start,edit in sorted(matches,key=lambda pair:pair[0]):
        if start<pos:
            raise ValueError("修改范围重叠，请分开或合并后再提议。")
        if start>pos:
            keep=before[pos:start]
            chunks.append(dict(changed=False,line=before.count("\n",0,pos)+1,old=keep,new=keep))
        chunks.append(dict(changed=True,line=before.count("\n",0,start)+1,**edit.model_dump(exclude={"prior"} if not edit.prior else set())))
        pos=start+len(edit.old)
    if pos<len(before):
        chunks.append(dict(changed=False,line=before.count("\n",0,pos)+1,old=before[pos:],new=before[pos:]))
    return chunks


class WorkingMemoryAccessDenied(RuntimeError):
    """Authorization failure must stop execution, not become an optional-note error."""


class WorkingMemory:
    def __init__(self, path, *, owner, workspace, actor, access_check=None, allow_remote_search=True):
        if not all(isinstance(x, str) and x for x in (owner, workspace, actor)):
            raise ValueError("working_memory_scope_required")
        self.path = Path(path)
        self.owner, self.workspace, self.actor = owner, workspace, actor
        self._access_check = access_check
        self.allow_remote_search = allow_remote_search

    def check_access(self):
        if self._access_check is not None:
            self._access_check()

    def check_remote_search(self):
        self.check_access()
        if not self.allow_remote_search:
            raise WorkingMemoryAccessDenied('working_memory_remote_search_not_authorized')

    @contextmanager
    def connection(self):
        self.check_access()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            # Conservative mode on older embedded runtimes (SQLite WAL-reset fix 3.51.3).
            db.execute("PRAGMA journal_mode=" + ("WAL" if sqlite3.sqlite_version_info >= (3,51,3) else "DELETE"))
            db.execute("""CREATE TABLE IF NOT EXISTS working_notes (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, workspace TEXT NOT NULL,
                actor TEXT NOT NULL, title TEXT NOT NULL, version INTEGER NOT NULL,
                body TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS working_note_versions (
                id TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL,
                updated_at TEXT NOT NULL, PRIMARY KEY(id, version))""")
            db.execute('''CREATE TABLE IF NOT EXISTS working_note_user_edits (
                id TEXT NOT NULL,version INTEGER NOT NULL,updated_at TEXT NOT NULL,PRIMARY KEY(id,version))''')
            db.execute("""CREATE TABLE IF NOT EXISTS working_proposals (
                pid TEXT PRIMARY KEY, note TEXT NOT NULL, base INTEGER NOT NULL,
                chunks TEXT NOT NULL, created TEXT NOT NULL, decisions TEXT, reviewer TEXT,
                reviewed TEXT, result INTEGER)""")
            db.execute("CREATE TABLE IF NOT EXISTS working_proposal_reasons(pid TEXT PRIMARY KEY,reason TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS proposal_note ON working_proposals(note,created)")
            db.execute("CREATE TABLE IF NOT EXISTS paper_ack(pid TEXT PRIMARY KEY,links TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS paper_watch(
                owner TEXT,workspace TEXT,actor TEXT,note TEXT,epoch INTEGER,
                PRIMARY KEY(owner,workspace,actor))""")
            db.execute("""CREATE TABLE IF NOT EXISTS paper_delivery(
                owner TEXT,workspace TEXT,actor TEXT,message TEXT,digest TEXT,note TEXT,base INTEGER,
                epoch INTEGER,status TEXT,reason TEXT,pid TEXT,created TEXT,
                PRIMARY KEY(owner,workspace,actor,message))""")
            db.commit()
            yield db
            # Includes direct SQL readers (revision catalogs, manifests and search).
            # A write may already be committed; failure here never implies rollback.
            self.check_access()
        finally:
            db.close()

    def save(self, title: str, body: str, base_version: int = 0, *, mode="replace", user_edit=False):
        # Only transport/resource limits; no heading, prose, citation or finance schema.
        if mode not in {"replace", "append"}:
            raise ValueError("working_note_mode_invalid")
        if not title.strip() or len(title) > 240 or not body.strip() or len(body) > 200000:
            return {"saved": False, "reason": "名称需1–240字符，正文需1–200000字符；无必填章节，请分篇保存超长正文。"}
        identity = json.dumps([self.owner, self.workspace, self.actor, title], ensure_ascii=False)
        note_id = hashlib.sha256(identity.encode()).hexdigest()[:32]
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM working_notes WHERE id=?", (note_id,)).fetchone()
            if mode == "replace" and prior and prior["body"] == body:
                db.rollback()
                return {"saved": True, "note_id": note_id, "version": prior["version"], "unchanged": True}
            current = prior["version"] if prior else 0
            if prior and not user_edit and db.execute("SELECT 1 FROM paper_watch WHERE owner=? AND workspace=? AND actor=? AND note=?",
                    (self.owner,self.workspace,self.actor,note_id)).fetchone():
                return {"saved":False,"notice":"这份底稿已开启逐处审阅，请以提案提交。"}
            if base_version != current:
                db.rollback()
                return {"saved": False, "reason": "底稿已变化；先读当前版本再合并，旧请求未覆盖它。",
                        "note_id": note_id, "current_version": current}
            if mode == "append":
                if not prior:
                    db.rollback()
                    return {"saved": False, "reason": "追加前需要已有底稿；请先新建或读取当前版本。"}
                body = prior["body"] + "\n\n" + body
                if len(body) > 200000:
                    db.rollback()
                    return {"saved": False, "reason": "合并后正文过长；请另建关联底稿。"}
            return self._write(db,note_id,title,body,current,user_edit,now)

    def _write(self,db,note_id,title,body,current,user_edit,now):
        version = current + 1
        db.execute("INSERT INTO working_note_versions VALUES (?,?,?,?)", (note_id, version, body, now))
        if user_edit:
            db.execute('INSERT INTO working_note_user_edits VALUES(?,?,?)', (note_id, version, now))
        db.execute("""INSERT INTO working_notes VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET body=excluded.body, version=excluded.version,
            updated_at=excluded.updated_at""",
            (note_id, self.owner, self.workspace, self.actor, title, version, body, now))
        self.check_access()
        db.commit()  # Body is durable BEFORE any optional indexing.
        try:
            self._index(db, note_id, title, body)
            indexed = True
        except sqlite3.Error:
            db.rollback()
            indexed = False
        return {"saved": True, "note_id": note_id, "version": version, "indexed": indexed,
                "notice": "工作底稿已保存；不是核验通过或新的事实来源。"}

    @staticmethod
    def _index(db, note_id, title, body):
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS working_notes_fts USING fts5(id UNINDEXED, title, body, tokenize='trigram')")
        db.execute("DELETE FROM working_notes_fts WHERE id=?", (note_id,))
        db.execute("INSERT INTO working_notes_fts VALUES (?,?,?)", (note_id, title, body))
        db.commit()

    def read(self, note_id, *, version=None, offset=0, limit=6000):
        offset, limit = max(0, offset), min(12000, max(1, limit))
        with self.connection() as db:
            row = db.execute("SELECT * FROM working_notes WHERE id=? AND owner=? AND workspace=?",
                             (note_id, self.owner, self.workspace)).fetchone()
            if row is None:
                return {"found": False, "notice": "当前研究空间没有此底稿。"}
            result = dict(row)
            if version is not None:
                old = db.execute("SELECT body, version, updated_at FROM working_note_versions WHERE id=? AND version=?",
                                 (note_id, version)).fetchone()
                if old is None:
                    return {"found": False, "notice": "此历史版本不存在。"}
                result.update(dict(old))
            text = result.pop("body")
            result.pop("owner")
            return {**result, "found": True, "body": text[offset:offset+limit], "offset": offset,
                    "total_characters": len(text), "next_offset": offset+limit if offset+limit < len(text) else None,
                    "is_current": result["version"] == row["version"],
                    "notice": "模型工作底稿，可能有错误；历史版本不是当前决定，原始证据需按来源回读。"}

    def search(self, query="", *, actor=None, offset=0, limit=12):
        """Exact scope first; trigram FTS plus literal fallback, no embeddings/calls."""
        query = query.strip()[:500]
        limit, offset = min(30, max(1, limit)), max(0, offset)
        where, args = "owner=? AND workspace=?", [self.owner, self.workspace]
        if actor:
            where += " AND actor=?"
            args.append(actor)
        with self.connection() as db:
            ids = []
            if len(query) >= 3:
                try:
                    # Literal phrase: model text cannot become an FTS expression.
                    phrase = '"' + query.replace('"', '""') + '"'
                    ids = [r[0] for r in db.execute("""SELECT f.id FROM working_notes_fts f
                        JOIN working_notes n ON n.id=f.id WHERE working_notes_fts MATCH ?
                        AND n.owner=? AND n.workspace=? ORDER BY rank LIMIT 100""",
                        (phrase, self.owner, self.workspace))]
                except sqlite3.Error:
                    pass
            if query:
                # Always include canonical text: indexing failures cannot hide new prose.
                where += " AND (instr(lower(title), lower(?))>0 OR instr(lower(body), lower(?))>0)"
                args += [query, query]
            rows = db.execute(f"""SELECT id,actor,title,version,updated_at,substr(body,1,240) AS preview
                FROM working_notes WHERE {where} ORDER BY updated_at DESC,id LIMIT ? OFFSET ?""",
                [*args, limit+1, offset]).fetchall()
            more = len(rows) > limit
            items = [dict(row) for row in rows[:limit]]
            # Rank within the returned page; stable paging remains date/id based.
            items.sort(key=lambda r: ids.index(r["id"]) if r["id"] in ids else len(ids))
            return {"items": items, "next_offset": offset+limit if more else None,
                    "retrieval": "literal_fulltext_current_workspace", "notice": "只列当前版本；可缩短关键词或留空浏览。无匹配不代表资料不存在。"}

    def export_markdown(self, note_id, version=None):
        item = self.read(note_id, version=version, limit=12000)
        if not item.get("found"):
            return item
        pieces = [item["body"]]
        while item["next_offset"] is not None:
            item = self.read(note_id, version=item["version"], offset=item["next_offset"], limit=12000)
            pieces.append(item["body"])
        return {"title": item["title"], "version": item["version"], "markdown": "".join(pieces)}

    def manifest(self):
        """Pin versions for an explicit host-authorized handoff, without copying prose."""
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id,title,actor,version FROM working_notes
                WHERE owner=? AND workspace=? ORDER BY id""",
                    (self.owner, self.workspace),
                )
            ]

    def watch(self,note=None,base=0):
        scope=(self.owner,self.workspace,self.actor)
        with self.connection() as db:
            if note is not None:
                db.execute("BEGIN IMMEDIATE")
                if note and not db.execute("SELECT 1 FROM working_notes WHERE owner=? AND workspace=? AND actor=? AND id=? AND version=?",(*scope,note,base)).fetchone():
                    raise ValueError("请选择当前可用的底稿版本。")
                db.execute("""INSERT INTO paper_watch VALUES(?,?,?,?,1)
                    ON CONFLICT(owner,workspace,actor) DO UPDATE SET note=excluded.note,epoch=epoch+1""",(*scope,note))
                db.commit()
            row=db.execute("""SELECT w.note,w.epoch,n.version,n.title FROM paper_watch w
                JOIN working_notes n ON n.id=w.note AND (n.owner,n.workspace,n.actor)=(w.owner,w.workspace,w.actor)
                WHERE w.owner=? AND w.workspace=? AND w.actor=?""",scope).fetchone()
            return dict(row) if row else None

    def delivery(self,message,digest):
        with self.connection() as db:
            row=db.execute("""SELECT d.note,d.base,d.status,d.reason,d.pid,p.decisions,p.result
                FROM paper_delivery d LEFT JOIN working_proposals p ON p.pid=d.pid AND p.note=d.note
                WHERE d.owner=? AND d.workspace=? AND d.actor=? AND d.message=? AND d.digest=?""",
                (self.owner,self.workspace,self.actor,message,digest)).fetchone()
            return dict(row) if row else None

    def claim_delivery(self,message,digest,target):
        with self.connection() as db:
            cur=db.execute("""INSERT OR IGNORE INTO paper_delivery VALUES(?,?,?,?,?,?,?,?,'checking','','',?)""",
                (self.owner,self.workspace,self.actor,message,digest,target["note"],target["version"],
                 target["epoch"],datetime.now(timezone.utc).isoformat()))
            db.commit()
            return bool(cur.rowcount)

    def finish_delivery(self,message,status,reason,pid="",db=None):
        if db is None:
            with self.connection() as conn:
                self.finish_delivery(message,status,reason,pid,conn)
                conn.commit()
                return
        if pid and not db.execute("""SELECT 1 FROM working_proposals p JOIN paper_delivery d
            ON p.note=d.note AND p.base=d.base WHERE p.pid=? AND d.owner=? AND d.workspace=? AND d.actor=? AND d.message=?""",
            (pid,self.owner,self.workspace,self.actor,message)).fetchone():
            raise ValueError("missing_receipt")
        cur=db.execute("""UPDATE paper_delivery SET status=?,reason=?,pid=?
            WHERE owner=? AND workspace=? AND actor=? AND message=? AND status='checking'""",
            (status,reason[:600],pid,self.owner,self.workspace,self.actor,message))
        if not cur.rowcount:
            raise ValueError("delivery_already_closed")

    def _prior_links(self,db,chunks):
        links,known=[],{}
        for i,c in enumerate(x for x in chunks if x["changed"]):
            for ref in c.get("prior",[]):
                pid,number=ref["proposal"],ref["change"]
                if pid not in known:
                    r=db.execute("""SELECT p.chunks,p.decisions,p.result,n.title,n.id,n.version FROM working_proposals p
                        JOIN working_notes n ON n.id=p.note WHERE p.pid=? AND n.owner=? AND n.workspace=? AND n.actor=?""",
                        (pid,self.owner,self.workspace,self.actor)).fetchone()
                    if not r:
                        raise ValueError("前置提案不在本次研究可用范围内。")
                    known[pid]=r,sum(x["changed"] for x in json.loads(r["chunks"])),json.loads(r["decisions"] or "null")
                r,count,choices=known[pid]
                if type(number)!=int or not 1<=number<=count:
                    raise ValueError("前置提案没有这一处修改。")
                status=("pending" if choices is None else "rejected" if not choices[number-1] else
                        "outdated" if r["result"]!=r["version"] else "accepted")
                links.append(dict(row=i,proposal=pid,change=number,note=r["id"],title=r["title"],status=status))
        return links

    def propose(self, target, args, *, delivery=None):
        import uuid
        from difflib import SequenceMatcher

        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM working_notes WHERE id=? AND owner=? AND workspace=? AND actor=? AND title=?",
                (target["id"], self.owner, self.workspace, self.actor, args.title),
            ).fetchone()
            if (
                not row
                or row["actor"] == "user_context"
                or row["version"] != args.base_version
            ):
                return dict(saved=False, notice="请重新读取当前底稿并核对版本。")
            epoch=getattr(args,"track_epoch",None)
            if epoch is not None and not db.execute(
                "SELECT 1 FROM paper_watch WHERE owner=? AND workspace=? AND actor=? AND note=? AND epoch=?",
                (self.owner,self.workspace,self.actor,row["id"],epoch)).fetchone():
                return dict(saved=False,notice="跟踪设置已变化，请重新核对。")
            before = row["body"]
            if getattr(args,"edits",None):
                try:
                    chunks=passage_chunks(before,args.edits)
                    review_links(chunks)
                    for link in self._prior_links(db,chunks):
                        if link["status"] in ("rejected","outdated"):
                            raise ValueError("前置修改已否决或其底稿已更新，请重新对照。")
                        if link["status"]=="pending" and link["note"]==row["id"]:
                            raise ValueError("同稿同版的前置修改尚未审阅，请合并在一份提案或等审阅后基于新版重新提议。")
                except ValueError as exc:
                    return dict(saved=False,notice=str(exc))
                after="".join(c["new"] for c in chunks)
                if not after.strip() or len(after)>200000 or after==before:
                    return dict(saved=False,notice="建议合并后为空、过长或没有变化。")
            else:
                after = before + "\n\n" + args.body if args.mode == "append" else args.body
                if before == after or not after.strip() or len(after) > 200000:
                    return dict(
                        saved=False, notice="未生成建议，请检查是否有实际变化及正文长度。"
                    )
                a, b = before.splitlines(True), after.splitlines(True)
                chunks = []
                for op, i, j, k, l in SequenceMatcher(None, a, b).get_opcodes():
                    chunks.append(
                        dict(
                            line=i + 1,
                            old="".join(a[i:j]),
                            new="".join(b[k:l]),
                            changed=op != "equal",
                        )
                    )
            data = json.dumps(chunks, ensure_ascii=False)
            same = db.execute(
                "SELECT p.pid FROM working_proposals p LEFT JOIN working_proposal_reasons r ON r.pid=p.pid "
                "WHERE p.note=? AND p.base=? AND p.chunks=? AND p.decisions IS NULL AND COALESCE(r.reason,'')=?",
                (row["id"], args.base_version, data, getattr(args, "rationale", "")),
            ).fetchone()
            pid = same[0] if same else uuid.uuid4().hex
            if (delivery or epoch is not None) and not same:
                def spans(parts):
                    start=0
                    for c in parts:
                        end=start+len(c["old"])
                        if c["changed"]:
                            yield start,end,c["new"]
                        start=end
                incoming=list(spans(chunks))
                for old in db.execute("SELECT chunks,decisions FROM working_proposals WHERE note=? AND base=?",
                                      (row["id"],args.base_version)):
                    for left,right,replacement in spans(json.loads(old["chunks"])):
                        for i,j,new in incoming:
                            overlap=max(left,i)<min(right,j) or (left==right and i<=left<=j) or (i==j and left<=i<=right)
                            if overlap and (old["decisions"] is None or (left,right,replacement)==(i,j,new)):
                                return dict(saved=False,notice="同一处已有待审修改或相同建议已经审阅。请对照后重新提议。")
            if not same:
                db.execute(
                    "INSERT INTO working_proposals(pid,note,base,chunks,created) VALUES(?,?,?,?,?)",
                    (
                        pid,
                        row["id"],
                        args.base_version,
                        data,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                db.execute("INSERT INTO working_proposal_reasons VALUES(?,?)",(pid,getattr(args,"rationale","")))
                self.check_access()
            if delivery:
                valid=db.execute("""SELECT 1 FROM paper_delivery d JOIN paper_watch w
                    USING(owner,workspace,actor,note,epoch) WHERE d.owner=? AND d.workspace=? AND d.actor=?
                    AND d.message=? AND d.note=? AND d.base=?""",
                    (self.owner,self.workspace,self.actor,delivery,row["id"],row["version"])).fetchone()
                if not valid:
                    raise ValueError("watch_changed")
                self.finish_delivery(delivery,"submitted",getattr(args,"rationale",""),pid,db)
            db.commit()
            return dict(
                proposed=True,
                proposal_id=pid,
                base_version=args.base_version,
                notice="修改建议已保存，等待用户逐段审阅。底稿原文未更改，无需重复提交。",
            )

    def review_history(self,note=None,limit=12,*,reviewed_only=False):
        """Bounded recent changes. Keep decisions aligned even for mixed and rejected edits."""
        with self.connection() as db:
            rows=db.execute("""SELECT p.pid,p.note,p.base,p.chunks,p.decisions,p.result,n.title,n.version
                FROM working_proposals p JOIN working_notes n ON n.id=p.note
                WHERE n.owner=? AND n.workspace=? AND (? IS NULL OR p.note=?) AND (?=0 OR p.decisions IS NOT NULL)
                ORDER BY (p.decisions IS NULL) DESC,COALESCE(p.reviewed,p.created) DESC,p.pid LIMIT ?""",
                (self.owner,self.workspace,note,note,int(reviewed_only),limit))
            result=[]
            for r in rows:
                choices=json.loads(r["decisions"] or "null")
                changes=[c for c in json.loads(r["chunks"]) if c["changed"]]
                edits=[]
                for i,c in enumerate(changes):
                    edits.append(dict(line=c["line"],kind=c.get("kind","other"),
                        old=c["old"][:600],new=c["new"][:600],truncated=max(len(c["old"]),len(c["new"]))>600,
                        reason=c.get("reason",""),evidence=c.get("evidence",""),impact=c.get("impact",""),
                        accepted=None if choices is None else choices[i]))
                result.append(dict(pid=r["pid"],note=r["note"],title=r["title"],base=r["base"],
                    current=r["version"],result=r["result"],pending=choices is None,links=review_links(changes),prior=self._prior_links(db,changes),edits=edits[:24],total=len(edits)))
            return result

    def proposals(self, pid=None):
        fields = "p.pid,p.note,p.base,p.created,p.decisions,p.reviewed,p.result,n.version,n.title"
        with self.connection() as db:
            sql = (
                "SELECT "
                + fields
                + (",p.chunks,(SELECT reason FROM working_proposal_reasons WHERE pid=p.pid) AS rationale" if pid else "")
                + " FROM working_proposals p JOIN working_notes n ON n.id=p.note WHERE n.owner=? AND n.workspace=?"
            )
            rows = db.execute(
                sql
                + (" AND p.pid=?" if pid else "")
                + " ORDER BY (p.decisions IS NULL) DESC,p.created DESC",
                (self.owner, self.workspace) + ((pid,) if pid else ()),
            )
            return [
                dict(
                    dict(r),
                    decisions=json.loads(r["decisions"] or "null"),
                    **({"prior":self._prior_links(db,json.loads(r["chunks"])),"acknowledged":bool(db.execute("SELECT 1 FROM paper_ack WHERE pid=?",(pid,)).fetchone()),"chunks": json.loads(r["chunks"]),"links":review_links(json.loads(r["chunks"]))} if pid else {}),
                )
                for r in rows
            ]

    def decide(self, pid, choices, acknowledge=False):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT p.*,n.version,n.title,n.actor,n.body FROM working_proposals p
                JOIN working_notes n ON n.id=p.note WHERE p.pid=? AND n.owner=? AND n.workspace=? AND p.decisions IS NULL""",
                (pid, self.owner, self.workspace),
            ).fetchone()
            if not row:
                raise ValueError("建议不可用或已处理，请刷新。")
            chunks = json.loads(row["chunks"])
            if len(choices) != sum(c["changed"] for c in chunks) or any(
                type(v) != bool for v in choices
            ):
                raise ValueError("请逐段选择。")
            for link in self._prior_links(db,chunks):
                if choices[link["row"]] and link["status"]!="accepted":
                    raise ValueError("先核对「"+link["title"]+"」第 "+str(link["change"])+" 处。只有前置修改已接受且仍为当前版，才能接受依赖它的修改。")
            check_choices(chunks,choices,acknowledge)
            if acknowledge:
                split=[l for l in review_links(chunks) if l["kind"]=="hint" and len({choices[i] for i in l["rows"]})>1]
                if split:
                    db.execute("INSERT INTO paper_ack VALUES(?,?)",(pid,json.dumps(split,ensure_ascii=False)))
            use = iter(choices)
            body = "".join(
                c["new"] if c["changed"] and next(use) else c["old"] for c in chunks
            )
            if any(choices) and (
                row["base"] != row["version"]
                or "".join(c["old"] for c in chunks) != row["body"]
            ):
                raise ValueError("原稿已有新版本，请对照新版重新提议。")
            if any(choices) and (not body.strip() or len(body) > 200000):
                raise ValueError("合并后正文为空或过长，请调整选择。")
            now = datetime.now(timezone.utc).isoformat()
            changed = any(choices) and body != row["body"]
            version = row["version"] + int(changed)
            db.execute(
                "UPDATE working_proposals SET decisions=?,reviewer=?,reviewed=?,result=? WHERE pid=?",
                (
                    json.dumps(choices),
                    self.owner,
                    now,
                    version if changed else None,
                    pid,
                ),
            )
            if changed:
                writer = WorkingMemory(
                    self.path,
                    owner=self.owner,
                    workspace=self.workspace,
                    actor=row["actor"],
                    access_check=self._access_check,
                )
                return writer._write(
                    db, row["note"], row["title"], body, row["version"], True, now
                )
            self.check_access()
            db.commit()
            return dict(
                saved=False, version=version, notice="审阅已记录，原稿保持不变。"
            )
