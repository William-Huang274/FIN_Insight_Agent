"""Explicit source metadata constraints, separate from graph counterparties.

Only original metadata is consumed. Titles, publication dates and parent filing
forms cannot silently stand in for issuer, fiscal period or exhibit identity.
"""
from collections import defaultdict
from datetime import date
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OrganizationSourceFilter(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    issuer_id: str | None = Field(default=None, min_length=1, max_length=200)
    company_name: str | None = Field(default=None, min_length=1, max_length=300)
    form: str | None = Field(default=None, min_length=1, max_length=40)
    period_end: date | None = None

    @field_validator('period_end', mode='before')
    @classmethod
    def exact_date(cls, value):
        if value is None or type(value) is date:
            return value
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError('organization_period_end_requires_iso_date')
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError('organization_period_end_requires_iso_date')
        return parsed

    @field_validator('issuer_id', 'company_name', 'form')
    @classmethod
    def normalize(cls, value, info):
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError('organization_filter_value_empty')
        return value.upper() if info.field_name == 'form' else value

    @model_validator(mode='after')
    def nonempty(self):
        if all(v is None for v in self.model_dump().values()):
            raise ValueError('organization_filter_requires_constraint')
        return self


class OrganizationSourceFilterReceipt(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    filter: OrganizationSourceFilter
    scope_sources: int = Field(ge=0)
    matched_sources: int = Field(ge=0)
    unknown_sources: int = Field(ge=0)
    mismatched_sources: int = Field(ge=0)
    metadata_missing_is_not_source_absence: Literal[True] = True
    metadata_policy: Literal['original.v1', 'sec_cover.v2'] = 'original.v1'


def original_source_metadata(bundle):
    """A small descriptor derived from the already verified source bundle."""
    metadata = json.loads(bundle['source']['metadata']) if bundle else {}
    def text(key):
        value = metadata.get(key)
        return value.strip() if isinstance(value, str) and value.strip() else None
    period = text('period_end')
    try:
        normalized = date.fromisoformat(period).isoformat() if period and len(period) == 10 else None
        period = period if normalized == period else None
    except ValueError:
        period = None
    form = text('form')
    result = {'issuer_id': text('entity_id'), 'company_name': text('company'),
              'form': form.upper() if form else None, 'period_end': period}
    if bundle and metadata.get('evidence_role') != 'discovery_metadata_only':
        from retrieval.sec_document_registration import iso_date, verified_registration
        registration = verified_registration(metadata.get('sec_document_registration'), bundle['source'].get('url'))
        if registration:
            result['registrant_cik'] = registration['cik']
            conflicts = []
            for field, value in (('form', registration['form']), ('period_end', iso_date(registration['period_end']))):
                known = result[field]
                result[field] = value if known is None or known == value else None
                if known is not None and known != value:
                    conflicts.append(field)
            if conflicts:
                result['registration_conflicts'] = conflicts
    return result


def source_metadata_details(bundle):
    """Resolve only an explicit original cover, retaining conflicts as unknown."""
    descriptor = original_source_metadata(bundle)
    proof = None
    if bundle:
        from .sec_cover_metadata import cover_form, calendar_annual_year
        from retrieval.filing_document_identity import original_filing_key
        if key := original_filing_key(bundle['source'].get('url')):
            descriptor['original_filing_key'] = key
        metadata = json.loads(bundle['source']['metadata'])
        # A discovery catalogue is a known evidence role, not an unknown
        # filing form. Keep this original marker; never infer it from a title
        # or from absence of an article body in an arbitrary document.
        if metadata.get('evidence_role') == 'discovery_metadata_only':
            descriptor['evidence_role'] = 'discovery_metadata_only'
        evidence = cover_form(bundle, metadata)
        if evidence:
            previous = descriptor['form']
            conflict = 'form' in descriptor.get('registration_conflicts', ()) or (
                previous is not None and previous != evidence['form'])
            descriptor['form'] = None if conflict else evidence['form']
            proof = {**evidence, 'metadata_form': previous,
                'status': 'conflict' if conflict else 'confirmed' if previous else 'recovered'}
            annual = calendar_annual_year(bundle, descriptor, evidence)
            if annual is not None:
                descriptor['calendar_annual_year'] = annual['year']
                proof['calendar_annual_year'] = annual
    return descriptor, proof


def source_metadata(bundle):
    return source_metadata_details(bundle)[0]


def select_documents(metadata, constraint):
    """Conjunction over exact original fields; unknown stays explicitly unknown."""
    wanted = constraint.model_dump(mode='json', exclude_none=True)
    matches, unknown = set(), 0
    for document, actual in metadata.items():
        known = {key: actual[key] for key in wanted if actual.get(key) is not None}
        if 'issuer_id' in wanted and actual.get('registrant_cik'):
            from retrieval.sec_document_registration import cik
            if normalized := cik(wanted['issuer_id']):
                known['issuer_id'] = actual['registrant_cik']
                comparable = {**wanted, 'issuer_id': normalized}
            else:
                comparable = wanted
        else:
            comparable = wanted
        if 'company_name' in wanted and actual.get('registrant_cik'):
            aliases = {alias.casefold() for alias in actual.get('issuer_aliases', ())}
            if wanted['company_name'].casefold() in aliases:
                known['company_name'] = wanted['company_name']
        if any((value.casefold() if key == 'company_name' else value) !=
               (comparable[key].casefold() if key == 'company_name' else comparable[key])
               for key, value in known.items()):
            continue
        if len(known) < len(wanted):
            unknown += 1
            continue
        matches.add(document)
    return matches, {'filter': wanted, 'scope_sources': len(metadata),
                     'matched_sources': len(matches), 'unknown_sources': unknown,
                     'mismatched_sources': len(metadata) - len(matches) - unknown,
                     'metadata_missing_is_not_source_absence': True}


def filter_notice(receipt, *, exact_document=None):
    conflict = ''
    if exact_document and receipt['mismatched_sources']:
        conflict = (' The selected document_id conflicts with the supplied filing filters. '
                    'Check the document and filters before searching again.')
    return (conflict + ' Organization source filter: ' + json.dumps(receipt, ensure_ascii=False, sort_keys=True)
            + '. Unknown metadata is excluded, not evidence that the requested disclosure does not exist.')


def company_catalog_coverage(metadata, constraint, targets, *, published, include_summary):
    """Describe verified calendar/form pairs inside the bound catalog."""
    fields = {'issuer_id', 'company_name'}
    company = constraint.model_dump(include=fields, exclude_none=True)
    if not company:
        return None, {}
    company_docs, _ = select_documents(metadata, OrganizationSourceFilter(**company))
    company_rows = {doc: metadata[doc] for doc in company_docs}
    registrants = {r['registrant_cik'] for r in company_rows.values() if r.get('registrant_cik')}
    possible_ids = registrants or {r['issuer_id'] for r in company_rows.values() if r.get('issuer_id')}
    if not published:
        status = 'catalog_metadata_unavailable'
    elif not company_rows:
        status = 'company_not_verified_in_catalog'
    elif len(possible_ids) > 1:
        status = 'ambiguous_company'
    else:
        status = 'company_matched'
    coverage = {'company_status': status}
    if len(registrants) == 1:
        coverage['registrant_cik'] = next(iter(registrants))
    if status == 'ambiguous_company':
        coverage['matching_issuer_count'] = len(possible_ids)

    forms_at_date, dates_by_form = defaultdict(set), defaultdict(set)
    for row in company_rows.values():
        period, form = row.get('period_end'), row.get('form')
        if period and form:
            forms_at_date[period].add(form)
            dates_by_form[form].add(period)
    if include_summary and status == 'company_matched':
        names = sorted(dates_by_form, key=lambda form: (form not in {'10-K','10-Q','8-K','20-F','6-K'}, form))
        coverage['forms_by_period'] = [{'form': form,
            'recent_report_ends': sorted(dates_by_form[form], reverse=True)[:4],
            'distinct_report_ends': len(dates_by_form[form])} for form in names[:6]]
        if len(names) > 6:
            coverage['additional_form_count'] = len(names)-6

    explicit = constraint.model_dump(include={'form','period_end'}, exclude_none=True, mode='json')
    sought = [target.model_dump(mode='json') for target in targets] or ([explicit] if explicit else [])
    matches_by_target = {}
    if sought:
        coverage['targets'] = []
    for index, target in enumerate(sought, 1):
        period = target.get('report_end', target.get('period_end'))
        form = target.get('form')
        wanted = OrganizationSourceFilter(form=form, period_end=period)
        matched, filter_receipt = select_documents(company_rows, wanted)
        result = {'target': index, **wanted.model_dump(exclude_none=True, mode='json')}
        if status != 'company_matched':
            result['status'] = status
        elif matched:
            result.update(status='available', records=len(matched))
        elif period and not any(row.get('period_end') == period for row in company_rows.values()):
            result['status'] = 'no_verified_report_period'
        elif period:
            result.update(status='no_verified_form_for_period',
                          verified_forms_at_period=sorted(forms_at_date[period])[:6])
        else:
            result['status'] = 'no_verified_form'
        if filter_receipt['unknown_sources']:
            result['unverified_candidate_records'] = filter_receipt['unknown_sources']
        if matched:
            matches_by_target[index] = matched
        coverage['targets'].append(result)
    return coverage, matches_by_target
