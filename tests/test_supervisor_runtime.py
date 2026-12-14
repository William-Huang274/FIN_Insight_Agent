import asyncio
import pytest
from test_supervisor_corrections import d, post, note, edit, workbench
from sec_agent.agent_runtime.supervisor_context import supervisor_context
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable


@pytest.mark.parametrize("kind", ["chat", "research"])
def test_followup_and_project_search_refresh_review(d, kind):
    item = d.select()
    row = post(d, "corrections", **note(item))
    tid = getattr(d, kind)
    meta = d.n.rows[tid]["metadata"]
    events = []

    def begin(run):
        return asyncio.run(
            supervisor_context(d.sdk, d.store, tid, meta, run, events.append)
        )

    text, gate = begin("one")
    assert not text
    first = d.find(tid)["items"][0]
    assert first["corrections"][0]["comment"] == row["comment"]
    gate()
    new = post(d, "corrections", **edit(row, comment="请核查重述前后版本"))
    with pytest.raises(ProjectAssetUnavailable):
        gate()
    text, gate = begin("two")
    assert new["comment"] in text and row["comment"] not in text and events
    gate()
    post(d, "corrections", **edit(new, status="withdrawn"))
    with pytest.raises(ProjectAssetUnavailable):
        gate()
    text, gate = begin("three")
    assert new["comment"] not in text and "不得沿用" in text
    gate()
    meta["exclude_research_history"] = True
    assert begin("four") == ("", None)
