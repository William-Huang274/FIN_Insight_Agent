"""Authorized personal project directory. The native checkpoints remain authoritative."""
import asyncio
import httpx
from collections import Counter
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool as io

from sec_agent.research_foundation import project_work as work, project_work_sources as sources
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable
from sec_agent.research_foundation.project_library import ProjectLibrary
from ...application.reader_evidence import authorize
from ...application import workspace_index as idx


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Labels(Strict):
    title: str = Field(min_length=1, max_length=120)
    tags: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(default_factory=list, max_length=12)
    important: bool = Field(False, strict=True)
    tracking: bool = Field(False, strict=True)
    adopted: bool = Field(False, strict=True)
    note: str = Field('', max_length=1000)
    recall: bool = Field(True, strict=True)

    @model_validator(mode='after')
    def normalize(self):
        if self.adopted and not self.note:
            raise ValueError('采用时请说明适用范围')
        self.tags = list(dict.fromkeys(self.tags))
        return self


class Selection(Labels):
    thread_id: UUID
    checkpoint_id: UUID
    part: Literal['dialogue','report']
    sha256: str = Field(pattern='^[0-9a-f]{64}$')
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)


class Highlight(Strict):
    thread_id: UUID
    checkpoint_id: UUID
    message_id: str = Field(min_length=1,max_length=512)
    quote: str = Field(min_length=1,max_length=4000)


def highlight_selection(body, info, text):
    matches=[r for r in info['ranges'] if r.get('message_id')==body.message_id]
    if len(matches)!=1:
        raise work.Conflict('无法唯一定位这条消息，请从原文选择。')
    r=matches[0]
    content=text[r['content_start']:r['end']]
    at=content.find(body.quote)
    if at<0 or content.find(body.quote,at+1)>=0:
        raise work.Conflict('选文跨格式或重复出现，请选一段能唯一定位的连续原文。')
    start=r['content_start']+at
    return Selection(thread_id=body.thread_id,checkpoint_id=body.checkpoint_id,
        part='dialogue',sha256=info['sha256'],start=start,end=start+len(body.quote),
        title=' '.join(body.quote.split())[:72],tags=['会话高亮'],recall=False)


class Filing(Strict):
    state: Literal['normal','pinned','archived']
    previous: Literal['normal','pinned','archived']


def filing_order(state):
    return {'pinned':0,'normal':1,'archived':2}[state]


def filings(library,user,pid,change=None):
    with library.documents.connect() as db:
        if change:
            db.execute("BEGIN IMMEDIATE")
            _,assigned=work.project(db,user,pid,write=True)
            tid,edit=change
            if assigned.get(tid)!=pid:raise work.Unavailable()
            db.execute("CREATE TABLE IF NOT EXISTS conversation_filing(owner TEXT,project TEXT,thread TEXT,state TEXT,PRIMARY KEY(owner,project,thread))")
        elif not work.exists(db,'conversation_filing'):
            return {}
        saved=dict(db.execute("SELECT thread,state FROM conversation_filing WHERE owner=? AND project=?",(user,pid)))
        if change:
            if saved.get(tid,'normal')!=edit.previous:raise work.Conflict('会话归类已变，请刷新后再操作。')
            db.execute("INSERT OR REPLACE INTO conversation_filing VALUES(?,?,?,?)",(user,pid,tid,edit.state))
            saved[tid]=edit.state
        return saved


class Update(Labels):
    revision: int = Field(ge=1, strict=True)


class Goal(Strict):
    revision: int = Field(ge=0, strict=True)
    text: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)


def _path(service):
    store = getattr(service, 'attachment_store', None)
    return store.root.parent/'project-library' if store and getattr(store, 'root', None) else None


def assignments(service, owner):
    root = _path(service)
    if not root or not (root/'attachments.sqlite').is_file():
        return {}
    with work.readonly(root/'attachments.sqlite') as db:
        return work.index(db, owner).get('assignments', {})


async def current(service, owner, tid):
    return (await io(assignments, service, owner)).get(str(tid)) or None


async def validate_target(service, owner, pid, *, other=None, supported=True):
    if pid is None:
        return
    if not supported or (other and str(other)!=str(pid)):
        raise HTTPException(409,'会话类型或已选资料与个人项目不匹配。')
    def validate():
        root = _path(service)
        if not root or not (root/'attachments.sqlite').is_file():
            raise work.Unavailable()
        with work.readonly(root/'attachments.sqlite') as db:
            work.project(db, owner, str(pid), write=True)
    try:
        await io(validate)
    except (work.Unavailable, work.Conflict):
        raise HTTPException(409,'个人项目不可用或已归档。') from None


async def bind(service, owner, pid, tid):
    if pid is None:
        return
    def save():
        ProjectLibrary(_path(service)).assign_new_thread(owner, str(pid), str(tid), active_only=True)
    try:
        await io(save)
    except Exception:
        raise HTTPException(409, f'会话 {tid} 已创建，项目归属保存失败。未启动模型，请从已有会话核对。') from None


async def check_assignment(service, owner, tid):
    """Preserve the existing personal research check and allow owned general conversations."""
    try:
        await service.owned_thread(tid)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        try:
            row = await sources.header(service.sdk, owner, str(tid))
            if sources.kind(row['metadata'], owner)!='conversation':
                raise work.Unavailable()
        except work.Unavailable:
            raise HTTPException(404,'未找到本人会话') from None


def _window(text, offset, limit):
    if offset>len(text):
        raise HTTPException(416,'已超过原文范围')
    end = min(len(text),offset+limit)
    return dict(text=text[offset:end],offset=offset,end_offset=end,characters=len(text))


def _public(item, info, body):
    anchor={}
    if '会话高亮' in item.get('tags',[]) and item.get('part')=='dialogue':
        turn=0
        for r in info.get('ranges',[]):
            if r['role']=='user':turn+=1
            if r['content_start']<=item['start']<item['end']<=r['end'] and r.get('message_id'):
                anchor=dict(anchor=dict(message=r['message_id'],turn=turn,quote=body))
                break
    return {k:v for k,v in item.items() if k not in ('epoch','covered_turns','highlight_turns')} | anchor | dict(
        kind=info['kind'],source_title=info['title'],preview=body[:200],
        research_as_of=info['research_as_of'],report_version=info['report_version'],
        selected_sha256=work.digest(body))


@asynccontextmanager
async def errors():
    try:
        yield
    except work.Conflict as exc:
        raise HTTPException(409,str(exc)) from None
    except (work.Unavailable, ProjectAssetUnavailable, KeyError):
        raise HTTPException(404,'原项目、会话或所选版本不可用。') from None
    except httpx.HTTPError:
        raise HTTPException(503,'暂时无法核实会话，请稍后再试。') from None


class DirectoryReads:
    """Batch current headers and check all grants again before returning a page.

    Individual reads, writes and model dispatch keep their own validation.
    """

    def __init__(self, service, owner, pid, assignments):
        self.assignments = assignments
        self.service, self.owner, self.pid = service, owner, pid
        self.headers = {}
        self.versions = {}
        self.denied = set()
        self.index = idx.Index(owner)

    async def thread(self, tid):
        if tid in self.denied:
            raise work.Unavailable()
        if tid not in self.headers:
            row = await sources.header(self.service.sdk, self.owner, tid)
            deps = await authorize(self.service, row)
            self.headers[tid] = (row, deps or [])
        return self.headers[tid]

    def selection_key(self, item):
        return ["selection", self.pid, item.get("id"), item.get("revision"), item["part"],
                item["sha256"], item["start"], item["end"]]

    async def warm(self, tids, items):
        requests = [(self.headers[t][0], None, "directory") for t in tids]
        requests.extend((self.headers[i["thread_id"]][0], i["checkpoint_id"], self.selection_key(i))
                        for i in items if i["thread_id"] in self.headers and i.get("checkpoint_id")
                        and self.assignments.get(i["thread_id"]) in (None, "", self.pid))
        await self.index.warm(requests)

    async def resolve(self, item):
        tid = item["thread_id"]
        checkpoint = item["checkpoint_id"]
        if not checkpoint or self.assignments.get(tid) not in (None, "", self.pid):
            raise work.Unavailable()
        if not getattr(self.service, "attachment_store", None):
            raise work.Unavailable()
        row, deps = await self.thread(tid)
        part = item["part"]
        key = (tid, checkpoint, part)

        async def load():
            if key not in self.versions:
                surface = sources.kind(row["metadata"], self.owner)
                projected = await sources.project_version(
                    self.service.sdk, row, surface, part, checkpoint, deps
                )
                if len(self.versions) >= 16:
                    self.versions.pop(next(iter(self.versions)))
                self.versions[key] = projected
            info, text, _, _ = sources.selected(item, *self.versions[key])
            # Store the exact selected range, never the rest of a fixed old dialogue.
            return dict(info=info, body=text, checkpoint_id=checkpoint)

        identity = self.selection_key(item)
        selected = await self.index.read(row, checkpoint, identity, load)
        return selected["info"], selected["body"], deps, row["metadata"]

    async def batch(self, tids, *, final=False):
        from sec_agent.research_foundation.project_asset_access import (
            directory_dependencies,
        )

        tids = sorted(set(tids))
        shape = await io(
            directory_dependencies,
            getattr(self.service, "attachment_store", None),
            tids,
        )
        # Header projections have the same fields as sources.header. Share only
        # within a single authorization pass, including its owner/surface checks.
        checked, grants, source_headers, funding = {}, set(), {}, {}
        for start in range(0, len(tids), 100):
            batch = tids[start : start + 100]
            rows = await self.service.sdk.threads.search(
                ids=batch,
                limit=len(batch),
                select=["thread_id", "metadata", "status", "updated_at", "created_at"],
            )
            seen = set()
            for row in rows:
                tid = str(row["thread_id"])
                if tid not in batch or tid in seen:
                    raise work.Conflict("会话目录发生变化，请刷新。")
                seen.add(tid)
                source_headers[tid] = row
            for row in rows:
                tid = str(row["thread_id"])
                if tid in checked:
                    raise work.Conflict("会话目录发生变化，请刷新。")
                try:
                    sources.kind(row.get("metadata") or {}, self.owner)
                    deps = await authorize(
                        self.service, row, shape=shape, grants=grants, source_headers=source_headers,
                        funding=funding
                    )
                except (HTTPException, work.Unavailable, ProjectAssetUnavailable):
                    if final:
                        idx.discard(self.owner, [tid, ["terms", self.pid]])
                        raise
                    continue
                checked[tid] = (row, deps or [])
        return checked

    async def prefetch(self, tids):
        self.headers = await self.batch(tids)
        self.denied = set(tids) - self.headers.keys()
        if self.denied:
            idx.discard(self.owner, [*self.denied, ["terms", self.pid]])

    async def recheck(self, *, fixed_history=False):
        await self.index.finish()
        latest = await self.batch(self.headers, final=True)
        if fixed_history:
            # A new checkpoint changes the live conversation, not the pinned
            # citation. All metadata, source bindings and grants must still match.
            def pinned(headers):
                return {t: ({k: v for k, v in row.items() if k not in ('status', 'updated_at')}, deps)
                        for t, (row, deps) in headers.items()}
            if pinned(latest) == pinned(self.headers):
                return
        if latest != self.headers:
            raise work.Conflict('会话或资料权限有变化，请刷新后查看。')


def build_router(library, owner, service):
    router=APIRouter(prefix='/{project_id}/work')
    path=library.documents.root/'attachments.sqlite'
    root=getattr(getattr(service,'attachment_store',None),'root',None) or library.documents.root.parent/'attachments'

    async def access(project_id: UUID, request: Request, response: Response):
        response.headers['Cache-Control']='no-store'
        identity=owner(request,request.method!='GET')
        pid=str(project_id)
        async with errors():
            data=await io(work.snapshot,path,identity,pid)
            yield identity,pid,data

    ctx=Depends(access)

    async def guard(row):
        await authorize(service,row)

    async def resolve(c, item):
        user,pid,data=c
        return await sources.resolve(service.sdk,root,user,pid,data['assignments'],item,guard)

    async def find(c, ident,revision=None, *, indexed=False):
        row=c[2]['items'].get(str(ident))
        if not row:
            raise work.Unavailable()
        if revision is not None:
            from sec_agent.research_foundation.research_desk import work_version
            row=await io(work_version,path,c[0],c[1],row,revision)
        # A read can reuse the precise fixed slice already checked by the
        # directory. Never cache a grant. Writes still resolve the original.
        if indexed and getattr(service, 'attachment_store', None) and idx.directory():
            user, pid, data = c
            reads = DirectoryReads(service, user, pid, data['assignments'])
            await reads.prefetch([row['thread_id']])
            info, body, _, _ = await reads.resolve(row)
            await reads.recheck(fixed_history=True)
        else:
            info,body,_,_=await resolve(c,row)
        return row,info,body

    async def recheck(c):
        user,pid,data=c
        latest = await io(work.snapshot, path, user, pid)
        if any(
            data[k] != latest[k] for k in ("assignments", "items", "goals", "project")
        ):
            raise work.Conflict("项目已变化，请刷新后再打开。")

    @router.get("")
    async def overview(
        c=ctx,
        view: Literal["full", "records", "items", "nodes", "thread"] = "full",
        thread_id: UUID | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(30, ge=1, le=100),
        query: str = Query("", max_length=4000),
        tag: str = "",
        mark: Literal["important", "tracking", "adopted", "recall"] | None = None,
        snapshot: str | None = None,
        highlights_only: bool = False,
        include_nodes: bool = False,
        shelf: Literal["all","active","archived"]="all",
    ):
        if include_nodes and (
            view != "records" or query.strip() or tag or mark or offset or snapshot
            or shelf != "all" or thread_id or highlights_only
        ):
            raise HTTPException(422, "只有未筛选的第一页可同时读取项目摘录目录。")
        user, pid, data = c
        records, items, missing = [], [], 0
        reads = DirectoryReads(service, user, pid, data["assignments"])

        async def record(tid):
            nonlocal missing
            try:
                row, _ = await reads.thread(tid)
                meta = row["metadata"]
                kind = sources.kind(meta, user)

                async def load():
                    state = await service.sdk.threads.get_state(tid)
                    values = state.get("values") or {}
                    text, report, ranges = sources.texts(values, kind, meta)
                    turns = sources.turns(text, ranges)
                    asks = [t["question"] for t in turns if t["question"]]
                    answers = [
                        text[r["content_start"] : r["end"]]
                        for r in ranges
                        if r["final_answer"]
                    ]
                    cid = (state.get("checkpoint") or {}).get("checkpoint_id")
                    route = (
                        "conversations"
                        if kind == "conversation"
                        else "research-sessions"
                    )
                    question = (
                        values.get("question")
                        or meta.get("pending_question")
                        or next(iter(asks), "")
                    )
                    draft = (
                        not cid
                        and not turns
                        and not report
                        and row.get("status") != "busy"
                    )
                    return dict(
                        thread_id=tid,
                        kind=kind,
                        title=meta.get("title") or question[:120] or "未命名",
                        question=question,
                        status=row.get("status"),
                        phase=values.get("phase") or ("draft" if draft else None),
                        is_draft=draft,
                        question_count=len(asks),
                        last_question=asks[-1] if asks else question,
                        turns=turns,
                        dialogue_sha256=work.digest(text),
                        artifact_status=values.get("artifact_status"),
                        updated_at=str(row.get("updated_at") or ""),
                        checkpoint_id=cid,
                        has_report=bool(report),
                        report_version=values.get("report_version"),
                        answer_count=len(answers),
                        last_answer=answers[-1][:240] if answers else "",
                        evidence_url=f"/api/v1/{route}/{tid}/evidence?checkpoint_id={cid}"
                        if cid
                        else None,
                    )

                record = await reads.index.read(row, None, "directory", load)
                records.append(record)
            except HTTPException as exc:
                if exc.status_code == 409:
                    raise
                missing += 1
            except (
                httpx.HTTPError,
                work.Unavailable,
                ProjectAssetUnavailable,
                KeyError,
            ):
                missing += 1

        tids = [tid for tid, target in data["assignments"].items() if target == pid]
        if view == "thread":
            if str(thread_id) not in tids:
                raise work.Unavailable()
            tids = [str(thread_id)]
        if view in ("items", "nodes"):
            tids = []
        candidates = [
            item
            for item in data["items"].values()
            if view != "thread" or item["thread_id"] == str(thread_id)
        ]
        if highlights_only:
            if view != 'items':
                raise HTTPException(422, '高亮仅适用于片段目录。')
            candidates = [i for i in candidates if '会话高亮' in i.get('tags', [])
                          and (thread_id is None or i['thread_id'] == str(thread_id))]
        await reads.prefetch(tids + [i["thread_id"] for i in candidates])
        missing += len(set(tids) & reads.denied)
        tids = [t for t in tids if t in reads.headers]
        filing=await io(filings,library,user,pid) if view=="records" else {}
        has_archive=any(filing.get(t)=="archived" for t in tids)
        if view=="records" and shelf!="all":
            tids=[t for t in tids if (filing.get(t)=="archived")==(shelf=="archived")]
        await reads.index.prime(
            [(t, None) for t in tids]
            + [(item["thread_id"], item["checkpoint_id"]) for item in candidates]
        )
        # For unfiltered navigation only project the requested page. Bind the
        # cursor to all authorized headers, membership and known source versions.
        window = None
        if view == "records" and not query.strip():
            tids.sort(
                key=lambda t: (str(reads.headers[t][0].get("updated_at") or ""), t),
                reverse=True,
            )
            tids.sort(key=lambda t:filing_order(filing.get(t,'normal')))
            token = idx.snapshot(
                [
                    view,shelf,[filing.get(t) for t in tids],
                    data["revision"],
                    data["project"],
                    data["items"],
                    tids,
                    [reads.headers[t][0] for t in sorted(reads.headers)],
                    sorted(
                        (t, cp or "", v)
                        for (t, cp), v in reads.index.heads.items()
                        if t in reads.headers
                    ),
                ],
                snapshot,
            )
            window = dict(snapshot=token, **idx.page(tids, offset, limit))
            tids = tids[offset : offset + limit]
            # The analyst workspace needs all authorized excerpt previews, but
            # still only the first page of conversations. The index and both
            # independent authorization passes already cover these sources.
            if not include_nodes:
                candidates = [x for x in candidates if x["thread_id"] in tids]
        await reads.warm(tids, candidates)
        for i in range(0, len(tids), 4):
            await asyncio.gather(*(record(tid) for tid in tids[i : i + 4]))
        if window and len(records) != len(tids):
            raise HTTPException(503, "当前页有会话暂时无法核对，请稍后重新读取。")
        for item in candidates:
            try:
                info, body, _, _ = await reads.resolve(item)
                items.append(_public(item, info, body))
            except HTTPException as exc:
                if exc.status_code == 409:
                    raise
                missing += 1
            except (
                httpx.HTTPError,
                work.Unavailable,
                ProjectAssetUnavailable,
                KeyError,
            ):
                missing += 1
        await reads.recheck()
        await recheck(c)
        ids = {item["id"] for item in items}
        topics = Counter(t for item in items for t in item["tags"])
        result = dict(
            project=data["project"],
            revision=data["revision"],
            original_goal=data["original_goal"],
            current_goal=data["current_goal"],
            goals=data["goals"],
            topics=[dict(label=k, count=n) for k, n in topics.most_common()],
            records=sorted(records, key=lambda r: r["updated_at"], reverse=True),
            items=sorted(items, key=lambda r: r["updated_at"], reverse=True),
            unavailable=missing if view == "full" else 0,
            events=[e for e in data["events"] if e["id"] == "goal" or e["id"] in ids],
        )

        if include_nodes:
            # Match the standalone nodes projection exactly. Do not mix the
            # conversation cursor, private filing flags or turns into it.
            nodes = directory_page(dict(result, records=[]), "nodes", "", "", None, 0, limit, None)
        if view=="records":
            result["has_archive"]=has_archive
            for row in records:
                row["filing"]=filing.get(row["thread_id"],"normal")
        if view == "full":
            return result
        if view == "thread" and not records:
            raise work.Unavailable()
        if window:
            page = directory_page(result, view, query, tag, mark, 0, limit, None) | window
            if include_nodes:
                page["nodes"] = nodes
            return page
        return await io(
            directory_page, result, view, query, tag, mark, offset, limit, snapshot
        )

    @router.get('/source/{thread_id}')
    async def original(thread_id:UUID,part:Literal['dialogue','report']='dialogue',
                       checkpoint_id:UUID|None=None,offset:int=Query(0,ge=0),limit:int=Query(8000,ge=1,le=8000),c=ctx):
        user,pid,data=c
        tid=str(thread_id)
        if data['assignments'].get(tid) not in (None,'',pid):
            raise work.Unavailable()
        info,body,_,_=await sources.source(service.sdk,root,user,tid,part,
                                          str(checkpoint_id) if checkpoint_id else None,guard)
        win=_window(body,offset,limit)
        info['ranges']=[r for r in info['ranges'] if r['end']>offset and r['start']<win['end_offset']]
        await recheck(c)
        return info|win

    @router.put('/filing/{thread_id}')
    async def file_thread(thread_id:UUID,body:Filing,c=ctx):
        user,pid,data=c
        tid=str(thread_id)
        if data['assignments'].get(tid)!=pid:raise work.Unavailable()
        await DirectoryReads(service,user,pid,data['assignments']).thread(tid)
        await io(filings,library,user,pid,(tid,body))
        return dict(state=body.state)

    @router.post('/highlights')
    async def highlight(body:Highlight,c=ctx):
        user,pid,data=c
        tid=str(body.thread_id)
        if data['assignments'].get(tid) not in (None,'',pid):
            raise work.Unavailable()
        info,text,_,_=await sources.source(service.sdk,root,user,tid,'dialogue',str(body.checkpoint_id),guard)
        row=highlight_selection(body,info,text).model_dump(mode='json')
        info,quote,_,_=await resolve(c,row)
        # Marking text must not suppress the original turn in history retrieval.
        row['covered_turns']=[]
        row['highlight_turns']=info.get('covered_turns',[])
        saved=await io(work.edit,library,user,pid,'create',row)
        return _public(saved,info,quote)

    @router.post('/items')
    async def create(body:Selection,c=ctx):
        user,pid,_=c
        row=body.model_dump(mode='json')
        info,text,_,_=await resolve(c,row)
        if not text.strip():
            raise HTTPException(422,'请选择有内容的原文。')
        row['covered_turns']=info.get('covered_turns',[])
        saved=await io(work.edit,library,user,pid,'create',row)
        return _public(saved,info,text)

    @router.get('/items/{ident}')
    async def read(ident:UUID,revision:int|None=Query(None,ge=1),offset:int=Query(0,ge=0),limit:int=Query(8000,ge=1,le=8000),c=ctx):
        row,info,text=await find(c,ident,revision,indexed=True)
        await recheck(c)
        return dict(item=_public(row,info,text),**_window(text,offset,limit))

    @router.put('/items/{ident}')
    async def update(ident:UUID,body:Update,c=ctx):
        original,info,text=await find(c,ident)
        changes=body.model_dump(exclude={'revision'})
        if body.recall and original.get('highlight_turns'):
            changes['covered_turns']=original['highlight_turns']
        row=await io(work.edit,library,c[0],c[1],'update',changes,
                     ident=str(ident),revision=body.revision)
        return _public(row,info,text)

    @router.delete('/items/{ident}')
    async def remove(ident:UUID,revision:int=Query(...,ge=1),c=ctx):
        await find(c,ident)
        await io(work.edit,library,c[0],c[1],'remove',{},ident=str(ident),revision=revision)
        return dict(removed=True)

    @router.put('/goal')
    async def change_goal(body:Goal,c=ctx):
        row=await io(work.edit,library,c[0],c[1],'goal',body.model_dump(exclude={'revision'}),revision=body.revision)
        return dict(revision=row['revision'])
    from . import research_desk
    router.include_router(research_desk.router(library,service,access,root))
    return router


def directory_page(result, view, query, tag, mark, offset, limit, snapshot):
    items = sorted(
        result["items"], key=lambda x: (x["updated_at"], x["id"]), reverse=True
    )
    checks = ("important", "tracking", "adopted", "recall")
    needle = query.strip().casefold()
    token = idx.snapshot([result, view, needle, tag, mark], snapshot)
    out = dict(result, view=view, snapshot=token)
    if view in ("records", "thread"):
        by_thread = {}
        for item in items:
            by_thread.setdefault(item["thread_id"], []).append(
                dict(id=item["id"], title=item["title"])
            )
        rows = []
        recent=sorted(result["records"],key=lambda x:(x["updated_at"],x["thread_id"]),reverse=True)
        for row in sorted(recent,key=lambda x:filing_order(x.get("filing","normal"))):
            fields = [
                row.get(k)
                for k in ("title", "question", "last_question", "last_answer")
            ]
            if needle:
                status = row.get("status")
                fields.extend(
                    [
                        "个人研究" if row["kind"] == "research" else "通用对话",
                        "运行中"
                        if status in ("busy", "running")
                        else "执行失败"
                        if status in ("error", "failed")
                        else "草稿"
                        if row.get("is_draft")
                        or row.get("phase") == "draft"
                        or status == "draft"
                        else "已提交"
                        if row.get("artifact_status") == "submitted"
                        else "已暂停，查看详情"
                        if status == "interrupted"
                        else "人工复核阶段"
                        if row.get("phase")
                        in ("human_review", "ready_for_human_review")
                        else "已有报告"
                        if row.get("has_report")
                        else "已记录",
                    ]
                )
                fields.extend(
                    t.get(k) for t in row["turns"] for k in ("question", "last_answer")
                )
                if not any(needle in str(v or "").casefold() for v in fields):
                    continue
            short = dict(row, saved=by_thread.get(row["thread_id"], []))
            if view == "records":
                short.pop("turns", None)
                for k in ("question", "last_question"):
                    short[k] = (short.get(k) or "")[:320]
            rows.append(short)
        return dict(
            out,
            records=rows[offset : offset + limit],
            items=[],
            topics=[],
            events=[],
            **idx.page(rows, offset, limit),
        )
    rows = [
        x
        for x in items
        if (not mark or x.get(mark))
        and (not tag or tag in x["tags"])
        and (
            not needle
            or any(
                needle in str(v or "").casefold()
                for v in [
                    x.get("title"),
                    x.get("source_title"),
                    x.get("note"),
                    x.get("preview"),
                    *x["tags"],
                ]
            )
        )
    ]
    if view == "nodes":
        offset, limit = 0, len(rows)
    selected = rows[offset : offset + limit]
    ids = {x["id"] for x in selected}
    return dict(
        out,
        items=selected,
        records=[],
        counts=dict(
            total=len(items), **{k: sum(bool(x.get(k)) for x in items) for k in checks}
        ),
        focus=[x for x in items if x.get("important") or x.get("tracking")][:10],
        events=[e for e in result["events"] if e["id"] == "goal" or e["id"] in ids],
        **idx.page(rows, offset, limit),
    )
