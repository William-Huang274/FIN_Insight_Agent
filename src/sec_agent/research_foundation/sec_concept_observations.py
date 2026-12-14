"""Retrieve exactly dated SEC concept observations without treating JSON as an article."""
from datetime import date, datetime
import hashlib
import json
import re

from .external_sources import ExternalSourceError

_DATE = re.compile(r'\b(20\d\d-\d\d-\d\d|[A-Z][a-z]+\s+\d{1,2},?\s+20\d\d)\b', re.I)
_TAG = re.compile(r'\b(?:[A-Z][a-z0-9]+){3,}\b')


def sec_concept_query(query):
    """Only dispatch an unambiguous, explicitly requested SEC XBRL concept."""
    if not re.search(r'\bSEC\b', query, re.I) or not re.search(r'\bCompany\s*Facts\b|\bCompany\s*Concept\b', query, re.I):
        return None
    ciks = set(re.findall(r'\bCIK\s*:?\s*(\d{1,10})\b', query, re.I))
    dates = {match[0].replace(',', '') for match in _DATE.finditer(query)}
    tags = set(_TAG.findall(query))
    if len(ciks)!=1 or len(tags)!=1 or len(dates)!=1:
        return None
    cik,tag,stamp = int(ciks.pop()),tags.pop(),dates.pop()
    if not cik:
        return None
    for pattern in ('%Y-%m-%d','%B %d %Y','%b %d %Y'):
        try:
            return cik,tag,datetime.strptime(stamp,pattern).date()
        except ValueError:
            continue
    return None


def select_sec_observations(body, cik, tag, end, cutoff, *, taxonomy='us-gaap'):
    if (not isinstance(body,dict) or str(body.get('cik','')).zfill(10)!=f'{cik:010d}'
            or body.get('tag')!=tag or body.get('taxonomy')!=taxonomy or not isinstance(body.get('units'),dict)):
        raise ExternalSourceError('sec_concept_identity_unconfirmed')
    rows=[]
    for unit, values in body['units'].items():
        for row in values if isinstance(values,list) else ():
            if (not isinstance(row,dict) or row.get('end')!=end.isoformat()
                    or not isinstance(row.get('filed'),str)
                    or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',row['filed'])
                    or row['filed']>cutoff.isoformat() or type(row.get('val')) not in (int,float)
                    or not re.fullmatch(r'\d{10}-\d{2}-\d{6}',str(row.get('accn','')))):
                continue
            value={k:row[k] for k in ('start','end','val','accn','form','filed','fy','fp','frame') if k in row}
            value['unit']=unit
            if value not in rows:
                rows.append(value)
    return sorted(rows,key=lambda row:(row['filed'],row.get('start',''),row['accn']))


async def read_sec_concept(concept, cutoff, user_agent):
    from .company_disclosures import CompanySources
    cik,tag,end=concept
    url=f'https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{tag}.json'
    result={'operation':'search','source_url':url,'items':[],'writer_citable':False,
            'numeric_fact_authority':False,'requested_data_route':'sec_xbrl_companyconcept',
            'cik':f'{cik:010d}','concept':tag,'observation_end':end.isoformat(),'web_search_performed':False}
    try:
        data=await CompanySources(user_agent,None).get(url,timeout=9)
        rows=select_sec_observations(json.loads(data),cik,tag,end,cutoff)
    except (ExternalSourceError,ValueError) as exc:
        return {**result,'status':'tool_failure','failure_code':getattr(exc,'code','sec_concept_invalid_response')}
    return {**result,'status':'ok' if rows else 'no_matching_observations',
            'observations':rows,'response_text_sha256':hashlib.sha256(data).hexdigest(),
            'total_matches':len(rows)}
