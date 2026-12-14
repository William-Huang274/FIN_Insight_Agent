import json, sqlite3, zlib
from types import SimpleNamespace
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from apps.workbench.backend.application import disclosure_catalog as cat
from apps.workbench.backend.api.v1.financial_fields import fiscal, router


def test_exact_chart_symbol_groups_only_the_filter_and_preserves_evidence():
    from scripts.engineering.extend_disclosure_catalog import align_market_facets

    db = sqlite3.connect(":memory:")
    db.executescript("""
    create table cards(k,issuer,sector,kind,topic,words);
    create table observations(k,body);
    insert into cards values ('1','ABC · Alpha','tech','sec','',''),('2','DEF · Delta','','sec','',''),('3','DEF · Other','','sec','','');
    """)
    for key, symbol, source in [
        ("a", "ABC", "ABC"),
        ("b", "ABC", "ABCD"),
        ("c", "DEF", "DEF"),
    ]:
        db.execute(
            "insert into cards values (?,?, '', 'review','开盘价','original')",
            (key, symbol),
        )
        body = dict(
            issuer=symbol,
            document=f"market_{symbol}.json",
            url=f"https://query1.finance.yahoo.com/v8/finance/chart/{source}?period1=0",
        )
        db.execute(
            "insert into observations values (?,?)",
            (key, zlib.compress(json.dumps(body).encode())),
        )
    old = db.execute("select * from observations").fetchall()
    assert align_market_facets(db) == 1
    assert align_market_facets(db) == 0
    assert db.execute(
        "select issuer,sector,words from cards where k='a'"
    ).fetchone() == ("ABC · Alpha", "tech", "original abc · alpha tech")
    assert db.execute(
        "select issuer from cards where k in ('b','c') order by k"
    ).fetchall() == [("ABC",), ("DEF",)]
    assert old == db.execute("select * from observations").fetchall()
    db.close()


def test_issuer_year_and_comparative():
    class Store:
        def raw(self, *args):
            obs = [
                dict(end="2023-09-30", accn=a, fy=fy, fp="Q1", form="10-Q")
                for a, fy in [("one", 2024), ("two", 2025)]
            ]
            data = {
                "filings": {
                    "recent": {
                        "accessionNumber": ["one", "two"],
                        "reportDate": ["2023-09-30", "2024-09-30"],
                    }
                },
                "facts": {"us-gaap": {"Revenue": {"units": {"USD": obs}}}},
            }
            return json.dumps(data).encode(), None

    rows = [
        dict(kind="sec", source=dict(version="x", start="2023-07-01", end=x))
        for x in ["2023-09-30", "2023-12-31"]
    ]
    fiscal(rows, Store(), "o", "p")
    assert rows[0]["source"]["fy"] == "2024" and rows[0]["source"]["fp"] == "Q1"
    assert "fy" not in rows[1]["source"]


def test_disclosure_occurrences(tmp_path):
    p = tmp_path / "index"
    k = "a" * 64
    with sqlite3.connect(p) as db:
        db.executescript(
            """create table cards(k,kind,issuer,sector,fy,fp,ending,form,account,topic,lookup,words,summary);
  create table observations(k,observed,value,origin,body);create table dates(k,day);
  create virtual table terms using fts5(body);"""
        )
        db.execute(
            "insert into cards values(?,'sec','Corp','','2024','Q1','2023-09-30','10-K','','','','profit',?)",
            (k, json.dumps(dict(key=k))),
        )
        for day, form, v in [
            ("2023-10-01", "10-Q", "1"),
            ("2024-02-01", "10-Q", "2"),
            ("2024-08-01", "10-K", "2.00"),
        ]:
            db.execute("insert into dates values(?,?)", (k, day))
            db.execute(
                "insert into observations values(?,?,?,?,?)",
                (
                    k,
                    day,
                    cat.norm(v),
                    day,
                    zlib.compress(
                        json.dumps(dict(day=day, form=form, value=v)).encode()
                    ),
                ),
            )
        cat.complete_index(db)

    def find(**filters):
        return cat.search(p, filters, "profit", [], 0, 40)

    assert find(form=["10-K"], published_to=["2024-03-01"])["total"] == 0
    result = find(fy=["2023", "2024"], form=["10-Q"])["rows"][0]
    h = cat.detail(p, k, result["edition"])
    assert (
        len(h["versions"]) == 2 and h["versions"][h["selected"]]["day"] == "2024-02-01"
    )
    assert h["versions"][0]["other"][0]["form"] == "10-K"
    assert cat.detail(p, k, "incorrect") is None
    assert cat.search(p, {}, "", [k], 0, 40)["total"] == 0
    assert cat.search(p, {}, "profit", [k], 0, 1)["total"] == 0
    assert cat.search(p, {}, "profit", [], 1, 1) == {"total": 1, "rows": []}
    assert cat.search(p, {}, "profit", [], 0, 1)["rows"][0]["key"] == k


def test_text_pages_keep_order_and_reject_stale_file_identity(tmp_path):
    p = tmp_path / "public.sqlite"
    with sqlite3.connect(p) as db:
        db.execute("create table cards(k text, ending text, summary text)")
        db.executemany(
            "insert into cards values(?,?,?)",
            [(str(n), str(n % 3), json.dumps({"key": str(n)})) for n in range(21)],
        )
        expected = [r[0] for r in db.execute("select k from cards order by ending desc,k")]

        def page(offset):
            return cat.matching_page(db, cat.identity(p), "", [], offset, 13)

        db.commit()
        assert [r["key"] for r in page(0)[1] + page(13)[1]] == expected
        db.execute("delete from cards")
        db.commit()
        assert page(0) == (0, [])
        for n in range(20):
            cat.matching_page(db, cat.identity(p), " where k=?", [str(n)], 0, 1)
        assert len(cat._matches) <= 16


def test_private_routes_reauthorize():
    def deny():
        raise HTTPException(403)

    app = FastAPI()
    app.include_router(router(None, deny))
    with TestClient(app) as c:
        assert c.get("/fields/library/options").status_code == 403
        assert c.post("/fields/library/search", json={}).status_code == 403
        assert c.get("/fields/library/entry/x").status_code == 403


def test_index_requires_same_public_release_and_digest(tmp_path, monkeypatch):
    source = tmp_path / "public.sqlite"
    source.write_bytes(b"test")
    manifest = tmp_path / "public.sqlite.manifest.json"
    manifest.write_text("approved")

    def verified(path):
        if manifest.read_text() != "approved":
            raise ValueError("withdrawn")
        return SimpleNamespace(manifest={"sha256": "a" * 64})

    monkeypatch.setattr(cat, "open_library", verified)
    monkeypatch.setattr(cat, "_local", None)
    monkeypatch.setattr(cat, "_tmp", None)
    index = tmp_path / ("a" * 64 + "-" + cat.VERSION + ".sqlite")
    with sqlite3.connect(index) as db:
        db.execute("create table meta(release,version)")
        db.execute("insert into meta values(?,?)", ("a" * 64, cat.VERSION))
    tag = index.with_suffix(".sha256")
    tag.write_text(cat.sha256(index.read_bytes()).hexdigest())
    assert cat.index_path(source, tmp_path).is_file()
    # Simulate another worker using the same private cache. It must validate
    # the copy, repair corrupt bytes and reject a replaced source or index.
    local = cat.index_path(source, tmp_path)
    monkeypatch.setattr(cat, "_local", None)
    local.write_bytes(b"broken")
    assert cat.index_path(source, tmp_path).read_bytes() == index.read_bytes()
    good = index.read_bytes()
    index.write_bytes(b"broken")
    with pytest.raises(ValueError):
        cat.index_path(source, tmp_path)
    index.write_bytes(good)
    manifest.write_text("withdrawn")
    with pytest.raises(ValueError):
        cat.index_path(source, tmp_path)
    manifest.write_text("approved")
    tag.write_text("0" * 64)
    with pytest.raises(ValueError):
        cat.index_path(source, tmp_path)


def test_same_amount_does_not_merge_across_unit_or_duration():
    assert cat.match("001", "tag", "", "2023-09-30", "USD") == cat.match(
        "1", "tag", None, "2023-09-30", "USD"
    )
    assert (
        len(
            {
                cat.match("1", "tag", start, "2023-09-30", unit)
                for start in ("", "2023-07-01")
                for unit in ("USD", "EUR")
            }
        )
        == 4
    )
    assert cat.norm("405.76000000") == cat.norm("405.76")
    assert cat.norm("405.76000000000001") != cat.norm("405.76")


def test_extended_index_preserves_distinct_positions_and_zero(tmp_path, monkeypatch):
    import runpy
    from pathlib import Path

    extend = runpy.run_path(
        str(
            Path(__file__).resolve().parents[1]
            / "scripts/engineering/extend_disclosure_catalog.py"
        )
    )["extend"]
    monkeypatch.setattr(
        cat, "open_library", lambda _: SimpleNamespace(manifest={"sha256": "release"})
    )
    src = tmp_path / "release"
    target = tmp_path / "catalog.sqlite"
    with sqlite3.connect(src) as db:
        db.executescript("""
        create table sources(id,title,url,metadata,published_at,access_state,vintage);
        insert into sources values('a','Report','https://example.org','{}','2024-04-12','readable','dated_original');
        create table entities(id,name);
        create table company_cards(entity_id,ticker,payload,sector);
        create table market_prices(id);
        create table valuation_fx(id);
        create table counterparty_facts(id);
        create table observations(id);
        create table institution_positions(id,source_id,manager_id,issuer_name,value,value_unit,shares,shares_type,security_class,put_call,period_end,filed_at,payload);
        insert into institution_positions values('one','a','manager','Issuer',0,'USD','5','SH','common','','2024-03-31','2024-04-12','{}');
        insert into institution_positions select 'two',source_id,manager_id,issuer_name,1,value_unit,shares,shares_type,security_class,'PUT',period_end,filed_at,payload from institution_positions;
        """)
    with sqlite3.connect(target) as db:
        db.executescript("""
        create table meta(release,version);
        create table dates(k,day,form);
        create table observations(k,observed,value,origin,body);
        create table cards(k primary key,kind,issuer,sector,fy,fp,ending,form,account,topic,lookup,words,summary);
        insert into dates values('existing','2024-01-01','');
        insert into observations values('existing','2024-01-01','1','seed',null);
        """)
        db.execute("insert into meta values(?,?)", ("release", cat.VERSION))
    assert extend(src, target)["holding"] == 2
    page = cat.search(target, {}, "", [], 0, 40)
    assert {r["value"] for r in page["rows"]} == {"0", "1"}
    assert (
        target.with_suffix(".sha256").read_text()
        == cat.sha256(target.read_bytes()).hexdigest()
    )
