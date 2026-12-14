"""Conservative report binding and query weights for verified candidate releases."""

import re
import unicodedata

from retrieval.fact_period_matching import FY, dates
from retrieval.organization_search_needs import SCOPED_PHRASES
from retrieval.text import tokenize

_DASHES = str.maketrans({'‐':'-', '‑':'-', '–':'-', '−':'-'})
_FORM = re.compile(
    r'(?<![A-Za-z0-9/-])(?:10-[KQ]|20-F|40-F|8-K|6-K)(?:\s*/A)?(?![A-Za-z0-9/-])', re.I)
_KIND = re.compile(r'\bannual reports?\b|年度报告|年报|\bquarterly (?:reports?|filings?)\b|季度报告|季报', re.I)
_REPORT_PERIOD = re.compile(
    r'\s*(?:(?:for\s+the\s+)?(?:fiscal\s+)?(?:year|quarter|period)\s+)?(?:ended|ending)\s*', re.I)
_CHINESE_PERIOD = re.compile(r'截至\s*$')
_REPORT_PREFIX = re.compile(r'[^。？！;；?\n]*')
_REPORT_LIST = re.compile(r'\s*(?:,\s*(?:and\s+)?|、|，|和|与|及|\band\b)\s*', re.I)
_COMPARISON = re.compile(r'\b(?:compare|versus|vs\.?)\b|相比|比较|对比|各自|两家|兩家',re.I)
_PREFACE = re.compile(
    r'^\s*(?:in|from|according to)\s+(.{1,170}?),\s+(?=(?:what|which|how|why|when|where|did|does)\b)', re.I)
_RELEASE = re.compile(r'\b(?:quarterly\s+)?earnings (?:press release|release)\b', re.I)
_QUARTER_END = re.compile(
    r'\b(?:at|as of|on)\s+(?:the\s+)?(?:end of (?:its\s+)?(?:fiscal\s+)?quarter|quarter[- ]end)\b', re.I)
_ANNUAL = {'10-K','20-F','40-F'}
_GENERIC = {'the','a','an','and','of','to','for','from','with','in','by','income','revenue','amount',
            'operating','financial','balance','cost','total','net','group','company','year','quarter'}


def _normalized(value):
    return re.sub(r'(?<=\d)\s+(?=[年月日])', '', unicodedata.normalize('NFKC', value).translate(_DASHES))


def _locator(query):
    text = _normalized(query)
    forms = [(m, re.sub(r'\s+', '', m[0].upper())) for m in _FORM.finditer(text)]
    kinds = [(m, 'annual' if ('annual' in m[0].lower() or '年' in m[0]) else 'quarterly')
             for m in _KIND.finditer(text)]
    headers = forms or kinds
    if not headers or len({form for _,form in headers}) != 1:
        return None
    first, kind = headers[0]
    if first.start() > 140:
        return None
    for lo,hi,day in dates(text):
        if ((0 <= lo-first.end() <= 50 and _REPORT_PERIOD.fullmatch(text[first.end():lo]))
                or (0 <= first.start()-hi <= 8 and _CHINESE_PERIOD.search(text[:lo])
                    and re.fullmatch(r'\s*的?\s*',text[hi:first.start()]))):
            # A second report or comparison in the same clause does not prove
            # one file. Detached fact dates retain their own lexical weight.
            if len(headers) != 1 or _COMPARISON.search(text):
                return None
            past = max(first.end(),hi)
            return {'kind':kind,'period':day,'prefix':text[:past],'rest':text[past:],
                    'date_text':text[lo:hi],'form_text':first[0]}
    return None


def _compatible_form(form, kind):
    if kind == 'annual':
        return form in _ANNUAL
    if kind == 'quarterly':
        return form == '10-Q'
    return form == kind


def _issued_names(cik, rows):
    from sec_agent.research_foundation.company_disclosures import cached_sec_issuer_names, issuer_names
    names = {r.get('company_name') for r in rows if r.get('company_name')}
    listed = cached_sec_issuer_names(cik)
    names.update(title for title,_ in listed)
    stems = {alias for name in names for alias in issuer_names(name) if len(alias) >= 3}
    aliases = {alias for row in rows for alias in row.get('issuer_aliases', ()) if len(alias) >= 2}
    return stems | {s for _,s in listed if len(s)>=2} | {n.lower() for n in names} | aliases


def _names_in(text, names):
    result = []
    for alias in sorted(names, key=lambda s:(-len(s),s)):
        pattern = r'(?<![A-Za-z0-9])'+re.escape(alias)+r"(?:['’]s)?(?![A-Za-z0-9])"
        flags = 0 if alias.isupper() else re.I
        result.extend(match[0] for match in re.finditer(pattern, text, flags))
    return tuple(dict.fromkeys(result))


def bind_task_report(question, catalog):
    """Resolve original-task report locators without guessing comparative fact dates."""
    wording = _normalized(question)[:240]
    prefix = _REPORT_PREFIX.match(wording)[0]
    continuation = re.match(r'[?？]\s*公司在(?=(?:该|該)?(?:年报|年度报告))', wording[len(prefix):])
    if continuation and len(tuple(FY.finditer(prefix))) == 1 and not dates(prefix) and not _KIND.search(prefix):
        prefix += ' ' + _REPORT_PREFIX.match(wording[len(prefix)+1:])[0]
    forms = [(m, re.sub(r'\s+', '', m[0].upper())) for m in _FORM.finditer(prefix)]
    kinds = [(m, 'annual' if ('annual' in m[0].lower() or '年' in m[0]) else 'quarterly')
             for m in _KIND.finditer(prefix)]
    headers = forms or kinds
    if not headers or len({kind for _, kind in headers}) != 1:
        return None, None
    first, kind = headers[0]
    targets = []
    if located := _locator(prefix):
        targets = [('period_end', located['period'])]
    elif len(headers) == 1:
        before = prefix[:first.start()]
        period_list = dates(before)
        if period_list and _CHINESE_PERIOD.search(before[:period_list[0][0]]):
            tail = before[period_list[-1][1]:]
            contiguous = all(_REPORT_LIST.fullmatch(before[a[1]:b[0]]) for a, b in zip(period_list, period_list[1:]))
            if contiguous and re.fullmatch(r'\s*(?:的)?\s*(?:两份|兩份|两个|兩個|一份)?\s*', tail):
                targets = [('period_end', period) for _, _, period in period_list]
        if not targets and kind in _ANNUAL | {'annual'} and not dates(prefix):
            fiscal = tuple(FY.finditer(prefix))
            if len(fiscal) == 1 and -50 <= fiscal[0].start() - first.end() <= 50:
                lo, hi = sorted((first.end(), fiscal[0].start()))
                if not re.search(r'[？?。；;]', prefix[lo:hi]):
                    targets = [('fiscal_year', fiscal[0][1] or fiscal[0][2])]
    if not targets:
        return None, None
    groups = {}
    for document, row in catalog.items():
        if cik := row.get('registrant_cik'):
            groups.setdefault(cik, {})[document] = row
    owners = [cik for cik, rows in groups.items() if _names_in(prefix, _issued_names(cik, rows.values()))]
    if len(owners) != 1:
        return None, None
    [cik] = owners
    selected = set()
    requested = []
    for field, value in dict.fromkeys(targets):
        matches = {document for document, row in groups[cik].items()
                   if row.get('sec_document_role', 'primary') == 'primary'
                   and _compatible_form(row.get('form'), kind) and str(row.get(field)) == value}
        keys = {groups[cik][document].get('original_filing_key') for document in matches}
        if len(keys) != 1 or None in keys:
            return None, dict(status='unresolved', registrant_cik=cik, report_kind=kind,
                              target={field: value}, matching_originals=len(keys))
        selected.update(matches)
        requested.append({field: value, 'original_filing_key': next(iter(keys))})
    return selected, dict(status='verified', registrant_cik=cik, report_kind=kind,
                          filings=requested, selected_sources=len(selected), basis='admitted_task_question')


def bind(request, catalog):
    locator = _locator(request.query)
    if locator is None:
        return set(catalog), {}, {}
    groups = {}
    for data in catalog.values():
        if cik := data.get('registrant_cik'):
            groups.setdefault(cik, []).append(data)
    names = {cik:_issued_names(cik, rows) for cik,rows in groups.items()}
    owners = {cik:_names_in(locator['prefix'], aliases) for cik,aliases in names.items()}
    owners = {cik:matches for cik,matches in owners.items() if matches}
    basis = 'catalog_name_in_original_report_locator'
    explicit = request.organization_filter
    if not owners and explicit and explicit.issuer_id:
        from retrieval.sec_document_registration import cik as normalize_cik
        attested = normalize_cik(explicit.issuer_id)
        if attested and set(groups) == {attested}:
            owners = {attested: ()}
            basis = 'caller_cik_and_explicit_original_form_and_period'
    if len(owners)!=1:
        return set(catalog), {}, {'status':'unresolved_issuer','period_end':locator['period']}
    [cik] = owners
    selected = {doc for doc,row in catalog.items() if row.get('registrant_cik')==cik
                and row.get('period_end')==locator['period'] and _compatible_form(row.get('form'),locator['kind'])}
    if len(selected)!=1:
        return set(catalog), {}, {'status':'no_unique_verified_filing','period_end':locator['period']}
    return selected, {'locator':locator,'names':names[cik]}, {'status':'verified','registrant_cik':cik,
        'form':catalog[next(iter(selected))]['form'],'period_end':locator['period'],'basis':basis,
        'selected_sources':1,'prior_sources':len(catalog)}


def _selected_source_weights(request, catalog, terms):
    if len(catalog) != 1:
        return {}
    row = next(iter(catalog.values()))
    cik = row.get('registrant_cik')
    if not cik:
        return {}
    # Heading locators are disposable only inside an already selected
    # source. The rest of the question can still ask about a form or issuer.
    names = _issued_names(cik, [row])
    weights = {}
    wording = request.organization_lexical_query or request.query
    if (request.document_id and isinstance(row.get('form'), str) and row['form'].startswith('EX-')
            and (location := _PREFACE.search(wording))
            and (release := _RELEASE.search(location[1]))):
        locator = location[1]
        remaining = set(tokenize(wording[location.end():]))
        for surface, scale in ((release.group(), .25), *((name, .55) for name in _names_in(locator, names))):
            for term in tokenize(surface):
                if term in terms and term not in remaining:
                    weights[term] = scale
    selector = request.organization_filter
    if (selector and selector.period_end and row.get('period_end') == selector.period_end.isoformat()
            and (quarter := _QUARTER_END.search(wording))):
        targets = [(lo, hi) for lo, hi, day in dates(wording) if day == row['period_end']]
        raw_targets = dates(_normalized(request.query))
        if (len(raw_targets) == len(targets) == 1 and raw_targets[0][2] == row['period_end']
                and 0 <= targets[0][0] - quarter.end() <= 4):
            remainder = wording[targets[0][1]:]
            remaining = set(tokenize(wording[:quarter.start()] + ' ' + remainder))
            for term in tokenize(quarter.group()):
                if term in terms and term not in remaining:
                    weights.setdefault(term, .25)
            # In "balance of Issuer at quarter-end DATE", the owner is
            # independently attested by the same exact date/CIK scope.
            if selector.issuer_id:
                from retrieval.sec_document_registration import cik as normalize_cik
                if normalize_cik(selector.issuer_id) == cik:
                    for name in _names_in(wording[:quarter.start()], names):
                        owner = re.search(r'\bof\s+' + re.escape(name) + r'\s*$', wording[:quarter.start()], re.I)
                        if owner:
                            other = set(tokenize(wording[:owner.start()] + ' ' + remainder))
                            for term in tokenize(name):
                                if term in terms and term not in other:
                                    weights.setdefault(term, .55)
    return weights


def scoring_terms(request, terms, proof, glossary_receipt, *, catalog=None):
    weights = {}
    for locator in (proof.get('locator'), _locator(request.organization_lexical_query or '') if proof else None):
        if locator is None or locator['period']!=proof['locator']['period']:
            continue
        surviving = set(tokenize(locator['rest']))
        for surfaces,weight in (((locator['date_text'],),.15),((locator['form_text'],),.25),
                                (_names_in(locator['prefix'],proof['names']),.55)):
            for surface in surfaces:
                for word in tokenize(surface):
                    if word in terms and word not in surviving:
                        weights[word] = min(weights.get(word,1.0),weight)
    # A bare token that occurs again in the fact clause still does useful
    # work. Preserve it even when another language exposed a locator match.
    if proof:
        fact_terms = set(tokenize(proof['locator']['rest']))
        if translated := _locator(request.organization_lexical_query or ''):
            fact_terms.update(tokenize(translated['rest']))
        weights = {term:w for term,w in weights.items() if term not in fact_terms}
    elif catalog:
        weights.update(_selected_source_weights(request, catalog, terms))
    additions, preferred = [], set()
    original = ' '+' '.join(tokenize(request.query))+' '
    for _,surfaces in SCOPED_PHRASES:
        if any(' '+' '.join(tokenize(s))+' ' in original for s in surfaces if s):
            for surface in surfaces:
                if re.fullmatch(r'[A-Z][A-Z0-9]{1,7}',surface):
                    alias = surface.lower()
                    if alias not in terms and alias not in additions and len(additions)<3:
                        additions.append(alias)
                    preferred.add(alias)
    for match in glossary_receipt.get('scoped_bm25_glossary',{}).get('matches',[]):
        words = tokenize(match['en'])
        # A compound is one term in the glossary, but BM25 adds each of its
        # words independently. Keep their original weights until an exact
        # phrase match can be credited as a unit.
        if len(words)==1 and len(words[0])>2 and words[0] not in _GENERIC:
            preferred.add(words[0])
    terms += tuple(additions)
    for word in sorted(preferred & set(terms)):
        weights.setdefault(word,1.20)
    return terms, weights
