"""Provider contracts only. Fixtures do not validate any financial conclusion."""
import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from apps.workbench.backend.application.market_data import (
    BY_SYMBOL, UNIVERSE, MarketFeed, hkma_closing_quote, hkma_quote,
    tencent_quote, yahoo_quote,
)


def test_universe_has_distinct_ids_and_all_region_asset_combinations():
    assert len(BY_SYMBOL) == len(UNIVERSE)
    assert {(i.region, i.asset) for i in UNIVERSE} == {
        (region, asset) for region in ("CN", "HK", "US")
        for asset in ("stock", "bond", "fund", "index")
    }


def test_daily_previous_close_ignores_range_baseline_and_missing_bars():
    stamps = [int(datetime(2026, 1, day, 20, tzinfo=timezone.utc).timestamp()) for day in (5, 6, 7)]
    data = {
        "meta": {"symbol": "MSFT", "exchangeTimezoneName": "America/New_York", "currency": "USD",
                 "regularMarketTime": stamps[-1], "regularMarketPrice": 105, "chartPreviousClose": 12},
        "timestamp": stamps,
        "indicators": {"quote": [{"close": [100, None, 104], "open": [99, None, 102]}]},
    }
    row = yahoo_quote(BY_SYMBOL["MSFT"], data)
    assert (row["previous"], row["change"], row["opening"]) == (100, 5, 102)
    assert row["history"] == [{"time": "2026-01-05", "value": 100}, {"time": "2026-01-07", "value": 105}]
    assert row["at"].endswith("-05:00")
    data["meta"]["currency"] = "HKD"
    with pytest.raises(ValueError):
        yahoo_quote(BY_SYMBOL["MSFT"], data)


def test_yield_is_in_basis_points_but_exchange_bond_is_a_price():
    row = hkma_quote(BY_SYMBOL["EFB_30D"], [
        {"end_of_day": "2026-01-07", "efb_30d": 2.37},
        {"end_of_day": "2026-01-06", "efb_30d": None},
        {"end_of_day": "2026-01-05", "efb_30d": 2.4},
    ])
    assert (row["change"], row["changeUnit"], row["at"]) == (-3, "bp", "2026-01-07")
    fields = [""] * 35
    fields[3:6] = ["101", "100", "0"]
    fields[30] = "20260107150000"
    quote = tencent_quote(BY_SYMBOL["019742.SH"], {"qt": {"sh019742": fields}})
    assert (quote["change"], quote["changeUnit"], quote["opening"]) == (1, "%", None)
    assert quote["at"].endswith("+08:00")


def test_closing_cross_section_never_invents_historical_change_or_mixes_days():
    data = [{"issue_no": "02Y2802", "end_of_date": "2026-01-07", "maturity": "2028-02-23", "yield": 3.4},
            {"issue_no": "15Y2908", "end_of_date": "2026-01-06", "maturity": "2029-08-27", "yield": 3.5}]
    row = hkma_closing_quote(BY_SYMBOL["02Y2802"], data)
    assert row["change"] is None and len(row["curve"]) == 1
    with pytest.raises(ValueError):
        hkma_closing_quote(BY_SYMBOL["15Y2908"], data)


def test_refresh_coalesces_requests_and_retains_last_observation_on_failure():
    class Feed(MarketFeed):
        calls = 0

        async def read(self, i):
            self.calls += 1
            await asyncio.sleep(0)
            if self.calls > 1:
                raise httpx.ReadTimeout("offline")
            return {"price": 100, "at": "2026-01-07"}

    async def run():
        async with httpx.AsyncClient() as client:
            feed = Feed(client)
            a, b = await asyncio.gather(feed.get("MSFT"), feed.get("MSFT"))
            assert a == b and not a["error"] and feed.calls == 1
            feed.cache["MSFT"] = (0, feed.cache["MSFT"][1])
            stale = await feed.get("MSFT")
            assert stale == {**a, "error": True}
            unavailable = await feed.get("NVDA")
            assert unavailable["error"] and "price" not in unavailable
    asyncio.run(run())
