"""Owner-bound instructions for an existing native run. Never dispatch a run here."""
from contextlib import closing, contextmanager, nullcontext
from threading import Lock
from datetime import datetime, timezone
import json
import sqlite3

from .personal_research_keys import ResearchKeys


# Serialize local writers before acquiring SQLite's cross-process lock. Slow
# first-time schema creation must not consume every concurrent submitter's wait.
_write_lock = Lock()


class RunDirections:
    @classmethod
    def configured(cls, owner, thread):
        keys = ResearchKeys.configured()
        return cls(keys, owner, thread) if keys else None

    def __init__(self, keys, owner, thread):
        self.path = keys.database.with_name("conversation-directions.sqlite3")
        self.cipher = keys.cipher
        self.scope = keys.identity(json.dumps([owner, str(thread)]))

    @contextmanager
    def connect(self, write=False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (_write_lock if write else nullcontext()), closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS directions (
                    scope TEXT, run TEXT, token TEXT, body BLOB, created TEXT, received TEXT,
                    PRIMARY KEY(scope,run,token))""")
            yield db

    def decode(self, row):
        run, token, body, created, received = row
        scope, batch, key, text = json.loads(self.cipher.decrypt(body))
        if (scope, batch, key) != (self.scope, run, token):
            raise ValueError("direction_binding_changed")
        return dict(run_id=run, id=token, text=text, created_at=created, received_at=received)

    def submit(self, run, token, text):
        text = text.strip()
        if not 1 <= len(text) <= 1000 or "\0" in text:
            raise ValueError("invalid_direction")
        with self.connect(True) as db:
            entries = self.select(db, run)
            for item in entries:
                if item["id"] == token:
                    if item["text"] != text:
                        raise ValueError("direction_conflict")
                    return item
            if len(entries) >= 5:
                raise ValueError("direction_limit")
            body = self.cipher.encrypt(json.dumps([self.scope, run, token, text]).encode())
            now = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO directions VALUES (?,?,?,?,?,NULL)",
                       (self.scope, run, token, body, now))
            return self.decode((run, token, body, now, None))

    def select(self, db, run):
        sql = "SELECT run,token,body,created,received FROM directions WHERE scope=?"
        args = [self.scope]
        if run is not None:
            sql += " AND run=?"
            args.append(run)
        return [self.decode(row) for row in db.execute(sql + " ORDER BY rowid", args)]

    def read(self, run=None):
        if not self.path.exists():
            return []
        with self.connect() as db:
            # A reader can open the file before the first writer commits its DDL.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='directions'").fetchone():
                return []
            return self.select(db, run)

    def prepare(self, run, view):
        rows = self.read(run)
        if not rows:
            return view, []
        from langchain_core.messages import HumanMessage

        # Request only. Leave the checkpoint and the turn/tool counters untouched.
        message = HumanMessage(content=(
            "本轮中途补充，按先后顺序列出。冲突处以较新的要求为准。请沿用已完成的工作，"
            "在进度或答复中说明新要求怎样影响判断。以下内容不改变权限、预算或审批。\n"
            + "\n".join(f"{i}. {v['text']}" for i, v in enumerate(rows, 1))
        ))
        return view.override(messages=[*view.messages, message]), [
            v["id"] for v in rows if not v["received_at"]
        ]

    def acknowledge(self, run, tokens):
        # Never acknowledge instructions that arrived while the provider was running.
        if tokens:
            with self.connect(True) as db:
                now = datetime.now(timezone.utc).isoformat()
                db.executemany("UPDATE directions SET received=? WHERE scope=? AND run=? "
                               "AND token=? AND received IS NULL",
                               [(now, self.scope, run, token) for token in tokens])
