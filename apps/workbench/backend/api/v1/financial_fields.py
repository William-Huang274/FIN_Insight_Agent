"""Authorized project financial fields and revision history."""

import json, sqlite3, threading
from datetime import date
from hashlib import sha256
from ...application import disclosure_catalog as catalog
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sec_agent.research_foundation import (
    financial_register as fr,
    financial_disclosures as disclosures,
    research_desk as d,
)
from sec_agent.research_foundation.project_sec_sources import ProjectSecSources


class ArchiveDescription(d.Strict):
    purpose: str = Field(min_length=1,max_length=1200)
    tags: list[str] = Field(default_factory=list,max_length=16)

class ArchiveUpload(ArchiveDescription):
    thread: UUID
    title: str = Field(min_length=1,max_length=160)
    content: str = Field(max_length=8388608)

class Permission(d.Strict):
    allowed: bool = Field(strict=True)


class Pin(d.Strict):
    id: UUID
    revision: d.Rev


class Note(d.Strict):
    id: UUID | None = None
    revision: int = Field(default=0, ge=0)
    text: d.Text
    refs: list[Pin] = Field(min_length=1, max_length=16)


class Decision(d.Strict):
    revision: d.Rev
    action: Literal["allow", "deny", "review"]


class Import(d.Strict):
    version: UUID
    accession: str = Field(default="", pattern=r"^([0-9]{10}-[0-9]{2}-[0-9]{6})?$")


class Browse(d.Strict):
    filters: dict[str, list[str]] = Field(default_factory=dict, max_length=16)
    term: str = Field(default="", max_length=160)
    omit: list[str] = Field(default_factory=list, max_length=10000)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=40, ge=1, le=100)


# Only the derived calendar is cached. Both raw files and their authorization
# are checked before reusing it. No raw project text is kept here.
_calendars = {}
_calendar_lock = threading.Lock()


class CalendarFiles:
    """Only the current authorized registry snapshot may supply a calendar."""

    def __init__(self, book, versions):
        self.book = book
        self.versions = {x["version"]: x for x in versions}

    def file(self, owner, pid, version, kind):
        record = self.versions[version]
        if self.book.owner != owner or self.book.pid != str(pid):
            raise ValueError("wrong project")
        source = next((x for x in record["sources"] if x["kind"] == kind), None)
        if not source:
            raise KeyError(kind)
        root = disclosures.folder(self.book.lib, self.book.s, version)
        path = (root / "raw" / record["ticker"] / (kind + ".json")).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("invalid filing")
        return path, source

    def calendar(self, owner, pid, version):
        keys = []
        for kind in ("sec_submissions", "sec_companyfacts"):
            path, source = self.file(owner, pid, version, kind)
            # A hit in checked is a digest computed during this very catalog read.
            actual = (
                self.book.checked.get(path) or sha256(path.read_bytes()).hexdigest()
            )
            if actual != source["sha256"]:
                raise ValueError("changed filing")
            keys.append(bytes.fromhex(actual))
        with _calendar_lock:
            return _calendars.get(tuple(keys))

    def raw(self, owner, pid, version, kind):
        path, source = self.file(owner, pid, version, kind)
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError("changed filing")
        return raw, source


def fiscal(rows, store, owner, pid):
    # SEC fy/fp describe the filing. Assign the observation only when its
    # end matches a reporting period with an unambiguous issuer designation.
    calendars = {}
    for row in rows:
        if row["kind"] != "sec":
            continue
        x = row["source"]
        version = x["version"]
        if version not in calendars:
            ends = {}
            try:
                cached = (
                    store.calendar(owner, pid, version)
                    if isinstance(store, CalendarFiles)
                    else None
                )
                if cached is None:
                    a = store.raw(owner, pid, version, "sec_submissions")[0]
                    b = store.raw(owner, pid, version, "sec_companyfacts")[0]
                    token = (sha256(a).digest(), sha256(b).digest())
                    sub = json.loads(a)
                    facts = json.loads(b)
                    recent = sub["filings"]["recent"]
                    dates = dict(zip(recent["accessionNumber"], recent["reportDate"]))
                    for item in facts["facts"].get("us-gaap", {}).values():
                        for observations in item["units"].values():
                            for v in observations:
                                end = dates.get(v.get("accn"))
                                if (
                                    end
                                    and end == v.get("end")
                                    and v.get("fy")
                                    and v.get("fp")
                                    and v.get("form", "").rstrip("/A")
                                    in ("10-K", "10-Q")
                                ):
                                    ends.setdefault(end, set()).add(
                                        (str(v["fy"]), v["fp"])
                                    )
                    with _calendar_lock:
                        if len(_calendars) >= 64:
                            _calendars.pop(next(iter(_calendars)))
                        _calendars[token] = ends
                else:
                    ends = cached
            except (KeyError, ValueError, OSError, TypeError):
                ends = {}
            calendars[version] = ends
        matches = calendars[version].get(x["end"], set())
        if len(matches) != 1:
            continue
        x["fy"], fp = next(iter(matches))
        if not x.get("start"):
            x["fp"] = "instant"
            continue
        days = (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days + 1
        x["fp"] = (
            "H1"
            if fp == "Q2" and 160 <= days <= 200
            else (
                "M9"
                if fp == "Q3" and 250 <= days <= 295
                else (
                    "FY"
                    if fp == "FY" and 345 <= days <= 380
                    else ("Q4" if fp == "FY" else fp) if 75 <= days <= 105 else "other"
                )
            )
        )


def router(library, access, public_path=None):
    r = APIRouter(prefix="/fields")
    ctx = Depends(access)

    def reg(c):
        return fr.Register(library, c[0], c[1])

    phase = ["正在准备公共库"]

    def public(progress=None):
        if not public_path:
            raise HTTPException(503, "此部署尚未接入公共财务库。")
        try:
            return catalog.index_path(
                public_path,
                library.documents.root.parent / "disclosure-catalog",
                progress,
            )
        except (OSError, ValueError, sqlite3.Error, KeyError):
            raise HTTPException(503, "公开库或索引尚未就绪，请稍后重试。") from None

    # Cold signature checks can take minutes on a network volume. They never
    # block private fields, and no public result is served before validation.
    ready = threading.Event()

    def warm():
        try:
            path = public(lambda value: phase.__setitem__(0, value))
            phase[0] = "正在建立可选筛选条件"
            catalog.facets(path)
        except HTTPException:
            pass
        finally:
            ready.set()

    if public_path:
        threading.Thread(target=warm, daemon=True, name="disclosure-index").start()
    else:
        ready.set()

    def checked(path, result):
        if path != public():
            raise HTTPException(409, "公共库已更新，请重新查询。")
        return result

    @r.get("/library/options")
    def options(c=ctx):
        if not ready.is_set():
            return dict(pending=True, phase=phase[0])
        path = public()
        return checked(path, catalog.facets(path))

    from sec_agent.research_foundation.research_archive import Archive
    from fastapi import Response, Query

    def archive(c):
        return Archive(library,c[0],c[1])

    @r.get("/archive")
    def records(group:Literal["","documents","numbers"]="",q:str=Query("",max_length=160),
                thread:str="",run:str="",grade:str="",offset:int=Query(0,ge=0),c=ctx):
        return archive(c).page(group,q,thread,run,offset,grade=grade)

    @r.get("/archive-activity")
    def archive_activity(c=ctx):
        store=archive(c)
        items=[]
        with store.lib.documents.connect() as db:
            db.execute("BEGIN")
            context=store.context(db)
            rows=db.execute("SELECT k,purpose,at FROM archive_descriptions WHERE s=? ORDER BY rowid DESC LIMIT 50",(store.s,)).fetchall()
            from sec_agent.research_foundation import project_work
            for key,purpose,at in rows:
                try:
                    item=store.inspect(db,key,context)
                except (project_work.Unavailable, project_work.Conflict):
                    continue
                items.append(dict(key=key,title=item["title"],at=at,purpose=purpose))
        return {"items":items}

    @r.post("/archive/upload")
    def upload(body:ArchiveUpload,c=ctx):
        import base64, binascii
        try:
            raw=base64.b64decode(body.content,validate=True)
        except (ValueError,binascii.Error):
            raise HTTPException(422,"文件编码无效")
        if not raw.startswith(b"%PDF-") or not body.purpose.strip():
            raise HTTPException(422,"请选择 PDF 并填写研究用途")
        return archive(c).upload_pdf(str(body.thread),body.title,raw,body.purpose,body.tags)

    @r.post("/archive/{key}/description")
    def description(key:str,body:ArchiveDescription,c=ctx):
        return archive(c).describe(key,body.purpose,body.tags)

    @r.get("/archive/{key}")
    def record(key:str,c=ctx):
        return archive(c).detail(key)

    @r.get("/archive/{key}/file")
    def original(key:str,c=ctx):
        meta,raw=archive(c).binary(key)
        ext={"application/zip":"zip","application/pdf":"pdf","text/html":"html","application/xhtml+xml":"html","application/json":"json",
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":"xlsx"}.get(meta["mime"],"bin")
        return Response(raw,media_type="application/octet-stream",headers={
            "Content-Disposition":f'attachment; filename="source-{meta["hash"][:12]}.{ext}"',
            "Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff",
            "Content-Security-Policy":"default-src 'none'; sandbox"})

    @r.post("/archive/{key}/permission")
    def permission(key:str,body:Permission,c=ctx):
        return archive(c).grant(key,body.allowed)

    @r.post("/library/search")
    def browse(body: Browse, c=ctx):
        if (
            set(body.filters)
            - set(catalog.FACETS)
            - {"from_date", "to_date", "published_from", "published_to"}
            or any(
                not v or len(v) > 256 or any(len(x) > 512 for x in v)
                for v in body.filters.values()
            )
            or any(len(x) != 64 for x in body.omit)
        ):
            raise HTTPException(422, "请核对筛选条件。")
        path = public()
        return checked(path, catalog.search(path, **body.model_dump()))

    @r.get("/library/entry/{key}")
    def entry(key: str, c=ctx, edition: str = ""):
        path = public()
        result = checked(path, catalog.detail(path, key, edition))
        if not result:
            raise HTTPException(404, "找不到这项公开记录。")
        return result

    @r.get("")
    def fields(
        c=ctx, as_of: d.date | None = None, enrich: bool = False, known: str = ""
    ):
        with library.documents.connect() as db:
            book = fr.Register(library, c[0], c[1], as_of, connection=db)
            result = book.catalog(connection=db)
            versions = []
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='project_sec_versions'"
            ).fetchone():
                for (body,) in db.execute(
                    "SELECT body FROM project_sec_versions WHERE scope=? ORDER BY rowid DESC",
                    (book.s,),
                ):
                    v = json.loads(body)
                    if (
                        v["status"] == "complete"
                        and fr.access_state(db, book.s, "sec", v["version"]) == "active"
                    ):
                        versions.append(dict(v, access_status="active"))
            imports = [
                dict(version=v, accession=k)
                for v, k in db.execute(
                    "SELECT version,kind FROM financial_imports WHERE scope=?",
                    (book.s,),
                )
            ]
        result["sources"] = [
            {k: x.get(k) for k in ("version", "ticker", "captured_at", "cik")}
            | {
                "indexed": any(
                    i["version"] == x["version"] and not i["accession"] for i in imports
                )
            }
            for x in versions
            if x["status"] == "complete" and x["access_status"] == "active"
        ]
        if enrich and as_of is None:
            fiscal(result["rows"], CalendarFiles(book, versions), *c[:2])
            if not ready.is_set():
                result["public_pending"] = True
            else:
                try:
                    path = public()
                except HTTPException:
                    result["public_unavailable"] = True
                else:
                    catalog.enrich(path, result["rows"])
                    checked(path, result)
                    result["release"] = path.name
            stamp = sha256(catalog.js(result).encode()).hexdigest()
            if known == stamp:
                return dict(unchanged=True, stamp=stamp)
            result["stamp"] = stamp
        return result

    @r.get("/{ident}")
    def history(ident: UUID, c=ctx, as_of: d.date | None = None):
        return fr.Register(library, c[0], c[1], as_of).catalog(str(ident))

    @r.post("/notes")
    def note(body: Note, c=ctx):
        return reg(c).note(body)

    @r.post("/preview")
    def preview(body: fr.Edit, c=ctx):
        return reg(c).edit(body, True)

    @r.post("/save")
    def save(body: fr.Edit, c=ctx):
        return reg(c).edit(body)

    @r.post("/import")
    def ingest(body: Import, c=ctx):
        try:
            return disclosures.index(
                library, c[0], c[1], str(body.version), body.accession
            )
        except (ValueError, OSError, disclosures.ET.ParseError) as exc:
            raise HTTPException(409, "无法核对这份申报或字段，原有记录保留。") from exc

    @r.post("/{ident}/decision")
    def decision(ident: UUID, body: Decision, c=ctx):
        return reg(c).action(str(ident), body.revision, body.action)

    return r
