"""Read annual filing versions from official regulator indexes and their originals."""

import asyncio
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import time
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

from lxml import etree, html

from .published_financial_records import _issuer_name


FCA_NSM_SEARCH = 'https://api.data.fca.org.uk/search'
FCA_NSM_FILES = 'https://data.fca.org.uk/artefacts/'
_XBRL = '{http://www.xbrl.org/2003/instance}'
_XHTML = '{http://www.w3.org/1999/xhtml}'
_INLINE = '{http://www.xbrl.org/2013/inlineXBRL}'


def _fca_rows(data):
    hits = data['hits']
    total = hits['total']['value']
    if type(total) is not int or not isinstance(hits['hits'], list):
        raise TypeError('Invalid FCA NSM directory response')
    return total, [hit['_source'] for hit in hits['hits']]


class _EsefReader:
    '''Stream the whole document. Keep bounded visible text and navigation offsets, never infer amounts from tags.'''
    _skip = {_XHTML+'script', _XHTML+'style', _INLINE+'header', _INLINE+'hidden'}

    def __init__(self, lei, end, limit=6000):
        self.lei, self.period = lei, end.isoformat()
        self.limit = limit
        self.stack = []
        self.hidden = self.count = self.matches = 0
        self.visible = []
        self.anchors = {}
        self.entity = self.period_end = None

    def start(self, tag, attrib):
        if not self.stack and tag != _XHTML+'html':
            raise TypeError('The report is not XHTML')
        if len(self.stack) >= 256:
            raise TypeError('Excessive XHTML nesting')
        self.stack.append(tag)
        self.hidden += tag in self._skip
        if tag == _INLINE+'nonFraction' and not self.hidden and self.stack[1:2]==[_XHTML+'body']:
            # Offsets locate candidate statement windows across languages. They are not facts.
            concept = attrib.get('name','').split(':')[-1]
            if concept in {'ProfitLossFromOperatingActivities','ProfitLoss','Assets',
                           'CashFlowsFromUsedInOperatingActivities','Equity','BasicEarningsLossPerShare'}:
                self.anchors.setdefault(concept, max(0,self.count-1400))
        if tag == _XBRL+'context':
            self.entity = self.period_end = None
        elif self.stack[-3:] == [_XBRL+'context',_XBRL+'entity',_XBRL+'identifier']:
            if attrib.get('scheme','').endswith('/iso/17442'):
                self.entity = ''
        elif self.stack[-3:] == [_XBRL+'context',_XBRL+'period',_XBRL+'endDate']:
            self.period_end = ''

    def data(self, text):
        if not self.stack:
            return
        if self.stack[-1] == _XBRL+'identifier' and self.entity is not None:
            self.entity = (self.entity + text)[:80]
        elif self.stack[-1] == _XBRL+'endDate' and self.period_end is not None:
            self.period_end = (self.period_end + text)[:40]
        if len(self.stack) >= 2 and self.stack[1] == _XHTML+'body' and not self.hidden and self.count < self.limit:
            piece = ' '.join(text.split())[:self.limit-self.count]
            if piece:
                self.visible.append(piece)
                self.count += len(piece)+1

    def end(self, tag):
        if tag == _XBRL+'context':
            if self.entity == self.lei and self.period_end == self.period:
                self.matches += 1
            self.entity = self.period_end = None
        self.hidden -= tag in self._skip
        self.stack.pop()

    def close(self):
        return self


def _read_esef(stream, lei, end, *, bind_text=False):
    digest = sha256()
    parser = etree.XMLParser(target=_EsefReader(lei, end, 16_000_000 if bind_text else 6000), resolve_entities=False,
                             no_network=True, load_dtd=False, collect_ids=False)
    while chunk := stream.read(128 * 1024):
        digest.update(chunk)
        parser.feed(chunk)
    reader = parser.close()
    if not reader.matches:
        raise TypeError('Original filing does not confirm the requested LEI and fiscal-period end')
    if reader.count < 500:
        raise TypeError('Official XHTML body excerpt is unavailable')
    text = ' '.join(reader.visible)
    result = dict(report_sha256=digest.hexdigest(), original_excerpt=text[:6000],
                  xbrl_reporting_context_matches=reader.matches, original_read_method='esef_original_xhtml')
    if bind_text:
        if reader.count >= reader.limit:
            raise TypeError('Report exceeds the bound reader text capacity')
        result['_text_for_reader'] = text
        if reader.anchors:
            result['statement_read_offsets'] = reader.anchors
    return result


def _fca_original(body, lei, end, *, bind_text=False):
    try:
        with ZipFile(body if isinstance(body,Path) else BytesIO(body)) as archive:
            reports = [n for n in archive.infolist() if re.fullmatch(
                r'(?:[A-Za-z0-9_.-]+/)*reports/[A-Za-z0-9_.-]+\.x?html', n.filename, re.I)]
            if (len(reports)!=1 or reports[0].file_size > 128_000_000
                    or not any(n.lower().endswith('.xsd') for n in archive.namelist())):
                raise TypeError('FCA ESEF package has no unique bounded annual report')
            [member] = reports
            with archive.open(member) as stream:
                original = _read_esef(stream, lei, end, bind_text=bind_text)
            if isinstance(body,Path):
                from .public_report_downloads import _digest
                package_hash = _digest(body)
            else:
                package_hash = sha256(body).hexdigest()
            return dict(original, original_sha256=package_hash, report_member=member.filename)
    except BadZipFile as exc:
        raise TypeError('Invalid FCA ESEF ZIP') from exc


async def esef_reports(session, identifier, period, country, version, cutoff, historical, paging):
    """Check an indexed copy against its package and reporting context, not a national filing version."""
    import httpx
    end = date.fromisoformat(period)
    country = country.upper()
    lei = identifier.upper() if re.fullmatch(r'[A-Za-z0-9]{18}[0-9]{2}', identifier) else ''
    if (end > cutoff or period != end.isoformat() or (country and not re.fullmatch('[A-Z]{2}', country))
            or not lei and not re.fullmatch(r"[\w .&'’(),\-]{2,150}", identifier)):
        raise ValueError('Use exact entity name or LEI, YYYY-MM-DD and optional two-letter filing jurisdiction')
    if historical:
        return 'historical_vintage_unverified', []
    # The adjacent AFM tool uses this format selector. It is not a package identity.
    if version.casefold() == 'esef':
        version = ''
    if version and not re.fullmatch(r'[A-Z0-9]{20}-[0-9]{4}-[0-9]{2}-[0-9]{2}-ESEF-[A-Z]{2}-[0-9]+',version):
        raise ValueError('For esef_reports omit query on first lookup. Only copy an actual returned package ID on continuation.')
    base = 'https://filings.xbrl.org'
    params = {'filter[entity.identifier]' if lei else 'filter[entity.name]':lei or identifier,
              'filter[period_end]':period, 'include':'entity'}
    # Only an exact continuation in this grant can reuse a pinned directory response.
    pending = getattr(session, 'pending_reports', {})
    selector = (identifier,period,country,cutoff)
    key = (*selector,version)
    pinned = pending.pop(key,None) if version else None
    if pinned and time.monotonic() < pinned[0]:
        _, result, receipt = pinned
        session.receipts.append(dict(receipt,reused_directory=True))
    else:
        result = await session.json(base+'/api/filings',params=params)
    if result.get('links',{}).get('next'):
        return 'directory_incomplete', []
    entities = {r['id']:r['attributes'] for r in result.get('included',[]) if r['type']=='entity'}
    rows = []
    for entry in result['data']:
        attr = entry['attributes']
        entity = entities[entry['relationships']['entity']['data']['id']]
        key = entity['identifier']
        code = attr['country']
        if (entry['type']!='filing' or attr['period_end']!=period or not re.fullmatch('[A-Z0-9]{18}[0-9]{2}',key)
                or not re.fullmatch('[A-Z]{2}',code)
                or (key!=lei if lei else _issuer_name(entity['name'])!=_issuer_name(identifier))):
            raise TypeError('Filing does not match issuer or period')
        if country and code!=country:
            continue
        record = attr['fxo_id']
        if '-ESEF-' not in record:
            continue
        match = re.fullmatch(f'{key}-{period}-ESEF-{code}-([0-9]+)',record)
        if not match:
            raise TypeError('Unexpected ESEF package identifier')
        path = attr['package_url']
        prefix = f'/{key}/{period}/ESEF/{code}/{match[1]}/'
        if (not path.startswith(prefix) or not re.fullmatch(r'[A-Za-z0-9_.-]+\.(zip|xbri)',path[len(prefix):],re.I)
                or not re.fullmatch('[a-f0-9]{64}',attr['sha256'])):
            raise TypeError('Unverified ESEF package locator')
        published = attr.get('published')
        stamps = [date.fromisoformat(v[:10]) for v in [published,attr['date_added']] if v]
        conflict = any(not end<=stamp<=cutoff for stamp in stamps)
        rows.append(dict(issuer=entity['name'],lei=key,period_end=period,country=code,
                         package_id=record,source_url=base+path,package_sha256=attr['sha256'],
                         index_published=published,index_added=attr['date_added'],
                         national_filing_version='unverified',
                         attachment_status='directory_date_conflict' if conflict else 'locator_only'))
    paging.update(package_candidates=len(rows),next_step='Select the exact package_id as query if multiple. '
                  'Index sequence does not identify an amendment. Confirm filing and publication dates with the national register.')
    if version:
        rows = [r for r in rows if r['package_id']==version]
    if not rows:
        return 'no_matching_returned_record', []
    if len(rows)!=1:
        return 'catalog_only',rows
    item=rows[0]
    if item['attachment_status']=='directory_date_conflict':
        return 'directory_date_conflict',rows
    root = getattr(session, 'report_root', None)
    try:
        if root is None:
            async with asyncio.timeout(105):
                body=await session.fetch(item['source_url'],max_bytes=72_000_000)
            if sha256(body).hexdigest()!=item['package_sha256']:
                item['attachment_status']='package_hash_conflict'
                return 'package_hash_conflict',rows
        else:
            from .public_report_downloads import acquire, POLL_SECONDS, PENDING_NOTICE
            transfer = await acquire(root,item['source_url'],item['package_sha256'],
                                     wait_seconds=POLL_SECONDS if version else 0.25)
            status = transfer['status']
            paging['transfer'] = transfer
            item['attachment_status'] = status
            if status=='download_pending':
                if len(pending)>=16:
                    pending.pop(next(iter(pending)))
                pending[(*selector,item['package_id'])] = (
                    time.monotonic()+1200, result, dict(session.receipts[-1]))
                paging.update(next_request=dict(source='esef_reports',identifier=identifier,
                    period=period,country=country,query=item['package_id']),
                    next_step=PENDING_NOTICE)
                return status,rows
            if status!='verified':
                paging['next_step']='No verified body. Keep the locator. Check the transfer status before retrying.'
                return ('package_hash_conflict' if status=='package_hash_conflict' else 'catalog_only'),rows
            body = Path(root)/(item['package_sha256']+'.blob')
            session.receipts.append(dict(source_url=item['source_url'],sha256=item['package_sha256'],
                                         bytes=transfer['bytes'],cache_hit=transfer['cache_hit'],
                                         captured_at=transfer['captured_at']))
        start = time.monotonic()
        original=await asyncio.to_thread(_fca_original,body,item['lei'],end,
                                         bind_text=getattr(session,'technical_library',None) is not None)
        paging['parse_seconds']=round(time.monotonic()-start,3)
        if original['original_sha256']!=item['package_sha256']:
            item['attachment_status']='package_hash_conflict'
            return 'package_hash_conflict',rows
    except (TimeoutError,httpx.HTTPError) as exc:
        item.update(attachment_status='fetch_failed',error_type=type(exc).__name__)
        return 'catalog_only',rows
    except (BadZipFile,OSError,TypeError,ValueError,etree.XMLSyntaxError,RuntimeError,NotImplementedError) as exc:
        item.update(attachment_status='unverified_package',error_type=type(exc).__name__)
        return 'catalog_only',rows
    session.report_bytes=body
    item.update(original,attachment_status='verified_indexed_copy')
    return 'ok',rows


async def _fca_edition(session, identifier, period, cutoff, *, version=''):
    end = date.fromisoformat(period)
    if end > cutoff or not re.fullmatch(r"[\w .&'’(),\-]{2,150}",identifier) or version not in {'','original','latest'}:
        raise ValueError('Provide an exact FCA issuer name or LEI, an ISO report end, and an optional version.')
    given_lei = identifier.upper() if re.fullmatch(r'[A-Z0-9]{20}',identifier,re.I) else None
    params = {'index':'nsm-search'}
    date_bound = {'name':'publication_date','value':{'from':end.isoformat()+'T00:00:00Z',
                                                      'to':cutoff.isoformat()+'T23:59:59Z'}}
    query = {'from':0,'size':50,'sort':'publication_date','sortorder':'desc',
             'criteriaObj':{'criteria':[{'name':'lei' if given_lei else 'company','value':given_lei or identifier},
                                        {'name':'headline','value':'Annual Report'}],
                            'dateCriteria':[date_bound]}}
    total, rows = _fca_rows(await session.json(FCA_NSM_SEARCH,params=params,post=query))
    if total > len(rows):
        return 'regulator_directory_limit', []
    matches = []
    for row in rows:
        if (row.get('type')!='Annual Financial Report' or row.get('tag_esef')!='Tagged'
                or row.get('document_date')!=period or row.get('IsTestSubmission') is True):
            continue
        companies = row['company'].rstrip(';').split(';')
        leis = row['lei'].rstrip(';').split(';')
        identities = [(name.strip(), lei.strip()) for name,lei in zip(companies,leis,strict=True)
                      if (lei.strip()==given_lei if given_lei else _issuer_name(name)==_issuer_name(identifier))]
        if len(identities)==1:
            matches.append((row,*identities[0]))
    group = {(row['disclosure_id'],lei) for row, _, lei in matches}
    if len(group)!=1:
        return ('filing_identity_ambiguous' if group else 'no_matching_returned_record'), []
    [(disclosure, lei)] = group
    if not re.fullmatch(r'NI-\d{9}(?:-\d+)?',disclosure) or not re.fullmatch(r'[A-Z0-9]{20}',lei):
        raise TypeError('Unexpected FCA disclosure identifier')
    history = {'from':0,'size':50,'sort':'hist_seq','sortorder':'desc',
               'criteriaObj':{'criteria':[{'name':'disclosure_id','value':disclosure}]}}
    total_versions, versions = _fca_rows(await session.json(FCA_NSM_SEARCH,params=params,post=history))
    if total_versions!=len(versions) or not versions:
        return 'filing_version_unconfirmed', []
    eligible = [row for row in versions if row['disclosure_id']==disclosure and row['document_date']==period
                and row['type']=='Annual Financial Report' and row.get('IsTestSubmission') is not True
                and lei in row['lei'].strip(';').split(';') and str(row['hist_seq']).isdecimal()
                and datetime.fromisoformat(row['submitted_date'].replace('Z','+00:00')).date() <= cutoff
                and datetime.fromisoformat(row['publication_date'].replace('Z','+00:00')).date() <= cutoff]
    if not eligible:
        return 'filing_version_unconfirmed', []
    index = min if version=='original' else max
    sequence = index(int(row['hist_seq']) for row in eligible)
    selected = [row for row in eligible if int(row['hist_seq'])==sequence]
    if len(selected)!=1:
        return 'filing_version_unconfirmed', []
    [row] = selected
    link = row['download_link']
    folder = disclosure.split('-')[0]+'-'+disclosure.split('-')[1]
    if not re.fullmatch(rf'NSM/(?:Portal|DirectUpload)/{folder}/[A-Za-z0-9_.-]+\.zip',link):
        raise TypeError('FCA attachment does not belong to the selected disclosure')
    source_url = FCA_NSM_FILES + quote(link,safe='/')
    return 'ok', [{'record_role':'official_annual_report_original','source_url':source_url,
                   'disclosure_id':disclosure,'version_sequence':sequence,'versions_visible':len(eligible),
                   'issuer_name':row['company'],'lei':lei,'report_period_end':period,'title':row['headline'],
                   'published_at':row['publication_date'],'submitted_at':row['submitted_date']}]


async def fca_nsm_annual_reports(session, identifier, period, cutoff, *, version=''):
    files=getattr(session,'regulator_files',None)
    if files:
        status,rows=await files.directory(_fca_edition,session,identifier,period,cutoff,version=version)
    else:
        status,rows=await _fca_edition(session,identifier,period,cutoff,version=version)
    if status!='ok':
        return status,rows
    [row]=rows
    identity=[row['disclosure_id'],row['version_sequence'],row['lei'],period]
    body=(await files.fetch(row['source_url'],identity) if files else
          await session.fetch(row['source_url'],max_bytes=72_000_000))
    original=await asyncio.to_thread(_fca_original,body,row['lei'],date.fromisoformat(period),
                                     bind_text=getattr(session,'technical_library',None) is not None)
    session.report_bytes=body
    return 'ok', [dict(row,**original)]


async def fca_nsm_half_year_reports(session, identifier, period, cutoff):
    """Read the exact period from a publisher RNS half-year disclosure."""
    end = date.fromisoformat(period)
    if end > cutoff or not re.fullmatch(r"[\w .&'’(),\-]{2,150}", identifier):
        raise ValueError('Provide an exact FCA issuer name or LEI and ISO report end.')
    given_lei = identifier.upper() if re.fullmatch(r'[A-Z0-9]{20}',identifier,re.I) else None
    params = {'index':'nsm-search'}
    window = {'name':'publication_date','value':{'from':period+'T00:00:00Z',
                                                   'to':cutoff.isoformat()+'T23:59:59Z'}}
    matches = {}
    for headline in ('Interim Results', 'Half-year', 'Half Year'):
        query = {'from':0,'size':50,'sort':'publication_date','sortorder':'desc',
                 'criteriaObj':{'criteria':[{'name':'lei' if given_lei else 'company','value':given_lei or identifier},
                                            {'name':'headline','value':headline}],
                                'dateCriteria':[window]}}
        total, rows = _fca_rows(await session.json(FCA_NSM_SEARCH, params=params, post=query))
        if total > len(rows):
            return 'regulator_directory_limit', []
        for row in rows:
            name, lei = row.get('company',''), row.get('lei','')
            disclosure, version = str(row.get('disclosure_id','')), str(row.get('hist_seq',''))
            if (row.get('type') != 'Half-year Financial Report' or row.get('IsTestSubmission') is True
                    or not re.fullmatch(r'\d+',disclosure) or not version.isdecimal()
                    or not re.fullmatch(r'[A-Z0-9]{20}',lei)
                    or (lei != given_lei if given_lei else _issuer_name(name) != _issuer_name(identifier))):
                continue
            link = row.get('download_link')
            if link != f'NSM/RNS/{disclosure}.html':
                continue
            published = datetime.fromisoformat(row['publication_date'].replace('Z','+00:00')).date()
            if end <= published <= cutoff:
                matches[disclosure, version] = row
    if len(matches) > 8:
        return 'filing_identity_ambiguous', []
    records = []
    period_marker = re.compile(
        r'\b(?:26\s+weeks?|(?:six|6)[ -]months?|half[ -]year)(?:\s+period)?\s+ended\s+'
        r'(\d{1,2}\s+[A-Za-z]+\s+20\d{2})\b', re.I)
    for (disclosure, version), row in matches.items():
        source_url = FCA_NSM_FILES + row['download_link']
        payload = await session.fetch(source_url,max_bytes=16_000_000)
        tree = html.fromstring(payload, parser=html.HTMLParser(encoding='utf-8', no_network=True))
        visible = ' '.join(' '.join(tree.xpath('//body//text()[not(ancestor::style or ancestor::script)]')).split())
        evidence = period_marker.search(visible[:80000])
        if not evidence or _issuer_name(row['company']) not in _issuer_name(visible[:20000]):
            continue
        try:
            body_end = datetime.strptime(evidence[1], '%d %B %Y').date()
        except ValueError:
            continue
        if body_end != end:
            continue
        records.append({'record_role':'official_half_year_report_original','source_url':source_url,
                        'disclosure_id':disclosure,'version_sequence':int(version),
                        'revision_history_complete':False, 'issuer_name':row['company'],'lei':row['lei'],
                        'report_period_end':period,'period_evidence':evidence[0],
                        'published_at':row['publication_date'],'title':row['headline'],
                        'original_sha256':sha256(payload).hexdigest(),'original_bytes':len(payload),
                        'original_excerpt':visible[:6000],'original_read_method':'fca_nsm_rns_original_html'})
    if len(records) > 1:
        return 'filing_identity_ambiguous', records
    return ('ok' if records else 'report_period_unconfirmed' if matches else 'no_matching_returned_record'), records
