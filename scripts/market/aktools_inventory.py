"""Stream the installed AKTools catalog as JSONL, or turn a stream into an audit CSV.

Run collection with the AKTools Python environment. No data function is called.
Summarize with the FinSight environment. A new output path is required.
"""
import argparse
import csv
from importlib.metadata import version
import json
from pathlib import Path
from urllib.parse import urlsplit


def collect():
    from aktools.core.catalog import list_interfaces, describe_interface, find_alternatives

    names = list_interfaces()
    print(json.dumps(dict(version=version('aktools'), library=version('akshare'), count=len(names))))
    for row in names:
        name = row['name']
        try:
            item = describe_interface(name)
            parsed = urlsplit(item.get('source_url') or '')
            if parsed.scheme in {'http','https'} and parsed.hostname:
                url = f'{parsed.scheme}://{parsed.hostname}{parsed.path}'
            else:
                url = ''
            result = {k:item.get(k) for k in ('name','title','source','outputs','limit_desc','rate_limit')}
            result['source_url'] = url
            result['params'] = [{k:p.get(k) for k in ('name','type','required','description')}
                                for p in item['params']]
            if item.get('rate_limit'):
                try:
                    result['alternatives'] = [entry['name'] for entry in find_alternatives(name)]
                except Exception as exc:
                    result['alternative_error'] = type(exc).__name__
        except Exception as exc:
            result = {'name':name,'error':type(exc).__name__}
        print(json.dumps(result, ensure_ascii=False))


def safe(value):
    text = str(value or '')
    return "'"+text if text.lstrip().startswith(('=', '+', '-', '@')) else text


def summarize(path, output):
    from sec_agent.agent_runtime.public_data import interface_scope

    with path.open(encoding='utf-8-sig') as file:
        header = json.loads(next(file))
        items = [json.loads(line) for line in file if line.strip()]
    if len(items)!=header['count'] or len({i['name'] for i in items})!=len(items):
        raise ValueError('Incomplete or duplicate provider catalog')
    rows = []
    for spec in items:
        scope = interface_scope(spec)
        columns = spec.get('outputs') or []
        rows.append({
            '接口':spec['name'], '功能':spec.get('title'), '原生分组':scope['provider_group'],
            '用途':scope['role'], '来源':spec.get('source'), '来源域名':urlsplit(spec.get('source_url') or '').hostname,
            '时间参数':scope['time_filter'], '适用范围原文':spec.get('limit_desc'),
            '参数':', '.join(p['name'] for p in spec.get('params',[])),
            '必填参数':', '.join(p['name'] for p in spec.get('params',[]) if p.get('required')),
            '参数说明':json.dumps([{k:p.get(k) for k in ('name','description','type')}
                                  for p in spec.get('params',[])],ensure_ascii=False),
            '输出字段和单位说明':json.dumps(columns,ensure_ascii=False) if columns else '供应商未列',
            '含访问参数':'是' if scope['access_parameter_present'] else '未见',
            '限流标记':spec.get('rate_limit') or '未声明',
            '原生备选须核口径':', '.join(spec.get('alternatives',[])) or spec.get('alternative_error',''),
            'AKTools':header['version'], 'AKShare':header['library'],
            '核验层级':spec.get('error') or '目录与声明，取数另验'})
    with output.open('x',encoding='utf-8-sig',newline='') as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows({k:safe(v) for k,v in row.items()} for row in rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    if bool(args.manifest)!=bool(args.output):
        parser.error('Pass --manifest and --output together')
    if args.manifest:
        summarize(args.manifest, args.output)
    else:
        collect()
