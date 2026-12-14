"""Build optional physical table inputs from a reviewed registration and a public release.

Only exact public bindings qualify. Tables remain reading evidence, including
when the parser explicitly disallows normalized coordinates or numeric use.
"""

import argparse, collections, gzip, hashlib, json, re, sqlite3, zlib
from pathlib import Path
from urllib.parse import urlsplit


def checked(entry):
    data = Path(entry["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("registration digest changed")
    return data


def reading(raw):
    # Large artifacts can contain several full renderings before this top-level
    # member. Keep just the final reading layer in memory. Its bytes are pinned.
    import io

    token = b'"source_table_reading":'
    tail = b""
    found = False
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        while block := stream.read(1024 * 1024):
            tail += block
            if not found:
                pos = tail.find(token)
                if pos >= 0:
                    tail = tail[pos + len(token) :]
                    found = True
                else:
                    tail = tail[-len(token) :]
    if not found:
        return None
    return json.JSONDecoder().raw_decode(tail.decode().lstrip())[0]


def extract(source, registration, target):
    if target.exists():
        raise FileExistsError(target)
    plan = json.loads(registration.read_text(encoding="utf-8-sig"))
    rows = [json.loads(b) for b in checked(plan["bindings"]).splitlines()]
    policies = {
        x["document_id"]: x
        for x in map(json.loads, checked(plan["policies"]).splitlines())
    }
    db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    pub = {
        r[0]: r[1:]
        for r in db.execute(
            "select id,digest,url from sources where access_state='readable'"
        )
    }
    captures = dict(db.execute("select url,digest from raw_captures where status=200"))
    out = sqlite3.connect(target)
    out.executescript(
        "create table material(sid,digest,url,raw,artifact,location,ordinal,grid,primary key(sid,raw,location)); create table covered(sid primary key);create table audit(sid,status);"
    )
    counts = collections.Counter()
    for i, x in enumerate(rows):
        if i % 25 == 0:
            print(i, counts, flush=True)
            out.commit()
        sid = x["source_id"]
        url = x.get("url") or ""
        p = policies.get(x["document_id"], {})
        b = p.get("base_artifact") or {}
        cur = x.get("current_parser_artifact") or {}
        if b.get("lane") not in ("sec", "web"):
            continue
        if not x.get("active") or pub.get(sid) != (x["source_digest"], url):
            counts["not_exact_public"] += 1
            continue
        digest = captures.get(url)
        if (
            not digest
            or digest != p.get("source", {}).get("sha256")
            or digest != x.get("current_source", {}).get("sha256")
        ):
            counts["different_capture"] += 1
            out.execute("insert into audit values(?,?)", (sid, "different_capture"))
            continue
        if cur.get("sha256") != b.get("sha256"):
            counts["different_policy"] += 1
            continue
        data = checked(b)
        layer = reading(data)
        if not layer and b["lane"] == "sec":
            # Some unchanged documents already had ordered native table blocks.
            # Preserve the block ordinal and cell spans, never infer numeric authority.
            import io

            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                raw = stream.read(96 * 1024 * 1024 + 1)
            if len(raw) > 96 * 1024 * 1024:
                counts["large_native_fallback"] += 1
                continue
            doc = json.loads(raw)
            if doc.get("source_sha256") != digest:
                counts["unbound_native"] += 1
                continue
            tables = [
                dict(
                    source_id=digest + ":block:" + str(i),
                    original_rows=[dict(cells=cells) for cells in block["rows"]],
                )
                for i, block in enumerate(doc.get("blocks", []))
                if block.get("kind") == "table" and block.get("rows")
            ]
            layer = dict(
                version="original_physical_table_reading.v2",
                source_sha256=digest,
                tables=tables,
            )
            counts["native_blocks"] += len(tables)
            del doc, raw
        if not layer:
            counts["no_layer"] += 1
            continue
        if (
            layer["version"] != "original_physical_table_reading.v2"
            or layer["source_sha256"] != digest
        ):
            raise ValueError("unbound reading")
        used = 0
        for n, t in enumerate(layer["tables"], 1):
            if not t["source_id"].startswith(digest + ":"):
                raise ValueError("wrong member")
            grid = [
                [
                    [
                        c["text"],
                        c.get("rowspan", 1),
                        c.get("colspan", 1),
                        c.get("source_tag", "td"),
                    ]
                    for c in row["cells"]
                ]
                for row in t["original_rows"]
            ]
            if not any(c[0].strip() for row in grid for c in row):
                counts["empty"] += 1
                continue
            out.execute(
                "insert into material values(?,?,?,?,?,?,?,?)",
                (
                    sid,
                    x["source_digest"],
                    url,
                    digest,
                    b["sha256"],
                    t["source_id"],
                    n,
                    zlib.compress(json.dumps(grid, ensure_ascii=False).encode(), 2),
                ),
            )
            used += 1
        if used:
            out.execute("insert or ignore into covered values(?)", (sid,))
        counts[b["lane"] + "_files"] += 1
        counts[b["lane"] + "_tables"] += used
    out.execute("create table complete(summary)")
    out.execute("insert into complete values(?)", (json.dumps(counts),))
    out.commit()
    out.close()
    db.close()
    print(counts)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    for name in ["source", "registration", "target"]:
        a.add_argument(name, type=Path)
    extract(**vars(a.parse_args()))
