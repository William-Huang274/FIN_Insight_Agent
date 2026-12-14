"""Versioned analyst work kept in the owner's existing project store.

An entry is a user work product, not evidence or an automatic instruction for
an agent. Head metadata, immutable revisions and compressed, content-addressed
payloads share a transaction. No edits to the original project library.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from typing import Annotated, Any, Literal
from uuid import UUID
import zlib

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from . import project_work as work
from .project_asset_access import access_state, require_active
from .project_library import project_scope_id

MAX_BYTES = 24 * 1024**2
MAX_HEADER = 96 * 1024
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Amount = Annotated[str, StringConstraints(pattern=r"^-?(0|[1-9][0-9]{0,23})(\.[0-9]{1,14})?$")]
Kind = Literal["subject", "work", "claim", "forecast", "document", "sheet", "deck", "figure", "folder", "settings"]
State = Literal["draft", "active", "done", "review", "adopted", "rejected", "locked", "checked"]
EDITORS = {"sheet", "document", "deck", "figure"}


class Invalid(ValueError):
    """Safe validation message for the owner."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Strict):
    # An external disclosure keeps its actual provider identifier. Internal
    # targets are resolved from their original authority, never arbitrary URLs.
    kind: Literal["document", "sec", "model", "question", "item", "thread", "entry",
                  "field", "disclosure", "web", "archive", "receipt"]
    id: str = Field(min_length=1, max_length=512)
    title: Short
    version: str = Field(default="", max_length=180)
    digest: str = Field(default="", max_length=128)
    locator: str = Field(default="", max_length=600)
    period: str = Field(default="", max_length=100)
    unit: str = Field(default="", max_length=80)
    url: str = Field(default="", max_length=2000, pattern=r"^(https?://[^\s]+)?$")


class Forecast(Strict):
    metric: Short
    period: Short
    unit: Short
    as_of: date
    expected: Amount
    basis: str = Field(min_length=1, max_length=1800)
    actual: Amount | None = None
    released_on: date | None = None
    finding: str = Field(default="", max_length=1800)
    next_check: str = Field(default="", max_length=800)
    proof: Source | None = None

    @model_validator(mode="after")
    def complete(self):
        if not self.basis.strip():
            raise ValueError("missing basis")
        if self.actual is not None:
            if not self.released_on or self.released_on <= self.as_of or not self.finding.strip() or not self.proof:
                raise ValueError("actuals require a later release, source and explanation")
            if self.proof.period != self.period or self.proof.unit != self.unit:
                raise ValueError("incomparable basis")
        elif self.released_on or self.proof or self.finding:
            raise ValueError("actuals incomplete")
        return self

    def difference(self):
        if self.actual is None:
            return None
        with localcontext() as ctx:
            ctx.prec = 60
            expected = Decimal(self.expected)
            delta = Decimal(self.actual) - expected
            pct = (delta / abs(expected) * 100).quantize(Decimal("0.01")) if expected else None
            return {"delta": format(delta, "f"), "pct": format(pct, "f") if pct is not None else None}


class Card(Strict):
    kind: Kind
    title: Short
    category: str = Field(default="", max_length=80)
    brief: str = Field(default="", max_length=2400)
    tags: list[Short] = Field(default_factory=list, max_length=30)
    links: list[UUID] = Field(default_factory=list, max_length=160)
    sources: list[Source] = Field(default_factory=list, max_length=160)
    state: State = "draft"
    origin: Literal["manual", "assistant", "catalog", "replay"] = "manual"
    due: date | None = None
    owner_label: str = Field(default="", max_length=100)
    forecast: Forecast | None = None
    next_check: str = Field(default="", max_length=800)
    position: Literal["", "support", "oppose", "uncertain"] = ""
    archived: bool = False
    starred: bool = False

    @model_validator(mode="after")
    def consistent(self):
        if len(self.links) != len(set(self.links)):
            raise ValueError("duplicate links")
        if self.kind == "forecast":
            if not self.forecast or self.state != ("locked" if self.forecast.actual is None else "checked"):
                raise ValueError("forecast requires independent review")
        elif self.forecast or self.state in {"locked", "checked"}:
            raise ValueError("inconsistent kind")
        if self.state == "adopted" and self.kind not in {"claim", "sheet"}:
            raise ValueError("only decisions and models can be adopted")
        return self


class Edit(Strict):
    id: UUID
    base: int = Field(ge=0, strict=True)
    card: Card
    # Omit body to change metadata without transporting office data.
    data: dict[str, Any] | None = None
    reason: str = Field(default="", max_length=900)
    confirm: bool = False
    action: Literal["save", "edit", "restore", "organize", "review", "assistant"] = "save"


def _raw(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (RecursionError, ValueError, TypeError) as exc:
        raise Invalid("内容格式或数字超出支持范围，请检查后再保存。") from exc


def _sha(value):
    return sha256(value).hexdigest()


def _init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS analyst_revisions(
        scope TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL, saved TEXT NOT NULL,
        card TEXT NOT NULL, digest TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL,
        checksum TEXT NOT NULL, PRIMARY KEY(scope,id,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS analyst_heads(
        scope TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
        PRIMARY KEY(scope,id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS analyst_parts(
        scope TEXT NOT NULL, digest TEXT NOT NULL, content BLOB NOT NULL, size INTEGER NOT NULL,
        PRIMARY KEY(scope,digest))""")


def _cut(value, parts):
    # Rich document images recur in every auto-save. Store them only once
    # within a project. A structured marker cannot collide with user data.
    if isinstance(value, str) and len(value) > 4096:
        raw = value.encode()
        key = _sha(raw)
        parts[key] = raw
        return {"$analyst_part": key}
    if isinstance(value, list):
        return [_cut(v, parts) for v in value]
    if isinstance(value, dict):
        if "$analyst_part" in value:
            raise Invalid("文档包含保留字段，请检查导入格式。")
        return {k: _cut(v, parts) for k, v in value.items()}
    return value


def _part(db, scope, key):
    row = db.execute("SELECT content FROM analyst_parts WHERE scope=? AND digest=?", (scope, key)).fetchone()
    if not row:
        raise Invalid("版本内容缺失，请保留历史记录并检查存储。")
    raw = zlib.decompress(row[0])
    if _sha(raw) != key:
        raise Invalid("版本内容校验失败，请检查存储。")
    return raw.decode()


def _join(db, scope, value, parts):
    if isinstance(value, list):
        return [_join(db, scope, v, parts) for v in value]
    if isinstance(value, dict):
        if "$analyst_part" in value:
            key = value["$analyst_part"]
            if key not in parts:
                parts[key] = _part(db, scope, key)
            return parts[key]
        return {k: _join(db, scope, v, parts) for k, v in value.items()}
    return value


_HEAD = ("SELECT r.* FROM analyst_heads h JOIN analyst_revisions r "
         "USING(scope,id,revision) WHERE h.scope=?")


def _summary(row):
    card = json.loads(row["card"])
    if _sha(_raw([card, row["digest"]])) != row["checksum"]:
        raise Invalid("记录的版本校验失败，请保留现场。")
    if card["forecast"]:
        card["variance"] = Forecast.model_validate(card["forecast"]).difference()
    return dict(card, id=row["id"], revision=row["revision"], updated_at=row["saved"],
                reason=row["reason"], action=row["action"], digest=row["checksum"])


def _guard(old, edit):
    card = edit.card
    if old and card.kind != old.kind:
        raise Invalid("记录类型不能更改，请另存副本。")
    if old and card.origin != old.origin:
        raise Invalid("创建来源不可更改。")
    # Users in different markets record the local release date. A date still
    # in the future everywhere cannot be a completed observation.
    if card.forecast and card.forecast.released_on:
        if card.forecast.released_on > datetime.now(timezone(timedelta(hours=14))).date():
            raise Invalid("实际披露日不能在未来。尚未披露时请保留预测。")
    if old and card.kind == "forecast":
        fixed = {"metric", "period", "unit", "as_of", "basis", "expected"}
        if card.forecast.model_dump(include=fixed) != old.forecast.model_dump(include=fixed):
            raise work.Conflict("预测已锁定。请建立下一版预测，保留原先的比较基准。")
        if old.forecast.actual is not None and old.forecast != card.forecast and (
                card.forecast.actual is None or not edit.confirm or not edit.reason.strip()):
            raise work.Conflict("已复盘的结果须明确更正并记录理由，不能清空。")
        if not set(_raw(s.model_dump()) for s in old.sources).issubset(_raw(s.model_dump()) for s in card.sources):
            raise Invalid("请保留预测时引用的依据。")
        if card.forecast.actual is not None and old.forecast.actual is None and not edit.confirm:
            raise Invalid("请核对实际值的期间、口径、来源和单位再确认。")
    if not old and card.kind == "forecast" and (card.forecast.actual is not None or not edit.confirm):
        raise Invalid("请先独立锁定预测，再录入实绩。")
    if card.state == "adopted" or (old and old.state == "adopted"):
        if not edit.confirm or not edit.reason.strip() or edit.action == "assistant":
            raise work.Conflict("更改正式判断或模型需要本人确认并说明原因。")
        if card.kind == "claim" and not card.brief.strip():
            raise Invalid("请填写判断内容。")
    if old and card.kind == "claim" and old.brief != card.brief and not edit.reason.strip():
        raise Invalid("更改判断请记录变更原因。")
    if edit.action == "restore" and not edit.reason.strip():
        raise Invalid("恢复版本时请注明原因。")


def _sec_editions(db, scope):
    """Omit failed refreshes. Keep the catalog's original ordinals and digest."""
    if not work.exists(db, "project_sec_versions"):
        return
    seen = {}
    for (raw,) in db.execute("SELECT body FROM project_sec_versions WHERE scope=? ORDER BY rowid", (scope,)):
        record = json.loads(raw)
        group = record["cik"]
        seen[group] = seen.get(group, 0) + 1
        if record["status"] != "complete":
            continue
        yield dict(kind="sec", id=group, version=record["version"], digest=_sha(_raw(record["sources"])),
                   title=record["ticker"] + " · SEC 财务快照", sequence=seen[group],
                   updated_at=record.get("captured_at", record["requested_at"]), role="database",
                   folder="财务快照", preview="已保存披露快照，核对数据来源与报告时点。")


def _source(db, owner, pid, scope, assignments, ref):
    kind = ref.kind
    if kind == "document":
        matched = db.execute(
            "SELECT digest FROM attachments INDEXED BY attachments_metadata WHERE thread=? AND id=?",
            (scope, ref.version),
        ).fetchone()
        if not matched or matched[0] != ref.digest:
            raise work.Unavailable()
        # Resolve the same family as project_asset_versions.document_versions
        # without reading the original document or starting a second transaction.
        origin = db.execute("SELECT origin FROM attachment_origins WHERE object_id=?", (ref.version,)).fetchone()
        report = origin and json.loads(origin[0]).get("research_origin")
        family = "report:" + report["thread_id"] if report else ref.version
        if not report and work.exists(db, "attachment_revisions"):
            record = db.execute("SELECT root FROM attachment_revisions WHERE child=?", (ref.version,)).fetchone()
            if record:
                family = record[0]
        if ref.id != family:
            raise work.Unavailable()
        require_active(access_state(db, scope, "document", ref.version))
    elif kind == "sec":
        if not any(item["version"] == ref.version and item["id"] == ref.id and item["digest"] == ref.digest
                   for item in _sec_editions(db, scope)):
            raise work.Unavailable()
        require_active(access_state(db, scope, "sec", ref.version))
    elif kind == "thread":
        if assignments.get(ref.id) != pid:
            raise work.Unavailable()
    elif kind == "entry":
        row = db.execute("SELECT checksum FROM analyst_revisions WHERE scope=? AND id=? AND revision=?",
                         (scope, ref.id, ref.version)).fetchone()
        if not row or (ref.digest and row[0] != ref.digest):
            raise work.Unavailable()
    elif kind in ("model", "question", "item"):
        # Native document excerpts share the item wire type.
        if kind == "item":
            current = work._latest(db, owner, pid, ref.id)
            if current and current.get("thread_id") and assignments.get(current["thread_id"]) in (None, "", pid) and db.execute(
                "SELECT 1 FROM project_work_log WHERE owner=? AND project=? AND id=? AND revision=?",
                (owner, pid, ref.id, ref.version)
            ).fetchone():
                return
        if work.exists(db, "project_desk_log"):
            row = db.execute("SELECT body FROM project_desk_log WHERE owner=? AND project=? AND id=? AND revision=?",
                             (owner, pid, ref.id, ref.version)).fetchone()
            if row and json.loads(row[0])["kind"] == ("document" if kind == "item" else kind):
                value = json.loads(row[0])
                latest = json.loads(db.execute(
                    "SELECT body FROM project_desk_log WHERE owner=? AND project=? AND id=? ORDER BY revision DESC LIMIT 1",
                    (owner, pid, ref.id)
                ).fetchone()[0])
                if latest.get("removed") or value.get("removed"):
                    raise work.Unavailable()
                if kind == "item":
                    require_active(access_state(db, scope, "document", value["document_id"]))
                return
        raise work.Unavailable()
    elif kind == "field":
        if not work.exists(db, "financial_versions") or not db.execute(
            "SELECT 1 FROM financial_versions WHERE scope=? AND id=? AND rev=?",
            (scope, ref.id, ref.version)
        ).fetchone():
            raise work.Unavailable()
    elif kind == "web" and not ref.url:
        raise Invalid("网页来源需要有效网址。")
    # Disclosure, archive and receipt locators are user annotations, not
    # capabilities. The native readers still verify entitlement on opening.


def _store(db, scope, pieces, budget):
    size = db.execute("SELECT COALESCE(sum(size),0) FROM analyst_parts WHERE scope=?", (scope,)).fetchone()[0]
    for key, raw in pieces.items():
        if db.execute("SELECT 1 FROM analyst_parts WHERE scope=? AND digest=?", (scope, key)).fetchone():
            continue
        size += len(raw)
        if size > budget:
            raise work.Conflict("研究工作区已达容量限制。请保留副本并联系管理员，历史版本不会自动删除。")
        db.execute("INSERT INTO analyst_parts VALUES (?,?,?,?)", (scope, key, zlib.compress(raw, 2), len(raw)))


class AnalystWorkspace:
    def __init__(self, library):
        self.library = library

    def index(self, owner, pid):
        scope = project_scope_id(owner, pid)
        with self.library.documents.connect() as db:
            db.execute("BEGIN")
            work.project(db, owner, pid)
            rows, size = [], 0
            if work.exists(db, "analyst_heads"):
                rows = [_summary(r) for r in db.execute(_HEAD + " ORDER BY r.rowid DESC", (scope,))]
                size = db.execute("SELECT COALESCE(sum(size),0) FROM analyst_parts WHERE scope=?", (scope,)).fetchone()[0]
            return {"items": rows, "bytes": size, "capacity": self.library.documents.max_bytes,
                    "shared": shared(db, owner, pid, scope)}

    def read(self, owner, pid, ident, revision=None):
        scope = project_scope_id(owner, pid)
        with self.library.documents.connect() as db:
            db.execute("BEGIN")
            work.project(db, owner, pid)
            if not work.exists(db, "analyst_heads"):
                raise work.Unavailable()
            if revision is None:
                row = db.execute(_HEAD + " AND h.id=?", (scope, ident)).fetchone()
            else:
                row = db.execute("SELECT * FROM analyst_revisions WHERE scope=? AND id=? AND revision=?",
                                 (scope, ident, revision)).fetchone()
            if not row:
                raise work.Unavailable()
            return dict(_summary(row), data=_join(db, scope, json.loads(_part(db, scope, row["digest"])), {}))

    def versions(self, owner, pid, ident, before=None):
        scope = project_scope_id(owner, pid)
        with self.library.documents.connect() as db:
            db.execute("BEGIN")
            work.project(db, owner, pid)
            if not work.exists(db, "analyst_heads"):
                raise work.Unavailable()
            rows = db.execute(
                "SELECT * FROM analyst_revisions WHERE scope=? AND id=? AND revision<? ORDER BY revision DESC LIMIT 31",
                (scope, ident, before or 2**63 - 1)
            ).fetchall()
            return {"items": [_summary(r) for r in rows[:30]], "before": rows[29]["revision"] if len(rows) > 30 else None}

    def save(self, owner, pid, edit: Edit, *, precondition=None):
        scope, ident = project_scope_id(owner, pid), str(edit.id)
        card = edit.card.model_dump(mode="json")
        header = _raw(card)
        if len(header) > MAX_HEADER:
            raise Invalid("目录信息超过 96 KB，请减少引用数量或缩短摘要。")
        pieces, payload = {}, None
        if edit.data is not None:
            if len(_raw(edit.data)) > MAX_BYTES:
                raise Invalid("单个工作文件超过 24 MB，未写入。请压缩图片或拆分工作簿。")
            value = _raw(_cut(edit.data, pieces))
            payload = _sha(value)
            pieces[payload] = value
        with self.library.documents.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _, assigned = work.project(db, owner, pid, write=True)
            _init(db)
            if precondition is not None:
                precondition(db, assigned)
            row = db.execute(_HEAD + " AND h.id=?", (scope, ident)).fetchone()
            if not payload:
                if not row:
                    raise Invalid("创建时须包含文件内容。")
                payload = row["digest"]
            checksum = _sha(_raw([card, payload]))
            if row and checksum == row["checksum"] and edit.base in (row["revision"], row["revision"] - 1):
                return _summary(row)
            if edit.base != (row["revision"] if row else 0):
                raise work.Conflict("另一窗口已经保存了新版本。可另存副本，或载入新版后合并。")
            old = Card.model_validate_json(row["card"]) if row else None
            _guard(old, edit)
            if card["archived"] and shared(db, owner, pid, scope).get(ident, {}).get("active"):
                raise work.Conflict("归档前请先停止本版本的 AI 复用。")
            if old and old.kind == "forecast" and row["digest"] != payload:
                raise work.Conflict("已锁定的预测不能替换原始内容。请单独建立新预测。")
            if ident in card["links"]:
                raise Invalid("不支持将记录关联到自身。")
            for target in card["links"]:
                if not db.execute("SELECT 1 FROM analyst_heads WHERE scope=? AND id=?", (scope, target)).fetchone():
                    raise work.Unavailable()
            for ref in edit.card.sources:
                if not old or ref not in old.sources:
                    _source(db, owner, pid, scope, assigned, ref)
            forecast = edit.card.forecast
            if forecast and forecast.proof and (not old or forecast.proof != old.forecast.proof):
                _source(db, owner, pid, scope, assigned, forecast.proof)
            _store(db, scope, pieces, self.library.documents.max_bytes)
            revision = edit.base + 1
            db.execute("INSERT INTO analyst_revisions VALUES(?,?,?,?,?,?,?,?,?)",
                       (scope, ident, revision, work.now(), header.decode(), payload, edit.action,
                        edit.reason.strip(), checksum))
            db.execute("INSERT INTO analyst_heads VALUES(?,?,?) ON CONFLICT(scope,id) DO UPDATE SET revision=excluded.revision",
                       (scope, ident, revision))
            return _summary(db.execute(_HEAD + " AND h.id=?", (scope, ident)).fetchone())


class Publication(Strict):
    revision: int = Field(ge=1, strict=True)
    previous: int = Field(ge=0, strict=True)
    title: str = Field(default="", max_length=135)
    text: str = Field(default="", max_length=14000)
    confirm: Literal[True]
    stop: bool = False


def shared(db, owner, pid, scope):
    if not work.exists(db, "analyst_shared"):
        return {}
    rows = db.execute(
        "SELECT link.id,link.revision,r.body FROM analyst_shared link JOIN project_desk_log r "
        "ON r.id=link.excerpt AND r.owner=? AND r.project=? WHERE link.scope=? AND r.revision="
        "(SELECT max(x.revision) FROM project_desk_log x WHERE x.owner=r.owner AND x.project=r.project AND x.id=r.id)",
        (owner, pid, scope),
    )
    result = {}
    for ident, version, raw in rows:
        row = json.loads(raw)
        doc = row["document_id"]
        result[ident] = {
            "id": row["id"], "revision": row["revision"], "version": version, "document": doc,
            "active": not row.get("removed") and access_state(db, scope, "document", doc) == "active",
            "title": row["title"],
        }
    return result


def publish(library, owner, pid, ident, request: Publication):
    """Publish only the analyst-approved text, never a whole private office buffer.

    The original is a new immutable project memo. The existing excerpt reader,
    access controls, time filters and search tools govern the published edition.
    Withdrawal removes the excerpt from discovery and retains audit history.
    """
    from uuid import uuid4
    from . import research_desk as desk
    from .task_attachments import parse_document
    import re

    scope = project_scope_id(owner, pid)
    with library.documents.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _, assignments = work.project(db, owner, pid, write=True)
        if not work.exists(db, "analyst_heads"):
            raise work.Unavailable()
        row = db.execute(_HEAD + " AND h.id=?", (scope, ident)).fetchone()
        if not row:
            raise work.Unavailable()
        if request.revision != row["revision"]:
            raise work.Conflict("已有新版本，请核对后重新选择。")
        card = Card.model_validate_json(row["card"])
        previous = shared(db, owner, pid, scope).get(ident)
        if (previous["revision"] if previous else 0) != request.previous:
            raise work.Conflict("复用设置已变，请重新读取。")
        if request.stop:
            if not previous or not previous["active"]:
                raise work.Conflict("此版本未开启复用。")
            original = json.loads(db.execute(
                "SELECT body FROM project_desk_log WHERE owner=? AND project=? AND id=? AND revision=?",
                (owner, pid, previous["id"], request.previous)
            ).fetchone()[0])
            desk.append_version(db, owner, pid, "document", dict(original, removed=True))
        else:
            title = request.title.strip()
            if not title or not request.text.strip() or card.archived or card.kind in ("folder", "settings"):
                raise Invalid("请选择有效记录并填写复用标题和内容。")
            for ref in card.sources:
                _source(db, owner, pid, scope, assignments, ref)
            if card.forecast and card.forecast.proof:
                _source(db, owner, pid, scope, assignments, card.forecast.proof)
            actor = {"manual": "研究员整理", "assistant": "AI 草稿", "replay": "历史回放", "catalog": "整理建议"}[card.origin]
            status = "已明确采用" if card.state == "adopted" else "供研究参考，未经正式采纳"
            label = f"{actor} · {status} · 原工作文件 v{request.revision}"
            intro = f"# {title}\n\n{label}\n\n"
            footer = f"\n\n工作文件 {ident} · {row['checksum']}\n"
            body = (intro + request.text.strip() + footer).encode()
            filename = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", title) + f" · 研究摘要 v{request.revision}.md"
            pages, kind = parse_document(filename, body)
            text = "\n\n".join(page["text"] for page in pages)
            if not text or len(text) > 16000:
                raise Invalid("复用内容过长，请选择较短且能独立理解的段落。")
            doc = "UPLOAD::" + uuid4().hex
            excerpt = desk.Excerpt(document_id=doc, digest=_sha(body), sha256=work.digest(text),
                                   start=0, end=len(text), title=title)
            library.documents.insert_document(db, scope, doc, filename, kind, body, pages)
            record = dict(excerpt.model_dump(), revision=request.previous)
            if previous:
                record["id"] = previous["id"]
            saved = desk.append_version(db, owner, pid, "document", record)
            db.execute("CREATE TABLE IF NOT EXISTS analyst_shared("
                       "scope TEXT, id TEXT, revision INTEGER, excerpt TEXT, PRIMARY KEY(scope,id))")
            db.execute("INSERT INTO analyst_shared VALUES(?,?,?,?) ON CONFLICT(scope,id) "
                       "DO UPDATE SET revision=excluded.revision", (scope, ident, request.revision, saved["id"]))
        return shared(db, owner, pid, scope)[ident]


def materials(library, owner, pid):
    """One metadata pass. No original bytes, archived transcript or capture rows."""
    from .project_asset_versions import document_versions
    from .research_filing import current
    scope = library.scope(owner, pid)
    latest = {}
    for row in document_versions(library.documents, scope):
        family = row["version_info"]["family"]
        if family not in latest or row["version_info"]["sequence"] > latest[family]["version_info"]["sequence"]:
            latest[family] = row
    with library.documents.connect() as db:
        db.execute("BEGIN")
        work.project(db, owner, pid)
        filing = current(db, owner, pid)
        catalog = []
        for family, row in latest.items():
            if row["access_status"] != "active" or access_state(db, scope, "document", row["document_id"]) != "active":
                continue
            meta = row.get("project_origin") or {}
            label = filing["files"].get("document/" + family, {})
            summary = row.get("excerpt", "")
            catalog.append(dict(
                kind="document", id=family, version=row["document_id"], digest=row["digest"],
                title=row["name"], sequence=row["version_info"]["sequence"], updated_at=row["created_at"],
                role=label.get("role") or ("report" if meta.get("research_origin") else
                     "capture" if meta.get("asset_capture") else "working"),
                folder=label.get("folder", ""), preview=summary[:300],
            ))
        snapshots = {item["id"]: item for item in _sec_editions(db, scope)}
        catalog.extend(item for item in snapshots.values()
                       if access_state(db, scope, "sec", item["version"]) == "active")
        return {"items": catalog, "filing": filing["revision"], "folders": filing["folders"]}
