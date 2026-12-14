"""Opt-in research over immutable workbook heads, using the editor's own evaluator."""
import asyncio
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
from uuid import UUID, uuid5, NAMESPACE_URL

from langchain_core.tools import ToolException, tool
from pydantic import Field, model_validator

from sec_agent.research_foundation import analyst_workspace as aw, research_desk as desk
from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
from sec_agent.research_foundation.workspace_catalog import authorized
from .conversation_agent import GrantedTool


class FindBooks(desk.Strict):
    query: str = Field(default="", max_length=160)
    offset: int = Field(default=0, ge=0)


class BookRef(desk.Strict):
    id: UUID
    revision: int = Field(ge=1)
    sheet: str = Field(min_length=1, max_length=100)


class InspectBook(BookRef):
    cells: list[str] = Field(default_factory=list, max_length=36)
    offset: int = Field(default=0, ge=0, le=5000)


class DiagnoseBook(BookRef):
    periods: int = Field(ge=2, le=96)
    target_label: str | None = Field(default=None, min_length=1, max_length=240)


class Trial(BookRef):
    start: str = Field(max_length=8)
    end: str = Field(max_length=8)
    actual: str = Field(max_length=8)
    period: str = Field(max_length=8)
    driver: str | None = Field(default=None, max_length=8)
    replacement: str = Field(min_length=1, max_length=600)
    unit: str = Field(min_length=1, max_length=60)
    reason: str = Field(min_length=3, max_length=420)

    @model_validator(mode="after")
    def coordinates(self):
        for name in ("start","end","actual","period","driver"):
            v = getattr(self, name)
            if v:
                setattr(self, name, v.strip().upper())
        return self


def check_diagnosis(diagnostic):
    """Recalculate summary statistics from the evaluated cells, before sending any to a model."""
    def compare(reported, value):
        actual = Decimal(reported)
        if not actual.is_finite() or abs(actual-value) > abs(value) * Decimal("1e-9") + Decimal("1e-15"):
            raise ValueError("score mismatch")

    try:
        dates = diagnostic["periods"]
        actuals = list(map(Decimal, diagnostic["values"]))
        if not dates or len(dates) != len(actuals) or len(set(dates)) != len(dates):
            raise ValueError("invalid quarters")
        for model in diagnostic["models"]:
            estimates = list(map(Decimal, model.pop("_forecasts")))
            errors = [a-f for a,f in zip(actuals, estimates, strict=True)]
            for reported, value in zip(model["errors"], errors, strict=True):
                compare(reported, value)
            n = len(errors)
            compare(model["mae"], sum(map(abs, errors))/n)
            compare(model["rmse"], (sum(e*e for e in errors)/n).sqrt())
            compare(model["bias"], sum(errors)/n)
            worst = dates.index(model["worst_period"])
            compare(abs(errors[worst]), max(map(abs, errors)))
            compare(model["worst_error"], errors[worst])
            compare(model["worst_forecast"], estimates[worst])
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise ToolException("工作簿逐期值与误差汇总不一致，请核对版本、期间与公式后再比较。") from exc
    if diagnostic["models"]:
        diagnostic["checked"] = "已按本版实际值和预测值逐期复算误差、MAE、RMSE、偏差及最差期。未独立审计输入来源。"


def evaluate(data, request):
    runner = Path(__file__).with_name("workbook-runner.cjs")
    if not runner.exists():
        runner = Path(__file__).resolve().parents[3] / "apps/workbench/frontend/dist/workbook-runner.cjs"
    node = shutil.which("node")
    if not node or not runner.is_file():
        raise ToolException("工作簿计算组件未安装。请保留原稿，不可声称已复算。")
    try:
        output = subprocess.run(
            [node, "--max-old-space-size=256", str(runner)], cwd=runner.parent, timeout=15,
            input=json.dumps(dict(data=data, request=request), ensure_ascii=False).encode(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        result = json.loads(output.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ToolException("工作簿计算未完成，请缩小区间并检查公式。") from exc
    if "error" in result:
        raise ToolException("未保存副本，请核对：" + result["error"][:240])
    if "diagnosis" in result:
        check_diagnosis(result["diagnosis"])
    return result


def _before(d, meta):
    scope = meta.get("workbook_scope") or {}
    if (meta.get("exclude_research_history") or meta.get("owner_id") != d.owner
            or scope.get("project") != d.pid or not scope.get("before")):
        raise desk.work.Unavailable()
    before = scope["before"]
    if d.cutoff:
        before = min(before, d.cutoff.isoformat() + "T23:59:59.999999+00:00")
    return before


def _check(db, d, assigned, tid, key, rev, before):
    if assigned.get(str(tid)) != d.pid:
        raise desk.work.Unavailable()
    row = authorized(db, d.owner, d.pid, assigned, key, rev, before, sheet=True)
    if not row:
        raise desk.work.Unavailable()
    return row


def _url(d, key, revision):
    return f"/workspace/projects?project={d.pid}&view=studio&section=source&id=entry%2F{key}%2F{revision}"


def scan(d, tid, before, request):
    from .project_asset_tools import rank_query
    scope = aw.project_scope_id(d.owner, d.pid)
    rank = rank_query(request.query, d.cutoff or datetime.now(timezone.utc).date())
    hits = []
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        project, assigned = desk.work.project(db, d.owner, d.pid)
        if project.get("archived") or assigned.get(str(tid)) != d.pid:
            raise desk.work.Unavailable()
        if desk.work.exists(db, "analyst_heads"):
            for rec in db.execute(aw._HEAD + " AND json_extract(r.card,'$.kind')='sheet' AND r.saved<=?", (scope,before)):
                row = authorized(db,d.owner,d.pid,assigned,rec["id"],rec["revision"],before,sheet=True)
                if not row:
                    continue
                # The root manifest holds sheet names. Never unpack raw XLSX parts for search.
                root = json.loads(aw._part(db,scope,rec["digest"]))
                if root.get("format") != "finsight.sheet.v1" or not isinstance(root.get("sheets"), list):
                    continue
                tabs = [s.get("name","") for s in root["sheets"] if isinstance(s,dict)]
                if not tabs:
                    continue
                label = " ".join([row["title"], row["category"], row["brief"], *row["tags"], *tabs])
                score = rank(label, row["updated_at"])
                if score:
                    hits.append((score, row["updated_at"], dict(id=row["id"], revision=row["revision"],
                        title=row["title"], state=row["state"], is_trial_copy=bool(root.get("validation")), sheets=tabs, url=_url(d,row["id"],row["revision"]))))
    hits.sort(key=lambda x: x[:2], reverse=True)
    end = request.offset+10
    return dict(workbooks=[h[2] for h in hits[request.offset:end]], next_offset=end if len(hits)>end else None)


def paired_outcome(rows):
    """Count from signed receipt values, never from the model's prose."""
    from decimal import Decimal
    counts = {"improved": 0, "worse": 0, "tied": 0}
    for row in rows:
        old, new = (Decimal(x).copy_abs() for x in row[4:6])
        if not old.is_finite() or not new.is_finite():
            raise ValueError("non-finite errors")
        counts["improved" if new < old else "worse" if new > old else "tied"] += 1
    return counts


def prior_trials(d, tid, before, ref, name):
    """Read same-edition trial receipts without granting extra access to the project."""
    scope = aw.project_scope_id(d.owner, d.pid)
    out = []
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        project, assigned = desk.work.project(db, d.owner, d.pid)
        if project.get("archived") or assigned.get(str(tid)) != d.pid:
            raise desk.work.Unavailable()
        sql = aw._HEAD + """ AND r.saved<=? AND json_extract(r.card,'$.kind')='sheet'
          AND json_extract(r.card,'$.category')='模型候选'
          AND EXISTS(SELECT 1 FROM json_each(r.card,'$.links') WHERE value=?)
          AND EXISTS(SELECT 1 FROM analyst_revisions v WHERE v.scope=h.scope AND v.id=h.id
             AND v.revision=1 AND v.action='assistant' AND v.digest=r.digest)
          ORDER BY r.saved DESC LIMIT 40"""
        for record in db.execute(sql, (scope,before,ref["id"])):
            row = authorized(db, d.owner, d.pid, assigned, record["id"], record["revision"], before, sheet=True)
            if not row or not any(s.get("kind")=="entry" and s.get("id")==ref["id"]
                    and s.get("version")==ref["version"] and s.get("digest")==ref["digest"] for s in row["sources"]):
                continue
            try:
                book = json.loads(aw._part(db,scope,record["digest"]))
                validation = book["validation"]
                q = validation["parameters"]
                if validation["source"] != ref or q["sheet"] != name:
                    continue
                cells = next(s for s in book["sheets"] if s["id"]==q["review_id"])["cells"]
                rows = []
                for i in range(2,99):
                    if f"A{i}" not in cells:
                        break
                    rows.append([cells[f"{c}{i}"]["raw"] for c in "ABCDEF"])
                if not 2<=len(rows)<=96:
                    continue
                counts = paired_outcome(rows)
                maes = [cells[f"B{len(rows)+i}"]["raw"] for i in (4,5)]
                out.append(dict(id=row["id"], revision=row["revision"], url=_url(d,row["id"],row["revision"]),
                    window=[rows[0][0],rows[-1][0]], unit=q["unit"], start=q["start"], end=q["end"],
                    change=q["replacement"], driver=q.get("driver"), hypothesis=q["reason"],
                    mae_before_after=maes, counts=counts, decision=row["state"],
                    review=row["reason"] if row["action"]=="review" else "", next_check=row["next_check"]))
            except (KeyError, ValueError, TypeError, StopIteration, ArithmeticError):
                continue
            if len(out)==6:
                break
    return out


def run(d, tid, meta, req, run_id):
    before = _before(d, meta)
    def dep(key, rev):
        return d.scope(workspace_id=key,revision=rev,catalog_before=before,workbook=True)
    if isinstance(req, FindBooks):
        result = scan(d,tid,before,req)
        return result, [dep(r["id"],r["revision"]) for r in result["workbooks"]]
    key = str(req.id)
    def check(db, assigned):
        return _check(db,d,assigned,tid,key,req.revision,before)
    with d.lib.documents.connect() as db:
        db.execute("BEGIN")
        project, assigned = desk.work.project(db,d.owner,d.pid)
        if project.get("archived"):
            raise desk.work.Unavailable()
        head = check(db,assigned)
    store = aw.AnalystWorkspace(d.lib)
    file = store.read(d.owner,d.pid,key,req.revision)
    if file["digest"] != head["digest"] or file["data"].get("format") != "finsight.sheet.v1":
        raise desk.work.Unavailable()
    ref = dict(kind="entry",id=key,version=str(req.revision),title=head["title"],digest=head["digest"])
    deps = [dep(key,req.revision)]
    args = req.model_dump(mode="json")
    result = dict(original=ref, url=_url(d,key,req.revision))
    if isinstance(req, (InspectBook, DiagnoseBook)):
        result.update(evaluate(file["data"],args))
        if isinstance(req, DiagnoseBook):
            prior = prior_trials(d,tid,before,ref,req.sheet)
            result["prior_trials"] = prior
            deps.extend(dep(x["id"],x["revision"]) for x in prior)
    else:
        # The proposed file is a new artifact. A duplicate delivery of the
        # same trial in one run returns its original receipt, never an edit.
        digest = sha256(json.dumps(args,sort_keys=True).encode()).hexdigest()
        ident = str(uuid5(NAMESPACE_URL, f"fin-workbook/{tid}/{run_id}/{digest}"))
        args["review_id"] = str(uuid5(UUID(ident),"report"))
        evaluated = evaluate(file["data"],args)
        result.update(evaluated["report"])
        result["counts"] = paired_outcome(result["rows"])
        data = evaluated["candidate"]
        data.pop("originals",None)
        for tab in data["sheets"]:
            tab.pop("fileId",None)
        data["validation"] = dict(source=ref,parameters=args,run=str(run_id),thread=str(tid))
        info = result["baseline"],result["proposed"]
        card = dict(kind="sheet",title=("复验 · "+req.sheet+" · "+head["title"])[:195],
                    category="模型候选",origin="assistant",state="review",links=[key],sources=[ref],
                    brief=f"原版 v{req.revision} · {req.start}–{req.end} · {req.unit} · MAE {info[0]['mae']} → {info[1]['mae']}。{req.reason}")
        entry = store.save(d.owner,d.pid,aw.Edit(id=ident,base=0,action="assistant",card=card,
                            data=data,reason=req.reason),precondition=check)
        result["copy"] = dict(id=ident,revision=entry["revision"],digest=entry["digest"],url=_url(d,ident,entry["revision"]),state="待核实")
    return result,deps


def grants(sdk, store, tid, meta, run_id, public, as_of, pid):
    scope = meta.get("workbook_scope") or {}
    if not scope.get("before") or scope.get("project") != pid or meta.get("exclude_research_history"):
        return []
    base = TaskAttachmentStore(store.root)

    async def execute(req):
        try:
            d = await desk._runtime_desk(sdk,store,tid,meta,as_of,pid)
            if not d:
                raise desk.work.Unavailable()
            await asyncio.to_thread(desk.require_task_assets,base,tid)
            body, deps = await asyncio.to_thread(run,d,tid,meta,req,run_id)
            await asyncio.to_thread(d.stable)
            await asyncio.to_thread(desk.remember_history_sources,base,tid,deps)
            await asyncio.to_thread(desk.require_task_assets,base,tid)
        except (desk.work.Unavailable,desk.work.Conflict,desk.ProjectAssetUnavailable,aw.Invalid,sqlite3.Error,KeyError,ValueError) as exc:
            raise ToolException("工作簿版本、权限或输入不可用，请重新查目录，不能用旧结果冒充本轮复算。") from exc
        if public:
            label = "另存复验副本" if "copy" in body else "诊断工作簿与预测误差" if "diagnosis" in body else "读取工作簿公式" if "cells" in body else "检索项目工作簿"
            public(dict(kind="stage",actor="project_work",event="workbook",status="completed",
                        objective=label+" · "+body.get("sheet",str(len(body.get("workbooks",[])))+" 份"),
                        recorded_at=desk.work.now(),run_id=run_id))
        return json.dumps(body,ensure_ascii=False),body

    @tool(response_format="content_and_artifact")
    async def find_model_workbooks(request: FindBooks):
        """Start here for saved models. Search this authorized project by issuer, ticker, sheet or blank for all.
        Use returned id, revision and exact sheet name with diagnose_model_workbook for prediction questions. A hit is not a read."""
        return await execute(request)

    @tool(response_format="content_and_artifact")
    async def diagnose_model_workbook(request: DiagnoseBook):
        """First read for forecasts. Analyze last N periods of actuals, assumptions, lagged forecast formulas,
        per-period errors, MAE/RMSE/bias and largest miss. Use exact sheet. Omit target_label unless ambiguous.
        paired_trials compares uniquely labeled original/revised rows of the same sheet, actuals and dates.
        Keep each pair bound to original.id, version and digest. Report both MAE and RMSE and compare the
        same worst_revised period. Do not infer a pairing from row order or compare unrelated baselines.
        When checked is present, the service already independently recomputed errors from evaluated cells.
        Use those metrics and cite the returned workbook URL in Markdown. Do not send workbook IDs or
        spreadsheet functions to the source-only calculator. Never imply independent source verification.
        prior_trials contains up to six same-edition snapshots. Review decisions and recheck conditions before
        proposing changes. Review means pending. Do not repeat a discarded method without new evidence or a reason.
        Test a measurable business driver. Distinguish observed error from unverified business explanations.
        For requested trials pick a suitable lagged forecast and propose a changed formula yourself, then call
        backtest_model_copy using its start/end, diagnostic actual and period. No need to page over the cells."""
        return await execute(request)

    @tool(response_format="content_and_artifact")
    async def inspect_model_workbook(request: InspectBook):
        """Read a fixed sheet's axes, saved scenarios, formulas, values, direct dependencies and sources.
        Omit cells for last-period sample or specify up to 36 A1 addresses. Follow dependencies before proposing edits.
        For a requested backtest, inspect the FIRST forecast in the test range. Use a predictive formula with lagged
        inputs, not a scenario using contemporaneous actuals. Pass the modified first formula to backtest_model_copy.
        Do not read every test cell in a loop. Backtest computes all actuals and paired errors from start through end.
        Once first forecast, actual and period are known, perform the requested trial before writing a draft.
        Copy returned relative URLs verbatim in Markdown. Never invent a host."""
        return await execute(request)

    @tool(response_format="content_and_artifact")
    async def backtest_model_copy(request: Trial):
        """Run an authorized paired historical test, writing ONLY a new review workbook. Never replace originals.
        start/end = first/last forecast cells along time. actual and period = aligned first actual and label cells.
        Example: start F7, end Q7, actual F6, period F1. replacement is the new Excel formula for the first forecast
        (e.g. =AVERAGE(B6:E6)), auto-filled with relative references. Alternatively set driver to the aligned first
        manual input and replacement to a numeric value. Use only earlier data. Provide unit and reason. Cite both
        links, quote counts from the receipt, report errors (actual minus forecast), avoid tuning on test results and never claim adoption."""
        return await execute(request)

    tools = [find_model_workbooks,diagnose_model_workbook,inspect_model_workbook,backtest_model_copy]
    for t in tools:
        t.handle_tool_error=True
    return [GrantedTool(t,"working_note_write" if t is backtest_model_copy else "read",label)
            for t,label in zip(tools,("查找授权工作簿","模型结构与误差诊断","读取公式与假设","按明确授权创建复验底稿，原件不变"))]
