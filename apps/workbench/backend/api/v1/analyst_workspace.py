"""Analysis documents, work and review under the personal project boundary."""
from uuid import UUID
import zlib

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from sec_agent.research_foundation import analyst_workspace as aw, project_work
from sec_agent.research_foundation.project_asset_access import ProjectAssetUnavailable


def build_router(library, owner):
    store = aw.AnalystWorkspace(library)
    router = APIRouter(prefix="/{project_id}/workspace")

    def access(project_id: UUID, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return owner(request, request.method != "GET"), str(project_id)

    def call(fn, *args):
        try:
            return fn(*args)
        except (KeyError, project_work.Unavailable):
            raise HTTPException(404, "记录或关联资料不在本项目中。") from None
        except (project_work.Conflict, ProjectAssetUnavailable) as exc:
            raise HTTPException(409, str(exc)) from None
        except aw.Invalid as exc:
            raise HTTPException(422, str(exc)) from None
        except (zlib.error, ValueError, OSError):
            raise HTTPException(422, "未能核实内容、版本或存储空间，原记录已保留。") from None

    ctx = Depends(access)

    @router.get("")
    def index(c=ctx):
        return call(store.index, *c)

    @router.get("/materials")
    def materials(c=ctx):
        return call(aw.materials, library, *c)

    @router.put("")
    def save(body: aw.Edit, c=ctx):
        return call(store.save, *c, body)

    @router.get("/{item_id}")
    def open_item(item_id: UUID, revision: int | None = Query(None, ge=1, lt=2**63), c=ctx):
        return call(store.read, *c, str(item_id), revision)

    @router.get("/{item_id}/versions")
    def versions(item_id: UUID, before: int | None = Query(None, ge=1, lt=2**63), c=ctx):
        return call(store.versions, *c, str(item_id), before)

    @router.post("/{item_id}/publication")
    def publish(item_id: UUID, body: aw.Publication, c=ctx):
        return call(aw.publish, library, *c, str(item_id), body)

    return router
