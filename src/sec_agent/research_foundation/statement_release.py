"""Publish an additive financial database pinned to one immutable public library.

Run python -m sec_agent.research_foundation.statement_release LIBRARY TARGET.
Install the resulting database and pin together. Never modify the source library.
"""
import hashlib
import json
import re
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from . import financial_accounts
from .statement_import import parse

SCHEMA = """
CREATE TABLE binding(version TEXT PRIMARY KEY, library_sha256 TEXT NOT NULL);
CREATE TABLE financial_points AS SELECT * FROM lib.financial_points WHERE 0;
CREATE UNIQUE INDEX added_id ON financial_points(id);
CREATE INDEX added_entity ON financial_points(entity_id,period_end,concept);
CREATE TABLE financial_periods AS SELECT * FROM lib.financial_periods WHERE 0;
CREATE UNIQUE INDEX period_fact ON financial_periods(fact_id);
CREATE INDEX fiscal ON financial_periods(fiscal_year,period);
CREATE TABLE presentation(
 fact_id TEXT NOT NULL,entity_id TEXT NOT NULL,statement TEXT NOT NULL,source_id TEXT NOT NULL,
 accession TEXT NOT NULL,ordinal INTEGER NOT NULL,context_id TEXT NOT NULL,locator TEXT,
 raw_label TEXT NOT NULL,displayed TEXT NOT NULL,tagged TEXT NOT NULL,
 dimensions TEXT NOT NULL,is_current INTEGER NOT NULL,in_label INTEGER NOT NULL,
 slot TEXT,statement_start TEXT);
CREATE INDEX presentation_fact ON presentation(fact_id);
CREATE INDEX presentation_source ON presentation(entity_id,statement,accession);
CREATE TABLE membership(entity_id TEXT,statement TEXT,fact_id TEXT,
 PRIMARY KEY(entity_id,statement,fact_id)) WITHOUT ROWID;
CREATE TABLE checks(entity_id TEXT,accession TEXT,source_id TEXT,statement TEXT,
 current_cells INTEGER,all_cells INTEGER,linked INTEGER,added INTEGER,skipped TEXT,
 PRIMARY KEY(entity_id,accession,statement));
"""


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else _digest(f)


def _digest(f):
    h = hashlib.sha256()
    for block in iter(lambda:f.read(1048576),b''):
        h.update(block)
    return h.hexdigest()


def originals(db):
    for f in db.execute("""SELECT f.*,c.digest,c.body_zlib FROM lib.filing_catalog f
        JOIN lib.sources s ON s.id=f.source_id AND s.url=f.url AND s.access_state='readable'
        JOIN lib.raw_captures c ON c.url=s.url AND c.status=200
        WHERE f.form IN ('10-Q','10-K','20-F','10-Q/A','10-K/A','20-F/A','40-F')
        AND f.period_end IS NOT NULL ORDER BY f.entity_id, f.accession"""):
        raw = zlib.decompress(f['body_zlib'])
        if hashlib.sha256(raw).hexdigest()!=f['digest']:
            raise ValueError('filing_integrity')
        cik = re.search(r'/data/(\d+)/',f['url'],re.I)
        if not cik:
            raise ValueError('filing_identity')
        yield f, *parse(raw,f['period_end'],cik[1])


def key(r,value):
    return (r['taxonomy'],r['concept'],r['period_start'],r['period_end'],r['unit'],Decimal(value))


def ingest(db,f,rows,skipped):
    eid, accession, sid = f['entity_id'],f['accession'],f['source_id']
    known, anchors, added = defaultdict(list),defaultdict(set),{}
    totals = {s:[0,0,0,0] for s in ('balance','income','cashflow')}
    for p in db.execute("""SELECT f.*,p.period,p.fiscal_year AS fy,p.basis,p.label AS period_label
        FROM lib.financial_points f LEFT JOIN lib.financial_periods p ON p.fact_id=f.id
        JOIN lib.sources s ON s.id=f.source_id AND s.access_state='readable'
        WHERE f.entity_id=? AND f.accession=? AND f.filed_at=?""",(eid,accession,f['filed_at'])):
        known[key(p,p['value'])].append(p['id'])
        if p['period']:
            anchors[p['period_start'],p['period_end']].add((p['fy'],p['period'],p['period_label'],p['basis']))
    for r in rows:
        sheet = r['sheet']
        counter = totals[sheet]
        counter[0]+=int(r['current'])
        counter[1]+=1
        dims = json.dumps(r['dimensions'],ensure_ascii=False,separators=(',',':'))
        k = key(r,r['tagged'])
        # A dimensional cell cannot reuse an unqualified company fact.
        candidates = [] if r['dimensions'] else known.get(k,[])
        identity = k,dims
        if len(candidates)==1:
            fact_id = candidates[0]
            counter[2]+=1
        elif identity in added:
            fact_id = added[identity]
            counter[2]+=1
        else:
            fact_id = hashlib.sha256(json.dumps(['statement.v1',eid,accession,sid,*k[:-1],
                                     format(k[-1].normalize(),'f'),dims]).encode()).hexdigest()
            added[identity] = fact_id
            start,end = r['period_start'],r['period_end']
            periods = anchors[start,end]
            if len(periods)==1:
                fy,period,label,basis = next(iter(periods))
            else:
                period = 'instant' if not start else 'unknown'
                fy,label,basis = None,period,'explicit_dates_only'
            path = financial_accounts.account_path(r['taxonomy'],r['concept'])
            if path.split('/')[0]!=sheet:
                path = sheet
            payload = dict(account_path=path,dimensions=r['dimensions'],source_sha256=f['digest'],
                           context_id=r['context'],locator=r['locator'],value_basis='inline_xbrl_tagged',
                           filing_url=f['url'])
            db.execute('INSERT INTO financial_points VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (fact_id,eid,r['taxonomy'],r['concept'],r['label'],r['tagged'],r['unit'],
                 start,end,f['filed_at'],fy,period,f['form'],accession,sid,json.dumps(payload,ensure_ascii=False)))
            db.execute('INSERT INTO financial_periods VALUES(?,?,?,?,?)',(fact_id,fy,period,label,basis))
            counter[3]+=1
        db.execute('INSERT INTO presentation VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (fact_id,eid,sheet,sid,accession,r['ordinal'],r['context'],r['locator'],r['label'],
             r['displayed'],r['tagged'],dims,r['current'],r['in_label'],r.get('slot'),r.get('statement_start')))
    for sheet,counts in totals.items():
        db.execute('INSERT INTO checks VALUES(?,?,?,?,?,?,?,?,?)',
                   (eid,accession,sid,sheet,*counts,json.dumps(skipped,sort_keys=True)))


def finalize(db,reviewed_pdf=None):
    db.execute("UPDATE binding SET version='statements.v2'")
    db.execute('INSERT OR IGNORE INTO membership SELECT entity_id,statement,fact_id FROM presentation')
    db.execute('INSERT INTO main.financial_points SELECT * FROM lib.financial_points')
    db.execute('INSERT INTO main.financial_periods SELECT * FROM lib.financial_periods')
    if reviewed_pdf:
        from .statement_pdf import correct
        correct(db,reviewed_pdf)
    db.execute('CREATE INDEX available ON financial_points(entity_id,filed_at DESC,period_end DESC,concept,id)')
    db.execute('CREATE INDEX financial_sources ON financial_points(source_id)')
    db.execute('CREATE INDEX statement_search ON presentation(entity_id,raw_label,fact_id)')
    db.execute('CREATE INDEX statement_filing ON financial_points(entity_id,accession)')
    db.execute('ANALYZE main')
    db.commit()
    if db.execute('PRAGMA main.integrity_check').fetchone()[0]!='ok':
        raise ValueError('statement_integrity')
    if db.execute("""SELECT 1 FROM presentation p LEFT JOIN main.financial_points f
              ON p.fact_id=f.id AND p.entity_id=f.entity_id AND p.accession=f.accession
              WHERE f.id IS NULL LIMIT 1""").fetchone():
        raise ValueError('statement_dangling_fact')


def publish(source,target,reviewed_pdf=None):
    from .research_library import open_library
    digest = open_library(source).manifest['sha256']
    with target.open('xb'):
        pass
    with closing(sqlite3.connect(target,uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS lib",(source.resolve().as_uri()+'?mode=ro',))
        db.executescript(SCHEMA)
        db.execute("INSERT INTO binding VALUES('statements.v1',?)",(digest,))
        for filing,rows,skipped in originals(db):
            ingest(db,filing,rows,skipped)
        finalize(db,reviewed_pdf)
    if digest!=open_library(source).manifest['sha256']:
        raise ValueError('library_changed')
    pin = dict(library_sha256=digest,sha256=sha(target),path=str(target.resolve()))
    with Path(str(target)+'.json').open('x') as f:
        json.dump(pin,f)


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path)
    cli.add_argument('target',type=Path)
    cli.add_argument('--reviewed-pdf',type=Path)
    args = cli.parse_args()
    publish(args.source,args.target,json.loads(args.reviewed_pdf.read_text(encoding='utf8')) if args.reviewed_pdf else None)
