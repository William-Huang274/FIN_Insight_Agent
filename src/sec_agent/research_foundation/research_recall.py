"""Optional local ReMe candidate ranking. No persistent copy, network, or LLM.

Set FINSIGHT_REME_PYTHON to a separate environment with reme==0.4.2.3.
Only opaque handles and already-authorized descriptions enter the worker.
"""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys


def rank(query, descriptions):
    handles = {str(i): key for i, key in enumerate(descriptions)}
    payload = json.dumps([query, {i: descriptions[k] for i, k in handles.items()}])
    if len(payload) > 4_000_000:
        raise ValueError('候选过多，请缩小项目')
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'PATH', 'TEMP', 'TMP', 'HOME', 'USERPROFILE') if k in os.environ}
    result = subprocess.run([os.environ['FINSIGHT_REME_PYTHON'], '-I', str(Path(__file__).resolve())],
                            input=payload.encode(), capture_output=True, timeout=40, check=True, env=env)
    return [handles[i] for i in json.loads(result.stdout) if i in handles]


async def _worker():
    from reme.components.keyword_index.bm25_index import BM25Index
    from reme.components.tokenizer import RegexTokenizer
    query, descriptions = json.loads(sys.stdin.buffer.read())
    index = BM25Index()
    index.tokenizer = RegexTokenizer()
    await index.add_docs(descriptions)
    hits = await index.retrieve(query, limit=20)
    print(json.dumps([k for k, score in hits.items() if score > 0]))


if __name__ == '__main__':
    asyncio.run(_worker())
