"""Build the small, opt-in scoped BM25 pack from merged bilingual references."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import unicodedata

from retrieval.bm25_glossary import BM25Glossary, ENGLISH, FORMAT, HAN, MAX_BYTES

ACCOUNTING = {'naer-accounting', 'naer-accounting-management', 'hk-edb-accounting'}
ENGINEERING = {'naer-electronics', 'naer-electrical', 'naer-materials'}
SOURCES = ACCOUNTING | ENGINEERING | {'iek-semiconductor', 'wintech-semiconductor-definition'}


def build(path, expected):
    from opencc import OpenCC

    candidates = {}
    simplify = OpenCC('t2s.json')
    with Path(path).open('rb') as f:
        digest = file_digest(f, 'sha256').hexdigest()
        if digest != expected:
            raise ValueError('merged_glossary_digest_mismatch')
        f.seek(0)
        for line in f:
            row = json.loads(line)
            english = row['en']
            if not ENGLISH.fullmatch(english) or len(english) < 4:
                continue
            references = [e for e in row['evidence'] if e['source'] in SOURCES]
            origins = {e['source'] for e in references}
            if not origins:
                continue
            reviewed = any(e['role'] == 'reviewed_semiconductor_query_alias' for e in references)
            anchored = (reviewed or 'wintech-semiconductor-definition' in origins
                or 'iek-semiconductor' in origins
                or len(origins & ACCOUNTING) >= 2 or len(origins & ENGINEERING) >= 2
                or (origins & ACCOUNTING and len(row.get('fasb_exact_english_label_candidates', [])) == 1))
            for zh in row['zh_variants']:
                # A published semicolon can list complete parallel terms.
                pieces = [part.strip() for part in re.split('[;；]', zh)]
                if not all(HAN.fullmatch(part) for part in pieces):
                    continue
                forms = set(pieces)
                forms.update(simplify.convert(part) for part in pieces)
                for label in forms:
                    label = unicodedata.normalize('NFC', label)
                    if not 4 <= len(label) <= 24 or not HAN.fullmatch(label):
                        continue
                    alternate = candidates.setdefault(label, {})
                    term = alternate.setdefault(english.casefold(), [english, set(), False, False])
                    term[1].update(origins)
                    term[2] |= bool(anchored)
                    term[3] |= reviewed

    entries, counts = [], Counter()
    for zh, alternatives in sorted(candidates.items()):
        if len(alternatives) != 1:
            counts['ambiguous_aliases_skipped'] += 1
            continue
        [(english, origins, anchored, reviewed)] = alternatives.values()
        if not anchored:
            counts['uncorroborated_aliases_skipped'] += 1
            continue
        entries.append([zh,english,sorted(origins)])
        counts['reviewed_aliases' if reviewed else 'published_aliases'] += 1
    value = {'format':FORMAT, 'source_sha256':digest, 'opencc':version('opencc'), 'entries':entries}
    data = (json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError('scoped_bm25_glossary_pack_too_large')
    BM25Glossary(data)
    return data, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('merged_jsonl', type=Path)
    parser.add_argument('output_json', type=Path)
    parser.add_argument('--source-sha256', required=True)
    args = parser.parse_args()
    data, counts = build(args.merged_jsonl,args.source_sha256)
    with args.output_json.open('xb') as f:
        f.write(data)
    print(json.dumps({'output_sha256':sha256(data).hexdigest(), 'bytes':len(data), **counts},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
