"""Navigation over the same authorized summaries used by the original lists."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from sec_agent.research_foundation import research_questions as questions


def record_state(row):
    if row.get("summary_available") is False:
        return "unknown"
    if row.get("artifact_status") == "submitted":
        if row.get("artifact_kind") == "answer":
            return "submitted_answer"
        if row.get("artifact_kind") == "report" and row.get("has_report"):
            return "submitted_report"
    if row.get("execution_closed"):
        return "closed"
    if row.get("status") in ("busy", "running", "pending"):
        return "running"
    if row.get("is_draft"):
        return "draft"
    if row.get("status") == "error":
        return "failed"
    if row.get("status") == "interrupted":
        return "interrupted"
    return "saved"


def record_id(row):
    return row.get("execution_id") or row["thread_id"]


def _time(row):
    try:
        stamp = datetime.fromisoformat(str(row.get("activity_at")))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.timestamp()
    except (ValueError, OSError, OverflowError):
        return float("-inf")


def _group(rows):
    # Keep latest activity and the best available reading entry independent.
    rows = sorted(rows, key=_time, reverse=True)
    counts = Counter(r["record_state"] for r in rows)
    preferred = next((r for r in rows if r["is_reference"]), None)
    def priority(row):
        if row["record_state"] == "submitted_report":
            return 3
        if row["record_state"] == "submitted_answer":
            return 2
        return int(bool(row.get("has_report")))
    representative = preferred or max(rows, key=priority)
    return dict(question_group_id=rows[0]["question_group_id"], question_scope_id=rows[0]["question_scope_id"],
                record_count=len(rows), opening_count=len({r["question_opening_id"] for r in rows}),
                edition_count=len({r["question_edition_id"] for r in rows}),
                submitted_report_count=counts["submitted_report"], submitted_answer_count=counts["submitted_answer"],
                unknown_count=counts["unknown"], running_count=sum(
                    not r["execution_closed"] and r.get("status") in ("busy", "running", "pending") for r in rows),
                reference_record_id=record_id(preferred) if preferred else None,
                representative_record_id=record_id(representative), latest_record_id=record_id(rows[0]),
                records=rows)


class Directory:
    def __init__(self, service, owner, *, personal=False):
        self.owner = owner
        store = getattr(service, "attachment_store", None)
        self.root = Path(store.root) if getattr(store, "root", None) else None
        self.index = self.root.parent / "project-library" / "attachments.sqlite" if personal and self.root else None
        self.assignments = questions.project_assignments(self.index, owner)
        self.choices = questions.choices(self.root, owner)
        self.records = {}
        self.identities = {}
        self.rechecks = []

    def add(self, row, identity, *, closed=False, activity=None):
        key = identity.record
        if key in self.records:
            raise HTTPException(409, "目录在翻页期间发生变化，请刷新")
        row = dict(row, **self.choices.fields(identity))
        row.update(execution_closed=bool(closed), activity_at=activity or row.get("created_at"))
        row.setdefault("research_as_of", identity.day)
        row["record_state"] = record_state(row)
        if row["record_state"] == "unknown":
            row["is_reference"] = False
        self.records[key] = row
        self.identities[key] = identity
        return row

    async def recheck(self):
        # A page already checked its grants on return. Revalidate earlier
        # pages when assembling a result spanning multiple visibility checks.
        for check in self.rechecks[:-1]:
            await check()
        if self.index and self.assignments != await run_in_threadpool(
                questions.project_assignments, self.index, self.owner):
            raise HTTPException(409, "项目归属已变化，请刷新")

    def page(self, query, offset, limit):
        groups = {}
        for row in self.records.values():
            groups.setdefault(row["question_group_id"], []).append(row)
        term = query.casefold().strip()
        result = [_group(rows) for rows in groups.values() if not term or any(
            term in str(row.get(k) or "").casefold() for row in rows
            for k in ("title", "question", "revision_note", "execution_id", "thread_id"))]
        result.sort(key=lambda g: _time(g["records"][0]), reverse=True)
        end = offset + limit
        return dict(items=result[offset:end], next_offset=end if end < len(result) else None,
                    total_groups=len(result), total_records=sum(g["record_count"] for g in result))

    async def change(self, body, check_personal=None):
        if not self.root:
            raise HTTPException(503, "本部署没有可保存的个人收纳目录")
        key = str(body.record_id)
        other = str(body.target_record_id) if body.target_record_id else None
        for ident in (key, other) if other else (key,):
            row = self.records.get(ident)
            if not row or row["record_state"] == "unknown":
                raise HTTPException(404, "记录不可见或当前无法核实")
            if check_personal:
                await check_personal(ident)
        row = self.records[key]
        if body.action == "pin" and not (row.get("has_report") or row["record_state"] == "submitted_answer"):
            raise HTTPException(409, "请选用有报告正文或已提交问答的记录")
        await self.recheck()
        try:
            return await run_in_threadpool(
                questions.assign, self.root, self.owner, self.identities[key], body.action,
                self.identities.get(other), expected=body.expected_group_id,
                expected_target=body.expected_target_group_id)
        except ValueError:
            raise HTTPException(409, "归属已变化，或两条记录不在同一范围、属于同一开题。请刷新后核对。") from None


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: UUID
    action: Literal["link", "separate", "reset", "pin", "unpin"]
    target_record_id: UUID | None = None
    expected_group_id: str | None = Field(None, pattern="^[a-f0-9]{64}$")
    expected_target_group_id: str | None = Field(None, pattern="^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def destination(self):
        if (self.action == "link") != bool(self.target_record_id):
            raise ValueError("只有关联操作须指定目标记录")
        return self


def detail_fields(directory, thread, state, *, grant=None, draft=False):
    """Keep direct links consistent with the directory, including closed runs."""
    values = state.get("values") or {}
    meta = thread.get("metadata") or {}
    tid = str(thread["thread_id"])
    cutoff = meta.get("research_as_of") or values.get("research_as_of")
    closed = bool(grant and grant.get("execution_closed"))
    if grant is None:
        identity = questions.personal(directory.owner, directory.assignments, tid, meta, values.get("question"), cutoff)
    else:
        identity = questions.organization(directory.owner, grant["project_id"], tid, grant["draft_id"],
                                          grant["question"], cutoff)
        draft = not grant.get("run_id")
    outcome = values.get("task_outcome") or {}
    report = values.get("report")
    body = report.get("narrative_markdown") if isinstance(report, dict) else None
    row = dict(status=thread.get("status"), execution_closed=closed, is_draft=draft,
               artifact_status=outcome.get("artifact_status"), artifact_kind=outcome.get("artifact_kind"),
               has_report=isinstance(body, str) and bool(body.strip()))
    if grant and draft and (closed or thread.get("status") != "idle"):
        row["summary_available"] = False
    fields = directory.choices.fields(identity)
    status = record_state(row)
    if status == "unknown":
        fields["is_reference"] = False
    return dict(**fields, record_state=status, execution_closed=closed, activity_at=thread.get("updated_at"))


def response(value):
    return JSONResponse(jsonable_encoder(value), headers={"Cache-Control": "private, no-store"})


def install_personal(router, service, surface, current_owner, browser_write):
    from .research_history import personal_page
    from .reader_evidence import authorize

    async def load():
        directory = await run_in_threadpool(Directory, service, current_owner(), personal=True)
        offset = 0
        while True:
            rows = await personal_page(service.sdk, surface, directory.owner, offset, 100, directory=directory)
            if len(rows) < 100:
                return directory
            offset += len(rows)

    @router.get("/research-groups")
    async def groups(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                     query: str = Query("", max_length=500)):
        directory = await load()
        await directory.recheck()
        return response(directory.page(query, offset, limit))

    @router.put("/research-groups/assignment")
    async def change(body: Assignment, request: Request):
        browser_write(request)
        directory = await run_in_threadpool(Directory, service, current_owner(), personal=True)
        ids = [str(x) for x in (body.record_id, body.target_record_id) if x]
        await personal_page(service.sdk, surface, directory.owner, 0, len(ids), directory=directory, ids=ids)

        async def check(tid):
            await authorize(service, await service.owned_thread(tid))
        return response(await directory.change(body, check))


def install_organization(router, service, current_owner, load_page, load_selected, browser_write):
    path = "/organization-projects/{project_id}/research-groups"

    async def load(project):
        directory = await run_in_threadpool(Directory, service, current_owner())
        offset = 0
        while True:
            page = await load_page(project, offset, directory)
            following = page["next_offset"]
            if following is None:
                return directory
            if type(following) is not int or not offset < following <= 100000:
                raise HTTPException(409, "项目分页已变化，请刷新")
            offset = following

    @router.get(path)
    async def groups(project_id: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                     query: str = Query("", max_length=500)):
        directory = await load(project_id)
        await directory.recheck()
        return response(directory.page(query, offset, limit))

    if browser_write is not None:
        @router.put(path + "/assignment")
        async def change(project_id: UUID, body: Assignment, request: Request):
            browser_write(request)
            directory = await run_in_threadpool(Directory, service, current_owner())
            ids = [str(x) for x in (body.record_id, body.target_record_id) if x]
            await load_selected(project_id, ids, directory)
            return response(await directory.change(body))
