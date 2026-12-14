"""Review-gated PDF corrections. Source and template IDs are release-local."""
from decimal import Decimal
import hashlib
import json
import re
import zlib

from .financial_accounts import LABELS

_HEADER = re.compile(r'(?:(?:At March|As at December|(?:For the six months ended )?June) (?:30|31), 20\d\d'
                     r'|\([^)]*million[^)]*\) (?:Note )?(?:Dec\. 31, )?20\d\d (?:Dec\. 31, )?20\d\d)',re.I)


def compact(s):
    return ''.join(s.split())


def correct(db,manifest):
    """Require a reviewed pair of columns with existing period and unit anchors."""
    import fitz
    db.execute('CREATE TABLE excluded_headers AS SELECT * FROM main.financial_points WHERE 0')
    for r in db.execute("SELECT * FROM main.financial_points WHERE taxonomy='issuer-reported'").fetchall():
        p=json.loads(r['payload'])
        if p.get('account_path') and _HEADER.fullmatch(p.get('evidence_row','').strip()):
            db.execute('INSERT INTO excluded_headers SELECT * FROM main.financial_points WHERE id=?',(r['id'],))
    db.execute('DELETE FROM main.financial_periods WHERE fact_id IN (SELECT id FROM excluded_headers)')
    db.execute('DELETE FROM main.financial_points WHERE id IN (SELECT id FROM excluded_headers)')
    for sid,spec in manifest.items():
        original=db.execute("""SELECT c.body_zlib,c.digest FROM lib.sources s JOIN lib.raw_captures c ON c.url=s.url
            WHERE s.id=? AND s.access_state='readable' AND c.status=200""",(sid,)).fetchone()
        raw=zlib.decompress(original[0])
        if hashlib.sha256(raw).hexdigest()!=original[1] or spec['sha256']!=original[1]:
            raise ValueError('pdf_binding')
        with fitz.open(stream=raw,filetype='pdf') as pdf:
            for fid,path in spec.get('reclassify',{}).items():
                old=db.execute("SELECT payload FROM main.financial_points WHERE id=? AND source_id=? AND taxonomy='issuer-reported'",(fid,sid)).fetchone()
                meta=json.loads(old[0])
                if path not in LABELS or path.split('/')[0]!=meta['account_path'].split('/')[0]:
                    raise ValueError('pdf_classification')
                if compact(meta['evidence_row']) not in compact(pdf[meta['pdf_page']-1].get_text()):
                    raise ValueError('pdf_evidence_missing')
                meta.update(previous_path=meta['account_path'],account_path=path,reviewed_at=spec['reviewed_at'])
                db.execute('UPDATE main.financial_points SET payload=? WHERE id=?',(json.dumps(meta),fid))
            for row in spec['rows']:
                page=row['page']
                evidence=row['evidence']
                cols=row['columns']
                if len(cols)!=2 or not row['label'] or compact(row['label']) not in compact(evidence):
                    raise ValueError('pdf_column_contract')
                printed=compact(pdf[page-1].get_text())
                if compact(evidence) not in printed or not compact(evidence).endswith(
                        ''.join(compact(v) for _,v in cols)):
                    raise ValueError('pdf_line_missing')
                for anchor,v in cols:
                    if v in ('–','—','-'):
                        continue
                    r=dict(db.execute("""SELECT * FROM lib.financial_points
                        WHERE id=? AND source_id=? AND taxonomy='issuer-reported'""",(anchor,sid)).fetchone())
                    meta=json.loads(r['payload'])
                    path=row['path']
                    if (path not in LABELS or meta['pdf_page']!=page or
                            meta['account_path'].split('/')[0]!=path.split('/')[0] or
                            meta['scale']!=spec['scale'] or r['unit']!=spec['unit']):
                        raise ValueError('pdf_anchor_mismatch')
                    value=compact(v).replace(',','').replace('−','-')
                    if re.fullmatch(r'\(\d+(\.\d+)?\)',value):
                        value='-'+value[1:-1]
                    if not re.fullmatch(r'-?\d+(\.\d+)?',value):
                        raise ValueError('pdf_number_format')
                    value=format(Decimal(value)*Decimal(str(meta['scale'])),'f')
                    concept=row['concept']
                    existing=db.execute("""SELECT id FROM main.financial_points WHERE source_id=? AND
                        concept=? AND period_start IS ? AND period_end=? AND unit=?""",
                        (sid,concept,r['period_start'],r['period_end'],r['unit'])).fetchone()
                    if existing:
                        raise ValueError('pdf_collision')
                    fid=hashlib.sha256(json.dumps([sid,page,evidence,anchor,concept]).encode()).hexdigest()
                    meta.update(normalization='verified_pdf_column',evidence_row=evidence,source_value=v,
                                original_label=row['label'],account_path=path,anchor=anchor,source_sha256=original[1],
                                reviewed_at=spec['reviewed_at'])
                    r.update(id=fid,value=value,concept=concept,label=row['label'],payload=json.dumps(meta))
                    db.execute('INSERT INTO main.financial_points VALUES('+','.join('?' for _ in r)+')',tuple(r.values()))
                    db.execute("""INSERT INTO main.financial_periods SELECT ?,fiscal_year,period,label,basis
                        FROM lib.financial_periods WHERE fact_id=?""",(fid,anchor))
