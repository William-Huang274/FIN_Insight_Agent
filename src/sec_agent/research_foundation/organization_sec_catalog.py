"""Release-pinned SEC registration for original document navigation."""
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path

from retrieval.sec_document_registration import iso_date, verified_registration

from .organization_execution_access import OrganizationSourceStorageUnavailable


@lru_cache(maxsize=4)
def _load(path, expected):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("sec_catalog_digest_mismatch")
    value = json.loads(raw)
    if value["schema"] != "organization-sec-catalog.v1":
        raise ValueError("sec_catalog_schema_mismatch")
    return value


def registration_for(manifest):
    path = os.getenv("FINSIGHT_ORGANIZATION_SEC_CATALOG")
    contract = manifest.get("retrieval_index")
    if not path or not contract:
        return {}
    try:
        value = _load(path, os.environ["FINSIGHT_ORGANIZATION_SEC_CATALOG_SHA256"])
        if value["release_id"] != contract["release_id"]:
            return {}
        if (value["index_digest"] != contract["index_digest"] or
                value["organization_id"] != manifest["organization_id"]):
            raise ValueError("sec_catalog_release_mismatch")
        return value["documents"]
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise OrganizationSourceStorageUnavailable("sec_catalog_must_match_published_release") from error


def enrich(metadata, item, records, *, original_url):
    """Keep retrieval metadata separate from the saved capture and vector proof."""
    row = records.get(item["resource_id"])
    if row is None:
        return metadata
    registration = verified_registration(row["registration"], original_url)
    if row["ref"] != item["ref"] or not registration:
        raise OrganizationSourceStorageUnavailable("sec_catalog_source_binding_mismatch")
    revised = dict(metadata)
    if revised.get('evidence_role') == 'discovery_metadata_only':
        raise OrganizationSourceStorageUnavailable('sec_catalog_cannot_promote_discovery_metadata')
    revised["registrant_cik"] = registration["cik"]
    revised["issuer_id"] = revised.get("issuer_id") or registration["cik"]
    revised["company_name"] = row["company_name"]
    # The published registration attests the issuer. Reuse the SEC directory's
    # legal-suffix normalization for names such as "Microsoft Corporation".
    # These exact aliases may still return several issuers; never pick one here.
    from .company_disclosures import issuer_names
    stems = {name for name in issuer_names(row["company_name"]) if len(name) >= 3}
    revised["issuer_aliases"] = sorted(stems.union(row["aliases"]))
    revised["original_filing_key"] = registration["url"]
    revised["sec_accession"] = registration["accession"]
    revised["sec_document_role"] = registration["role"]
    revised["sec_parent_form"] = registration["parent_form"]
    revised["sec_parent_report_date"] = iso_date(registration["parent_report_date"])
    conflicts = set(revised.get('registration_conflicts', ()))
    for field, value in (
        ("form", registration["form"]),
        ("period_end", iso_date(registration["period_end"])),
    ):
        if field in conflicts:
            continue
        known = revised.get(field)
        if known is None:
            revised[field] = value
        elif value is not None and known != value:
            revised[field] = None
            conflicts.add(field)
    if conflicts:
        revised['registration_conflicts'] = sorted(conflicts)
    if row.get("fiscal_year") and revised["period_end"] and revised["form"] == registration["form"]:
        revised["fiscal_year"] = row["fiscal_year"]
    return revised
