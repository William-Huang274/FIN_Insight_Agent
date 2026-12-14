"""Version pointers for project use. Resolve all display text under current access."""

import asyncio
import json
import re

from . import project_work as work, research_desk as desk, financial_register as fin
from .project_asset_access import ProjectAssetUnavailable
from .research_archive import Archive

DENIED = (work.Conflict, work.Unavailable, ProjectAssetUnavailable, KeyError)
KINDS = ("field", "item", "model", "question", "archive", "correction")


def ref(kind, ident, revision):
    return dict(kind=kind, id=ident, revision=revision)


def expand(d, items):
    """Include pinned upstream versions without conflating use with endorsement."""
    result = {}

    def add(k, i, v):
        if i:
            result[k, i, v] = ref(k, i, v)

    for x in items:
        k, i, v = (x[t] for t in ("kind", "id", "revision"))
        add(k, i, v)
        if k == "field":
            for row in json.loads(x["text"])["records"]:
                add("field", row["id"], row["revision"])
        if k == "model":
            model = d.records[i, v]
            add("question", *desk.endpoint(model, "question"))
            for param in model["parameters"]:
                add("item", *desk.endpoint(param, "item"))
                add("field", *desk.endpoint(param, "field"))
            for src in json.loads(x["text"]).get("field_sources", []):
                for row in json.loads(src["text"])["records"]:
                    add("field", row["id"], row["revision"])
        for note in x.get("corrections", []):
            add("correction", note["id"], note["revision"])
            add("item", *desk.endpoint(note, "item"))
            for e in note["evidence"]:
                add("item", e["id"], e["revision"])
    return list(result.values())


def log(d, tid, run, mode, refs):
    if not refs or not run:
        return
    s = d.lib.scope(d.owner, d.pid)
    with d.lib.documents.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS project_reads(
            scope TEXT,thread TEXT,run TEXT,mode TEXT,kind TEXT,id TEXT,rev INTEGER,at TEXT,
            PRIMARY KEY(scope,thread,run,mode,kind,id,rev))""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS project_read_input ON project_reads(scope,kind,id,rev)"
        )
        db.executemany(
            "INSERT OR IGNORE INTO project_reads VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    s,
                    str(tid),
                    str(run),
                    mode,
                    r["kind"],
                    r["id"],
                    r["revision"],
                    work.now(),
                )
                for r in refs
            ],
        )


def tracked_read(store, d, tid, run, mode, items):
    """Freeze the head observed at read time, even if a historical version was requested."""
    refs = expand(d, items)
    watches = []
    with d.lib.documents.connect() as db:
        for r in refs:
            k, i = r["kind"], r["id"]
            if k == "correction":
                continue
            row = (
                fin.one(db, d.lib.scope(d.owner, d.pid), i)
                if k == "field"
                else d.work["items"].get(i) or d.latest.get(i)
            )
            if not row:
                raise work.Unavailable()
            dep = d.scope(watch=k, id=i, observed=row["revision"])
            if k == "item":
                dep["review_stamp"] = review_stamp(d.log, i)
            watches.append((str(tid), json.dumps(dep, sort_keys=True)))
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if work.exists(db, "correction_runs"):
            current = db.execute(
                "SELECT run FROM correction_runs WHERE thread=?", (str(tid),)
            ).fetchone()
            if current and run and current[0] == str(run):
                db.executemany(
                    "INSERT OR IGNORE INTO correction_checks VALUES(?,?)", watches
                )
        db.commit()
    desk.require_current_corrections(store, tid)
    log(d, tid, run, mode, refs)


def check_heads(path, watches):
    from .project_library import project_scope_id

    if not watches:
        return
    cache = {}
    with work.readonly(path) as db:
        for dep in watches:
            owner, pid, i, k = (
                dep["owner"],
                dep["scope_project"],
                dep["id"],
                dep["watch"],
            )
            if k == "field":
                row = fin.one(db, project_scope_id(owner, pid), i)
            else:
                if (owner, pid) not in cache:
                    cache[owner, pid] = desk.rows(db, owner, pid)
                rows = cache[owner, pid]
                row = work._latest(db, owner, pid, i) or next(
                    (r for r in rows if r["id"] == i), None
                )
                if k == "item" and review_stamp(rows, i) != dep["review_stamp"]:
                    raise ProjectAssetUnavailable(
                        "本轮所读原件有新的复核意见，请重新核对。"
                    )
            if not row or row.get("removed") or row["revision"] != dep["observed"]:
                raise ProjectAssetUnavailable(
                    "本轮所读项目依据已变更，请在下一轮重新核对。"
                )


def history(d, tid, run, offset, limit, kind="", ident="", revision=None):
    s = d.lib.scope(d.owner, d.pid)
    with d.lib.documents.connect() as db:
        sources = []
        if work.exists(db, "project_reads"):
            sources.append(
                "SELECT thread,run,mode,kind,id,rev,at FROM project_reads WHERE scope=:s"
            )
        if work.exists(db, "financial_reads"):
            extra = ""
            if sources:
                extra = """ AND NOT EXISTS (SELECT 1 FROM project_reads p WHERE p.scope=f.scope
                    AND p.thread=f.thread AND p.run=f.run AND p.kind='field' AND p.id=f.id AND p.rev=f.rev)"""
            sources.append(
                "SELECT thread,run,'read' AS mode,'field' AS kind,id,rev,'' AS at FROM financial_reads f WHERE scope=:s"
                + extra
            )
        if not sources:
            return []
        sql = "SELECT * FROM (" + " UNION ALL ".join(sources) + ") AS u WHERE 1=1"
        for col, val in (
            ("thread", tid),
            ("run", run),
            ("kind", kind),
            ("id", ident),
            ("rev", revision),
        ):
            if val:
                sql += f" AND u.{col}=:{col}"
        return list(
            db.execute(
                sql + " ORDER BY 7 DESC,1,2,3,4,5,6 LIMIT :n OFFSET :offset",
                dict(
                    s=s,
                    thread=tid,
                    run=run,
                    kind=kind,
                    rev=revision,
                    id=ident,
                    n=limit + 1,
                    offset=offset,
                ),
            )
        )


def field_head(d, ident):
    reg = fin.Register(d.lib, d.owner, d.pid, d.cutoff)
    with d.lib.documents.connect() as db:
        latest, _ = reg.inspect(db, fin.one(db, reg.s, ident))
        if not latest["allowed"]:
            raise work.Unavailable()
        return latest


def _field_history(d, keys):
    """Validate pinned and current closures once in one page-local snapshot."""
    reg = fin.Register(d.lib, d.owner, d.pid, d.cutoff)
    result = {}
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        for key in keys:
            ident, revision = key
            try:
                old, _ = reg.inspect(db, fin.one(db, reg.s, ident, revision))
                latest = fin.one(db, reg.s, ident)
                current = latest["revision"]
                if current == revision:
                    latest = old
                else:
                    latest, _ = reg.inspect(db, latest)
                if not old["allowed"] or not latest["allowed"]:
                    continue
                entry = dict(title=old["title"], revision=revision, current=current,
                             url=desk.link(d.pid, view="scenarios", field=ident, revision=revision),
                             status="changed" if current != revision else "current")
                if current != revision:
                    entry["latest_url"] = desk.link(d.pid, view="scenarios", field=ident, revision=current)
                if latest.get("pending"):
                    entry["status"] = "review"
                result[key] = entry
            except DENIED:
                continue
    return result


async def inspect(d, kind, ident, rev, *, in_page=False):
    # page() checks stability on the complete projection. Outside a page each
    # inspection still has its own before-return check.
    resolve = d._resolve_snapshot if in_page else d.resolve
    if kind == "archive":
        book = await asyncio.to_thread(Archive, d.lib, d.owner, d.pid)
        row, _ = await asyncio.to_thread(
            book.detail, ident, reopen=True, cutoff=d.cutoff
        )
        return dict(title=row["title"], url=row["url"], status="pinned")
    base = d.work["items"].get(ident) or d.latest.get(ident)
    if kind == "correction":
        if not base or base["status"] != "active":
            raise work.Unavailable()
        await d.check(base)
        desk.dated(base["updated_at"], d.cutoff)
        entry = dict(title="主管意见", url=desk.link(d.pid, view="overview"))
    else:
        old, _ = await resolve([ref(kind, ident, rev)])
        entry = dict(title=old[0]["title"], url=old[0]["url"])
    if kind == "field":
        base = await asyncio.to_thread(field_head, d, ident)
    if not base:
        raise work.Unavailable()
    current = base["revision"]
    status = "changed" if rev != current else "current"
    if kind != "correction" and current != rev:
        latest, _ = await resolve([ref(kind, ident, current)])
        entry["latest_url"] = latest[0]["url"]
    if kind == "field" and base.get("pending"):
        status = "review"
    return dict(entry, revision=rev, current=current, status=status)


async def page(
    d, authorize, tid="", run="", offset=0, limit=20, kind="", ident="", revision=None,
    *, prefetch=None, recheck=None,
):
    # Reverse queries cannot expose even a count of inaccessible conversations.
    rows, allowed, inspected = [], {}, {}
    cursor = offset
    while len(rows) <= limit:
        batch = await asyncio.to_thread(
            history, d, tid, run, cursor, limit, kind, ident, revision
        )
        if prefetch and not tid:
            await prefetch({r[0] for r in batch if d.work["assignments"].get(r[0]) == d.pid})
        fields, archive = {}, {}
        for thread, _, _, k, i, v, _ in batch:
            if k not in ("field", "archive") or d.work["assignments"].get(thread) != d.pid:
                continue
            if thread not in allowed:
                allowed[thread] = await authorize(thread)
            if allowed[thread]:
                if k == "archive":
                    archive[i] = None
                else:
                    fields[i, v] = None
        if fields:
            fields = await asyncio.to_thread(_field_history, d, list(fields))
        # A project-level page may span many conversations, all on this
        # owner's project. Only authorized threads contribute source keys.
        pinned = {}
        if archive:
            book = await asyncio.to_thread(Archive, d.lib, d.owner, d.pid)
            pinned = await asyncio.to_thread(book.reopen_many, list(archive), d.cutoff)
        for thread, rid, mode, k, i, v, at in batch:
            cursor += 1
            if d.work["assignments"].get(thread) != d.pid:
                continue
            if thread not in allowed:
                allowed[thread] = await authorize(thread)
            if not allowed[thread]:
                continue
            try:
                if k == "field":
                    if (i, v) not in fields:
                        raise work.Unavailable()
                    entry = fields[i, v]
                elif k == "archive":
                    if i not in pinned:
                        raise work.Unavailable()
                    entry=pinned[i]
                else:
                    key = (k, i, v)
                    if key not in inspected:
                        inspected[key] = await inspect(d, k, i, v, in_page=True)
                    entry = inspected[key]
            except DENIED:
                if not tid or ident:
                    continue
                entry = dict(
                    status="unavailable", title="原引用已撤回或无法核对，请重新检查"
                )
            rows.append(
                dict(
                    entry,
                    thread=thread,
                    run_id=rid,
                    mode=mode,
                    kind=k,
                    at=at,
                    cursor=cursor,
                    **(dict(id=i) if entry["status"] != "unavailable" else {}),
                )
            )
            if len(rows) > limit:
                break
        if len(batch) <= limit:
            break
    if recheck is not None:
        await recheck()
    await asyncio.to_thread(d.stable)
    return dict(
        rows=rows[:limit],
        next_offset=rows[limit - 1]["cursor"] if len(rows) > limit else None,
    )


def field_impact(d, ident, revision):
    """Traverse exact recorded input versions in one snapshot. Never bridge a denied path."""
    reg = fin.Register(d.lib, d.owner, d.pid, d.cutoff)
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        filings = {}

        def visible(i, v):
            row, _ = reg.inspect(db, fin.one(db, reg.s, i, v), filings)
            head, _ = reg.inspect(db, fin.one(db, reg.s, i), filings)
            if not row["allowed"] or not head["allowed"]:
                raise work.Unavailable()
            return dict(
                kind="field",
                id=i,
                revision=v,
                current=head["revision"],
                title=row["title"],
                value=row["value"],
                unit=row["unit"],
                period=row["period"],
                latest_value=head["value"],
                pending=row["pending"],
                url=desk.link(d.pid, view="database", field=i, revision=v),
            )

        root = (ident, revision)
        visited = {root: dict(visible(*root), depth=0, parents=[])}
        # A scenario can pin a baseline without recalculating when that baseline changes.
        # Keep this separate from the automatic formula cascade.
        bases = {}
        for i, v, b, rev in db.execute(
            """SELECT id,rev,json_extract(body,'$.base.id'),json_extract(body,'$.base.revision')
                 FROM financial_versions WHERE scope=? AND json_type(body,'$.base')='object'""",
            (reg.s,),
        ):
            bases.setdefault((b, rev), []).append((i, v))
        queue = [root]
        partial = False
        for parent in queue:
            rows = db.execute(
                "SELECT child,rev FROM financial_edges WHERE scope=? AND parent=? AND version=? ORDER BY child,rev",
                (reg.s, *parent),
            )
            for key in [*rows, *bases.get(parent, ())]:
                key = tuple(key)
                if key not in visited:
                    try:
                        child = visible(*key)
                    except DENIED:
                        continue
                    if len(visited) >= 128:
                        partial = True
                        break
                    visited[key] = dict(
                        child, depth=visited[parent]["depth"] + 1, parents=[]
                    )
                    queue.append(key)
                visited[key]["parents"].append(visited[parent]["title"])
            if partial:
                break
        # Only show notes whose complete set of fixed references remains readable.
        for i, v, body in db.execute(
            "SELECT id,rev,body FROM financial_notes n WHERE scope=? AND rev=(SELECT max(rev) FROM financial_notes WHERE scope=n.scope AND id=n.id) ORDER BY rowid DESC",
            (reg.s,),
        ):
            note = json.loads(body)
            keys = [(x["id"], x["revision"]) for x in note["refs"]]
            linked = [visited[k] for k in keys if k in visited]
            if not linked:
                continue
            try:
                inputs = [visible(*k) for k in keys]
            except DENIED:
                continue
            visited["note", i] = dict(
                kind="note",
                id=i,
                revision=v,
                title=note["text"],
                depth=1 + min(x["depth"] for x in linked),
                parents=[x["title"] for x in linked],
                pending=any(
                    x["pending"] or x["current"] != x["revision"] for x in inputs
                ),
            )
        return dict(rows=list(visited.values()), partial=partial)


async def impact(d, kind, ident, revision):
    if kind == "field":
        page = await asyncio.to_thread(field_impact, d, ident, revision)
        pins = {
            (r["id"], r["revision"]): r for r in page["rows"] if r["kind"] == "field"
        }
        for model in d.latest.values():
            if model["kind"] != "model" or model.get("removed"):
                continue
            hits = [
                (p["key"], pins[desk.endpoint(p, "field")])
                for p in model["parameters"]
                if desk.endpoint(p, "field") in pins
            ]
            if not hits:
                continue
            try:
                target = await inspect(d, "model", model["id"], model["revision"])
            except DENIED:
                continue
            page["rows"].append(
                dict(
                    target,
                    kind="model",
                    id=model["id"],
                    depth=1 + min(r["depth"] for _, r in hits),
                    parents=[
                        r["title"]
                        + " · "
                        + dict(
                            ocf="经营现金流",
                            capex="购建支出",
                            ocf_growth="经营现金流增速",
                            capex_growth="购建增速",
                        )[k]
                        for k, r in hits
                    ],
                    pending=any(
                        r["pending"] or r["current"] != r["revision"] for _, r in hits
                    ),
                )
            )
        return page
    source = await inspect(d, kind, ident, revision)
    rows = [dict(source, kind=kind, id=ident, depth=0, parents=[])]
    for row in d.latest.values():
        if row.get("removed") or row["kind"] not in ("model", "relation"):
            continue
        if row["kind"] == "relation" and row["status"] != "confirmed":
            continue
        item = (ident, revision)
        if kind == "item" and item not in [
            desk.endpoint(x, "item") for x in [row, *row.get("parameters", [])]
        ]:
            continue
        if kind == "question" and desk.endpoint(row, "question") != item:
            continue
        try:
            await d.check(row)
            k, i, v = (
                ("question", *desk.endpoint(row, "question"))
                if row["kind"] == "relation"
                else ("model", row["id"], row["revision"])
            )
            target = await inspect(d, k, i, v)
        except DENIED:
            continue
        rows.append(
            dict(
                target,
                kind=k,
                id=i,
                depth=1,
                parents=[source["title"]],
                relation=row.get("relation"),
            )
        )
    if kind == "item":
        for parent in list(rows):
            if parent["kind"] != "question":
                continue
            for model in d.latest.values():
                if (
                    model["kind"] != "model"
                    or model.get("removed")
                    or desk.endpoint(model, "question")
                    != (parent["id"], parent["revision"])
                ):
                    continue
                try:
                    target = await inspect(d, "model", model["id"], model["revision"])
                except DENIED:
                    continue
                existing = next(
                    (
                        x
                        for x in rows
                        if x["kind"] == "model" and x["id"] == model["id"]
                    ),
                    None,
                )
                if existing:
                    existing["parents"].append(parent["title"])
                else:
                    rows.append(
                        dict(
                            target,
                            kind="model",
                            id=model["id"],
                            depth=2,
                            parents=[parent["title"]],
                        )
                    )
    return dict(rows=rows, partial=False)


# Equivalent search terms only. They do not change a field's meaning, issuer or unit.
ALIASES = (
    (
        "经营现金流",
        "经营活动现金流",
        "经营活动产生的现金流量净额",
        "operating cash flow",
        "ocf",
    ),
    ("资本开支", "资本支出", "资本性支出", "capital expenditures", "capex"),
    ("自由现金流", "free cash flow", "fcf"),
    ("应收账款", "accounts receivable"),
    ("营运资金", "营运资本", "working capital"),
    ("折旧摊销", "折旧与摊销", "depreciation and amortization"),
    ("同比", "year over year", "yoy"),
    ("环比", "quarter over quarter", "qoq"),
)


def words(text):
    import unicodedata

    text = unicodedata.normalize("NFKC", text).lower()
    tokens = set()
    for part in re.findall(r"[a-z][a-z0-9.-]+|[\u3400-\u9fff]+", text.lower()):
        if part.isascii():
            tokens.add(part)
        else:
            tokens.update(part[i : i + 2] for i in range(len(part) - 1))
    for synonyms in ALIASES:
        if any(
            (
                re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
                if term.isascii()
                else term in text
            )
            for term in synonyms
        ):
            tokens.add(synonyms[0])
    return tokens - set(
        "我们 研究 项目 判断 现在 如何 继续 什么 哪些 之前 根据 公司 分析 需要 问题 情况".split()
    )


def source_warning(d, tid):
    """A source conversation may have read other data. Never attribute that read to this excerpt."""
    s = d.lib.scope(d.owner, d.pid)
    with d.lib.documents.connect() as db:
        if work.exists(db, "financial_versions"):
            for table, condition in (
                ("financial_reads", "1=1"),
                ("project_reads", "r.kind='field'"),
            ):
                if not work.exists(db, table):
                    continue
                if db.execute(
                    f"""SELECT 1 FROM {table} r WHERE scope=? AND thread=? AND {condition} AND EXISTS
                    (SELECT 1 FROM financial_versions v WHERE v.scope=r.scope AND v.id=r.id AND v.rev>r.rev) LIMIT 1""",
                    (s, str(tid)),
                ).fetchone():
                    return "原会话读过的财务字段已有新版。请核对是否影响这段原话。"
    return (
        "原会话读过的项目材料有变化，请核对是否影响这段原话。"
        if revision_notice(d, tid)
        else ""
    )


async def memories(d, query="", *, caller=None, limit=6, offset=0, recheck=None):
    """Use only explicitly marked, recall-enabled work. Keep competing branches separate."""
    keys = words(query[:2000])
    candidates = []
    for row in d.work["items"].values():
        if not row.get("recall") or not any(
            row.get(k) for k in ("important", "tracking", "adopted")
        ):
            continue
        label = " ".join(
            [row.get("title", ""), row.get("note", ""), *row.get("tags", [])]
        )
        common = sorted(keys & words(label))
        if query and not common:
            continue
        candidates.append((len(common), row["updated_at"], row["id"], common))
    records, deps, notes, refs = [], [], [], []
    seen = 0
    for _, _, ident, common in sorted(candidates, reverse=True):
        row = d.work["items"][ident]
        point = ref("item", ident, row["revision"])
        try:
            # Resolve against one snapshot; the post-projection check below
            # covers the entire page, including corrections and source warnings.
            items, extra = await d._resolve_snapshot([point], caller=caller)
            item = items[0]
            opinions = item.get("corrections")
            if opinions is None:
                opinions, more = await d.corrections_for(ident, row["revision"])
                extra.extend(more)
        except DENIED:
            continue
        seen += 1
        if seen <= offset:
            continue
        if len(records) == limit:
            break
        reviews = [
            dict(
                id=n["id"],
                revision=n["revision"],
                category=n["category"],
                comment=n["comment"][:320],
                reason=n["reason"][:320],
            )
            for n in opinions
        ]
        records.append(
            dict(
                ref=point,
                title=item["title"],
                url=item["url"],
                thread=row["thread_id"],
                flags=[k for k in ("important", "tracking", "adopted") if row.get(k)],
                source_warning=await asyncio.to_thread(
                    source_warning, d, row["thread_id"]
                )
                if not d.cutoff
                else "",
                matched=common[:6],
                note=row.get("note", "")[:400],
                excerpt=item["text"][:440],
                shortened=len(item["text"]) > 440 or len(row.get("note", "")) > 400,
                reviews=reviews[:3],
                review_count=len(reviews),
            )
        )
        deps.extend(extra)
        notes.extend(opinions)
        refs.extend(expand(d, [dict(item, corrections=opinions)]))
    if recheck is not None:
        await recheck()
    await asyncio.to_thread(d.stable)
    return (
        dict(
            rows=records, next_offset=offset + limit if seen > offset + limit else None
        ),
        deps,
        notes,
        refs,
    )


def memory_current(path, dep, tid):
    if not desk.active(path, dep, tid):
        return False
    with work.readonly(path) as db:
        row = work._latest(db, dep["owner"], dep["scope_project"], dep["item"])
        return bool(
            row
            and row.get("recall")
            and row["revision"] == dep["memory_revision"]
            and review_stamp(
                desk.rows(db, dep["owner"], dep["scope_project"]), row["id"]
            )
            == dep["review_stamp"]
        )


def review_stamp(rows, ident):
    return sorted(
        [
            [r["id"], r["revision"]]
            for r in rows
            if r["kind"] == "correction" and r.get("item_id") == ident
        ]
    )


def protect(store, tid, run, d, records):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        active = db.execute(
            "SELECT run FROM correction_runs WHERE thread=?", (str(tid),)
        ).fetchone()
        if not active or active[0] != str(run):
            raise ProjectAssetUnavailable("会话已切换运行，请重新核对记忆。")
        for record in records:
            point = record["ref"]
            dep = d.scope(
                item=point["id"],
                epoch=d.work["items"][point["id"]]["epoch"],
                memory_revision=point["revision"],
                review_stamp=review_stamp(d.log, point["id"]),
            )
            db.execute(
                "INSERT OR IGNORE INTO correction_checks VALUES(?,?)",
                (str(tid), json.dumps(dep, sort_keys=True)),
            )
        db.commit()
    desk.require_current_corrections(store, tid)


def revision_notice(d, tid):
    # Never disclose new values, titles, or dates before full reauthorization.
    # Financial changes have their own recursive check in financial_register.
    scope = d.lib.scope(d.owner, d.pid)
    with d.lib.documents.connect() as db:
        if not work.exists(db, "project_reads"):
            return ""
        rows = db.execute(
            "SELECT DISTINCT kind,id,rev FROM project_reads WHERE scope=? AND thread=? "
            "AND kind IN ('model','question','item','correction')",
            (scope, str(tid)),
        )
        for kind, i, v in rows:
            current = d.work["items"].get(i) or d.latest.get(i)
            if (
                not current
                or current.get("removed")
                or current.get("status") == "withdrawn"
                or current["revision"] != v
            ):
                return (
                    "\n本会话曾使用的项目材料有修订或已不可用。旧回答仅供历史对照。"
                    "请在本题允许范围内重新核对现行记录，说明影响，不要默默替换指定的历史版本。\n"
                )
    return ""


def cited(d, tid, keys):
    """Link only unique exact identities observed in this thread, never fuzzy number matches."""
    book = Archive(d.lib, d.owner, d.pid)
    result = {}
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        ctx = book.context(db)
        if ctx["assigned"].get(tid) != d.pid:
            raise work.Unavailable()
        for sid in dict.fromkeys(keys):
            hits = list(
                db.execute(
                    "SELECT DISTINCT r.k FROM research_records r JOIN research_uses u "
                    "ON r.s=u.s AND r.k=u.k WHERE r.s=? AND r.sid=? AND u.tid=? LIMIT 2",
                    (book.s, sid, tid),
                )
            )
            if len(hits) != 1:
                continue
            try:
                row = book.inspect(db, hits[0][0], ctx)
            except DENIED:
                continue
            result[sid] = dict(url=row["url"], title=row["title"])
    return result
