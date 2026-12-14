"""Public technical records for read_public_source. One registry of publisher identities.

A deployment may mount an audited catalog beside this module. The searchable
fields are publisher locators, titles, and operator-reviewed entity/version
aliases. Never index an analyst's answer, snippet, local path or test label.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

from sec_agent.research_foundation.external_sources import ExternalSourceError

from .technical_endpoints import Endpoint, fetch, resolve, structured
from sec_agent.research_foundation.public_report_downloads import TransferStop

ROOT = Path(__file__).with_name("technical_archive")
PREFIX = "WEB::TECH-"
LIMIT = 16_000_000
SOURCE_FAILURES = (
    ImportError,
    ExternalSourceError,
    httpx.HTTPError,
    OSError,
    ValueError,
    TypeError,
    LookupError,
    RuntimeError,
    EOFError,
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def terms(text):
    value = unicodedata.normalize("NFKC", unquote(text)).casefold()
    for old, new in (
        ("英伟达", " nvidia "),
        ("英特尔", " intel "),
        ("微软", " microsoft "),
        ("三星", " samsung "),
        ("苹果", " apple "),
        ("树莓派", " raspberry pi "),
        ("戴尔", " dell "),
        ("美版", " us "),
        ("中国版", " cn "),
        ("欧盟", " eu "),
    ):
        value = value.replace(old, new)
    return re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value)


@lru_cache(maxsize=1)
def registry():
    index = ROOT / "catalog.json"
    if not index.is_file():
        return ()
    return tuple(json.loads(index.read_bytes()))


def locate(key, records):
    tokens = terms(key)
    if not tokens or len("".join(tokens)) < 4:
        return []
    ranked = []
    for r in records:
        name = r.get("identity", "")
        if terms(name) == tokens:
            rank = 0
        else:
            search = terms(name + " " + r["title"] + " " + r["url"])
            if not all(
                t in search
                or (t.isalpha() and not t.isascii() and any(t in s for s in search))
                for t in tokens
            ):
                continue
            rank = (
                1
                if terms(name)[: len(tokens)] == tokens
                else (2 if set(tokens) <= set(terms(name)) else 3)
            )
        ranked.append((rank, r))
    if not ranked:
        return []
    best = min(x for x, _ in ranked)
    return [r for n, r in ranked if n == best]


def archive(row, spec=None):
    nd = row["rendering"]
    if not re.fullmatch("[a-f0-9]{64}", nd):
        raise ValueError("invalid_rendering_id")
    with gzip.open(ROOT / (nd + ".gz")) as f:
        payload = f.read(LIMIT + 1)
    if len(payload) > LIMIT or digest(payload) != nd:
        raise ValueError("archive_integrity_failed")
    pages = json.loads(payload)
    if spec and spec.mime == "json":
        data = json.loads(pages[0])
        if spec.kind == "osf" and "id" in data:
            data = {"data": data}
        return [json.dumps(structured(spec, data), ensure_ascii=False, indent=1)]
    return pages


def unavailable(code, attempts, choices=()):
    return {
        "operation": "search",
        "requested_data_route": "technical_sources",
        "items": [],
        "total_matches": 0,
        "writer_citable": False,
        "technical_status": code,
        "attempts": attempts,
        "choices": list(choices)[:8],
        "notice": "No verified passage. Select a listed identity or search the web without tech:. "
        "Missing material here does not establish absence at the publisher.",
    }


def fault(exc):
    if isinstance(exc, ValueError) and str(exc) in (
        "no_pdf_body",
        "identity_or_body_unverified",
        "missing_or_mismatched_record",
        "archive_integrity_failed",
        "no_submission_rows",
    ):
        return str(exc)
    return (
        getattr(exc, "code", None)
        or getattr(getattr(exc, "response", None), "status_code", None)
        or type(exc).__name__
    )


class TechnicalLibrary:
    def __init__(self, scope):
        self.scope = scope
        self.opened = {}
        self.pending_files = {}
        self.pending_reports = {}
        self.report_root = None
        self.budget = 0
        self.checked = set()

    async def search(self, query, limit, *, records=None):
        explicit = query.strip().lower().startswith("tech:")
        key = query.strip()[5:].strip() if explicit else query.strip()
        if not key or "://" in key or len(key) > 600 or not key.strip():
            return unavailable("invalid_technical_identifier", []) if explicit else None
        spec = resolve(key)
        if (
            not explicit
            and not spec
            and not (
                re.search(r"\d", key)
                or key.lower().startswith(("github ", "nvidia ", "mlperf "))
            )
        ):
            return None
        if (
            not spec
            and not explicit
            and (len(key) > 150 or any(x in key for x in ("?", "？", "。")))
        ):
            return None
        if records is None:
            records = registry()
        found = locate(key, records)
        if (
            not explicit
            and not spec
            and not any(
                key.casefold() == r.get("identity", "").casefold() for r in found
            )
        ):
            return None
        now = datetime.now(timezone.utc)
        cutoff = self.scope.research_as_of.date()
        attempts = []
        if spec and spec.kind == "trial_attachment":
            if now.date() > cutoff:
                return unavailable("no_snapshot_by_cutoff", [])
            nct, role = spec.keys
            directory = Endpoint("trial", (nct, "attachments"), spec.url)
            try:
                sections, sha = await fetch(directory)
                files = json.loads(sections[0])["documentSection"][
                    "largeDocumentModule"
                ]["largeDocs"]
                prefix = {"sap": "SAP", "protocol": "Prot", "icf": "ICF"}[role]
                names = [
                    x["filename"]
                    for x in files
                    if re.fullmatch(prefix + r"_\d{3}\.pdf", x["filename"])
                ]
                attempts.append(
                    {
                        "directory": spec.url,
                        "original_sha256": sha,
                        "matching_files": names,
                    }
                )
                if len(names) != 1:
                    return unavailable("no_unique_attachment", attempts)
                spec = resolve(nct + " " + role + " " + names[0][-7:-4])
                key = nct + " " + names[0]
            except SOURCE_FAILURES as exc:
                return unavailable(
                    "directory_failed",
                    [{"source_url": directory.url, "failure": fault(exc)}],
                )
        if spec and now.date() <= cutoff:
            try:
                try:
                    if self.report_root and spec.mime=="pdf":
                        pages,sha=await fetch(spec,library=self)
                    else:
                        pages,sha=await fetch(spec)
                except TransferStop as stopped:
                    issue=stopped.args[0]
                    result=unavailable(issue["status"],[{"source_url":spec.url,"transfer":issue.get("transfer")}])
                    result["notice"]=issue.get("next_step") or "No complete publisher file. Preserve earlier evidence."
                    if issue["status"]=="download_pending":
                        result["next_request"]=dict(operation="search",query=query)
                    return result
                if spec.kind == "github_tree":
                    listing = json.loads(pages[0])
                    result = unavailable("tree_locators_only",[
                        {"source_url":spec.url,"sha256":sha,"tree":listing["tree"],
                         "truncated":listing["truncated"]}],listing["files"])
                    for choice in result["choices"]:
                        key = "\0".join((self.scope.run_scope_digest, listing["tree"],
                                         choice["path"], choice["query"]))
                        locator = PREFIX + digest(key.encode())
                        if len(self.pending_files) < 256:
                            self.pending_files[locator] = choice["query"]
                            choice["document_id"] = locator
                    result["notice"] = ("Only paths, not evidence. Use operation=read with the matching "
                                        "document_id or operation=search with its complete query. "
                                        "Never use a raw git hash as document_id. Check path and file content.")
                    return result
            except SOURCE_FAILURES as exc:
                attempts.append({"source_url": spec.url, "failure": fault(exc)})
            else:
                url = (
                    spec.url
                    if spec.kind != "ted"
                    else f"https://ted.europa.eu/en/notice/-/detail/{spec.keys[0]}"
                )
                row = {
                    "url": url,
                    "captured": datetime.now(timezone.utc).isoformat(),
                    "sha256": sha,
                    "format": spec.mime,
                    "identity": key,
                    "title": spec.kind + " " + " ".join(spec.keys),
                    "endpoint": spec.url,
                }
                if spec.kind == "issue":
                    role = json.loads(pages[0])["record_type"]
                    row["title"] = role + " " + " ".join(spec.keys)
                if spec.kind == "trial" and spec.keys[1] == "protocol":
                    row["related"] = [
                        "tech: " + spec.keys[0] + " " + role
                        for role in ("results", "attachments", "SAP")
                    ]
                if spec.kind == "nist_sheet":
                    row["title"] = (
                        "NIST FIPS "
                        + spec.keys[0]
                        + " potential updates, not a revised standard"
                    )
                if len(found) == 1 and found[0].get("related"):
                    row["related"] = found[0]["related"]
                return self.bind(row, pages, "publisher_live", limit, attempts)
        if spec and spec.kind in ("release", "compare", "issue"):
            repo, ref = spec.keys
            path = {"release": "releases/tag", "compare": "compare", "issue": "issues"}[
                spec.kind
            ]
            html = Endpoint(
                "github_html",
                spec.keys,
                f"https://github.com/{repo}/{path}/{ref}",
                "html",
            )
            if spec.kind == "compare":
                html = Endpoint("diff", spec.keys, html.url + ".diff", "text")
            if now.date() <= cutoff:
                try:
                    pages, sha = await fetch(html)
                    if spec.kind == "issue" and not re.search(
                        r"\bIssue\s*#" + ref + r"\b", pages[0], re.IGNORECASE
                    ):
                        raise ValueError("identity_or_body_unverified")
                except SOURCE_FAILURES as exc:
                    attempts.append({"source_url": html.url, "failure": fault(exc)})
                    if spec.kind == "issue":
                        # Only the same repository and number. The PR parser checks
                        # the canonical page, embedded identity and description.
                        pull = Endpoint("github_pull_html",spec.keys,
                            f"https://github.com/{repo}/pull/{ref}", "html")
                        try:
                            pages, sha = await fetch(pull)
                        except SOURCE_FAILURES as other:
                            attempts.append({"source_url":pull.url,"failure":fault(other)})
                        else:
                            row = dict(url=pull.url, captured=datetime.now(timezone.utc).isoformat(),
                                       sha256=sha, format=pull.mime, identity=key,
                                       title=f"pull_request {repo} {ref}", endpoint=spec.url)
                            return self.bind(row, pages, "publisher_live", limit, attempts)
                else:
                    row = {
                        "url": html.url,
                        "captured": datetime.now(timezone.utc).isoformat(),
                        "sha256": sha,
                        "format": html.mime,
                        "identity": key,
                        "title": key,
                    }
                    return self.bind(row, pages, "publisher_live", limit, attempts)
            if spec.kind == "compare":
                return unavailable("patch_not_retrieved", attempts)
            spec = html
        if spec:
            # Only a publisher URL with matching keys, or an explicitly catalogued
            # equivalent under that publisher. Never fall back to a loose keyword.
            found = [
                r
                for r in records
                if (r["url"] == spec.url and spec.kind != "ted")
                or (
                    terms(key) == terms(r.get("identity", ""))
                    and urlsplit(r.get("endpoint", r["url"])).hostname
                    == urlsplit(spec.url).hostname
                )
            ]
        if not found:
            return unavailable("no_eligible_record", attempts)
        eligible = [
            r
            for r in found
            if not r.get("captured")
            or datetime.fromisoformat(r["captured"]).astimezone(timezone.utc).date()
            <= cutoff
        ]
        if not eligible:
            return unavailable("no_snapshot_by_cutoff", attempts)
        if len(eligible) > 1:
            return unavailable(
                "select_version_or_role",
                attempts,
                [
                    {
                        "identity": r.get("identity") or r["title"],
                        "url": r["url"],
                        "observed": r.get("captured"),
                    }
                    for r in eligible
                ],
            )
        row = eligible[0]
        try:
            if not row.get("rendering"):
                if now.date() > cutoff:
                    return unavailable("no_snapshot_by_cutoff", attempts)
                ep = Endpoint("registered", (row["marker"],), row["url"], row["format"])
                pages, sha = await fetch(ep)
                if not all(
                    re.sub(r"\s+", "", s.casefold())
                    in re.sub(r"\s+", "", "".join(pages).casefold())
                    for s in row["checks"]
                ):
                    raise ValueError("identity_or_body_unverified")
                row = dict(
                    row, captured=datetime.now(timezone.utc).isoformat(), sha256=sha
                )
                return self.bind(row, pages, "publisher_live", limit, attempts)
            pages = await asyncio.to_thread(archive, row, spec)
        except SOURCE_FAILURES as exc:
            return unavailable(
                "read_failed",
                attempts + [{"source_url": row["url"], "failure": fault(exc)}],
                row.get("alternatives", []),
            )
        # A successfully parsed historical copy is also useful when the origin
        # is down or its latest body differs. Never re-date an archived record.
        if (
            not spec
            and now.date() <= cutoff
            and row["sha256"] not in self.checked
            and not row.get("endpoint")
            and row["format"] not in ("parquet overall",)
        ):
            self.checked.add(row["sha256"])
            try:
                async with asyncio.timeout(8):
                    _, observed = await fetch(
                        Endpoint("snapshot_verify", (), row["url"])
                    )
                if observed == row["sha256"]:
                    attempts.append(
                        {
                            "origin_sha256": observed,
                            "verified_at": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    return self.bind(row, pages, "publisher_identical", limit, attempts)
                attempts.append(
                    {
                        "origin_sha256": observed,
                        "failure": "origin_bytes_different_snapshot_retained",
                    }
                )
            except SOURCE_FAILURES as exc:
                attempts.append({"failure": fault(exc)})
        return self.bind(row, pages, "public_snapshot", limit, attempts)

    def bind(self, row, pages, method, limit, attempts):
        size = sum(map(len, pages))
        if not size or size > LIMIT:
            return unavailable("record_outside_limits", attempts)
        key = "\0".join(
            (
                self.scope.run_scope_digest,
                row["url"],
                row["sha256"],
                digest("\n\n".join(pages).encode()),
            )
        )
        doc = PREFIX + digest(key.encode())
        if doc not in self.opened:
            if self.budget + size > 64_000_000:
                return unavailable("session_capacity", attempts)
            self.budget += size
            self.opened[doc] = (row, pages, method)
        if method=="publisher_live" and row["format"]=="pdf":
            from sec_agent.research_foundation.research_capture import downloads,Captures,bound_original
            bag=downloads.get()
            if isinstance(bag,Captures) and (row["url"],row["sha256"]) in bag.complete_pdfs:
                for _,raw in bag.get(row["url"],()):
                    if digest(raw)==row["sha256"]:
                        bound_original(row["url"],row["sha256"],doc,pages,raw,source="technical_pdf",
                                       metadata={"title":row["title"]})
                        break
        result = self.read(doc, 0, limit, None, "")
        result.update(operation="search", attempts=attempts, web_search_performed=False)
        return result

    async def open_selected(self, doc, offset, limit, page, within):
        # Only a listed immutable blob from this particular tool scope can
        # trigger a fetch. Following the handle still verifies size and SHA.
        query = self.pending_files.get(doc)
        if not query:
            return self.read(doc, offset, limit, page, within)
        if page is not None or offset < 0 or not 100 <= limit <= 80000:
            return unavailable("invalid_window", [])
        if doc not in self.opened:
            result = await self.search(query, limit)
            if not result.get("items"):
                return result
            bound = result["items"][0]["document_id"]
            self.opened[doc] = self.opened[bound]
        return self.read(doc, offset, limit, page, within)

    def read(self, doc, offset, limit, page, within):
        if offset < 0 or not 100 <= limit <= 80000:
            return unavailable("invalid_window", [])
        if doc not in self.opened:
            return unavailable("search_again_in_this_session", [])
        row, pages, method = self.opened[doc]
        if page is not None and (row["format"] != "pdf" or not 1 <= page <= len(pages)):
            return unavailable("invalid_page", [])
        body = pages[page - 1] if page else "\n\n".join(pages)
        boundary = "page" if page else "document"
        last = len(body)
        def terminal(code, notice):
            return {**unavailable(code, []), "document_id":doc, "pdf_page":page,
                    "operation":"search" if within else "read", "notice":notice,
                    "window_length":last, "window_scope":boundary,
                    "next_offset":None, "stop_reading_forward":True}
        if offset >= last:
            return terminal("end_of_" + boundary,
                f"End of {boundary} at {last}. Do not retry this offset or increase the limit. "
                "Keep earlier evidence. Search the same document_id from offset 0 for a different term.")
        if within:
            match = re.compile(re.escape(within), re.IGNORECASE).search(body, offset)
            if match is None and row["format"] == "pdf" and 3 <= len(within) <= 96:
                # Glyph positioning can introduce visual spaces. Never rewrite the cited text.
                pattern = r"\s{0,5}".join(map(re.escape, "".join(within.split())))
                if pattern:
                    match = re.compile(pattern, re.IGNORECASE).search(body, offset)
            hit = match.start() if match else -1
            if hit < 0:
                return {**terminal("no_exact_passage",
                    f"No literal match in this {boundary} from offset {offset} to {last}. "
                    "Retain earlier evidence. Try a different term, not a larger window. "
                    "A missing literal does not rule out a related change."), "search_start":offset}
            offset = max(offset, hit - min(240, limit // 3))
        text = body[offset : offset + min(12000, limit)]
        if not text.strip():
            following = re.compile(r"\S").search(body, offset)
            if not following:
                return terminal("end_of_" + boundary, "Only whitespace remains. Stop reading forward.")
            offset = following.start()
            text = body[offset : offset + min(12000, limit)]
        end = offset + len(text)
        sha = digest(text.encode())
        locator = {
            "source_url": row["url"],
            "document_id": doc,
            "content_sha256": sha,
            "character_start": offset,
            "character_end": end,
            "original_sha256": row["sha256"],
            "captured_at": row["captured"],
            "capture_receipt_digest": digest((doc + row["captured"]).encode()),
        }
        if row["format"] == "pdf":
            locator["pdf_page_count"] = len(pages)
            if page:
                locator["evidence_pdf_page"] = page
        item = {
            "result_state": "source_bound_passage",
            "document_id": doc,
            "source_locator": locator,
            "source_url": row["url"],
            "source_read_method": method,
            "identity": row.get("identity") or row["title"],
            "title": row["title"],
            "passage": text,
            "content_sha256": sha,
            "passage_id": f"PASSAGE::{doc}:{page or 0}:{offset}:{sha[:16]}",
            "source_role": "external_public_source_unverified",
            "writer_citable": True,
            "numeric_fact_authority": False,
            "access_scope": row["format"],
            "publication_date": None,
            "publication_date_status": "observation_only",
            "truncated": end < len(body),
            "readback": {
                "operation": "read",
                "document_id": doc,
                **({"pdf_page": page} if page else {}),
            },
        }
        if row.get("related"):
            item["related_records"] = row["related"]
        if row.get("endpoint"):
            item["endpoint"] = row["endpoint"]
        if method == "public_snapshot":
            item["snapshot_only"] = True
        return {
            "operation": "search" if within else "read",
            "requested_data_route": "technical_sources",
            "technical_status": "passage_read",
            "items": [item],
            "total_matches": 1,
            "next_offset": end if end < len(body) else None,
            "window_length":last, "window_scope":boundary, "stop_reading_forward":end == last,
            "source_snapshot_sha256": row["sha256"],
            "notice": (f"End of {boundary}. Stop here. Do not read at character_end. " if end == last
                       else "Continue only with next_offset if needed. ") +
            "Public source. Capture time is not publication or effective date. "
            "A snapshot does not establish current status. Cite only the returned fields or text. "
            "Check notices, dates, regions and versions separately. Related records are locators only.",
        }
