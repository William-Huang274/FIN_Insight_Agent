"""Project filing labels. Membership never grants document or recall access."""

import json
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from . import project_work as work


class FilingEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0, strict=True)
    action: Literal["create", "rename", "remove", "file"]
    folder: str = Field(default="", max_length=60)
    name: str = Field(default="", max_length=60)
    keys: list[str] = Field(default_factory=list, max_length=500)
    role: Literal["working", "primary", "alternative", "scenario", "history", "test"] | None = None

    @field_validator("keys")
    @classmethod
    def identifiers(cls, value):
        import re
        if any(not re.fullmatch(r"(?:document|[0-9a-f-]{36})/[a-zA-Z0-9_.:-]{1,180}", k) for k in value):
            raise ValueError("文件标识不正确")
        return list(dict.fromkeys(value))


def current(db, owner, pid):
    if work.exists(db, "research_filing"):
        row = db.execute("SELECT body FROM research_filing WHERE owner=? AND project=? "
                         "ORDER BY revision DESC LIMIT 1", (owner, pid)).fetchone()
        if row:
            return json.loads(row[0])
    return {"revision": 0, "folders": [], "files": {}}


def filing(library, owner, project, change=None):
    pid = str(project)
    with library.documents.connect() as db:
        db.execute("BEGIN IMMEDIATE" if change else "BEGIN")
        _, assigned = work.project(db, owner, pid, write=bool(change))
        state = current(db, owner, pid)
        if not change:
            return state
        if state["revision"] != change.revision:
            raise work.Conflict("目录已在另一窗口变更，请刷新后重试。")
        folders, files = state["folders"], state["files"]
        action, folder, name = change.action, change.folder, change.name
        if action in ("create", "rename"):
            if not name or name == "*" or name in folders or len(folders) >= 500 and action == "create":
                raise ValueError("请使用未占用的文件夹名称。")
        if action == "create":
            folders.append(name)
        elif action == "file":
            if not change.keys or folder and folder not in folders:
                raise ValueError("请选择文件和已有目录。")
            for key in change.keys:
                parent, _ = key.split("/")
                if parent != "document" and assigned.get(parent) != pid:
                    raise work.Unavailable()
                old = files.get(key, {})
                files[key] = {"folder": folder if "folder" in change.model_fields_set else old.get("folder", ""), "role": change.role or old.get("role", "working")}
        else:
            if folder not in folders:
                raise ValueError("文件夹不存在。")
            target = name if action == "rename" else ""
            folders.remove(folder)
            if target:
                folders.append(target)
            for entry in files.values():
                if entry["folder"] == folder:
                    entry["folder"] = target
        state.update(revision=change.revision + 1, updated_at=work.now())
        db.execute("CREATE TABLE IF NOT EXISTS research_filing(owner TEXT, project TEXT, "
                   "revision INTEGER, body TEXT, PRIMARY KEY(owner,project,revision))")
        db.execute("INSERT INTO research_filing VALUES (?,?,?,?)",
                   (owner, pid, state["revision"], json.dumps(state, ensure_ascii=False)))
        return state
