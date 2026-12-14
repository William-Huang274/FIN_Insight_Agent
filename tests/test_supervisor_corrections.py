"""Synthetic project review lifecycle and dispatch boundaries."""
import asyncio
from uuid import uuid4

import pytest
from test_research_desk import d, post, pick, ref, use, workbench
from test_project_work import ANSWER
from sec_agent.research_foundation import research_desk as core
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable, remember_history_sources


def note(item, **kw):
    return dict(dict(item_id=item["id"], item_revision=item["revision"], category="method",
                     comment="分别核算单季和累计", reason="期间口径不同"), **kw)


def edit(row, **kw):
    return {k:v for k,v in (row | kw).items() if k not in ("kind","updated_at")}


def current(d, run, **options):
    return asyncio.run(core.current_corrections(d.sdk,d.store,d.src,d.n.rows[d.src]["metadata"],run_id=run,**options))


def test_review_never_rewrites_original_and_checks_each_dispatch(d):
    item=d.select()
    selected=pick(d,[ref(item)])
    first=post(d,"corrections",**note(item,category="objection"))
    assert first["comment"] in current(d,"one")
    assert first["comment"] in use(d,selected)
    assert ANSWER in current(d,"one")
    assert not d.get()["items"][0]["adopted"]
    second=post(d,"corrections",**edit(first,comment="复核同比基数",reason="比较基准变化"))
    post(d,"corrections",409,**edit(first))
    with pytest.raises(ProjectAssetUnavailable):
        core.require_current_corrections(d.store,d.src)
    with pytest.raises(ProjectAssetUnavailable):
        current(d,"one")
    fresh=current(d,"two")
    assert second["comment"] in fresh and first["comment"] not in fresh
    asyncio.run(core.current_corrections(d.sdk,d.store,d.chat,d.n.rows[d.chat]["metadata"],run_id="two"))
    assert second["comment"] in use(d,selected)
    post(d,"corrections",**edit(second,status="withdrawn",reason="已查到更新口径"))
    assert "不得沿用" in current(d,"three") and second["comment"] not in current(d,"three")
    core.require_current_corrections(d.store,d.src)
    history=d.get("/desk/history/"+first["id"])["items"]
    assert [r["revision"] for r in history]==[3,2,1]
    assert d.get("/desk")["corrections"][0]["status"]=="withdrawn"
    assert d.get("/items/"+item["id"]+"?revision=1")["text"]==ANSWER


def test_evidence_version_scope_and_loss_of_access(d):
    item=d.select()
    ev=d.select(title="复核材料")
    row=post(d,"corrections",**note(item,category="evidence",evidence=[ref(ev)]))
    meta=d.n.rows[d.chat]["metadata"]
    def fetch(pid=d.pid, **kw):
        return asyncio.run(core.selection_corrections(d.sdk,d.store,d.chat,meta,pid,item,**kw))
    assert not fetch(d.other)[0] and not fetch(as_of="2000-01-01")[0]
    assert not d.get("/desk?as_of=2000-01-01")["corrections"]
    meta["exclude_research_history"]=True
    assert not fetch()[0]
    del meta["exclude_research_history"]
    notes,deps=fetch()
    assert notes[0]["evidence"][0]["text"]==ANSWER and not notes[0]["adopted"]
    remember_history_sources(d.store,d.chat,deps)
    assert row["comment"] in asyncio.run(core.current_corrections(d.sdk,d.store,d.chat,meta))
    post(d,"corrections",409,**edit(row,item_id=ev["id"],evidence=[]))
    post(d,"corrections",404,**note(item,evidence=[dict(ref(ev),id=str(uuid4()))]))
    post(d,"corrections",422,**note(item,reason=" "))
    assert d.http.delete(d.url+"/items/"+ev["id"]+"?revision=1").status_code==200
    assert not d.get("/desk")["corrections"] and not fetch()[0]
    assert d.http.get(d.url+"/desk/history/"+row["id"]).status_code==404
    with pytest.raises(ProjectAssetUnavailable):
        core.require_task_assets(d.store,d.chat)


@pytest.mark.parametrize("identified", [True,False])
def test_old_judgment_after_another_checkpoint(d,identified):
    from copy import deepcopy
    values=deepcopy(next(iter(d.n.states[d.src].values()))["values"])
    if identified:
        values["messages"][2]["id"]="original"
    d.n.write(d.src,values)
    item=d.select()
    first=post(d,"corrections",**note(item))
    values=deepcopy(values)
    if identified:
        values["messages"].insert(0,dict(type="human",content="新增上下文"))
    values["messages"].extend([dict(type="human",content="再问一次"),dict(type="ai",id="different",content=ANSWER)])
    d.n.write(d.src,values)
    source=d.get("/source/"+d.src)
    def fetch(start):
        target=dict(thread_id=d.src,part="dialogue",checkpoint_id=source["checkpoint_id"],
                    sha256=source["sha256"],start=start,end=start+len(ANSWER))
        notes,deps=asyncio.run(core.selection_corrections(d.sdk,d.store,d.chat,d.n.rows[d.chat]["metadata"],
                                                        d.pid,target))
        remember_history_sources(d.store,d.chat,deps)
        return notes
    start=source["text"].index(ANSWER)
    assert fetch(start)[0]["comment"]==first["comment"]
    assert not fetch(source["text"].rindex(ANSWER))
    newer=post(d,"corrections",**edit(first,comment="只参考修订意见"))
    with pytest.raises(ProjectAssetUnavailable):
        fetch(start)
    meta=d.n.rows[d.chat]["metadata"]
    assert newer["comment"] in asyncio.run(core.current_corrections(d.sdk,d.store,d.chat,meta,run_id="next"))
    assert fetch(start)[0]["comment"]==newer["comment"]
    post(d,"corrections",**edit(newer,status="withdrawn"))
    assert "不得沿用" in asyncio.run(core.current_corrections(d.sdk,d.store,d.chat,meta,run_id="last"))
    assert not fetch(start)
