"""Check fallback search results for lexical overlap before reading originals.

DDGS sorts its zero-overlap bucket last but still returns it when all engines
fail the query. Do not present that bucket as a successful research fallback.
This is not semantic relevance ranking; short/ambiguous queries are untouched.
"""
import re
import unicodedata
from urllib.parse import unquote, urlsplit


_HAN = r'[\u3400-\u4dbf\u4e00-\u9fff]'


def _han_phrases(text):
    normalized = unicodedata.normalize('NFKC', text)
    runs = re.findall(_HAN + '{4,}', normalized)
    return {run[offset:offset + 4] for run in runs for offset in range(len(run) - 3)}


def has_query_overlap(query, title, snippet, url):
    from ddgs.similarity import SimpleFilterRanker
    ranker = SimpleFilterRanker()
    query = re.sub(r'(?i)(?:^|\s)-?(?:site|filetype):\S+', ' ', query)
    # A model repository page names a specific release. Do not accept a
    # different model card just because its README mentions the requested one.
    path=urlsplit(url)
    ids=re.findall(r"(?i)\b[a-z][\w.-]*-[\w.-]*\d[\w.-]*-[\w.-]*\d[\w.-]*",query)
    spaced_release = re.findall(r"\b([a-z][\w.]*)\s+(v\d+(?:\.\d+)+)\s+([a-z][a-z0-9]*)\s+(\d{4,8})\b", query, re.I)
    ids.extend("-".join(parts) for parts in spaced_release)
    if ids:
        # Keep named versions together. General brand pages often mention the
        # vendor without identifying the requested release.
        body=re.sub(r"[\W_]+"," "," ".join((title,snippet,unquote(url))).lower())
        if not any(re.sub(r"[\W_]+"," ",value.strip(".").lower()) in body for value in ids):
            return False
    if path.hostname in {"huggingface.co","modelscope.cn","www.modelscope.cn"}:
        m=re.fullmatch(r"/(?:models/)?[\w.-]+/([\w.-]+)(?:/(?:resolve|blob)/[\w.-]+/README.md)?/?",path.path,re.I)
        if m and ids and not any(value.strip(".").lower() in m[1].lower() for value in ids):
            return False
    candidate = ' '.join((title, snippet, unquote(url)))
    # A Han phrase can be part of a longer title, with no surrounding spaces.
    # Admit only for original-source verification, never as an identity match.
    if _han_phrases(query) & _han_phrases(candidate):
        return True
    tokens = {t for t in ranker._extract_tokens(query) if not t.isdecimal()}
    if len(tokens) < 2:
        return True
    return ranker._has_any_token(candidate, tokens)
