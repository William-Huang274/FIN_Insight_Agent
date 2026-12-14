"""Project the newest public generation state for an already authorized native run."""
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
from uuid import UUID

from starlette.concurrency import run_in_threadpool

log = logging.getLogger(__name__)
ACTIVE = {"pending", "running"}
DONE = {"completed", "failed", "withdrawn"}


def compact(events):
    """Keep one progress snapshot per call. Old audit errors have no transport subtype."""
    latest, started = {}, {}
    old = None
    for row in events:
        key = row.get("call_id")
        if row.get("event") == "generation" and key:
            if key not in latest or row.get("sequence", 0) >= latest[key].get("sequence", 0):
                latest[key] = row
        if row.get("event") == "started":
            started[key] = row.get("recorded_at")
            old = None
        if (row.get("event") == "outcome" and row.get("status") == "provider_failed"
                and not row.get("error_code") and row.get("error_type") == "DispatchBlocked"
                and str(row.get("model", "")).startswith("gpt-")):
            old = dict(error_code="legacy_unclassified", error_phase="unknown",
                       objective="本次模型请求失败。旧日志未区分超时、连接和解析等原因。未自动重发，待核金额请查看本会话额度。")
            row.update(old)
        if (row.get("event") == "outcome" and row.get("recorded_at")
                and row["recorded_at"] == started.get(key) and type(row.get("elapsed_ms")) in (int, float)):
            try:
                row["recorded_at"] = (datetime.fromisoformat(row["recorded_at"]) +
                                      timedelta(milliseconds=row["elapsed_ms"])).isoformat()
                row["estimated_time"] = True
            except (ValueError, OverflowError):
                pass
        if old and row.get("event") == "failure" and row.get("error_type") == "DispatchBlocked":
            row.update(old)
    return [e for e in events if e.get("event") != "generation" or latest.get(e.get("call_id"), e) is e]


def close_stale(event, run_status):
    if event.get("event") != "generation" or event.get("status") in DONE or run_status in ACTIVE:
        return
    event.pop("preview_text", None)
    event.update(status="withdrawn", sequence=event.get("sequence", 0) + 1,
                 objective="运行已结束，未完成的预览已撤下。")


def attach(service, thread_id, event, run_status):
    if event.get("event") != "generation":
        return
    event.pop("preview_text", None)
    close_stale(event, run_status)
    if event.get("status") != "writing" or not getattr(service, "attachment_store", None):
        return
    try:
        from sec_agent.research_foundation.project_asset_access import require_task_assets
        from sec_agent.research_foundation.task_asset_updates import TaskAssetView
        thread, run, call = (str(UUID(str(x))) for x in (thread_id, event["run_id"], event["call_id"]))
        root = Path(service.audit_root).resolve()
        path = (root / thread / run / ("generation-" + call + ".json")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return
        # Never replay an old plaintext chunk off the bus. The side file is replaced
        # atomically and removed on terminal, cancellation and transition to a tool.
        require_task_assets(TaskAssetView(service.attachment_store.root, thread, run), thread)
        saved = json.loads(path.read_text(encoding="utf8"))
        text = saved.get("preview_text")
        if (saved.get("run_id") == run and saved.get("call_id") == call and saved.get("actor") == event.get("actor")
                and saved.get("status") == "writing" and saved.get("event") == "generation"
                and type(saved.get("sequence")) is int and saved["sequence"] >= event["sequence"]
                and isinstance(text, str) and 0 < len(text) <= 16384):
            event.update(preview_text=text, sequence=saved["sequence"], elapsed_ms=saved["elapsed_ms"],
                         recorded_at=saved["recorded_at"])
    except FileNotFoundError:
        pass
    except Exception as exc:
        # A revoked source or failed authorization check must never expose preview text.
        log.warning("generation preview withheld type=%s", type(exc).__name__)


async def allowed(service, thread_id, owner):
    """Recheck the private thread and sponsorship before serving ephemeral text."""
    import os
    from . import private_funding
    from sec_agent.agent_runtime import project_sponsorship as policy
    try:
        current = await service.sdk.threads.get(str(thread_id))
        meta = current['metadata']
        if (not owner or meta.get('owner_id') != owner or
                str(current['thread_id']) != str(thread_id) or not meta.get('sponsorship')):
            return False
        row = policy.for_thread(meta, thread_id, policy.settings_from(os.environ), os.environ)
        await private_funding.permitted(row)
        return True
    except Exception as exc:
        log.warning("generation scope unavailable type=%s", type(exc).__name__)
        return False


async def details(service, thread_id, thread, runs, events):
    states = {str(r['run_id']): r.get('status') for r in runs}
    authorized = None
    for event in events:
        if event.get("event") != "generation":
            continue
        state = states.get(event.get("run_id"))
        close_stale(event, state)
        if event.get("status") == "writing":
            if authorized is None:
                authorized = await allowed(service, thread_id, thread.get("metadata", {}).get("owner_id"))
            if authorized:
                await run_in_threadpool(attach, service, thread_id, event, state)


async def live(service, thread_id, run_id, event, *, owner):
    event["run_id"] = str(run_id)
    if event.get("event") != "generation" or event.get("status") != "writing":
        return
    try:
        run = await service.sdk.runs.get(str(thread_id), str(run_id))
    except Exception:
        return
    close_stale(event, run.get("status"))
    if event.get("status") == "writing" and await allowed(service, thread_id, owner):
        await run_in_threadpool(attach, service, thread_id, event, run.get("status"))
