"""Small public-only adapter for sponsored chats. The regulator supplies the values."""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from typing import Literal
from langchain_core.tools import ToolException, tool
from pydantic import Field
from sec_agent.research_foundation import research_desk as desk
from sec_agent.research_foundation.research_capture import concepts
from .conversation_agent import GrantedTool


class Question(desk.Strict):
    cik: str = Field(pattern=r"^[0-9]{1,10}$")
    tag: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]{0,199}$")
    taxonomy: Literal["us-gaap", "ifrs-full", "dei"] = "us-gaap"
    start: date | None = None
    end: date | None = None
    as_of: date | None = None
    unit: str = Field("", max_length=64)
    offset: int = Field(0, ge=0)


def read(q, ceiling, contact):
    from connectors.sec_edgar_connector import SecEdgarConnector

    cutoff = min(x for x in (datetime.now(timezone.utc).date(), ceiling, q.as_of) if x)
    cik = q.cik.zfill(10)
    url = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/{q.taxonomy}/{q.tag}.json"
    client = SecEdgarConnector(user_agent=contact)
    try:
        raw = client.read_public_resource(url, timeout=18, max_bytes=12000000)
    finally:
        client.session.close()
    doc = json.loads(raw, parse_float=Decimal)
    rows = [
        dict(row, unit=unit, data_url=url)
        for unit, group in doc["units"].items()
        for row in group
        if (not q.unit or unit == q.unit)
        and row.get("filed")
        and row["filed"] <= cutoff.isoformat()
        and row.get("end")
        and (not q.end or str(q.end) == row["end"])
        and (not q.start or str(q.start) == row.get("start"))
    ]
    rows.sort(key=lambda x: (x["end"], x["filed"], x.get("start", "")), reverse=True)
    part = rows[q.offset : q.offset + 16]
    body = dict(
        source="sec_companyfacts",
        status="ok",
        research_as_of=str(cutoff),
        items=part,
        receipts=[
            dict(source_url=url, http_status=200, sha256=sha256(raw).hexdigest())
        ],
    )
    inputs = concepts(body, {url: [("application/json", raw)]})
    return dict(
        verified_sec_inputs=inputs,
        source_url=url,
        as_of=str(cutoff),
        skipped=len(part) - len(inputs),
        next_offset=q.offset + 16 if q.offset + 16 < len(rows) else None,
        notice="SEC 结构化披露。核对起止日、单位和申报日期。不同申报保留各自口径。空结果不代表没有披露。",
    )


def grant(contact, ceiling):
    @tool(response_format="content_and_artifact")
    async def read_sec_facts(request: Question):
        """Read official SEC company concept values directly by issuer CIK and exact XBRL tag. Prefer this for reported US financial figures. Set end and optionally start, unit, as_of. Each verified_sec_inputs key is an observed calculator/chart source_id. Compare like periods and vintages. Check original filings for custom tags, dimensions, missing rows or conflicting values."""
        try:
            body = await asyncio.to_thread(read, request, ceiling, contact)
        except Exception as exc:
            raise ToolException(
                "SEC 结构化读取未成功，核对 CIK、标签或改查申报原件。不能据此判断未披露。"
            ) from exc
        return json.dumps(body, ensure_ascii=False), body

    read_sec_facts.handle_tool_error = True
    return GrantedTool(read_sec_facts, "read", "查阅并保存 SEC 公开结构化披露")
