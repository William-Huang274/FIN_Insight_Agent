"""Project-scoped, immutable financial inputs and incremental calculation receipts."""

from __future__ import annotations
from contextlib import nullcontext
import ast, hashlib, json, re, sqlite3
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4
from typing import Literal

from pydantic import Field
from . import project_work as work, research_desk as desk
from .project_asset_access import access_state, require_active, ProjectAssetUnavailable
from .source_bound_calculator import parse_calculation, run_calculation


class Edit(desk.Strict):
    id: UUID | None = None
    revision: int = Field(default=0, ge=0, strict=True)
    kind: Literal["assumption", "formula", "external"]
    title: desk.Short
    period: desk.Small
    unit: desk.Unit
    reason: desk.Text
    value: str = Field(default="", max_length=60)
    expression: str = Field(default="", max_length=180)
    args: dict[str, UUID] = Field(default_factory=dict, max_length=16)
    versions: dict[str, int] = Field(default_factory=dict, max_length=16)
    comparison: str = Field(default="", max_length=500)
    document: UUID | None = None
    document_revision: int = Field(default=0, ge=0)
    base: UUID | None = None
    base_revision: int = Field(default=0, ge=0)
    preview_key: str = Field(default="", max_length=64)
    occurrence: int = Field(default=0, ge=0)


def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def check(ok, message):
    if not ok:
        raise work.Conflict(message)


def schema(db):
    for ddl in (
        "CREATE TABLE IF NOT EXISTS financial_versions(scope TEXT,id TEXT,rev INTEGER,body TEXT,PRIMARY KEY(scope,id,rev))",
        "CREATE TABLE IF NOT EXISTS financial_edges(scope TEXT,child TEXT,rev INTEGER,parent TEXT,version INTEGER,PRIMARY KEY(scope,child,rev,parent))",
        "CREATE INDEX IF NOT EXISTS financial_users ON financial_edges(scope,parent,child,rev)",
        "CREATE TABLE IF NOT EXISTS financial_notes(scope TEXT,id TEXT,rev INTEGER,body TEXT,PRIMARY KEY(scope,id,rev))",
        "CREATE TABLE IF NOT EXISTS financial_reviews(scope TEXT,id TEXT,rev INTEGER,at TEXT,PRIMARY KEY(scope,id,rev))",
        "CREATE TABLE IF NOT EXISTS financial_grants(scope TEXT,id TEXT,rev INTEGER,allowed INTEGER,at TEXT)",
        "CREATE INDEX IF NOT EXISTS financial_permissions ON financial_grants(scope,id,rev)",
        "CREATE TABLE IF NOT EXISTS financial_reads(scope TEXT,id TEXT,rev INTEGER,thread TEXT,run TEXT,PRIMARY KEY(scope,id,rev,thread,run))",
        "CREATE TABLE IF NOT EXISTS financial_imports(scope TEXT,version TEXT,kind TEXT,body TEXT,PRIMARY KEY(scope,version,kind))",
    ):
        db.execute(ddl)


def one(db, scope, id, rev=None):
    row = db.execute(
        "SELECT body FROM financial_versions WHERE scope=? AND id=? "
        + ("AND rev=?" if rev is not None else "ORDER BY rev DESC LIMIT 1"),
        (scope, id, rev) if rev is not None else (scope, id),
    ).fetchone()
    if not row:
        raise work.Unavailable()
    return json.loads(row[0])


def heads(db, scope):
    return {
        x["id"]: x
        for (body,) in db.execute(
            "SELECT v.body FROM financial_versions v JOIN (SELECT id,max(rev) rev FROM financial_versions WHERE scope=? GROUP BY id) h USING(id,rev) WHERE scope=?",
            (scope, scope),
        )
        for x in [json.loads(body)]
    }


def add(db, s, row):
    db.execute(
        "INSERT INTO financial_versions VALUES(?,?,?,?)",
        (s, row["id"], row["revision"], encode(row)),
    )
    for ref in set((v["id"], v["revision"]) for v in row.get("inputs", {}).values()):
        db.execute(
            "INSERT INTO financial_edges VALUES(?,?,?,?,?)",
            (s, row["id"], row["revision"], *ref),
        )
    return row


def permitted(db, s, row):
    grant = db.execute(
        "SELECT allowed FROM financial_grants WHERE scope=? AND id=? AND rev=? ORDER BY rowid DESC LIMIT 1",
        (s, row["id"], row["revision"]),
    ).fetchone()
    return bool(grant and grant[0])


def closure(db, s, row):
    result = {}

    def visit(r):
        key = r["id"], r["revision"]
        if key in result:
            return
        check(len(result) < 256, "依赖超过 256 项，请拆分公式。")
        result[key] = r
        for ref in list(r.get("inputs", {}).values()) + (
            [r["base"]] if r.get("base") else []
        ):
            visit(one(db, s, ref["id"], ref["revision"]))

    visit(row)
    return list(result.values())


def dimensions(expr, inputs):
    try:
        root = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError):
        raise work.Conflict("公式解析失败，请使用 A 到 P、括号及四则运算。") from None
    seen = set()

    def visit(n):
        if isinstance(n, ast.Name) and re.fullmatch("[A-P]", n.id) and n.id in inputs:
            seen.add(n.id)
            return inputs[n.id]["unit"]
        check(
            isinstance(n, ast.BinOp),
            "仅支持已绑定的 A 到 P 与四则运算。常数请另建假设。",
        )
        a, b = visit(n.left), visit(n.right)
        if isinstance(n.op, (ast.Add, ast.Sub)):
            check(a == b, "相加减的币种、单位和数量级须相同。")
            return a
        if isinstance(n.op, ast.Div):
            check(a == b or b == "倍", "除法请统一单位，或除以倍数。")
            return "倍" if a == b else a
        check(
            isinstance(n.op, ast.Mult) and "倍" in (a, b),
            "乘法需要一个倍数输入。百分比请先换算为倍数。",
        )
        return b if a == "倍" else a

    unit = visit(root.body)
    check(seen == set(inputs), "变量与绑定不一致。")
    return unit


def operand(row, store):
    if row["kind"] == "formula":
        r = row["receipt"]
        sid = r["calculation_id"]
        store[sid] = r
        return dict(source_id=sid)
    if row["kind"] == "sec":
        x = row["source"]
        sid = "FIELD::" + row["id"] + ":" + str(row["revision"])
        # Bind the exact observed token before converting units. Never promote it to S2.
        store[sid] = dict(
            result_state="source_bound_passage",
            writer_citable=True,
            passage=x["raw"],
            source_locator=x["locator"],
            source_url=x["url"],
            content_sha256=x["sha256"],
            ticker=x["ticker"],
            period_end=x["end"],
            publication_date=x["filed"],
            unit=x["raw_unit"],
        )
        op = dict(source_id=sid, literal=x["raw"].replace(",", ""), quote=x["raw"])
        receipt = run_calculation(
            parse_calculation(
                dict(
                    expression=x["conversion"],
                    operands={"A": op},
                    result_unit=row["unit"],
                    rationale="按申报原值及披露单位换算为亿美元",
                )
            ),
            store.__getitem__,
        )
        check(
            Decimal(receipt["value_decimal"]) == Decimal(row["value"]),
            "原值换算不一致。",
        )
        store[receipt["calculation_id"]] = receipt
        return dict(source_id=receipt["calculation_id"])
    return dict(
        literal=row["value"],
        assumption_note=(
            "第三方输入，须另行核实。" if row["kind"] == "external" else "假设。"
        )
        + row["reason"],
    )


def compute(row, parents):
    expr = row["expression"]
    check(dimensions(expr, parents) == row["unit"], "结果单位与算式不一致。")
    check(
        bool(row.get("comparison"))
        or all(p["period"] == row["period"] for p in parents.values()),
        "跨期须说明时点、累计或单季的比较口径。",
    )
    issuers = set(i for p in parents.values() for i in p.get("issuers", []))
    check(len(issuers) < 2 or row.get("comparison"), "跨主体计算须说明比较口径。")
    store = {}
    try:
        receipt = run_calculation(
            parse_calculation(
                dict(
                    expression=expr,
                    operands={k: operand(p, store) for k, p in parents.items()},
                    result_unit=row["unit"],
                    rationale=row["reason"],
                )
            ),
            store.__getitem__,
        )
    except (ValueError, ArithmeticError, KeyError) as exc:
        raise work.Conflict("计算器拒绝该公式，请检查变量、数值范围和零分母。") from exc
    flags = sorted(set(f for p in parents.values() for f in p["flags"]))
    return dict(
        row,
        inputs={
            k: dict(id=p["id"], revision=p["revision"]) for k, p in parents.items()
        },
        value=receipt["value_decimal"],
        receipt=receipt,
        flags=flags,
        issuers=sorted(issuers),
    )


def cascade(db, s, updated, reason):
    # Only traverse edges belonging to current heads. Evaluate diamonds once.
    changed = set(updated)
    todo = list(updated)
    while todo:
        parent = todo.pop()
        for (child,) in db.execute(
            "SELECT child FROM financial_edges e WHERE scope=? AND parent=? AND rev=(SELECT max(rev) FROM financial_versions WHERE scope=e.scope AND id=e.child)",
            (s, parent),
        ):
            if child not in changed:
                changed.add(child)
                todo.append(child)
    pending = changed - set(updated)
    while pending:
        before = len(pending)
        for key in sorted(pending):
            old = one(db, s, key)
            if any(ref["id"] in pending for ref in old["inputs"].values()):
                continue
            parents = {k: one(db, s, v["id"]) for k, v in old["inputs"].items()}
            row = compute(
                dict(
                    old,
                    revision=old["revision"] + 1,
                    updated_at=work.now(),
                    change=reason,
                    review=True,
                ),
                parents,
            )
            add(db, s, row)
            updated.append(key)
            pending.remove(key)
        check(len(pending) < before, "公式存在循环依赖。")
    return updated


class Register:
    def __init__(self, lib, owner, pid, cutoff=None, *, connection=None):
        self.lib, self.owner, self.pid, self.cutoff = lib, owner, str(pid), cutoff
        self.s = lib.scope(owner, self.pid)
        self.checked = {}
        with (
            nullcontext(connection)
            if connection is not None
            else lib.documents.connect()
        ) as db:
            schema(db)

    def lock(self, db):
        db.execute("BEGIN IMMEDIATE")
        work.project(db, self.owner, self.pid, write=True)

    def source(self, db, r, filings=None):
        if r["kind"] != "sec":
            desk.dated(r["updated_at"], self.cutoff)
        if r["kind"] == "sec":
            x = r["source"]
            desk.dated(x["filed"], self.cutoff)
            version = x["version"]
            if filings is None:
                filings = {}
            if version not in filings:
                filings[version] = None
                require_active(access_state(db, self.s, "sec", version))
                saved = db.execute(
                    "SELECT body FROM project_sec_versions WHERE scope=? AND version=?",
                    (self.s, version),
                ).fetchone()
                meta = json.loads(saved[0]) if saved else {}
                if meta.get("status") == "complete":
                    filings[version] = meta.get("cik")
            if not filings[version] or filings[version] != x["cik"]:
                raise ProjectAssetUnavailable("原件版本不可核对。")
            from .financial_disclosures import verify

            verify(self.lib, self.s, x, self.checked)
        elif r["kind"] == "external":
            x = r["source"]
            from .project_asset_access import _document_access

            require_active(_document_access(db, x["origin"]))
            if not work.exists(db, "project_desk_log"):
                raise work.Unavailable()
            last = db.execute(
                "SELECT body FROM project_desk_log WHERE owner=? AND project=? AND id=? ORDER BY revision DESC LIMIT 1",
                (self.owner, self.pid, x["excerpt"]),
            ).fetchone()
            if not last or json.loads(last[0]).get("removed"):
                raise work.Unavailable()
            dep = x["origin"]
            if dep.get("research_origin"):
                raise work.Unavailable()
        return r["kind"] != "external" or permitted(db, self.s, r)

    def inspect(self, db, r, filings=None):
        allrows = closure(db, self.s, r)
        ok = all([self.source(db, x, filings) for x in allrows])
        pending = any(
            x.get("review")
            and not db.execute(
                "SELECT 1 FROM financial_reviews WHERE scope=? AND id=? AND rev=?",
                (self.s, x["id"], x["revision"]),
            ).fetchone()
            for x in allrows
        )
        return dict(r, allowed=ok, pending=pending), allrows

    def external(self, b):
        snap = desk.Desk(self.lib, ".", None, self.owner, self.pid).snapshot()
        rec = snap.record("document", str(b.document), b.document_revision)
        _, text, dep = desk.excerpt(self.lib, self.owner, self.pid, rec, None)
        check(
            not dep.get("research_origin"),
            "请选独立上传的原始文件。研究转存材料需按原研究权限读取。",
        )
        matches = list(
            re.finditer(
                r"(?<![\d.,])[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d)", text
            )
        )
        check(b.occurrence < len(matches), "无法定位选段中的数字。")
        m = matches[b.occurrence]
        return dict(
            document_id=rec["document_id"],
            excerpt=rec["id"],
            revision=rec["revision"],
            origin=dep,
            raw=m.group(),
            start=rec["start"] + m.start(),
            end=rec["start"] + m.end(),
            quote=text[max(0, m.start() - 55) : m.end() + 55],
            url=desk.link(self.pid, view="network", document=rec["id"]),
        )

    def edit(self, b, preview=False):
        s = self.s
        src = self.external(b) if b.kind == "external" else None
        with self.lib.documents.connect() as db:
            self.lock(db)
            key = str(b.id or uuid4())
            old = one(db, s, key) if b.id else None
            check(
                (old or {}).get("revision", 0) == b.revision
                and (not old or old["kind"] == b.kind),
                "版本已变化，请刷新并核对修改。",
            )
            if old:
                self.inspect(db, old)
                check(
                    not (
                        b.kind == "assumption"
                        and b.value != old["value"]
                        and b.reason == old["reason"]
                    ),
                    "修改假设值时请填写新的理由。",
                )
            row = dict(
                id=key,
                kind=b.kind,
                title=b.title,
                period=b.period,
                unit=b.unit,
                reason=b.reason,
                revision=b.revision + 1,
                updated_at=work.now(),
                change=b.reason,
            )
            if b.kind == "formula":
                check(
                    not b.value and not b.document and set(b.args) == set(b.versions),
                    "请绑定每项输入的具体版本。",
                )
                parents = {}
                for name, id in b.args.items():
                    r = one(db, s, str(id))
                    check(r["revision"] == b.versions[name], "输入已经更新，请刷新。")
                    _, tree = self.inspect(db, r)
                    check(not any(x["id"] == key for x in tree), "公式不能循环引用。")
                    parents[name] = r
                row = compute(
                    dict(row, expression=b.expression, comparison=b.comparison), parents
                )
            else:
                check(
                    not b.args and not b.expression and not b.versions,
                    "数值节点不能提交算式。",
                )
                if src:
                    check(not b.value, "第三方数值须从原文读取。")
                    row.update(
                        source=src,
                        value=src["raw"].replace(",", "").replace("−", "-"),
                        flags=["external"],
                    )
                else:
                    check(not b.document, "假设请独立记录。")
                    row.update(value=b.value, flags=["assumption"])
                    base = (old or {}).get("base")
                    if b.base:
                        check(not old, "修订不能改写原始来源。")
                        base = dict(id=str(b.base), revision=b.base_revision)
                    if base:
                        origin = one(db, s, base["id"], base["revision"])
                        _, tree = self.inspect(db, origin)
                        row.update(
                            base=base,
                            flags=sorted(set(origin["flags"] + ["assumption"])),
                            issuers=origin.get("issuers", []),
                        )
                check(
                    re.fullmatch(r"[+-]?\d{1,30}(?:\.\d{1,16})?", row["value"]),
                    "请输入有效十进制数。",
                )
            add(db, s, row)
            affected = cascade(db, s, [key], "上游更新 · " + b.title)
            result = []
            for id in affected:
                r = self.inspect(db, one(db, s, id))[0]
                prev = one(db, s, id, r["revision"] - 1) if r["revision"] > 1 else None
                result.append(
                    dict(r, previous=prev and self.inspect(db, prev)[0]["value"])
                )
            # Ignore generated identifiers and timestamps. Compare all impacts inside the write transaction.
            impact = [
                {
                    k: v
                    for k, v in r.items()
                    if k not in ("updated_at", "receipt")
                    and not (k == "id" and not b.id and r is result[0])
                }
                for r in result
            ]
            stamp = hashlib.sha256(encode(impact).encode()).hexdigest()
            check(
                not b.preview_key or stamp == b.preview_key,
                "预览后依赖或授权已有变化，请重新试算。",
            )
            if preview:
                db.rollback()
            return dict(row=result[0], affected=result, preview_key=stamp)

    def note(self, b):
        key = str(b.id or uuid4())
        with self.lib.documents.connect() as db:
            self.lock(db)
            current = db.execute(
                "SELECT max(rev) FROM financial_notes WHERE scope=? AND id=?",
                (self.s, key),
            ).fetchone()[0]
            check(
                (current or 0) == b.revision and bool(current) == bool(b.id),
                "跟踪记录已变，请刷新。",
            )
            for ref in b.refs:
                row = one(db, self.s, str(ref.id))
                check(row["revision"] == ref.revision, "依赖已变化，请重新核对。")
                self.inspect(db, row)
            db.execute(
                "INSERT INTO financial_notes VALUES(?,?,?,?)",
                (
                    self.s,
                    key,
                    b.revision + 1,
                    encode(
                        dict(
                            text=b.text,
                            refs=[r.model_dump(mode="json") for r in b.refs],
                            updated_at=work.now(),
                        )
                    ),
                ),
            )
        return dict(id=key, revision=b.revision + 1)

    def action(self, id, rev, action):
        with self.lib.documents.connect() as db:
            self.lock(db)
            r = one(db, self.s, id, rev)
            self.inspect(db, r)
            if action == "review":
                check(one(db, self.s, id)["revision"] == rev, "请核对最新版本。")
                db.execute(
                    "INSERT OR IGNORE INTO financial_reviews VALUES(?,?,?,?)",
                    (self.s, id, rev, work.now()),
                )
            else:
                check(r["kind"] == "external", "仅能调整第三方原值的复用授权。")
                db.execute(
                    "INSERT INTO financial_grants VALUES(?,?,?,?,?)",
                    (self.s, id, rev, int(action == "allow"), work.now()),
                )
        return dict(ok=True)

    def catalog(self, id=None, *, connection=None):
        with (
            nullcontext(connection)
            if connection is not None
            else self.lib.documents.connect()
        ) as db:
            # Share filing metadata only within this read snapshot. Recheck each
            # field's date, issuer and file digest, including historical inputs.
            db.execute("BEGIN")
            filings = {}
            self.checked.clear()
            current = {} if id or self.cutoff else heads(db, self.s)
            if self.cutoff and not id:
                # Pick the latest visible filing as of the requested date, even after a restatement.
                current = {}
                for (body,) in db.execute(
                    "SELECT body FROM financial_versions WHERE scope=? ORDER BY rev",
                    (self.s,),
                ):
                    candidate = json.loads(body)
                    try:
                        desk.dated(
                            candidate.get("source", {}).get("filed")
                            or candidate["updated_at"],
                            self.cutoff,
                        )
                    except work.Unavailable:
                        continue
                    current[candidate["id"]] = candidate
            out = []
            missing = 0
            rows = (
                current.values()
                if not id
                else [
                    json.loads(t[0])
                    for t in db.execute(
                        "SELECT body FROM financial_versions WHERE scope=? AND id=? ORDER BY rev DESC",
                        (self.s, id),
                    )
                ]
            )
            if id and rows:
                current[id] = rows[0]
            for r in rows:
                try:
                    item, _ = self.inspect(db, r, filings)
                except (work.Unavailable, ProjectAssetUnavailable, KeyError, OSError):
                    missing += 1
                    continue
                item["current"] = current[r["id"]]["revision"] == r["revision"]
                out.append(item)
            visible = {r["id"] for r in out}
            reviews = []
            if not id:
                _, assigned = work.project(db, self.owner, self.pid)
                for k, v, tid, run in db.execute(
                    "SELECT id,rev,thread,run FROM financial_reads WHERE scope=?",
                    (self.s,),
                ):
                    if k not in visible or assigned.get(tid) != self.pid:
                        continue
                    try:
                        self.inspect(db, one(db, self.s, k, v), filings)
                    except (
                        work.Unavailable,
                        ProjectAssetUnavailable,
                        KeyError,
                        OSError,
                    ):
                        continue
                    reviews.append(
                        dict(
                            id=k,
                            revision=v,
                            thread=tid,
                            run=run,
                            current=current[k]["revision"],
                        )
                    )
            labels = []
            for key, rev, body in db.execute(
                "SELECT id,rev,body FROM financial_notes WHERE scope=? ORDER BY rowid DESC",
                (self.s,),
            ):
                note = json.loads(body)
                refs = note["refs"]
                if not all(v["id"] in visible for v in refs):
                    continue
                try:
                    for v in refs:
                        self.inspect(
                            db, one(db, self.s, v["id"], v["revision"]), filings
                        )
                except (work.Unavailable, ProjectAssetUnavailable, KeyError, OSError):
                    continue
                labels.append(
                    dict(
                        note,
                        id=key,
                        revision=rev,
                        stale=any(
                            current[v["id"]]["revision"] != v["revision"] for v in refs
                        ),
                    )
                )
            return dict(
                notes=labels,
                rows=sorted(
                    out,
                    key=lambda x: (
                        x.get("source", {}).get("end", ""),
                        x["updated_at"],
                        x["revision"],
                    ),
                    reverse=True,
                ),
                unavailable=missing,
                reads=reviews,
            )

    def resolve(self, id, rev):
        with self.lib.documents.connect() as db:
            r, tree = self.inspect(db, one(db, self.s, id, rev))
            check(r["allowed"], "所选版本含未获准复用的第三方字段。")
            # Stable old versions remain reproducible. Never substitute a newer input silently.
            rows = [
                {k: v for k, v in x.items() if k != "receipt"}
                | (
                    {"calculation_id": x["receipt"]["calculation_id"]}
                    if "receipt" in x
                    else {}
                )
                for x in tree
            ]
            text = encode(
                dict(
                    selected=id,
                    revision=rev,
                    records=rows,
                    notice="用户指定的固定版本。假设和含假设的计算只供情景分析。第三方仅获准引用。核对来源和口径，不能据此认定用户已采纳。",
                )
            )
            return dict(
                title=r["title"],
                text=text,
                url=desk.link(self.pid, view="scenarios", field=id, revision=rev),
            )


def authorized(db, path, dep, *, checked=None):
    # Re-check every pinned leaf at dispatch, including historical grants and original bytes.
    from .project_library import project_scope_id
    from pathlib import Path
    from types import SimpleNamespace

    reg = object.__new__(Register)
    reg.owner = dep["owner"]
    reg.pid = dep["scope_project"]
    reg.s = project_scope_id(reg.owner, reg.pid)
    reg.cutoff = None
    # Only identical files in this single authorization pass share bytes.
    # The scope, grant, source metadata and expected hash are checked per leaf.
    reg.checked = checked if checked is not None else {}
    reg.lib = SimpleNamespace(documents=SimpleNamespace(root=Path(path).parent))
    try:
        return reg.inspect(db, one(db, reg.s, dep["field"], dep["revision"]))[0][
            "allowed"
        ]
    except (
        work.Unavailable,
        ProjectAssetUnavailable,
        work.Conflict,
        KeyError,
        OSError,
        ValueError,
    ):
        return False


def record_reads(lib, owner, pid, refs, tid, run):
    s = lib.scope(owner, pid)
    with lib.documents.connect() as db:
        for r in refs:
            if r["kind"] == "field":
                db.execute(
                    "INSERT OR IGNORE INTO financial_reads VALUES(?,?,?,?,?)",
                    (s, r["id"], r["revision"], str(tid), str(run or "")),
                )


def changes(desk, prior):
    refs = {
        (x["field"], x["revision"])
        for x in prior
        if x.get("field")
        and x.get("owner") == desk.owner
        and x.get("scope_project") == desk.pid
    }
    if not refs:
        return ""
    reg = Register(desk.lib, desk.owner, desk.pid, desk.cutoff)
    stale = []
    with desk.lib.documents.connect() as db:
        for key, v in sorted(refs):
            latest = one(db, reg.s, key)
            if latest["revision"] == v:
                continue
            try:
                row, _ = reg.inspect(db, latest)
                if not row["allowed"]:
                    continue
            except (work.Unavailable, ProjectAssetUnavailable, KeyError, OSError):
                continue
            stale.append(dict(id=key, previous=v, current=latest["revision"]))
    if not stale:
        return ""
    return (
        "\n此前读取的财务字段已有修订。旧数仅供回看，不得当成现行值。若本轮明确指定历史版请标明版本，否则请核对最新依据再作判断。"
        + encode(stale)
        + "\n"
    )
