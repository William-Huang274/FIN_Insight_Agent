"""Reuse a published BM25 lead-in score for its proven original table."""

from collections import defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import zlib

from .sec_table_search import table_context
from .text import tokenize

FORMAT = 'original-table-lexical-context.v1'
_GENERIC = set('a an and as at by of to the for from in by or on is are under with year years ended ending '
               'three six nine months month quarter quarterly net total table amount fiscal per current'.split())


def normalized(text):
    return ' '.join(text.split())


def build(release, original_bytes):
    """The caller supplies exact original HTML keyed by the published raw SHA."""
    from lxml import html
    release = Path(release)
    index = json.loads((release/'index.json').read_bytes())
    sqlite = release/'navigation.sqlite'
    with sqlite.open('rb') as stream:
        from hashlib import file_digest
        digest = file_digest(stream, 'sha256').hexdigest()
    if index['navigation_index']['sha256'] != digest:
        raise ValueError('table_lexical_context_wrong_navigation')
    expected = {r['node_id']:r for r in index['records']}
    contents, tables = defaultdict(lambda:defaultdict(list)), defaultdict(list)
    with closing(sqlite3.connect(sqlite.resolve().as_uri()+'?mode=ro',uri=True)) as database:
        for node_id, packed in database.execute('SELECT node_id,payload FROM nodes'):
            raw = zlib.decompress(packed)
            row = json.loads(raw)
            record = expected[node_id]
            if sha256(raw).hexdigest() != record['navigation_sha256'] or row['parent_document_id']!=record['document_id']:
                raise ValueError('table_lexical_context_invalid_navigation_row')
            raw_digest = row.get('raw_body_sha256')
            doc = record['document_id']
            body = normalized(row['content'])
            if info := row.get('original_source',{}).get('original_table'):
                if (info['raw_sha256']!=raw_digest or
                        info['original_table_id']!=raw_digest+':'+info['original_xpath']):
                    raise ValueError('table_lexical_context_original_mismatch')
                tables[(doc,raw_digest)].append((node_id,info,body))
            elif len(body) <= 350:
                contents[doc][body].append(node_id)
    links, counts = {}, defaultdict(int)
    for (doc, raw_digest), views in tables.items():
        counts['tables'] += len(views)
        if raw_digest not in original_bytes:
            counts['missing_original_tables'] += len(views)
            continue
        raw = original_bytes[raw_digest]()
        if sha256(raw).hexdigest()!=raw_digest:
            raise ValueError('table_lexical_context_source_mismatch')
        original = html.fromstring(raw)
        for node_id, info, body in views:
            lead, notes = table_context(original, info['original_xpath'], body,
                                        explicit_lead_ins=True, include_note_heading=True)
            counts['marked_adjacent_notes'] += len(notes)
            if not lead:
                continue
            counts['explicit_lead_ins'] += 1
            if body.startswith(normalized(lead['text'])):
                counts['already_in_table_body'] += 1
                continue
            ids = contents[doc][normalized(lead['text'])]
            combined = False
            if not ids and (heading := lead.get('heading')):
                ids = contents[doc][normalized(heading['text'] + ' ' + lead['text'])]
                combined = len(ids) == 1
            if len(ids)!=1 or ids[0]==node_id:
                counts['lead_not_uniquely_indexed'] += 1
                continue
            anchors = sorted({t for t in tokenize(body) if len(t)>2 and t.isalpha() and t not in _GENERIC}
                             -set(tokenize(lead['text'])))
            if not anchors:
                continue
            links[node_id] = {'lead_node_id':ids[0], 'xpath':lead['xpath'], 'raw_sha256':raw_digest,
                              'lead_text_sha256':sha256(lead['text'].encode()).hexdigest(),
                              'anchor_terms':anchors, 'table_xpath':info['original_xpath']}
            if combined:
                links[node_id]['heading_xpath'] = heading['xpath']
                counts['lead_in_combined_with_original_note_heading'] += 1
    return {'format':FORMAT,'navigation_sha256':digest,'links':links,'counts':dict(counts)}


def apply(rows, terms, scores, overlap, *, data, navigation_digest, question):
    """Use table lead-ins for ordinary searches; preserve footnote ranking."""
    if data['navigation_sha256']!=navigation_digest:
        raise ValueError('table_lexical_context_wrong_navigation')
    if re.search(r'\bfootnotes?\b|脚注|註腳', question, re.I):
        return []
    positions = {row['node_id']:i for i,row in enumerate(rows)}
    authorized_hits = set(overlap)
    active = set(terms)
    found = []
    for n, proof in data['links'].items():
        left = positions.get(n)
        right = positions.get(proof['lead_node_id'])
        if left not in authorized_hits or right not in authorized_hits or scores[right]<=0:
            continue
        if rows[left]['parent_document_id']!=rows[right]['parent_document_id']:
            raise ValueError('table_lexical_context_cross_document')
        if not active.intersection(proof['anchor_terms']):
            continue
        bonus = min(12.0,float(scores[right]))*.70
        scores[left] += bonus
        found.append({'node_id':n, 'lead_node_id':proof['lead_node_id'],
                      'lead_xpath':proof['xpath'],'source_sha256':proof['raw_sha256'],'lexical_context_bonus':round(bonus,6)})
        if 'heading_xpath' in proof:
            found[-1]['heading_xpath'] = proof['heading_xpath']
    return found
