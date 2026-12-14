"""Recover primary statement observations from a bound inline XBRL original."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import re

from lxml import html

_NET = re.compile(r'^(?:us-gaap:NetCashProvidedByUsedIn|ifrs-full:CashFlowsFromUsedIn)(Operating|Investing|Financing)Activities$')
_EQUITY = {'LiabilitiesAndStockholdersEquity','EquityAndLiabilities'}


def text(el):
    return ' '.join(el.text_content().split())


def select_tables(doc):
    """Find primary statements by their totals, allowing page continuations."""
    groups = []
    for table in doc.iter('table'):
        tags = {f.get('name','') for f in table.iter('ix:nonfraction')}
        if tags:
            groups.append((table,{tag.split(':')[-1] for tag in tags},
                           {m[1] for tag in tags if (m := _NET.fullmatch(tag))}))
    result, cash = {}, []
    for i,(table,keys,nets) in enumerate(groups):
        following = groups[i+1][1] if i+1 < len(groups) else set()
        if 'balance' not in result and 'Assets' in keys and (keys | following) & _EQUITY:
            result['balance'] = [table] if keys & _EQUITY else [table,groups[i+1][0]]
        if ('income' not in result and not nets and
                keys & {'ProfitLoss','NetIncomeLoss','NetIncomeLossAvailableToCommonStockholdersBasic'} and
                any(re.search('IncomeTax|EarningsPerShare|ProfitLossBeforeTax|BasicEarnings',k) for k in keys)
                and len(keys) >= 8):
            result['income'] = [table]
            if 'BasicEarningsLossPerShare' in following and 'BasicEarningsLossPerShare' not in keys:
                result['income'].append(groups[i+1][0])
        if nets:
            parts, found = [], set()
            for other,_,sections in groups[i:i+3]:
                if not sections or sections & found:
                    break
                found.update(sections)
                parts.append(other)
            if len(found) >= 2:
                cash.append((len(found),sum(sum(1 for _ in t.iter('ix:nonfraction')) for t in parts),parts))
    if cash:
        result['cashflow'] = max(cash,key=lambda a:a[:2])[2]
    return result


def amounts(f, td):
    raw = text(f).strip('$ ').replace(',', '').replace('−','-')
    if f.get('format','').lower().endswith(':fixed-zero') or (
            raw in ('—','-','–') and 'zero' in f.get('format','').lower()):
        raw = '0'
    if f.get('format','').lower().endswith(':numwordsen'):
        words = 'zero one two three four five six seven eight nine ten'.split()
        word = raw.casefold()
        if word in ('no','none','nil'):
            raw = '0'
        elif word in words:
            raw = str(words.index(word))
        elif word=='twenty':
            raw = '20'
    scale = f.get('scale','0')
    if not re.fullmatch(r'-?\d+(?:\.\d+)?',raw) or not re.fullmatch(r'-?\d{1,2}',scale):
        return None
    value = abs(Decimal(raw).scaleb(int(scale)))
    negative = text(td).replace(' ','').lstrip('$').startswith(('(','−','-')) or raw.startswith('-')
    return (format(-value if negative else value,'f'),format(-value if f.get('sign')=='-' else value,'f'))


def parse(raw, cutoff, cik):
    doc = html.fromstring(raw,parser=html.HTMLParser(no_network=True,encoding='utf-8'))
    contexts, units, skipped = {}, {}, defaultdict(int)
    for c in doc.iter('xbrli:context'):
        attrs = {n.tag.split(':')[-1]:text(n) for n in c.iter() if isinstance(n.tag,str) and n.tag.startswith('xbrli:')}
        dims = sorted((m.get('dimension',''),text(m)) for m in c.iter('xbrldi:explicitmember','xbrldi:typedmember'))
        contexts[c.get('id')] = (attrs,dims)
    for u in doc.iter('xbrli:unit'):
        measures = [text(m).split(':')[-1] for m in u.iter('xbrli:measure')]
        if len(measures)==1 or (len(measures)==2 and next(u.iter('xbrli:divide'),None) is not None):
            units[u.get('id')] = '/'.join(measures)
    observations = []
    for sheet, tables in select_tables(doc).items():
        position = 0
        for table in tables:
            for tr in table.iter('tr'):
                position += 1
                cells = list(tr.iter('td'))
                label = next((text(c) for c in cells if text(c)), '')
                for f in tr.iter('ix:nonfraction'):
                    td = next(f.iterancestors('td'),None)
                    if td is None or not label:
                        skipped['label'] += 1
                        continue
                    if f.get('xsi:nil') in ('true','1'):
                        skipped['nil'] += 1
                        continue
                    ctx,dims = contexts.get(f.get('contextref'),({},[]))
                    if not cik or ctx.get('identifier','').lstrip('0') != cik.lstrip('0'):
                        skipped['other_issuer'] += 1
                        continue
                    instant,start = ctx.get('instant'),ctx.get('startdate')
                    end = instant or ctx.get('enddate')
                    values = amounts(f,td)
                    unit = units.get(f.get('unitref'))
                    name = f.get('name','')
                    if not values or not unit or not end or end>cutoff or not (instant or start) or ':' not in name:
                        skipped['unresolved:'+name+':'+f.get('format','')] += 1
                        continue
                    namespace,concept = name.split(':',1)
                    observations.append(dict(sheet=sheet,ordinal=position,concept=concept,taxonomy=namespace,
                        label=label,unit=unit,period_start=start,period_end=end,dimensions=dims,
                        context=f.get('contextref'),locator=f.get('id'),in_label=td==cells[0],
                        displayed=values[0],tagged=values[1]))
    # An opening instant is a fact at its own date, never a duration fact.
    starts = {r['period_start'] for r in observations if r['sheet']=='cashflow' and
              r['period_end']==cutoff and _NET.fullmatch(r['taxonomy']+':'+r['concept']) and r['period_start']}
    opening = {(date.fromisoformat(s)-timedelta(days=1)).isoformat():s for s in starts}
    for r in observations:
        end = r['period_end']
        r['current'] = end==cutoff
        if r['sheet']=='cashflow' and not r['period_start']:
            label = r['label'].lower()
            if end in opening and not re.search(r'\bend(?:ing)?\b',label):
                r.update(current=True,slot='opening',statement_start=opening[end])
            elif end==cutoff and 'beginning' not in label:
                r.update(slot='closing')
    return observations, dict(skipped)
