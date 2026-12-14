"""Source-local evidence preferences for scoped lexical search.

The preferences consume visible wording. They never filter a source, infer a
fiscal calendar, or assign financial authority to a row or a quoted value.
"""
from dataclasses import dataclass
import re

from .text import tokenize


_SPAN = {
    'quarter': r'\b(?:three[- ]months?|quarter|Q[1-4])\b|季度|本季|财季|当季',
    'half': r'\b(?:six[- ]months?|(?:first|second)[- ]hal(?:f|ves)|half[- ]year)\b|半年',
    'nine_months': r'\bnine[- ]months?\b|九个月',
    'year_to_date': r'\b(?:year[- ]to[- ]date|YTD)\b|年初至今|年度累计',
    'year': r'\b(?:(?:full|whole)[- ]year|twelve[- ]months?|years?\s+ended)\b|全年',
}
_PERIOD_HEADER = re.compile(r'\b(?:ended|ending|year[- ]to[- ]date|YTD|full[- ]year|Q[1-4])\b|截至|累计|全年', re.I)
_FY = re.compile(r'\bFY[- ]?(20\d{2}|\d{2})\b|\bfiscal(?:\s+year)?\s+(20\d{2})\b|(20\d{2})\s*财年', re.I)
_FUTURE = re.compile(r'\b(?:will|would|guidance|forecasts?|outlook|expects?|expected|anticipat\w+|projected)\b|指引|预计|展望', re.I)
_GUIDANCE = re.compile(r'\b(?:guidance|forecasts?|outlook|expects?|expected|anticipat\w+)\b|指引|预计|展望', re.I)
_CAUSE = re.compile(r'\b(?:due to|because|primarily (?:driven by|attributable to)|reflects?|as a result of)\b|由于|因为|主要由', re.I)
_WHY = re.compile(r'\bwhy\b|为什么|为何|原因', re.I)
_LIFETIME = re.compile(r'\b(?:useful (?:life|lives)|depreciat\w+|how many years)\b|使用年限|折旧', re.I)
_YEAR_COUNT = r'(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)'
_DURATION_PAIR = re.compile(rf'\bfrom\s+{_YEAR_COUNT}(?:\s+years?)?\s+to\s+{_YEAR_COUNT}\s+years?\b', re.I)
_DURATION_CHANGE = re.compile(r'\b(?:changed|revised|reduced|increased|decreased|shortened|extended)\b', re.I)
_ROLE = {
    'cfo': re.compile(r'\b(?:CFO|chief financial officer)\b|财务总监|首席财务官', re.I),
    'ceo': re.compile(r'\b(?:CEO|chief executive officer)\b|首席执行官', re.I),
}
_SPOKE = re.compile(r'\b(?:said|stated|commented|reported|noted|added)\b|表示|说', re.I)
_MEASURE = {
    'provisions': re.compile(r'\binventory (?:provisions?|write[- ]downs?)\b|存货拨备|存货减值', re.I),
    'revenue': re.compile(r'\b(?:revenue|net sales)\b|收入|营收', re.I),
    'margin': re.compile(r'\boperating (?:(?:profit|income) )?margins?\b|营业利润率|经营利润率', re.I),
    'eps': re.compile(r'\b(?:EPS|earnings per share|per[- ]share (?:results|earnings))\b|每股收益', re.I),
    'observable_adjustment': re.compile(r'\bobservable[- ](?:price (?:changes?|adjustments?)|(?:changes?|adjustments?) in prices?)\b|可观察价格.{0,8}(?:上调|调整|变动|变化)', re.I),
    'pension_contribution': re.compile(r'\b(?:pension plans?.{0,75}contribut\w+|contribut\w+.{0,100}pension plans?)\b|养老金.{0,12}缴|缴.{0,12}养老金', re.I),
}
_VALUE = re.compile(r'[$€£]\s*\(?\s*[-−]?\s*\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s*(?:%|billion\b|million\b|thousand\b|basis points\b)', re.I)
_CELL_VALUE = re.compile(r'\s*[$€£]?\s*\(?\s*[-−]?\s*[\d,]+(?:\.\d+)?\s*%?\s*\)?\s*')
_COMPARE = re.compile(r'\b(?:versus|compared|prior[- ]year|year[- ](?:over|on)[- ]year|respectively)\b|去年同期|分别|同比', re.I)
_CLAUSE = re.compile(r'(?<=[.!?;])\s+(?=[A-Z\u201c\u2022])|\n+|[。；！？]')
_LOW_INFORMATION = set('amount amounts changes company did expense first fiscal for how much period quarter reported results second total versus was what year years'.split())
_HOLDING_QUERY = re.compile(r'\bwhich (?:holding|investment|company|stake)\b|哪家.{0,8}(?:持股|股份|公司|股权)', re.I)
_NAMED_HOLDING = re.compile(r'\b(?:stock|stake|holding|position|investment) in (?:[A-Z][\w.-]+|[\u3400-\u9fff]{2,})\b')
_REPORTED_YEAR = re.compile(r'(?<!\d)20\d{2}(?!\d)')
_DEBT_PREPAYMENT = re.compile(r'\b(?:debt prepayments?|early debt repayments?)\b|提前偿还债务', re.I)
_PREPAYMENT = re.compile(r'\bprepayments?\b|提前偿还', re.I)
_LOSS = re.compile(r'\bloss(?:es)?\b|损失', re.I)
_GUIDANCE_RANGE = re.compile(r'\branges?\b|区间|范围', re.I)
_DUAL_BASIS = re.compile(r'(?<!\w)non\s*[- ]?\s*gaap(?!\w)|非\s*GAAP', re.I)
_GAAP = re.compile(r'\bGAAP\b', re.I)
_DILUTED = re.compile(r'\bdiluted\b|稀释', re.I)


def fiscal_years(text):
    return {year if len(year) == 4 else '20' + year
            for match in _FY.findall(text) for year in match if year}


def period_spans(text):
    return {kind for kind, pattern in _SPAN.items() if re.search(pattern, text, re.I)}


def table_period_headers(rows):
    """Retain exact original cells that explicitly state a reporting span.

    The first labeled value row closes the header. Mixed spans stay separate;
    the caller can use a single group without guessing a mixed column map.
    """
    result = []
    for row in rows:
        cells = [c for c in row['cells'] if c['text'].strip()]
        if len(cells) > 1 and re.search('[A-Za-z]', cells[0]['text']) and any(
            _CELL_VALUE.fullmatch(c['text']) and not re.fullmatch(r'\s*20\d{2}\s*', c['text'])
            for c in cells[1:]
        ) and not _PERIOD_HEADER.search(cells[0]['text']):
            break
        for cell in cells:
            if not (_PERIOD_HEADER.search(cell['text']) and period_spans(cell['text'])):
                continue
            if 'xpath' in cell:
                result.append({'xpath':cell['xpath'], 'text':cell['text'].strip()})
            elif 'source_char_start' in cell and 'source_char_end' in cell:
                result.append({key:cell[key] for key in ('text','source_char_start','source_char_end')})
    return result


@dataclass(frozen=True)
class EvidenceNeed:
    kind: str
    metrics: tuple
    spans: frozenset
    years: frozenset
    quarters: frozenset
    forecast: bool
    why: bool
    compare: bool
    holding: bool


def evidence_need(original, lexical=''):
    """Use original intent first, translation for positive concept bridges."""
    spans = period_spans(original)
    years = fiscal_years(original)
    forecast = bool(_GUIDANCE.search(original))
    metrics = tuple(name for name, pattern in _MEASURE.items() if pattern.search(original))
    if not metrics:
        metrics = tuple(name for name, pattern in _MEASURE.items() if pattern.search(lexical))
    debt_loss = bool(_DEBT_PREPAYMENT.search(original) and _LOSS.search(original))
    if debt_loss:
        metrics = ('debt_prepayment_loss',)
    kind = next((role for role, pattern in _ROLE.items() if pattern.search(original)), '')
    if not kind and _LIFETIME.search(original):
        kind = 'duration'
    if not kind and (forecast or (spans and 'provisions' in metrics) or {'margin','revenue'}.issubset(metrics)
                     or 'observable_adjustment' in metrics or debt_loss):
        kind = 'disclosure'
    if 'observable_adjustment' in metrics and not forecast:
        years |= set(_REPORTED_YEAR.findall(original))
    return EvidenceNeed(kind, metrics, frozenset(spans), frozenset(years), frozenset(_quarters(original)),
                        forecast, bool(_WHY.search(original)), bool(_COMPARE.search(original)),
                        'observable_adjustment' in metrics and bool(_HOLDING_QUERY.search(original)))


def _quarters(text):
    return {n for n,(word, cn) in enumerate(zip(('first','second','third','fourth'), '一二三四'), 1)
            if re.search(rf'\b(?:{word}[- ](?:fiscal )?quarter|Q{n})\b|第?[{cn}{n}](?:季度|财季)', text, re.I)}


def _metric_in_clause(name, clause):
    if name == 'debt_prepayment_loss':
        return bool(_PREPAYMENT.search(clause) and _LOSS.search(clause))
    return bool(_MEASURE[name].search(clause))


def heading_evidence(row, original, lexical=''):
    """Use a source heading to bind adjacent values to one disclosure."""
    need = evidence_need(original, lexical)
    context = (row.get('embedding_context') or '').strip().splitlines()
    title = context[-1] if len(context) >= 2 else ''
    if not title or not need.metrics or any(m not in _MEASURE for m in need.metrics):
        return False
    body = row['content']
    years = fiscal_years(title)
    non_gaap = bool(_DUAL_BASIS.search(original))
    gaap = bool(_GAAP.search(_DUAL_BASIS.sub('', original)))
    if (need.years and years == need.years and _GUIDANCE.search(title)
            and not (gaap and non_gaap)
            and (need.forecast or _GUIDANCE_RANGE.search(original))):
        statements = [part for part in _CLAUSE.split(body)
                      if _VALUE.search(part) and _GUIDANCE_RANGE.search(part)
                      and fiscal_years(part) <= need.years
                      and (not non_gaap or _DUAL_BASIS.search(part) or _DUAL_BASIS.search(title))
                      and (not gaap or _GAAP.search(_DUAL_BASIS.sub('', part)))
                      and (not need.spans or need.spans <= period_spans(part) | period_spans(title))]
        return all(any(_metric_in_clause(m, part) and (m != 'eps' or not _DILUTED.search(original)
                                                        or _DILUTED.search(part))
                       for part in statements) for m in need.metrics)
    if not (gaap and non_gaap
            and not need.forecast and period_spans(original) <= period_spans(title)
            and need.quarters <= _quarters(title)
            and re.search(r'\b(?:financial|operating) results\b', title, re.I)):
        return False
    for block in re.split(r'(?m)^[ \t]*[•●][ \t]*', body):
        if not block.strip():
            continue
        label, *lines = block.strip().splitlines()
        values = [part for part in lines if _VALUE.search(part)]
        if (all(_metric_in_clause(m, label) for m in need.metrics)
                and any(_DUAL_BASIS.search(part) for part in values)
                and any(_GAAP.search(_DUAL_BASIS.sub('', part)) for part in values)):
            return True
    return False


def _clauses(row):
    content = row['content']
    origin = row.get('original_source') or {}
    table = origin.get('original_table')
    window = origin.get('parsed_table_window')
    if table is None and window is None:
        return [(part, frozenset(), False) for part in _CLAUSE.split(content) if '|' not in part]
    if table is not None:
        if table.get('original_context'):
            content = content.removeprefix(table['original_context']['text']+'\n\n')
        notes = [note['text'] for note in table.get('original_notes', ())]
        if notes:
            content = content.removesuffix('\n\n'+'\n'.join(notes))
        header_lines = {cell.strip() for line in content.splitlines() for cell in line.split('|')}
        header_path = table.get('original_xpath')
        headers = [h['text'] for h in table.get('original_period_headers', ())
                   if h['text'] in header_lines and (header_path is None or h['xpath'].startswith(header_path+'/'))]
    else:
        start = origin.get('source_char_start')
        width = window['table_end']-start if start is not None else 0
        notes = [content[width:]] if 0 < width < len(content) else []
        content = content[:width] if width else content
        headers = [h['text'] for h in window.get('original_period_headers', ())]
    span_groups = set().union(*(period_spans(h) for h in headers))
    # A row can use the original qualifying header only when the table presents
    # one explicit duration family. Do not join across mixed original columns.
    spans = frozenset(span_groups) if len(span_groups)==1 else frozenset()
    return ([(part, spans, True) for part in content.splitlines() if '|' in part]
            + [(part, frozenset(), False) for note in notes for part in _CLAUSE.split(note)])


def evidence_strength(row, need, terms):
    if not need.kind:
        return (0, 0)
    best = (0, 0)
    text = row['content']
    if need.kind == 'duration':
        for paragraph in re.split(r'\n\s*\n', text):
            clauses = _CLAUSE.split(paragraph)
            for index, statement in enumerate(clauses):
                if not (_DURATION_PAIR.search(statement) and _LIFETIME.search(statement)
                        and _DURATION_CHANGE.search(statement) and not _FUTURE.search(statement)):
                    continue
                following = clauses[index+1] if index+1 < len(clauses) else ''
                if not need.why or _CAUSE.search(statement) or (_LIFETIME.search(following) and _CAUSE.search(following)):
                    return (2, 0)
        return best
    for clause, header_spans, table_row in _clauses(row):
        if need.kind in _ROLE and not (_ROLE[need.kind].search(clause) and _SPOKE.search(clause)):
            continue
        if need.forecast and not _GUIDANCE.search(clause):
            continue
        if not need.forecast and need.kind == 'disclosure' and _FUTURE.search(clause):
            continue
        if need.metrics and not all(_metric_in_clause(m, clause) for m in need.metrics):
            continue
        if need.holding and not _NAMED_HOLDING.search(clause):
            continue
        values = _VALUE.findall(clause)
        if table_row and not values and header_spans:
            values = [cell for cell in clause.split('|')[1:] if _CELL_VALUE.fullmatch(cell)]
        minimum = 2 if need.compare or {'margin','revenue'}.issubset(need.metrics) else 1
        spans = period_spans(clause) | header_spans
        labeled_quarters = _quarters(clause)
        if need.quarters and labeled_quarters and not need.quarters.issubset(labeled_quarters):
            continue
        if {'quarter','half'}.issubset(need.spans):
            minimum = 4
        if len(values) < minimum or (need.spans and not need.spans.issubset(spans)):
            continue
        if need.years and need.forecast and not need.years.issubset(fiscal_years(clause)):
            continue
        if need.years and 'observable_adjustment' in need.metrics and not need.forecast:
            if not need.years.issubset(_REPORTED_YEAR.findall(clause)):
                continue
        if need.forecast and need.years and 'quarter' not in need.spans and 'quarter' in spans and 'year' not in spans:
            continue
        overlap = len(set(tokenize(clause)) & terms - _LOW_INFORMATION)
        if overlap >= 2:
            best = max(best, (2, overlap))
    return best
