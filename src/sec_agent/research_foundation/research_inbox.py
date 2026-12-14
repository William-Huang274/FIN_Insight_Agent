"""Organization proposals stay under the exact execution and all its source grants."""
from contextlib import closing
import json
import sqlite3

from .ongoing_research import digest, wire


def organization_key(grant):
    return digest([grant[k] for k in ('organization_id', 'project_id', 'draft_id', 'execution_id', 'manifest_digest')])


def selected_inputs(manifest, inputs):
    """The reader has validated the frozen grant. Search scope may exceed edit scope."""
    selected = manifest.get('input_selection', {}).get('selected_resource_ids', inputs)
    return {key: inputs[key] for key in selected}


class Inbox:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'proposals.sqlite'
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS proposals(scope TEXT, resource TEXT, id TEXT, body TEXT, '
                       'saved TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(scope,id))')

    def put(self, key, resource, proposal):
        ident = digest([key, resource, proposal])
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute('INSERT OR IGNORE INTO proposals(scope,resource,id,body) VALUES(?,?,?,?)',
                       (key, resource, ident, wire(proposal)))
        return ident

    def list(self, key, offset):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            return [dict(resource=r, id=i, proposal=json.loads(body), saved_at=t)
                    for r, i, body, t in db.execute('SELECT resource,id,body,saved FROM proposals '
                        'WHERE scope=? ORDER BY rowid LIMIT 20 OFFSET ?', (key, offset))]
