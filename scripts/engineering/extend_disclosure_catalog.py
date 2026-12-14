"""Extend a freshly built disclosure index with the other public numeric collections.

Run offline on a new staging copy, before publishing the index and its digest.
Preserve position lines and anonymous counterparties independently.
"""

import argparse, collections, json, sqlite3, zlib
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
from apps.workbench.backend.application import disclosure_catalog as c


def align_market_facets(out):
    """Group exact US chart symbols for browsing only. Keep evidence and links intact."""
    labels = collections.defaultdict(set)
    for issuer, sector in out.execute(
        "select distinct issuer,sector from cards where kind='sec' and instr(issuer,' · ')>0"
    ):
        labels[issuer.split(" · ", 1)[0]].add((issuer, sector))
    changes = []
    for key, symbol, body in out.execute(
        "select c.k,c.issuer,o.body from cards c join observations o on c.k=o.k where c.kind='review' and c.topic in ('开盘价','收盘价','最高价','最低价','成交量') and (select count(*) from observations where k=c.k)=1"
    ):
        if (
            len(labels[symbol]) != 1
            or not symbol.isascii()
            or not symbol.isalpha()
            or not symbol.isupper()
        ):
            continue
        row = json.loads(zlib.decompress(body))
        if (
            row.get("issuer") != symbol
            or row.get("document") != f"market_{symbol}.json"
            or row.get("url", "").partition("?")[0]
            != f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        ):
            continue
        ((name, sector),) = labels[symbol]
        changes.append((name, sector, (name + " " + (sector or "")).lower(), key))
    out.executemany(
        "update cards set issuer=?,sector=?,words=words||' '||? where k=?", changes
    )
    return len(changes)


def extend(source, target):
    release = c.open_library(source).manifest["sha256"]
    report = collections.Counter()
    with (
        closing(c.readonly(source)) as db,
        closing(sqlite3.connect(target)) as out,
        out,
    ):
        out.execute("pragma cache_size=-196608")
        if out.execute("select * from meta").fetchone() != (release, c.VERSION):
            raise ValueError("different release")
        if (
            out.execute("select count(*) from dates").fetchone()
            != out.execute("select max(rowid) from observations").fetchone()
        ):
            raise ValueError("unaligned occurrences")
        sources = {
            s["id"]: s for s in db.execute("select * from sources") if c.usable(s)
        }
        entities = dict(db.execute("select id,name from entities"))
        companies = {
            r["entity_id"]: (
                " · ".join(
                    dict.fromkeys(
                        x
                        for x in (
                            r["ticker"],
                            json.loads(r["payload"]).get("name") or r["entity_id"],
                        )
                        if x
                    )
                ),
                r["sector"] or "",
            )
            for r in db.execute("select * from company_cards")
        }

        def add(
            r,
            kind,
            e,
            title,
            topic,
            value,
            unit,
            end,
            day,
            scope,
            identity,
            form="",
            fy="",
            note="",
        ):
            if value is None or value == "":
                report[kind + "_missing"] += 1
                return
            sid = r["source_id"]
            s = sources.get(sid)
            if not s:
                report[kind + "_ineligible"] += 1
                return
            issuer, sector = companies.get(e, (entities.get(e, e) or "未标明主体", ""))
            day = (
                day
                or json.loads(s["metadata"] or "{}").get("known_at")
                or s["published_at"]
                or ""
            )[:10]
            account = {
                "holding": "机构持仓",
                "market": "证券行情",
                "fx": "汇率",
                "counterparty": "交易对手披露",
                "macro": "宏观指标",
                "review": "待核观察",
            }[kind]
            end = end or ""
            fy = str(fy or "")
            k = c.key(kind, e, topic, unit, end, identity)
            row = dict(
                key=k,
                kind=kind,
                issuer=issuer,
                title=title,
                topic=topic,
                sector=sector,
                fy=fy,
                fp="",
                start="",
                end=end,
                day=day,
                form=form,
                account=account,
                value=str(value),
                unit=unit or "",
            )
            item = dict(
                row,
                document=s["title"],
                url=c.public_url(s["url"]),
                scope=scope,
                qualifier=note,
            )
            origin = c.key(sid, identity, topic, end)
            n = out.execute(
                "insert into observations values(?,?,?,?,?)",
                (k, day, c.norm(value), origin, zlib.compress(c.js(item).encode(), 2)),
            ).lastrowid
            out.execute(
                "insert into dates(rowid,k,day,form) values(?,?,?,?)", (n, k, day, form)
            )
            words = " ".join([issuer, title, topic, scope, account, sector]).lower()
            out.execute(
                "insert into cards values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    k,
                    kind,
                    issuer,
                    sector,
                    fy,
                    "",
                    end,
                    form,
                    account,
                    topic,
                    "",
                    words,
                    c.js(row),
                ),
            )
            report[kind] += 1

        for r in db.execute("select * from market_prices"):
            for field, label in [
                ("open", "开盘价"),
                ("high", "最高价"),
                ("low", "最低价"),
                ("close", "收盘价"),
                ("adjusted_close", "复权收盘价"),
                ("volume", "成交量"),
            ]:
                add(
                    r,
                    "market",
                    r["entity_id"],
                    r["ticker"] + " · " + label,
                    label,
                    r[field],
                    "股" if field == "volume" else r["currency"],
                    r["trade_date"],
                    None,
                    "第三方行情快照，按交易日查找。",
                    [r["ticker"], r["source_id"]],
                )
        for r in db.execute("select * from valuation_fx"):
            pair = r["base_currency"] + "/" + r["quote_currency"]
            add(
                r,
                "fx",
                pair,
                pair + " 汇率",
                "汇率",
                r["rate"],
                r["quote_currency"],
                r["trade_date"],
                r["available_at"],
                "每 1 "
                + r["base_currency"]
                + " 对应的 "
                + r["quote_currency"]
                + " 金额。第三方快照。",
                r["source_id"],
            )
        for r in db.execute("select * from institution_positions"):
            p = json.loads(r["payload"])
            amount = "股数" if r["shares_type"] == "SH" else "本金数量"
            scope = " · ".join(
                x
                for x in [
                    r["security_class"],
                    r["put_call"],
                    amount + " " + str(r["shares"]),
                    p.get("investmentDiscretion"),
                    (
                        ("其他管理人 " + str(p["otherManager"]))
                        if p.get("otherManager")
                        else ""
                    ),
                ]
                if x
            )
            add(
                r,
                "holding",
                r["manager_id"],
                r["issuer_name"] + " · 持仓市值",
                "持仓市值",
                r["value"],
                r["value_unit"],
                r["period_end"],
                r["filed_at"],
                scope,
                r["id"],
                "13F",
                note="按申报明细列示，同证券可有多项管理安排。",
            )
        for r in db.execute("select * from counterparty_facts"):
            p = json.loads(r["payload"])
            for i, m in enumerate(p.get("measures") or []):
                topic = m.get("metric") or "披露指标"
                scope = " · ".join(
                    str(x)
                    for x in [
                        p.get("role"),
                        p.get("segment"),
                        m.get("denominator"),
                        p.get("scope_note"),
                    ]
                    if x
                )
                add(
                    r,
                    "counterparty",
                    r["entity_id"],
                    (p.get("counterparty_name") or "未具名") + " · " + topic,
                    topic,
                    m.get("value"),
                    m.get("unit"),
                    m.get("measurement_as_of")
                    or p.get("period_end")
                    or p.get("observation_date"),
                    None,
                    scope,
                    [r["id"], i],
                    fy=p.get("fiscal_year"),
                    note=("估计值。" if p.get("estimated") else "")
                    + "请核对原文，比较符号 "
                    + str(m.get("operator") or "未注明"),
                )
        for r in db.execute("select * from observations"):
            p = json.loads(r["payload"])
            kind = r["kind"]
            e = r["entity"]
            end = r["period"]
            if kind == "macro_current_vintage":
                add(
                    r,
                    "macro",
                    e,
                    p["label"],
                    p["label"],
                    p["value"],
                    r["unit"],
                    end,
                    p.get("known_at"),
                    "当前修订快照，历史时点可能不同。",
                    r["id"],
                )
                continue

            def review(label, value, unit, scope=""):
                add(
                    r,
                    "review",
                    e,
                    label,
                    label,
                    value,
                    unit,
                    end,
                    None,
                    scope,
                    r["id"],
                    note="旧库观察，可能与正式披露重叠。需核对原件、单位和可用日期，不能作为独立佐证。",
                )

            if kind == "trade":
                review(
                    "月度贸易金额",
                    p.get("ALL_VAL_MO"),
                    "原报单位",
                    p.get("E_COMMODITY_SDESC", ""),
                )
                review(
                    "月度贸易数量",
                    p.get("QTY_1_MO"),
                    p.get("UNIT_QY1"),
                    p.get("E_COMMODITY_SDESC", ""),
                )
            elif kind == "market_price":
                for f, label in [
                    ("close", "收盘价"),
                    ("open", "开盘价"),
                    ("high", "最高价"),
                    ("low", "最低价"),
                    ("volume", "成交量"),
                ]:
                    review(label, p.get(f), "股" if f == "volume" else r["unit"])
            elif kind == "security_position":
                review(
                    p.get("security", "证券") + " · 持仓市值",
                    p.get("value_usd"),
                    "USD",
                    "持有数量 " + str(p.get("shares")),
                )
            elif kind == "financial_operand":
                review(p.get("metric", "财务摘录"), p.get("value"), r["unit"])
        report["aligned_market_facets"] = align_market_facets(out)
        out.execute("analyze")
        if out.execute("pragma quick_check").fetchone() != ("ok",):
            raise ValueError("invalid index")
    with target.open("rb") as f:
        digest = file_digest(f, "sha256").hexdigest()
    target.with_suffix(".sha256").write_text(digest, encoding="ascii")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    print(extend(**vars(parser.parse_args())))
