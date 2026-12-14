"""Read bounded Canadian disclosure records from the FinancialFilings API."""

import asyncio
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import unicodedata

import httpx
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .published_financial_records import _issuer_name


API = 'https://api.financialreports.eu'
DEFAULT_KEY_FILE = '/run/secrets/financialfilings.key'
SEDAR_SOURCE = 138
MAX_PDF_BYTES = 24_000_000
MAX_CANDIDATES = 40
CATALOG_TYPES = {
    'sedar_plus_annual_reports': ('annual report', 'annual report on form 10-k'),
    'sedar_plus_interim_reports': ('interim financial statements/report', 'interim financial report'),
    'sedar_plus_annual_financial_statements': ('audited annual financial statements',),
}
SOURCES = set(CATALOG_TYPES)
SNAPSHOT = re.compile(r'financialfilings:([1-9][0-9]{0,14}):([a-f0-9]{64})')
CDN_PDF = re.compile(r'https://cdn\.financialreports\.eu/financialreports/media/filings/'
                     r'[0-9]+/[0-9]{4}/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.pdf', re.I)
MISSING_ARCHIVE = 'authorized_distribution_access_required'
COMPANY_SUFFIX = re.compile(r'\s+(?:incorporated|inc|limited|ltd|corporation|corp|company|co)\.?$', re.I)
MONTHS = ('January|February|March|April|May|June|July|August|September|October|November|December')
DATE_PATTERN = rf'(?:{MONTHS})\s+\d{{1,2}},?\s+20\d{{2}}|\d{{1,2}}\s+(?:{MONTHS})\s+20\d{{2}}|20\d{{2}}-\d{{2}}-\d{{2}}'
REPORT_END = re.compile(rf'\b(?:years?|months?|quarters?|periods?)\s+ended\s+({DATE_PATTERN})\b', re.I)
ANNUAL_TITLE = re.compile(r'\bannual report\b', re.I)
ANNUAL_SECTION = re.compile(r"management[’']s discussion(?:\s+and\s+analysis)?|auditor[’']s report", re.I)
ANNUAL_END = re.compile(rf'\byears?\s+ended\s+({DATE_PATTERN})\b', re.I)


def _company_key(name):
    return _issuer_name(COMPANY_SUFFIX.sub('', name.strip()))


def _rows(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
        raise TypeError('Unexpected FinancialFilings collection')
    if any(not isinstance(row, dict) for row in payload['results']):
        raise TypeError('Unexpected FinancialFilings record')
    return payload['results']


def _label(value):
    return ' '.join(value.casefold().replace('–', '-').replace('—', '-').split()).removesuffix('.pdf')


def _document_type(row, source, version):
    title = _label(row.get('title') or '')
    source_type = _label(row.get('source_filing_type') or '')
    if source_type and source_type != title:
        return None
    suffix = ' (amended)' if version == 'amended' else ''
    for rank, label in enumerate(CATALOG_TYPES[source]):
        if title == f'{label}{suffix} - english':
            return rank
    return None


def _pdf_date(value):
    value = value.replace(',', '')
    for fmt in ('%B %d %Y', '%d %B %Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _read_pdf(raw, issuer, end, *, page, annual_cover=False):
    if not raw.startswith(b'%PDF-'):
        return 'filing_pdf_not_readable', None
    try:
        pdf = PdfReader(BytesIO(raw))
        if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 2000:
            return 'filing_pdf_not_readable', None
        page_count = len(pdf.pages)
        if page is not None and page > page_count:
            return 'filing_pdf_page_outside_document', None

        issuer_page = None
        evidence_page = None
        cover = False
        leading_pages = {}
        words = re.findall(r'[^\W_]+', COMPANY_SUFFIX.sub('', issuer.strip()), re.UNICODE)
        issuer_pattern = re.compile(r'\b' + r'[\W_]+'.join(map(re.escape, words)) + r'\b', re.I)
        for index in range(1, min(page_count, 48 if annual_cover else 16) + 1):
            body = (pdf.pages[index - 1].extract_text() or '').strip()
            if len(body) > 80_000:
                return 'filing_pdf_not_readable', None
            leading_pages[index] = body
            normalized = ' '.join(unicodedata.normalize('NFKC', body).split())
            if annual_cover:
                if index <= 2 and ANNUAL_TITLE.search(normalized):
                    cover = True
                if index == 2 and not cover:
                    return 'filing_pdf_annual_cover_unconfirmed', None
            if issuer_page is None and words and issuer_pattern.search(normalized):
                issuer_page = index
            report_end = (ANNUAL_END.search(normalized) if ANNUAL_SECTION.search(normalized[:650]) else None
                          ) if annual_cover else REPORT_END.search(normalized)
            if report_end and evidence_page is None:
                if _pdf_date(report_end[1]) != end:
                    return 'filing_pdf_period_unconfirmed', None
                evidence_page = index
            if issuer_page and evidence_page:
                break
        if annual_cover and not cover:
            return 'filing_pdf_annual_cover_unconfirmed', None
        if not issuer_page:
            return 'filing_pdf_issuer_unconfirmed', None
        if not evidence_page:
            return 'filing_pdf_period_unconfirmed', None

        selected = page or evidence_page
        passage = leading_pages.get(selected)
        if passage is None:
            passage = (pdf.pages[selected - 1].extract_text() or '').strip()
        if not passage or len(passage) > 80_000:
            return 'filing_pdf_page_not_readable', None
        return 'ok', (selected, page_count, passage[:7000], issuer_page, evidence_page)
    except (PdfReadError, ValueError, IndexError, RecursionError):
        return 'filing_pdf_not_readable', None


def _key():
    path = Path(os.environ.get('FIN_FINANCIALFILINGS_KEY_FILE', DEFAULT_KEY_FILE))
    try:
        with path.open(encoding='utf-8') as key_file:
            value = key_file.read(513).strip()
    except OSError:
        return None
    return value if re.fullmatch(r'[!-~]{12,512}', value) else None


async def _filings(session, headers, company, end, cutoff, source, version):
    params = {'company': company, 'source': SEDAR_SOURCE, 'view': 'full', 'page_size': MAX_CANDIDATES}
    exact = await session.json(f'{API}/filings/', params={**params, 'period_ending_date': end.isoformat()},
                               headers=headers, max_bytes=500_000)
    rows = _rows(exact)
    if exact.get('next'):
        return None
    if version == 'amended' and not any(_document_type(row, source, version) is not None for row in rows):
        # Some older amendments lack report-period metadata. Limit discovery to nearby
        # filings and require the PDF itself to confirm the requested reporting date.
        nearby = await session.json(f'{API}/filings/', params={**params,
            'search': 'amended', 'release_datetime_from': f'{end}T00:00:00Z',
            'release_datetime_to': f'{min(cutoff, end + timedelta(days=183))}T23:59:59Z'},
            headers=headers, max_bytes=500_000)
        rows = [row for row in _rows(nearby) if row.get('period_ending_date') is None]
        if nearby.get('next'):
            return None
    return rows


async def read_canadian_disclosure(session, source, identifier, period, cutoff, *, version='', page=None):
    end = date.fromisoformat(period)
    if (not identifier or version not in {'', 'original', 'amended', 'latest'}
            or end > cutoff or (page is not None and page < 1)):
        raise ValueError('Use a Canadian issuer, exact ISO report end, optional version and positive PDF page.')
    if version == 'latest':
        return 'filing_version_unconfirmed', []
    key = _key()
    if not key:
        return MISSING_ARCHIVE, []
    headers = {'X-API-Key': key}
    snapshot = SNAPSHOT.fullmatch(identifier)
    try:
        if snapshot:
            row = await session.json(f'{API}/filings/{snapshot[1]}/', headers=headers, max_bytes=128_000)
            if str(row.get('id')) != snapshot[1]:
                return 'filing_identity_unconfirmed', []
            company = row.get('company') or {}
            rows = [row]
        else:
            if not _company_key(identifier) or re.fullmatch(r'[a-f0-9]{64}|\d{9}', identifier):
                return 'canadian_issuer_not_found', []
            companies = await session.json(f'{API}/companies/', params={'search': identifier, 'page_size': 30},
                                           headers=headers, max_bytes=128_000)
            matches = [row for row in _rows(companies) if row.get('country_code') == 'CA'
                       and _company_key(row.get('name') or '') == _company_key(identifier)]
            if companies.get('next') or len(matches) > 1:
                return 'canadian_issuer_ambiguous', []
            if not matches:
                return 'canadian_issuer_not_found', []
            [company] = matches
            rows = await _filings(session, headers, company['id'], end, cutoff, source, version)
            if rows is None:
                return 'filing_coverage_unconfirmed', []
    except httpx.HTTPStatusError as exc:
        status = {401: 'financialfilings_authentication_failed', 402: 'financialfilings_quota_unavailable',
                  403: 'financialfilings_access_restricted', 429: 'financialfilings_rate_limited'}.get(exc.response.status_code)
        if status:
            return status, []
        raise

    candidates = []
    for row in rows:
        listed_end = row.get('period_ending_date')
        listed_company = row.get('company') or {}
        if (listed_company.get('id') != company['id'] or listed_company.get('country_code') != 'CA'
                or (row.get('source') or {}).get('id') != SEDAR_SOURCE):
            continue
        if listed_end != period and not (version == 'amended' and listed_end is None):
            continue
        rank = _document_type(row, source, version)
        released = row.get('release_datetime')
        if rank is None or not released or not row.get('source_filing_id'):
            continue
        released_on = datetime.fromisoformat(released).date()
        if not end <= released_on <= cutoff:
            continue
        if listed_end is None and released_on > end + timedelta(days=183):
            continue
        candidates.append((rank, row))
    if not candidates:
        return 'no_matching_sedar_filing_from_provider', []
    best = min(rank for rank, _ in candidates)
    eligible = [row for rank, row in candidates if rank == best]
    if len(eligible) != 1:
        return 'filing_identity_ambiguous', []
    [row] = eligible
    url = row.get('document') or ''
    size = row.get('file_size')
    if not CDN_PDF.fullmatch(url) or (size is not None and not 0 < size <= MAX_PDF_BYTES):
        return 'filing_pdf_locator_unavailable', []
    raw = await session.fetch(url, max_bytes=MAX_PDF_BYTES)
    digest = sha256(raw).hexdigest()
    if snapshot and snapshot[2] != digest:
        return 'filing_snapshot_changed', []
    if size is not None and size != len(raw):
        return 'filing_pdf_size_mismatch', []
    issuer = company['name']
    status, result = await asyncio.to_thread(_read_pdf, raw, issuer, end, page=page)
    if result is None:
        return status, []
    selected, page_count, passage, issuer_page, period_page = result
    document_id = f'FINANCIALFILINGS::{row["id"]}::{digest}'
    passage_hash = sha256(passage.encode()).hexdigest()
    return 'ok', [{
        'record_role': 'sedar_filing_pdf_from_financialfilings', 'result_state': 'source_bound_passage',
        'document_id': document_id, 'passage_id': f'PASSAGE::{document_id}::{selected}::{passage_hash[:16]}',
        'passage': passage, 'source_url': url, 'title': row['title'], 'content_sha256': passage_hash,
        'source_locator': {'source_url': url, 'document_id': document_id, 'character_start': 0,
                           'character_end': len(passage), 'evidence_pdf_page': selected, 'content_sha256': passage_hash},
        'issuer_name': issuer, 'report_period_end': period, 'reported_release_datetime': row['release_datetime'],
        'provider': 'FinancialFilings', 'provider_filing_id': row['id'], 'provider_source_filing_id': row['source_filing_id'],
        'provider_report_period_end': row.get('period_ending_date'), 'official_public_document_id': None,
        'filing_number': None, 'filing_number_status': 'unverified', 'document_identity_verified': False,
        'regulator_document_identity_status': 'not_exposed_by_provider',
        'document_version': 'amended_provider_catalog_type' if version == 'amended' else 'original_provider_catalog_type',
        'version_basis': 'FinancialFilings SEDAR+ catalog label', 'revision_history_complete': False,
        'original_sha256': digest, 'page_count': page_count, 'page': selected,
        'pdf_issuer_evidence_page': issuer_page, 'pdf_report_period_evidence_page': period_page,
        'source_role': 'external_public_source_unverified', 'source_read_method': 'financialfilings_pdf',
        'access_scope': 'pdf_original_page_window', 'writer_citable': True, 'numeric_fact_authority': False,
        'readback': {'tool': 'query_official_research_data', 'arguments': {'source': source,
            'identifier': f'financialfilings:{row["id"]}:{digest}', 'period': period,
            'query': version or 'original', 'page': selected}},
    }]
