import hashlib
import sqlite3
import zlib

import pytest

from apps.workbench.backend.application.statement_rows import cash_flows, coverage, extract
from sec_agent.research_foundation.financial_accounts import account_path


def test_explicit_statement_takes_priority_without_changing_wire_ids():
    assert account_path('DART-IFRS', 'ifrs-full_ProfitLoss:CF') == 'cashflow'
    assert account_path('DART-IFRS', 'ifrs-full_ProfitLoss:IS') == 'income/profit/net'
    assert account_path('FinMind:TaiwanStockCashFlowsStatement', 'InterestExpense') == 'cashflow'
    assert account_path('FinMind:TaiwanStockFinancialStatements', 'EquityAttributableToOwnersOfParent') == 'income'
    assert account_path('us-gaap', 'InterestExpense').startswith('income/')


def row(name, value, context='now', sign=''):
    return (f'<tr><td>{name}</td><td>({"" if not sign else " "}'
            f'<ix:nonfraction name="{name}" contextref="{context}" unitref="usd" '
            f'scale="6" sign="{sign}">{value}</ix:nonfraction>)</td></tr>')


doc = ("""
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:context id="now"><xbrli:startdate>2024-01-01</xbrli:startdate><xbrli:enddate>2024-12-31</xbrli:enddate></xbrli:context>
<xbrli:context id="old"><xbrli:instant>2023-12-31</xbrli:instant></xbrli:context>
<table>""" + row('us-gaap:NetIncomeLoss','999') + '</table><table>' +
       row('us-gaap:NetCashProvidedByUsedInOperatingActivities','1,000',sign='-') +
       row('custom:Purchase','50') + row('us-gaap:NetCashProvidedByUsedInInvestingActivities','200') +
       row('us-gaap:Cash','39','old').replace('>us-gaap:Cash<','>Beginning of period<') +
       row('us-gaap:Cash','39','old').replace('>us-gaap:Cash<','>End of period<') + '</table>').encode()


def test_visible_sign_and_custom_concepts():
    rows, skipped = extract(doc, '2024-12-31')
    assert not skipped and len(rows) == 4
    assert rows[0]['value'] == rows[0]['tagged_value'] == '-1000000000'
    assert rows[1]['taxonomy'] == 'custom'
    assert rows[1]['value'] == '-50000000' and rows[1]['tagged_value'] == '50000000'
    assert rows[-1]['slot'] == 'opening' and rows[-1]['instant'] == '2023-12-31'
    assert extract(doc, '2023-12-31') == ([], 0)


def test_split_ifrs_statement_preferred_over_short_note():
    def total(activity):
        return row('ifrs-full:CashFlowsFromUsedIn' + activity + 'Activities', '123')

    a, b, c = map(total, ['Operating', 'Investing', 'Financing'])
    header = doc.split(b'<table>')[0]
    tables = [a + row('custom:Purchase','75'), b, c, a + b + c]
    raw = header + ''.join('<table>'+t+'</table>' for t in tables).encode()
    rows, skipped = extract(raw, '2024-12-31')
    assert not skipped and len(rows) == 4
    assert rows[1]['concept'] == 'Purchase'
    assert rows[-1]['account_labels'][-1] == '筹资活动'


def test_visible_filings_only_and_digest(tmp_path):
    path = tmp_path / 'library.db'
    db = sqlite3.connect(path)
    db.executescript("""
    create table filing_catalog(entity_id,source_id,url,accession,form,filed_at,period_end);
    create table sources(id,url,access_state);
    create table raw_captures(url,digest,body_zlib,status);
    insert into sources values('id','url','readable'),('blocked','url','blocked');
    insert into filing_catalog values('other','blocked','url','1','10-Q','2025-01-01','2024-12-31');
    """)
    db.execute("insert into raw_captures values('url',?,?,200)", (hashlib.sha256(doc).hexdigest(),zlib.compress(doc)))
    db.executemany("insert into filing_catalog values('issuer','id','url',?,'10-K','2025-01-01','2024-12-31')",
                   [(n,) for n in range(4)])
    db.commit()
    assert coverage(path) == {'issuer':['original']}
    assert not cash_flows(path,'other')['items']
    first = cash_flows(path,'issuer')
    assert first['parsed'] == 3 and first['next_offset'] == 3
    assert cash_flows(path,'issuer',3)['parsed'] == 1
    db.execute("update raw_captures set digest='bad'")
    db.commit()
    with pytest.raises(ValueError):
        cash_flows(path,'issuer')
    db.close()
