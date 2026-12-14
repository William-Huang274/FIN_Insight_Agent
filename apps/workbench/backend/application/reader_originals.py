"""Resolve captured records into the currently verified public release, or omit the link."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit


def _url(value):
    try:
        u=urlsplit(value or '')
        if u.scheme=='https' and u.hostname and not u.username and not u.password and not u.query:
            return value
    except ValueError:
        pass
    return None


def _entity(declared, linked):
    """Only advertise a company page that actually contains this document."""
    if declared:
        return declared if declared in linked else None
    return next(iter(linked)) if len(linked)==1 else None


def attach_originals(path, items):
    if not path or not any(i.get('kind') in ('financial','document') for i in items):
        return
    from sec_agent.research_foundation.research_library import open_library, _file_identity
    path=Path(path).resolve()
    manifest=path.with_suffix(path.suffix+'.manifest.json')
    identity=(_file_identity(path),_file_identity(manifest))
    library=open_library(path)
    release=library.manifest['sha256']
    documents={}
    nodes={}
    entities={}
    pending=[]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        has_directory=db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('entity_sources','company_cards')").fetchone()[0]==2
        for item in items:
            kind=item.get('kind')
            doc=item.get('document_id')
            node=item.get('node_id')
            if kind=='financial':
                if not (item.get('record_id') and item.get('accession') and item.get('entity_id')):
                    continue
                row=db.execute('SELECT * FROM financial_points WHERE id=?',(item['record_id'],)).fetchone()
                if not row or any(str(row[k])!=str(item.get(v)) for k,v in (
                        ('value','value'),('unit','unit'),('period_start','period_start'),('period_end','period_end'),
                        ('entity_id','entity_id'),('accession','accession'),('filed_at','publication_date'))):
                    continue
                matched=library._filing_ids.get((row['entity_id'],row['accession']))
                if doc and doc!=matched:
                    continue
                doc=matched
                node=None
            elif kind!='document' or not (node and item.get('sha256')):
                continue
            if not doc:
                continue
            if doc not in documents:
                saved=db.execute('SELECT * FROM sources WHERE id=?',(doc,)).fetchone()
                documents[doc]=saved if saved and library._source(dict(saved),'9999-12-31')['eligible'] else None
            source=documents[doc]
            if not source or source['access_state']!='readable':
                continue
            meta=json.loads(source['metadata'] or '{}')
            offset=None
            if kind=='financial':
                if meta.get('accession')!=item['accession'] or source['published_at']!=item['publication_date']:
                    continue
            else:
                if doc not in nodes:
                    if library.has_retrieval_chunks:
                        sql=('SELECT c.id,c.digest FROM retrieval_chunks c JOIN passages p ON p.id=c.parent_id '
                             'WHERE c.source_id=? AND p.source_id=c.source_id ORDER BY p.rowid,c.ordinal')
                    else:
                        sql='SELECT id,digest FROM passages WHERE source_id=? ORDER BY rowid'
                    nodes[doc]={r['id']:(j,r['digest']) for j,r in enumerate(db.execute(sql,(doc,)))}
                offset,sha=nodes[doc].get(node,(None,None))
                if not sha or sha!=item['sha256']:
                    continue
            if doc not in entities:
                entities[doc]={r[0] for r in db.execute(
                    'SELECT DISTINCT e.entity_id FROM entity_sources e JOIN company_cards c '
                    'ON c.entity_id=e.entity_id WHERE e.source_id=?',(doc,))} if has_directory else set()
            original=dict(document_id=doc,node_id=node,passage_id=node,passage_offset=offset,
                title=source['title'],release_sha256=release,document_sha256=source['digest'],
                entity_id=_entity(meta.get('entity_id'),entities[doc]),publication_date=source['published_at'],
                accession=meta.get('accession'),source_url=_url(source['url']))
            pending.append((item,original))
    if identity!=(_file_identity(path),_file_identity(manifest)):
        raise ValueError('public_library_changed_during_read')
    for item,original in pending:
        if item['kind']=='document':
            item['title']=original['title'] or item['title']
        item['original']=original
        item['version']=item.get('version') or original['accession'] or original['document_sha256']
