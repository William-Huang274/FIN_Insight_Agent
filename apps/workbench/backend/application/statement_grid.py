"""Bounded, revision-preserving projection for the interactive financial table."""
from contextlib import closing
import sqlite3

from fastapi import HTTPException, Response

from sec_agent.research_foundation import industry_data, statement_database


# Row identity, reporting currency and the original filing stay attached even
# when two successive filings have identical values and display labels.
_FIELDS = ("id", "entity_id", "source_id", "accession", "taxonomy", "concept",
           "period_start", "period_end", "fiscal_period", "fiscal_year", "form",
           "filed_at", "label", "display_label", "unit", "value", "revision_basis",
           "account_path", "account_labels", "economic_account_path", "comparison_status")
_PAYLOAD = ("source_sha256", "locator", "context_id", "filing_url")


def _point(row, ends, account):
    result = {k: row[k] for k in _FIELDS if k in row}
    report_end = ends.get(row['accession'])
    if report_end:
        result['report_end'] = report_end
    payload = row.get('payload') or {}
    for field in _PAYLOAD:
        if payload.get(field):
            result[field] = payload[field]
    matches = [m for m in row.get('statement_occurrences', ())
               if m['statement'] == account and m['source_id'] == row['source_id']]
    # Never pick a locator arbitrarily when the same fact occurs in several places.
    if len(matches) == 1:
        for field in ('locator', 'context_id', 'slot'):
            if matches[0].get(field):
                result[field] = matches[0][field]
    return result


def page(path, entity, account, offset, limit, as_of):
    result = industry_data.data_page(path, entity, account=account, offset=offset,
                                     limit=limit, as_of=as_of, _grid=True)
    with closing(industry_data.connect(path)) as db:
        ends = dict(db.execute("SELECT accession,period_end FROM filing_catalog "
                               "WHERE entity_id=? AND filed_at<=?", (entity, as_of)))
    rows = result['items']
    return dict(items=[_point(row, ends, account) for row in rows],
                release=rows[0].get('statement_release_sha256') if rows else None,
                total=result['total'], next_offset=result['next_offset'])


def grid_response(browser, entity, account, offset, limit, as_of):
    try:
        release = statement_database.release_key()
        key = ('statement-grid', release, entity, account, offset, limit, as_of)
        data = browser.read(key, lambda path: page(path, entity, account, offset, limit, as_of),
                            encoded=True)
        if release != statement_database.release_key():
            raise HTTPException(409, '财报版本已经更新，请重新读取')
    except (KeyError, OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(503, '报表版本或来源暂时无法核对') from exc
    return Response(data, media_type='application/json', headers={'Cache-Control': 'private, no-store'})
