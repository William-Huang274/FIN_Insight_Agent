"""Publisher links, product identities and immutable public observations.

Callers supply the already authorized original bytes. Discovery never authorizes
a network access. One database per host-controlled scope.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup


def public_link(base, href):
    try:
        url = urlsplit(urljoin(base, href))
    except ValueError:
        return None
    if (url.scheme != "https" or not url.hostname or "@" in url.netloc
            or ":" in url.netloc or "\\" in url.netloc or len(url.geturl()) > 2048
            or any(ord(c) < 32 for c in href)
            or re.search(r"(?i)(?:token|password|key|signature|session|credential|auth)=", url.query)):
        return None
    return urlunsplit(("https", url.netloc.lower(), url.path, url.query, ""))


def github_tree(repo, ref):
    if not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII) or ".." in repo:
        raise ValueError("invalid_repository")
    if not re.fullmatch(r"[\w.-]+", ref, re.ASCII) or '..' in ref or ref == '.':
        raise ValueError("invalid_revision")
    return f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1"


def tree_files(repo, response, words, limit=12):
    """Use immutable blob URLs even if the requested branch moves."""
    github_tree(repo, "HEAD")
    tokens = re.findall(r"\d+(?:\.\d+)+|[\w]+", words.lower())
    hits = []
    for entry in response.get("tree", []):
        path, sha = entry.get("path", ""), entry.get("sha", "")
        if (entry.get("type") != "blob" or not re.fullmatch("[a-f0-9]{40}", sha)
                or not all(t in path.lower() for t in tokens)):
            continue
        hits.append((path, f"https://api.github.com/repos/{repo}/git/blobs/{sha}"))
        if len(hits) >= limit:
            break
    return hits


def describe(url, html):
    """Keep published links separate from verified body and variant evidence."""
    dom = BeautifulSoup(html, "lxml")
    labels, products = {}, []
    for a in dom.select("a[href],link[rel=alternate][href],meta[name=citation_pdf_url][content]"):
        href = a.get("href") or a.get("content")
        if not href:
            continue
        link = public_link(url, href.strip())
        if not link or link == url:
            continue
        title = a.get_text(" ", strip=True) or a.get("title") or a.get("name") or ""
        labels.setdefault(link, title[:230])
        if len(labels) >= 4000:
            break
    for tag in dom.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.string or "")
        except (ValueError, RecursionError):
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes[:200]:
            if not isinstance(node, dict):
                continue
            if isinstance(node.get("@graph"), list):
                nodes.extend(node["@graph"][:200])
        for node in nodes[:400]:
            if not isinstance(node, dict) or node.get("@type") != "Product":
                continue
            fields = {}
            for field in ("name","model","brand","sku","mpn","gtin","gtin13","version",
                          "size","releaseDate","isVariantOf","productionDate","discontinuedDate"):
                value = node.get(field)
                if isinstance(value, dict):
                    value = value.get("name")
                if value and isinstance(value, (str,int)):
                    fields[field] = str(value)[:250]
            if fields.get("name") or fields.get("model"):
                products.append(fields)
    for tag in dom.select("[data-model-code]")[:300]:
        if tag.get("data-model-code"):
            products.append(dict(model=tag["data-model-code"][:120], name=tag.get_text(" ",strip=True)[:200]))
    if urlsplit(url).hostname == "www.intel.com":
        for link, label in labels.items():
            code = re.search(r"/sku/(\d+)/", urlsplit(link).path)
            if code and urlsplit(link).hostname == "www.intel.com":
                products.append(dict(sku=code[1], name=label, locator=link, listing_only=True))
    return labels, products


def related(links, query, limit=12):
    words = set(re.findall(r"[\w]+",query.casefold()))
    def score(pair):
        url, label = pair
        text = (label+" "+urlsplit(url).path).casefold()
        n = sum(w in text for w in words)
        clue = re.search(r"citation_pdf_url|\.pdf\b|download|attachment|full.?text|datasheet|certificate|附件|全文|说明书",text)
        return n*4 + int(bool(clue))
    return [(link, label) for link,label in sorted(links.items(),key=score,reverse=True)
            if score((link,label))][:limit]


class MaterialCatalog:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS originals(sha TEXT PRIMARY KEY, compressed BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS observations(
                    seq INTEGER PRIMARY KEY, url TEXT, observed TEXT, sha TEXT, market TEXT,
                    published TEXT, revision TEXT, links TEXT, products TEXT);
                CREATE INDEX IF NOT EXISTS url_time ON observations(url, observed, seq);
            """)

    def observe(self, url, body, *, market="", published="", revision="", is_html=True):
        if not public_link(url,url) or not body or len(body) > 24_000_000:
            raise ValueError("invalid_capture")
        digest = hashlib.sha256(body).hexdigest()
        links, products = describe(url,body) if is_html else ({},[])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            when = datetime.now(timezone.utc).isoformat()
            prev = db.execute("SELECT sha FROM observations WHERE url=? AND market=? ORDER BY seq DESC LIMIT 1",
                              (url,market)).fetchone()
            db.execute("INSERT OR IGNORE INTO originals VALUES (?,?)",(digest,zlib.compress(body,2)))
            db.execute("INSERT INTO observations(url,observed,sha,market,published,revision,links,products) VALUES(?,?,?,?,?,?,?,?)",
                       (url,when,digest,market,published,revision,json.dumps(links),json.dumps(products)))
        return dict(sha=digest,observed=when,previous=prev[0] if prev else None,
                    changed=bool(prev and prev[0]!=digest),links=links,products=products)

    def at(self,url,cutoff,market=""):
        if cutoff.tzinfo is None:
            raise ValueError("timezone_required")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("""SELECT o.observed,o.sha,b.compressed,o.published,o.revision,o.links,o.products
                FROM observations o JOIN originals b USING(sha)
                WHERE o.url=? AND o.market=? AND o.observed<=?
                ORDER BY o.observed DESC,o.seq DESC LIMIT 1""",
                (url,market,cutoff.astimezone(timezone.utc).isoformat())).fetchone()
            if not row:
                return None
            body = zlib.decompress(row[2])
            if hashlib.sha256(body).hexdigest()!=row[1]:
                raise ValueError("capture_mismatch")
            return dict(observed=row[0],sha=row[1],body=body,published=row[3],revision=row[4],
                        links=json.loads(row[5]),products=json.loads(row[6]))


    def products(self, query, cutoff, *, market="", limit=20):
        """Latest observation of each source at cutoff. No implicit SKU crosswalk."""
        if cutoff.tzinfo is None or not 1 <= limit <= 100:
            raise ValueError("invalid_window")
        words = set(re.findall(r"\w+", query.casefold()))
        if not words:
            return []
        hits = []
        with closing(sqlite3.connect(self.path)) as db:
            for url, region, when, sha, payload in db.execute("""
                WITH candidates AS (
                    SELECT *, row_number() OVER (
                        PARTITION BY url,market ORDER BY observed DESC,seq DESC
                    ) AS position
                    FROM observations WHERE observed<=? AND (?='' OR market=?)
                )
                SELECT url,market,observed,sha,products FROM candidates
                    WHERE position=1 AND products!='[]' ORDER BY observed DESC
            """, (cutoff.astimezone(timezone.utc).isoformat(),market,market)):
                for item in json.loads(payload):
                    tokens=set(re.findall(r"\w+", " ".join(str(v) for k,v in item.items()
                                                        if k not in {"locator","listing_only"}).casefold()))
                    if words <= tokens:
                        hits.append(dict(source=url, market=region, observed=when, sha=sha, fields=item))
                        if len(hits) == limit:
                            return hits
        return hits

    def selection(self, key, market, variant, cutoff):
        """Return candidate locators only. Never silently merge sellers or editions."""
        matches = self.products(" ".join((key, variant)), cutoff, market=market, limit=9)
        if not matches:
            return None
        from .technical_sources import unavailable
        return unavailable("catalog_locators_only", [], [
            dict(identity=m["fields"].get("name"), url=m["fields"].get("locator",m["source"]),
                 directory=m["source"], market=m["market"], observed=m["observed"],
                 model=m["fields"].get("model"), sku=m["fields"].get("sku"))
            for m in matches[:8]
        ])
