"""Keep the filing-era code when a current Beijing listing resolves an older CNINFO notice."""
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit, parse_qs

import httpx

from .aktools_financial_records import CNINFO_DISCLOSURES, normalized_aktools_records

ROSTER = 'https://www.cninfo.com.cn/new/data/bj_stock.json'


async def load_directory():
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        async with client.stream('GET', ROSTER) as r:
            r.raise_for_status()
            buf = bytearray()
            async for part in r.aiter_bytes():
                buf.extend(part)
                if len(buf)>2_000_000:
                    raise ValueError('Invalid company directory size')
    return json.loads(buf)['stockList'], sha256(buf).hexdigest()


def resolve_pair(requested, row, directory):
    filed = str(row['代码']).zfill(6)
    if not (re.fullmatch('920[0-9]{3}',requested) and re.fullmatch('[48][0-9]{5}',filed)):
        raise ValueError('Different securities')
    pair = [r for r in directory if r['code'] in {requested, filed}]
    if len(pair)!=2 or {r['code'] for r in pair}!={requested,filed}:
        raise ValueError('Ambiguous directory')
    org = pair[0]['orgId']
    if not org or sum(r['orgId']==org for r in directory)!=2 or not row.get('简称'):
        raise ValueError('Non-unique organization')
    if any(r['orgId']!=org or r['category']!='A股' or r['zwjc']!=row['简称'] for r in pair):
        raise ValueError('Issuer mismatch')
    url = urlsplit(row['公告链接'])
    params = parse_qs(url.query, keep_blank_values=True)
    if (url.netloc!='www.cninfo.com.cn' or url.path!='/new/disclosure/detail'
            or params.get('orgId')!=[org] or params.get('stockCode')!=[filed]):
        raise ValueError('Viewer mismatch')
    return filed, org


async def current_disclosures(request, table, cache):
    code = request.get('symbol','')
    if not re.fullmatch('920[0-9]{3}',code) or request.get('market')!='沪深京':
        return normalized_aktools_records(CNINFO_DISCLOSURES,request,table)
    result = []
    for row in table['rows']:
        filed = str(row['代码']).zfill(6)
        mapping = {}
        if filed != code:
            if 'roster' not in cache:
                cache['roster'] = await load_directory()
            roster, digest = cache['roster']
            filed, org = resolve_pair(code, row, roster)
            mapping = dict(requested_code=code, directory_org_id=org, code_mapping_source=ROSTER,
                           directory_sha256=digest, mapping_role='current_directory_only_keep_filed_code')
        [record] = normalized_aktools_records(CNINFO_DISCLOSURES,dict(request,symbol=filed),dict(table,rows=[row]))
        result.append({**record, **mapping})
    return result
