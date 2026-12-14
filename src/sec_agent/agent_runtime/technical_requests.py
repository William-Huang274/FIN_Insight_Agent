"""Keep issuer/model, sales market, search language and within-document scope distinct."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ConfigDict

from .technical_sources import registry, resolve, unavailable


def market_for(record):
    explicit = (record.get("market") or "").strip().upper()
    if explicit:
        return explicit
    url = urlsplit(record.get("url", ""))
    host = url.hostname or ""
    if host in {"item.jd.com", "www.jd.com", "mall.jd.com"} or host.endswith((".jd.com", ".cn")):
        return "CN"
    # Only audited publisher locale conventions count. Never infer from language.
    if host in {"www.samsung.com", "www.nvidia.com"}:
        part = url.path.strip("/").split("/")[0].lower()
        if part in {"de", "us", "cn", "jp", "uk", "kr", "hk", "ca", "au", "fr"}:
            return {"uk": "GB"}.get(part, part.upper())
        if re.fullmatch("[a-z]{2}-[a-z]{2}", part):
            return part[-2:].upper()
    return ""


def visible_receipt(result):
    """The caller still receives the complete original artifact, including all digests."""
    if not result.get("items"):
        return json.dumps(result, ensure_ascii=False)
    item = result["items"][0]
    loc = item["source_locator"]
    payload = {key: item[key] for key in (
        "result_state", "document_id", "identity", "source_url", "passage", "snapshot_only",
        "access_scope", "source_read_method", "related_records", "numeric_fact_authority",
        "publication_date_status", "market", "variant_verified", "truncated",
    ) if key in item}
    payload.update({key: loc[key] for key in (
        "character_start", "character_end", "evidence_pdf_page", "pdf_page_count", "captured_at"
    ) if key in loc})
    payload["source_locator"] = {key: payload.pop(key) for key in (
        "character_start", "character_end", "evidence_pdf_page", "pdf_page_count", "captured_at"
    ) if key in payload}
    payload = {"operation": result["operation"], "items": [payload], "requested_data_route": "technical_sources"}
    payload.update({key: result[key] for key in (
        "next_offset", "evidence_progress", "evidence_need", "technical_status", "notice", "linked_headings",
        "window_length", "window_scope", "stop_reading_forward"
    ) if key in result})
    if item.get("access_scope") == "listing":
        payload["listing_only"] = True
        payload["notice"] = ("Only the publisher list was read. Attribute each product label and link "
                             "to that list. Do not claim detail-page access, availability or a sale.")
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


async def technical_lookup(library, query, limit, *, market="", variant="", language=None, discover=None, catalog=None):
    key = query.strip()[5:].strip()
    market = (market or "").strip().upper()
    variant = (variant or "").strip()
    if not key or "://" in key or len(key) > 600 or len(variant) > 80:
        return unavailable("invalid_technical_identifier", [])
    if market and not re.fullmatch("[A-Z]{2}", market):
        return unavailable("invalid_market_code", [])
    # Never remove a supplied market in order to make a lookup succeed.
    if market:
        hits = [r for r in registry() if market_for(r) == market]
        if hits and not resolve(key):
            result = await library.search(query, limit, records=hits)
        else:
            result = unavailable("market_not_verified", [])
    else:
        result = await library.search(query, limit)
    if result and result.get("items") and market:
        if not any(r['url'] == result['items'][0]['source_url'] for r in hits):
            return unavailable("market_not_verified", [])
    if (not result.get("items") and discover and not resolve(key)
            and result.get("technical_status") in {"no_eligible_record", "market_not_verified"}
            and datetime.now(timezone.utc).date() <= library.scope.research_as_of.date()):
        # A host-supplied reader must return an actual origin capture, never a search snippet.
        capture = await discover(key, market, variant, language)
        if capture is not None:
            row, pages = capture
            observed = datetime.fromisoformat(row["captured"])
            if (not observed.tzinfo or observed > datetime.now(timezone.utc)
                    or observed.date() > library.scope.research_as_of.date()
                    or not row["url"].startswith("https://")
                    or not re.fullmatch("[a-f0-9]{64}", row["sha256"])
                    or (market and market_for(row) != market)):
                return unavailable("origin_not_verified", [])
            result = library.bind(row, pages, "publisher_live", limit, [])
    if (catalog is not None and not result.get("items") and not resolve(key)
            and result.get("technical_status") in {"no_eligible_record", "market_not_verified"}):
        # Preserve the host-provided as-of policy. Historical selections never become live evidence.
        import asyncio
        from datetime import time
        as_of = library.scope.research_as_of
        end = datetime.combine(as_of.date(), time.max, tzinfo=timezone.utc)
        selection = await asyncio.to_thread(catalog.selection, key, market, variant,
                                            min(end, datetime.now(timezone.utc)))
        if selection:
            selection["notice"] = ("Catalog locators only. Confirm the product, variant, market and "
                                   "effective date in the original before using any field.")
            return selection
    if result.get("items"):
        item = result["items"][0]
        if variant:
            focused = library.read(item["document_id"], 0, limit, None, variant)
            if focused.get("items"):
                result = focused
                item = result["items"][0]
            # A mention alone does not certify a model-to-variant link.
            item["variant_verified"] = False
            result["notice"] += " Check that variant and identifier occur in the same row."
        if market:
            item["market"] = market
    return result



def link_open_standard(library, result):
    """Attach only unambiguous algorithm headings from this session's matching final PDF."""
    if not result.get("items"):
        return
    item = result["items"][0]
    doc = item["document_id"]
    if doc not in library.opened:
        return
    sheet, cells, method = library.opened[doc]
    if method != "publisher_live" or sheet["format"] != "xlsx" or not cells:
        return
    match = re.search(r"https://doi\.org/10\.6028/NIST\.FIPS\.(\d{1,4})(?=[\s\"'])", cells[0][:1200])
    if not match:
        return
    identity = f"FIPS {match[1]}"
    if sheet["url"] != resolve(identity + " errata").url:
        return
    result["notice"] += " Cite complete cells only. Use only verified headings for algorithm names."
    refs = set(re.findall(r"\bAlgorithm\s+(\d{1,4})\b", item["passage"]))
    if not refs or len(refs) > 3:
        return
    target = resolve(identity).url
    matches = {ref: [] for ref in refs}
    for key, (row, pages, how) in library.opened.items():
        if how != "publisher_live" or row["format"] != "pdf" or row["url"] != target:
            continue
        for page, body in enumerate(pages, 1):
            for line in re.finditer(r"(?m)^Algorithm[ \t]+(\d{1,4})[ \t]+[A-Za-z.-][A-Za-z. -]{0,60}\([^\n]{1,100}\)[ \t]*$", body):
                if line[1] in refs:
                    matches[line[1]].append((key, page, line.start(), line[0].rstrip()))
    for rows in matches.values():
        if len(rows) != 1:
            continue
        key, page, offset, heading = rows[0]
        result.setdefault("linked_headings", []).append({
            "document_id": key, "source_url": target, "evidence_pdf_page": page,
            "character_start": offset, "character_end": offset + len(heading),
            "passage": heading, "original_sha256": library.opened[key][0]["sha256"],
        })


TECHNICAL_DESCRIPTION = "查公开技术原件。首次 identity 只填已知厂商和系列名或公开编号，另填 market、variant、search_language。不要将猜测的型号或网站写进查询。若返回 document_id，用它和 within 或 offset 定位原件，别再查同一份。只引用核对的原文和返回网址，区分渠道、变体与时点。没有核实就写缺项。"


class TechnicalSelection(BaseModel):
    model_config=ConfigDict(extra="forbid")
    identity:str=Field(default='',description="首次查询用厂商品牌与简短型号，指定平台时以平台名开头。标准仅用标准编号，查询勘误加 errata，不附加解释。")
    market:str=Field(default='',description="可选，地区版的两字母销售市场代码。")
    variant:str=Field(default='',description="可选，容量或版本。不要和产品名或市场合并。")
    search_language:str=Field(default='',description="可选语言偏好。")
    document_id:str=Field(default='',description="续读仅用本会话返回的文档号。")
    within:str=Field(default='',description="在文档内查原文短语、节号或表格单元格。")
    offset:int=Field(default=0,ge=0)
