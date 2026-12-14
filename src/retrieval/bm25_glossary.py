"""Local, versioned bilingual query expansions for scoped BM25."""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from .text import tokenize

FORMAT = 'scoped-bm25-glossary.v1'
MAX_BYTES = 8 * 1024 * 1024
HAN = re.compile(r'[\u3400-\u9fff]+')
ENGLISH = re.compile(r"[A-Za-z][A-Za-z0-9'-]*(?: [A-Za-z0-9][A-Za-z0-9'-]*){0,5}")
DIGEST = re.compile(r'[a-f0-9]{64}')
SOURCE = re.compile(r'[a-z][a-z0-9-]{0,79}')
_NEGATED = re.compile(r'(?:不含|不包括|不要|不看|不考虑|排除|忽略|而非|而不是|非)\s*$')


class BM25Glossary:
    def __init__(self, data):
        value = json.loads(data)
        if (value['format'] != FORMAT or not DIGEST.fullmatch(value['source_sha256'])
                or not isinstance(value['entries'], list) or not value['entries']):
            raise ValueError('organization_bm25_glossary_invalid_manifest')
        self.sha256 = sha256(data).hexdigest()
        self._entries = {}
        for label, english, sources in value['entries']:
            if (not HAN.fullmatch(label) or not 4 <= len(label) <= 24 or label in self._entries
                    or not ENGLISH.fullmatch(english) or not isinstance(sources, list) or not sources
                    or any(not SOURCE.fullmatch(s) for s in sources)):
                raise ValueError('organization_bm25_glossary_invalid_entry')
            self._entries[label] = (english, tuple(sources))
        self._lengths = sorted({len(label) for label in self._entries}, reverse=True)

    @classmethod
    def from_file(cls, path):
        resolved = Path(path).resolve(strict=True)
        identity = resolved.stat()
        return _load_glossary(resolved, identity.st_mtime_ns, identity.st_size, identity.st_ino)

    def expand(self, question, terms, *, stopwords, protected=()):
        question = unicodedata.normalize('NFC', question)
        original_terms = set(terms)
        additions, matches, selected = [], [], []
        reserved = [(m.start(), m.end(), label) for label in protected
                    for m in re.finditer(re.escape(label), question) if label]
        hits = []
        for part in HAN.finditer(question):
            for start in range(part.start(), part.end()):
                for length in self._lengths:
                    end = start + length
                    if end > part.end():
                        continue
                    label = question[start:end]
                    if label in self._entries:
                        hits.append((start, end, label))
                        break
        for start, end, label in sorted(hits, key=lambda hit: (-(hit[1] - hit[0]), hit[0])):
            if (any(start < b and a < end and len(old) >= len(label) for a,b,old in reserved)
                    or any(start < b and a < end for a,b in selected)
                    or _NEGATED.search(question[max(0,start-6):start])):
                continue
            selected.append((start, end))
            english, sources = self._entries[label]
            tokens = tuple(t for t in dict.fromkeys(tokenize(english))
                           if t not in stopwords and not t.isdigit())
            new = [t for t in tokens if t not in original_terms and t not in additions]
            if new and len(additions) + len(new) > 8:
                continue
            additions.extend(new)
            matches.append({'zh':label, 'en':english, 'sources':sources, 'added_terms':new})
            if len(matches) == 2:
                break
        return terms + tuple(additions), {'sha256':self.sha256, 'matches':matches}


@lru_cache(maxsize=4)
def _load_glossary(path, mtime_ns, size, inode):
    if not 0 < size <= MAX_BYTES:
        raise ValueError('organization_bm25_glossary_invalid_size')
    data = path.read_bytes()
    identity = path.stat()
    if (len(data),identity.st_mtime_ns,identity.st_size,identity.st_ino)!=(size,mtime_ns,size,inode):
        raise ValueError('organization_bm25_glossary_changed_during_load')
    return BM25Glossary(data)
