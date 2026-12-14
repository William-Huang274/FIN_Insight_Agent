"""Prepare same-original SEC table lead-in links for one verified release."""

import argparse
import json
from pathlib import Path

from retrieval.table_lexical_context import build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('originals', type=Path, help='Private JSON object mapping raw SHA-256 to local HTML path')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    inputs = json.loads(args.originals.read_bytes())
    if not isinstance(inputs, dict) or not all(isinstance(path, str) for path in inputs.values()):
        parser.error('originals must map raw SHA-256 to local HTML paths')
    sources = {digest: (args.originals.parent / name).read_bytes for digest, name in inputs.items()}
    result = build(args.release, sources)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        stream.write('\n')
    print(json.dumps({**result['counts'], 'linked_tables': len(result['links'])}, sort_keys=True))


if __name__ == '__main__':
    main()
