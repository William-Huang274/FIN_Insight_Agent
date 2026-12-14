"""Reader-local navigation over already authorized records.

Keys are never grants or citation identities. Automatic membership is derived
from the original question. Only explicit placement and reference choices are
stored. No task, prompt, evidence, billing or project membership is rewritten.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


def _key(*parts):
    raw = json.dumps(["research-question-v1", *parts], separators=(",", ":"), ensure_ascii=False)
    return sha256(raw.encode()).hexdigest()


def question_digest(question):
    return _key("text", question.strip()) if isinstance(question, str) and question.strip() else None


def cutoff_day(value):
    if not value:
        return None
    try:
        if len(str(value)) == 10:
            return date.fromisoformat(str(value)).isoformat()
        stamp = datetime.fromisoformat(str(value))
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return None


@dataclass(frozen=True)
class Identity:
    scope: str
    opening: str
    record: str
    automatic: str
    day: str | None


def _identity(scope, opening, record, digest, as_of):
    day = cutoff_day(as_of)
    key = _key(scope, "opening", opening or record)
    automatic = _key(scope, "question", digest, day) if digest and day and opening else key
    return Identity(scope, key, record, automatic, day)


def organization(owner, project, execution, draft, question, as_of):
    scope = _key("organization", owner, str(project))
    return _identity(scope, draft, execution, question_digest(question), as_of)


def personal(owner, assignments, thread, meta, question, as_of):
    sponsor = meta.get("sponsorship") or {}
    intake = meta.get("business_intake") or {}
    scope = _key("personal", owner, assignments.get(thread), sponsor.get("organization_id"),
                 sponsor.get("project_id"), intake.get("task_id"))
    digest = (meta.get("original_question_digest")
              or question_digest(meta.get("pending_question")) or question_digest(question))
    return _identity(scope, thread, thread, digest, as_of)


def project_assignments(path, owner):
    """Read the live personal project index without creating a library on GET."""
    if not path or not Path(path).is_file():
        return {}
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=15)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_indexes'").fetchone():
            return {}
        row = db.execute("SELECT body FROM project_indexes WHERE owner=?", (owner,)).fetchone()
    return (json.loads(row[0]).get("assignments") or {}) if row else {}


class Choices:
    def __init__(self, placements=(), references=()):
        self.placements = {opening: (group, relation) for opening, group, relation in placements}
        self.references = dict(references)

    def fields(self, item):
        group, relation = self.placements.get(item.opening, (item.automatic, "auto"))
        # Deliberately linking a new opening creates its own edition, even
        # for two updates on the same day. All its executions stay together.
        edition = _key(group, "edition", item.day, item.opening if relation != "auto" else None)
        return dict(question_scope_id=item.scope, question_group_id=group, question_edition_id=edition,
                    question_opening_id=item.opening, question_relation=relation,
                    is_reference=self.references.get(group) == _key(item.scope, item.record))


def _path(root):
    return Path(root) / "research-questions.sqlite" if root else None


def _choices(db, owner):
    key = _key("reader", owner)
    return Choices(db.execute("SELECT opening,group_id,relation FROM placements WHERE reader=?", (key,)),
                   db.execute("SELECT group_id,record FROM preferred WHERE reader=?", (key,)))


def choices(root, owner):
    path = _path(root)
    if not path or not path.is_file():
        return Choices()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)) as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='placements'").fetchone():
            return Choices()
        return _choices(db, owner)


def assign(root, owner, item, action, target=None, *, expected=None, expected_target=None):
    """Only the caller may supply freshly authorized identities, never a client group ID."""
    if not root or not owner or action not in {"link", "separate", "reset", "pin", "unpin"}:
        raise ValueError("invalid_assignment")
    if (action == "link") != (target is not None):
        raise ValueError("invalid_target")
    if target and (target.scope != item.scope or target.opening == item.opening):
        raise ValueError("invalid_target")
    reader, record = _key("reader", owner), _key(item.scope, item.record)
    with closing(sqlite3.connect(_path(root), timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS placements(
            reader TEXT, opening TEXT, group_id TEXT NOT NULL, relation TEXT NOT NULL,
            PRIMARY KEY(reader,opening))""")
        db.execute("""CREATE TABLE IF NOT EXISTS preferred(
            reader TEXT, group_id TEXT, opening TEXT NOT NULL, record TEXT NOT NULL,
            PRIMARY KEY(reader,group_id))""")
        current = _choices(db, owner)
        old = current.fields(item)["question_group_id"]
        destination = current.fields(target)["question_group_id"] if target else None
        if ((expected and old != expected) or (expected_target and destination != expected_target)):
            raise ValueError("assignment_changed")
        if action == "pin":
            db.execute("INSERT OR REPLACE INTO preferred VALUES(?,?,?,?)", (reader, old, item.opening, record))
        elif action == "unpin":
            db.execute("DELETE FROM preferred WHERE reader=? AND group_id=? AND record=?", (reader, old, record))
        else:
            group = destination or item.automatic
            if action == "separate":
                # A previously separated opening may since have gained linked
                # editions. Detach it without moving those other openings.
                alone = (current.fields(item)["question_relation"] == "separate"
                         and sum(g == old for g, _ in current.placements.values()) == 1)
                group = old if alone else _key(item.scope, "separate", item.opening, str(uuid4()))
            if old != group:
                db.execute("DELETE FROM preferred WHERE reader=? AND opening=?", (reader, item.opening))
            if action == "reset":
                db.execute("DELETE FROM placements WHERE reader=? AND opening=?", (reader, item.opening))
            else:
                db.execute("INSERT OR REPLACE INTO placements VALUES(?,?,?,?)",
                           (reader, item.opening, group, "linked" if target else "separate"))
        return _choices(db, owner).fields(item)
