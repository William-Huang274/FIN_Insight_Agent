"""Offline source and index audit. Reads trusted operator files, never publishes or embeds."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import gzip
from hashlib import sha256, file_digest
import json
from pathlib import Path
import sqlite3
import zlib


def digest(data):
    return sha256(data).hexdigest()


def checked_path(ref):
    path = Path(ref["path"])
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != ref["sha256"]:
            raise ValueError("file_digest")
    return path


def read_object(ref):
    path = checked_path(ref)
    with (gzip.open(path) if path.suffix == ".gz" else path.open("rb")) as stream:
        return json.load(stream)


def db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True))


def check_chunks(blocks, chunks, *, proof):
    counts = Counter()
    for rec in chunks:
        counts["pieces"] += 1
        i = rec.get("block")
        if type(i) is not int or not 0 <= i < len(blocks):
            counts["bad_block"] += 1
            continue
        body = blocks[i].get("text") or ""
        start, end = rec.get("start", 0), rec.get("end", len(body))
        if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(body):
            counts["bad_bounds"] += 1
            continue
        value = body[start:end]
        if proof and rec.get("text_sha256") != digest(value.encode()):
            counts["piece_digest_mismatch"] += 1
        if rec.get("role") == "retained_structure":
            counts["structure_only"] += 1
            continue
        if rec.get("kind") == "table":
            counts["tables"] += 1
            if not rec.get("source_container_id"):
                counts["without_container"] += 1
        elif not value.strip():
            counts["blank_pieces"] += 1
        elif len(value.strip()) < 24:
            counts["short_pieces"] += 1
    return counts


def check_document(policy):
    ref = policy["base_artifact"]
    lane = ref.get("lane") or "derived"
    doc = read_object(ref)
    metrics = Counter()
    if lane in ("sec", "web", "markdown"):
        proof = ref.get("prechunks")
        rows = read_object(proof)["records"] if proof else doc["pre_chunks"]
        metrics.update(check_chunks(doc["blocks"], rows, proof=bool(proof)))
        metrics["blocks"] = len(doc["blocks"])
        metrics["no_pieces"] = int(not rows)
    elif lane == "pdf":
        seen = set()
        for page in doc["pages"]:
            number = page["page"]
            metrics["pages"] += 1
            metrics["page_warning"] += int(bool(page.get("errors")))
            if number in seen or number < 1:
                metrics["bad_page"] += 1
            seen.add(number)
            path = Path(ref["path"]).parent / "pages" / f"{number:05d}.json.gz"
            if page.get("path") and page.get("sha256"):
                checked_path(page)
            elif page.get("artifact_sha256"):
                checked_path({"path": path, "sha256": page["artifact_sha256"]})
            else:
                metrics["missing_page"] += 1
        if seen != set(range(1, len(seen)+1)):
            metrics["page_gap"] += 1
    elif lane == "structured":
        manifest = doc["structured_source_access"]["manifest"]
        checked_path(manifest["field_view"])
        metrics["field_entries"] = manifest["entries"]
        metrics["records"] = len(doc.get("records", []))
        metrics["fields_only"] = int(not doc.get("records"))
    return metrics


def scan_current(pointer, out):
    binding = {}
    with checked_path(pointer["bindings"]).open(encoding="utf-8-sig") as fp:
        for line in fp:
            item = json.loads(line)
            if item["document_id"] in binding:
                raise ValueError("duplicate_document")
            binding[item["document_id"]] = item
    stats = defaultdict(Counter)
    seen = set()
    with checked_path(pointer["policies"]).open(encoding="utf-8-sig") as fp:
        for line in fp:
            policy = json.loads(line)
            key = policy["document_id"]
            if key not in binding or key in seen:
                raise ValueError("policy_identity")
            seen.add(key)
            lane = policy["base_artifact"].get("lane") or "derived"
            result = Counter(documents=1, authorized=int(policy.get("embedding_execution_authorized") is True))
            source = policy.get("source") or {}
            if source.get("changed_since_audit"):
                result["reported_changed"] += 1
            try:
                result.update(check_document(policy))
            except (OSError, ValueError, TypeError, IndexError, KeyError) as exc:
                result["artifact_error"] += 1
                result[type(exc).__name__] += 1
            stats[lane].update(result)
            print(json.dumps(dict(key=key, lane=lane, counters=result)), file=out)
    if len(seen) != len(binding) or len(seen) != pointer["active_bindings"]:
        raise ValueError("policy_coverage")
    return dict(stats)


def scan_release(directory, out, library=None):
    from sec_agent.research_foundation.organization_index_release import load_release
    from retrieval.published_lexical_index import lexical_digest
    release, index, matrix, contract = load_release(
        directory.parents[2], directory.parents[1].name, directory.name)
    records = {r["node_id"]: r for r in index["records"]}
    documents = {}
    snapshots = set()
    if library:
        with library.open("rb") as stream:
            snapshots.add(file_digest(stream,"sha256").hexdigest())
    known = set()
    from contextlib import nullcontext
    with (db(release/"lexical.sqlite") as lex, db(release/"navigation.sqlite") as nav,
          db(library) if library else nullcontext() as originals):
        lexical = {node: (pos, body, plain) for pos, node, body, plain in
                   lex.execute("SELECT position,node_id,content_digest,lexical_digest FROM nodes")}
        if set(lexical) != set(records):
            raise ValueError("lexical_coverage")
        for key, blob in nav.execute("SELECT node_id,payload FROM nodes"):
            raw = zlib.decompress(blob)
            row = json.loads(raw)
            r = records[key]
            body = row["content"]
            doc = row["parent_document_id"]
            orig = row.get("original_source") or {}
            inp = row["embedding_context"] + "\n" + body if "embedding_context" in row else row["embedding_content"]
            if not (key == row["node_id"] and doc == r["document_id"]
                    and digest(raw) == r["navigation_sha256"]
                    and digest(body.encode()) == r["content_sha256"] == row["content_sha256"]
                    and digest(inp.encode()) == r["embedding_input_sha256"] == row["embedding_input_sha256"]
                    and lexical[key] == (r["vector_index"], r["content_sha256"], lexical_digest(row))
                    and lexical[key][2] == r["lexical_input_sha256"]):
                raise ValueError("release_alignment:" + key)
            known.add(key)
            stats = documents.setdefault(doc, dict(id=doc, version=row.get("raw_body_sha256"),
                                        url=orig.get("source_url"), metrics=Counter()))
            metrics = stats["metrics"]
            identity = [orig.get("source_id"), orig.get("source_digest")]
            if stats.setdefault("source",identity) != identity:
                metrics["mixed_source"] += 1
            if originals:
                if orig.get("library_sha256") not in snapshots:
                    metrics["other_library"] += 1
                else:
                    row0 = originals.execute(
                        "SELECT p.source_id, s.digest, s.url, p.body FROM passages p JOIN sources s "
                        "ON s.id=p.source_id WHERE p.id=?", (orig.get("parent_id"),)).fetchone()
                    lo, hi = orig.get("char_start"), orig.get("char_end")
                    if not row0 or list(row0[:2]) != identity or row0[2] != stats["url"]:
                        metrics["unresolved_source"] += 1
                    elif not (type(lo) is int and type(hi) is int and
                              0 <= lo < hi <= len(row0[3]) and row0[3][lo:hi] == body):
                        metrics["span_unverified"] += 1
                    else:
                        metrics["exact_parent_span"] += 1
            metrics["nodes"] += 1
            metrics["blank"] += int(not body.strip())
            metrics["short"] += int(len(body.strip()) < 24)
            metrics["missing_locator"] += int(not orig.get("locator"))
            metrics["mixed_version"] += int(stats["version"] != row.get("raw_body_sha256"))
            metrics["table_marker"] += int("[TABLE: original cell order" in body)
            metrics["node_" + row["node_kind"]] += 1
        if known != set(records):
            raise ValueError("navigation_coverage")
    totals = Counter()
    for d in documents.values():
        totals.update(d["metrics"])
        print(json.dumps(d), file=out)
    graph = {}
    if "graph_index" in index:
        with db(release/"graph.sqlite") as conn:
            for name in ("documents", "edges", "links"):
                graph[name] = conn.execute("SELECT count(*) FROM " + name).fetchone()[0]
                if graph[name] != index["graph_index"][name]:
                    raise ValueError("graph_count")
            for doc, node, value in conn.execute("SELECT document,node,digest FROM links"):
                if records[node]["document_id"] != doc or records[node]["content_sha256"] != value:
                    raise ValueError("graph_version")
            graph["unlinked"] = conn.execute("SELECT count(*) FROM edges e WHERE NOT EXISTS "
                "(SELECT 1 FROM links l WHERE l.document=e.document AND l.edge=e.id)").fetchone()[0]
            graph["predicates"] = dict(conn.execute("SELECT predicate,count(*) FROM edges GROUP BY predicate"))
    return dict(contract=contract, documents=len(documents), counters=totals, graph=graph)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--release", type=Path)
    which.add_argument("--current", type=Path)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--details", type=Path, required=True)
    args = parser.parse_args()
    with args.details.open("x", encoding="utf-8") as out:
        result = scan_release(args.release.resolve(), out, args.library) if args.release else scan_current(
            json.loads(args.current.read_text(encoding="utf-8-sig")), out)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
