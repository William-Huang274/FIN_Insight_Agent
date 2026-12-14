"""Read SEDAR+ annual-report originals captured and verified by the operator."""

import asyncio
from datetime import date
from hashlib import sha256
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from pypdf.errors import PdfReadError

from .external_sources import ExternalSourceError, StaticHTTPPageFetcher
from .published_financial_records import _issuer_name


SEDAR_TERMS = 'https://systems.securities-administrators.ca/terms-of-use/'
SEDAR_SERVICE = 'https://www.securities-administrators.ca/about/contact-us/'
SEDAR_DOCUMENT = 'https://www.sedarplus.ca/csa-party/records/document.html?id='
ARCHIVE_PATH = '/mnt/finsight-sedar-verified'
MAX_PDF_BYTES = 24_000_000
HexDigest = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]


class VerifiedReport(BaseModel):
    model_config = ConfigDict(extra='forbid')

    document_id: HexDigest
    issuer_name: str = Field(min_length=1, max_length=185)
    issuer_profile_number: str = Field(pattern=r'^\d{9}$')
    issuer_aliases: list[str] = Field(default_factory=list, max_length=12)
    report_period_end: date
    submitted_at: AwareDatetime
    verified_on: date
    document_type: Literal['Annual report - English', 'Annual report (amended) - English']
    pdf_sha256: HexDigest
    evidence_page: int = Field(ge=1, le=2000)

    def is_amended(self):
        return self.document_type == 'Annual report (amended) - English'

    def matches(self, identifier):
        if identifier in (self.issuer_profile_number, self.document_id):
            return True
        return _issuer_name(identifier) in {
            _issuer_name(name) for name in [self.issuer_name, *self.issuer_aliases] if _issuer_name(name)
        }


class VerifiedArchive(BaseModel):
    model_config = ConfigDict(extra='forbid')

    schema_version: Literal[1]
    reports: list[VerifiedReport] = Field(max_length=1000)


def _read_verified_copy(root, report, page):
    pdf = root / f'{report.document_id}.pdf'
    if pdf.is_symlink():
        return 'verified_original_unavailable', []
    try:
        with pdf.open('rb') as stream:
            raw = stream.read(MAX_PDF_BYTES + 1)
    except OSError:
        return 'verified_original_unavailable', []
    if len(raw) > MAX_PDF_BYTES or sha256(raw).hexdigest() != report.pdf_sha256 or not raw.startswith(b'%PDF-'):
        return 'verified_original_digest_mismatch', []

    source_url = SEDAR_DOCUMENT + report.document_id
    try:
        original = StaticHTTPPageFetcher._decode(raw, source_url, 200, 'application/pdf', 80_000, pdf_page=page)
    except ExternalSourceError as exc:
        if str(exc) == 'capture_pdf_page_outside_document':
            return 'verified_original_page_outside_document', []
        return 'verified_original_not_readable', []
    except (PdfReadError, ValueError, IndexError):
        return 'verified_original_not_readable', []

    if not original.extracted_text:
        return 'verified_original_page_has_no_text', []
    passage = original.extracted_text[:7000]
    digest = sha256(passage.encode()).hexdigest()
    document_id = f'SEDAR_PLUS::{report.document_id}'
    readback = {
        'source': 'sedar_plus_annual_reports', 'identifier': report.document_id,
        'period': report.report_period_end.isoformat(), 'page': page,
        'query': 'amended' if report.is_amended() else 'original',
    }
    return 'ok', [{
        'record_role': 'official_annual_report_original',
        'result_state': 'source_bound_passage',
        'document_id': document_id,
        'passage_id': f'PASSAGE::{document_id}::{page}::{digest[:16]}',
        'passage': passage,
        'content_sha256': digest,
        'source_locator': {'source_url': source_url, 'document_id': document_id,
                           'character_start': 0, 'character_end': len(passage),
                           'evidence_pdf_page': page, 'content_sha256': digest,
                           'pdf_window': original.pdf_window.model_dump(mode='json', exclude={'page_starts'})},
        'title': report.document_type,
        'source_url': source_url,
        'official_public_document_id': report.document_id,
        'issuer_name': report.issuer_name,
        'issuer_profile_number': report.issuer_profile_number,
        'report_period_end': report.report_period_end.isoformat(),
        'submitted_at': report.submitted_at.isoformat(),
        'archive_verified_on': report.verified_on.isoformat(),
        'filing_number': None,
        'filing_number_status': 'unverified',
        'submission_number': None,
        'document_version': 'amended_catalog_type' if report.is_amended() else 'original_catalog_type',
        'revision_history_complete': False,
        'document_identity_verified': True,
        'original_read_method': 'verified_sedar_archive_pdf',
        'original_sha256': report.pdf_sha256,
        'page_count': original.pdf_window.page_count,
        'page': page,
        'source_role': 'external_public_source_unverified',
        'source_read_method': 'verified_sedar_archive_pdf',
        'access_scope': 'pdf_original_page_window',
        'writer_citable': True,
        'numeric_fact_authority': False,
        'readback': {'tool': 'query_official_research_data', 'arguments': readback},
    }]


async def sedar_annual_reports(identifier, period, cutoff, *, version='', page=None):
    end = date.fromisoformat(period)
    if not identifier or version not in {'', 'original', 'amended', 'latest'} or (page is not None and page < 1):
        raise ValueError('Provide a Canadian issuer, ISO report end, optional version and positive PDF page.')
    if end > cutoff:
        raise ValueError('Report period is after the research cutoff')
    if version == 'latest':
        return 'filing_version_unconfirmed', []

    root = Path(os.environ.get('FIN_SEDAR_VERIFIED_REPORTS_DIR', ARCHIVE_PATH))
    try:
        with (root / 'manifest.json').open('rb') as stream:
            archive = VerifiedArchive.model_validate_json(stream.read(1_000_001))
    except FileNotFoundError:
        archive = VerifiedArchive(schema_version=1, reports=[])
    except (OSError, ValueError):
        return 'verified_archive_invalid', []

    matches = [report for report in archive.reports if report.report_period_end == end
               and report.matches(identifier) and report.is_amended() == (version == 'amended')]
    if not matches:
        return 'authorized_distribution_access_required', [{
            'record_role': 'regulator_access_requirement', 'issuer_name': identifier,
            'report_period_end': end.isoformat(), 'source_url': SEDAR_SERVICE,
            'public_site_terms_url': SEDAR_TERMS,
            'detail': 'No matching verified SEDAR+ archive copy. Use authorized distribution for automated filing access.',
        }]
    eligible = [report for report in matches if end <= report.submitted_at.date() <= report.verified_on <= cutoff]
    if not eligible:
        return 'historical_vintage_unverified', []
    if len(eligible) != 1:
        return 'filing_identity_ambiguous', []
    [report] = eligible
    return await asyncio.to_thread(_read_verified_copy, root, report, page or report.evidence_page)
