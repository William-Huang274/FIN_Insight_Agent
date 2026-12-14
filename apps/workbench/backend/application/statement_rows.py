"""Read the issuer's visible cash flow rows, separately from normalized facts."""
import hashlib
import re
import sqlite3
import zlib
from collections import defaultdict
from itertools import chain
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from lxml import html

_NET = re.compile(r"^(?:us-gaap:NetCashProvidedByUsedIn|ifrs-full:CashFlowsFromUsedIn)(Operating|Investing|Financing)Activities$")
_GROUPS = ('经营活动', '投资活动', '筹资活动', '现金变动与调节', '补充披露')


def _text(node):
    return ' '.join(node.text_content().split())


def _number(fact):
    """Parentheses in the statement and sign in XBRL are independent."""
    raw = _text(fact).strip('$ ').replace(',', '').replace('−', '-')
    if fact.get('xsi:nil') in ('true', '1'):
        return None
    if raw in ('—', '-', '–') and 'zero' in fact.get('format', '').lower():
        raw = '0'
    if not re.fullmatch(r'-?\d+(?:\.\d+)?', raw):
        return None
    scale = fact.get('scale', '0')
    if not re.fullmatch('-?\\d{1,2}', scale):
        return None
    value = abs(Decimal(raw).scaleb(int(scale)))
    td = next(fact.iterancestors('td'), None)
    if td is None:
        return None
    cell = _text(td).replace(' ', '').lstrip('$')
    negative = cell.startswith(('(', '−', '-')) or raw.startswith('-')
    return (format(-value if negative else value, 'f'),
            format(-value if fact.get('sign') == '-' else value, 'f'))


def extract(raw, end):
    doc = html.fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf-8'))
    contexts, units, tables = {}, {}, defaultdict(set)
    for node in doc.iter('xbrli:context', 'xbrli:unit', 'ix:nonfraction'):
        if node.tag == 'xbrli:context':
            ctx = {e.tag: _text(e) for e in node.iter() if e.tag in (
                'xbrli:startdate', 'xbrli:enddate', 'xbrli:instant')}
            contexts[node.get('id')] = ctx
        elif node.tag == 'xbrli:unit':
            currency = _text(node)
            if re.fullmatch(r'iso4217:[A-Z]{3}', currency, re.I):
                units[node.get('id')] = currency[-3:].upper()
        elif node.tag == 'ix:nonfraction':
            net = _NET.match(node.get('name', ''))
            if net:
                table = next(node.iterancestors('table'), None)
                if table is not None:
                    tables[table].add(net[1])
    # A page break can split the primary statement into several adjacent tables.
    # Don't prefer a short parent-only summary just because it fits on one page.
    financial = [t for t in doc.iter('table') if next(t.iter('ix:nonfraction'), None) is not None]
    blocks = []
    for i, table in enumerate(financial):
        if table not in tables:
            continue
        block, sections = [], set()
        for part in financial[i:i+3]:
            if part not in tables or sections.intersection(tables[part]):
                break
            sections.update(tables[part])
            block.append(part)
        if len(sections) >= 2:
            size = sum(sum(1 for _ in t.iter('ix:nonfraction')) for t in block)
            blocks.append((len(sections), size, block))
    if not blocks:
        return [], 0
    selected = max(blocks, key=lambda b: b[:2])[2]
    periods = set()
    for f in chain.from_iterable(t.iter('ix:nonfraction') for t in selected):
        ctx = contexts.get(f.get('contextref'), {})
        if _NET.match(f.get('name', '')) and ctx.get('xbrli:enddate') == end and ctx.get('xbrli:startdate'):
            periods.add(ctx['xbrli:startdate'])
    if not periods:
        return [], 0
    opening = {(date.fromisoformat(start)-timedelta(days=1)).isoformat():start for start in periods}
    rows, skipped, group = [], 0, 0
    for tr in chain.from_iterable(t.iter('tr') for t in selected):
        cells = list(tr.iter('td'))
        if not cells:
            continue
        label = next((_text(td) for td in cells if _text(td)), '')
        low = label.lower()
        facts = list(tr.iter('ix:nonfraction'))
        if group != 4 and ('supplemental' in low or 'non-cash investing' in low):
            group = 4
        elif group != 4 and ('exchange rate' in low or 'effect of exchange' in low or
                             'beginning of' in low or 'at the beginning' in low or
                             re.search(r'net (increase|decrease|change).*cash', low)):
            group = 3
        if not facts and group < 3:
            for i, word in enumerate(('operating', 'investing', 'financing', 'exchange rate', 'supplemental')):
                if word in low and ('activit' in low or i >= 3 or 'cash flow' in low or low.strip(':') == word):
                    group = i
            continue
        for f in facts:
            ctx = contexts.get(f.get('contextref'), {})
            instant = ctx.get('xbrli:instant')
            start = ctx.get('xbrli:startdate')
            slot = ''
            if instant in opening and not re.search(r'\bend(?:ing)?\b', low):
                starts, slot = [opening[instant]], 'opening'
            elif instant == end and 'beginning' not in low:
                starts, slot = sorted(periods), 'closing'
            elif ctx.get('xbrli:enddate') == end and start in periods:
                starts = [start]
            else:
                continue
            unit = units.get(f.get('unitref'))
            value = _number(f)
            name = f.get('name', '')
            if not unit and next(f.iterancestors('td'), None) == cells[0]:
                continue  # e.g. a rate tagged inside the row label
            if not unit or value is None or not label or ':' not in name:
                skipped += 1
                continue
            taxonomy, concept = name.split(':', 1)
            net = _NET.match(name)
            if net:
                group = ('Operating', 'Investing', 'Financing').index(net[1])
            for period_start in starts:
                rows.append(dict(taxonomy=taxonomy, concept=concept, unit=unit, label=label,
                                 period_start=period_start, period_end=end, instant=instant,
                                 slot=slot, value=value[0], tagged_value=value[1], locator=f.get('id'),
                                 account_labels=['现金流量表', _GROUPS[group]],
                                 account_path='cashflow/net' if _NET.match(name) else 'cashflow'))
    return rows, skipped


def filings(db, entity_id, offset=0, limit=100):
    return db.execute("""
        SELECT f.accession,f.form,f.filed_at,f.period_end,f.source_id,c.digest,c.body_zlib
        FROM filing_catalog f JOIN sources s ON s.id=f.source_id AND s.url=f.url
        JOIN raw_captures c ON c.url=s.url AND c.status=200
        WHERE f.entity_id=? AND f.form IN ('10-Q','10-K','10-Q/A','10-K/A','20-F','20-F/A')
          AND s.access_state='readable' AND f.period_end IS NOT NULL
        ORDER BY f.filed_at DESC,f.accession DESC LIMIT ? OFFSET ?""", (entity_id,limit,offset))


def read_filing(filing):
    raw = zlib.decompress(filing['body_zlib'])
    if hashlib.sha256(raw).hexdigest() != filing['digest']:
        raise ValueError('原件摘要不匹配')
    rows, skipped = extract(raw, filing['period_end'])
    for r in rows:
        r.update({k:filing[k] for k in ('form','accession','filed_at','source_id')})
        r['report_end'] = filing['period_end']
        r['source_sha256'] = filing['digest']
    return rows, skipped


def coverage(path):
    """Channel availability for the directory, cached per verified release."""
    result = {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, column, channel in (
                ('financial_points', 'entity_id', 'financial'),
                ('market_prices', 'entity_id', 'prices'),
                ('institution_positions', 'manager_id', 'positions')):
            if table in names:
                for (entity,) in db.execute(f'SELECT DISTINCT {column} FROM {table}'):
                    result.setdefault(entity, []).append(channel)
        if {'filing_catalog', 'sources','raw_captures'} <= names:
            for (entity,) in db.execute("""
                SELECT DISTINCT entity_id FROM filing_catalog f
                JOIN sources s ON s.id=f.source_id AND s.url=f.url AND s.access_state='readable'
                JOIN raw_captures c ON c.url=f.url AND c.status=200
                WHERE f.form IN ('10-Q','10-K','10-Q/A','10-K/A','20-F','20-F/A') AND f.period_end IS NOT NULL"""):
                result.setdefault(entity, []).append('original')
    return result


def cash_flows(path, entity_id, offset=0):
    items = []
    parsed = available = skipped = 0
    more = None
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {'filing_catalog','sources','raw_captures'} <= names:
            for f in filings(db, entity_id, offset, 4):
                if available == 3:
                    more = offset + 3
                    break
                available += 1
                rows, missing = read_filing(f)
                parsed += bool(rows)
                skipped += missing
                items.extend(rows)
    return dict(items=items, total=len(items), next_offset=more, parsed=parsed,
                available=available, skipped=skipped)
