"""Query and candidate handling for explicitly scoped organization BM25."""
import re
import unicodedata

from .text import tokenize
from .fact_period_matching import dates
from .financial_query_needs import concepts
from .organization_search_needs import SCOPED_GLOSSARY, SCOPED_PHRASES, lexical_surfaces, scoped_phrases
from .scoped_evidence import evidence_need, evidence_strength, fiscal_years, heading_evidence, period_spans
from .scoped_relationships import relationship_context, relationship_need, relationship_strength
from .sec_document_registration import cik

_STOP = set('a an and are as at be been by did do does for from had has have how in is it its of on or that the their '
            'these they this to was were what when where which who why will with would'.split())
_BOILERPLATE = r'(?:earnings (?:press )?release|press release|current report|quarterly report|annual report)'
_EXHIBIT_LOCATOR = re.compile(
    r'^\s*(?:in|from|according to|the)\b[^\n?]{1,160}?(?=\b(?:what|which|how|does|did|was|were|is|are)\b)', re.I)
_INVENTORY_BALANCE = re.compile(r'\binventory balances?\b', re.I)
_FABLESS_MODEL = re.compile(r'\bno[- ](?:fab|factory)(?=\s+(?:model|manufacturing)\b)', re.I)
_NUMERIC_QUESTION = re.compile(r'how (?:much|many|large|high)|\bwhat (?:amounts?|loss(?:es)?|was the total)\b|多少|合计', re.I)
_QUANTITATIVE_CHANGE = re.compile(r'\bwhat (?:was|were) .{0,80}\b(?:adjustment|increase|decrease|change)\b', re.I)
_MONEY = re.compile(r'\$\s*\(?[-\d]|(?:\b\d[\d,.]*\s*(?:billion|million|thousand|basis points|%))', re.I)
_FORECAST = re.compile(r'\b(?:guidance|forecast|outlook|expect(?:s|ed)?|anticipat(?:e|es|ed)|project(?:ed|s))\b', re.I)
_PERFORMANCE = re.compile(r'\b(?:increase[ds]?|decrease[ds]?|adjustments?|grew|rose|fell|change[ds]?)\b', re.I)
_SENTENCE = re.compile(r'(?<=[.!?;])\s+|\n')
_SPECIFIC = (('eps', r'\b(?:per[- ]share|eps)\b'), ('year-over-year', r'\byear[- ](?:on|over)[- ]year\b'),
             ('non-gaap', r'(?<!\w)non\s*[- ]?\s*gaap(?!\w)|非\s*GAAP'),
             ('stock-based', r'\b(?:stock|share)[- ]based\b'),
             ('provisions', r'\bprovisions?\b'), ('purchase', r'\bprocurement\b'),
             ('extended', r'\b(?:extensions?|renewals?)\b'),
             ('contributions', r'\bcontribut(?:e|es|ed|ing|ion)\b'))
_ATTRIBUTION = re.compile(r'\b(?:cfo|ceo|chief (?:executive|financial) officer)\b|财务总监|首席执行官', re.I)
_ACTUAL = re.compile(r'\b(?:what (?:was|were)|how much did|recorded|recognized|reported|actual)\b', re.I)
_FUTURE = re.compile(r'\b(?:will|would|expects?|anticipates?|projected|forecast|guidance)\b', re.I)
_IDENTIFIER = re.compile(r'\b[A-Z]{1,8}\d+[A-Z0-9]*\b')
_DASHES = str.maketrans({'‐':'-', '‑':'-', '–':'-', '−':'-'})
_CHANGE_LABELS = {'adjustment', 'adjustments', 'increase', 'increases', 'decrease', 'decreases'}
_TABLE_QUERY = re.compile(r'\btable\b|(?:表格|附表|承诺表|表(?:内|中|里|的合计|的总额))', re.I)
_YEAR_LITERAL = re.compile(r'(?<!\d)20\d{2}(?!\d)')
_QUOTED_PHRASE = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|「([^」\n]+)」')
_FINANCING_RECEIVABLE = re.compile(
    r'\b(?:lease (?:financing )?|financing )receivables?\b|租赁融资应收款|融资应收款', re.I)
_EXCLUDED_TOTAL = re.compile(
    r'\b(?:not|do not (?:include|consider)|excluding|rather than)\s+(?:the\s+)?'
    r'(?:combined (?:figures|amounts) (?:from|for) the\s+)?'
    r'(?:(?:combined|cumulative|total for the|total of the)\s+)?'
    r'(?:first[- ](?:half|six months)|(?:six|nine|twelve)[- ]months?|full[- ]year|year[- ]to[- ]date)'
    r'(?:\s+(?:total|aggregate|of the year))?\b|(?:不看|不含|不包括|排除)(?:上半年|(?:六|九|十二)个月|全年)(?:合计|累计)?',
    re.I)
_CAUSE_QUESTION = re.compile(r'\bwhy\b|\b(?:what|which)\b.{0,65}\b(?:drove|drivers?|reasons?|caused)\b|为何|为什么|原因|什么推动', re.I)
_GIVES_REASON = re.compile(r'\b(?:due to|driven (?:primarily )?by|because|as a result of|attributable to)\b', re.I)
_REFERS_TO_CHANGE = re.compile(r'^\s*(?:the|this|that) (?:increase|decrease|growth|change|decline)\b', re.I)
_SOURCE_STATEMENT = re.compile(r'(?<=[.!?;])[^\S\r\n]+|\r?\n')
_NON_GAAP = re.compile(r'(?<!\w)non\s*[- ]?\s*gaap(?!\w)|非\s*GAAP', re.I)
_GAAP = re.compile(r'\bGAAP\b', re.I)
_DURATION_VALUE = re.compile(r'\b\d+(?:\.\d+)?\s+(?:years?|months?|weeks?|days?)\b', re.I)
_LOSS = re.compile(r'\bloss(?:es)?\b|损失', re.I)
_OPERATING_CASH_FLOW = re.compile(
    r'经营(?:活动)?现金流|\b(?:operating cash flows?|cash flows? from operating activities|'
    r'cash (?:provided by|from|used in) operating activities)\b', re.I)
_LEASE_ASSET = re.compile(
    r'(?=[^.!?;]*\b(?:property and equipment|gross assets|assets)\b)'
    r'(?=[^.!?;]*\b(?:acquired|obtained|additions)\b)'
    r'[^.!?;]*\bfinanc(?:e|ing|ial) leas(?:es?|ing)\b', re.I)
_ASSET_QUESTION = re.compile(r'(?:融资租赁.{0,28}(?:取得|购置|购入)|(?:取得|购置|购入).{0,28}融资租赁)', re.I)
_AS_OF = re.compile(r'\b(?:as of|as at|at (?:the )?(?:quarter|year)[- ]end)\b', re.I)
_AMOUNT_METRICS = {'operating_cash_flow': _OPERATING_CASH_FLOW, 'leased_asset_acquisition': _LEASE_ASSET}
_PERCENT_UNIT = re.compile(r'\b(?:percent(?:age)? points?|basis points?)\b|百分点|基点', re.I)
_DATED_FISCAL_YEAR = re.compile(r'\bfiscal year(?=\s+(?:ending|ended|end)\b)', re.I)
_SOURCE_CHANGE = re.compile(r'\b(?:up|down)\s+\d', re.I)
_BOUND_FORM_WORDING = {
    '10-K': r'annual reports?|年报|年度报告',
    '10-Q': r'quarterly (?:reports?|filings?)|季报|季度报告',
    '8-K': r'current reports?|临时报告',
}
_LOCATOR_CLAUSE = re.compile(r'(?:^\s*(?:in|from|per|according to|looking in)\b[^,?]{0,140},|'
                             r'^\s*[^，？]{0,75}(?:里|中)[，,])', re.I)
_NAMED_MEASURE = re.compile(
    r"\b([A-Z][A-Za-z0-9&-]*(?: [A-Z][A-Za-z0-9&-]*){0,3})(?:['’]s)? "
    r"((?i:gross margin|operating (?:profit )?margin|operating income))\b")
_REQUESTED_CHOICES = re.compile(r'\b(?:options?|alternatives?|choices?)\b|选项|选择', re.I)
_OPTION_WORDING = re.compile(r'\b(?:option|options|may elect|can choose)\b', re.I)
_OFFSET_QUESTION = re.compile(r'\boffset\b|抵消', re.I)


def _issuer_aliases(request, metadata):
    """Use only a CIK-confirmed name and its declared compact catalog alias."""
    if not (metadata and request.organization_filter and request.organization_filter.issuer_id):
        return {}
    ciks = {row.get('registrant_cik') for row in metadata.values()}
    if len(ciks) != 1 or None in ciks:
        return {}
    if (wanted := cik(request.organization_filter.issuer_id)) and wanted not in ciks:
        return {}
    from sec_agent.research_foundation.company_disclosures import cached_sec_issuer_names, issuer_names
    short = {(row.get('issuer_id') or '').split('::')[-1].casefold() for row in metadata.values()}
    directory = cached_sec_issuer_names(next(iter(ciks)))
    short.update(ticker.casefold() for _, ticker in directory)
    registered = {row['company_name'] for row in metadata.values() if row.get('company_name')}
    registered.update(name for name, _ in directory)
    aliases = {}
    for formal in sorted(registered):
        for name in sorted(issuer_names(formal)):
            words = name.split()
            initials = ''.join(w[0] for w in words)
            # A local slug only becomes a compact lexical form when it
            # also agrees with the registered name. Never derive an alias
            # from a headline, a cited counterparty or an abbreviation alone.
            if len(words) < 2 or initials not in short or not initials.isalpha():
                continue
            for label in (name, ' '.join(tokenize(formal))):
                aliases[label] = initials
    return aliases


def _compact_issuer_wording(text, aliases):
    for name in sorted(aliases, key=len, reverse=True):
        pattern = r'(?<![\w-])' + r'[\s.,]+'.join(map(re.escape, name.split())) + r'(?![\w-])'
        text = re.sub(pattern, aliases[name], text, flags=re.I)
    return text


def _phrase_text(text):
    stripped = re.sub(r"(?<=\w)['’]s\b", '', text)
    return ' ' + ' '.join(tokenize(stripped.translate(_DASHES))) + ' '


def _issuer_phrases(original, wording, aliases):
    if not aliases or _NUMERIC_QUESTION.search(original) or _CAUSE_QUESTION.search(original):
        return set()
    normalized = _phrase_text(_compact_issuer_wording(wording, aliases))
    reviewed = {surfaces for _, surfaces in scoped_phrases(original)}
    labels = set()
    for alias in set(aliases.values()):
        if _phrase_text(alias) not in normalized:
            continue
        names = (alias, *(name for name, compact in aliases.items() if compact == alias))
        for _, surfaces in SCOPED_PHRASES:
            for surface in surfaces:
                if len(tokenize(surface)) < 2:
                    continue
                if _phrase_text(f'{alias} {surface}') in normalized or surfaces in reviewed:
                    labels.update(_phrase_text(f'{name} {surface}') for name in names)
    return labels


def _body_query(value, request):
    text = unicodedata.normalize('NFKC', value).translate(_DASHES)
    constraint = request.organization_filter
    if constraint and constraint.form:
        base_form = constraint.form.removesuffix('/A')
        if label := _BOUND_FORM_WORDING.get(base_form):
            text = _LOCATOR_CLAUSE.sub(lambda m: re.sub(
                rf'(?<![A-Za-z])(?:{label})(?![A-Za-z])', ' ', m[0], flags=re.I), text)
        text = re.sub(r'(?<![\w/-])'+re.escape(constraint.form)+r'\s+(?:filing|report)\b', ' ', text, flags=re.I)
        text = re.sub(r'(?<![\w/-])'+re.escape(constraint.form)+r'(?![\w/-])', ' ', text, flags=re.I)
        if constraint.form in ('10-K', '10-Q', '8-K', 'EX-99.1'):
            text = re.sub(r'^\s*(?:in|from|according to)\s+(?:an?|the)\s+'+_BOILERPLATE+r'\s*,', '', text, flags=re.I)
    if constraint and constraint.period_end:
        value = constraint.period_end
        variants = (value.isoformat(), f'{value:%B} {value.day}, {value.year}',
                    f'{value:%B} {value.day} {value.year}', f'{value.year} 年 {value.month} 月 {value.day} 日')
        for literal in variants:
            text = re.sub(r'(?<!\w)'+re.escape(literal)+r'(?!\w)', ' ', text, flags=re.I)
        text = re.sub(rf'\b{value.day}(?:st|nd|rd|th)?\s+(?:of\s+)?{value:%B},?\s+{value.year}\b', ' ', text, flags=re.I)
        text = re.sub(rf'{value.year}\s*年\s*0?{value.month}\s*月\s*0?{value.day}\s*[日号]', ' ', text)
    if constraint and constraint.company_name:
        text = re.sub(r'(?<!\w)'+re.escape(constraint.company_name)+r'(?!\w)', ' ', text, flags=re.I)
    return text


def query_terms(request, *, metadata=None):
    """Keep an Agent's lexical wording separate from authorization and scope."""
    original = _body_query(request.query, request)
    text = _body_query(request.organization_lexical_query, request) if request.organization_lexical_query else original
    # Remove an exhibit number only inside the opening document locator and
    # only when the verified, explicitly selected file supplies that identity.
    source = (metadata or {}).get(request.document_id, {})
    if (number := re.fullmatch(r'EX-(\d+(?:\.\d+)?)', source.get('form') or '')):
        exhibit = re.escape(number[1])
        label = rf'\b(?:exhibit\s+{exhibit}(?!\.\d)|{exhibit}\s+(?:attachment|exhibit))\b'
        text = _EXHIBIT_LOCATOR.sub(lambda m: re.sub(label, ' ', m[0], flags=re.I), text)
    if request.organization_lexical_query:
        # Match a balance-sheet label without changing compound concepts like
        # excess inventory purchase obligations or inventory provisions.
        text = _INVENTORY_BALANCE.sub('inventories', text)
        text = _FABLESS_MODEL.sub('fabless', text)
    if not _QUOTED_PHRASE.search(request.query):
        aliases = _issuer_aliases(request, metadata)
        if _issuer_phrases(original, text, aliases):
            text = _compact_issuer_wording(text, aliases)
            original = _compact_issuer_wording(original, aliases)
    combined = original + '\n' + text
    variants = [term for term, expr in _SPECIFIC if re.search(expr, combined, re.I)]
    years = fiscal_years(original) or fiscal_years(text)
    variants.extend('fy'+year[-2:] for year in sorted(years))
    if years and (re.search(r'(?:财年.{0,10}指引|全年|\bfull[- ]year\b)', original, re.I)
                  and 'quarter' not in period_spans(original)):
        variants.append('full-year')
    if request.organization_lexical_query:
        if years:
            text = re.sub(r'\b(?:FY[- ]?(?:20)?\d{2}|20\d{2})\b',
                          lambda m:m[0] if fiscal_years(m[0]) & years or m[0] in years or m[0] in original else ' ',
                          text, flags=re.I)
        variants.extend(term for term in tokenize(original) if re.search('[a-z]', term))
        # Preserve the distinction between revenue net of adjustments and
        # net profit even when a machine rendering uses "net income" for both.
        if '产品净收入' in original and '净利润' not in original and '净收益' not in original:
            text = re.sub(r'\bnet income\b', 'product net revenue', text, flags=re.I)
        if re.search(r'季度末|季末', original):
            text = re.sub(r'\bseason\b', 'quarter', text, flags=re.I)
            variants.append('quarter')
        if '财季' in original and not re.search(r'财年|年度|全年|年报', original):
            text = _DATED_FISCAL_YEAR.sub('fiscal quarter', text)
        if re.search(r'发货时间|何时发货|发货日期|何时交付', original):
            variants.extend(('shipment','timing'))
    if re.search('[\u3400-\u9fff]', original):
        reviewed = scoped_phrases(original)
        _, matched = lexical_surfaces(original, glossary=SCOPED_GLOSSARY)
        variants.extend(t for label, description in matched if not any(label in full for full, _ in reviewed)
                        for t in tokenize(description) if t not in _STOP)
        variants.extend(t for _, surfaces in reviewed for surface in surfaces
                        for t in tokenize(surface) if t not in _STOP)
        if re.search(r'养老金.{0,12}缴|缴.{0,12}养老金', original):
            variants.extend(('contribute', 'contributions'))
    words = [t for t in tokenize(_EXCLUDED_TOTAL.sub(' ', text)) if t not in _STOP]
    # A reviewed English paraphrase may supply the same complete lexical
    # phrase as its Chinese equivalent. The loose terms remain available.
    body_words = _phrase_text(text)
    if _REQUESTED_CHOICES.search(text) and not re.search('[\u3400-\u9fff]', original):
        for _, surfaces in SCOPED_PHRASES:
            if len(surfaces) > 1 and all(len(tokenize(surface)) > 1 for surface in surfaces):
                if any(_phrase_text(surface) in body_words for surface in surfaces):
                    variants.extend(t for t in tokenize(surfaces[0]) if t not in _STOP)
    if request.organization_lexical_query and (explicit_years := set(_YEAR_LITERAL.findall(original))):
        words = [word for word in words if set(_YEAR_LITERAL.findall(word)).issubset(explicit_years)]
        variants.extend(sorted(explicit_years))
    variants.extend(t + 's' for t in words if t in {'server','workload','adjustment','price'})
    terms = tuple(dict.fromkeys(words+[t.casefold() for t in variants]))
    if request.organization_lexical_query:
        retained = tuple(t.casefold() for t in dict.fromkeys(_IDENTIFIER.findall(original))
                         if not t.startswith(('FY', 'CY')) and t.casefold() in terms)
        return terms + retained * 2
    return terms


def scoped_query_terms(request, *, metadata, glossary):
    terms = query_terms(request, metadata=metadata)
    if glossary is None or not request.organization_lexical_query or not re.search('[\u3400-\u9fff]', request.query):
        return terms, {}
    protected = tuple(label for label, _ in SCOPED_GLOSSARY + SCOPED_PHRASES)
    question = _EXCLUDED_TOTAL.sub(' ', _body_query(request.query, request))
    terms, evidence = glossary.expand(question, terms, stopwords=_STOP, protected=protected)
    return terms, {'scoped_bm25_glossary': evidence}


def evidence_window(request):
    kind = relationship_need(request.query)
    if kind in {'acquisition_capability','agreement_action','control_parameters'}:
        return 48
    if 'observable_adjustment' in evidence_need(request.query, request.organization_lexical_query or '').metrics:
        return 24
    return 10


def issuer_scope_note(request, metadata, rows):
    """Expose multiple eligible issuers when the request leaves issuer open."""
    constraint = request.organization_filter
    if request.document_id or not constraint or constraint.issuer_id or constraint.company_name:
        return {}
    identities = [metadata.get(document, {}) for document in {row['parent_document_id'] for row in rows}]
    issuers = {entry.get('registrant_cik') or entry.get('issuer_id') for entry in identities} - {None}
    return {'issuer_scope':'multiple_eligible_issuers', 'eligible_issuer_count':len(issuers)} if len(issuers)>1 else {}


def evidence_context_note(request, metadata, ranked):
    """Describe distinct supported scopes without selecting an implicit one."""
    kind = relationship_need(request.query)
    if kind not in {'quarter_end_cause','advance_revenue_recognition','operating_expense_driver'}:
        return {}
    constraint = request.organization_filter
    if request.document_id and kind != 'operating_expense_driver':
        return {}
    if constraint and ((kind == 'quarter_end_cause' and constraint.period_end)
                       or (kind == 'advance_revenue_recognition' and (constraint.issuer_id or constraint.company_name))):
        return {}
    contexts = {}
    for row in ranked[:10]:
        facet = relationship_context(row, kind)
        if facet is None:
            continue
        document = row['parent_document_id']
        info = metadata.get(document, {})
        issuer = info.get('registrant_cik') or info.get('issuer_id')
        period = info.get('period_end')
        if kind == 'quarter_end_cause':
            if info.get('form') != '10-Q' or not issuer or not period:
                continue
            key = (issuer, period)
        elif kind == 'advance_revenue_recognition':
            if not issuer:
                continue
            key = issuer
        else:
            key = (document, facet)
        contexts.setdefault(key, {'node_id':row['node_id'], 'document_id':document,
            'issuer_id':issuer, 'company_name':info.get('company_name'),
            'period_end':str(period) if period else None, 'disclosed_scope':facet})
        if len(contexts) == 4:
            break
    if len(contexts) < 2:
        return {}
    return {'evidence_scope':kind, 'evidence_contexts':list(contexts.values())}


def _prefer_local_evidence(rows, request, terms, *, metadata=None):
    text = request.organization_lexical_query or request.query
    if len(rows) < 2:
        return rows, {}
    key = {t for t in terms if t.isalpha() or '-' in t}
    key -= {'much', 'many', 'large', 'total', 'amount', 'amounts', 'financial', 'report', 'fiscal', 'listed'}
    if kind := relationship_need(request.query):
        window = rows[:evidence_window(request)]
        strengths = [relationship_strength(row, kind, key) for row in window]
        position = max(range(len(window)), key=strengths.__getitem__)
        minimum = 1 if kind in {'acquisition_capability','product_revenue_driver','advance_revenue_sources'} else 2
        leading = []
        if kind == 'quarter_end_cause':
            leading = [i for i,strength in enumerate(strengths) if strength >= minimum]
        elif kind == 'advance_revenue_recognition' and metadata:
            options = evidence_context_note(request, metadata, window).get('evidence_contexts', ())
            if len(options) > 1:
                indexes = {row['node_id']:i for i,row in enumerate(window)}
                leading = [indexes[option['node_id']] for option in options]
        if leading and leading != list(range(len(leading))):
            prefix = set(leading)
            ranked = [window[i] for i in leading] + [row for i,row in enumerate(window) if i not in prefix]
            return ranked + list(rows[len(window):]), {'evidence_need':kind,'original_rank':leading[0]+1}
        if position and strengths[0] < minimum <= strengths[position]:
            row = rows[position]
            return [row, *rows[:position], *rows[position+1:]], {'local_evidence_promoted':row['node_id'],
                                                               'evidence_need':kind,'original_rank':position+1}
    need = evidence_need(_EXCLUDED_TOTAL.sub(' ', request.query), request.organization_lexical_query or '')
    if need.kind:
        window = rows[:evidence_window(request)]
        strengths = [evidence_strength(row, need, key) for row in window]
        if not strengths[0][0] and any(v[0] for v in strengths[1:]):
            position = max(range(1,len(window)), key=strengths.__getitem__)
            row = window[position]
            return [row, *rows[:position], *rows[position+1:]], {'local_evidence_promoted':row['node_id'],
                                                               'evidence_need':need.kind, 'original_rank':position+1}
        if need.kind != 'disclosure' or 'provisions' in need.metrics or len(need.metrics)>1:
            return rows, {}
    if (not (_NUMERIC_QUESTION.search(text) or _QUANTITATIVE_CHANGE.search(text))
            or _ATTRIBUTION.search(text) or _ATTRIBUTION.search(request.query)):
        return rows, {}
    if len(key) < 2:
        return rows, {}
    forecast = bool(_FORECAST.search(text))
    change = bool(_PERFORMANCE.search(text))
    actual = bool(_ACTUAL.search(text)) and not forecast
    change_labels = key & _CHANGE_LABELS
    loss = bool(_LOSS.search(request.query))
    requested_spans = _reporting_spans(request.query)
    exact_span = bool(_EXCLUDED_TOTAL.search(request.query))
    strengths = {}
    head = list(rows[:10])
    # Restrict promotions to the first lexical page and its immediate peers.
    for row in head:
        best = 0
        for sentence in _SENTENCE.split(row['content']):
            if not _MONEY.search(sentence):
                continue
            if loss and not _LOSS.search(sentence):
                continue
            if requested_spans:
                stated_spans = period_spans(sentence)
                if ((exact_span and not requested_spans <= stated_spans)
                        or (stated_spans and requested_spans.isdisjoint(stated_spans))):
                    continue
            words = set(tokenize(sentence))
            coverage = len(words & key)
            if coverage < 2:
                continue
            if forecast and not _FORECAST.search(sentence):
                continue
            if actual and _FUTURE.search(sentence):
                continue
            if change_labels and not words & change_labels:
                continue
            if change and not _PERFORMANCE.search(sentence):
                continue
            best = max(best, coverage)
        strengths[row['node_id']] = best
    if _TABLE_QUERY.search(request.query) or _TABLE_QUERY.search(text):
        first_table = next((i for i,r in enumerate(head)
                            if {'original_table','parsed_table_window'}.intersection(r.get('original_source') or {})
                            and len(set(tokenize(r['content'])) & key) >= 3), None)
        if first_table:
            row = head.pop(first_table)
            head.insert(0,row)
            return head + list(rows[10:]), {'table_context_promoted':row['node_id'], 'original_rank':first_table+1}
    # A complete nearby disclosure can lead an otherwise keyword-only first
    # result. If both are attested, leave BM25's relative order in place.
    if strengths[head[0]['node_id']] != 0:
        return rows, {}
    supported = max(range(1,len(head)), key=lambda i:strengths[head[i]['node_id']])
    if strengths[head[supported]['node_id']] < 3:
        return rows, {}
    row = head.pop(supported)
    head.insert(0,row)
    return head + list(rows[10:]), {'amount_context_promoted': row['node_id'], 'original_rank': supported+1}


def _explicit_phrases(query):
    phrases = []
    for match in _QUOTED_PHRASE.finditer(query):
        literal = next(value for value in match.groups() if value is not None)
        tokens = tokenize(literal)
        if len(tokens) > 1:
            phrases.append(' '.join(tokens))
    return phrases


def _has_phrases(content, phrases):
    statements = [' '+' '.join(tokenize(part))+' ' for part in _SENTENCE.split(content.replace('|', '\n'))]
    return all(any(f' {phrase} ' in statement for statement in statements) for phrase in phrases)


def _visible_dates(content):
    return {value for _, _, value in dates(re.sub(r'(?<=\d)\s+(?=[年月日])', '', content))}


def _requested_concepts(text):
    allowed = {'capital_expenditures', 'operating_cash_flow', 'cash_equivalents', 'restricted_cash'}
    found = {name for name, _, _ in concepts(text)} & allowed
    if _FINANCING_RECEIVABLE.search(text):
        found.add('financing_receivables')
    return found


def _reporting_spans(text):
    positive = _EXCLUDED_TOTAL.sub(' ', text)
    spans = period_spans(positive)
    if re.search(r'财季|当季|\bcurrent quarter\b', positive, re.I):
        spans.add('quarter')
    return spans


def _amount_support(row, metrics, spans):
    """Keep metric and amount in one statement or one source-verified row."""
    if not metrics:
        return set()
    content = row['content']
    source = row.get('original_source') or {}
    table = source.get('original_table') or source.get('parsed_table_window')
    if table is not None:
        headers = [h['text'] for h in table.get('original_period_headers', ())]
        # Mixed tables can protect a candidate. This check does not bind a
        # particular value to a header or promote a mixed-period table.
        return {
            name for name, pattern in metrics.items()
            if (not spans or spans <= set().union(*(period_spans(h) for h in headers)))
            and any(pattern.search(line.split('|', 1)[0]) and re.search(r'\|\s*\$?\s*\(?-?[\d,.]+', line)
                    for line in content.splitlines() if '|' in line)
        }
    return {
        name for name, pattern in metrics.items()
        if any(pattern.search(part) and _MONEY.search(part) and spans <= period_spans(part)
               and not (name == 'leased_asset_acquisition' and spans and _AS_OF.search(part))
               for part in _SENTENCE.split(content) if '|' not in part)
    }


def _prefer_supported_phrase(rows, request):
    original = request.query
    wording = request.organization_lexical_query or original
    phrase_groups = [
        tuple(' ' + ' '.join(tokenize(surface)) + ' ' for surface in surfaces)
        for _, surfaces in scoped_phrases(original)
        if any(len(tokenize(surface)) >= 2 for surface in surfaces)
    ]
    why = bool(_CAUSE_QUESTION.search(original) or _CAUSE_QUESTION.search(wording))
    numeric = bool(_NUMERIC_QUESTION.search(_body_query(original, request))
                   or _NUMERIC_QUESTION.search(wording))
    if not phrase_groups or not (why or numeric):
        return rows, {}
    # Restrict changes to the first lexical page. Match complete phrases
    # in the source statement that gives the amount or explanation.
    forecast = bool(_FORECAST.search(original) or re.search(r'指引|预计|展望', original))
    change = bool(re.search(r'增长|增加|减少|下降', original) or _PERFORMANCE.search(wording))
    loss = bool(_LOSS.search(original) or _LOSS.search(wording))
    percentage_points = bool(_PERCENT_UNIT.search(original))
    percent = '百分比' in original and not percentage_points
    spans = _reporting_spans(original) & {'half', 'nine_months', 'year_to_date', 'year'}
    if _EXCLUDED_TOTAL.search(original):
        spans |= _reporting_spans(original)
    dual_gaap = bool(_NON_GAAP.search(original) and _GAAP.search(_NON_GAAP.sub('', original)))
    identifiers = {t.casefold() for t in re.findall(r'\b[A-Z]{2,8}\b', original)} - {'gaap', 'eps'}
    for i, row in enumerate(rows[:10]):
        parts = _SOURCE_STATEMENT.split(row['content'])
        for index, part in enumerate(parts):
            if '|' in part:
                continue
            reason = _GIVES_REASON.search(part)
            following = parts[index+1] if index+1 < len(parts) else ''
            follows_change = why and _REFERS_TO_CHANGE.search(following) and _GIVES_REASON.search(following)
            prefix = part[:reason.start()] if why and reason else part
            tokens = tokenize(prefix)
            statement = ' ' + ' '.join(tokens) + ' '
            if not all(any(surface in statement for surface in surfaces) for surfaces in phrase_groups):
                continue
            if (why and (not (reason or follows_change) or not identifiers <= set(tokens))
                    or numeric and not (_MONEY.search(part) or _DURATION_VALUE.search(part))
                    or forecast and not _FORECAST.search(part)
                    or change and not (_PERFORMANCE.search(part) or _SOURCE_CHANGE.search(part))
                    or loss and not _LOSS.search(part) or percent and '%' not in part
                    or percentage_points and not _PERCENT_UNIT.search(part)
                    or dual_gaap and (not (_NON_GAAP.search(part) and _GAAP.search(_NON_GAAP.sub('', part)))
                                      or len(_MONEY.findall(part)) < 2)
                    or not spans <= period_spans(part)):
                continue
            if not i:
                return rows, {}
            return [row, *rows[:i], *rows[i+1:]], {
                'supported_phrase_promoted': row['node_id'], 'original_rank': i+1}
    return rows, {}


def _prefer_explicit_phrase(rows, request):
    phrases = _explicit_phrases(request.query)
    if not phrases:
        return rows, {}
    for i, row in enumerate(rows[:evidence_window(request)]):
        if _has_phrases(row['content'], phrases):
            return [row, *rows[:i], *rows[i+1:]], {
                'lexical_phrase_preferred':row['node_id'], 'original_rank':i+1}
    return rows, {}


def _reviewed_preference(rows, request, metadata):
    """Prefer locally verifiable phrasing inside the lexical page."""
    original = request.query
    wording = request.organization_lexical_query or original
    lookup = _phrase_text(wording)
    reviewed = {surfaces for _, surfaces in scoped_phrases(original)}
    choices = _REQUESTED_CHOICES.search(original) or _REQUESTED_CHOICES.search(wording)
    option_phrases = {
        _phrase_text(surface)
        for _, surfaces in SCOPED_PHRASES
        if choices and len(surfaces) > 1 and
        (surfaces in reviewed or any(_phrase_text(s) in lookup for s in surfaces))
        for surface in surfaces
        if len(tokenize(surface)) > 1
    }
    labels = _issuer_phrases(original, wording, _issuer_aliases(request, metadata))
    metrics = {_phrase_text(match[0]) for match in _NAMED_MEASURE.finditer(wording)}
    offset = _OFFSET_QUESTION.search(original) or _OFFSET_QUESTION.search(wording)
    if not (offset or _NUMERIC_QUESTION.search(original) or _NUMERIC_QUESTION.search(wording)):
        metrics.clear()
    for index, row in enumerate(rows[:10]):
        if heading_evidence(row, original, wording):
            return index, 'heading_evidence_promoted'
        if not (labels or metrics or option_phrases):
            continue
        for clause in _SOURCE_STATEMENT.split(row['content']):
            if '|' in clause:
                continue
            sentence = _phrase_text(clause)
            if (any(label in sentence for label in labels)
                    or (any(metric in sentence for metric in metrics) and _MONEY.search(clause)
                        and (not offset or _OFFSET_QUESTION.search(clause)))
                    or (any(phrase in sentence for phrase in option_phrases) and _OPTION_WORDING.search(clause))):
                return index, 'reviewed_phrase_promoted'
    return None


def reorder_evidence(rows, request, terms, *, metadata=None):
    """Prefer explicit wording while retaining better anchored lexical evidence."""
    if len(rows) < 2:
        return rows, {}
    ranked, receipt = _prefer_explicit_phrase(rows, request)
    if not receipt and (preferred := _reviewed_preference(rows, request, metadata)) is not None:
        position, reason = preferred
        if not position:
            return rows, {}
        row = rows[position]
        ranked = [row, *rows[:position], *rows[position+1:]]
        receipt = {reason: row['node_id'], 'original_rank': position+1}
    if not receipt:
        ranked, receipt = _prefer_supported_phrase(rows, request)
    if not receipt:
        ranked, receipt = _prefer_local_evidence(rows, request, terms, metadata=metadata)
    if not receipt or rows[0] is ranked[0]:
        return ranked, receipt
    original, promoted = rows[0]['content'], ranked[0]['content']
    query = _body_query(request.query, request)
    target_dates = _visible_dates(query)
    original_concepts = _requested_concepts(original)
    requested_concepts = _requested_concepts(query) or _requested_concepts(request.organization_lexical_query or '')
    lost = (original_concepts & requested_concepts) - _requested_concepts(promoted)
    # The original text can name a date inside the filing in addition to the
    # filing period. Preserve observed wording without inferring a column.
    lost_dates = (target_dates & _visible_dates(original)) - _visible_dates(promoted) if target_dates else set()
    lost_amounts = set()
    if 'amount_context_promoted' in receipt or 'supported_phrase_promoted' in receipt:
        lexical = request.organization_lexical_query or ''
        metrics = {name: pattern for name, pattern in _AMOUNT_METRICS.items()
                   if pattern.search(query) or pattern.search(lexical)}
        if _ASSET_QUESTION.search(query):
            metrics['leased_asset_acquisition'] = _LEASE_ASSET
        spans = _reporting_spans(query)
        lost_amounts = _amount_support(rows[0], metrics, spans) - _amount_support(ranked[0], metrics, spans)
    if lost or lost_dates or lost_amounts:
        return rows, {'blocked_evidence_promotion':{
            'candidate':ranked[0]['node_id'], 'original_rank':receipt['original_rank'],
            'lost_concepts':sorted(lost | lost_amounts), 'lost_dates':sorted(lost_dates)}}
    return ranked, receipt
