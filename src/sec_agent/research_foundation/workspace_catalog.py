"""Read-only edition checks for an explicitly authorized analyst workspace search."""
import json
import sqlite3
from . import analyst_workspace as aw, project_work as work
from .project_asset_access import ProjectAssetUnavailable


def eligible(row):
    if row["archived"]:
        return False
    if row["kind"] == "forecast":
        return row["state"] in ("locked", "checked")
    if row["kind"] == "claim":
        return row["category"] == "分歧" or row["position"] == "oppose"
    return (row["kind"] == "document" and row["origin"] in ("assistant", "replay")
            and row["revision"] == 1 and not row["title"].startswith("未定稿"))


def authorized(db, owner, pid, assignments, ident, revision, before, *, sheet=False):
    # The pre-call revocation guard reuses a tuple-based, read-only transaction.
    factory = db.row_factory
    try:
        db.row_factory = sqlite3.Row
        return _authorized(db, owner, pid, assignments, ident, revision, before, sheet)
    finally:
        db.row_factory = factory


def _authorized(db, owner, pid, assignments, ident, revision, before, sheet):
    scope = aw.project_scope_id(owner, pid)
    if not work.exists(db, "analyst_heads"):
        return None
    record = db.execute(aw._HEAD + " AND h.id=?", (scope, ident)).fetchone()
    if not record or record["revision"] != revision or record["saved"] > before:
        return None
    # Manual sharing (including a withdrawal) has precedence over this grant.
    if work.exists(db, "analyst_shared") and db.execute(
            "SELECT 1 FROM analyst_shared WHERE scope=? AND id=?", (scope, ident)).fetchone():
        return None
    row = aw._summary(record)
    if sheet:
        if row["kind"] != "sheet" or row["archived"]:
            return None
    elif not eligible(row):
        return None
    card = aw.Card.model_validate_json(record["card"])
    try:
        for ref in card.sources + ([card.forecast.proof] if card.forecast and card.forecast.proof else []):
            aw._source(db, owner, pid, scope, assignments, ref)
    except (work.Unavailable, work.Conflict, ProjectAssetUnavailable):
        return None
    return row


def lookup(lib, owner, pid, before, cutoff, rank=None, ref=None):
    scope = aw.project_scope_id(owner, pid)
    with lib.documents.connect() as db:
        db.execute("BEGIN")
        project, assignments = work.project(db, owner, pid)
        if project.get("archived") or not work.exists(db, "analyst_heads"):
            return []
        if ref:
            keys = [(str(ref.id), ref.revision)]
        else:
            keys = db.execute("SELECT id,revision FROM analyst_heads WHERE scope=?", (scope,))
        results = []
        for ident, revision in keys:
            row = authorized(db, owner, pid, assignments, ident, revision, before)
            if not row or (cutoff and row["updated_at"][:10] > cutoff.isoformat()):
                continue
            label = " ".join([row["title"], row["category"], *row["tags"], row["brief"]])
            forecast = row.get("forecast")
            if forecast:
                label += " " + forecast["metric"] + " " + forecast["period"]
            points = rank(label, row["updated_at"]) if rank else 1
            if not points:
                continue
            role = row["kind"] if row["kind"] != "document" else (
                "回测" if row["origin"] == "replay" else row["title"].split("｜")[0][:10])
            result = dict(ref=dict(kind="workspace", id=ident, revision=revision),
                          title=row["title"], category=row["category"], role=role,
                          state=row["state"], saved=row["updated_at"][:10])
            if ref:
                item = db.execute(aw._HEAD + " AND h.id=?", (scope, ident)).fetchone()
                data = aw._join(db, scope, json.loads(aw._part(db, scope, item["digest"])), {})
                text = json.dumps(forecast, ensure_ascii=False) if forecast else (
                    data.get("markdown") or row["brief"] or row["next_check"])
                if not isinstance(text, str):
                    raise work.Unavailable()
                end = ref.offset + 4800
                result.update(text=text[ref.offset:end], offset=ref.offset,
                              next_offset=end if end < len(text) else None, digest=row["digest"],
                              url=f"/workspace/projects?project={pid}&view=studio&section=record&id={ident}")
            results.append((points, row["updated_at"], result))
    results.sort(key=lambda v:(v[0], v[1]), reverse=True)
    first, rest, seen = [], [], set()
    for _, _, hit in results:
        (rest if hit["role"] in seen else first).append(hit)
        seen.add(hit["role"])
    return first + rest
