"""Derive searchable text from a verified SEC physical table reading layer.

The original rows, span and XPath are retained. A search hit is a locator;
the publisher's cells do not acquire inferred column roles or fact authority.
"""
import re
from hashlib import sha256
from .scoped_evidence import table_period_headers

_CELL_NUMBER = re.compile(r'^\s*\(?[-−]?\d[\d,.%]*\)?\s*$')
_NOTE = re.compile(r'^\s*(\((?:[a-z]|\d{1,2})\))\s*(\S.*)', re.I | re.S)
_LEAD_IN = re.compile(r'\b(?:the following table|the table below)\b', re.I)
_EXPLICIT_LEAD_IN = re.compile(r'\b(?:was|were|is|are|summarized)\s+as follows\s*:\s*$', re.I)
_NOTE_HEADING = re.compile(r'Note\s+\d{1,2}[A-Z]?\s*[-–—.:]\s*\S.{0,100}', re.I)


def table_search_objects(artifact, original_raw=None):
    proof = artifact.get('source_table_reading') or {}
    raw_digest = artifact.get('source_sha256')
    if (proof.get('version') != 'original_physical_table_reading.v2'
            or proof.get('source_sha256') != raw_digest):
        return
    original = None
    if original_raw is not None:
        if sha256(original_raw).hexdigest() != raw_digest:
            raise ValueError('sec_table_source_digest_mismatch')
        from lxml import html
        original = html.fromstring(original_raw)
    for table in proof['tables']:
        source_id = table['source_id']
        if not isinstance(raw_digest, str) or not source_id.startswith(raw_digest + ':/'):
            continue
        block = artifact['blocks'][table['block']]
        if block.get('source_container_id') != source_id or block.get('kind') != 'table':
            continue
        rows = [[cell['text'].strip() for cell in row['cells'] if cell['text'].strip()]
                for row in table['original_rows']]
        # Reject layout tables with no labeled value row. A year or currency
        # string is preserved in the original, never assigned as a period here.
        if not any(len(row) > 1 and re.search('[A-Za-z]', row[0]) and
                   any(_CELL_NUMBER.fullmatch(cell) for cell in row[1:]) for row in rows):
            continue
        body = '\n'.join(' | '.join(row) for row in rows if row)
        if not body:
            continue
        xpath = source_id.split(':', 1)[1]
        context, notes = table_context(original, xpath, body)
        if context:
            body = context['text'] + '\n\n' + body
        if notes:
            body += '\n\n' + '\n'.join(n['text'] for n in notes)
        yield dict(id=sha256((source_id + '\0' + body).encode()).hexdigest(),
                   block=table['block'], body=body, original_table_id=source_id,
                   original_xpath=xpath, original_span=table['original_span'],
                   raw_sha256=raw_digest, original_row_count=len(rows),
                   original_context=context, original_notes=notes,
                   original_period_headers=table_period_headers(table['original_rows']),
                   normalized_grid_coordinates_authorized=table['normalized_grid_coordinates_authorized'],
                   logical_header_roles_verified=table['logical_header_roles_verified'],
                   numeric_fact_authority=False)


def table_context(original, xpath, table_text, *, explicit_lead_ins=False, include_note_heading=False):
    """Carry an explicit lead-in and consecutive adjacent referenced notes."""
    if original is None:
        return None, []
    from lxml.etree import XPathError
    # lxml's HTML parser keeps inline-XBRL names literal, not namespace-bound.
    selector = re.sub(r'/([a-z][a-z0-9_-]*:[a-z][a-z0-9_-]*)', r"/*[name()='\1']", xpath)
    try:
        nodes = original.getroottree().xpath(selector)
    except XPathError:
        return None, []
    if len(nodes) != 1 or nodes[0].tag != 'table':
        return None, []
    table = nodes[0]
    tree = table.getroottree()
    def adjacent(node, step):
        sibling = step(node)
        # Empty paragraphs are common SEC layout spacers. Never cross a
        # populated element, media or another table.
        while (sibling is not None and sibling.tag == 'p' and not sibling.text_content().strip()
               and all(child.tag in ('span','br','b','i','em','strong') for child in sibling.iterdescendants())):
            sibling = step(sibling)
        return sibling
    before = adjacent(table, lambda n:n.getprevious())
    context = None
    if before is not None and before.tag in ('p', 'div'):
        text = ' '.join(' '.join(before.itertext()).split())
        if (len(text) <= 350 and (not explicit_lead_ins or before.find('.//table') is None)
                and (_LEAD_IN.search(text) or (explicit_lead_ins and _EXPLICIT_LEAD_IN.search(text)))):
            context = {'xpath': tree.getpath(before), 'text':text}
            if include_note_heading:
                cursor = before
                for _ in range(4):
                    previous = adjacent(cursor, lambda n: n.getprevious())
                    if previous is not None:
                        if (previous.tag in ('p', 'h2', 'h3', 'h4') and previous.find('.//table') is None
                                and not (previous.tail or '').strip()):
                            heading = ' '.join(' '.join(previous.itertext()).split())
                            if _NOTE_HEADING.fullmatch(heading):
                                context['heading'] = {'text': heading, 'xpath': tree.getpath(previous)}
                        break
                    cursor = cursor.getparent()
                    if cursor is None or cursor.tag not in ('div', 'ix:nonnumeric', 'ix:continuation'):
                        break
                    # A wrapper may be crossed only at its opening. Any
                    # visible text before the heading/lead stops this proof.
                    if (cursor.text or '').strip():
                        break
    notes = []
    after = adjacent(table, lambda n:n.getnext())
    used = set()
    while after is not None and after.tag in ('div', 'p'):
        text = ' '.join(' '.join(after.itertext()).split())
        match = _NOTE.fullmatch(text)
        if (not match or match[1] in used or match[1] not in table_text or len(notes) >= 20
                or after.find('.//table') is not None):
            break
        notes.append({'xpath':tree.getpath(after), 'marker':match[1], 'text':text})
        used.add(match[1])
        after = adjacent(after, lambda n:n.getnext())
    return context, notes


def _parsed_table_context(text, start):
    # Only an explicit, complete, immediately preceding source line can
    # describe this table. The table itself retains its visible headers.
    window_start = max(0, start - 512)
    prefix = text[window_start:start].rstrip()
    line_start = prefix.rfind('\n') + 1
    if line_start or window_start == 0:
        line = prefix[line_start:].strip()
        if len(line) <= 350 and (_LEAD_IN.search(line) or _EXPLICIT_LEAD_IN.search(line)) and '[TABLE:' not in line:
            return line
    return 'Table'


def include_complete_table_windows(bundle):
    """Add complete table windows to new captures of verified parsed originals.

    Existing chunks and source offsets keep their IDs. The table windows use
    the maintained parser's explicit delimiters, with no guessed geometry.
    """
    if 'node_recovery' in bundle:
        return bundle
    from .library_source_bundle import text_digest, validate_bundle_text
    from .source_structure import TABLE, NOTE
    text = bundle['text']
    if '[TABLE:' not in text:
        return bundle
    validate_bundle_text(bundle)
    parents, chunks = list(bundle['parents']), list(bundle['chunks'])
    existing = {(row['source_char_start'], row['source_char_end']) for row in chunks}
    for match in TABLE.finditer(text):
        if '[TABLE:' in match[1] or not any(_CELL_NUMBER.fullmatch(cell)
                for line in match[1].splitlines() for cell in line.split('|')[1:]):
            continue
        start, end = match.span()
        notes_end = end
        markers = set()
        while note := NOTE.match(text, notes_end):
            marker = note[1]
            if marker in markers or f'({marker})' not in match[1] or len(markers) >= 20:
                break
            markers.add(marker)
            notes_end = note.end()
        if (start, notes_end) in existing:
            continue
        body = text[start:notes_end]
        identifier = 'SEC-TABLE::' + text_digest(bundle['source']['id'] + ':' + str(start) + ':' + body)
        locator = f'Original parsed table chars {start}-{notes_end}'
        context = _parsed_table_context(text, start)
        value = {'source_id':bundle['source']['id'], 'locator':locator, 'body':body, 'digest':text_digest(body),
                 'source_char_start':start, 'source_char_end':notes_end}
        parents.append(dict(value, id=identifier))
        chunks.append(dict(value, id=identifier+':chunk', parent_id=identifier, char_start=0, char_end=len(body),
                           context=context, embedding_input_sha256=text_digest(context+'\n'+body),
                           parsed_table_window={'table_end':end, 'notes_end':notes_end, 'numeric_fact_authority':False}))
    return {**bundle,'parents':parents,'chunks':chunks}
