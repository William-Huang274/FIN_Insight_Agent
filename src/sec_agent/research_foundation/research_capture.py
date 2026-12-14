"""Request-local transport of publisher bytes. Never refetch a URL to fill a receipt."""

from contextvars import ContextVar

downloads = ContextVar("project_public_downloads", default=None)


class Captures(dict):
    """Originals are retained for one successful tool call, never sent through model JSON."""
    def __init__(self):
        super().__init__()
        self.originals = {}
        self.complete_pdfs=set()


def bound_original(url, sha, doc, pages, raw, *, source, metadata):
    bag = downloads.get()
    if not isinstance(bag, Captures) or not doc or not pages or not raw:
        return
    from hashlib import sha256
    from pathlib import Path
    if isinstance(raw,Path):
        raw=raw.read_bytes()
    if sha256(raw).hexdigest()!=sha:
        return
    bag.originals[doc]=(url,sha,tuple(pages),raw,source,metadata)


def collect(url, status, mime, data):
    bag = downloads.get()
    if bag is not None and status == 200 and data and str(url).startswith("https://"):
        bag.setdefault(str(url).split("#")[0], []).append(
            (str(mime or "").split(";")[0], bytes(data))
        )


def concepts(body, bag):
    """Match a returned observation back to the exact SEC response, including vintage."""
    import hashlib, json, re
    from datetime import date
    from decimal import Decimal

    if body.get("source") != "sec_companyfacts" or body.get("status") != "ok":
        return {}
    out = {}
    receipts = {
        (x.get("source_url"), x.get("sha256"))
        for x in body.get("receipts", [])
        if x.get("http_status") == 200
    }
    for row in body.get("items", []):
        url = row.get("data_url", "")
        match = re.fullmatch(
            r"https://data\.sec\.gov/api/xbrl/companyconcept/CIK(\d{10})/(us-gaap|ifrs-full|dei)/([A-Za-z][A-Za-z0-9]*)\.json",
            url,
        )
        if not match:
            continue
        cik, tax, tag = match.groups()
        for _, raw in bag.get(url, []):
            sha = hashlib.sha256(raw).hexdigest()
            if (url, sha) not in receipts:
                continue
            doc = json.loads(raw, parse_float=Decimal)
            if (
                str(doc["cik"]).zfill(10) != cik
                or doc.get("tag") != tag
                or doc.get("taxonomy") != tax
            ):
                continue
            unit = row["unit"]
            matches = [
                (i, x)
                for i, x in enumerate(doc["units"].get(unit, []))
                if all(
                    x.get(k) == row.get(k)
                    for k in ("accn", "filed", "start", "end", "form")
                )
            ]
            if not matches or len({str(x.get("val")) for _, x in matches}) != 1:
                continue
            i, x = matches[0]
            val = Decimal(str(x["val"]))
            if (
                not val.is_finite()
                or val != Decimal(str(row["val"]))
                or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", x["accn"])
            ):
                continue
            if date.fromisoformat(x["filed"]) > date.fromisoformat(
                str(body["research_as_of"])[:10]
            ):
                continue
            item = dict(
                result_state="sec_observation",
                numeric_fact_authority=False,
                issuer_id=cik,
                metric_id=tax + ":" + tag,
                period_start=x.get("start"),
                period_end=x["end"],
                unit=unit,
                publication_date=x["filed"],
                accession=x["accn"],
                form=x["form"],
                source_url=url,
                content_sha256=sha,
                source_locator=f"units.{unit}[{i}]",
                value_decimal=format(val, "f"),
                title=doc.get("label") or tag,
                company=doc.get("entityName") or cik,
            )
            sid = (
                "SEC::"
                + hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
            )
            out[sid] = item
    return out
