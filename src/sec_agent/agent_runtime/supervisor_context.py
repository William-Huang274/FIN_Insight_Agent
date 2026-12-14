"""Load current, permitted project reviews once per run, then guard model sends."""

from datetime import datetime, timezone
from functools import partial


async def supervisor_context(sdk, store, tid, metadata, run_id, public, *, as_of=None):
    if (
        not store
        or not metadata.get("owner_id")
        or metadata.get("surface")
        not in ("research_workbench", "finsight_general_conversation")
    ):
        return "", None
    from sec_agent.research_foundation import project_work, research_desk

    try:
        research_desk.check_scope(metadata)
    except project_work.Conflict:
        # Business and history-disabled tasks must never import personal opinions.
        return "", None
    text = await research_desk.current_corrections(
        sdk, store, tid, metadata, as_of=as_of, run_id=run_id
    )
    if text and public:
        public(
            dict(
                kind="stage",
                actor="history",
                event="read",
                status="completed",
                objective="已复查本题主管意见及适用版本。修订、撤回或超出截止日的旧意见不得沿用。采取何种判断仍需核对原始证据。",
                recorded_at=datetime.now(timezone.utc).isoformat(),
                run_id=run_id,
            )
        )
    # Also covers opinions first encountered through a tool later this run.
    return text, partial(research_desk.require_current_corrections, store, tid)
