"""Rebuildable reader projections. No grants, native state or execution decisions live here."""

import asyncio
from collections import OrderedDict
from weakref import WeakKeyDictionary
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import zlib

from fastapi import HTTPException

log = logging.getLogger(__name__)


def encode(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")
    ).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def directory():
    root = os.getenv("FINSIGHT_LOCAL_STATE_ROOT")
    if not root or os.getenv("FINSIGHT_DISABLE_WORKSPACE_INDEX") == "1":
        return None
    path = Path(root) / "workspace-index"
    return path if (path / "enabled").is_file() else None


def versions(owner, pairs):
    """Optional, narrow native version probe. Unsupported deployments always read originals."""
    if not pairs or not directory():
        return {}
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    config = conninfo_to_dict(os.environ["FIN_MODEL_BUDGET_POSTGRES_URI"])
    config.update(
        dbname=os.getenv("FINSIGHT_GRAPH_VERSION_DB", "postgres"),
        connect_timeout=2,
        options="-c default_transaction_read_only=on -c statement_timeout=2000",
    )
    wanted = [dict(tid=t, requested=c) for t, c in pairs]
    with psycopg.connect(**config) as db:
        rows = db.execute(
            "select * from public.finsight_workspace_versions_v1(%s,%s::jsonb)",
            (owner, encode(wanted).decode()),
        ).fetchall()
    return {
        (str(t), str(c) if c else None): (str(cid), stamp) for t, c, cid, stamp in rows
    }


_memory = OrderedDict()
_lock = Lock()
_audit = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reader-audit")


def namespace(owner, source):
    return digest(["scope", owner, source]) + "."


def _discard(path, prefixes):
    with _lock:
        for identity in list(_memory):
            if (
                identity[0] == str(path)
                and identity[1].partition(".")[0] + "." in prefixes
            ):
                del _memory[identity]
    with closing(sqlite3.connect(path / "reader.sqlite", timeout=0.35)) as db, db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='projection'").fetchone():
            db.executemany(
                "DELETE FROM projection WHERE k>=? AND k<?",
                [(k, k + "g") for k in prefixes],
            )


def discard(owner, sources):
    # Cleanup is independent of authorization. The caller has already refused access.
    path = directory()
    if path and sources:
        _audit.submit(safe, _discard, path, {namespace(owner, x) for x in sources})


def storage(path, key, payload=None):
    # Decoding on each hit prevents mutations by callers (especially live previews).
    identity = (str(path), key)
    if payload is None:
        with _lock:
            entry = _memory.get(identity)
            if entry and entry[0] > time.monotonic():
                return json.loads(zlib.decompress(entry[1]))
        payload = disk(path, key)
        if payload is None:
            return
    else:
        disk(path, key, payload)
    remember(identity, zlib.compress(encode(payload), 2))
    return payload


def remember(identity, body):
    with _lock:
        _memory[identity] = (time.monotonic() + 300, body)
        _memory.move_to_end(identity)
        while (
            len(_memory) > 4096
            or sum(len(x[1]) for x in _memory.values()) > 16 * 1024 * 1024
        ):
            _memory.popitem(last=False)


def prime_storage(path, keys):
    """Warm exact, authorized projection keys in bounded batches, never head pointers."""
    if not path or not keys:
        return
    now = time.monotonic()
    with _lock:
        cold = [k for k in dict.fromkeys(keys) if _memory.get((str(path), k), (0,))[0] <= now]
    if not cold or not (path / "reader.sqlite").is_file():
        return
    with closing(sqlite3.connect((path / "reader.sqlite").resolve().as_uri() + "?mode=ro",
                                 uri=True, timeout=0.35)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='projection'").fetchone():
            return
        for i in range(0, len(cold), 200):
            batch = cold[i:i+200]
            marks = ",".join("?" for _ in batch)
            query = f"SELECT k,checksum,body FROM projection WHERE k IN ({marks}) AND written>=?"
            for key, checksum, body in db.execute(query, (*batch, int(time.time()) - 7 * 86400)):
                if hashlib.sha256(key.encode() + body).hexdigest() == checksum:
                    remember((str(path), key), body)


def disk(path, key, payload=None):
    with closing(sqlite3.connect(path / "reader.sqlite", timeout=0.35)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS projection (k TEXT PRIMARY KEY, written INTEGER, checksum TEXT, body BLOB)"
        )
        if payload is None:
            row = db.execute(
                "SELECT checksum,body FROM projection WHERE k=? AND written>=?",
                (key, int(time.time()) - 7 * 86400),
            ).fetchone()
            if row and hashlib.sha256(key.encode() + row[1]).hexdigest() == row[0]:
                return json.loads(zlib.decompress(row[1]))
            return None
        body = zlib.compress(encode(payload), 2)
        if len(body) > 4 * 1024 * 1024:
            return
        db.execute(
            "INSERT OR REPLACE INTO projection VALUES(?,?,?,?)",
            (
                key,
                int(time.time()),
                hashlib.sha256(key.encode() + body).hexdigest(),
                body,
            ),
        )
        db.execute(
            "DELETE FROM projection WHERE written<?", (int(time.time()) - 7 * 86400,)
        )
        if (
            db.execute("SELECT sum(length(body)) FROM projection").fetchone()[0]
            > 192 * 1024 * 1024
        ):
            db.execute(
                "DELETE FROM projection WHERE k IN (SELECT k FROM projection ORDER BY written,k LIMIT 512)"
            )


def safe(fn, *args):
    try:
        return fn(*args)
    except Exception as exc:
        log.warning(
            "workspace projection fallback operation=%s type=%s",
            fn.__name__,
            type(exc).__name__,
        )
        return None


# An ASGI worker has one event loop. Keep loop-specific locks for test clients too.
_loops = WeakKeyDictionary()


def locks():
    loop = asyncio.get_running_loop()
    if loop not in _loops:
        _loops[loop] = [asyncio.Lock() for _ in range(64)]
    return _loops[loop]


class Index:
    """Request-local version set. Revalidate before publishing any indexed response."""

    def __init__(self, owner):
        self.owner = owner
        self.path = directory()
        self.heads = {}
        self.pending = {}
        self.used = set()

    async def prime(self, pairs):
        missing = set(pairs) - self.heads.keys()
        if self.path and missing:
            rows = await asyncio.to_thread(safe, versions, self.owner, missing) or {}
            self.heads.update({p: rows.get(p) for p in missing})

    def key(self, row, cp, kind):
        pair = (str(row["thread_id"]), cp)
        version = self.heads.get(pair)
        if not version or (not cp and row.get("status") == "busy"):
            return None
        return namespace(self.owner, pair[0]) + digest(
            [
                "public-v3",
                self.owner,
                pair,
                version,
                row.get("metadata"),
                row.get("status"),
                row.get("updated_at"),
                kind,
            ]
        )

    async def warm(self, requests):
        if self.path:
            keys = [key for r, cp, kind in requests if (key := self.key(r, cp, kind))]
            if keys:
                await asyncio.to_thread(safe, prime_storage, self.path, keys)

    async def read(self, row, cp, kind, load):
        pair = (str(row["thread_id"]), cp)
        await self.prime([pair])
        key = self.key(row, cp, kind)
        if key is None:
            return await load()
        version = self.heads[pair]
        self.used.add(pair)
        # Immutable keys make late fills harmless. Collapse duplicate work
        # inside a request and use a bounded set of locks for concurrent tabs.
        lock = locks()[int(key[:4], 16) % 64]
        async with lock:
            return await self.fill(key, version, load)

    async def fill(self, key, version, load):
        if key in self.pending:
            return self.pending[key]
        hit = await asyncio.to_thread(safe, storage, self.path, key)
        if hit is not None:
            return hit
        result = await load()
        if str(result.get("checkpoint_id")) != version[0]:
            raise HTTPException(409, "读取期间会话版本变化，请重新打开。")
        if not result.get("approvals"):
            # Content-addressed entries are never a head pointer. Even a concurrent
            # edit cannot expose this row under another version. finish() still
            # requires a second live head check before anything can be returned.
            self.pending[key] = result
            await asyncio.to_thread(safe, storage, self.path, key, result)
        return result

    async def chat(self, row, load, turn):
        tid = str(row["thread_id"])
        await self.prime([(tid, None)])
        if not self.heads.get((tid, None)):
            return await load()

        def split(result):
            last, rows, _ = turn_map(result["messages"], [])
            short = []
            for msg in rows:
                n = msg.pop("turn_index")
                if 0 < n < last and msg["role"] != "user":
                    text = msg["content"]
                    key = namespace(self.owner, tid) + digest(
                        ["answer-v1", self.owner, tid, text]
                    )
                    if safe(storage, self.path, key) is None:
                        safe(storage, self.path, key, text)
                    msg = dict(msg, content="", _body=key, _hash=digest(text))
                short.append(msg)
            return dict(result, messages=short)

        async def build():
            return await asyncio.to_thread(split, await load())

        # The timeline caches a projection, not just the underlying messages.
        # v4 adds signed cash baselines and alternate-year comparisons even for
        # checkpoints completed before the reader was upgraded.
        result = await self.read(row, None, ("chat-directory-v4", row.get("judgment_project")), build)
        last, rows, _ = turn_map(result["messages"], [])
        for msg in rows:
            n = msg.pop("turn_index")
            key = msg.pop("_body", None)
            if key and n == turn:
                text = await asyncio.to_thread(safe, storage, self.path, key)
                if not isinstance(text, str) or digest(text) != msg["_hash"]:
                    # A missing/evicted chunk costs one original read. Never pass
                    # an empty placeholder as an answer or use a different head.
                    original = await load()
                    if original["checkpoint_id"] != result["checkpoint_id"]:
                        raise HTTPException(409, "会话已变化，请刷新。")
                    await asyncio.to_thread(split, original)
                    return original
                msg["content"] = text
        return dict(result, messages=rows)

    async def finish(self):
        if not self.used:
            return
        now = await asyncio.to_thread(safe, versions, self.owner, self.used)
        if not now or any(now.get(p) != self.heads[p] for p in self.used):
            raise HTTPException(409, "会话版本已变化或暂时无法核对，请刷新。")


def page(rows, offset, limit):
    end = offset + limit
    return dict(total=len(rows), next_offset=end if end < len(rows) else None)


def snapshot(version, expected):
    token = digest(version)
    if expected and expected != token:
        raise HTTPException(409, "目录或会话已变化，请从最新一页重新读取。")
    return token


def turn_map(messages, runs):
    from collections import Counter

    seen = Counter(str(m["id"]) for m in messages if m.get("id"))
    index, ids, numbered = 0, {}, []
    for msg in messages:
        if msg["role"] == "user":
            index += 1
            if msg.get("id") and seen[str(msg["id"])] == 1:
                ids[str(msg["id"])] = index
        numbered.append(dict(msg, turn_index=index))
    bindings = {
        str(r["run_id"]): ids.get(str(r.get("request_message_id"))) for r in runs
    }
    return index, numbered, bindings


def conversation(detail, view, turn, expected, revision=None, rid=None):
    if view == "full":
        return detail
    last, rows, bindings = turn_map(detail["messages"], detail["runs"])
    public = {
        str(r["run_id"])
        for i, r in enumerate(detail["runs"])
        if not i
        or r.get("status") in ("pending", "running")
        or bindings.get(str(r["run_id"])) == last
    }
    deferred = [key for key, n in bindings.items() if n is None and key not in public]
    events = detail["events"]
    active = [
        e
        for e in events
        if str(e.get("run_id")) in public or str(e.get("run_id")) not in bindings
    ]
    # The same token covers collapsed and expanded views even on a cold fallback.
    fingerprints = []
    for msg in rows:
        text_hash = msg.pop("_hash", None) or digest(msg["content"])
        fingerprints.append(dict(msg, content=text_hash))
    token = digest([dict(detail, messages=fingerprints, events=active), revision])
    if view == "latest" and expected == token:
        return dict(view="unchanged", snapshot=token, thread_id=detail["thread_id"])
    if view != "latest" and expected != token:
        raise HTTPException(409, "请重新读取最新会话再展开。")
    if view == "run":
        if rid not in bindings:
            raise HTTPException(404, "没有这次运行。")
        rows = []
        events = [e for e in events if str(e.get("run_id")) == rid]
    elif view == "turn":
        if turn is None or not 0 <= turn <= last:
            raise HTTPException(404, "没有这一轮。")
        rows = [m for m in rows if m["turn_index"] == turn]
        events = [e for e in events if bindings.get(str(e.get("run_id"))) == turn]
    else:
        rows = [
            dict({k: v for k, v in m.items() if k != "judgments"}, content="", deferred=True)
            if 0 < m["turn_index"] < last and m["role"] != "user"
            else m
            for m in rows
        ]
        events = active
    return dict(
        detail,
        view=view,
        snapshot=token,
        messages=rows,
        events=events,
        deferred_turns=list(range(1, last)),
        deferred_runs=deferred,
    )


def audit_stamp(root, tid, rid):
    from uuid import UUID

    if not root:
        return None
    base = Path(root).resolve()
    folder = base / str(UUID(tid)) / str(UUID(rid))
    result = []
    for name in ("model-call-events.jsonl", "public-output-recovery.json"):
        path = (folder / name).resolve()
        if not path.is_relative_to(base):
            raise ValueError("public_audit_path_outside_configured_root")
        try:
            with path.open("rb") as stream:
                result.append(hashlib.file_digest(stream, "sha256").hexdigest())
        except FileNotFoundError:
            result.append(None)
    return result


def activity(index, root, tid, messages, runs, turn, read, requested=None):
    # Receipts are appendable even after failure. Verify bytes, including recovery,
    # independently of the checkpoint. Only public run totals are persisted.
    links = [
        dict(
            run_id=r["run_id"],
            request_message_id=(r.get("metadata") or {}).get("request_message_id"),
        )
        for r in runs
    ]
    last, _, mapping = turn_map(messages, links)

    def one(pair):
        i, run = pair
        rid = str(run["run_id"])
        needed = (
            i == 0
            or run.get("status") in ("pending", "running")
            or mapping[rid] == last
            or (turn is not None and mapping[rid] == turn)
            or requested == rid
        )
        stamp = audit_stamp(root, tid, rid)
        key = namespace(index.owner, tid) + digest(
            [
                "activity-v2",
                index.owner,
                tid,
                rid,
                run.get("status"),
                run.get("created_at"),
                run.get("metadata"),
                stamp,
            ]
        )
        summary = safe(storage, index.path, key) if index.path else None
        if summary is not None and not needed:
            return [], summary, stamp
        events, rows = read(run)
        if stamp != audit_stamp(root, tid, rid) and run.get("status") not in (
            "running",
            "pending",
        ):
            raise HTTPException(409, "活动记录正在更新，请重新读取。")
        if index.path and summary is None and stamp:
            safe(storage, index.path, key, rows[0])
        return events if needed else [], rows[0], stamp

    # read() uses audit_reads too. Do not submit nested jobs to the same pool.
    events, rows, revision = [], [], []
    for part, row, stamp in _audit.map(one, enumerate(runs)):
        events.extend(part)
        rows.append(row)
        revision.append(stamp)
    return events, rows, revision


class Documents:
    """Use existing writer-maintained revision tokens. Recheck live grants separately."""

    def __init__(self, desk):
        self.desk = desk
        self.path = directory()
        self.ids = {row["document_id"] for row in desk.log if row["kind"] == "document"}
        self.before = None
        self.scope = None
        self.prepared = False
        self.used = set()

    def versions(self):
        from sec_agent.research_foundation import (
            project_work as work,
            source_verification_cache as verification,
        )
        from sec_agent.research_foundation.project_asset_access import (
            access_state,
            origin_access,
        )

        desk = self.desk
        scope = desk.lib.scope(desk.owner, desk.pid)
        if self.scope is not None and self.scope != scope:
            return None
        self.scope = scope
        store = desk.lib.documents
        rows = {}
        with work.readonly(desk.path) as db:
            db.execute("BEGIN")
            triggers = dict(
                db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'")
            )
            if any(
                triggers.get(k) != v
                for k, v in verification.trigger_definitions().items()
            ):
                return None
            identity = db.execute(
                "SELECT identity FROM source_store_identity WHERE singleton=1"
            ).fetchone()
            if not identity:
                return None
            for ident in self.ids:
                row = db.execute(
                    "SELECT v.token,o.origin FROM attachments a JOIN source_content_revisions v "
                    "ON v.object_id=a.id LEFT JOIN attachment_origins o ON o.object_id=a.id "
                    "WHERE a.thread=? AND a.id=?",
                    (scope, ident),
                ).fetchone()
                if not row or access_state(db, scope, "document", ident) != "active":
                    continue
                source = json.loads(row[1]) if row[1] else None
                if origin_access(store, scope, source) != "active":
                    continue
                rows[ident] = (identity[0], row[0], source)
        return rows

    def prepare(self):
        self.prepared = True
        if self.path and self.ids:
            self.before = safe_snapshot(self.versions)
            if self.before is not None:
                rows = [self.excerpt_key(self.desk.owner, self.desk.pid, row, self.desk.cutoff)
                        for row in self.desk.log if row.get("kind") == "document"
                        and row.get("document_id") in self.before and not row.get("removed")]
                safe(prime_storage, self.path, rows)
                missing = self.ids - self.before.keys()
                if missing:
                    discard(
                        self.desk.owner,
                        [[self.desk.pid, i] for i in missing]
                        + [["terms", self.desk.pid]],
                    )

    def excerpt_key(self, user, pid, row, cutoff):
        ident = row["document_id"]
        return namespace(user, [pid, ident]) + digest(
            ["excerpt-v1", user, pid, row, cutoff, self.before[ident]]
        )

    def resolve(self, lib, user, pid, row, cutoff):
        from sec_agent.research_foundation import (
            research_desk as d,
            project_work as work,
        )

        if lib is not self.desk.lib or (user, pid, cutoff) != (self.desk.owner, self.desk.pid, self.desk.cutoff):
            raise work.Unavailable()
        # Some history pages contain no documents. Prime the request's snapshot
        # at its first authorized reference, and only once for the entire page.
        if not self.prepared:
            self.prepare()
        ident = row["document_id"]
        if self.before is None or ident not in self.before:
            # A failed grant check must never fall through to an older projection.
            if self.before is not None:
                raise work.Unavailable()
            return d.excerpt(lib, user, pid, row, cutoff)
        self.used.add(ident)
        key = self.excerpt_key(user, pid, row, cutoff)
        hit = safe(storage, self.path, key)
        if hit is None:
            item, text, dep = d.excerpt(lib, user, pid, row, cutoff)
            hit = [item, text]
            safe(storage, self.path, key, hit)
            return item, text, dep
        origin = self.before[ident][2] or {}
        dep = dict(
            project_id=pid,
            document_id=ident,
            source_scope=self.scope,
            raw_body_sha256=row["digest"],
        )
        if origin.get("research_origin"):
            dep["research_origin"] = origin["research_origin"]
        return hit[0], hit[1], dep

    def recheck(self):
        if self.used:
            after = safe_snapshot(self.versions)
            if after is None or any(after.get(k) != self.before[k] for k in self.used):
                raise HTTPException(409, "文件版本或权限发生变化，请刷新。")

    def term_key(self, text):
        return namespace(self.desk.owner, ["terms", self.desk.pid]) + digest(
            ["terms-v1", self.desk.owner, self.desk.pid, text]
        )

    def suggest(self, questions, candidates, suppressed):
        from sec_agent.research_foundation import research_desk as d

        if self.path:
            keys = [self.term_key(text[:4000]) for _, text in candidates]
            keys.extend(self.term_key(" ".join([q["title"], q["hypothesis"], *q["conditions"]]))
                        for q in questions if q["status"] in ("open", "watching"))
            safe(prime_storage, self.path, keys)
        return d.suggest(questions, candidates, suppressed, self.terms)

    def terms(self, text):
        from sec_agent.research_foundation.research_desk import terms

        if not self.path:
            return terms(text)
        key = self.term_key(text)
        hit = safe(storage, self.path, key)
        if hit is None:
            hit = sorted(terms(text))
            safe(storage, self.path, key, hit)
        return set(hit)


def safe_snapshot(read):
    try:
        return read()
    except (sqlite3.Error, OSError):
        return None


async def run_headers(client, tid):
    import inspect

    if "select" not in inspect.signature(client.list).parameters:
        return await client.list(tid, limit=100)
    rows = []
    seen = set()
    while True:
        page = await client.list(
            tid,
            limit=100,
            offset=len(rows),
            select=["run_id", "status", "created_at", "metadata"],
        )
        for row in page:
            if row["run_id"] in seen:
                raise HTTPException(409, "运行目录有更新，请重新读取。")
            seen.add(row["run_id"])
            rows.append(row)
        if len(page) < 100:
            return rows
