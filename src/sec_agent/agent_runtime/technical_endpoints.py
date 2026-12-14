"""Strict, public identifier lookups. No credentials, caller URLs or custom hosts."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import quote


@dataclass(frozen=True)
class Endpoint:
    kind: str
    keys: tuple[str, ...]
    url: str
    mime: str = "json"


def resolve(term):
    def match(pattern):
        return re.fullmatch(pattern, term.strip(), re.IGNORECASE | re.ASCII)

    if any(part in term for part in ("?", "#", "%", "\\")) or re.search(
        r"(?:^|/)\.{1,2}(?:/|$)", term
    ):
        return None
    # MLCommons publishes one result repository per Inference release.
    # Discover the run from paths, never infer a submission ID or a score.
    if m := match(r"(?:mlcommons|mlperf)\s+inference\s+(v\d+\.\d+)\s+([\w. -]{1,110})"):
        return resolve(f"github mlcommons/inference_results_{m[1].lower()} tree main {m[2]}")
    if m := match(r"github\s+([\w-]+/[\w.-]+)\s+tree\s+([\w.-]+)\s+([\w./ -]{1,192})"):
        from .material_catalog import github_tree
        try:
            url = github_tree(m[1],m[2])
        except ValueError:
            return None
        return Endpoint("github_tree",tuple(m.groups()),url)
    if m := match(r"github\s+([\w-]+/[\w.-]+)\s+blob\s+([a-f0-9]{40})"):
        from .material_catalog import github_tree
        try:
            github_tree(m[1],"HEAD")
        except ValueError:
            return None
        return Endpoint("github_blob",(m[1],m[2].lower()),
                        f"https://api.github.com/repos/{m[1]}/git/blobs/{m[2].lower()}")
    if match(r"(?:aws\s+)?bedrock\s+(?:models\s+regions|regional availability)"):
        return Endpoint(
            "bedrock",
            ("Region",),
            "https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html",
            "html",
        )
    if m := match(r"openreview\s+([a-z0-9_-]{5,50})\s+(reviews|decisions?)"):
        return Endpoint(
            "openreview",
            (m[1], m[2].lower()),
            "https://api2.openreview.net/notes?forum=" + m[1] + "&limit=100",
        )
    if m := match(r"(pypi|npm)\s+([a-z0-9][\w.-]{0,99})[@ ]v?([0-9][\w.+-]{0,63})"):
        kind, name, version = m.groups()
        base = (
            "https://pypi.org/pypi"
            if kind.lower() == "pypi"
            else "https://registry.npmjs.org"
        )
        return Endpoint(
            kind.lower(),
            (name, version),
            f"{base}/{name}/{quote(version)}" + ("/json" if "pypi" in base else ""),
        )
    if m := match(r"docker\s+([a-z0-9][\w.-]*/[a-z0-9][\w.-]*)[: ]([\w][\w.-]{0,127})"):
        repo, tag = m.groups()
        return Endpoint(
            "docker",
            (repo, tag),
            f"https://hub.docker.com/v2/repositories/{repo}/tags/{tag}",
        )
    if m := match(
        r"(?:osv\s+)?(GHSA-[\da-z]{4}-[\da-z]{4}-[\da-z]{4}|CVE-\d{4}-\d{4,10})"
    ):
        key = (
            m[1].upper()
            if m[1].upper().startswith("CVE")
            else "GHSA-" + m[1][5:].lower()
        )
        return Endpoint("osv", (key,), "https://api.osv.dev/v1/vulns/" + key)
    if m := match(r"(NCT\d{8})\s+(SAP|protocol PDF|ICF)"):
        nct = m[1].upper()
        return Endpoint(
            "trial_attachment",
            (nct, m[2].split()[0].lower()),
            "https://clinicaltrials.gov/api/v2/studies/" + nct,
        )
    if m := match(r"(NCT\d{8})\s+(SAP|Protocol|ICF)\s+(\d{3})"):
        nct = m[1].upper()
        suffix = (
            {"sap": "SAP", "protocol": "Prot", "icf": "ICF"}[m[2].lower()]
            + "_"
            + m[3]
            + ".pdf"
        )
        return Endpoint(
            "trial_file",
            (suffix, nct),
            f"https://cdn.clinicaltrials.gov/large-docs/{nct[-2:]}/{nct}/{suffix}",
            "pdf",
        )
    if m := match(
        r"(?:clinicaltrials\s+)?(NCT\d{8})(?:\s+(results|protocol|attachments|结果|登记|附件))?"
    ):
        key = m[1].upper()
        role = {"登记": "protocol", "结果": "results", "附件": "attachments"}.get(
            m[2], (m[2] or "protocol").lower()
        )
        return Endpoint(
            "trial", (key, role), "https://clinicaltrials.gov/api/v2/studies/" + key
        )
    if m := match(
        r"(?:open)?fda\s+((?:BLA|NDA|ANDA)\d{6}|K\d{6}|Z-\d{4}-\d{4})(?:\s+(label))?"
    ):
        key = m[1].upper()
        if key.startswith("K"):
            path, field = "device/510k", "k_number"
        elif key.startswith("Z-"):
            path, field = "device/recall", "product_res_number"
        elif m[2]:
            path, field = "drug/label", "openfda.application_number"
        else:
            path, field = "drug/drugsfda", "application_number"
        if m[2] and path != "drug/label":
            return None
        return Endpoint(
            "fda",
            (key, field),
            f"https://api.fda.gov/{path}.json?search={field}:%22{key}%22&limit=5",
        )
    if m := match(r"fda\s+(DEN\d{6})"):
        return Endpoint(
            "device",
            (m[1].upper(),),
            f"https://www.accessdata.fda.gov/cdrh_docs/reviews/{m[1].upper()}.pdf",
            "pdf",
        )
    if m := match(r"(crossref|doi|datacite|plos)\s*:?\s*(10\.\d{4,9}/[\w()/:.+-]+)"):
        key = m[2]
        if m[1].lower() == "plos":
            journal = re.fullmatch(r"10\.1371/journal\.(p\w+)\.\d+", key)
            if not journal:
                return None
            names = {
                "pone": "plosone",
                "pmed": "plosmedicine",
                "pbio": "plosbiology",
                "pgen": "plosgenetics",
                "ppat": "plospathogens",
                "pcbi": "ploscompbiol",
                "pntd": "plosntds",
            }
            if journal[1] not in names:
                return None
            return Endpoint(
                "plos",
                (key,),
                f"https://journals.plos.org/{names[journal[1]]}/article/file?id={quote(key, safe='')}&type=printable",
                "pdf",
            )
        if m[1].lower() == "datacite":
            return Endpoint(
                "datacite", (key,), "https://api.datacite.org/dois/" + quote(key)
            )
        return Endpoint(
            "crossref", (key,), "https://api.crossref.org/works/" + quote(key)
        )
    if m := match(r"(PMC\d+)(?:\s+fulltext)?"):
        return Endpoint(
            "pmc",
            (m[1].upper(),),
            f"https://www.ebi.ac.uk/europepmc/webservices/rest/{m[1].upper()}/fullTextXML",
            "xml",
        )
    if m := match(r"osf\s+([a-z0-9]{5,10})"):
        return Endpoint("osf", (m[1],), f"https://api.osf.io/v2/registrations/{m[1]}/")
    if m := match(r"arxiv\s*:?\s*(\d{4}\.\d{4,5}v\d+)"):
        return Endpoint("arxiv", (m[1],), "https://arxiv.org/pdf/" + m[1], "pdf")
    if m := match(r"(?:rfc\s*)(\d{1,5})(?:\s+(errata))?"):
        if m[2]:
            return Endpoint(
                "errata",
                (m[1],),
                "https://www.rfc-editor.org/errata/rfc" + m[1],
                "html",
            )
        return Endpoint(
            "rfc", (m[1],), "https://www.rfc-editor.org/rfc/rfc" + m[1] + ".txt", "text"
        )
    if m := match(r"(draft-[a-z\d-]+-\d\d)"):
        return Endpoint(
            "draft", (m[1],), "https://www.ietf.org/archive/id/" + m[1] + ".txt", "text"
        )
    if m := match(r"(?:nist\s+)?fips\s+(\d{1,4})(?:\s+(final|draft|errata))?"):
        if (m[2] or "").lower() == "errata":
            return Endpoint(
                "nist_sheet",
                (m[1],),
                f"https://csrc.nist.gov/files/pubs/fips/{m[1]}/final/docs/fips-{m[1]}-potential-updates.xlsx",
                "xlsx",
            )
        if (m[2] or "").lower() == "draft":
            return Endpoint(
                "nist",
                (m[1],),
                f"https://csrc.nist.gov/pubs/fips/{m[1]}/"
                + ("ipd" if m[2].lower() == "draft" else "final"),
                "html",
            )
        return Endpoint(
            "fips",
            (m[1],),
            f"https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.{m[1]}.pdf",
            "pdf",
        )
    if m := match(r"(?:patent|专利)\s+((?:US|EP|CN|WO)\d{6,12}[A-Z]\d?)"):
        return Endpoint(
            "patent",
            (m[1].upper(),),
            "https://patents.google.com/patent/" + m[1].upper() + "/en",
            "html",
        )
    if m := match(
        r"github\s+([\w-]+/[a-z0-9][\w.-]*)\s+(issues?|release|compare|license)\s+([a-z0-9][\w.+-]*)"
    ):
        repo, mode, key = m.groups()
        mode = mode.lower().rstrip("s")
        if mode == "issue" and not key.isdigit():
            return None
        if mode == "compare" and not re.fullmatch(r"[\w.-]+\.\.\.[\w.-]+", key):
            return None
        if mode == "license":
            return Endpoint(
                "license",
                (repo, key),
                f"https://raw.githubusercontent.com/{repo}/{key}/LICENSE",
                "text",
            )
        path = {"issue": "issues", "release": "releases/tags", "compare": "compare"}[
            mode
        ]
        return Endpoint(
            mode, (repo, key), f"https://api.github.com/repos/{repo}/{path}/{key}"
        )
    if m := match(r"azure\s+(standard_\w{2,64})\s+([a-z]+\d?)"):
        sku, region = m.groups()
        expression = f"armRegionName eq '{region}' and armSkuName eq '{sku}' and priceType eq 'Consumption'"
        return Endpoint(
            "azure",
            (sku, region),
            "https://prices.azure.com/api/retail/prices?$filter=" + quote(expression),
        )
    if m := match(r"(?:federalregister|federal register)\s+(\d{4}-\d{5})"):
        return Endpoint(
            "fr",
            (m[1],),
            "https://www.federalregister.gov/api/v1/documents/" + m[1] + ".json",
        )
    if m := match(r"ted\s+(\d{1,7}-\d{4})"):
        return Endpoint("ted", (m[1],), "https://api.ted.europa.eu/v3/notices/search")
    if m := match(r"cima\s+(\d{6,14})"):
        return Endpoint(
            "cima",
            (m[1],),
            f"https://cima.aemps.es/cima/dochtml/ft/{m[1]}/FT_{m[1]}.html",
            "html",
        )
    if m := match(r"(?:nhtsa)\s+(\d{1,8})"):
        return Endpoint(
            "nhtsa",
            (m[1],),
            f"https://api.nhtsa.gov/SafetyRatings/VehicleId/{m[1]}?format=json",
        )
    if (m := match(r"mlperf\s+(v\d+\.\d+)\s+([\d.]+-\d{4})")) and m[2].split("-")[
        0
    ] == m[1][1:]:
        return Endpoint(
            "mlperf",
            (m[1], m[2]),
            f"https://docs.mlcommons.org/inference_results_{m[1]}/",
            "html",
        )
    return None


def structured(spec, data):
    key, *rest = spec.keys
    kind = spec.kind
    if kind == "github_tree":
        from .material_catalog import tree_files
        if not re.fullmatch("[a-f0-9]{40}", data.get("sha","")) or not isinstance(data.get("tree"),list):
            raise ValueError("invalid_tree")
        paths = tree_files(key, data, rest[1])
        return {"repository":key, "tree":data["sha"], "truncated":data.get("truncated",True),
                "files":[{"path":path,"query":"tech: GitHub "+key+" blob "+url.rsplit("/",1)[1]}
                         for path,url in paths]}
    if kind == "github_blob":
        from base64 import b64decode
        from hashlib import sha1
        if (data.get("encoding")!="base64" or data.get("sha")!=rest[0]
                or not isinstance(data.get("content"),str) or not 0 < data.get("size",0) <= 2_000_000):
            raise ValueError("invalid_blob")
        raw = b64decode("".join(data["content"].split()),validate=True)
        git_id = sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw,usedforsecurity=False).hexdigest()
        if len(raw)!=data["size"] or git_id!=rest[0] or b"\0" in raw:
            raise ValueError("invalid_blob")
        return {"repository":key, "blob":git_id, "text":raw.decode("utf8")}
    if kind == "openreview":
        tag = "official_review" if rest[0] == "reviews" else "decision"
        hits = [
            row
            for row in data["notes"]
            if row.get("forum") == key
            and "everyone" in row.get("readers", [])
            and not row.get("ddate")
            and any(i.lower().endswith("/" + tag) for i in row.get("invitations", []))
        ]
        if hits:
            return {"forum": key, "notes": hits, "first_page_only": True}
        raise ValueError("missing_or_mismatched_record")
    if kind in ("pypi", "npm", "docker"):
        meta = data["info"] if kind == "pypi" else data
        norm = lambda x: re.sub("[-_.]+", "-", x.lower()) if kind == "pypi" else x
        if kind == "docker":
            if meta["name"] == rest[0] and meta.get("digest"):
                return data
        elif norm(meta["name"]) == norm(key) and meta["version"] == rest[0]:
            if kind == "npm":
                return {
                    k: meta[k]
                    for k in (
                        "name",
                        "version",
                        "dist",
                        "license",
                        "gitHead",
                        "repository",
                    )
                    if k in meta
                }
            return {
                "name": meta["name"],
                "version": meta["version"],
                "yanked": meta.get("yanked"),
                "urls": data["urls"],
            }
    elif (
        kind == "trial"
        and data["protocolSection"]["identificationModule"]["nctId"] == key
    ):
        section = {
            "results": "resultsSection",
            "protocol": "protocolSection",
            "attachments": "documentSection",
        }[rest[0]]
        if data.get(section):
            return {"nctId": key, section: data[section]}
    elif kind == "ted":
        return next(x for x in data["notices"] if x["publication-number"] == key)
    elif kind == "fda":

        def matches(row):
            values = row
            for part in rest[0].split("."):
                values = values.get(part, {})
            return key in values if isinstance(values, list) else values == key

        hits = [row for row in data["results"] if matches(row)]
        if hits:
            return hits
    elif kind == "azure":
        hits = [
            x
            for x in data["Items"]
            if x["armSkuName"] == key and x["armRegionName"] == rest[0]
        ]
        if hits:
            return {"Items": hits, "has_more": bool(data.get("NextPageLink"))}
    elif (
        kind == "osv"
        and data["id"] == key
        or kind == "fr"
        and data["document_number"] == key
    ):
        return data
    elif kind == "nhtsa":
        return next(x for x in data["Results"] if str(x["VehicleId"]) == key)
    elif kind == "crossref" and data["message"]["DOI"].lower() == key.lower():
        return data["message"]
    elif kind in ("datacite", "osf") and data["data"]["id"].lower() == key.lower():
        return data["data"]
    elif kind == "issue" and str(data["number"]) == rest[0]:
        # GitHub's issues endpoint uses a common number space for issues and PRs.
        pull = "pull_request" in data
        path = "pull" if pull else "issues"
        if (str(data.get("url", "")).casefold() != spec.url.casefold()
                or str(data.get("html_url", "")).casefold() !=
                f"https://github.com/{key}/{path}/{rest[0]}".casefold()
                or (pull and not isinstance(data["pull_request"], dict))):
            raise ValueError("missing_or_mismatched_record")
        return {"record_type": "pull_request" if pull else "issue",
                **{k:v for k,v in data.items() if k != "record_type"}}
    elif kind == "release" and data["tag_name"] == rest[0]:
        return data
    elif (
        kind == "compare"
        and data.get("base_commit")
        and data.get("commits")
        and rest[0] in data["html_url"]
    ):
        return {
            k: data[k]
            for k in (
                "html_url",
                "status",
                "ahead_by",
                "behind_by",
                "total_commits",
                "commits",
                "files",
            )
            if k in data
        }
    raise ValueError("missing_or_mismatched_record")


def decode(spec, raw, mime):
    """The underlying bytes are hashed before projecting a verified record."""
    from bs4 import BeautifulSoup

    from sec_agent.research_foundation.external_sources import StaticHTTPPageFetcher

    if spec.kind == "github_pull_html":
        from datetime import datetime, timezone
        from .official_research import github_public_page
        repo, number = spec.keys
        status, rows = github_public_page(bytes(raw), repo, '#' + number, spec.url,
                                          datetime.now(timezone.utc).date(), False)
        if status != 'ok' or rows[0]['record_type'] != 'pull_request':
            raise ValueError("identity_or_body_unverified")
        return [json.dumps(rows[0], ensure_ascii=False)]
    if spec.mime == "xlsx":
        from sec_agent.research_foundation.spreadsheet_sources import spreadsheet_text

        text = spreadsheet_text(raw)
        if (
            not re.search(r"FIPS\s+" + spec.keys[0] + r"\b", text[:2000], re.IGNORECASE)
            or "errata" not in text[:2000].lower()
        ):
            raise ValueError("identity_or_body_unverified")
        return [text]
    if spec.mime == "json":
        obj = structured(spec, json.loads(raw))
        return [json.dumps(obj, ensure_ascii=False, indent=1)]
    page = StaticHTTPPageFetcher._decode(raw, spec.url, 200, mime, 24_000_000)
    if spec.mime == "pdf":
        if not page.pdf_window or not page.extracted_text:
            raise ValueError("no_pdf_body")
        starts = page.pdf_window.page_starts
        pages = [
            page.extracted_text[start:end]
            for start, end in zip(starts, (*starts[1:], None))
        ]
        if (page.pdf_window.first_page==1 and page.pdf_window.last_page==page.pdf_window.page_count
                and len(pages)==page.pdf_window.page_count):
            from sec_agent.research_foundation.research_capture import downloads,Captures
            bag=downloads.get()
            if isinstance(bag,Captures):
                bag.complete_pdfs.add((spec.url,sha256(raw).hexdigest()))
        text = " ".join(pages[:3])
    elif spec.mime in ("html", "xml"):
        soup = BeautifulSoup(page.html, "xml" if spec.mime == "xml" else "lxml")
        for elem in soup(
            ["script", "style", "noscript", "nav", "footer", "svg", "template"]
        ):
            elem.decompose()
        if spec.kind == "bedrock":
            tables = []
            for table in soup.find_all("table"):
                if not re.search(r"\b[a-z]{2}-[a-z]+-\d\b", table.get_text()):
                    continue
                caption = table.find("caption")
                heading = caption or table.find_previous(["h2", "h3", "h4"])
                lines = [heading.get_text(" ", strip=True) if heading else ""]
                for tr in table.find_all("tr"):
                    fields = []
                    for cell in tr.find_all(["td", "th"]):
                        labels = [
                            i.get("alt") or i.get("aria-label") or ""
                            for i in cell.find_all(["img", "svg"])
                        ]
                        fields.append(
                            " ".join([cell.get_text(" ", strip=True), *labels]).strip()
                            or "[unlabelled]"
                        )
                    lines.append(" | ".join(fields))
                tables.append("\n".join(lines))
            if not tables:
                raise ValueError("identity_or_body_unverified")
            text = "\n\n".join(tables)
        elif spec.kind == "mlperf":
            rows = [r for r in soup.find_all("tr") if spec.keys[1] in r.get_text()]
            if not rows:
                raise ValueError("no_submission_rows")
            text = "\n".join(" | ".join(r.stripped_strings) for r in rows)
        else:
            text = "\n".join(soup.stripped_strings)
        pages = [text]
    else:
        text = page.html
        if re.search(r"<(?:html|!doctype)", text[:2048], re.IGNORECASE):
            raise ValueError("not_plain_text")
        pages = [text]
    needle = spec.keys[-1]
    if spec.kind == "license":
        needle = "license"
    if spec.kind == "diff":
        if not text.startswith("diff --git ") or not re.search(r"(?m)^@@ ", text):
            raise ValueError("no_patch_text")
        return pages
    if spec.kind == "github_html":
        needle = spec.keys[-1]
    if spec.kind == "pmc":
        needle = needle[3:]
    if spec.kind == "cima":
        needle = "FICHA TECNICA"
    compact = lambda s: re.sub("[^a-z0-9]", "", s.lower())
    if spec.kind == "trial_file":
        text = " ".join(pages[:5])
    if len(text) < 100 or compact(needle) not in compact(text):
        raise ValueError("identity_or_body_unverified")
    return pages


async def publisher_pdf(spec,library,reader):
    """Only typed publisher locators can reach the shared transfer worker."""
    import httpx
    from types import SimpleNamespace
    from sec_agent.research_foundation.public_report_downloads import RegulatorFiles
    from sec_agent.research_foundation.public_network import http_options
    url=await asyncio.to_thread(reader.guard.validate,spec.url)
    async def direct(link,*,max_bytes):
        raw,_=await reader._fetch(link,14)
        return raw
    async with httpx.AsyncClient(timeout=15,follow_redirects=False,**http_options()) as client:
        session=SimpleNamespace(receipts=[],report_root=library.report_root,client=client,
                                pending_reports=library.pending_reports,fetch=direct)
        files=RegulatorFiles(session,dict(source='technical_pdf',url=url),library.scope.research_as_of.date())
        raw=await files.fetch(url,[spec.kind,*spec.keys])
    if not raw.startswith(b'%PDF-'):
        raise ValueError('no_pdf_body')
    return raw,'application/pdf'


async def fetch(spec,*,library=None):
    import httpx

    from sec_agent.research_foundation.external_sources import (
        PublicURLGuard,
        StaticHTTPPageFetcher,
    )
    from sec_agent.research_foundation.public_network import http_options

    class Bytes(StaticHTTPPageFetcher):
        @staticmethod
        def _decode(
            body,
            final_url,
            status_code,
            content_type,
            maximum_response_bytes,
            *,
            pdf_page=None,
        ):
            return body, content_type or ""

    guard = PublicURLGuard()
    staged=(spec.mime=='pdf' and getattr(library,'report_root',None)
            and spec.kind in ('fips','device','plos','arxiv','trial_file'))
    async with asyncio.timeout(580 if staged else 16):
        if staged:
            reader=Bytes(guard=guard,maximum_redirects=0,maximum_response_bytes=24_000_000)
            raw,mime=await publisher_pdf(spec,library,reader)
        elif spec.kind == "ted":
            fields = [
                "publication-number",
                "publication-date",
                "buyer-name",
                "buyer-country",
                "notice-title",
                "classification-cpv",
                "result-value-notice",
                "result-value-cur-notice",
                "winner-name",
                "tender-value",
                "tender-value-cur",
            ]
            url = await asyncio.to_thread(guard.validate, spec.url)
            async with (
                httpx.AsyncClient(**http_options()) as client,
                client.stream(
                    "POST",
                    url,
                    follow_redirects=False,
                    json={
                        "query": f'publication-number = "{spec.keys[0]}"',
                        "fields": fields,
                        "limit": 1,
                    },
                ) as resp,
            ):
                resp.raise_for_status()
                raw = bytearray()
                async for chunk in resp.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2_000_000:
                        raise ValueError("notice_too_large")
                raw, mime = bytes(raw), "application/json"
        else:
            # Immutable identifier URLs must not silently redirect to another version.
            raw, mime = await Bytes(
                guard=guard, maximum_redirects=0, maximum_response_bytes=24_000_000
            )._fetch(spec.url, 14)
        if spec.kind == "snapshot_verify":
            return [], sha256(raw).hexdigest()
        pages = await asyncio.to_thread(decode, spec, raw, mime)
        return pages, sha256(raw).hexdigest()
