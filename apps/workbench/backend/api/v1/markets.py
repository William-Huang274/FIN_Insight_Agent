"""Market board for the authenticated research workbench."""
import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ...authentication import current_owner
from ...application.market_data import BENCHMARKS, BY_SYMBOL, UNIVERSE, MarketFeed


def build_market_router(feed: MarketFeed):
    router = APIRouter(prefix="/markets")

    @router.get("/board")
    async def board(request: Request, response: Response, region: Literal["CN", "HK", "US"] = "US",
                    asset: Literal["stock", "fund", "bond", "index", "watch"] = "stock",
                    symbols: str = Query("", max_length=300)):
        current_owner(request)
        response.headers["Cache-Control"] = "private, no-store"
        if asset == "watch":
            selected = list(dict.fromkeys(filter(None, symbols.split(","))))
            if len(selected) > 20 or any(s not in BY_SYMBOL for s in selected):
                raise HTTPException(422, "自选仅支持目录中的标的，最多 20 个")
        else:
            selected = [i.symbol for i in UNIVERSE if i.region == region and i.asset == asset]
        keys = list(dict.fromkeys(BENCHMARKS + selected))
        rows = await asyncio.gather(*(feed.get(s) for s in keys))
        return {"benchmarks": BENCHMARKS, "selected": selected, "quotes": rows}

    @router.get("/intraday")
    async def intraday(request: Request, response: Response, symbol: str = Query(max_length=20)):
        current_owner(request)
        response.headers["Cache-Control"] = "private, no-store"
        item = BY_SYMBOL.get(symbol)
        if not item or (item.region == "HK" and item.asset == "bond"):
            raise HTTPException(404, "该标的没有分时行情")
        result = await feed.intraday(symbol)
        if result is None:
            raise HTTPException(503, "暂时无法读取分时行情，请查看日线")
        return result

    return router
