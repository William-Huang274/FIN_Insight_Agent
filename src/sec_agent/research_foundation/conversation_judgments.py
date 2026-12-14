"""Turn-local research judgments, projected from authorized native checkpoints only."""
import json
import re
from decimal import Decimal, localcontext
from itertools import islice
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

RESUME = re.compile(r"^(?:【仅用本对话和公开资料】\s*)?(?:/resume(?:\s|$)|(?:请)?(?:接着|继续)(?:上|刚|之前|研究|完成|中断|做|$)|(?:resume|continue)\b)", re.I)
READ = "read_project_asset"
SAVE = "save_research_progress"


class Assessment(BaseModel):
    """A public change to one opened view, never a project adoption."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ref: str = Field(pattern=r"^J[1-9]\d{0,4}$", description="Key from opened_views in this investigation")
    status: Literal["retain", "revise", "reject", "open", "background"]
    view: str = Field(min_length=1, max_length=240, description="Prior claim, including material values, units and period")
    reason: str = Field(min_length=1, max_length=320, description="Your current judgment, evidence reference and why it differs or agrees")
    next_check: str = Field(min_length=1, max_length=180, description="Decisive check or condition for changing this judgment")

    @field_validator("view", "reason", "next_check")
    @classmethod
    def public(cls, value):
        if any(x in value.lower() for x in ("<||dsml", "<｜｜dsml", "<think", "</think", "\x00")):
            raise ValueError("public_prose_required")
        return value


def _get(message, name, default=None):
    return message.get(name, default) if isinstance(message, dict) else getattr(message, name, default)


def _object(text):
    if isinstance(text, str):
        try:
            body = json.loads(text)
            if isinstance(body, dict):
                return body
        except (ValueError, RecursionError):
            pass
    return {}


def _key(row):
    if isinstance(row, dict) and row.get("kind") in ("item", "field", "model", "question"):
        if isinstance(row.get("id"), str) and row["id"] and type(row.get("revision")) is int:
            return row["kind"], row["id"], row["revision"]


def _link(row, project):
    url = row.get("url")
    if not isinstance(url, str) or not url.startswith("/workspace/projects?") or len(url) > 1024:
        return ""
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    if (query.get("project") == [project] and [row["id"]] in query.values()
            and query.get("revision", [str(row["revision"])]) == [str(row["revision"])]):
        return url
    return ""


def _excerpt(row):
    text = row["text"]
    if row["kind"] == "field":
        records = _object(text).get("records")
        if isinstance(records, list):
            selected = next((r for r in records if isinstance(r, dict)
                             and r.get("id") == row["id"] and r.get("revision") == row["revision"]), None)
            if selected:
                return " · ".join(str(selected[k]) for k in (
                    "period", "kind", "value", "unit", "flags", "reason") if k in selected)[:360]
    excerpt = text.strip()
    return excerpt[:360] + ("…" if len(excerpt) > 360 else "")


def _cash_read(row):
    """Project a version from its own receipt. Never fetch a newer model here."""
    from .research_desk import Model, cash_model_comparison

    body = _object(row["text"])
    if (body.get("id") != row["id"] or body.get("revision") != row["revision"]
            or type(body.get("revision")) is not int):
        return None
    try:
        checked = Model.model_validate({k: body[k] for k in Model.model_fields if k in body})
    except ValidationError:
        return None
    body = checked.model_dump(mode="json", exclude_none=True)
    basis = cash_model_comparison(body, row)
    if not basis:
        return None
    result = {k: basis[k] for k in ("unit", "base", "target", "change", "target_capex")}
    if body.get("question_id"):
        result["question"] = [body["question_id"], body["question_revision"]]
    reasons = [p.get("reason") for p in body["parameters"] if p.get("reason")]
    excerpt = " · ".join([body["title"], *reasons])[:360]
    return result, excerpt


def _trial_comparisons(rows):
    """A conditional sensitivity, never presented as a merged forecast."""
    from .research_desk import annual_period as _annual_label
    group = {}
    for row in rows:
        c = row.get("cash")
        if c and c.get("question"):
            group.setdefault((*c["question"], c["unit"]), []).append(row)
    for members in group.values():
        targets = {}
        for member in members:
            targets.setdefault(_annual_label(member["cash"]["target"]["period"]), []).append(member)
        for row in members:
            cash = row["cash"]
            year = _annual_label(cash["base"]["period"])
            end = _annual_label(cash["target"]["period"])
            if not year or not end or year[:-4] != end[:-4] or year >= end:
                continue
            for alternate in targets.get(year, ()):
                if row is alternate:
                    continue
                point = alternate["cash"]["target"]
                if year != _annual_label(point["period"]):
                    continue
                with localcontext() as ctx:
                    ctx.prec = 80
                    old = Decimal(cash["change"])
                    step = Decimal(cash["target"]["net"]) - Decimal(point["net"])
                    if old == step:
                        continue
                    yield {"ref": row["ref"], "alternate": alternate["ref"],
                           "change": format(step, "f"), "flips": (old < 0 < step or step < 0 < old)}


def _cash_check(change, rows):
    """Flat cash surplus and full cover are distinct operating cash thresholds."""
    current = rows[change["ref"]]["cash"]
    alternate = rows[change["alternate"]]["cash"]["target"]
    with localcontext() as ctx:
        ctx.prec = 80
        capex = Decimal(current["target_capex"])
        return dict(target_ref=change["ref"], base_ref=change["alternate"],
                    cash_for_full_cover=format(capex, "f"),
                    cash_for_flat_net=format(capex + Decimal(alternate["net"]), "f"),
                    same_version_change=current["change"], rebased_change=change["change"])


class JudgmentTrail:
    """Keep each version distinct. Only successful, paired calls can change this view."""

    def __init__(self):
        self.rows = {}
        self.keys = {}
        self.pending = {}
        self.project = None

    def observe(self, message):
        role = _get(message, "type")
        if role == "ai":
            for call in _get(message, "tool_calls") or []:
                if call.get("name") in (READ, SAVE) and call.get("id"):
                    self.pending[call["id"]] = call
        elif role == "tool" and _get(message, "name") in (READ, SAVE):
            receipt = _get(message, "tool_call_id")
            call = self.pending.pop(receipt, None)
            if (not call or call["name"] != _get(message, "name")
                    or _get(message, "status") != "success" or not isinstance(call.get("args"), dict)):
                return
            if call["name"] == READ:
                self._read(receipt, call["args"].get("request"), _object(_get(message, "content")))
            else:
                self._update(receipt, call["args"].get("assessments"))

    def _read(self, receipt, request, body):
        pid = body.get("project_id")
        if (body.get("operation") != "read" or not isinstance(pid, str) or not pid
                or self.project not in (None, pid) or not isinstance(request, dict)
                or not isinstance(request.get("refs"), list) or not isinstance(body.get("items"), list)):
            return
        requested = {_key(r) for r in request["refs"]}
        for row in body["items"]:
            key = _key(row)
            if not key or key not in requested or key in self.keys:
                continue
            if not isinstance(row.get("text"), str) or not row["text"].strip():
                continue
            self.project = pid
            ref = self.keys[key] = f"J{len(self.keys)+1}"
            self.rows[ref] = dict(ref=ref, kind=key[0], id=key[1], revision=key[2],
                                  title=str(row.get("title") or key[0])[:150], url=_link(row, pid),
                                  receipt=receipt, excerpt=_excerpt(row), changes=[],
                                  warning=bool(row.get("corrections") or row.get("newer_revision")))

            if row["kind"] == "model":
                projection = _cash_read(row)
                if projection:
                    self.rows[ref]["cash"], self.rows[ref]["excerpt"] = projection

    def _update(self, receipt, entries):
        if not isinstance(entries, list) or not 1 <= len(entries) <= 8:
            return
        try:
            updates = [Assessment.model_validate(e) for e in entries]
        except ValidationError:
            return
        refs = {u.ref for u in updates}
        if len(refs) != len(updates) or not refs <= self.rows.keys():
            return
        for u in updates:
            self.rows[u.ref]["changes"].append(dict(u.model_dump(), receipt=receipt))

    def brief(self, limit=4800):
        # Never let repeated reads of one formula displace another opinion.
        rows = list(self.rows.values())
        def priority(row):
            last = row["changes"][-1]["status"] if row["changes"] else None
            return (0 if last in ("revise", "reject", "open") else
                    1 if last is None else 2 if last == "retain" else 3, "cash" not in row, row["kind"] == "field")

        # Budget both receipts AND the contrast together, before excerpts.
        # Otherwise many earlier reads can displace the actual sign reversal.
        candidates = list(islice(_trial_comparisons(rows), 128))
        candidates.sort(key=lambda change: not change["flips"])
        ordered = sorted(rows, key=priority)
        visible = []
        entries = {}
        for row in ordered:
            entry = {k: row[k] for k in ("ref", "title", "revision", "receipt", "warning")}
            if row["changes"]:
                entry["latest"] = row["changes"][-1]
            entry["excerpt"] = row["excerpt"]
            if "cash" in row:
                entry["cash"] = {k: v for k, v in row["cash"].items() if k != "question"}
            entries[row["ref"]] = entry

        def cost(obj):
            return len(json.dumps(obj, ensure_ascii=False)) + 2

        alternatives, checks = [], []
        for change in candidates:
            pair = [entries[k] for k in (change["ref"], change["alternate"])]
            check = _cash_check(change, self.rows)
            need = cost(change) + cost(check) + sum(map(cost, pair))
            if need <= limit:
                limit -= need
                visible.extend(pair)
                alternatives.append(change)
                checks.append(check)
                break
        included = {entry["ref"] for entry in visible}
        for key, entry in entries.items():
            if key not in included and cost(entry) <= limit:
                visible.append(entry)
                included.add(key)
                limit -= cost(entry)
        result = dict(opened_views=visible, omitted_versions=len(rows)-len(visible))
        for change in candidates:
            if (change in alternatives or change["ref"] not in included or
                    change["alternate"] not in included):
                continue
            if len(alternatives) >= 8 or cost(change) > limit:
                break
            limit -= cost(change)
            alternatives.append(change)
        if checks:
            result["cash_checks"] = checks
        if alternatives:
            result["conditional_comparisons"] = alternatives
        return result


def investigation(messages):
    trail = JudgmentTrail()
    for message in messages:
        if _get(message, "type") == "human":
            if not RESUME.search(str(_get(message, "content")).strip()):
                trail = JudgmentTrail()
            trail.pending.clear()
        else:
            trail.observe(message)
    return trail


def attach_judgments(messages, public, project):
    """Attach to the last public response per turn without changing its quoted text."""
    if not project:
        return public
    lookup = {m["id"]: m for m in public if m.get("id") and m["role"] == "assistant"}
    trail = JudgmentTrail()
    response = None

    def attach():
        if response and trail.rows and str(project) == trail.project:
            rows = []
            text = response["content"] if response.get("final_answer") else ""
            for row in trail.rows.values():
                # A link is observable. It cannot prove agreement, adoption or even discussion.
                linked = bool(row["url"] and re.search(re.escape(row["url"]) + r"(?=$|[\s)>\]，。；])", text))
                rows.append(dict(row, linked=linked, changes=row["changes"][-5:], updates=len(row["changes"])))
            by_ref = {row["ref"]: row for row in rows}
            for change in islice(_trial_comparisons(rows), 16):
                by_ref[change["ref"]].setdefault("trials", []).append(change)
            for row in rows:
                if "cash" in row:
                    row["cash"] = {k: v for k, v in row["cash"].items() if k != "question"}
            response["judgments"] = rows

    for m in messages:
        if m.get("type") == "human":
            attach()
            response = None
            if not RESUME.search(str(m.get("content")).strip()):
                trail = JudgmentTrail()
            trail.pending.clear()
        else:
            trail.observe(m)
            if m.get("id") in lookup:
                response = lookup[m["id"]]
    attach()
    return public
