"""Find same-day shareholder annual reports in the SEC EDGAR archives."""

import asyncio
from datetime import date, timedelta
from hashlib import sha256
import json
import re

from connectors.sec_edgar_connector import SecEdgarConnector

from .financialfilings_canada import ANNUAL_TITLE, MAX_PDF_BYTES, _company_key, _read_pdf
from .sec_financial_records import filing_package, submissions


SNAPSHOT = re.compile(r'secannual:([a-f0-9]{64}):(.+)')
ANNUAL_FORMS = {'40-F', '40-F/A', '6-K'}
SEC_REPORT_LIMIT = 12


async def _issuer_cik(fetch, issuer):
    tickers = json.loads(await fetch(SecEdgarConnector.COMPANY_TICKERS_URL, max_bytes=4_000_000))
    key = _company_key(issuer)
    matches = {int(row['cik_str']) for row in tickers.values()
               if key and key == _company_key(re.sub(r'\s+/CAN/\s*$', '', row['title'], flags=re.I))}
    if len(matches) != 1:
        return None
    [cik] = matches
    return str(cik).zfill(10)


async def read_sec_annual_report(fetch, identifier, period, cutoff, *, page=None, anchor=None):
    end = date.fromisoformat(period)
    if end > cutoff or (page is not None and page < 1):
        raise ValueError('Use a report period at or before the cutoff and a positive page')
    cik = await _issuer_cik(fetch, identifier)
    if not cik:
        return 'sec_issuer_unresolved_or_ambiguous', []
    status, filings = await submissions(fetch, cik, ANNUAL_FORMS, '', '', cutoff,
        filing_window=(end, min(cutoff, end + timedelta(days=183))))
    if status != 'ok':
        return status, []
    annual_forms = [row for row in filings if row['report_date'] == period and row['form'] != '6-K']
    originals = [row for row in annual_forms if row['form'] == '40-F']
    if len(originals) != 1:
        return 'sec_original_filing_unconfirmed', []
    [original] = originals
    notices = [row for row in filings if row['form'] == '6-K' and row['filing_date'] == original['filing_date']]
    if not 1 <= len(notices) <= SEC_REPORT_LIMIT:
        return 'sec_same_day_exhibits_unconfirmed', []

    candidates = []
    for row in notices:
        package, _ = await filing_package(fetch, cik, row)
        exhibits = [doc for doc in package['documents'] if doc['document_type'].startswith('EX-')
                    and doc['source_url'].casefold().endswith('.pdf')]
        for doc in exhibits:
            if ANNUAL_TITLE.search(doc['description']) or len(exhibits) == 1:
                candidates.append((doc, package))
    if not 1 <= len(candidates) <= SEC_REPORT_LIMIT:
        return 'sec_report_attachment_unconfirmed', []

    verified = {}
    for doc, package in candidates:
        url = doc['source_url']
        raw = await fetch(url, max_bytes=MAX_PDF_BYTES)
        digest = sha256(raw).hexdigest()
        version_id = sha256(f'{url}\n{digest}'.encode()).hexdigest()
        if anchor and anchor != version_id:
            continue
        status, proof = await asyncio.to_thread(_read_pdf, raw, identifier, end, page=page, annual_cover=True)
        if proof:
            verified.setdefault(digest, (doc, package, version_id, proof))
    if len(verified) != 1:
        return ('sec_snapshot_unavailable' if anchor else 'sec_annual_report_pdf_unconfirmed'), []

    [digest] = verified
    doc, package, version_id, (selected, page_count, body, issuer_page, period_page) = verified[digest]
    url = doc['source_url']
    document_id = f'SEC_ANNUAL_REPORT::{version_id}'
    content_hash = sha256(body.encode()).hexdigest()
    amendments = [{'sec_accession': row['accession'], 'filing_date': row['filing_date'],
                   'source_url': SecEdgarConnector._build_filing_url(cik, row['accession'],
                                                                     f"{row['accession']}-index.htm")}
                  for row in annual_forms if row['form'] == '40-F/A' and row['filing_date'] >= original['filing_date']]
    return 'ok', [{
        'record_role': 'issuer_annual_report_sec_exhibit', 'result_state': 'source_bound_passage',
        'title': 'Annual Report (SEC EDGAR exhibit)', 'issuer_name': identifier, 'report_period_end': period,
        'document_id': document_id, 'source_url': url, 'passage': body, 'content_sha256': content_hash,
        'passage_id': f'PASSAGE::{document_id}::{selected}::{content_hash[:16]}',
        'source_locator': {'source_url': url, 'document_id': document_id, 'character_start': 0,
                           'character_end': len(body), 'evidence_pdf_page': selected, 'content_sha256': content_hash},
        'source_authority': 'SEC EDGAR', 'sec_cik': cik, 'sec_exhibit_accession': package['accession'],
        'sec_exhibit_type': doc['document_type'], 'sec_exhibit_filing_date': package['filing_date'],
        'sec_exhibit_index_url': package['filing_index_url'],
        'sec_original_40f_accession': original['accession'], 'sec_40f_amendments_observed': amendments,
        'document_version': 'original_sec_exhibit', 'revision_history_complete': False,
        'official_public_document_id': None, 'filing_number': None, 'filing_number_status': 'unverified',
        'original_sha256': digest, 'page_count': page_count, 'page': selected, 'pdf_issuer_evidence_page': issuer_page,
        'pdf_report_period_evidence_page': period_page, 'access_scope': 'pdf_original_page_window',
        'source_role': 'external_public_source_unverified', 'source_read_method': 'sec_filed_annual_report_pdf',
        'writer_citable': True, 'numeric_fact_authority': False,
        'readback': {'tool': 'query_official_research_data', 'arguments': {'source': 'sedar_plus_annual_reports',
            'identifier': f'secannual:{version_id}:{identifier}', 'period': period, 'query': 'original', 'page': selected}},
    }]
