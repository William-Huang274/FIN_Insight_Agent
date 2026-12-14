"""Personal API connections. Secrets stay in the owner-bound key vault."""

import asyncio
import hashlib
from sec_agent.agent_runtime.embedding_health import signature, diagnostics
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sec_agent.agent_runtime.personal_research_keys import ResearchKeys
from sec_agent.agent_runtime.provider_catalog import _balance

from .authentication import service_owner

ROLES = ("chat", "embedding", "rerank")
DS = "https://api.deepseek.com"
ROUTER = "https://openrouter.ai/api/v1"
DEFAULTS = {
    DS: ("DeepSeek", {"chat": "deepseek-v4-flash"}),
    "https://api.openai.com/v1": (
        "OpenAI",
        {"chat": "", "embedding": "text-embedding-3-small"},
    ),
    ROUTER: ("OpenRouter", {"chat": "", "embedding": ""}),
    "https://api.siliconflow.cn/v1": (
        "硅基流动",
        {"chat": "", "embedding": "BAAI/bge-m3", "rerank": "BAAI/bge-reranker-v2-m3"},
    ),
    "https://dashscope.aliyuncs.com/compatible-mode/v1": (
        "百炼",
        {"chat": "", "embedding": "text-embedding-v4"},
    ),
    "https://dashscope.aliyuncs.com/compatible-api/v1": (
        "百炼",
        {"rerank": "qwen3-rerank"},
    ),
    "https://api.jina.ai/v1": (
        "Jina AI",
        {
            "embedding": "jina-embeddings-v3",
            "rerank": "jina-reranker-v2-base-multilingual",
        },
    ),
}


def endpoints():
    # Custom URLs can only be granted by the host. User input is never a destination.
    out = DEFAULTS.copy()
    for raw in os.getenv("FINSIGHT_PROVIDER_ENDPOINTS", "").split(","):
        url = raw.strip().rstrip("/")
        if not url or url in out:
            continue
        if not re.fullmatch(
            r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?(?:/[\w.-]+)*", url
        ):
            continue
        target = urlsplit(url)
        try:
            if target.port == 0:
                continue
        except ValueError:
            continue
        if target.hostname and ".." not in target.path:
            out[url] = (target.hostname, dict.fromkeys(ROLES, ""))
    return out


def vault():
    keys = ResearchKeys.configured()
    if not keys:
        raise HTTPException(503, "请由部署者启用个人密钥存储。")
    return keys


def public(data):
    return JSONResponse(data, headers={"Cache-Control": "private, no-store"})


def validate(payload):
    role, url = payload.get("role"), payload.get("url")
    model = payload.get("model")
    if (
        not isinstance(url, str)
        or url not in endpoints()
        or role not in ROLES
        or role not in endpoints()[url][1]
    ):
        raise HTTPException(422, "请选择已授权的服务地址与用途。")
    if not isinstance(model, str) or not re.fullmatch(
        r"[a-zA-Z0-9._:/@+-]{1,160}", model
    ):
        raise HTTPException(422, "请核对模型标识。")
    name = payload.get("name")
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 48
        or any(ord(c) < 32 for c in name)
    ):
        raise HTTPException(422, "请填写连接名称，最多 48 字。")
    return dict(role=role, url=url, model=model, name=name.strip())


def storage(keys, owner, op, payload):
    who = keys.identity(owner)
    keys.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(keys.database)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS personal_endpoints
            (owner TEXT, id TEXT, rev INTEGER, role TEXT, active INTEGER, info TEXT, encrypted BLOB,
            PRIMARY KEY(owner,id))""")
        if op == "list":
            return [
                dict(json.loads(info), id=i, rev=rev, active=bool(active))
                for i, rev, active, info in db.execute(
                    "SELECT id,rev,active,info FROM personal_endpoints WHERE owner=? ORDER BY role,active DESC,rowid",
                    (who,),
                )
            ]
        db.execute("BEGIN IMMEDIATE")
        key = payload.get("id")
        existing = None
        if key:
            existing = db.execute(
                "SELECT rev,info,encrypted,active FROM personal_endpoints WHERE owner=? AND id=?",
                (who, key),
            ).fetchone()
            if not existing or existing[0] != payload.get("rev"):
                raise HTTPException(409, "连接已变化，请重新载入。")
            saved = json.loads(existing[1])
        elif op != "save":
            raise HTTPException(422, "请先保存连接。")
        else:
            if (
                db.execute(
                    "SELECT count(*) FROM personal_endpoints WHERE owner=?", (who,)
                ).fetchone()[0]
                >= 32
            ):
                raise HTTPException(409, "每个账户最多 32 个连接。")
            key = str(uuid4())
        if op == "delete":
            db.execute(
                "DELETE FROM personal_endpoints WHERE owner=? AND id=?", (who, key)
            )
            return {}
        config = validate(payload) if op == "save" else validate(saved)
        identity = (
            json.dumps([who, key, config["url"], config["role"]]).encode() + b"\0"
        )
        if op == "record":
            measured = payload["measurement"]
            assert saved["role"] == "embedding"
            if saved.get("measurement"):
                saved.setdefault("previous", signature(saved))
            saved["measurement"] = measured
            db.execute(
                "UPDATE personal_endpoints SET info=?,rev=rev+1 WHERE owner=? AND id=?",
                (json.dumps(saved), who, key),
            )
            return existing[0] + 1
        if op == "save":
            secret = payload.get("secret")
            if existing and config["role"] == "embedding":
                if (
                    config["model"] == saved["model"]
                    and config["url"] == saved["url"]
                    and not secret
                ):
                    config.update(
                        {k: saved[k] for k in ("measurement", "previous") if k in saved}
                    )
                else:
                    config["previous"] = (
                        signature(saved)
                        if saved.get("measurement")
                        else saved.get("previous") or signature(saved)
                    )
            if secret:
                if not isinstance(secret, str) or not re.fullmatch(
                    r"[!-~]{1,512}", secret
                ):
                    raise HTTPException(422, "请检查密钥格式。")
                encrypted = keys.cipher.encrypt(identity + secret.encode())
            elif existing and (config["url"], config["role"]) == (
                saved["url"],
                saved["role"],
            ):
                encrypted = existing[2]
            else:
                raise HTTPException(422, "新连接或更换服务地址时必须重新输入密钥。")
            active = (
                existing[3]
                if existing
                else not db.execute(
                    "SELECT 1 FROM personal_endpoints WHERE owner=? AND role=? AND active=1",
                    (who, config["role"]),
                ).fetchone()
            )
            if existing and saved["role"] != config["role"]:
                raise HTTPException(422, "请为不同用途新建连接。")
            rev = existing[0] + 1 if existing else 1
            db.execute(
                "INSERT OR REPLACE INTO personal_endpoints VALUES (?,?,?,?,?,?,?)",
                (
                    who,
                    key,
                    rev,
                    config["role"],
                    int(active),
                    json.dumps(config),
                    encrypted,
                ),
            )
            return dict(id=key, rev=rev)
        if op == "activate":
            if config["role"] == "embedding":
                prior = db.execute(
                    "SELECT info FROM personal_endpoints WHERE owner=? AND role='embedding' AND active=1 AND id<>?",
                    (who, key),
                ).fetchone()
                if prior:
                    saved["previous"] = signature(json.loads(prior[0]))
                    db.execute(
                        "UPDATE personal_endpoints SET info=? WHERE owner=? AND id=?",
                        (json.dumps(saved), who, key),
                    )
            db.execute(
                "UPDATE personal_endpoints SET active=(id=?),rev=rev+1 WHERE owner=? AND role=?",
                (key, who, config["role"]),
            )
            return {}
        try:
            value = keys.cipher.decrypt(existing[2])
            if not value.startswith(identity):
                raise ValueError()
            secret = value[len(identity) :].decode("ascii")
        except Exception:
            raise HTTPException(409, "无法验证密钥绑定，请重新保存。") from None
        return config, secret


def route_proxy():
    return os.environ.get("FINSIGHT_MODEL_HTTPS_PROXY") or os.environ.get(
        "FINSIGHT_REVIEW_HTTPS_PROXY"
    )


def now():
    return datetime.now(timezone.utc).isoformat()


def trial_input(payload, role):
    query = payload.get("query")
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 350:
        raise HTTPException(422, "请输入最多 350 字的试用问题。")
    pair = [] if role == "chat" else payload.get("documents")
    if role != "chat" and (
        not isinstance(pair, list)
        or len(pair) != 2
        or not all(isinstance(doc, str) and 0 < len(doc.strip()) <= 300 for doc in pair)
    ):
        raise HTTPException(422, "请提供两段待比对的文本，各最多 300 字。")
    return query, pair


def scores(data):
    rows = sorted(data["data"], key=lambda row: row["index"])
    if [row["index"] for row in rows] != [0, 1, 2]:
        raise ValueError()
    vectors = [row["embedding"] for row in rows]
    if any(
        not isinstance(v, list)
        or not v
        or len(v) != len(vectors[0])
        or not all(type(x) in (float, int) and math.isfinite(x) for x in v)
        for v in vectors
    ):
        raise ValueError()
    norms = [math.hypot(*v) for v in vectors]
    if not all(v > 0 and math.isfinite(v) for v in norms):
        raise ValueError()
    return [
        round(
            sum(
                (x / norms[0]) * (y / norms[i]) for x, y in zip(vectors[0], vectors[i])
            ),
            6,
        )
        for i in (1, 2)
    ]


def call(config, secret, op, *, proxy=False, transport=None, trial=None):
    base, model, role = (config[k] for k in ("url", "model", "role"))
    path, body = "/models", None
    if op == "balance":
        if base not in (DS, ROUTER):
            return dict(
                status="unsupported",
                note="该接口未接入余额查询，请在发行方后台查账。",
                checked=now(),
            )
        path = "/user/balance" if base == DS else "/credits"
    elif op in ("sample", "trial"):
        question, pair = trial or ("Reply only OK.", ["年度报告", "天气预报"])
        cap = 256 if trial else 32
        if role == "chat":
            path = "/chat/completions"
            body = dict(
                model=model,
                messages=[dict(role="user", content=question)],
                max_tokens=cap,
            )
            if base == "https://api.openai.com/v1":
                path = "/responses"
                body = dict(
                    model=model, input=question, max_output_tokens=cap, store=False
                )
        elif role == "embedding":
            path = "/embeddings"
            body = dict(
                model=model,
                input=[question, *pair] if trial else ["财务报表"],
                encoding_format="float",
            )
        else:
            path = (
                "/reranks"
                if urlsplit(base).hostname == "dashscope.aliyuncs.com"
                else "/rerank"
            )
            body = dict(
                model=model,
                query=question if trial else "财报",
                documents=pair,
                top_n=2,
            )
    result = dict(
        status="failed",
        route="proxy" if proxy else "direct",
        checked=now(),
        operation=op,
    )
    if proxy and not route_proxy():
        return {**result, "note": "服务器未配置模型代理。"}
    started = time.monotonic()
    try:
        with httpx.Client(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            proxy=route_proxy() if proxy else None,
            timeout=httpx.Timeout(15 if body else 7, connect=5),
        ) as http:
            with http.stream(
                "POST" if body else "GET",
                base + path,
                headers={"Authorization": "Bearer " + secret},
                **({"json": body} if body else {}),
            ) as res:
                result.update(
                    http=res.status_code,
                    first_ms=round(1000 * (time.monotonic() - started)),
                )
                if res.status_code != 200:
                    note = {
                        401: "密钥无效或已过期",
                        403: "当前密钥没有访问权限，请核对服务区域和授权",
                        404: "接口路径或模型不存在",
                        429: "服务商限流或余额不足",
                    }.get(
                        res.status_code,
                        "接口返回重定向，已拒绝转发密钥"
                        if res.is_redirect
                        else "接口未正常响应",
                    )
                    return {**result, "note": note}
                raw = bytearray()
                for chunk in res.iter_bytes():
                    if (
                        len(chunk) + len(raw) > 2_000_000
                        or time.monotonic() - started > 25
                    ):
                        raise ValueError()
                    raw.extend(chunk)
        result["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        data = json.loads(raw)
        if op == "balance":
            if base == DS:
                usable, amounts = _balance(data)
                result.update(balances=amounts, usable=usable)
            else:
                credit, used = (
                    Decimal(str(data["data"][k]))
                    for k in ("total_credits", "total_usage")
                )
                if not all(
                    v.is_finite()
                    and abs(v) < 10**18
                    and abs(v.as_tuple().exponent) < 24
                    for v in (credit, used)
                ):
                    raise ValueError()
                result.update(
                    balances=[dict(currency="USD", total=format(credit - used, "f"))]
                )
            note = "已同步发行方账户余额"
        elif op in ("sample", "trial"):
            if role == "embedding":
                v = data["data"][0]["embedding"]
                if (
                    not isinstance(v, list)
                    or not v
                    or not all(type(x) in (float, int) and math.isfinite(x) for x in v)
                ):
                    raise ValueError()
                if trial:
                    result["scores"] = scores(data)
                norm = math.hypot(*v)
                if not norm or not math.isfinite(norm):
                    raise ValueError()
                result["dimensions"] = len(v)
                if op == "sample":
                    profile = dict(
                        dimensions=len(v),
                        checked=result["checked"],
                        route=result["route"],
                        fingerprint=hashlib.sha256(
                            json.dumps([round(n / norm, 6) for n in v]).encode()
                        ).hexdigest(),
                    )
                    for key, target in [
                        ("model", "reported_model"),
                        ("model_version", "version"),
                    ]:
                        label = data.get(key)
                        if (
                            isinstance(label, str)
                            and re.fullmatch(r"[a-zA-Z0-9._:/@+-]{1,160}", label)
                            and secret not in label
                        ):
                            profile[target] = label
                    result["measurement"] = profile
                note = f"向量接口已返回 {len(v)} 维向量"
            elif role == "rerank":
                values = data["results"]
                if (
                    len(values) != 2
                    or sorted(x["index"] for x in values) != [0, 1]
                    or not all(math.isfinite(x["relevance_score"]) for x in values)
                ):
                    raise ValueError()
                result["scores"] = [
                    round(x["relevance_score"], 6)
                    for x in sorted(values, key=lambda v: v["index"])
                ]
                note = "重排接口已返回两项分数"
            else:
                if base == "https://api.openai.com/v1":
                    answer = "".join(
                        p["text"]
                        for m in data["output"]
                        if m.get("type") == "message"
                        for p in m["content"]
                        if p.get("type") == "output_text"
                    )
                else:
                    answer = data["choices"][0]["message"].get("content")
                if not isinstance(answer, str) or not answer.strip():
                    return {
                        **result,
                        "note": "已连接，但未返回公开回答。请核对协议或输出上限，可能已计费。",
                    }
                if trial:
                    result["answer"] = answer[:1500].replace(secret, "[密钥已隐藏]")
                note = "已收到模型响应"
            usage = data.get("usage")
            if isinstance(usage, dict) and type(usage.get("total_tokens")) is int:
                result.update(tokens=usage["total_tokens"])
        else:
            if not isinstance(data.get("data"), list):
                raise ValueError()
            catalog = sorted(
                {
                    v["id"]
                    for v in data["data"]
                    if isinstance(v, dict)
                    and isinstance(v.get("id"), str)
                    and re.fullmatch(r"[a-zA-Z0-9._:/@+-]{1,160}", v["id"])
                }
            )
            result.update(models=catalog[:1000], listed=model in catalog)
            entry = next(
                (
                    m
                    for m in data["data"]
                    if isinstance(m, dict) and m.get("id") == model
                ),
                {},
            )
            for key in (
                "dimensions",
                "embedding_dimension",
                "context_length",
                "max_input_tokens",
                "max_output_tokens",
            ):
                if type(entry.get(key)) is int and 0 < entry[key] <= 100000000:
                    result.setdefault("parameters", {})[key] = entry[key]
            note = (
                "已连接目录，已找到所选模型"
                if model in catalog
                else "已连接目录，未列出所选模型"
            )
        return {**result, "status": "ok", "note": note}
    except (httpx.TransportError, httpx.InvalidURL):
        return {
            **result,
            "elapsed_ms": round(1000 * (time.monotonic() - started)),
            "note": "代理连接失败，请核对代理和服务地址。"
            if proxy
            else "直连失败。请检查网络、证书和地址。若服务需要代理，请配置服务端代理后再测试。",
            "network": True,
        }
    except (
        ValueError,
        ArithmeticError,
        IndexError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        return {**result, "note": "响应与所选协议不一致，未读取有效结果。"}


def install(router, browser_write):
    @router.get("/connections")
    async def connections():
        keys = ResearchKeys.configured()
        owner = service_owner()
        configs = (
            await asyncio.to_thread(storage, keys, owner, "list", {}) if keys else []
        )
        vectors = [r for r in configs if r["role"] == "embedding"]
        for r, report in zip(vectors, diagnostics(vectors)):
            r["health"] = report
        for r in configs:
            r["balance_supported"] = r["url"] in (DS, ROUTER)
            r.pop("previous", None)
            if r.get("measurement"):
                r["measurement"].pop("fingerprint", None)
        return public(
            dict(
                enabled=bool(keys),
                proxy=bool(route_proxy()),
                items=configs,
                personal_key=bool(
                    keys and await asyncio.to_thread(keys.contains, owner)
                ),
                endpoints=[
                    dict(url=k, label=n, models=m) for k, (n, m) in endpoints().items()
                ],
            )
        )

    @router.post("/connections/{operation}")
    async def change(operation: str, request: Request):
        browser_write(request)
        if operation not in {
            "save",
            "delete",
            "activate",
            "probe",
            "balance",
            "sample",
            "trial",
            "personal",
        }:
            raise HTTPException(404, "未知操作。")
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 4096:
                raise HTTPException(422, "连接信息过长。")
            raw.extend(part)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or (
                payload.get("id") is not None
                and (
                    str(UUID(str(payload["id"]))) != payload["id"]
                    or type(payload.get("rev")) is not int
                )
            ):
                raise ValueError()
        except (ValueError, RecursionError):
            raise HTTPException(422, "请核对连接信息。") from None
        owner = service_owner()
        keys = vault()
        if (
            operation in ("delete", "sample", "trial", "personal")
            and payload.get("confirm") is not True
        ):
            raise HTTPException(409, "请先确认该操作。")
        result = await asyncio.to_thread(storage, keys, owner, operation, payload)
        if operation in ("save", "delete", "activate"):
            return public(result)
        config, secret = result
        if operation == "personal":
            if (
                config["url"] != DS
                or config["role"] != "chat"
                or config["model"]
                not in ("deepseek-v4-flash", "deepseek-v4-pro", "deepseek-flash")
            ):
                raise HTTPException(422, "个人研究仅支持已适配的 DeepSeek 官方模型。")
            await asyncio.to_thread(keys.save, owner, secret)
            return public({"saved": True})
        trial = trial_input(payload, config["role"]) if operation == "trial" else None
        receipt = await asyncio.to_thread(
            call,
            config,
            secret,
            operation,
            trial=trial,
            proxy=payload.get("proxy") is True,
        )
        if measurement := receipt.pop("measurement", None):
            try:
                receipt["rev"] = await asyncio.to_thread(
                    storage,
                    keys,
                    owner,
                    "record",
                    dict(id=payload["id"], rev=payload["rev"], measurement=measurement),
                )
            except (HTTPException, sqlite3.Error):
                receipt["note"] += (
                    "。配置已变更或保存失败，检测结果未写入，请重新载入后核对。"
                )
        return public(receipt)
