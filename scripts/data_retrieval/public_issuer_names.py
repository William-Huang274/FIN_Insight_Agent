"""Build public issuer search hints from an explicit list of legal names."""
from argparse import ArgumentParser
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import unicodedata

import httpx


def norm(name):
    return ' '.join(unicodedata.normalize('NFKC',name).casefold().split())


def resolve(get, name):
    api = 'https://www.wikidata.org/w/api.php'
    results = get(api, params=dict(action='wbsearchentities',format='json',language='en',search=name))
    for hit in results['search'][:3]:
        qid = hit['id']
        if not re.fullmatch(r'Q[0-9]+',qid):
            continue
        doc = get('https://www.wikidata.org/wiki/Special:EntityData/'+qid+'.json')['entities'][qid]
        lei = {c['mainsnak'].get('datavalue',{}).get('value','') for c in doc['claims'].get('P1278',[])
               if c['rank']!='deprecated'}
        if len(lei)!=1 or not re.fullmatch('[A-Z0-9]{18}[0-9]{2}',code:=next(iter(lei))):
            continue
        ref = get('https://api.gleif.org/api/v1/lei-records/'+code)['data']
        entity = ref['attributes']['entity']
        if ref['id'] != code or entity['status']!='ACTIVE':
            continue
        legal = [entity['legalName']['name'], *[v['name'] for v in entity.get('otherNames',[])
                                              if v['type']=='ALTERNATIVE_LANGUAGE_LEGAL_NAME']]
        if norm(name) not in {norm(n) for n in legal}:
            continue
        aliases = set()
        for lang in ('en','zh','zh-cn','zh-hans','zh-hant','ja','ko'):
            for item in [doc['labels'].get(lang,{}), *doc['aliases'].get(lang,[])]:
                label=item.get('value','')
                if 2<=len(label)<=80 and not label.isdigit() and re.fullmatch(r'[\w .&・-]+',label):
                    aliases.add(label)
        yield dict(lei=code,legal=legal,hints=sorted(aliases),wikidata=qid,revision=doc.get('lastrevid'),
                   checked_at=datetime.now(timezone.utc).isoformat())


def bulk_records(paths):
    """Import archived SEC tickers and origin-labelled disclosure directory exports."""
    import csv
    for path in paths:
        with path.open(encoding="utf-8-sig",newline="") as f:
            reader=csv.DictReader(f)
            columns=set(reader.fieldnames or [])
            if not ({"cik_str","ticker","title"}<=columns or {"项目","来源","对象键","记录"}<=columns):
                raise ValueError("unknown_public_issuer_directory")
            for row in reader:
                if "cik_str" in row:
                    cik=row["cik_str"].strip()
                    if not re.fullmatch(r"\d{1,10}",cik) or int(cik)==0:
                        raise ValueError("invalid_sec_cik")
                    yield dict(identity="CIK::"+cik.zfill(10),legal=[row["title"]],
                               hints=[row["ticker"]],directory="SEC")
                elif row["项目"]=="D1-CN-A-FILING":
                    org,name=json.loads(row["记录"])
                    code=row["对象键"]
                    if not re.fullmatch(r"\d{6}",code) or not re.fullmatch(r"[a-zA-Z0-9_-]+",org):
                        raise ValueError("invalid_cninfo_identity")
                    yield dict(identity="CNINFO::"+org,legal=[],hints=[code,name],directory="CNINFO")
                elif row["项目"] in ("D1-EU-FILING","D1-UK-FILING"):
                    info=json.loads(row["记录"])
                    lei=info.get("lei") or ""
                    if not re.fullmatch(r"[A-Z0-9]{18}\d{2}",lei):
                        continue
                    name=info.get("issuer") or info.get("company")
                    if name:
                        yield dict(lei=lei,legal=[],hints=[name],directory=row["项目"])


def consolidate(rows):
    grouped={}
    for r in rows:
        key=r.get("identity") or "LEI::"+r["lei"]
        if key not in grouped:
            grouped[key]=dict(r,legal=[],hints=[],directories=[])
        entry=grouped[key]
        for field in ("legal","hints"):
            for value in r[field]:
                if isinstance(value,str) and 1<len(value.strip())<=160 and value not in entry[field]:
                    entry[field].append(value)
        name=r.get("directory","verified_aliases")
        if name not in entry["directories"]:
            entry["directories"].append(name)
    return list(grouped.values())


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('names',nargs='*')
    parser.add_argument('--directory',type=Path,action='append',default=[])
    parser.add_argument('--verified',type=Path)
    args=parser.parse_args()
    records={}
    with httpx.Client(headers={'User-Agent':'FinSight/1.0 (public issuer verification)'},
                      timeout=18,follow_redirects=True) as client:
        def get(*a,**kw):
            return client.get(*a,**kw).raise_for_status().json()
        for name in args.names:
            try:
                found=list(resolve(get,name))
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                print(name,type(exc).__name__)
                continue
            print(name,[r['lei'] for r in found])
            for row in found:
                records[row['lei']]=row
    seeds=json.loads(args.verified.read_text(encoding="utf-8-sig")) if args.verified else []
    merged=consolidate([*seeds,*records.values(),*bulk_records(args.directory)])
    if not merged:
        raise SystemExit('No identities verified')
    with args.output.open('x',encoding='utf8') as out:
        json.dump(merged,out,ensure_ascii=False,indent=2)


if __name__=='__main__':
    main()
