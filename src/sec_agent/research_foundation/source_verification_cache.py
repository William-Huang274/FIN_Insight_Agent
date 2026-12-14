"""Host-owned verification receipts for immutable source projections.

SQLite triggers record changes to original bytes, parsed pages and capture
metadata in the writer's transaction. Receipts contain no grant, execution ID,
URL or document body. Java and local access are checked by each caller.
Missing/modified instrumentation disables reuse; it never licenses stale data.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import zlib
from functools import lru_cache


def _file_identity(path):
    s = Path(path).stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _select_receipts(db, keys):
    # Preserve requested order, repeats and missing rows. Keep each SQLite sort
    # bounded and retain the same indexed key lookups and digest verification.
    for start in range(0, len(keys), 64):
        batch = json.dumps(keys[start:start + 64], separators=(',', ':'))
        for payload, digest in db.execute(
                'SELECT r.payload, r.digest FROM json_each(?) AS k '
                'LEFT JOIN receipts AS r ON r.key=k.value ORDER BY k.key', (batch,)):
            yield (payload, digest) if digest is not None else None


@lru_cache(maxsize=1)
def _receipt_rows(path, signature, keys):
    """One bounded generation of immutable compressed bytes, never grants.

    Current revision keys and file identity are required on every use. Larger
    scopes use the existing streaming reader rather than growing cached memory.
    """
    from .preparation_observability import preparation_span
    rows, size = [], 0
    with preparation_span('proof_cache_read') as timing, closing(sqlite3.connect(
            Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=10)) as db:
        for row in _select_receipts(db, keys):
            size += len(row[0]) if row else 0
            if size > 128 * 1024 * 1024:
                timing['streaming_fallback'] = True
                return None
            rows.append(row)
        timing.update(rows=len(rows), compressed_bytes=size)
    if _file_identity(path) != signature:
        return None
    return tuple(rows)


FORMAT = 'organization-source-verification.v1'
# Semantic proof contract, not a deployment/build hash. Change this when the
# meaning/required fields of a source projection proof changes, and prepare or
# explicitly migrate that contract before serving it. Runtime feedback, logging,
# ranking and permissions do not redefine a previously verified projection.
PROOF_CONTRACT = 'organization-source-projection-proof.v1'
CANDIDATE_PROOF_CONTRACT = PROOF_CONTRACT + ':candidate-markers.v1'
TABLES = {'attachments': 'id', 'attachment_origins': 'object_id',
          'attachment_captures': 'object_id'}


def trigger_definitions():
    result = {}
    for table, column in TABLES.items():
        for event in ('INSERT', 'UPDATE', 'DELETE'):
            name = f'source_revision_{table}_{event.lower()}'
            refs = ['NEW'] if event == 'INSERT' else ['OLD'] if event == 'DELETE' else ['OLD', 'NEW']
            statements = ' '.join(
                f'INSERT INTO source_content_revisions VALUES({ref}.{column},lower(hex(randomblob(16)))) '
                'ON CONFLICT(object_id) DO UPDATE SET token=excluded.token;' for ref in refs)
            result[name] = f'CREATE TRIGGER {name} AFTER {event} ON {table} BEGIN {statements} END'
    return result


def install(db):
    # Runs inside the normal store migration transaction, before any writes.
    previous = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
    db.execute('CREATE TABLE IF NOT EXISTS attachment_captures(object_id TEXT PRIMARY KEY,snapshot TEXT NOT NULL,note TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS source_content_revisions(object_id TEXT PRIMARY KEY,token TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS source_store_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1),identity TEXT NOT NULL)')
    db.execute('INSERT OR IGNORE INTO source_store_identity VALUES(1,lower(hex(randomblob(16))))')
    if any(previous.get(name) != sql for name, sql in trigger_definitions().items()):
        # Reinstalling lost instrumentation cannot make old tokens trustworthy.
        db.execute('UPDATE source_store_identity SET identity=lower(hex(randomblob(16))) WHERE singleton=1')
    for sql in trigger_definitions().values():
        db.execute(sql.replace('CREATE TRIGGER ', 'CREATE TRIGGER IF NOT EXISTS ', 1))
    db.execute('INSERT OR IGNORE INTO source_content_revisions SELECT id,lower(hex(randomblob(16))) FROM attachments')


def versions(observer):
    """One consistent read snapshot, small tokens only. None means full verify."""
    db = observer.db
    db.execute('BEGIN')
    try:
        actual = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
        if any(actual.get(name) != sql for name, sql in trigger_definitions().items()):
            return None
        identity = db.execute('SELECT identity FROM source_store_identity WHERE singleton=1').fetchone()
        if not identity:
            return None
        stat = observer.path.stat()
        return {'store': [str(observer.path), stat.st_dev, stat.st_ino, identity[0]],
                'tokens': dict(db.execute('SELECT object_id,token FROM source_content_revisions'))}
    except sqlite3.Error:
        return None
    finally:
        db.execute('ROLLBACK')


class SourceVerificationCache:
    def __init__(self, root, *, contract=PROOF_CONTRACT):
        self.path = Path(root)/'source-verification.sqlite'
        self.contract = contract
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS receipts(key TEXT PRIMARY KEY,payload TEXT NOT NULL,digest TEXT NOT NULL)')

    def key(self, version, item, manifest):
        from .organization_hybrid_retrieval import digest
        token = version['tokens'].get(item['ref']['version_id']) if version else None
        if token is None:
            return None
        return digest({'format': FORMAT, 'proof_contract': self.contract, 'store': version['store'], 'token': token,
                       'item': item, 'organization_id': manifest['organization_id'],
                       'research_as_of': manifest['research_as_of'], 'index': manifest['retrieval_index']})

    def get(self, key):
        if key is None:
            return None
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            row = db.execute('SELECT payload,digest FROM receipts WHERE key=?', (key,)).fetchone()
        return self._decode(row)

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        raw = zlib.decompress(row[0]) if isinstance(row[0], bytes) else row[0].encode()
        if sha256(raw).hexdigest() != row[1]:
            raise ValueError('organization_source_receipt_corrupt')
        return json.loads(raw)

    def iter_get(self, keys):
        """One connection, one decoded receipt at a time; no corpus-sized map."""
        keys = tuple(keys)
        rows = _receipt_rows(str(self.path.resolve()), _file_identity(self.path), keys)
        if rows is not None:
            for key, row in zip(keys, rows):
                yield key, self._decode(row)
            return
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro', uri=True, timeout=10)) as db:
            for key, row in zip(keys, _select_receipts(db, keys), strict=True):
                yield key, self._decode(row)

    def put(self, key, value):
        self.put_many([(key, value)])

    def put_many(self, entries):
        """Publish a fully verified spool atomically, not one fsync per source."""
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            for key, value in entries:
                if key is None:
                    continue
                raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
                db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?,?)', (key, zlib.compress(raw, 1), sha256(raw).hexdigest()))
            # Bounded FIFO metadata cache. Eviction only loses an optimization:
            # an evicted source must pass full validation before reuse.
            db.execute('DELETE FROM receipts WHERE rowid IN '
                       '(SELECT rowid FROM receipts ORDER BY rowid DESC LIMIT -1 OFFSET 8192)')


class PendingSourceReceipts:
    """Disk spool, never a readable verification cache before the final checks.

    Retain at most one expanded source receipt. TemporaryFile removes abandoned
    spools on close/process exit; neither a cancelled nor revoked generation can
    reuse this data as a proof. Persistent receipts remain digest-checked.
    """
    def __enter__(self):
        self.stream = tempfile.TemporaryFile(mode='w+b')
        return self

    def append(self, entry):
        if entry[0] is None:
            return
        raw = json.dumps(entry, ensure_ascii=False, separators=(',', ':')).encode()
        blob = zlib.compress(raw, 1)
        self.stream.write(struct.pack('<Q', len(blob)))
        self.stream.write(blob)

    def __iter__(self):
        self.stream.seek(0)
        while header := self.stream.read(8):
            if len(header) != 8:
                raise ValueError('source_receipt_spool_truncated')
            size, = struct.unpack('<Q', header)
            blob = self.stream.read(size)
            if len(blob) != size:
                raise ValueError('source_receipt_spool_truncated')
            yield json.loads(zlib.decompress(blob))

    def __exit__(self, *_):
        self.stream.close()
