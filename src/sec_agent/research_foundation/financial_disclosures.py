"""Index mapped SEC fields. Preserve accession, period, original token and immutable bytes."""

from datetime import date
from decimal import Decimal
import hashlib, json, os, re
from uuid import UUID, uuid5
from pathlib import Path
import xml.etree.ElementTree as ET
import httpx
from dotenv import dotenv_values
from financial_facts.sec_snapshot import sec_user_agent_from_environment
from .project_sec_sources import ProjectSecSources
from .project_asset_access import require_active, access_state, ProjectAssetUnavailable
from . import financial_register as fr, project_work as work

TAGS = {
    "NetCashProvidedByUsedInOperatingActivities": "经营活动现金净流量",
    "PaymentsToAcquirePropertyPlantAndEquipment": "现金购建支出",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "营业收入（扣除代收税款）",
    "OperatingIncomeLoss": "营业利润",
}
EXT = "goog:AccruedPurchaseOfPropertyAndEquipmentCurrent"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def folder(lib, s, v):
    return lib.documents.root / "sec-snapshots" / s / str(UUID(v))


def verify(lib, s, x, cache):
    path = folder(lib, s, x["version"]) / x["file"]
    if path not in cache:
        cache[path] = digest(path.read_bytes())
    if cache[path] != x["sha256"]:
        raise ProjectAssetUnavailable("申报原件摘要变化，请核对。")


def accession_url(cik, acc):
    fr.check(
        re.fullmatch("[0-9]{10}", cik)
        and re.fullmatch("[0-9]{10}-[0-9]{2}-[0-9]{6}", acc),
        "申报编号不可核对。",
    )
    return (
        "https://www.sec.gov/Archives/edgar/data/"
        + str(int(cik))
        + "/"
        + acc.replace("-", "")
        + "/"
    )


def mapped(body, raw, source):
    payload = json.loads(raw, parse_float=Decimal)
    fr.check(str(payload["cik"]).zfill(10) == body["cik"], "主体不一致。")
    rows = []
    seen = {}
    for tag, title in TAGS.items():
        units = payload["facts"].get("us-gaap", {}).get(tag, {}).get("units", {})
        for i, x in enumerate(units.get("USD", [])):
            if x.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A") or not x.get(
                "start"
            ):
                continue
            if (
                not date.fromisoformat(x["start"])
                <= date.fromisoformat(x["end"])
                <= date.fromisoformat(x["filed"])
            ):
                continue
            token = str(x["val"])
            if not re.fullmatch(r"-?[0-9]{1,25}", token) or (
                tag.startswith("Payments") and int(token) < 0
            ):
                continue
            k = (x["accn"], tag, x["start"], x["end"])
            seen.setdefault(k, set()).add(token)
            rows.append(
                (
                    k,
                    dict(
                        title=title,
                        tag="us-gaap:" + tag,
                        start=x["start"],
                        end=x["end"],
                        filed=x["filed"],
                        form=x["form"],
                        accn=x["accn"],
                        url=accession_url(body["cik"], x["accn"])
                        + x["accn"]
                        + "-index.htm",
                        raw=token,
                        raw_unit="美元",
                        conversion="A/100000000",
                        value=format(Decimal(token).scaleb(-8), "f"),
                        sha256=source["sha256"],
                        source_url=source["url"],
                        file="raw/" + body["ticker"] + "/sec_companyfacts.json",
                        locator=f"facts.us-gaap.{tag}.units.USD[{i}]",
                    ),
                )
            )
    return [x for k, x in rows if len(seen[k]) == 1]


def filing(body, sub, acc):
    fr.check(
        body["cik"] == "0001652044" and str(sub["cik"]).zfill(10) == body["cik"],
        "当前扩展字段只核对 Alphabet。",
    )
    recent = sub["filings"]["recent"]
    fr.check(acc in recent["accessionNumber"], "请选已归档申报编号。")
    i = recent["accessionNumber"].index(acc)
    form = recent["form"][i]
    name = recent["primaryDocument"][i]
    fr.check(
        form in ("10-K", "10-Q", "10-K/A", "10-Q/A")
        and re.fullmatch(r"[a-zA-Z0-9_.-]+\.htm", name),
        "不支持该申报文件。",
    )
    return (
        accession_url(body["cik"], acc) + name,
        form,
        recent["filingDate"][i],
        recent["reportDate"][i],
    )


def inline(raw, body, acc, url, form, filed, end):
    fr.check(
        b"<!ENTITY" not in raw.upper() and b"<!DOCTYPE" not in raw.upper(),
        "申报含不支持的 XML 声明。",
    )
    root = ET.fromstring(raw)
    ns = "{http://www.xbrl.org/2003/instance}"
    contexts = {}
    units = set()
    values = {}
    for t in root.iter(ns + "unit"):
        if len(t) == 1 and t.findtext(ns + "measure") == "iso4217:USD":
            units.add(t.get("id"))
    for t in root.iter(ns + "context"):
        instant = t.findtext(ns + "period/" + ns + "instant")
        if (
            instant
            and t.findtext(ns + "entity/" + ns + "identifier") == body["cik"]
            and t.find(".//" + ns + "segment") is None
            and t.find(ns + "scenario") is None
        ):
            contexts[t.get("id")] = instant
    for t in root.iter("{http://www.xbrl.org/2013/inlineXBRL}nonFraction"):
        when = contexts.get(t.get("contextRef"))
        if (
            t.get("name") != EXT
            or not when
            or when > end
            or t.get("unitRef") not in units
        ):
            continue
        rawval = "".join(t.itertext()).strip()
        if (
            t.get("scale") != "6"
            or t.get("sign")
            or t.get("format") != "ixt:num-dot-decimal"
            or not re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})*|[0-9]+", rawval)
            or not re.fullmatch("[A-Za-z0-9_-]+", t.get("id", ""))
        ):
            continue
        fr.check(
            when not in values or values[when]["raw"] == rawval,
            "同一时点存在冲突值，须人工核对。",
        )
        values[when] = dict(
            title="计入应付及应计负债的购建款",
            tag=EXT,
            start="",
            end=when,
            filed=filed,
            form=form,
            accn=acc,
            url=url + "#" + t.get("id"),
            source_url=url,
            raw=rawval,
            raw_unit="百万美元",
            conversion="A/100",
            value=format(Decimal(rawval.replace(",", "")).scaleb(-2), "f"),
            sha256=digest(raw),
            file=acc + ".htm",
            locator=t.get("id") + " / " + t.get("contextRef"),
        )
    fr.check(end in values, "本期未找到可唯一核对的扩展字段，请回看原件。")
    return list(values.values())


def fetch(url):
    agent = sec_user_agent_from_environment({**dotenv_values(".env"), **os.environ})
    with httpx.stream(
        "GET", url, headers={"User-Agent": agent}, timeout=30, follow_redirects=False
    ) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            fr.check(len(data) <= 32 * 1024**2, "原件超过 32 MiB。")
        return bytes(data)


def _prior_import(db, scope, version, accession, sha):
    saved = db.execute(
        "SELECT body FROM financial_imports WHERE scope=? AND version=? AND kind=?",
        (scope, version, accession),
    ).fetchone()
    if not saved:
        return None
    receipt = json.loads(saved[0])
    expected = receipt.pop("_original_sha256", None)
    if accession and not expected:
        # Historical inline receipts predate the digest. Only trust a pinned source.
        hashes = db.execute(
            "SELECT DISTINCT json_extract(body,'$.source.sha256') FROM financial_versions "
            "WHERE scope=? AND json_extract(body,'$.source.version')=? "
            "AND json_extract(body,'$.source.file')=?",
            (scope, version, accession + ".htm"),
        ).fetchall()
        fr.check(len(hashes) == 1 and hashes[0][0], "旧导入缺少唯一原件摘要，请核对源文件。")
        expected = hashes[0][0]
    fr.check(expected is None or expected == sha, "已入库原件摘要变化，请保留原版本并重新核对。")
    return receipt


def index(lib, owner, pid, v, acc=""):
    reg = fr.Register(lib, owner, pid)
    s = reg.s
    sec = ProjectSecSources(lib)
    body, _ = sec._saved(owner, pid, v)
    if acc:
        sub = json.loads(sec.raw(owner, pid, v, "sec_submissions")[0])
        meta = filing(body, sub, acc)
        path = folder(lib, s, v) / (acc + ".htm")
        raw = path.read_bytes() if path.exists() else None
        sha = digest(raw) if raw is not None else None
    else:
        # raw() verifies the snapshot digest even on idempotent re-imports.
        raw, source = sec.raw(owner, pid, v, "sec_companyfacts")
        sha = source["sha256"]
    with lib.documents.connect() as db:
        reg.lock(db)
        require_active(access_state(db, s, "sec", v))
        prior = _prior_import(db, s, v, acc, sha)
        if prior is not None:
            return prior
    if acc:
        if raw is None:
            raw = fetch(meta[0])
            sha = digest(raw)
        rows = inline(raw, body, acc, *meta)
        if not path.exists():
            try:
                with path.open("xb") as f:
                    f.write(raw)
            except FileExistsError:
                pass  # Another writer must have published identical bytes.
        fr.check(digest(path.read_bytes()) == sha, "原件版本冲突。")
    else:
        rows = mapped(body, raw, source)
    with lib.documents.connect() as db:
        reg.lock(db)
        require_active(access_state(db, s, "sec", v))
        # A concurrent import may have committed during parsing.
        prior = _prior_import(db, s, v, acc, sha)
        if prior is not None:
            return prior
        current = fr.heads(db, s)
        changed = []
        revisions = 0
        for x in sorted(rows, key=lambda a: (a["filed"], a["accn"])):
            k = str(
                uuid5(
                    UUID(s),
                    fr.encode([body["cik"], x["tag"], x["start"], x["end"], "USD"]),
                )
            )

            old = current.get(k)
            prev = (old or {}).get("source", {})
            if old and (prev["filed"], prev["accn"]) > (x["filed"], x["accn"]):
                continue
            if (
                old
                and prev["accn"] == x["accn"]
                and prev["raw"] == x["raw"]
                and access_state(db, s, "sec", prev["version"]) == "active"
            ):
                continue
            period = (x["start"] + " 至 " if x["start"] else "") + x["end"]
            source = dict(x, version=v, ticker=body["ticker"], cik=body["cik"])
            fr.add(
                db,
                s,
                dict(
                    id=k,
                    revision=(old or {}).get("revision", 0) + 1,
                    kind="sec",
                    title=body["ticker"] + " · " + x["title"],
                    value=x["value"],
                    unit="亿美元",
                    period=period,
                    source=source,
                    issuers=[body["cik"]],
                    flags=["sec"],
                    reason=x["tag"],
                    change="SEC 申报更新",
                    updated_at=work.now(),
                ),
            )
            current[k] = fr.one(db, s, k)
            revisions += 1
            if k not in changed:
                changed.append(k)
        count = len(changed)
        fr.cascade(db, s, changed, "SEC 披露更新")
        result = dict(
            indexed=count,
            revisions=revisions,
            recomputed=len(changed) - count,
            observations=len(rows),
            version=v,
            accession=acc,
        )
        db.execute(
            "INSERT INTO financial_imports VALUES(?,?,?,?)",
            (s, v, acc, fr.encode(dict(result, _original_sha256=sha))),
        )
        return result
