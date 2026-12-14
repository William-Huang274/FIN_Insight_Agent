"""Read the additive observation database only for its verified base snapshot."""
from functools import lru_cache
import json
import os
from pathlib import Path
from threading import RLock

_lock = RLock()
_PIN = Path(__file__).with_name('statement-release.json')
ROOTS = ('balance','income','cashflow')


@lru_cache(maxsize=4)
def _verify(path, identity, digest):
    from .research_library import _file_identity, digest_file
    if digest_file(path)!=digest or _file_identity(path)!=identity:
        raise ValueError('statement_database_digest_mismatch')


def release_key():
    """Bind cached public grid pages to the pin and the immutable release file.

    This identity is only for invalidation. A cache miss still requires attach()
    to verify both hashes and the binding to the public library.
    """
    from .research_library import _file_identity
    pin = Path(os.environ.get('FINSIGHT_STATEMENT_RELEASE') or _PIN)
    if not pin.is_file():
        return None
    config = json.loads(pin.read_text(encoding='utf-8'))
    target = Path(config['path']).resolve(strict=True)
    return (str(pin), _file_identity(pin), config['sha256'], config['library_sha256'],
            str(target), _file_identity(target))


def attach(db, path):
    pin = Path(os.environ.get('FINSIGHT_STATEMENT_RELEASE') or _PIN)
    if not pin.is_file():
        return None
    from .research_library import _file_identity, open_library
    config = json.loads(pin.read_text(encoding='utf-8'))
    library = open_library(Path(path))
    if config['library_sha256']!=library.manifest['sha256']:
        raise ValueError('statement_library_mismatch')
    target = Path(config['path']).resolve(strict=True)
    with _lock:
        _verify(target,_file_identity(target),config['sha256'])
    db.execute('ATTACH DATABASE ? AS statements',(target.as_uri()+'?mode=ro&immutable=1',))
    check = db.execute("SELECT library_sha256 FROM statements.binding WHERE version='statements.v2'").fetchone()
    if not check or check[0]!=config['library_sha256']:
        raise ValueError('statement_binding_invalid')
    for table in ('financial_points','financial_periods'):
        db.execute(f'CREATE TEMP VIEW {table} AS SELECT * FROM statements.{table}')
    return config['sha256']


def enrich(db,rows,digest):
    if not rows:
        return
    by_id = {r['id']:r for r in rows}
    marks = ','.join('?' for _ in rows)
    for r in rows:
        r['statement_release_sha256'] = digest
    for record in db.execute(f"""SELECT fact_id,statement,source_id,ordinal,raw_label,displayed,tagged,
            dimensions,context_id,locator,is_current,in_label,slot,statement_start
            FROM statements.presentation WHERE fact_id IN ({marks}) ORDER BY fact_id,statement,ordinal,rowid""",tuple(by_id)):
        item = dict(record)
        row = by_id[item.pop('fact_id')]
        item['dimensions'] = json.loads(item['dimensions'])
        row.setdefault('statement_occurrences',[]).append(item)


def tree_counts(db,entity,as_of):
    # Root counts are distinct facts. A single net income can belong to two statements.
    return dict(db.execute("""WITH linked AS (
        SELECT m.statement,coalesce(json_extract(f.payload,'$.account_path'),
               financial_account_path(f.taxonomy,f.concept)) AS path
        FROM statements.membership m JOIN financial_points f
        ON f.id=m.fact_id AND f.entity_id=m.entity_id WHERE m.entity_id=? AND f.filed_at<=?)
        SELECT statement,count(*) FROM linked
        WHERE path!=statement AND path NOT LIKE statement||'/%' GROUP BY statement""",(entity,as_of)))
