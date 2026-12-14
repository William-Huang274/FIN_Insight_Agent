"""Personal research decisions, fixed evidence and explicit per-request selections."""

from collections import Counter
import asyncio
import json
from pydantic import Field,model_validator
from datetime import date
from uuid import UUID
from typing import Literal
from ...application import workspace_index as idx

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool as io

from sec_agent.research_foundation import research_desk as d, project_work as work
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_library import ProjectLibrary
from sec_agent.research_foundation.research_desk import Refs as Refs
from . import project_work as pw


def turns(state):
    """Only committed native messages can establish a follow-up's position."""
    users = [m for m in state.get("values", {}).get("conversation", []) if m.get("role") == "user"]
    ids = Counter(m.get("request_message_id") for m in users)
    return {
        m["request_message_id"]: i
        for i, m in enumerate(users, start=2)
        if m.get("request_message_id") and ids[m["request_message_id"]] == 1
    }


def order(events):
    counts = Counter()
    for event in events:
        rid = event.get("run_id")
        counts[rid] += 1
        event["display_order"] = counts[rid] if rid else None


def refs(values):
    return d.Resolve(desk_refs=values or []).model_dump(mode="json")["desk_refs"]


async def selection(service, owner, pid, meta, values, tid=None):
    if not values:
        return {}
    async with pw.errors():
        d.check_scope(meta)
        if not owner or meta.get("owner_id") != owner:
            raise work.Unavailable()
        if tid is not None:
            assigned = await pw.current(service, owner, tid)
            if pid and str(pid) != assigned:
                raise work.Conflict("会话归属已改变，请重新选择。")
            pid = assigned
        if not pid or not pw._path(service):
            raise work.Conflict("请先指定本人项目。")
        lib = await io(ProjectLibrary, pw._path(service))
        desk = await io(
            d.Desk(
                lib,
                service.attachment_store.root,
                service.sdk,
                owner,
                pid,
                d.ceiling(meta),
                lambda row: pw.authorize(service, row),
            ).snapshot
        )
        picks = refs(values)
        items, _ = await desk.resolve(picks, caller=meta)
        return dict(project_id=str(pid), refs=picks, sha256=d.selection_digest(items))


async def verified(service, thread, saved):
    if not saved:
        return {}
    meta = thread["metadata"]
    current = await selection(
        service, meta.get("owner_id"), saved["project_id"], meta, saved["refs"], thread["thread_id"]
    )
    if current != saved:
        raise HTTPException(409, "本次引用已变化，请重新选择。")
    return current


def bind(config, picked, *, clear=False):
    if picked or clear:
        config.setdefault("configurable", {})["finsight_desk"] = picked
    return {"desk_refs": picked["refs"], "desk_selection": picked} if picked else {}


def require_created(thread, meta):
    if (
        meta.get("desk_selection")
        and thread.get("metadata", {}).get("desk_selection") != meta["desk_selection"]
    ):
        raise HTTPException(409, "未能确认工作台选择，未启动模型。")


async def visible(desk, ident=None, view='full', suggest=d.suggest):
    output = dict(
        questions=[],
        models=[],
        relations=[],
        documents=[],
        suggestions=[],
        corrections=[],
        unavailable=0,
        archived=bool(desk.work["project"].get("archived")),
    )
    history = []
    candidates = []
    latest = set()
    suppressed = set()
    unavailable = (work.Unavailable, work.Conflict, ProjectAssetUnavailable, KeyError)
    for row in desk.log:
        key, kind = row["id"], row["kind"]
        if view=='models' and kind not in ('model','question','relation','document'):
            continue
        if (ident and key != ident) or desk.latest[key].get("removed"):
            continue
        if not ident and kind == "correction" and desk.latest[key]["revision"] != row["revision"]:
            continue
        if desk.cutoff and d.day(row["updated_at"]) > desk.cutoff:
            continue
        if key in latest and not ident and kind == "relation":
            continue
        latest.add(key)
        try:
            await desk.check(row)
            if kind == "document":
                row, text, _ = await desk.item(key, row["revision"])
                candidates.append((row, row["title"] + " " + text))
        except HTTPException as exc:
            if exc.status_code not in (403, 404, 409, 410):
                raise
            output["unavailable"] += 1
            continue
        except unavailable:
            output["unavailable"] += 1
            continue
        if kind == "relation":
            suppressed.add(d.pair(row))
        if kind == "correction":
            original, _, _ = await desk.item(*d.endpoint(row, "item"))
            evidence = []
            for ref in row["evidence"]:
                source, _, _ = await desk.item(ref["id"], ref["revision"])
                evidence.append(dict(ref, title=source["title"], url=source["url"]))
            row = dict(row, original_title=original["title"], original_url=original["url"],
                       evidence=evidence)
        history.append(row)
        output[kind + "s"].append(row)
    if ident:
        await io(desk.stable)
        if not history:
            raise work.Unavailable()
        return dict(items=history)
    questions = {}
    for q in output["questions"]:
        questions.setdefault(q["id"], q)
    if view!="models" and any(q["status"] in ("open", "watching") for q in questions.values()):
        for key, row in desk.work["items"].items():
            try:
                item, text, _ = await desk.item(key, row["revision"])
            except HTTPException as exc:
                if exc.status_code not in (403, 404, 409, 410):
                    raise
                continue
            except unavailable:
                continue
            candidates.append((item, " ".join([item["title"], *item.get("tags", []), text])))
        output["suggestions"] = await io(suggest, list(questions.values()), candidates, suppressed)
    positions = {(r["id"], r["revision"]): i for i, r in enumerate(desk.log)}
    for index, model in enumerate(output["models"]):
        hints = []
        for param in model["parameters"]:
            if param.get("field_id"):
                try:
                    info=await io(pin_info,desk,dict(field=param["field_id"],revision=param["field_revision"]))
                except (work.Unavailable,work.Conflict,ProjectAssetUnavailable,KeyError):
                    hints.append("关联字段的新版暂不可核对。")
                    continue
                if info["current"]!=info["revision"] or info["pending"]:
                    hints.append(f'{info["title"]} 固定为 {info["value"]} {info["unit"]}，当前为 {info["latest_value"]} {info["latest_unit"]}。请复核后再更新模型。')
        qid = model.get("question_id")
        current = questions.get(qid)
        if current and current["revision"] > model["question_revision"]:
            hints.append("关联问题已修订到第 " + str(current["revision"]) + " 版，请核对原假设。")
        newer = [
            r
            for r in output["relations"]
            if r["question_id"] == qid
            and r["status"] == "confirmed"
            and positions[r["id"], r["revision"]] < positions[model["id"], model["revision"]]
        ]
        if newer:
            hints.append("保存模型后确认了 " + str(len(newer)) + " 条相关证据关系，请复查参数。")
        output["models"][index] = dict(model, review_hints=hints)
    await io(desk.stable)
    return output


async def older_calculations(service,reads,desk,tid,missing):
    """Resolve a quoted older calculation only against the exact history excerpt and checkpoint."""
    from collections import defaultdict
    import re
    from sec_agent.agent_runtime import reader_evidence
    from sec_agent.research_foundation.project_work_sources import texts
    wanted={k for k in missing if k.startswith("CALC::")}
    if not wanted:
        return {}
    state=await service.sdk.threads.get_state(tid)
    candidates={}
    for m in (state.get("values") or {}).get("messages",[]):
        if m.get("type")!="tool" or m.get("name")!="read_research_history" or m.get("status","success")!="success":
            continue
        artifact=m.get("artifact")
        if not isinstance(artifact,dict):
            continue
        for x in artifact.get("items",[]):
            if not isinstance(x,dict) or x.get("kind")!="project_turn":
                continue
            parts=str(x.get("reference","")).split(".")
            if len(parts)!=7 or parts[:2]!=["c",desk.pid]:
                continue
            _,_,source,cp,start,end,sha=parts
            if desk.work["assignments"].get(source)!=desk.pid or not start.isdigit() or not end.isdigit():
                continue
            excerpt=x.get("text","")
            if isinstance(excerpt,str) and any(k in excerpt for k in wanted):
                candidates.setdefault((source,cp),[]).append((int(start),int(end),sha,excerpt))
    # Do not turn opening one section into a scan of the entire project.
    if len(candidates)>6:
        return {}
    hits=defaultdict(dict)
    for (source,cp),ranges in candidates.items():
        try:
            header,_=await reads.thread(source)
        except (work.Unavailable,ProjectAssetUnavailable):
            continue
        if header["metadata"].get("surface")!="finsight_general_conversation":
            continue
        prior=await service.sdk.threads.get_state(source,checkpoint=dict(checkpoint_id=cp,checkpoint_ns=""))
        if str((prior.get("checkpoint") or {}).get("checkpoint_id"))!=cp:
            continue
        values=prior.get("values") or {}
        text,_,_=await io(texts,values,"conversation",header["metadata"])
        actions=await io(reader_evidence.conversation,values.get("messages",[]))
        digest=work.digest(text)
        for start,end,sha,excerpt in ranges:
            body=text[start:end]
            if not 0<=start<end<=len(text) or work.digest(body)!=sha or excerpt not in body:
                continue
            for action in actions:
                for item in action.get("items",[]):
                    sid=item.get("source_id")
                    if (item.get("kind")=="calculation" and sid in wanted
                            and re.search(r"(?<![A-Za-z0-9_])"+re.escape(sid)+r"(?![A-Za-z0-9_-])",excerpt)):
                        hits[sid][source,cp,start,end]=dict(title="历史原算式 · "+item["title"],
                            url=d.link(desk.pid,turn=source,checkpoint=cp,start=start,end=end,digest=digest))
    return {k:next(iter(rows.values())) for k,rows in hits.items() if len(rows)==1}


class PaperWatch(d.Strict):
    note: str = Field(default="",max_length=64)
    base: int = Field(default=0,ge=0)


class AnswerPaper(d.Strict):
    checkpoint: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=256)
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    target: str = Field(default="", max_length=64)
    base: int = Field(default=0, ge=0)


def review_answers(state):
    """Summarize explicit passages only. Keep provisional and ambiguous messages out."""
    import re
    from sec_agent.research_foundation.project_work_sources import public_messages
    from sec_agent.research_foundation.research_outline import outline

    messages = public_messages(state)
    counts = Counter(m.get("id") for m in messages)
    answers = []
    pending = False
    for m in messages:
        if m["role"] == "user":
            pending = True
        if not m.get("final_answer") or not m.get("id") or counts[m["id"]] != 1:
            continue
        pending = False
        text = m["content"]
        info = outline(text)
        passages = []
        for part in info["sections"]:
            title = part["title"]
            if re.search("相比|上次|此前|前次|上轮|修订|改了|改动|分歧|沿用|原判断|调整判断|修正", title):
                group = "与此前研究的比较"
            elif part["group"] in ("假设与情景", "复核条件") or re.search("推翻|失效|改判|挑战|待查", title):
                group = "假设与复核条件"
            else:
                continue
            passages.append(dict(group=group, title=title, start=part["start"], end=part["end"]))
        answers.append(dict(number=len(answers)+1,message=m["id"], digest=info["sha256"], title=text.strip().splitlines()[0].lstrip("# ")[:96],
                            text=text, passages=passages))
    # Legacy submissions have real tool receipts but no post-answer delivery row.
    # Bind only unique matching tool calls in one user turn, to its last final answer.
    by_id={r["message"]:r for r in answers}
    calls, receipts, saved, last = {}, [], [], None
    def flush():
        if last and receipts:
            last["proposal_receipts"]=list(dict.fromkeys(receipts))
        if last and saved:
            last["paper_receipts"]=[{"id":k,"version":v} for k,v in dict.fromkeys(saved)]
    for msg in state.get("values",{}).get("messages",[]):
        role=msg.get("type") or msg.get("role")
        if role in ("user","human"):
            flush()
            calls,receipts,saved,last={},[],[],None
        elif role in ("assistant","ai"):
            for tool in msg.get("tool_calls") or []:
                if isinstance(tool,dict) and tool.get("id"):
                    cid=tool["id"]
                    calls[cid]=tool.get("name") if cid not in calls else None
            if msg.get("id") in by_id:
                last=by_id[msg["id"]]
        elif role=="tool" and calls.pop(msg.get("tool_call_id"),None)=="WriteWorkingNote":
            last=None
            try:
                value=json.loads(msg["content"])
                if value.get("proposed") is True and re.fullmatch(r"[a-f0-9]{32}",value.get("proposal_id","")):
                    receipts.append(value["proposal_id"])
                elif (value.get("saved") is True and not value.get("unchanged") and type(value.get("version")) is int
                        and value["version"]>0 and re.fullmatch(r"[a-f0-9]{32}",value.get("note_id",""))):
                    saved.append((value["note_id"],value["version"]))
            except (KeyError,TypeError,ValueError,AttributeError):
                pass
    flush()
    return answers, pending


def review_values(desk, changes):
    """Compare only versions of the same registered field under current grants."""
    from sec_agent.research_foundation import research_continuity as journal
    fin = journal.fin
    reg = fin.Register(desk.lib,desk.owner,desk.pid,desk.cutoff)
    with desk.lib.documents.connect() as db:
        db.execute("BEGIN")
        for row in changes:
            if row["kind"]!="field" or not row.get("id"):
                continue
            try:
                pair = []
                for rev in (row["revision"],row["current"]):
                    item,_ = reg.inspect(db,fin.one(db,reg.s,row["id"],rev))
                    if not item["allowed"]:
                        raise work.Unavailable()
                    pair.append(dict(value=item["value"],unit=item["unit"],period=item["period"]))
                row["values"]=pair
            except journal.DENIED:
                raise work.Conflict("引用权限或版本已变化，请重新核对。") from None


def review_archive(desk, tid):
    """Attribute first storage by the shared insert timestamp, never by citation text."""
    from sec_agent.research_foundation.research_archive import Archive

    archive = Archive(desk.lib, desk.owner, desk.pid)
    result = []
    with desk.lib.documents.connect() as db:
        db.execute("BEGIN")
        ctx = archive.context(db)
        keys = db.execute("""SELECT u.k, min(u.at) FROM research_uses u
                          WHERE u.s=? AND u.tid=? GROUP BY u.k ORDER BY min(u.at) DESC,u.k""",
                          (archive.s, tid))
        for key, first in keys:
            try:
                row = archive.inspect(db, key, ctx)
            except (work.Unavailable, work.Conflict):
                continue
            result.append(dict(new=first == row["at"], **{k:row.get(k) for k in
                ("kind","title","grade","url","period","value","unit","allowed")}))
            if len(result) == 401:
                break
    return dict(rows=result[:400], partial=len(result)>400)


def answer_paper(memory, tid, chosen, body):
    from types import SimpleNamespace
    from urllib.parse import quote
    if (body.message,body.digest) != (chosen["message"],chosen["digest"]):
        raise HTTPException(409,"原答已变化，请刷新后再核对。")
    source = ("/api/v1/conversations/"+tid+"/messages/"+quote(body.message,safe="")+
              "/export/md?checkpoint_id="+quote(body.checkpoint,safe=""))
    provenance = "\n\n---\n\n源自[会话原答]("+source+") · 供审阅，未自动采纳。\n"
    content = chosen["text"] + provenance
    if body.target:
        note = next((r for r in memory.manifest() if r["id"]==body.target and r["actor"]=="conversation"),None)
        if not note or not body.base:
            raise HTTPException(409,"请重新选择本会话底稿的当前版本。")
        result = memory.propose(note, SimpleNamespace(title=note["title"],mode="replace",body=content,
            base_version=body.base,rationale="按所选完整回答对照全文。请逐段核对，尤其留意原稿独有的内容。来源 "+source))
        if not result.get("proposed"):
            raise HTTPException(409,result.get("notice","请核对原稿版本。"))
        return result
    if body.base:
        raise HTTPException(409,"缺少对照底稿。")
    title = (chosen["title"] or "研究回答") + " · 第"+str(chosen["number"])+"份回答副本"
    existing = next((r for r in memory.manifest() if r["actor"]=="conversation" and r["title"]==title),None)
    if existing:
        original = memory.export_markdown(existing["id"],1).get("markdown","")
        if original.startswith(chosen["text"]+provenance.split("?checkpoint_id=")[0]+"?checkpoint_id=") and original.endswith(") · 供审阅，未自动采纳。\n"):
            return dict(saved=True,unchanged=True,note_id=existing["id"],version=existing["version"])
        raise HTTPException(409,"同名底稿已存在，请选择对照修订。")
    # The user explicitly protects this copy. Later agent writes must go through review.
    result = memory.save(title,content,user_edit=True)
    if not result.get("saved"):
        raise HTTPException(409,result.get("reason","请刷新核对底稿。"))
    return result


def router(library, service, access, root):
    routes = APIRouter(prefix="/desk")
    ctx = Depends(access)

    async def load(c, cutoff=None):
        return await io(
            d.Desk(
                library, root, service.sdk, c[0], c[1], cutoff, lambda row: pw.authorize(service, row)
            ).snapshot
        )

    @routes.get("")
    async def catalog(as_of: date | None = None, c=ctx, view:Literal['full','models']='full'):
        desk = await load(c, as_of)
        reads = pw.DirectoryReads(service, desk.owner, desk.pid, desk.work["assignments"])
        desk.resolve_source = reads.resolve
        pins = [(i["thread_id"], i["checkpoint_id"]) for i in desk.work["items"].values()]
        documents=idx.Documents(desk)
        # The full view matches every current excerpt to open questions. Verify
        # those threads together and retain the second, independent grant check.
        checks = [reads.index.prime(pins), io(documents.prepare)]
        if view == 'full' and pins and any(
            r['kind'] == 'question' and r.get('status') in ('open', 'watching')
            and not r.get('removed') for r in desk.latest.values()
        ):
            checks.append(reads.prefetch([t for t, _ in pins if desk.work['assignments'].get(t) in (None, '', desk.pid)]))
        await asyncio.gather(*checks)
        await reads.warm([], desk.work["items"].values())
        desk.resolve_excerpt=documents.resolve
        result = await visible(desk,view=view,suggest=documents.suggest)
        if view!='full':
            result['view']=view
        await asyncio.gather(io(documents.recheck), reads.recheck())
        await io(desk.stable)
        return result

    @routes.get("/citations/{thread}")
    async def citations(thread: UUID, key: list[str] = Query(max_length=32), c=ctx):
        from sec_agent.research_foundation import research_continuity as journal
        desk = await load(c)
        tid = str(thread)
        if desk.work["assignments"].get(tid)!=desk.pid or any(len(k)>180 for k in key):
            raise HTTPException(404,"无法读取本次引用。")
        reads = pw.DirectoryReads(service,desk.owner,desk.pid,desk.work["assignments"])
        await reads.thread(tid)
        result = await io(journal.cited,desk,tid,key)
        result.update(await older_calculations(service,reads,desk,tid,set(key)-result.keys()))
        await reads.recheck()
        await io(desk.stable)
        return result

    def directory(desk):
        reads=pw.DirectoryReads(service,desk.owner,desk.pid,desk.work["assignments"])
        desk.resolve_source=reads.resolve
        return reads

    @routes.get("/pins")
    async def pins(thread:UUID,note:str,version:int=Query(ge=1),c=ctx):
        desk=await load(c)
        reads=directory(desk)
        key=dict(thread=str(thread),note=note,version=version)
        await paper(desk,reads,key)
        result=[]
        for row in await io(paper_rows,desk,str(thread),note,version):
            try:
                result.append(await io(pin_info,desk,row))
            except (work.Unavailable,work.Conflict,KeyError):
                result.append(dict(line=row["line"],unavailable=True))
        await reads.recheck()
        return dict(rows=result)

    @routes.post("/pins")
    async def pin(body:PaperPin,c=ctx):
        desk=await load(c)
        reads=directory(desk)
        row=body.model_dump(mode="json")
        source=await paper(desk,reads,row)
        info=await io(pin_info,desk,row)
        await reads.recheck()
        await io(desk.stable)
        await io(store_pin,desk,row)
        return info

    @routes.get("/canvas")
    async def canvas(c=ctx):
        desk=await load(c)
        return await canvas_view(desk,directory(desk),await io(canvas_read,desk))

    @routes.put("/canvas")
    async def save_canvas(body:Canvas,c=ctx):
        desk=await load(c)
        value=body.model_dump(mode="json")
        await canvas_view(desk,directory(desk),value,True)
        await io(canvas_save,desk,value)
        return dict(revision=value["revision"]+1)

    @routes.get("/impact")
    async def impact(kind: Literal["field","item","question"], ident: UUID, revision: int = Query(ge=1), c=ctx):
        from sec_agent.research_foundation import research_continuity as journal
        desk=await load(c)
        reads=pw.DirectoryReads(service,desk.owner,desk.pid,desk.work["assignments"])
        desk.resolve_source=reads.resolve
        result=await journal.impact(desk,kind,str(ident),revision)
        if kind=="field":
            fields={(x["id"],x["revision"]):x for x in result["rows"] if x["kind"]=="field"}
            for row in await io(paper_rows,desk):
                upstream=fields.get((row["field"],row["revision"]))
                if not upstream:continue
                try:
                    note=await paper(desk,reads,row)
                except (work.Unavailable,work.Conflict,ProjectAssetUnavailable,KeyError):
                    continue
                except HTTPException as exc:
                    if exc.status_code not in (403,404):raise
                    continue
                result["rows"].append(dict(kind="paper",id=row["note"]+"-"+str(row["line"]),paper=dict(row,research=note["research"]),
                    title=note["title"]+" · 第 "+str(row["line"])+" 行",revision=row["version"],
                    current=note["current"],excerpt=note["excerpt"],depth=upstream["depth"]+1,
                    parents=[upstream["title"]],pending=upstream["current"]!=upstream["revision"] or upstream["pending"]))
        await reads.recheck()
        await io(desk.stable)
        return result

    async def review_scope(c, thread, *, local_only=False):
        from sec_agent.agent_runtime.working_memory_tools import memory_for, memory_enabled
        desk = await load(c)
        tid = str(thread)
        if desk.work["assignments"].get(tid) != desk.pid:
            raise HTTPException(404,"此会话不在当前项目中。")
        reads = pw.DirectoryReads(service,desk.owner,desk.pid,desk.work["assignments"])
        if local_only:
            # Only project the owner's own checkpoint and private notes. No linked
            # source resolution, counts, errors or bytes may escape before authorize.
            header=await pw.sources.header(service.sdk,desk.owner,tid)
            reads.local_header=header
        else:
            await reads.prefetch([tid])
            header,_ = await reads.thread(tid)
        meta = header["metadata"]
        if meta.get("surface") != "finsight_general_conversation" or meta.get("working_note_target"):
            raise HTTPException(404,"请打开原研究会话查看。")
        desk.resolve_source = reads.resolve
        memory = memory_for({},"conversation",owner=desk.owner,workspace=tid) if memory_enabled() else None
        state = await service.sdk.threads.get_state(tid)
        answers,pending = await io(review_answers,state)
        cp = str((state.get("checkpoint") or {}).get("checkpoint_id") or "")
        writable = bool(memory and cp and not desk.work["project"].get("archived")
                        and header.get("status") not in ("busy","interrupted"))
        return desk,reads,memory,answers,pending,cp,writable

    @routes.post("/review/{thread}/watch")
    async def watch(thread:UUID,body:PaperWatch,c=ctx):
        desk,reads,memory,_,_,_,writable=await review_scope(c,thread)
        if not memory or (body.note and not writable):
            raise HTTPException(409,"请在会话空闲时选择底稿。")
        await reads.recheck()
        await io(desk.stable)
        try:
            return dict(watch=await io(memory.watch,body.note,body.base))
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None

    @routes.get("/review/{thread}")
    async def review(thread: UUID, message: str = Query("",max_length=256), c=ctx,
                     view:Literal["full","summary","answer"]="full"):
        quick=view=="summary"
        desk,reads,memory,answers,pending,cp,writable = await review_scope(c,thread,local_only=True)
        index = next((i for i,a in enumerate(answers) if a["message"]==message),-1) if message else len(answers)-1
        if view=="answer":
            if not message or index<0:
                raise HTTPException(404,"找不到这条已交付的回答。")
            answer=answers[index]
            def load_changes():
                import hashlib
                delivery=memory.delivery(message,hashlib.sha256(answer["text"].encode()).hexdigest()) if memory else None
                pids=list(answer.get("proposal_receipts",[]))
                if delivery and delivery.get("pid"):
                    pids.append(delivery["pid"])
                revisions=[]
                for pid in dict.fromkeys(pids):
                    rows=memory.proposals(pid) if memory else []
                    if rows:
                        row=rows[0]
                        revisions.append({k:row[k] for k in ("pid","note","title","base","version","result","decisions")} |
                            {"total":sum(bool(c["changed"]) for c in row["chunks"]),"rationale":row.get("rationale")})
                return dict(message=message,status=(delivery or {}).get("status"),reason=(delivery or {}).get("reason"),
                            writable=writable,revisions=revisions)
            changes=await io(load_changes)
            header=reads.local_header
            await pw.authorize(service,header)
            if await pw.sources.header(service.sdk,desk.owner,str(thread))!=header:
                raise HTTPException(409,"会话已变化，请重新核对。")
            await io(desk.stable)
            return changes
        papers = [r for r in await io(memory.manifest) if r["actor"]=="conversation"] if memory else []
        proposals = [r for r in await io(memory.proposals) if r["decisions"] is None] if memory else []
        result = dict(checkpoint=cp,writable=writable,pending=pending,
                      answers=[dict(message=x["message"],title=x["title"]) for x in answers],
                      selected=answers[index] if index>=0 else None,previous=answers[index-1] if index>0 else None,
                      papers=papers,proposals=proposals,
                      revisions=await io(memory.review_history) if memory else [])
        result["watch"]=await io(memory.watch) if memory else None
        if memory and index>=0:
            import hashlib
            result["delivery"]=await io(memory.delivery,answers[index]["message"],
                                        hashlib.sha256(answers[index]["text"].encode()).hexdigest())
        if memory and index>=0:
            # Read the pinned version, not just a title or a model claim. Only the authorized
            # conversation's own manifest is eligible. No full paper text in this listing.
            manifest={v["id"]:v for v in papers}
            result["written"]=[]
            for item in answers[index].get("paper_receipts",[]):
                if item["id"] in manifest:
                    record=await io(memory.read,item["id"],version=item["version"],limit=1)
                    if record.get("found"):
                        result["written"].append(dict(**item,title=manifest[item["id"]]["title"]))
        if memory and index>=0 and not result.get("delivery"):
            for pid in reversed(answers[index].get("proposal_receipts",[])):
                rows=await io(memory.proposals,pid)
                if rows:
                    r=rows[0]
                    result["delivery"]=dict(status="submitted",reason="本轮实际写入回执已与底稿提案核对。",pid=pid,base=r["base"],
                                            decisions=r["decisions"],result=r["result"])
                    break
        if quick:
            tid=str(thread)
            # A single mandatory full source check at the release boundary.
            # Match the owner header on both sides and reject concurrent changes.
            header=reads.local_header
            await pw.authorize(service,header)
            if await pw.sources.header(service.sdk,desk.owner,tid)!=header:
                raise HTTPException(409,"会话已变化，请重新核对。")
            await io(desk.stable)
            if message and index<0:
                raise HTTPException(404,"找不到可核对的完整回答。")
            return dict(**result,view="summary")
        # Reuse the authorized headers for both panels. Recheck after all projections.
        from sec_agent.research_foundation import research_continuity as journal
        tid = str(thread)
        async def permitted(t):
            return t == tid
        uses = await journal.page(desk,permitted,tid,limit=80)
        changes = [x for x in uses["rows"] if x["status"] not in ("current","pinned")]
        await io(review_values,desk,changes)
        # Active objections must still match the original passage and current grants.
        objections = {}
        if any(r["kind"]=="correction" and r["status"]=="active" for r in desk.latest.values()):
            for key,rev in dict.fromkeys((r["id"],r["revision"]) for r in uses["rows"]
                                         if r["kind"]=="item" and r.get("id")):
                try:
                    notes,_ = await desk.corrections_for(key,rev)
                except journal.DENIED:
                    continue
                for note in notes:
                    objections[note["id"]] = {k:note[k] for k in
                        ("original_title","original_url","comment","reason","category","revision")}
        archive = await io(review_archive,desk,tid)
        # Project private state locally. Check every grant at release, including
        # the current conversation when no selection referenced its checkpoint.
        if tid not in reads.headers:
            await pw.authorize(service,reads.local_header)
        await reads.recheck()
        if await pw.sources.header(service.sdk,desk.owner,tid)!=reads.local_header:
            raise HTTPException(409,"会话已变化，请重新核对。")
        if message and index<0:
            raise HTTPException(404,"找不到可核对的完整回答。")
        await io(desk.stable)
        return dict(**result,objections=list(objections.values()),archive=archive,changes=changes,more=uses["next_offset"] is not None,
                    history=[r for r in uses["rows"] if r.get("url") and r["kind"]!="archive"])

    @routes.post("/review/{thread}/paper")
    async def copy_answer(thread: UUID, body: AnswerPaper, c=ctx):
        desk,reads,memory,answers,_,cp,writable = await review_scope(c,thread)
        chosen = next((x for x in answers if x["message"]==body.message),None)
        if not writable or cp!=body.checkpoint or not chosen:
            raise HTTPException(409,"请检查会话状态、原答版本和底稿权限，再刷新。")
        await reads.recheck()
        await io(desk.stable)
        return await io(answer_paper,memory,str(thread),chosen,body)

    @routes.get("/continuity")
    async def continuity(view: Literal["memory","uses"], thread: UUID | None = None,
                         run: str = Query("",max_length=100), q: str = Query("",max_length=160),
                         kind: str = Query("",max_length=24), ident: str = Query("",max_length=128),
                         offset: int = Query(0,ge=0), revision: int | None = Query(None,ge=1), c=ctx):
        from sec_agent.research_foundation import research_continuity as journal
        desk = await load(c)
        reads = pw.DirectoryReads(service,desk.owner,desk.pid,desk.work["assignments"])
        desk.resolve_source = reads.resolve
        documents = idx.Documents(desk)
        desk.resolve_excerpt = documents.resolve

        async def allowed(tid):
            try:
                await reads.thread(tid)
                return True
            except (work.Unavailable,ProjectAssetUnavailable,KeyError):
                return False
            except HTTPException as exc:
                if exc.status_code not in (403,404):
                    raise
                return False
        if thread and (desk.work["assignments"].get(str(thread))!=desk.pid or not await allowed(str(thread))):
            raise HTTPException(404,"无法读取该会话。")
        async def recheck():
            await asyncio.gather(io(documents.recheck), reads.recheck(fixed_history=view == "uses"))

        if view == "memory":
            result, *_ = await journal.memories(desk, q, limit=8, offset=offset, recheck=recheck)
        else:
            async def prefetch(tids):
                missing = tids - reads.headers.keys() - reads.denied
                if missing:
                    found = await reads.batch(missing)
                    reads.headers.update(found)
                    reads.denied.update(missing - found.keys())

            result = await journal.page(
                desk, allowed, str(thread or ""), run, offset, 12, kind, ident, revision,
                prefetch=prefetch, recheck=recheck,
            )
        for entry in result["rows"]:
            header = reads.headers.get(entry["thread"])
            if header:
                entry["research"] = header[0]["metadata"].get("surface")=="research_workbench"
        return result

    @routes.get("/history/{ident}")
    async def history(ident: UUID, as_of: date | None = None, c=ctx):
        return await visible(await load(c, as_of), str(ident))

    @routes.post("/resolve")
    async def resolve(body: d.Resolve, c=ctx):
        items, _ = await (await load(c, body.as_of)).resolve(refs(body.desk_refs))
        return dict(items=items)

    @routes.get("/document")
    async def document(
        document_id: str = Query(min_length=1, max_length=500),
        offset: int = Query(0, ge=0),
        limit: int = Query(8000, ge=1, le=8000),
        as_of: date | None = None,
        c=ctx,
    ):
        info, text, _ = await io(d.document, library, c[0], c[1], document_id, as_of)
        window = pw._window(text, offset, limit)
        end = window["end_offset"]
        return dict(info, **window, next_offset=end if end < len(text) else None)

    @routes.post("/documents")
    async def excerpt(body: d.Excerpt, c=ctx):
        desk = await load(c)
        row = await desk.save("document", dict(body.model_dump(), revision=0))
        return (await io(d.excerpt, library, c[0], c[1], row, None))[0]

    @routes.delete("/documents/{ident}")
    async def remove(ident: UUID, revision: int = Query(ge=1), c=ctx):
        desk = await load(c)
        return await desk.save("document", dict(id=str(ident), revision=revision, removed=True))

    @routes.post("/questions")
    async def question(body: d.Question, c=ctx):
        return await (await load(c)).save("question", body.model_dump(mode="json"))

    @routes.post("/corrections")
    async def correction(body: d.Correction, c=ctx):
        return await (await load(c)).save("correction", body.model_dump(mode="json"))

    @routes.post("/relations")
    async def relation(body: d.Relation, c=ctx):
        return await (await load(c)).save("relation", body.model_dump(mode="json"))

    @routes.post("/models")
    async def model(body: d.Model, c=ctx):
        return await (await load(c)).save("model", body.model_dump(mode="json"))

    @routes.post("/preview")
    async def preview(body: d.Model, c=ctx):
        desk = await load(c)
        row = body.model_dump(mode="json")
        if row["id"]:
            desk.record("model", row["id"], row["revision"])
        await desk.check(row)
        await io(desk.stable)
        return dict(row, results=d.calculate(row))

    from . import financial_fields
    routes.include_router(financial_fields.router(library, access, getattr(service,"intake_library_path",None)))
    return routes


class PaperPin(d.Strict):
    thread: UUID
    note: str = Field(pattern="^[a-f0-9]{32}$")
    version: int = Field(ge=1)
    line: int = Field(ge=1)
    field: UUID
    revision: int = Field(ge=1)
    remove: bool=False


async def paper(desk,reads,row):
    from .working_notes import memory_for,memory_enabled
    tid=row["thread"]
    if desk.work["assignments"].get(tid)!=desk.pid or not memory_enabled():
        raise work.Unavailable()
    header,_=await reads.thread(tid)
    def read():
        m=memory_for({},"reader",owner=desk.owner,workspace=tid)
        head=m.read(row["note"],limit=1)
        if not head.get("found"):raise work.Unavailable()
        version=m.export_markdown(row["note"],row["version"])
        lines=version.get("markdown","").split("\n")
        line=row.get("line",1)
        if line>len(lines) or ("line" in row and not lines[line-1].strip()):raise work.Unavailable()
        return dict(research=header["metadata"].get("surface")=="research_workbench",title=head["title"],current=head["version"],excerpt=lines[line-1][:400])
    return await io(read)


def pin_info(desk,row):
    from sec_agent.research_foundation import financial_register as fr
    reg=fr.Register(desk.lib,desk.owner,desk.pid,desk.cutoff)
    i,v=row["field"],row["revision"]
    with desk.lib.documents.connect() as db:
        old,_=reg.inspect(db,fr.one(db,reg.s,i,v))
        head,_=reg.inspect(db,fr.one(db,reg.s,i))
        if not old["allowed"] or not head["allowed"]:raise work.Unavailable()
        return dict(row,expression=old.get("expression"),inputs=old.get("inputs",{}),title=old["title"],unit=old["unit"],period=old["period"],value=old["value"],
            latest_value=head["value"],latest_unit=head["unit"],current=head["revision"],
            pending=old["pending"],url=d.link(desk.pid,view="database",field=i,revision=v))


def paper_rows(desk,tid=None,note=None,version=None):
    with desk.lib.documents.connect() as db:
        if not work.exists(db,"paper_pins"):return []
        sql="SELECT thread,note,version,line,field,revision FROM paper_pins WHERE owner=? AND project=?"
        args=[desk.owner,desk.pid]
        if tid:
            sql+=" AND thread=? AND note=? AND version=?"
            args.extend([tid,note,version])
        return [dict(zip(("thread","note","version","line","field","revision"),r)) for r in db.execute(sql,args)]


def store_pin(desk,row):
    with desk.lib.documents.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS paper_pins(owner TEXT,project TEXT,thread TEXT,note TEXT,version INTEGER,line INTEGER,field TEXT,revision INTEGER,
            PRIMARY KEY(owner,project,thread,note,version,line,field,revision))""")
        args=[desk.owner,desk.pid]+[row[k] for k in ("thread","note","version","line","field","revision")]
        sql="DELETE FROM paper_pins WHERE owner=? AND project=? AND thread=? AND note=? AND version=? AND line=? AND field=? AND revision=?" if row["remove"] else "INSERT OR IGNORE INTO paper_pins VALUES(?,?,?,?,?,?,?,?)"
        db.execute(sql,args)
        db.commit()


class Material(d.Strict):
    kind:Literal["item","field","question","model"]
    id:UUID
    revision:int=Field(ge=1)


class Shape(d.Strict):
    id:str=Field(pattern="^[a-zA-Z0-9_-]{1,64}$")
    label:str=Field(default="",max_length=240)
    category:Literal["公司","业务","产品","判断","待验证","材料"]
    material:Material|None=None
    x:float=Field(ge=-100000,le=100000)
    y:float=Field(ge=-100000,le=100000)


class Wire(d.Strict):
    id:str=Field(pattern="^[a-zA-Z0-9_-]{1,64}$")
    source:str
    target:str
    label:str=Field(min_length=1,max_length=120)


class Canvas(d.Strict):
    revision:int=Field(ge=0)
    pool:list[Material]=Field(max_length=200)
    nodes:list[Shape]=Field(max_length=300)
    edges:list[Wire]=Field(max_length=600)

    @model_validator(mode="after")
    def valid(self):
        ids={n.id for n in self.nodes}
        if len(ids)!=len(self.nodes) or len({e.id for e in self.edges})!=len(self.edges):
            raise ValueError("请移除重复编号")
        if any(e.source not in ids or e.target not in ids or e.source==e.target for e in self.edges):
            raise ValueError("连线两端须为不同的已有节点")
        if any((n.category=="材料")!=(n.material is not None) or (n.material and n.label) or (not n.material and not n.label) for n in self.nodes):
            raise ValueError("材料按来源显示，其他节点请填写名称")
        return self


def canvas_read(desk):
    with desk.lib.documents.connect() as db:
        if work.exists(db,"personal_canvas"):
            row=db.execute("SELECT body FROM personal_canvas WHERE owner=? AND project=? ORDER BY revision DESC LIMIT 1",(desk.owner,desk.pid)).fetchone()
            if row:return json.loads(row[0])
    return dict(revision=0,pool=[],nodes=[],edges=[])


def canvas_save(desk,value):
    with desk.lib.documents.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS personal_canvas(owner TEXT,project TEXT,revision INTEGER,body TEXT,PRIMARY KEY(owner,project,revision))""")
        current=db.execute("SELECT max(revision) FROM personal_canvas WHERE owner=? AND project=?",(desk.owner,desk.pid)).fetchone()[0] or 0
        if current!=value["revision"]:raise HTTPException(409,"另一窗口已保存新版。当前编辑保留，请核对后再载入。")
        db.execute("INSERT INTO personal_canvas VALUES(?,?,?,?)",(desk.owner,desk.pid,current+1,json.dumps(dict(value,revision=current+1),ensure_ascii=False)))
        db.commit()


async def canvas_view(desk,reads,value,writing=False):
    from sec_agent.research_foundation import research_continuity as journal
    sources={}
    for pin in [*value["pool"],*[n["material"] for n in value["nodes"] if n.get("material")]]:
        k,i,v=pin["kind"],pin["id"],pin["revision"]
        key=f"{k}:{i}:{v}"
        try:
            entry=await journal.inspect(desk,k,i,v)
            if k=="field":
                info=await io(pin_info,desk,dict(field=i,revision=v))
                entry.update(value=info["value"],unit=info["unit"],period=info["period"],expression=info["expression"],inputs=info["inputs"])
                for child in info["inputs"].values():
                    info2=await io(pin_info,desk,dict(field=child["id"],revision=child["revision"]))
                    sources[f'field:{child["id"]}:{child["revision"]}']=dict(title=info2["title"],value=info2["value"],unit=info2["unit"],period=info2["period"],url=info2["url"],expression=info2["expression"],inputs=info2["inputs"])
            sources[key]=entry
        except (*journal.DENIED,HTTPException):
            if writing:raise HTTPException(409,"有材料已不可用，请移除失效引用后保存。")
            sources[key]=None
    await reads.recheck()
    await io(desk.stable)
    return dict(value,sources=sources)
