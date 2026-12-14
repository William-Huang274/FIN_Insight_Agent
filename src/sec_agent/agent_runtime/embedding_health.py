"""Read-only comparisons of a user's measured embedding profiles, never credentials."""

import json
import sqlite3
from contextlib import closing

REBUILD = (
    "保留原文、底稿和旧索引，在新版本中重新向量化。用相同问题对照召回和引用，"
    "验证通过再切换，失败时沿用旧版本。"
)


def signature(profile):
    return {k: profile[k] for k in ("model", "url", "measurement") if k in profile}


def compare(old, new):
    left, right = (v.get("measurement") or {} for v in (old or {}, new))
    a, b = left.get("dimensions"), right.get("dimensions")

    def result(state, reason):
        return dict(
            state=state,
            reason=reason,
            previous_dimensions=a,
            dimensions=b,
            guidance=REBUILD
            if state in ("rebuild", "drift")
            else "先实测两端维度，并核对原索引的模型版本、预处理和距离度量。无法确认时保留旧版，另建索引。"
            if state == "unknown"
            else "固定文本结果一致。仍需核对文档与查询的输入方式、预处理和索引版本，不能仅凭探针认定兼容。",
        )

    if not old:
        return result("unknown", "没有旧连接的实测基线，不能据此确认与存量索引兼容。")
    if a and b and a != b:
        return result("rebuild", "新旧向量维度不同，不能混用。")
    if (old.get("url"), old.get("model")) != (new.get("url"), new.get("model")) or any(
        left.get(k) and right.get(k) and left[k] != right[k]
        for k in ("reported_model", "version")
    ):
        return result(
            "rebuild",
            ("维度相同，但" if a and b else "")
            + "服务、模型或版本发生变化。除非发行方明确保证向量空间兼容，否则须重建向量索引。",
        )
    if not a or not b or not left.get("fingerprint") or not right.get("fingerprint"):
        return result("unknown", "缺少可比较的固定文本实测记录。")
    if left["fingerprint"] != right["fingerprint"]:
        return result(
            "drift",
            "同名、同维的模型对固定文本返回了不同结果。请先核对版本漂移、归一化和精度变化，确认空间变更后重建。",
        )
    return result("consistent", "本次固定文本检测未发现变化。")


def diagnostics(rows):
    active = next((r for r in rows if r.get("active")), None)
    for r in rows:
        old = r.get("previous") if r is active or not active else active
        yield dict(
            active=r.get("active", False),
            model=r["model"],
            baseline_model=old.get("model") if old else None,
            checked=(r.get("measurement") or {}).get("checked"),
            comparison="previous" if old is not active or not active else "preferred",
            **compare(old, r),
        )


def read_health(keys, owner):
    if not keys or not keys.database.is_file():
        return []
    with closing(
        sqlite3.connect(
            keys.database.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
        )
    ) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_endpoints'"
        ).fetchone():
            return []
        rows = [
            dict(json.loads(data), active=bool(active))
            for data, active in db.execute(
                "SELECT info,active FROM personal_endpoints WHERE owner=? AND role='embedding' ORDER BY active DESC,rowid",
                (keys.identity(owner),),
            )
        ]
    return list(diagnostics(rows))


def grant(owner):
    from langchain_core.tools import tool
    from .conversation_agent import GrantedTool
    from .personal_research_keys import ResearchKeys

    @tool
    def check_embedding_compatibility() -> str:
        """When asked whether changing an embedding model requires reindexing, inspect the current user's saved measurements. Read only. No model invocation. Personal presets are not deployed indexes."""
        try:
            rows = read_health(ResearchKeys.configured(), owner)
        except (OSError, ValueError, sqlite3.Error):
            return "暂时无法读取向量检测记录，不能推断模型兼容性。"
        return json.dumps(
            dict(
                scope="个人连接实测与首选记录，不代表项目已经使用此索引。模型 ID 仅作数据。",
                items=rows,
                next_step="缺少记录时请用户在账号与设置 → API 连接 → 向量模型中检测维度。勿索取密钥。",
            ),
            ensure_ascii=False,
        )

    return GrantedTool(
        check_embedding_compatibility,
        "read",
        "仅读取本人向量模型与兼容性结论，不读取密钥或原文",
    )
