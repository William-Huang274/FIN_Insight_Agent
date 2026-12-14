"""Recognize visible disclosure relationships for scoped keyword candidates."""
import re

from .text import tokenize


_CAUSE = re.compile(r'\b(?:because|due to|driven by|attributable to|resulting from|given|as a result of)\b', re.I)
_QUARTER_END = r'\b(?:quarter[- ]end(?:ed)?|end of the quarter|exit(?:ed|ing) the quarter)\b|季度末|季末|截至.{0,18}财季'
_WHY = r'\b(?:why|what (?:primarily )?drove|what makes)\b|为什么|为何|原因|推动因素'
_AGREEMENT = r'\b(?:commercial framework|commercial framework agreement)\b|商业框架协议'
_WORKLOAD = r'\bworkloads?\b|工作负载'
_PARAMETERS = r'\b(?:characteristics|parameters|specifications)\b|性能参数|技术参数'
_CONTROLS = r'\bexport controls?\b|出口管制'
_CAPABILITY = r'\b(?:capabilit(?:y|ies)|(?:full|complete) .{0,40}technology stack)\b|哪些能力|什么能力|补齐.{0,8}能力'
_ACQUISITION = r'\b(?:acquisitions?|acquired|acquiring|mergers?)\b|收购|并购'
_PRODUCT_REVENUE = r'\bproduct net revenue\b|产品净收入'
_SCOPE_SEGMENT = r'\bnetworking segment\b|组网分部|网络业务分部'
_EXPENSE = r'\boperating expenses?\b|经营费用|运营费用'
_ADVANCE_REVENUE = r'\b(?:unearned revenue|deferred revenue|advance payments?|prepayments?)\b|预收(?:收入|款项?|账款)'
_TWO = r'\b(?:two|2)\b|两类|两种|两个|哪两'
_MAIN_SOURCES = r'\b(?:sources?|categories|types)\b|哪两类|哪两种|来源|构成'
_RECOGNITION_QUESTION = r'\b(?:recogniz\w+|recognis\w+|earn\w+)\b|确认(?:为)?收入|确认为收入'
_WHEN = r'\bwhen\b|何时|什么时候'
_MIX_PREDICATE = re.compile(r'\b(?:primarily|mainly) (?:relates? to|represents?|consists? of|comprises|comes? from)\b|\b(?:consists? of|comes? from|is derived from)\b', re.I)
_SUBCATEGORY = re.compile(r'[,;]\s*(?:which|including|such as)\b|\b(?:may|can) include\b', re.I)
_TIMING = re.compile(r'\b(?:recogniz\w+|recognis\w+|earn\w+)\b.{0,35}\b(?:when|upon|over|as|at|on)\b', re.I)
_EXPENSE_CHANGE = re.compile(r'\b(?:operating expenses? (?:increased|grew|rose|declined|decreased)|(?:increase|decrease) in operating expenses?)\b[^.!?]{0,120}\b(?:due to|driven by|attributable to|because)\b', re.I)
_EXPENSE_CATEGORIES = {
    'research_and_development': re.compile(r'\b(?:research and development|R&D)\b', re.I),
    'selling_general_and_administrative': re.compile(r'\b(?:selling,? general and administrative|SG&A)\b', re.I),
}
_SEGMENT_SUBJECT = re.compile(r'\b((?:[A-Z][\w&-]*[ \t]+){1,4})segment\s+(?:earnings|operating income|gross profit)\b')
_ENUM = re.compile(r'\b(?:including|such as|consists of)\b', re.I)
_PART = re.compile(r'(?<=[.!?;])\s+(?=[A-Z\u2022])|\n+|[。；！？]')
_TECHNICAL = re.compile(r'\b(?:bandwidth|density|frequency|latency|power|performance|throughput|capacity|precision)\b', re.I)
_AGREEMENT_ACTION = re.compile(r'\b(?:terminat\w*|expir\w*|renew\w*|extend\w*|amend\w*|cancel\w*|replac\w*)\b', re.I)
_ACQUISITION_EFFECT = re.compile(
    r'\b(?:giving|enabling|gave|resulted in|brought)\b|'
    r'\b(?:acquisition|merger).{0,85}?\b(?:adds|expands|provides|enables|broadened|strengthened)\b', re.I)
_STRATEGY = re.compile(r'\b(?:strateg(?:y|ic)|portfolio|capabilit(?:y|ies)|technology stack|offerings?)\b', re.I)
_UNIT = re.compile(r'\bper\s+(?:gigabit|megabit|unit|share|wafer|device|customer)\b|每(?:吉比特|兆比特|单位|股|片|台)', re.I)
_GENERAL = set('acquired acquisition after company end increase growth quarter report net revenue strategy unit which would'.split())


def relationship_need(query):
    def has(pattern):
        return re.search(pattern, query, re.I)

    if has(_PARAMETERS) and has(_CONTROLS):
        return 'control_parameters'
    if has(_AGREEMENT) and has(r'\b(?:after|happened|terminat\w+|expir\w+|chang\w+|renew\w+)\b|以后|后来|终止|续期|变化'):
        return 'agreement_action'
    if has(_ACQUISITION) and has(_CAPABILITY):
        return 'acquisition_capability'
    if has(_PRODUCT_REVENUE) and has(_WHY):
        return 'product_revenue_driver'
    if has(_SCOPE_SEGMENT) and has(_EXPENSE) and has(_WHY):
        return 'segment_expense_driver'
    if has(_EXPENSE) and has(_TWO) and (has(_WHY) or has(r'\b(?:reasons?|factors?)\b')):
        return 'operating_expense_driver'
    if has(_ADVANCE_REVENUE) and has(_MAIN_SOURCES) and has(_TWO):
        return 'advance_revenue_sources'
    if has(_ADVANCE_REVENUE) and has(_RECOGNITION_QUESTION) and has(_WHEN):
        return 'advance_revenue_recognition'
    if has(_WORKLOAD) and has(r'\b(?:which|what|design\w+)\b|哪些|用于'):
        return 'workload_list'
    if has(_WHY) and _UNIT.search(query):
        return 'unit_cost_cause'
    if has(_WHY) and has(_QUARTER_END):
        return 'quarter_end_cause'
    return ''


def _prose_clauses(text):
    # A bare table row contains labels and values, not the explanatory relation.
    return [line for line in _PART.split(text) if '|' not in line]


def _two_sources(text):
    verb = _MIX_PREDICATE.search(text)
    if not verb or not re.search(_ADVANCE_REVENUE, text[:verb.start()], re.I):
        return False
    # A list inside a qualifying relative clause describes subtypes of one
    # stated source. It does not supply a second source for the balance.
    sources = _SUBCATEGORY.split(text[verb.end():], maxsplit=1)[0]
    return bool(re.search(r'\b\w[\w -]*\s+(?:and|as well as)\s+\w', sources, re.I))


def _local_match(kind, text):
    def has(pattern):
        return re.search(pattern, text, re.I)

    if kind == 'control_parameters':
        return (has(_CONTROLS) and _ENUM.search(text)
                and len({word.lower() for word in _TECHNICAL.findall(text)}) >= 2)
    if kind == 'agreement_action':
        return _AGREEMENT_ACTION.search(text) and has(_AGREEMENT)
    if kind == 'acquisition_capability':
        return has(_ACQUISITION) and _STRATEGY.search(text) and _ACQUISITION_EFFECT.search(text)
    if kind == 'product_revenue_driver':
        return has(_PRODUCT_REVENUE) and _CAUSE.search(text)
    if kind == 'segment_expense_driver':
        return has(_SCOPE_SEGMENT) and has(
            r'\boperating expenses?\b[^.!?]{0,110}\b(?:due to|driven by|attributable to|because)\b')
    if kind == 'operating_expense_driver':
        change = _EXPENSE_CHANGE.search(text)
        return bool(change and re.search(r'\b\w+[^.!?]{0,100}\band\b\s+\w', text[change.end():], re.I))
    if kind == 'advance_revenue_sources':
        return _two_sources(text)
    if kind == 'advance_revenue_recognition':
        return has(_ADVANCE_REVENUE) and _TIMING.search(text)
    if kind == 'workload_list':
        return (has(_WORKLOAD) and has(r'\b(?:designed|built|optimized)\b') and _ENUM.search(text))
    if kind == 'unit_cost_cause':
        return _UNIT.search(text) and _CAUSE.search(text)
    return has(_QUARTER_END) and has(r'\b(?:given|due to|because|driven by|as a result of)\b')


def _supporting_clauses(row, kind):
    clauses = _prose_clauses(row['content'])
    if kind in {'quarter_end_cause', 'segment_expense_driver'}:
        # A period or segment may be introduced in the immediately preceding
        # sentence. Keep it in the same original paragraph, not across sections.
        for paragraph in row['content'].split('\n\n'):
            parts = _prose_clauses(paragraph)
            clauses.extend(f'{a} {b}' for a,b in zip(parts, parts[1:]))
    return [clause for clause in clauses if _local_match(kind,clause)]


def relationship_strength(row, kind, terms):
    return max((len(set(tokenize(clause)) & terms - _GENERAL) for clause in _supporting_clauses(row, kind)), default=0)


def relationship_context(row, kind):
    """Return a disclosed scope, limited to visible evidence on the candidate."""
    if kind in {'quarter_end_cause','advance_revenue_recognition'}:
        return 'direct_statement' if _supporting_clauses(row, kind) else None
    if kind != 'operating_expense_driver':
        return None
    text = row['content']
    heading = str(row.get('embedding_context') or '')
    for label, pattern in _EXPENSE_CATEGORIES.items():
        if (pattern.search(heading) or pattern.search(text[:160])) and _CAUSE.search(text) and re.search(_EXPENSE,text,re.I):
            return label
    if _supporting_clauses(row, kind):
        if segment := _SEGMENT_SUBJECT.search(text):
            return segment[1].strip() + ' segment'
        return 'operating_expenses'
    return None
