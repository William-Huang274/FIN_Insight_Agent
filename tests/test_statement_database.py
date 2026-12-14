import json
import sqlite3
from types import SimpleNamespace

import pytest

from sec_agent.research_foundation import industry_data, reporting_periods, research_library
from sec_agent.research_foundation.statement_import import parse
from sec_agent.research_foundation.statement_release import SCHEMA, finalize, ingest, sha
from sec_agent.research_foundation.statement_pdf import _HEADER, compact


def test_pdf_headers_are_not_amounts():
    assert _HEADER.fullmatch('At March 31, 2025')
    assert _HEADER.fullmatch('(CNY million) Note 2023 2022')
    assert not _HEADER.fullmatch('At December 31 23 192,903 147,269')
    assert not _HEADER.fullmatch('Impairment losses 53 31')
    assert compact('(725,686 )')=='(725,686)'


def test_cross_page_units_and_zero():
    context = '<xbrli:context id="e"><xbrli:identifier>007</xbrli:identifier><xbrli:instant>2025-12-31</xbrli:instant></xbrli:context>'
    def cell(concept, value):
        return ('<table><tr><td>'+concept+'</td><td><ix:nonfraction contextref="e" name="us-gaap:'+concept+
                '" unitref="d" format="ixt-sec:numwordsen">'+value+'</ix:nonfraction></td></tr></table>')
    doc = (context+'<xbrli:unit id="d"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'+
           cell('Assets','100')+cell('LiabilitiesAndStockholdersEquity','100').replace('</table>',
           cell('Share','no').replace('<table>',''))).encode()
    rows,skips=parse(doc,'2025-12-31','7')
    assert [r['tagged'] for r in rows]==['100','100','0'] and not skips
    assert not parse(doc,'2025-12-31','8')[0]


def test_publish_reuse_and_navigate(tmp_path,monkeypatch):
    base=tmp_path/'library.db'
    target=tmp_path/'financial.db'
    with sqlite3.connect(base) as c:
        c.executescript(industry_data.SCHEMA+reporting_periods.SCHEMA)
        c.execute('CREATE TABLE sources(id TEXT,metadata TEXT,access_state TEXT)')
        c.execute("INSERT INTO sources VALUES('original','{}','readable')")
        c.execute("""INSERT INTO financial_points VALUES('stable','test','us-gaap','NetIncomeLoss',
            'Net income','40','USD','2025-01-01','2025-12-31','2026-02-01',2025,'FY','10-K','a','original','{}')""")
    c=sqlite3.connect(target)
    c.row_factory=sqlite3.Row
    c.execute("ATTACH DATABASE ? AS lib",(str(base),))
    c.executescript(SCHEMA)
    c.execute("INSERT INTO binding VALUES ('statements.v1','digest')")
    f=dict(entity_id='test',accession='a',source_id='original',filed_at='2026-02-01',digest='source',url='url',form='10-K')
    r=dict(sheet='income',context='e',locator='row',current=True,in_label=False,dimensions=[],
           ordinal=1,label='Net income',taxonomy='us-gaap',concept='NetIncomeLoss',unit='USD',
           period_start='2025-01-01',period_end='2025-12-31',displayed='40',tagged='40')
    expense=dict(r,sheet='cashflow',taxonomy='ext',concept='Paid',displayed='-10',tagged='10',label='Paid for patents')
    ingest(c,f,[r,dict(r,sheet='cashflow',label='Net profit'),expense,dict(r,dimensions=[['axis','class']])],{})
    finalize(c)
    assert c.execute('SELECT count(*) FROM financial_points').fetchone()[0]==3
    c.close()
    pin=tmp_path/'release.json'
    pin.write_text(json.dumps(dict(library_sha256='digest',path=str(target),sha256=sha(target))))
    monkeypatch.setenv('FINSIGHT_STATEMENT_RELEASE',str(pin))
    monkeypatch.setattr(research_library,'open_library',lambda _:SimpleNamespace(manifest={'sha256':'digest'}))
    def page(**kwargs):
        return industry_data.data_page(base,'test',**kwargs)
    assert page(account='cashflow/reported')['total']==2
    assert page(account='income/reported')['total']==2
    assert page(account='cashflow',query='Net profit')['items'][0]['id']=='stable'
    assert page(account='cashflow',as_of='2026-01-31')['total']==0
    hit=page(account='cashflow',query='patents')['items'][0]
    assert hit['value']=='10' and hit['statement_occurrences'][0]['displayed']=='-10'
    from apps.workbench.backend.application import statement_grid
    projection=statement_grid.page(base,'test','cashflow',0,900,'9999-12-31')
    assert projection['release']==sha(target)
    assert {(m['concept'], m['value']) for m in projection['items']}=={('Paid','10'),('NetIncomeLoss','40')}
    linked=next(x for x in projection['items'] if x['concept']=='Paid')
    assert linked['locator']=='row' and linked['context_id']=='e'
    # The grid keeps the identity, order and disclosure horizon of the full
    # API even when one value participates in more than one statement.
    for account in ('balance','income','cashflow'):
        detail=page(account=account)
        for offset in range(len(detail['items'])+2):
            chunk=statement_grid.page(base,'test',account,offset,1,'9999-12-31')
            assert chunk['total']==detail['total']
            assert [p['id'] for p in chunk['items']]==[p['id'] for p in detail['items'][offset:offset+1]]
            assert chunk['next_offset']==(offset+1 if offset+1<detail['total'] else None)
    assert statement_grid.page(base,'test','income',0,1,'2025-12-30')['total']==0
    target.write_bytes(b'bad')
    with pytest.raises(ValueError,match='digest_mismatch'):
        page()
