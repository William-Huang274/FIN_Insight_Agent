"""Offer a separate earlier-work lookup when ordinary analysis starts using the library.

This is a conservative convenience policy, never an access decision. The two
existing readers own authorization, dates, dependencies and exact versions.
No hidden model call, synthetic user message or guessed company is needed.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from functools import lru_cache
import json
import re
from threading import Lock
import unicodedata

from .related_research import history_date

@lru_cache(maxsize=8)
def scoped_schema(tool, field, *, excluded=False):
    """Ask in the normal tool call. Preserve the old wire parser for saved calls."""
    from pydantic import create_model
    base = tool.model_fields[field].annotation

    class PrivateSelection(base):
        @classmethod
        def __get_pydantic_json_schema__(cls, core, handler):
            schema = handler.resolve_ref_schema(handler(core))
            if excluded:
                props = schema['properties']
                space = props['source_space']
                space['enum'] = [v for v in space['enum'] if v != 'history']
                space['description'] = ('Use an enabled space only. This session excludes previous '
                                        'research. Choose library for company documents and data.')
                props.pop('history_kind', None)
                props.pop('memory_region', None)
                return schema
            schema['properties']['prior_work'] = dict(type='string', enum=['compare', 'skip'],
                description=(
                    'Choose the scope of this user question. For ordinary analysis, comparison or follow-up '
                    'using the company library, choose compare even in a new private conversation. The host '
                    'can then check authorized earlier work using the original question. Treat it as hypotheses. '
                    'Choose skip for other spaces, simple lookups, rewriting, unclear intent, any restricted '
                    'sources, no-history or independent requests, title-only or single-collection requests. '
                    'Respect earlier user restrictions and dates. Never expand a narrower scope.'))
            schema['required'] = [*schema.get('required', []), 'prior_work']
            return schema

    return create_model(tool.__name__, __base__=tool, __doc__=tool.__doc__, **{field: (PrivateSelection, ...)})


# The model interprets intent in context. These additional abstentions cover
# clear restrictions and ambiguous dates. They are NOT a privacy boundary.
# The durable thread flag removes every history reader irrespective of wording.
_LIMIT = re.compile(
    r'仅(?:限|用|据|按|看|查|参考|依据|根据)|限定|限于|严格以|以.{0,16}为准|只(?:能|限|用|据|看|按|查|读|从|取|选|列|'
    r'参考|依据|根据|允许|基于|使用|考虑|结合|分析|对照)|就用|限用|'
    r'(?:别|勿|不要|不用|不得|不许|禁止|不能|无需|不再|不准|避免|不)(?:再|去|要|直接)?'
    r'(?:翻|看|查|调|读|搜|参考|引|接触|混入|带入|使用|发|把|依赖|结合|打开|用|访问)|'
    r'忽略|排除|不纳入|独立(?:做|看|分析|判断|研究)|从零|从头|资料范围|限定范围|约好的范围|'
    r'仅来自|完全基于|范围.{0,18}为止|除.{1,20}外.{0,20}不|只依據|僅|だけで|参照しない|'
    r"\b(?:only|solely|exclusively|without|ignore|exclude|independently|start (?:fresh|over)|"
    r"from scratch|stick to|restricted to|limited to|do not|don't|never|alone|nothing else|"
    r"leave .{1,48} out|no (?:history|prior|previous|notes|past))\b", re.I)
_DATE = re.compile(r"(?<!\d)(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})日?(?!\d)")
_AS_OF = re.compile(r"截至|截止|站在|彼时|当时(?:看|可|已|的信息)|时点|以前披露|之前披露|"
                    r"\b(?:as of|as at|at the time|known (?:on|by)|before|cutoff|point.in.time)\b", re.I)


def _norm(text):
    return unicodedata.normalize('NFKC', text).lower().replace('’', "'")


def _limited(text):
    # A preference for primaries does not forbid consulting earlier views.
    text = re.sub(r'不只(?:是)?(?=看|用|参考)|只能作为(?:待核实的)?(?:观点|线索|参考)|'
                  r"don't rely on [^.!?]{1,48} alone\b", '', text)
    return bool(_LIMIT.search(text))


def company_grants(grants, *, excluded=False):
    from dataclasses import replace
    return [replace(g, tool=g.tool.model_copy(update={
                'args_schema': scoped_schema(g.tool.args_schema, 'request', excluded=excluded)}))
            if g.tool.name == 'read_company_library' else g for g in grants]


def original_lookup(question, *, prior=(), ceiling=None):
    """Return the unedited question and the tightest applicable day, or abstain.

    Do not infer a source cutoff from a fiscal year. If a date restriction
    cannot be represented to the day, leave selection to the scoped readers.
    """
    if not isinstance(question, str) or not 0 < len(question.strip()) <= 4000 or len(question) > 4000:
        return None
    text = _norm(question)
    if _limited(text):
        return None
    if any(not isinstance(p, str) or _limited(_norm(p)) or _AS_OF.search(_norm(p)) for p in prior):
        return None
    # Resolve an explicit present-day clause using the same UTC day as the
    # conversation runtime. Keep the original query and any tighter ceiling.
    # Mixed cutoffs, intraday requests and earlier restrictions still abstain.
    present = re.compile(r"(?:^|[。!?，,；;]\s*)(?:站在今天|截至今天|截止到今天|截至今日|截至目前)(?=$|[。!?，,；;])")
    rest, count = present.subn(" ", text)
    if count:
        if count != 1 or _AS_OF.search(rest) or _DATE.search(rest) or re.search(
            r"当年|彼时|当时|上月底|年初|昨天|昨日|上周|上季度末|当日|之前公布|以前公布", rest
        ):
            return None
        try:
            today = datetime.now(timezone.utc).date().isoformat()
            return dict(query=question, as_of=history_date(today, ceiling))
        except (TypeError, ValueError):
            return None
    dates = _DATE.findall(text)
    if len(dates) > 1 or (_AS_OF.search(text) and not dates):
        return None
    try:
        day = date(*map(int, dates[0])).isoformat() if dates else None
        return dict(query=question, as_of=history_date(day, ceiling))
    except (TypeError, ValueError):
        return None


class ResearchHistoryLookup:
    """Claim at most one extra native read per ordinary paper, including recovery."""

    def __init__(self, question, ceiling, restored):
        self.lookup = original_lookup(question, ceiling=ceiling)
        self.lock = Lock()
        self.done = False
        for obs in restored:
            saved = None
            library = False
            for item in obs.get('content') or ():
                if not isinstance(item, dict):
                    continue
                if item.get('question_history_lookup') or item.get('source_space') == 'history':
                    self.done = True
                library |= item.get('source_space') == 'library'
                navigation = item.get('navigation')
                if isinstance(navigation, dict) and isinstance(navigation.get('question_scope'), dict):
                    saved = navigation['question_scope']
            if saved:
                self.done |= saved.get('pending') is not True
                if self.lookup:
                    self.lookup['as_of'] = history_date(saved.get('as_of'), self.lookup['as_of'])
            elif library:
                # Never infer an old decision to consult history on recovery.
                self.done = True

    def checkpoint(self):
        with self.lock:
            return dict(pending=bool(self.lookup) and not self.done,
                        as_of=(self.lookup or {}).get('as_of'))

    def __call__(self, selection):
        # The existing source-document contract caps a query at 600 characters.
        # Do not silently cut off the end of a question or its conditions.
        if not self.lookup or len(self.lookup['query']) > 600:
            return None
        with self.lock:
            if self.done:
                return None
            if selection.source_space == 'library' and selection.prior_work != 'compare':
                self.done = True
                return None
            if selection.source_space == 'history':
                # The researcher already chose where to look. Do not broaden it.
                self.done = True
                return None
            if selection.source_space != 'library':
                return None
            cutoff = history_date(selection.date_end.isoformat() if selection.date_end else None,
                                  self.lookup['as_of'])
            self.lookup['as_of'] = cutoff
            # Research frequently opens directory and history in the same batch.
            # Wait until actual acquisition before supplying an otherwise missed lookup.
            if selection.operation not in {'search', 'read', 'data'}:
                return None
            self.done = True
        return dict(source_space='history', history_kind='related', operation='search',
                    query=self.lookup['query'], limit=3, date_end=cutoff)


def conversation_lookup(state, call):
    """Pick one call deterministically even if the tool node runs its batch in parallel."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    messages = state.get('messages', ())
    users = [(i, m.content) for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if not users or call.get('name') != 'read_company_library':
        return None
    start, question = users[-1]
    recent = messages[start+1:]
    if not recent or not isinstance(recent[-1], AIMessage):
        return None
    for m in recent:
        if isinstance(m, ToolMessage) and m.name in {
                'find_related_research', 'read_project_history', 'read_research_history', 'read_company_library'}:
            return None
    batch = recent[-1].tool_calls
    if any(t['name'] in {'find_related_research', 'read_project_history', 'read_research_history'} for t in batch):
        return None
    reads = [t for t in batch if t['name'] == 'read_company_library']
    if not reads or reads[0]['id'] != call.get('id'):
        return None
    cutoff = None
    try:
        for t in reads:
            args = t['args']
            request = args.get('request', {})
            if request.get('source_space', 'library') != 'library' or request.get('prior_work') != 'compare':
                return None
            cutoff = history_date(history_date(args.get('as_of'), request.get('date_end')), cutoff)
    except (AttributeError, TypeError, ValueError):
        return None
    return original_lookup(question, prior=[p for _, p in users[:-1]], ceiling=cutoff)


def conversation_history_middleware(find):
    """Join only the separately labelled history result inside native receipt persistence."""
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.messages import ToolMessage
    from langchain_core.tools import ToolException

    class QuestionHistory(AgentMiddleware):
        async def awrap_tool_call(self, request, handler):
            result = await handler(request)
            if not isinstance(result, ToolMessage) or result.status != 'success':
                return result
            lookup = conversation_lookup(request.state, request.tool_call)
            if not lookup or not isinstance(result.artifact, dict):
                return result
            try:
                # The normal tool verifies the owner, scope and material dependencies
                # and emits the real discovery and body-read events.
                body = await find.ainvoke(dict(query=lookup['query'], as_of=lookup['as_of'] or ''))
                previous = json.loads(body)
            except ToolException:
                previous = dict(status='unavailable', notice='Earlier research could not be checked. '
                                'Do not infer that no prior work exists.')
            extra = dict(question_history_lookup=dict(
                basis='Original question. Earlier views only. Verify against primary disclosures.',
                as_of=lookup['as_of'], result=previous))
            return result.model_copy(update={
                'content': json.dumps({**json.loads(result.content), **extra}, ensure_ascii=False),
                'artifact': {**result.artifact, **extra}})

    return QuestionHistory()
