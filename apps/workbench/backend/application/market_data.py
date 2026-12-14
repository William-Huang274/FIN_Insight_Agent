"""Read-only public quotes. The fixed universe keeps provider requests bounded."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import math
import re
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from sec_agent.research_foundation.market_names import CN_STOCKS, HK_STOCKS, US_STOCKS


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    region: str
    asset: str
    feed: str
    unit: str
    ticker: str = ""  # Exact ticker in the published company catalog, verified at read time.


def group(region, asset, unit, rows):
    return [Instrument(symbol, name, region, asset, feed, unit, *ticker)
            for symbol, name, feed, *ticker in rows]


UNIVERSE = [
    *group("US", "index", "点", [("SPX", "标普 500", "^GSPC"), ("IXIC", "纳斯达克", "^IXIC"),
                              ("DJI", "道琼斯", "^DJI"), ("RUT", "罗素 2000", "^RUT")]),
    *group("CN", "index", "点", [("000001.SH", "上证指数", "sh000001"), ("399001.SZ", "深证成指", "sz399001"),
                              ("000300.SH", "沪深 300", "sh000300"), ("399006.SZ", "创业板指", "sz399006")]),
    *group("HK", "index", "点", [("HSI", "恒生指数", "hkHSI"), ("HSCEI", "恒生国企", "hkHSCEI"),
                              ("HSTECH", "恒生科技", "hkHSTECH")]),
    *group("US", "stock", "USD", [(s, n, s, s) for s, n in US_STOCKS]),
    *group("CN", "stock", "CNY", [
        (s + (".SH" if m == "sh" else ".SZ"), n, m + s, s + (".SS" if m == "sh" else ".SZ"))
        for m, s, n in CN_STOCKS]),
    *group("HK", "stock", "HKD", [(s + ".HK", n, "hk0" + s, s + ".HK") for s, n in HK_STOCKS]),
    *group("US", "fund", "USD", [(s, n, s) for s, n in [
        ("SPY", "标普 500 ETF"), ("QQQ", "纳斯达克 100 ETF"), ("VTI", "全美股票 ETF"),
        ("SOXX", "半导体 ETF"), ("GLD", "黄金 ETF"), ("TLT", "长期美债 ETF")]]),
    *group("CN", "fund", "CNY", [(s + ".SH", n, "sh" + s) for s, n in [
        ("510300", "沪深 300 ETF"), ("510050", "上证 50 ETF"), ("510500", "中证 500 ETF"),
        ("588000", "科创 50 ETF"), ("518880", "黄金 ETF"), ("511260", "十年国债 ETF")]]),
    *group("HK", "fund", "HKD", [(s + ".HK", n, "hk0" + s) for s, n in [
        ("2800", "盈富基金"), ("2828", "恒生国企 ETF"), ("3033", "南方恒生科技 ETF"),
        ("3067", "安硕恒生科技 ETF"), ("2819", "亚洲债券基金香港创富债券指数基金")]]),
    *group("US", "bond", "%", [("IRX", "美国 13 周国库券", "^IRX"), ("FVX", "美国 5 年期国债", "^FVX"),
                              ("TNX", "美国 10 年期国债", "^TNX"), ("TYX", "美国 30 年期国债", "^TYX")]),
    *group("CN", "bond", "元 / 百元面值", [(s + ".SH", n, "sh" + s) for s, n in [
        ("019742", "24 特国 01"), ("019746", "24 特国 03"), ("019752", "24 特国 05"),
        ("019756", "24 特国 06"), ("019790", "25 国债 17")]]),
    *group("HK", "bond", "%", [(s, "外汇基金债券 · " + maturity, s) for s, maturity in [
        ("02Y2802", "2028-02 到期"), ("02Y2805", "2028-05 到期"), ("02Y2811", "2028-11 到期"),
        ("15Y2902", "2029-02 到期"), ("15Y2908", "2029-08 到期")]]),
    *group("HK", "bond", "%", [(k.upper(), "期限历史 · " + n, k) for k, n in [
        ("efb_30d", "票据 · 1 个月"), ("efb_91d", "票据 · 3 个月"), ("efb_182d", "票据 · 6 个月"),
        ("efb_364d", "票据 · 1 年"), ("efn_2y", "债券 · 2 年")]]),
]
BY_SYMBOL = {i.symbol: i for i in UNIVERSE}
BENCHMARKS = ["000001.SH", "HSI", "SPX", "IXIC"]
HKMA = ("https://api.hkma.gov.hk/public/market-data-and-statistics/"
        "monthly-statistical-bulletin/efbn/efbn-yield-daily")
HKMA_CLOSE = ("https://api.hkma.gov.hk/public/market-data-and-statistics/"
              "daily-monetary-statistics/efbn-closing")
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
EAST = timezone(timedelta(hours=8))
UTC = timezone.utc


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def positive(value):
    n = number(value)
    return n if n is not None and n > 0 else None


def series(points):
    """One observation per provider-local trading date. Never fill a missing price."""
    clean = {date.fromisoformat(day).isoformat(): number(v) for day, v in points if number(v) is not None}
    return [{"time": day, "value": clean[day]} for day in sorted(clean)]


def snapshot(i, at, price, previous, points, source, url, *, high=None, low=None, opening=None):
    if price is None or (i.unit != "%" and price <= 0):
        raise ValueError("missing market observation")
    day = at[:10]
    history = [p for p in points if p["time"] < day] + [{"time": day, "value": price}]
    delta = price - previous if previous is not None else None
    change = None
    if delta is not None:
        if i.unit == "%":
            change = round(delta * 100, 6)
        elif previous > 0:
            change = round(delta / previous * 100, 6)
    return dict(price=price, previous=previous, change=change, at=at,
                changeUnit="bp" if i.unit == "%" else "%", history=history,
                source=source, url=url, high=high, low=low, opening=opening)


def yahoo_symbol(i):
    if i.region == "US":
        return i.feed
    if i.asset == "bond" or i.symbol == "HSTECH":
        return None
    return {"HSI": "^HSI", "HSCEI": "^HSCE"}.get(i.symbol, i.symbol.replace(".SH", ".SS"))


def yahoo_quote(i, result):
    meta = result["meta"]
    if meta["symbol"].upper() != yahoo_symbol(i):
        raise ValueError("symbol mismatch")
    if i.unit in ("CNY", "HKD", "USD") and meta.get("currency") != i.unit:
        raise ValueError("symbol mismatch")
    tz = ZoneInfo(meta["exchangeTimezoneName"])
    at = datetime.fromtimestamp(meta["regularMarketTime"], tz)
    bars = result["indicators"]["quote"][0]
    days = [datetime.fromtimestamp(t, tz).date().isoformat() for t in result["timestamp"]]
    points = series(zip(days, bars["close"], strict=True))
    prior = [p for p in points if p["time"] < at.date().isoformat()]
    # chartPreviousClose refers to the start of the requested range, not yesterday.
    prev = prior[-1]["value"] if prior else None
    opens = dict(zip(days, bars.get("open", [])))
    return snapshot(i, at.isoformat(), number(meta["regularMarketPrice"]), prev, points,
                    "Yahoo Finance", "https://finance.yahoo.com/quote/" + quote(meta["symbol"]) + "/",
                    high=number(meta.get("regularMarketDayHigh")), low=number(meta.get("regularMarketDayLow")),
                    opening=number(opens.get(at.date().isoformat())))


def tencent_quote(i, data):
    q = data["qt"][i.feed]
    stamp = datetime.strptime(q[30], "%Y/%m/%d %H:%M:%S" if "/" in q[30] else "%Y%m%d%H%M%S")
    points = series((row[0], positive(row[2])) for row in data.get("day", []))
    return snapshot(i, stamp.replace(tzinfo=EAST).isoformat(), positive(q[3]), positive(q[4]), points,
                    "腾讯行情", "https://gu.qq.com/" + i.feed,
                    high=positive(q[33]), low=positive(q[34]), opening=positive(q[5]))


def hkma_quote(i, records):
    points = series((r["end_of_day"], r.get(i.feed)) for r in records)
    last = points[-1]
    return snapshot(i, last["time"], last["value"], points[-2]["value"] if len(points) > 1 else None,
                    points, "香港金管局 · 月报所载日值", HKMA)


def hkma_closing_quote(i, records):
    latest = max(r["end_of_date"] for r in records)
    notes = sorted((r for r in records if r["end_of_date"] == latest and number(r.get("yield")) is not None),
                   key=lambda r: r["maturity"])
    selected = next((r for r in notes if r["issue_no"] == i.feed), None)
    if not selected:
        raise ValueError("issue not in latest closing reference")
    value = snapshot(i, latest, number(selected["yield"]), None, [],
                     "香港金管局 · 收市参考", HKMA_CLOSE + "?segment=Notes")
    value.update(maturity=selected["maturity"], coupon=number(selected.get("coupon")),
                 bondPrice=number(selected.get("price")),
                 curve=[dict(symbol=r["issue_no"], maturity=r["maturity"], value=number(r["yield"])) for r in notes])
    return value


class MarketFeed:
    """Per-process, bounded cache. Coalesce concurrent refreshes, including shared HKMA data."""

    def __init__(self, client):
        self.client = client
        self.cache = {}
        self.locks = {}
        self.limit = asyncio.Semaphore(8)

    async def json(self, url, **params):
        async with self.limit:
            result = await self.client.get(url, params=params)
            result.raise_for_status()
            return result.json()

    async def read(self, i):
        alias = yahoo_symbol(i)
        if alias:
            try:
                body = await self.json(YAHOO + quote(alias), range="6mo", interval="1d")
                return yahoo_quote(i, body["chart"]["result"][0])
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
                if i.region == "US":
                    raise
        if i.region == "HK" and i.asset == "bond":
            closing = not i.feed.startswith("ef")
            key = "hkma-close" if closing else "hkma-history"
            async with self.locks.setdefault(key, asyncio.Lock()):
                cached = self.cache.get(key)
                if not cached or time.monotonic() >= cached[0]:
                    body = (await self.json(HKMA_CLOSE, segment="Notes") if closing else
                            await self.json(HKMA, pagesize=150, sortby="end_of_day", sortorder="desc"))
                    self.cache[key] = (time.monotonic() + 60, body["result"]["records"])
                return (hkma_closing_quote if closing else hkma_quote)(i, self.cache[key][1])
        # The public snapshot endpoint also covers exchange bonds without daily bars.
        async with self.limit:
            response = await self.client.get("https://qt.gtimg.cn/q=" + i.feed)
            response.raise_for_status()
            match = re.fullmatch(r'v_' + i.feed + r'="([^"]*)";?', response.content.decode("gb18030").strip())
            if not match:
                raise ValueError("missing quote")
            return tencent_quote(i, {"qt": {i.feed: match[1].split("~")}})

    async def intraday(self, symbol):
        i = BY_SYMBOL[symbol]
        key = "minute:" + symbol
        async with self.locks.setdefault(key, asyncio.Lock()):
            expiry, value = self.cache.get(key, (0, None))
            if time.monotonic() < expiry:
                return value
            try:
                alias = yahoo_symbol(i)
                if alias:
                    body = await self.json(YAHOO + quote(alias), range="1d", interval="5m")
                    result = body["chart"]["result"][0]
                    if result["meta"]["symbol"].upper() != alias:
                        raise ValueError("symbol mismatch")
                    values = zip(result["timestamp"], result["indicators"]["quote"][0]["close"], strict=True)
                    interval = 5
                else:
                    body = await self.json("https://web.ifzq.gtimg.cn/appstock/app/minute/query", code=i.feed)
                    data = body["data"][i.feed]["data"]
                    values = [(int(datetime.strptime(data["date"] + row.split()[0], "%Y%m%d%H%M")
                                   .replace(tzinfo=EAST).timestamp()), row.split()[1]) for row in data["data"]]
                    interval = 1
                points = {int(t): number(v) for t, v in values if number(v) is not None}
                if not points:
                    raise ValueError("empty series")
                value = {"source": "Yahoo Finance" if alias else "腾讯行情", "interval": interval, "history": [{"time": t, "value": points[t]} for t in sorted(points)]}
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError, OverflowError):
                value = None
            self.cache[key] = (time.monotonic() + 45, value)
            return value

    async def get(self, symbol):
        i = BY_SYMBOL[symbol]
        async with self.locks.setdefault(symbol, asyncio.Lock()):
            expiry, value = self.cache.get(symbol, (0, {}))
            if time.monotonic() >= expiry:
                try:
                    result = await self.read(i)
                    value = dict(**result, fetched=datetime.now(UTC).isoformat(), error=False)
                except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError):
                    value = {**value, "error": True}
                self.cache[symbol] = (time.monotonic() + (20 if value["error"] else 55), value)
            return {**asdict(i), **value}
