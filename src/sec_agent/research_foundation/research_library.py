"""Immutable public research library: SQLite FTS + source-bound graph retrieval.

No model extraction or paid corpus rebuild. Edges are retrieval candidates, not
proof of a causal/financial claim. Publication is explicit and never in-place.
"""
from collections import Counter, deque
from contextlib import closing
from hashlib import sha256
import json
import re
from pathlib import Path
import sqlite3
import os
from functools import cached_property, lru_cache
from threading import RLock

from .research_snapshot import ResearchSnapshot, build_snapshot
from .source_document_navigation import SourceDocumentResult, SourceExecutionReceipt


def _match_span(body, query, width):
    """Prefer a phrase, then the tightest cluster covering the most literal terms."""
    terms = list(dict.fromkeys(word.strip('“”"') for word in query.split()))
    terms = [word for word in terms if word]
    if not terms:
        return None
    phrase = re.search(r'\s+'.join(map(re.escape, terms)), body, re.IGNORECASE)
    if phrase:
        return phrase.span()

    # Retrieval can match only some terms, or return a semantic neighbour.
    # Offsets come from the original Unicode text, even when case folding expands it.
    pattern = '|'.join(re.escape(word) for word in sorted(terms, key=len, reverse=True))
    window, counts, best, span = deque(), Counter(), (0, 0), None
    for match in re.finditer(pattern, body, re.IGNORECASE):
        term = match.group().casefold()
        window.append((match.start(), term))
        counts[term] += 1
        while len(window) > 1 and (match.end() - window[0][0] > width or counts[window[0][1]] > 1):
            _, first = window.popleft()
            counts[first] -= 1
            if not counts[first]:
                del counts[first]
        score = (len(counts), window[0][0] - match.end())
        if score > best:
            best, span = score, (window[0][0], match.end())
    return span


def _search_preview(node, query):
    """A verbatim navigation excerpt. Only a subsequent eligible read can supply evidence."""
    body, width = node['body'], 420
    span = _match_span(body, query, width)
    padding = max(0, width - (span[1] - span[0])) // 3 if span else 0
    start = max(0, min(span[0] - padding if span else 0, len(body) - width))
    end = min(len(body), start + width)
    readback = dict(source_space='library', operation='read', document_id=node['source_id'], node_id=node['id'])
    if len(body) > 24000:
        readback['max_characters'] = min(80000, len(body))
    return dict(preview=body[start:end], preview_start=start, preview_end=end,
                match_offset=span[0] if span else None, readback=readback)


def digest_file(path):
    h = sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _file_identity(path):
    stat = Path(path).stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


_validation_lock = RLock()


@lru_cache(maxsize=4)
def _validate_release(path, identity, expected_digest):
    if digest_file(path) != expected_digest or _file_identity(path) != identity:
        raise ValueError('research_library_integrity_or_scope_failure')


@lru_cache(maxsize=4)
def _cached_library(path, identity, manifest_identity):
    return ResearchLibrary(path)


def open_library(path):
    """Validate each immutable release once; replacement invalidates the cache."""
    path=Path(path).resolve()
    return _cached_library(str(path),_file_identity(path),
                           _file_identity(path.with_suffix(path.suffix+'.manifest.json')))


def publish_library(target, snapshot_paths, *, public_sources_confirmed=False, public_nodes=()):
    """Import verified public snapshots and existing KB nodes into a NEW release.

    Failed publications have no manifest and are never readable as releases.
    Duplicate identities with different content are rejected, never overwritten.
    """
    if not public_sources_confirmed:
        raise ValueError('public_library_requires_public_source_scope_confirmation')
    target = Path(target)
    sources, passages, entities, edges, observations = {}, {}, {}, {}, {}
    receipts, imports = [], []

    def add(table, value):
        if value['id'] in table and table[value['id']] != value:
            raise ValueError('conflicting_identity:' + value['id'])
        table[value['id']] = value

    for path in snapshot_paths:
        snapshot = ResearchSnapshot(path)
        imports.append({'name': Path(path).name, 'sha256': digest_file(path)})
        for row in snapshot._query('SELECT * FROM sources'):
            row['metadata'] = json.loads(row['metadata'])
            add(sources, row)
        for row in snapshot._query('SELECT * FROM passages'):
            if sha256(row['body'].encode()).hexdigest() != row['digest']:
                raise ValueError('passage_integrity_failure')
            add(passages, row)
        for row in snapshot.entities():
            row['aliases'] = sorted(a['alias'] for a in snapshot._query('SELECT alias FROM aliases WHERE entity_id=?', (row['id'],)))
            add(entities, row)
        for row in snapshot._query('SELECT * FROM edges'):
            row['qualifiers'] = json.loads(row['qualifiers'])
            add(edges, row)
        for row in snapshot._query('SELECT * FROM observations'):
            row['payload'] = json.loads(row['payload'])
            add(observations, row)
        receipts.extend(json.loads(r['payload']) for r in snapshot._query('SELECT payload FROM access_receipts'))
    for node in public_nodes:
        body = str(node.get('content') or '')
        if not body:
            continue
        if sha256(body.encode()).hexdigest() != node['content_sha256']:
            raise ValueError('public_node_integrity_failure')
        sid = str(node['parent_document_id'])
        source = {'id': sid, 'title': node['title'], 'url': node['stable_url'],
            'published_at': node.get('publication_date'), 'vintage': 'dated_original',
            'access_state': 'readable', 'digest': node.get('raw_body_sha256') or node['content_sha256'],
            'metadata': {'import_origin': 'existing_public_library', 'coverage': 'indexed_nodes_only'}}
        if sid not in sources:
            add(sources, source)
        elif sources[sid]['url'] != source['url']:
            raise ValueError('public_document_identity_conflict')
        add(passages, {'id': 'PASSAGE::' + node['node_id'] + '::' + node['content_sha256'][:16],
            'source_id': sid, 'locator': str(node.get('section_path') or node['node_id']),
            'body': body, 'digest': node['content_sha256']})
    for edge in edges.values():
        if not any(p['source_id'] == edge['source_id'] for p in passages.values()):
            raise ValueError('edge_requires_readable_source_document:' + edge['id'])
        exact = any(p['source_id'] == edge['source_id'] and p['locator'] == edge['locator'] for p in passages.values())
        edge['qualifiers'] = {**edge['qualifiers'], 'runtime_locator_binding': 'exact_passage' if exact else 'document_only_requires_readback'}
    build_snapshot(target, sources.values(), passages.values(), entities=entities.values(),
                   edges=edges.values(), observations=observations.values(), receipts=receipts)
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("UPDATE snapshot_metadata SET value='published_public_library.v1' WHERE key='state'")
        db.execute('CREATE INDEX edges_subject ON edges(subject)')
        db.execute('CREATE INDEX edges_object ON edges(object)')
        db.execute('CREATE INDEX passages_source ON passages(source_id)')
        db.execute('CREATE INDEX observations_entity ON observations(entity)')
    manifest = {'version': 'research_library.v1', 'access_scope': 'public',
        'sha256': digest_file(target), 'imports': imports,
        'counts': {k: len(v) for k, v in dict(sources=sources, passages=passages,
            entities=entities, edges=edges, observations=observations).items()},
        'retrieval': 'sqlite_fts5_plus_source_bound_graph', 'semantic_model_acceptance': False}
    with target.with_suffix(target.suffix + '.manifest.json').open('x', encoding='utf-8') as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return manifest


def _preceding_grid(text):
    """Return only the most recent adjacent duration/year header of a continued table."""
    lines = text.splitlines()
    for index in range(len(lines)-1, -1, -1):
        line = lines[index].strip()
        if not line:
            continue
        if "|" not in line or len(line) > 800:
            return []
        cells = [x.strip() for x in line.split("|") if x.strip()]
        if cells and all(re.fullmatch(r"20\d{2}", x) for x in cells):
            for prior in reversed(lines[max(0,index-4):index]):
                if not prior.strip(" \t|"):
                    continue
                if re.search(r"months ended", prior, re.I) and len(prior) <= 240:
                    return [prior.strip(),line]
                break
            return []
        if re.search(r"months ended|years ended|unaudited|statements? of", line, re.I):
            return []
    return []


class ResearchLibrary(ResearchSnapshot):
    required_state = 'published_public_library.v1'

    def __init__(self, path, *, retrieval_environment=None):
        self.retrieval_environment=dict(os.environ if retrieval_environment is None else retrieval_environment)
        path = Path(path).resolve()
        manifest = json.loads(path.with_suffix(path.suffix + '.manifest.json').read_text(encoding='utf-8'))
        if manifest.get('access_scope') != 'public' or manifest.get('version') != 'research_library.v1':
            raise ValueError('research_library_integrity_or_scope_failure')
        # Share only immutable validation, never request configuration or access.
        # Serialize cold validation: lru_cache alone permits duplicate in-flight scans.
        with _validation_lock:
            _validate_release(str(path), _file_identity(path), manifest['sha256'])
        self.manifest = manifest
        super().__init__(path)
        self._release_stat = _file_identity(self.path)
        from retrieval.library_chunks import has_chunks
        self.has_retrieval_chunks = has_chunks(self)

    def search(self, terms, as_of, *, source_ids=(), limit=12):
        if not self.has_retrieval_chunks:
            return super().search(terms,as_of,source_ids=source_ids,limit=limit)
        if not terms or not 1<=limit<=40:raise ValueError('empty_terms_or_invalid_limit')
        if source_ids and len(source_ids) == 1:
            # A version-bound lookup should not decode the entire source catalog.
            rows = self._query('SELECT * FROM sources WHERE id=?', tuple(source_ids))
            eligible = [r['id'] for r in rows if self._source(r, as_of)['eligible']]
        else:
            eligible=[s['id'] for s in self.catalog(as_of) if s['eligible'] and (not source_ids or s['id'] in source_ids)]
        if not eligible:return []
        expression=' OR '.join('"'+str(t).replace('"','""')+'"' for t in terms)
        return self.chunks_by_ids(self.search_chunk_ids(expression, eligible, limit=limit))

    def search_chunk_ids(self, expression, source_ids, *, limit=12, edge_ids=None):
        """FTS applies eligibility before top K; no body table join while scoring."""
        if not expression or not source_ids or edge_ids == []:
            return []
        marks = ','.join('?' for _ in source_ids)
        conditions = f' AND source_id IN ({marks})'
        parameters = [expression, *source_ids]
        if edge_ids is not None:
            conditions += ' AND id IN (SELECT chunk_id FROM edge_chunk_links WHERE edge_id IN (' + ','.join('?' for _ in edge_ids) + '))'
            parameters.extend(edge_ids)
        # Hidden rank supports FTS5's ranked traversal and keeps existing weights.
        # Graph ties retain the established ID order.
        order = 'rank,id' if edge_ids is not None else 'rank'
        rows = self._query('SELECT id FROM chunk_search WHERE chunk_search MATCH ?'
            + conditions + " AND rank MATCH 'bm25(0,0,0.3,1.0)' ORDER BY " + order + ' LIMIT ?',
            (*parameters, limit))
        return [r['id'] for r in rows]

    def chunks_by_ids(self, ids):
        """Bounded batches; preserve caller ranking and remove duplicate IDs."""
        ids = list(dict.fromkeys(ids))
        found = {}
        for start in range(0, len(ids), 400):
            batch = ids[start:start+400]
            found.update((r['id'], r) for r in self._query(
                'SELECT * FROM retrieval_chunks WHERE id IN (' + ','.join('?' for _ in batch) + ')', batch))
        return [found[cid] for cid in ids if cid in found]

    def _document_hits(self, document_id, terms, as_of):
        """Only after read() has admitted this document. Keep rank traversal local."""
        if self.has_retrieval_chunks:
            size, = self._query(
                "SELECT count(*) AS n, sum(length(body)+length(context)) AS chars "
                "FROM retrieval_chunks WHERE source_id=?", (document_id,))
            if 0 < size["n"] <= 2000 and size["chars"] <= 4000000:
                parts = self._query("SELECT id,context,body FROM retrieval_chunks "
                                    "WHERE source_id=? ORDER BY rowid", (document_id,))
                words = list(dict.fromkeys(t.replace('"', '""') for t in terms))
                expr = ' OR '.join('"' + t + '"' for t in words)
                with closing(sqlite3.connect(":memory:")) as local:
                    local.execute("CREATE VIRTUAL TABLE hits USING fts5(id UNINDEXED,context,body)")
                    local.executemany("INSERT INTO hits VALUES(?,?,?)",
                                      ((p["id"], p["context"], p["body"]) for p in parts))
                    ids = [row[0] for row in local.execute(
                        "SELECT id FROM hits WHERE hits MATCH ? ORDER BY bm25(hits,0,0.3,1.0),rowid LIMIT 40",
                        (expr,))]
                return self.chunks_by_ids(ids)
        return self.search(terms, as_of, source_ids=[document_id], limit=40)

    def _next_fragment(self, chunk):
        """Look across a split only with an unambiguous shared text boundary."""
        if not chunk.get("parent_id") or not re.search(r"[^\W\d_]\s*$", chunk["body"]):
            return None
        parents = self._query("SELECT locator FROM passages WHERE id=? AND source_id=? AND length(body)=?",
                              (chunk["parent_id"], chunk["source_id"], chunk["char_end"]))
        part = parents and re.fullmatch(r"text-part:(\d+)", parents[0]["locator"] or "")
        if not part:
            return None
        candidates = self._query(
            "SELECT c.* FROM passages p JOIN retrieval_chunks c ON p.id=c.parent_id "
            "AND c.source_id=p.source_id WHERE p.source_id=? AND p.locator=? "
            "AND c.char_start=0 AND c.ordinal=0 LIMIT 2",
            (chunk["source_id"], f"text-part:{int(part[1])+1}"))
        if len(candidates) != 1:
            return None
        following = candidates[0]
        left, right = chunk["body"], following["body"]
        # A repeated heading alone cannot establish continuity. Keep both original IDs.
        if any(left.endswith(right[:k]) and len(right[:k].strip()) >= 64
               for k in range(min(len(left), len(right)-1, 1024), 63, -1)):
            return following
        return None

    def _continued_headers(self, chunk):
        # Read only within the eligible version. Never scan a neighboring company,
        # filing or an unordered collection of parent passages.
        if "|" not in chunk["body"][:400]:
            return []
        parent = self._query("SELECT locator, substr(body,1,?) AS fragment FROM passages "
                             "WHERE id=? AND source_id=?",
                             (chunk["char_start"], chunk["parent_id"], chunk["source_id"]))
        if not parent:
            return []
        prefix = parent[0]["fragment"]
        part = re.fullmatch(r"text-part:(\d+)", parent[0]["locator"] or "")
        if part and int(part[1]) and len(prefix) < 12000:
            prior = self._query("SELECT substr(body,-12000) AS tail FROM passages "
                                "WHERE source_id=? AND locator=? LIMIT 2",
                                (chunk["source_id"], f"text-part:{int(part[1])-1}"))
            if len(prior) == 1:
                prefix = prior[0]["tail"] + "\n" + prefix
        return _preceding_grid(prefix[-12000:])

    def read(self, source_id, as_of, *, start=0, limit=8):
        if not self.has_retrieval_chunks:
            return super().read(source_id,as_of,start=start,limit=limit)
        # Page identifiers first. Fetch bodies only for the selected window.
        return self._read_window(source_id,as_of,start,limit,
            'WITH page AS MATERIALIZED (SELECT c.rowid AS rid,p.rowid AS parent_order,c.ordinal '
            'FROM retrieval_chunks c JOIN passages p ON p.id=c.parent_id WHERE c.source_id=? '
            'ORDER BY p.rowid,c.ordinal LIMIT ? OFFSET ?) '
            'SELECT c.* FROM page JOIN retrieval_chunks c ON c.rowid=page.rid '
            'ORDER BY page.parent_order,page.ordinal')

    def graph_search(self, entity_id, as_of, *, depth=1, max_edges=80, predicates=(), direction='both', review='all'):
        if depth not in {1, 2}:
            raise ValueError('graph_depth_out_of_scope')
        if direction not in {'both','outgoing','incoming'} or review not in {'all','reviewed'}:
            raise ValueError('invalid_graph_filter')
        if not 0<=max_edges<=1000 or len(predicates)>16:
            raise ValueError('invalid_graph_window')
        known = {e['id'] for e in self.entities()}
        if entity_id not in known:
            return {'status': 'unknown_entity', 'edges': [], 'truncated': False}
        frontier, visited, found = {entity_id}, set(), {}
        from .industry_data import position_relations_batch
        eligible={s['id'] for s in self.catalog(as_of) if s['eligible']}
        for _ in range(depth):
            next_frontier = set()
            current=sorted(frontier-visited)
            if not current:break
            marks=','.join('?' for _ in current)
            endpoint=(f'e.subject IN ({marks})' if direction=='outgoing' else
                      f'e.object IN ({marks})' if direction=='incoming' else
                      f'(e.subject IN ({marks}) OR e.object IN ({marks}))')
            args=[*current,*(current if direction=='both' else []),self._cutoff(as_of),as_of,as_of]
            clause=''
            if predicates:
                clause+=' AND e.predicate IN ('+','.join('?' for _ in predicates)+')';args.extend(predicates)
            if review=='reviewed':clause+=" AND e.status!='needs_semantic_review'"
            adjacent={eid:[] for eid in current}
            for row in self._query('SELECT e.* FROM edges e WHERE '+endpoint+
                    ' AND e.published_at<=? AND (e.valid_from IS NULL OR e.valid_from<=?) '
                    'AND (e.valid_to IS NULL OR e.valid_to>=?)'+clause+' ORDER BY e.rowid',args):
                if row['source_id'] not in eligible:continue
                endpoints=([row['subject']] if direction=='outgoing' else [row['object']] if direction=='incoming' else [row['subject'],row['object']])
                for eid in set(endpoints) & adjacent.keys():adjacent[eid].append(dict(row))
            positions=position_relations_batch(self.path,current,as_of) if not predicates or 'reported_security_position' in predicates else {}
            for entity in current:
                visited.add(entity)
                # Preserve the published endpoint-index order (subject then
                # object, rowid within each) when batching the OR lookups.
                adjacent[entity].sort(key=lambda r:r['subject']!=entity)
                # Reviewed relations must not be crowded out by many literal
                # co-mentions when a graph window reaches its size bound.
                holdings=[r for r in positions.get(entity,[]) if r['source_id'] in eligible and
                          (direction=='both' or r['subject' if direction=='outgoing' else 'object']==entity)]
                related=sorted(adjacent[entity]+holdings,
                    key=lambda r:2 if r['status']=='needs_semantic_review' else 1 if r['predicate']=='reported_security_position' else 0)
                identities=set()
                for row in related:
                    identity=(row['id'],) if row['id'].startswith('RELATION::') else tuple(row[k] for k in ('subject','object','predicate','source_id'))
                    if identity in identities:continue
                    identities.add(identity)
                    if row['id'] not in found and len(found) >= max_edges:
                        return self._graph_result(found, truncated=True)
                    if isinstance(row['qualifiers'],str):row['qualifiers'] = json.loads(row['qualifiers'])
                    row['candidate_only'] = True
                    found[row['id']] = row
                    next_frontier.update([row['subject'], row['object']])
            frontier = next_frontier - visited
        return self._graph_result(found, truncated=False)

    def _graph_result(self, found, *, truncated):
        from collections import defaultdict
        parents = defaultdict(list)
        keys = list(dict.fromkeys((r['source_id'], r['locator']) for r in found.values()))
        for start in range(0, len(keys), 200):
            batch = keys[start:start+200]
            # VALUES join permits indexed source lookup instead of scanning passages.
            rows = self._query('WITH wanted(source_id,locator) AS (VALUES '
                + ','.join('(?,?)' for _ in batch) + ') '
                'SELECT p.id,p.source_id,p.locator,p.digest FROM wanted w JOIN passages p '
                'ON p.source_id=w.source_id AND p.locator=w.locator ORDER BY p.rowid',
                [value for pair in batch for value in pair])
            for row in rows:
                parents[(row['source_id'], row['locator'])].append(row)
        bindings = {}
        if self.has_retrieval_chunks:
            from retrieval.library_chunks import edge_evidence_batch
            bindings = edge_evidence_batch(self, list(found))
        for row in found.values():
            row['evidence'] = parents[(row['source_id'], row['locator'])]
            if self.has_retrieval_chunks:
                chunks, binding = bindings[row['id']]
                row['parent_evidence'] = row['evidence']
                row['evidence'] = chunks or row['evidence']
                row['chunk_binding'] = binding
                if chunks:
                    row['readback'] = {'source_space':'library','operation':'read','document_id':row['source_id'],'node_id':chunks[0]['id']}
            row.setdefault('readback', {'source_space':'library','operation':'read','document_id':row['source_id']})
        return {'status':'ok','edges':list(found.values()),'truncated':truncated}

    @cached_property
    def _filing_ids(self):
        # Index identities once per immutable release. Never match by a similar
        # company title, nearby date or the most recent filing instead.
        result = {}
        for row in self._query(
                "SELECT id, json_extract(metadata, '$.accession') AS accession, "
                "json_extract(metadata, '$.entity_id') AS issuer FROM sources "
                "WHERE access_state='readable' AND json_valid(metadata) "
                "AND json_extract(metadata, '$.category')='filing'"):
            key = row['issuer'], row['accession']
            if all(isinstance(part, str) and part for part in key):
                result[key] = row['id'] if key not in result else None
        return result

    def _original_routes(self, rows, as_of, *, filings):
        """Point to the exact document when known. A data row never counts as reading it."""
        eligible = {}
        for row in rows:
            accession = row.get('accession')
            if filings and (not accession or not row.get('entity_id')):
                continue
            doc = self._filing_ids.get((row.get('entity_id'), accession)) if filings else row.get('source_id')
            if not doc:
                continue
            if doc not in eligible:
                table = 'retrieval_chunks' if self.has_retrieval_chunks else 'passages'
                source = self._query('SELECT * FROM sources WHERE id=?', (doc,))
                eligible[doc] = bool(source and self._source(source[0], as_of)['eligible'] and
                                     self._query(f'SELECT 1 FROM {table} WHERE source_id=? LIMIT 1', (doc,)))
            if not eligible[doc]:
                continue
            term = row.get('business_scope') or row.get('raw_label') or row.get('label')
            # A financial taxonomy label often never appears in the filing. A
            # losslessly abbreviated amount is a search hint only. The original
            # value, units, period and all authority flags remain unchanged.
            amount = str(row.get('value', ''))
            if filings and row.get('unit') == 'USD' and re.fullmatch(r'-?[1-9][0-9]{3,18}000000', amount):
                term = format(abs(int(amount)) // 1_000_000, ',')
            route = dict(source_space='library', document_id=doc, operation='outline', limit=4)
            if isinstance(term, str) and 0 < len(term.strip()) <= 200:
                route.update(operation='search', query=term.strip())
            row['original_lookup'] = route

    def navigate(self, request, as_of):
        if _file_identity(self.path) != self._release_stat:
            raise ValueError('published_library_changed_during_run')
        if request.source_space != 'library':
            raise ValueError('wrong_library_source_space')
        if request.operation in {'company','data'}:
            from .industry_data import installed, company_detail, data_page
            if not installed(self.path):
                return self._result(request, [], 'company_foundation_not_installed', total=0, next_offset=None)
            entities=self.entities()
            if not any(e['id']==request.entity_id for e in entities):
                needle=request.entity_id.casefold().removeprefix('company::')
                alias_ids={a['entity_id'] for a in self._query('SELECT alias,entity_id FROM aliases') if a['alias'].casefold()==needle}
                # A full exchange symbol can select a single catalog entry only
                # when both indexes agree. Never infer an identity from rank,
                # a partial name, a translated label or an ambiguous symbol.
                if (len(alias_ids) == 1 and request.entity_id.isascii()
                        and request.entity_id == request.entity_id.upper()
                        and self._query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_cards'")):
                    cards = {c['entity_id'] for c in self._query(
                        'SELECT entity_id FROM company_cards WHERE upper(ticker)=?', (request.entity_id,))}
                    target = next(iter(alias_ids))
                    if cards == alias_ids and any(e['id'] == target and e['kind'] == 'company' for e in entities):
                        # Issue and retain the normal receipt for the canonical request.
                        page = self.navigate(request.model_copy(update={'entity_id': target}), as_of)
                        return page.model_copy(update={'notice': (
                            f'Catalog ticker {request.entity_id} resolved to {target} in this release. '
                            'Verify the issuer, period and reporting scope in the original. ' + page.notice)})
                suggestions=[{'result_state':'retrieval_candidate','entity_id':e['id'],**e,'identity_match':'suggestion_only_copy_exact_id_then_retry'} for e in entities if e['id'] in alias_ids or needle in (e['name']+' '+e['id']).casefold()]
                return self._result(request,suggestions[:request.limit],'unknown_entity_use_suggested_exact_id',total=len(suggestions),next_offset=None)
            if request.operation == 'company':
                try:
                    detail=company_detail(self.path,request.entity_id,as_of=as_of)
                except KeyError:
                    suggestions=[{'result_state':'retrieval_candidate','entity_id':e['id'],**e,'identity_match':'suggestion_only_copy_exact_id_then_retry'} for e in self.entities() if request.entity_id.casefold().removeprefix('company::') in (e['name']+' '+e['id']).casefold()]
                    return self._result(request, suggestions[:request.limit], 'unknown_entity_use_suggested_exact_id', total=len(suggestions),next_offset=None)
                from .company_navigation import company_navigation
                detail,total,next_offset=company_navigation(detail,request)
                return self._result(request,[detail],'ok',total=total,next_offset=next_offset)
            if request.data_kind=='metrics':
                from .metric_workspace import query_metrics
                page=query_metrics(self.path,[request.entity_id,*request.compare_entity_ids],section=request.metric_section,
                    metric=request.query,record_id=request.metric_record_id,as_of=as_of,fiscal_year=request.fiscal_year,
                    period_kind=request.metric_period_kind,frequency=request.metric_frequency,alignment=request.metric_alignment,
                    date_start=request.date_start.isoformat() if request.date_start else '',date_end=request.date_end.isoformat() if request.date_end else '',
                    offset=request.offset,limit=request.limit)
                page = {**page, 'items': [dict(row) for row in page.get('items', [])]}
                self._original_routes(page['items'], as_of, filings=False)
                return self._result(request,[{'result_state':'retrieval_candidate','dataset_kind':'metric_dataset','numeric_fact_authority':False,**page}],
                    'ok',total=page['total'],next_offset=page.get('next_offset'))
            if request.data_kind=='disclosures':
                from .disclosure_register import fact_page
                from .industry_data import connect
                from contextlib import closing
                with closing(connect(self.path)) as db:
                    page=fact_page(db,request.entity_id,request.query,request.offset,request.limit,as_of)
            else:
                page=data_page(self.path,request.entity_id,kind=request.data_kind,query=request.query,group=request.data_group,
                               account=request.account_path,offset=request.offset,limit=request.limit,as_of=as_of,
                               fiscal_year=request.fiscal_year,fiscal_period=request.fiscal_period,derived_view=request.derived_view,
                               date_start=request.date_start.isoformat() if request.date_start else '',date_end=request.date_end.isoformat() if request.date_end else '')
            if not page['items'] and request.query:
                return self._result(request,[{'result_state':'typed_gap','query_contract':'literal substring, not natural language; dates and metric descriptions are not parsed','original_query':request.query,'retry_arguments':{'source_space':'library','operation':'data','entity_id':request.entity_id,'data_kind':request.data_kind,**({'data_group':request.data_group} if request.data_group else {}),**({'account_path':request.account_path} if request.account_path else {}),**({'fiscal_year':request.fiscal_year} if request.fiscal_year is not None else {}),**({'fiscal_period':request.fiscal_period} if request.fiscal_period else {}),**({'derived_view':request.derived_view,'date_start':request.date_start.isoformat() if request.date_start else None,'date_end':request.date_end.isoformat() if request.date_end else None} if request.data_kind=='derived' else {}),'query':'','limit':3},'public_information_gap_proved':False}],'filter_no_match',total=0,next_offset=None)
            if request.data_kind == 'financial':
                page = {**page, 'items': [dict(row) for row in page['items']]}
                self._original_routes(page['items'], as_of, filings=True)
            return self._result(request,[{'result_state':'retrieval_candidate','numeric_fact_authority':False,**r} for r in page['items']],'ok',total=page['total'],next_offset=page['next_offset'])
        status = 'ok'
        if request.operation == 'catalog':
            rows = [{'result_state': 'retrieval_candidate', 'entity_id': e['id'], **e,
                'entity_navigation': {
                    **({'financial': {'source_space': 'library', 'operation': 'data', 'entity_id': e['id'],
                                      'data_kind': 'financial', 'limit': 8}} if e['kind'] == 'company' else {}),
                    'related': {'source_space': 'library', 'operation': 'related', 'entity_id': e['id'],
                                'graph_depth': 1, 'graph_review': 'reviewed', 'limit': 8},
                    'sources': {'source_space': 'library', 'operation': 'company', 'entity_id': e['id'],
                                'company_section': 'sources', 'limit': 8}}} for e in self.entities()]
            documents = sorted(self.catalog(as_of), key=lambda s: (s['eligible'], s.get('published_at') or '', s['id']), reverse=True)
            rows += [{'result_state': 'retrieval_candidate', 'document_id': s['id'], **s} for s in documents]
            if request.query.strip() not in {'','*'}:
                terms=request.query.casefold().split()
                aliases={a['entity_id']:[] for a in self._query('SELECT entity_id FROM aliases')}
                for alias in self._query('SELECT * FROM aliases'):
                    aliases[alias['entity_id']].append(alias['alias'])
                rows=[r for r in rows if (any if r.get('entity_id') else all)(t in json.dumps([r,aliases.get(r.get('entity_id'),[])],ensure_ascii=False).casefold() for t in terms)]
        elif request.operation == 'related':
            graph = self.graph_search(request.entity_id, as_of, depth=request.graph_depth,
                                      predicates=request.graph_predicates,direction=request.graph_direction,review=request.graph_review)
            status = 'graph_window_truncated' if graph['truncated'] else graph['status']
            rows = [{'result_state': 'retrieval_candidate', **e} for e in graph['edges']]
        elif request.operation == 'search':
            shared_graph = None
            candidates=self.search(request.query.split(), as_of, source_ids=[request.document_id] if request.document_id else (), limit=40)
            retrieval={'mode':'fts5_bm25'}
            if self.retrieval_environment.get('FINSIGHT_LIBRARY_HYBRID')=='1':
                from retrieval.library_hybrid import rank
                cache=self.retrieval_environment.get('FINSIGHT_LIBRARY_RAG_CACHE_PATH')
                if not cache:
                    raise ValueError('library_hybrid_cache_not_configured')
                if self.has_retrieval_chunks and request.entity_id:
                    shared_graph = self.graph_search(request.entity_id, as_of, depth=1, max_edges=1000,
                        predicates=request.graph_predicates,direction=request.graph_direction,review=request.graph_review)
                # Provider/cache failure is explicit. It must not be silently
                # converted into an empty result or public information gap.
                candidates,retrieval=rank(self,request.query,as_of,candidates,path=cache,
                    document_id=request.document_id,entity_id=request.entity_id,graph_result=shared_graph)
            source_ids = list(dict.fromkeys(p['source_id'] for p in candidates))
            source_details = {}
            for start in range(0, len(source_ids), 200):
                batch_ids = source_ids[start:start+200]
                source_details.update({s['id']: s for s in self._query(
                    'SELECT id,title,published_at,vintage,metadata FROM sources WHERE id IN ('
                    + ','.join('?' for _ in batch_ids) + ')', batch_ids)})
            rows = [{'result_state': 'retrieval_candidate', 'document_id': p['source_id'],
                'title': source_details[p['source_id']]['title'],
                'publication_date': source_details[p['source_id']]['published_at'],
                'source_vintage': source_details[p['source_id']]['vintage'],
                'source_known_at': json.loads(source_details[p['source_id']]['metadata'] or '{}').get('known_at'),
                'node_id': p['id'], **_search_preview(p, request.query), 'digest': p['digest'], 'retrieval':retrieval,
                **({'candidate_ranks':p['candidate_ranks'],'rerank_score':p.get('rerank_score')} if 'candidate_ranks' in p else {}),
                **({'parent_node_id':p['parent_id'],'source_char_start':p['char_start'],'source_char_end':p['char_end'],
                    'context':p['context'],'chunk_kind':p['kind']} if p.get('parent_id') else {})}
                for p in candidates]
            if request.entity_id:
                output_graph = shared_graph if shared_graph is not None and request.graph_depth == 1 else self.graph_search(request.entity_id, as_of, depth=request.graph_depth,
                    predicates=request.graph_predicates,direction=request.graph_direction,review=request.graph_review)
                graph_edges = output_graph['edges'][:80]
                if output_graph['truncated'] or len(output_graph['edges'])>80:status='graph_window_truncated'
                rows += [{'result_state': 'retrieval_candidate', **e}
                         for e in graph_edges
                         if not request.document_id or e['source_id'] == request.document_id]
        elif request.operation == 'outline':
            result = self.read(request.document_id, as_of, start=request.offset, limit=request.limit)
            rows = [{'result_state':'retrieval_candidate', 'writer_citable':False,
                'document_id':p['source_id'], 'node_id':p['id'], 'locator':p['locator'],
                'content_characters':len(p['body']), 'parent_node_id':p.get('parent_id'),
                'context':p.get('context'),
                'readback':{'source_space':'library','operation':'read','document_id':p['source_id'],'node_id':p['id']}}
                for p in result['items']]
            table = 'retrieval_chunks' if self.has_retrieval_chunks else 'passages'
            total = self._query(f'SELECT COUNT(*) AS n FROM {table} WHERE source_id=?',
                (request.document_id,))[0]['n'] if result['status']=='readable' else 0
            return self._result(request, rows, result['status'], total=total, next_offset=result.get('next_start'))
        elif request.operation == 'observations':
            rows=[{'result_state':'retrieval_candidate', **o, 'numeric_fact_authority':False,
                'readback':{'source_space':'library','operation':'read','document_id':o['source_id']}}
                for o in self.observations(request.entity_id,as_of)]
        else:
            focused = bool(request.query.strip() and not request.node_id and request.operation == "read")
            result = self.read(request.document_id, as_of, start=0 if focused else request.offset,
                               limit=1 if focused else request.limit)
            status = result['status']
            source = result.get('source', {})
            passages = result['items']
            if focused and status == "readable":
                hits = self._document_hits(request.document_id, request.query.split(), as_of)
                hits = [p for p in hits if p["source_id"] == request.document_id]
                passages = hits[request.offset:request.offset+request.limit]
            if request.node_id:
                # Exact node lookup is independent of document pagination.
                passages = self._query('SELECT * FROM passages WHERE id=? AND source_id=?', (request.node_id, request.document_id)) if status == 'readable' else []
                if not passages and status=='readable' and self.has_retrieval_chunks:
                    passages=self._query('SELECT * FROM retrieval_chunks WHERE id=? AND source_id=?',(request.node_id,request.document_id))
                    # read() emits PASSAGE::<chunk ID> as its citation identity.
                    # Accept that exact emitted identity within the same source;
                    # do not drop source eligibility/as-of checks or fuzzy-match.
                    if not passages and request.node_id.startswith('PASSAGE::'):
                        passages=self._query('SELECT * FROM retrieval_chunks WHERE id=? AND source_id=?',
                            (request.node_id[len('PASSAGE::'):],request.document_id))
                if not passages and status == 'readable':
                    status = 'unknown_node'
            adjacent = None
            if request.node_id and request.operation == "read" and len(passages) == 1:
                adjacent = self._next_fragment(passages[0])
                if adjacent and request.limit > 1:
                    passages = [passages[0], adjacent]
            rows = []
            used = 0
            for p in passages:
                if used + len(p['body']) > request.max_characters:
                    break
                used += len(p['body'])
                rows.append({'result_state': 'source_bound_passage', 'document_id': p['source_id'],
                    'node_id': p['id'], 'passage_id': p['id'] if p['id'].startswith('PASSAGE::') else 'PASSAGE::' + p['id'], 'passage': p['body'],
                    'readback': {'source_space':'library','operation':'read','document_id':p['source_id'],'node_id':p['id']},
                    'content_sha256': p['digest'], 'source_url': source['url'], 'writer_citable': True,
                    'numeric_fact_authority': False, 'source_locator': {'document_id': p['source_id'],
                        'node_id': p['id'], 'locator': p['locator'], 'source_url': source['url'], 'content_sha256': p['digest']},
                    'publication_date': source['published_at'], 'authority_note': 'Source text; preserve population, period, unit and qualifiers. Graph edges do not confer authority.'})
                if p.get('parent_id'):
                    headers = self._continued_headers(p)
                    if headers:
                        rows[-1]["statement_headers"] = headers
                    rows[-1].update(parent_node_id=p['parent_id'],source_char_start=p['char_start'],source_char_end=p['char_end'],
                        context=p['context'],chunk_kind=p['kind'],chunk_flags=json.loads(p['flags']),
                        parent_readback={'source_space':'library','operation':'read','document_id':p['source_id'],'node_id':p['parent_id']})
                    neighbors=self._query('SELECT id,ordinal FROM retrieval_chunks WHERE parent_id=? AND ordinal IN (?,?) ORDER BY ordinal',
                        (p['parent_id'],p['ordinal']-1,p['ordinal']+1))
                    rows[-1]['context_readbacks']=[{'direction':'previous' if n['ordinal']<p['ordinal'] else 'next',
                        'source_space':'library','operation':'read','document_id':p['source_id'],'node_id':n['id']} for n in neighbors]
                    if adjacent and p["id"] != adjacent["id"]:
                        rows[-1]["context_readbacks"].append(dict(direction="next",source_space="library",
                            operation="read",document_id=p["source_id"],node_id=adjacent["id"]))
                    elif adjacent:
                        rows[-1]["continues_node"] = passages[0]["id"]
            if passages and not rows:
                if self.has_retrieval_chunks and request.node_id and not passages[0].get('parent_id'):
                    children=self._query('SELECT id,source_id,parent_id,char_start,char_end,context,digest,body FROM retrieval_chunks WHERE parent_id=? ORDER BY ordinal LIMIT ? OFFSET ?',
                        (request.node_id,request.limit,request.offset))
                    if children:
                        total=self._query('SELECT count(*) AS n FROM retrieval_chunks WHERE parent_id=?',(request.node_id,))[0]['n']
                        return self._result(request,[{'result_state':'retrieval_candidate','node_id':c['id'],
                            'document_id':c['source_id'],'parent_node_id':c['parent_id'],'source_char_start':c['char_start'],
                            'source_char_end':c['char_end'],'context':c['context'],'preview':c['body'][:300],'digest':c['digest'],
                            'readback':{'source_space':'library','operation':'read','document_id':c['source_id'],'node_id':c['id']}} for c in children],
                            'parent_exceeds_character_budget_use_child_readbacks',total=total,
                            next_offset=request.offset+len(children) if request.offset+len(children)<total else None)
                # Keep the caller's size limit. Give an exact same-source retry
                # without turning an unread node into evidence or doing a new search.
                first = passages[0]
                needed = len(first['body'])
                attempt = dict(required_characters=needed, requested_characters=request.max_characters)
                if needed <= 80000:
                    status = 'block_exceeds_character_budget_increase_max_characters'
                    attempt['readback'] = dict(source_space='library', operation='read',
                        document_id=request.document_id, node_id=first['id'], max_characters=needed)
                    hint = (f' This exact node requires max_characters={needed}. Copy '
                            'execution_receipt.attempts[0].readback with the same disclosure cutoff. '
                            'No new search is needed.')
                else:
                    status = 'block_exceeds_maximum_read_size'
                    hint = f' This node needs {needed} characters, above the 80000 limit. Seek a smaller source node.'
                return self._result(request, [], status, total=0, next_offset=None,
                                    attempts=(attempt,), hint=hint)
            if focused and status == "readable":
                following = request.offset + len(rows)
                return self._result(request, rows, status, total=len(hits),
                                    next_offset=following if following < len(hits) else None,
                                    hint=" Ranked within this document only (up to 40 hits). "
                                         "No match is not proof of absence. Keep query unchanged when paging.")
            table='retrieval_chunks' if self.has_retrieval_chunks else 'passages'
            total = self._query(f'SELECT COUNT(*) AS n FROM {table} WHERE source_id=?', (request.document_id,))[0]['n'] if status == 'readable' else 0
            return self._result(request, rows, status, total=len(rows) if request.node_id else total,
                next_offset=None if request.node_id or status != 'readable' or request.offset+len(rows)>=total else request.offset+len(rows))
        total = len(rows)
        return self._result(request, rows[request.offset:request.offset+request.limit], status, total=total,
            next_offset=request.offset+request.limit if request.offset+request.limit < total else None)

    def _result(self, request, rows, status, *, total, next_offset, attempts=(), hint=''):
        value = {'request': request.model_dump(mode='json'), 'status': status, 'items': rows, 'snapshot': self.manifest['sha256']}
        digest = sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        guidance = hint
        if request.operation == 'search':
            guidance = (' Previews are navigation only. Use the returned readback as the next request with '
                        'the same disclosure cutoff to read the original before citing. Do not repeat a matching '
                        'search to read text. preview_start, preview_end and match_offset are zero-based characters '
                        'within the node, end exclusive. A null match_offset means no literal term was found.')
        receipt_status = 'ok' if rows else 'scope_ineligible' if status == 'ineligible_vintage_or_date' else 'coverage_boundary' if status not in {'ok', 'readable'} else 'zero_results'
        return SourceDocumentResult(operation=request.operation, items=tuple(rows), total_matches=total,
            next_offset=next_offset, source_snapshot_sha256=self.manifest['sha256'],
            notice=f'Library status={status}; graph candidates are not causal facts. Indexed scope only, not exhaustive public availability. Follow readback or evidence source_id as document_id and evidence id as node_id to read originals. Search returns up to40 lexical candidates; graph expansion capped at80 edges and2 hops. Structured observations retain source/period/unit but are not S2 authority.' + guidance,
            execution_receipt=SourceExecutionReceipt(receipt_id='EXEC::'+digest,
                operation='read' if request.operation=='read' else 'search', status=receipt_status,
                provider_receipt_digest=digest, document_id=request.document_id, attempts=attempts))
