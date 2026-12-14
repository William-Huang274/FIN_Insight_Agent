"""Measure the entire published financial index. No private project data or network calls."""

import argparse, json, math, time, statistics
from contextlib import closing
from pathlib import Path
from apps.workbench.backend.application import disclosure_catalog as catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repeat", type=int, default=20)
    parser.add_argument("--term", action="append")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("repeat must be positive")
    start = time.perf_counter()
    path = catalog.index_path(args.source, args.directory)
    counts = catalog.facets(path)["counts"]
    result = dict(
        index=path.name,
        counts=counts,
        process_first_ms=round((time.perf_counter() - start) * 1000, 1),
        repeat=args.repeat,
        queries={},
    )
    with closing(catalog.readonly(path)) as db:
        result["observations"] = db.execute(
            "select count(*) from observations"
        ).fetchone()[0]
        if db.execute("select count(*) from cards").fetchone()[0] != sum(
            counts.values()
        ):
            raise ValueError("scope mismatch")
        mismatch = db.execute(
            "select count(*) from observations o left join dates d on d.rowid=o.rowid where d.k is null or o.k!=d.k or o.observed!=d.day"
        ).fetchone()[0]
        if mismatch:
            raise ValueError("disclosure mismatch")
        sample = db.execute(
            "select issuer,fy,form from cards where issuer!='' and fy!='' and form!='' order by ending desc,k limit 1"
        ).fetchone()
    cases = [("all", {}, "", 0), ("last", {}, "", max(0, sum(counts.values()) - 40))]
    if sample:
        cases.append(
            ("issuer_year_file", {k: [sample[k]] for k in sample.keys()}, "", 0)
        )
    cases.extend(
        ("term_" + str(i), {}, t, 0)
        for i, t in enumerate(args.term or ["营业利润", "revenue"])
    )
    for name, filters, term, offset in cases:
        times = []
        for _ in range(args.repeat):
            start = time.perf_counter()
            page = catalog.search(path, filters, term, [], offset, 40)
            times.append((time.perf_counter() - start) * 1000)
        if name in ("all", "last") and page["total"] != sum(counts.values()):
            raise ValueError("incomplete page")
        for row in page["rows"]:
            detail = catalog.detail(path, row["key"], row.get("edition", ""))
            actual = detail["versions"][detail["selected"]]
            if (actual["day"], actual["value"]) != (row["day"], row["value"]):
                raise ValueError("wrong disclosure")
        result["queries"][name] = dict(
            total=page["total"],
            median_ms=round(statistics.median(times), 1),
            p95_ms=round(sorted(times)[math.ceil(0.95 * len(times)) - 1], 1),
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
