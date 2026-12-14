"""Bounded reads of documented public research APIs and official editions."""
import asyncio
import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import quote, urljoin, urlsplit

import httpx
import requests
from langchain_core.tools import tool
from lxml import html
from lxml.etree import XMLSyntaxError

from connectors.sec_edgar_connector import SecEdgarConnector, SecEdgarConnectorError
from sec_agent.research_foundation.external_sources import ExternalSourceError
from sec_agent.research_foundation import public_series
from sec_agent.research_foundation.public_report_downloads import REGULATOR_SOURCES, RegulatorFiles, TransferStop
from sec_agent.research_foundation.edinet_public_directory import edinet_public_annual_reports, edinet_public_half_year_reports
from sec_agent.research_foundation.financialfilings_canada import (
    MISSING_ARCHIVE, SNAPSHOT, SOURCES as CANADIAN_DISCLOSURE_SOURCES, read_canadian_disclosure,
)
from sec_agent.research_foundation.regulatory_annual_reports import fca_nsm_annual_reports, fca_nsm_half_year_reports
from sec_agent.research_foundation.public_network import http_options, proxy_url
from sec_agent.research_foundation.sedar_verified_originals import sedar_annual_reports
from sec_agent.research_foundation.published_financial_records import (
    afm_annual_reports, asx_annual_reports, asx_periodic_attachments, nse_annual_reports,
    twse_financial_snapshot, vanguard_fund_duration,
)
from sec_agent.research_foundation.sec_financial_records import (
    SEC_FINANCIAL_SOURCES, SecRecordError, read_sec_records,
)
from sec_agent.research_foundation.sec_canadian_annual_reports import (
    SNAPSHOT as SEC_ANNUAL_SNAPSHOT, read_sec_annual_report,
)
from sec_agent.research_foundation.twse_annual_reports import MopsResponseError, read_mops_annual_reports

from .conversation_agent import GrantedTool

CROSSREF = 'https://api.crossref.org/works'
WORLD_BANK = 'https://api.worldbank.org/v2'
USASPENDING = 'https://api.usaspending.gov/api/v2'
TRIALS = 'https://clinicaltrials.gov/api/v2/studies'
TREASURY = 'https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query'
COMTRADE = 'https://comtradeapi.un.org/public/v1/preview/C/A/HS'
EIA = 'https://www.eia.gov/electricity/data/eia860m/'
SEC_DATA = 'https://www.sec.gov/data-research/sec-markets-data/'
GITHUB = 'https://api.github.com/repos/'
BLS = 'https://api.bls.gov/publicAPI/v2/timeseries/data/'
HOLDINGS = {'sec_13f': ('form-13f-data-sets', '_form13f.zip'),
            'sec_nport': ('form-n-port-data-sets', '_nport.zip')}
VINTAGE_UNVERIFIED = {'world_bank', 'usaspending', 'treasury_auctions', 'un_comtrade', 'eia_860m', 'bls_series'} | public_series.SOURCES
EIA_SHEETS = ('Operating', 'Planned', 'Retired', 'Canceled or Postponed')
DOI = re.compile(r'10\.[0-9]{4,9}/[A-Za-z0-9_;.()/:\-]+', re.IGNORECASE)


class ProviderSchemaError(ValueError):
    """The response could not be tied to the requested publisher record."""


def select(row, *keys):
    return {key: row[key] for key in keys if key in row}


def object_rows(value):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ProviderSchemaError('Expected a list of provider records')
    return value


def one_of_patterns(value, pattern):
    return bool(re.fullmatch(pattern, value))


def year_month(value):
    if not one_of_patterns(value, r'[0-9]{4}-(?:0[1-9]|1[0-2])'):
        raise ValueError('period must be YYYY-MM')
    return date.fromisoformat(value + '-01')


def crossref_record(row):
    doi = row.get('DOI')
    if not isinstance(doi, str) or not DOI.fullmatch(doi) or any(p in ('.', '..', '') for p in doi.split('/')):
        raise ProviderSchemaError('Crossref response has no valid DOI')
    return {**select(row, 'DOI', 'title', 'type', 'container-title', 'published', 'published-online',
                     'published-print', 'created', 'relation', 'update-to'),
            'source_url': 'https://doi.org/' + quote(doi, safe='/')}


def published_by(row, cutoff):
    # Retain provider date precision without inferring an exact publication day.
    for name in ('published-online','published-print','published'):
        value = row.get(name)
        if isinstance(value, dict):
            intervals = value.get('date-parts') or []
            if intervals and isinstance(intervals[0], list):
                parts = intervals[0]
                if 1 <= len(parts) <= 3 and all(type(part) is int for part in parts):
                    try:
                        start = date(*(parts + [1] * (3 - len(parts))))
                    except ValueError:
                        continue
                    if len(parts) == 3 and start <= cutoff:
                        return True
                    if len(parts) < 3 and tuple(parts) < (cutoff.year,cutoff.month)[:len(parts)]:
                        return True
    return False


def provider_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ProviderSchemaError('Invalid provider date') from exc


def _github_body(item, body, session):
    """Expose a preview and keep the entire verified text in this run's reader."""
    item.update(body=body[:10000], body_truncated=len(body)>10000)
    _continue_body(item, body, session, 10000)


def _retain_report(session,source,item,pages):
    from sec_agent.research_foundation.research_capture import bound_original
    keys=("title","issuer","issuer_name","issuer_english_name","issuer_code","lei","country",
          "package_id","report_member","disclosure_id","version_sequence","document_number",
          "filing_type","report_period_start","report_period_end","period_end","published_at",
          "filing_date","amended","national_filing_version","index_published","statement_read_offsets",
          "directory_fiscal_year_start","directory_fiscal_year_end","period_for_citation")
    bound_original(item["source_url"],item["original_sha256"],item.get("document_id"),pages,
                   getattr(session,"report_bytes",None),source=source,
                   metadata={k:str(item[k]) if hasattr(item[k],"isoformat") else item[k]
                             for k in keys if item.get(k) is not None})


def _continue_body(item, body, session, limit, *, include_complete=False):
    if (not include_complete and len(body) <= limit) or session is None or session.technical_library is None:
        return
    receipt = session.receipts[-1]
    row = dict(url=item['source_url'], sha256=receipt['sha256'], format='text',
               title=item.get('title') or item.get('name') or item['source_url'],
               captured=receipt.get('captured_at') or datetime.now(timezone.utc).isoformat())
    if item.get('statement_read_offsets'):
        row['statement_offsets']=tuple(item['statement_read_offsets'].values())
    view = session.technical_library.bind(row, [body], 'publisher_live', limit, [])
    if not view.get('items'):
        item['continuation_status'] = view['technical_status']
        return
    doc = view['items'][0]['document_id']
    if len(body) <= limit:
        item.update(document_id=doc, original_sha256=receipt['sha256'],
                    readback=dict(operation='read',document_id=doc,offset=0),
                    next_step='已读公告正文。仅需再次核对时将 readback 传给 read_public_source。不要把公告编号当 document_id。')
        return
    item.update(document_id=doc, original_sha256=receipt['sha256'], body_length=len(body),
                readback=dict(operation='read',document_id=doc,offset=view['next_offset']),
                search_within=dict(operation='search',document_id=doc,offset=0),
                next_step='Preview only. Use read_public_source with search_within and query for each '
                          'identifier or term across the full saved body. Use readback for the next window. '
                          'Do not infer absence from the preview or a single literal miss.')


def _closure(row, cutoff):
    """A last update or a later reference is not a closure event."""
    if str(row.get('state')).lower() != 'closed':
        return {}
    missing = {'closure_status':'date_unverified', 'closure_note':
               'Closed, but no verified closing time. Never use updated_at as the closing date.'}
    for field in ('closed_at','closedAt','closedTime'):
        stamp = row.get(field)
        if stamp:
            if provider_date(stamp[:10]) > cutoff:
                return missing
            return {'closed_at':stamp, 'closure_source':field}
    timeline = row.get('timelineItems') or {}
    info = timeline.get('pageInfo') or {}
    if info.get('hasNextPage') is not False:
        return missing
    for edge in reversed(timeline.get('edges') or ()):
        event = (edge or {}).get('node') or {}
        if event.get('__typename') == 'ReopenedEvent' or not event:
            return missing
        if event.get('__typename') != 'ClosedEvent':
            continue
        stamp = event.get('createdAt')
        if not stamp or provider_date(stamp[:10]) > cutoff:
            return missing
        return {'closed_at':stamp, 'closure_source':'timelineItems.ClosedEvent',
                'closure_reason':event.get('stateReason')}
    return missing


def github_record(row, repo, identifier, cutoff, historical, *, session=None):
    issue = identifier.startswith('#')
    expected = (f'/repos/{repo}/issues/{identifier[1:]}' if issue
                else f'/repos/{repo}/releases/{row.get("id")}')
    api = urlsplit(row['url'])
    public = urlsplit(row['html_url'])
    pull = issue and isinstance(row.get('pull_request'), dict)
    number_path = f'/{repo}/{"pull" if pull else "issues"}/{identifier[1:]}'
    if (api.scheme != 'https' or api.netloc != 'api.github.com' or api.path.lower() != expected.lower()
            or public.scheme != 'https' or public.netloc != 'github.com'
            or not public.path.lower().startswith(f'/{repo.lower()}/')
            or (issue and (public.path.lower() != number_path.lower() or row['number'] != int(identifier[1:])))
            or (not issue and (row.get('draft') is not False or row['tag_name'] != identifier))):
        raise ProviderSchemaError('Unexpected GitHub repository or record')
    published = row['created_at'] if issue else row['published_at']
    if provider_date(published[:10]) > cutoff:
        return 'after_cutoff', []
    item = {'source_url': row['html_url'], 'repository':repo, 'id':row['id'],
            'created_at':row['created_at'], 'record_type':'issue' if issue else 'release'}
    item.update(select(row, 'number', 'tag_name', 'published_at'))
    if pull:
        item.update(record_type='pull_request', scope='Proposed change, not a user report or proof of release.')
        if not historical:
            item['merged_at'] = row['pull_request'].get('merged_at')
    if historical:
        return 'historical_vintage_unverified', [item]
    item.update(select(row, 'title', 'name', 'updated_at', 'state', 'prerelease'))
    if issue:
        item.update(_closure(row, cutoff))
    body = row.get('body')
    if isinstance(body, str):
        _github_body(item, body, session)
    return 'ok', [item]


def github_public_page(raw, repo, identifier, expected_url, cutoff, historical, *, session=None):
    page = html.fromstring(raw)
    urls = page.xpath('//meta[@property="og:url"]/@content')
    if len(urls) != 1 or urljoin(expected_url, urls[0]).lower() != expected_url.lower():
        raise ProviderSchemaError('GitHub public page identity mismatch')
    source = {'source_url':expected_url, 'repository':repo, 'read_method':'official_public_page'}
    if identifier.startswith('#') and expected_url == f'https://github.com/{repo}/pull/{identifier[1:]}':
        data = page.xpath('//script[@data-target="react-app.embeddedData"]/text()')
        if len(data) != 1:
            raise ProviderSchemaError('Missing GitHub pull request metadata')
        row = json.loads(data[0])['payload']['pullRequestsLayoutRoute']['pullRequest']
        if row['number'] != int(identifier[1:]) or not isinstance(row['id'], int):
            raise ProviderSchemaError('GitHub pull request identity mismatch')
        blocks = page.xpath('//*[@id=$key]//div[contains(concat(" ",normalize-space(@class)," ")," comment-body ")]',
                            key=f"pullrequest-{row['id']}")
        if len(blocks) != 1:
            raise ProviderSchemaError('GitHub pull request description unavailable')
        timestamp = row['createdTime']
        source.update(record_type='pull_request', number=row['number'], created_at=timestamp)
        details = {'title': row['title'], 'state': row['state'], 'merged_at': row['mergedTime'],
                   'scope': 'Proposed change, not a user report or proof of release.'}
        body = blocks[0].text_content().strip()
    elif identifier.startswith('#'):
        data = page.xpath('//script[@data-target="react-app.embeddedData"]/text()')
        if len(data) != 1:
            raise ProviderSchemaError('GitHub issue record unavailable in public page')
        row = json.loads(data[0])['payload']['issueViewerRoute']['data']['repository']['issue']
        if row['number'] != int(identifier[1:]) or row['url'].lower() != expected_url.lower():
            raise ProviderSchemaError('GitHub public issue identity mismatch')
        timestamp = row['createdAt']
        source.update(record_type='issue', number=row['number'], created_at=timestamp)
        details = {'title':row['title'], 'state':row['state'], 'updated_at':row['updatedAt']}
        body = row.get('body') or ''
    else:
        dates = page.xpath('//relative-time[not(ancestor::details)]/@datetime')
        blocks = page.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," markdown-body ")]')
        title = page.xpath('//meta[@property="og:title"]/@content')
        if len(dates) != 1 or len(blocks) != 1 or len(title) != 1:
            raise ProviderSchemaError('GitHub release details unavailable in public page')
        timestamp = dates[0]
        source.update(record_type='release', tag_name=identifier, published_at=timestamp)
        details = {'title':title[0]}
        body = blocks[0].text_content().strip()
    if provider_date(timestamp[:10]) > cutoff:
        return 'after_cutoff', []
    if historical:
        return 'historical_vintage_unverified', [source]
    source.update(details)
    if identifier.startswith('#'):
        source.update(_closure(row, cutoff))
    _github_body(source, body, session)
    return 'ok', [source]


def trial_record(payload, nct, cutoff):
    protocol = payload['protocolSection']
    identity = protocol['identificationModule']
    if identity['nctId'] != nct:
        raise ProviderSchemaError('ClinicalTrials.gov study ID does not match')
    status = protocol['statusModule']
    first = provider_date(status['studyFirstPostDateStruct']['date'])
    modified = provider_date(status['lastUpdatePostDateStruct']['date'])
    if modified < first:
        raise ProviderSchemaError('Study update predates initial publication')
    if first > cutoff:
        return 'after_cutoff', []
    item = {'nct_id': nct, 'source_url': f'https://clinicaltrials.gov/study/{nct}',
            'first_posted': first.isoformat(), 'last_update_posted': modified.isoformat()}
    if modified > cutoff:
        return 'historical_vintage_unverified', [item]
    item.update(select(identity, 'briefTitle', 'officialTitle', 'organization'))
    item.update(select(status, 'overallStatus', 'studyType', 'resultsFirstPostDateStruct'))
    item.update(select(protocol.get('designModule', {}), 'studyType', 'phases', 'enrollmentInfo'))
    item['lead_sponsor'] = protocol.get('sponsorCollaboratorsModule', {}).get('leadSponsor')
    item['has_posted_results'] = payload.get('hasResults')
    return 'ok', [item]


def eia_archive_links(data):
    for anchor in html.fromstring(data).xpath('//a[@href]'):
        target = urlsplit(urljoin(EIA, anchor.get('href')))
        if (target.scheme == 'https' and target.netloc == 'www.eia.gov' and not target.query
                and re.fullmatch(r'/electricity/data/eia860m/(?:archive/)?xls/[a-zA-Z0-9_-]+\.xlsx', target.path)):
            yield target.geturl()


def holdings_links(data, dataset, query):
    slug, suffix = HOLDINGS[dataset]
    accepted = []
    seen = set()
    for anchor in html.fromstring(data).xpath('//a[@href]'):
        target = urlsplit(urljoin(SEC_DATA + slug, anchor.get('href')))
        label = ' '.join(anchor.text_content().split())
        archive = PurePosixPath(target.path)
        if (target.scheme != 'https' or target.netloc != 'www.sec.gov' or target.query or
                slug not in archive.parts or not archive.name.endswith(suffix)):
            continue
        if query.casefold() not in f'{label} {archive.name}'.casefold():
            continue
        if target.path not in seen:
            seen.add(target.path)
            accepted.append({'title': label, 'source_url': target.geturl(), 'archive_name': archive.name})
    return accepted


def sec_request_identity(value):
    if value:
        return value
    contact = os.environ.get('FINSIGHT_SEC_CONTACT_EMAIL', '').strip()
    if re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', contact):
        return f'FinSight Research {contact}'
    return None


class OfficialSession:
    def __init__(self, client, *, supplied_transport=False):
        self.technical_library = None
        self.client = client
        self.receipts = []
        self.sec_connector = None
        self.supplied_transport = supplied_transport

    async def fetch(self, url, *, params=None, post=None, headers=None, max_bytes=2_000_000):
        before = len(self.receipts)
        from sec_agent.research_foundation.public_report_downloads import public_report_url, report_proxy
        nsm = url == 'https://api.data.fca.org.uk/search' and params == {'index': 'nsm-search'}
        safe = (nsm and isinstance(post, dict)) or (post is None and (
            url == 'https://filings.xbrl.org/api/filings' or not params))
        if not self.supplied_transport and not headers and safe and public_report_url(url):
            proxy=report_proxy(url)
            if proxy:
                # The directory is itself required for identity verification. A
                # package-only fallback would leave a new grant unable to start.
                for alternate in (False,True):
                    opts={'proxy':proxy,'trust_env':False} if alternate else {}
                    route='operator_fallback' if alternate else 'default_network'
                    async with httpx.AsyncClient(timeout=httpx.Timeout(25,connect=12 if not alternate else 25),
                               follow_redirects=False,headers={'User-Agent':'FinSight Research / public source client'},
                               **opts) as client:
                        try:
                            return await self._fetch_once(url,params,post,None,max_bytes,client=client)
                        except (httpx.TransportError,httpx.HTTPStatusError) as exc:
                            if isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code not in (408,500,502,503,504):
                                raise
                            if alternate:
                                raise
                            self.receipts.append(dict(source_url=url, connection_failure=type(exc).__name__,
                                                      retry='operator_fallback'))
                        finally:
                            for rec in self.receipts[before:]:
                                rec.setdefault('route',route)
        try:
            return await self._fetch_once(url, params, post, headers, max_bytes)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
            if post is not None or len(self.receipts) != before:
                raise
            self.receipts.append(dict(source_url=url, connection_failure=type(exc).__name__,
                                      retry='once_before_response'))
            await asyncio.sleep(0.25)
            return await self._fetch_once(url, params, post, headers, max_bytes)

    async def _fetch_once(self, url, params, post, headers, max_bytes, *, client=None):
        method = 'POST' if post is not None else 'GET'
        async with (client or self.client).stream(method, url, params=params, json=post, headers=headers) as response:
            receipt = dict(source_url=str(response.request.url), http_status=response.status_code,
                           content_type=response.headers.get('content-type'))
            self.receipts.append(receipt)
            if response.status_code == 429:
                delay = response.headers.get('Retry-After','')
                if re.fullmatch('[0-9]{1,8}',delay):
                    receipt['retry_after_seconds'] = int(delay)
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > max_bytes:
                    raise ProviderSchemaError('Response exceeds byte limit')
                raw.extend(chunk)
            receipt.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            return bytes(raw)

    async def json(self, url, **kwargs):
        return json.loads(await self.fetch(url, **kwargs))

    async def cninfo_announcement(self, identifier, viewer):
        url = 'https://www.cninfo.com.cn/new/announcement/bulletin_detail'
        params = {'announceId':identifier,'flag':'true'}
        headers = {'Origin':'https://www.cninfo.com.cn','Referer':viewer}
        if self.supplied_transport:
            return await self.json(url, params=params, headers=headers, post={}, max_bytes=128_000)

        def read():
            receipt = {'source_url':str(httpx.URL(url, params=params)), 'provider':'CNINFO'}
            self.receipts.append(receipt)
            with requests.post(url, params=params, headers=headers, timeout=(6, 9),
                               allow_redirects=False, stream=True) as response:
                receipt['http_status'] = response.status_code
                response.raise_for_status()
                if response.status_code != 200 or 'application/json' not in response.headers.get('Content-Type', ''):
                    raise ProviderSchemaError('CNINFO did not return the official JSON record')
                body = bytearray()
                for chunk in response.iter_content(16384):
                    if len(body) + len(chunk) > 128_000:
                        raise ProviderSchemaError('CNINFO metadata exceeds byte limit')
                    body.extend(chunk)
            receipt.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
            return json.loads(body)

        return await asyncio.to_thread(read)

    async def sec_fetch(self, url, *, identity, use_test_transport=False, max_bytes=2_000_000,
                        use_public_proxy=False):
        if use_test_transport:
            return await self.fetch(url, headers={'User-Agent': identity}, max_bytes=max_bytes)
        record = {'source_url': url, 'provider': 'SEC EDGAR'}
        self.receipts.append(record)
        if self.sec_connector is None:
            self.sec_connector = SecEdgarConnector(user_agent=identity)
            if use_public_proxy and (proxy := proxy_url()):
                self.sec_connector.session.trust_env = False
                self.sec_connector.session.proxies.update(https=proxy)
        try:
            raw = await asyncio.to_thread(self.sec_connector.read_public_resource, url, timeout=15, max_bytes=max_bytes)
        except SecEdgarConnectorError as exc:
            record['failure_code'] = exc.reason_code
            raise
        record.update(http_status=200, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        return raw


async def _trade_batch(session, url, params, expected, frequency, paging, *, cache=None):
    """Only validated public trade batches are reusable between tasks."""
    async def capture():
        for attempt in range(2):
            try:
                payload = await session.json(url,params=params)
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 429:
                    raise
                seconds = session.receipts[-1].get('retry_after_seconds') or 60
                if attempt or seconds>5:
                    return dict(status='provider_rate_limited',retry_after_seconds=seconds)
                # Single read-only retry under the same provider lock.
                session.receipts[-1]['retry']='once_after_provider_wait'
                await asyncio.sleep(seconds+0.25)
        rows = object_rows(payload['data'])
        if (payload.get('error') or len(rows)>=500 or str(payload.get('count'))!=str(len(rows))
                or any(r.get('freqCode')!=frequency for r in rows)):
            raise ProviderSchemaError('Comtrade preview incomplete or frequency mismatch')
        if any(any(str(row.get(k))!=str(value) for k,value in expected.items()) for row in rows):
            raise ProviderSchemaError('Unexpected Comtrade observation identity')
        return dict(status='ok' if rows else 'no_matching_returned_record', rows=rows, receipts=session.receipts)

    if cache is None and not session.supplied_transport:
        import tempfile
        from pathlib import Path
        from sec_agent.research_foundation.public_provider_cache import PublicProviderCache
        root=Path(os.environ.get('FIN_PUBLIC_DATA_CACHE_ROOT') or Path(tempfile.gettempdir())/'finsight-public-data')
        cache=PublicProviderCache(root,provider='comtrade_public_preview',daily_limit=None,
                                  spacing=1.25,ttl=180,space_after_response=True)
    result = await cache.get(dict(url=url,params=params),capture) if cache else await capture()
    if 'cache_hit' in result:
        paging.update(cache_hit=result['cache_hit'],captured_at=result['captured_at'])
    if result.get('cache_hit'):
        session.receipts=result['receipts']
        paging['request_dispatched']=False
    if result['status'] in ('provider_cooldown','provider_rate_limited'):
        paging.update(failure_reason='rate_limited',retry_after_seconds=result['retry_after_seconds'],
                      request_dispatched=result.get('request_dispatched',True),
                      next_step='Keep earlier rows. Resume only this request after the indicated wait.')
    return result['status'],result.get('rows',[])


async def _paper_page(session, query, cutoff, offset, limit, paging, pages):
    """Slice a fixed relevance-ranked batch. Consume an upstream cursor only at its end."""
    key = (query, cutoff)
    if not offset:
        pages.pop(key, None)
    batch = pages.get(key)
    if offset and (not batch or not batch['start'] <= offset <= batch['end']):
        paging.update(next_step='Restart from offset 0 in this run and recheck the DOI list.')
        return 'search_window_unavailable', []
    if batch and offset < batch['end']:
        session.receipts = [dict(r) for r in batch['receipts']]
        paging.update(reused_snapshot=True)
    else:
        cursor = batch['cursor'] if batch else '*'
        if not cursor:
            return 'offset_out_of_range', []
        if offset >= 10000:
            raise ValueError('Narrow the bibliography search beyond 10000 candidates')
        count = min(50, 10000-offset)
        params = {'query.bibliographic':query, 'filter':f'until-pub-date:{cutoff}',
                  'sort':'score', 'order':'desc', 'rows':count, 'cursor':cursor,
                  'select':'DOI,title,type,container-title,published,published-online,published-print,created,relation,update-to'}
        try:
            message = (await session.json(CROSSREF, params=params))['message']
        finally:
            for receipt in session.receipts:
                receipt['source_url'] = receipt['source_url'].split('&cursor=')[0]
        rows = object_rows(message['items'])
        total = message.get('total-results')
        if type(total) is not int or total < 0 or len(rows)>count or total < offset+len(rows):
            raise ProviderSchemaError('Crossref result metadata mismatch')
        seen = batch['seen'] if batch else set()
        entries = [crossref_record(row) for row in rows]
        names = {r['DOI'].casefold() for r in entries}
        if (batch and names & seen and len(names)==len(entries)
                and batch['total']==total and offset+count<=1000):
            # A tied score can straddle two provider pages. Accept a larger
            # capture only when it contains every consumed DOI exactly once.
            expanded = (await session.json(CROSSREF,params={
                **params,'cursor':'*','rows':offset+count}))['message']
            check = object_rows(expanded['items'])
            combined = [crossref_record(r) for r in check]
            all_ids = [r['DOI'].casefold() for r in combined]
            if (expanded.get('total-results')==total and len(check)==min(total,offset+count)
                    and len(set(all_ids))==len(check) and seen.issubset(all_ids)):
                message = expanded
                entries = [r for r in combined if r['DOI'].casefold() not in seen]
                rows = entries
                names = {r['DOI'].casefold() for r in entries}
                paging.update(rechecked_prefix=offset, rechecked_scope=len(check))
                if set(all_ids[:offset])!=seen:
                    paging.update(ranking_changed=True,
                                  ordering_note='Previous DOIs verified within the expanded set. Keep them once. Do not infer a single ranking across captures.')
        if len(names)!=len(entries) or names & seen or (batch and batch['total']!=total):
            paging.update(overlapping_dois=len(names & seen), provider_total=total)
            paging.update(next_step='Restart from offset 0. The provider returned a changed or duplicate batch.')
            return 'search_results_changed', []
        if not rows and total>offset:
            return 'provider_page_incomplete', []
        next_cursor = message.get('next-cursor')
        if next_cursor is not None and not isinstance(next_cursor,str):
            raise ProviderSchemaError('Invalid bibliography cursor')
        batch = dict(start=offset,end=offset+len(rows),total=total,cursor=next_cursor,
                     rows=entries,seen=seen|names,receipts=[dict(r) for r in session.receipts],
                     order={k:paging[k] for k in ('ranking_changed','ordering_note','rechecked_prefix','rechecked_scope') if k in paging},
                     captured=datetime.now(timezone.utc).isoformat())
        if key not in pages and len(pages)>=8:
            pages.pop(next(iter(pages)))
        pages[key] = batch
    paging.update(batch['order'])
    start = offset - batch['start']
    raw = batch['rows'][start:start+limit]
    kept = [dict(row) for row in raw if published_by(row,cutoff)]
    end = offset+len(raw)
    more = end < batch['total']
    pageable = end < batch['end'] or (batch['cursor'] and end<10000)
    paging.update(provider_total=batch['total'], offset=offset, filtered_out=len(raw)-len(kept),
                  captured_at=batch['captured'], next_offset=end if more and pageable else None)
    if more and not pageable:
        paging.update(upstream_truncated=True,next_step='Narrow the title search or supply an exact DOI.')
    return ('page_filtered' if raw and not kept else 'ok'), kept


async def _issue_page_comments(session, repo, number, paging):
    """Only visible replies on an identity-checked public issue. Never emulate a missing cursor."""
    url = f'https://github.com/{repo}/issues/{number}'
    doc = html.fromstring(await session.fetch(url))
    data = doc.xpath('//script[@data-target="react-app.embeddedData"]/text()')
    if len(data)!=1 or doc.xpath('//meta[@property="og:url"]/@content') != [url]:
        raise ProviderSchemaError('Unverified public issue page')
    issue=json.loads(data[0])['payload']['issueViewerRoute']['data']['repository']['issue']
    if issue['url']!=url or issue['number']!=int(number):
        raise ProviderSchemaError('Unexpected issue identity')
    timeline=issue['timelineItems']
    info=timeline.get('pageInfo') or {}
    if info.get('hasPreviousPage') is not False or info.get('hasNextPage') is not False:
        paging.update(next_step='Incomplete public timeline. Resume from the API after reset.')
        return None
    records=[]
    for edge in timeline['edges']:
        node=edge['node']
        if node.get('__typename')!='IssueComment':
            continue
        if node.get('isHidden') is not False or node.get('isMinimized') is not False:
            paging['omitted_replies']=True
            continue
        records.append(dict(id=node['databaseId'],issue_url=f'{GITHUB}{repo}/issues/{number}',
                            html_url=node['url'],created_at=node['createdAt'],updated_at=node.get('lastEditedAt'),
                            body=node['body'],user=node.get('author'),author_association=node.get('authorAssociation')))
    if len(records)>20:
        paging.update(next_step='Resume with the API after reset to preserve page boundaries.')
        return None
    return records


async def _github_comments(session, repo, number, page, paging):
    """Read one numbered discussion page. Never combine it with review or release events."""
    page = 1 if page is None else page
    if type(page) is not int or not 1 <= page <= 1000:
        raise ValueError('Use a positive GitHub discussion page up to 1000')
    issue = f'{GITHUB}{repo}/issues/{number}'
    try:
        data = object_rows(await session.json(issue+'/comments', params={'page':page,'per_page':20},
                                              headers={'Accept':'application/vnd.github+json'}))
    except httpx.HTTPStatusError as exc:
        headers = exc.response.headers
        if exc.response.status_code not in (403,429) or headers.get('x-ratelimit-remaining')!='0':
            raise
        session.receipts[-1].update(rate_limited=True,rate_limit_reset=headers.get('x-ratelimit-reset'))
        paging.update(rate_limited=True,thread_page=page)
        if page!=1:
            return 'provider_rate_limited',[]
        paging.update(read_method='official_public_page',update_field='lastEditedAt')
        data=await _issue_page_comments(session,repo,number,paging)
        if data is None:
            return 'discussion_page_incomplete',[]
    if len(data)>20:
        raise ProviderSchemaError('Unexpected GitHub discussion size')
    rows, last = [], 0
    for row in data:
        key = row['id']
        url = row['html_url']
        if (type(key) is not int or key<=last or not isinstance(url,str)
                or not isinstance(row['issue_url'],str) or row['issue_url'].casefold()!=issue.casefold()
                or not isinstance(row.get('user') or {},dict)
                or url.casefold() not in {f'https://github.com/{repo}/{kind}/{number}#issuecomment-{key}'.casefold()
                                         for kind in ('issues','pull')}
                or not isinstance(row['body'],str)):
            raise ProviderSchemaError('Mismatched GitHub discussion identity')
        try:
            created = datetime.fromisoformat(row['created_at'].replace('Z','+00:00'))
            updated = (created if row['updated_at'] is None and paging.get('read_method')=='official_public_page'
                       else datetime.fromisoformat(row['updated_at'].replace('Z','+00:00')))
            if not created.tzinfo or not updated.tzinfo or updated<created:
                raise ValueError
        except (ValueError, AttributeError) as exc:
            raise ProviderSchemaError('Invalid comment date') from exc
        last = key
        item = dict(repository=repo,number=int(number),comment_id=key,source_url=url,
                    record_type='discussion_comment',created_at=row['created_at'],updated_at=row['updated_at'],
                    author=(row.get('user') or {}).get('login'),association=row.get('author_association'),
                    body=row['body'][:1200],body_truncated=len(row['body'])>1200)
        rows.append(item)
    for item,row in zip(rows,data):
        _continue_body(item,row['body'],session,1200)
    paging.update(thread_page=page,next_thread_page=page+1 if len(data)==20 and page<1000 and not paging.get('read_method') else None,
                  thread_limit_reached=page==1000 and len(data)==20,
                  scope='Visible discussion comments on this page only. Deduplicate by comment_id. Review comments and state changes are separate.')
    return ('ok' if rows else 'empty_discussion_page'),rows


async def execute(session, source, identifier, query, period, country, partner, flow, limit, cutoff, historical,
                  sec_identity, *, offset, paging, paper_pages, page=None):
    if source in public_series.SOURCES:
        if country or partner != '0' or flow != 'M':
            raise ValueError('Do not use trade filters with this source')
        status, rows = await public_series.public_series(session, source, identifier, query, period, paging, cutoff, page=page)
        if source in public_series.PROCUREMENT and status == 'ok':
            for item in rows:
                body = item.pop('original_body')
                item['original_excerpt'] = body[:6000]
                paging['excerpt_only'] = len(body) > 6000
                _continue_body(item, body, session, 6000, include_complete=True)
        return status, rows
    if source == 'asx_periodic_attachments':
        return await asx_periodic_attachments(session, identifier, period, cutoff, form=query)
    if source == 'twse_financial_snapshot':
        statement, separator, sector = query.partition(':')
        return await twse_financial_snapshot(session, identifier, period, cutoff, statement=statement,
                                              sector=sector if separator else 'general')
    if source == 'esef_reports':
        from sec_agent.research_foundation.regulatory_annual_reports import esef_reports
        if partner!='0' or flow!='M':
            raise ValueError('ESEF does not use trade filters')
        status, rows = await esef_reports(session,identifier,period,country,query,cutoff,historical,paging)
        if status=='ok':
            item=rows[0]
            item['title']=f"{item['issuer']} ESEF {period}"
            text=item.pop('_text_for_reader',None)
            if text:
                _continue_body(item,text,session,6000,include_complete=True)
                await asyncio.to_thread(_retain_report,session,source,item,[text])
                paging['next_step']=('Use read_public_source operation=read with document_id, offset from '
                                     'statement_read_offsets and max_characters=4200. These are candidate windows '
                                     'near tagged numbers, not evidence until headers, units and periods are checked. '
                                     'Cite the package URL, issuer and period.')
        return status,rows
    if source == 'fca_nsm_half_year_reports':
        return await fca_nsm_half_year_reports(session, identifier, period, cutoff)
    if source in REGULATOR_SOURCES:
        resolve={'fca_nsm_annual_reports':fca_nsm_annual_reports,
                 'edinet_public_annual_reports':edinet_public_annual_reports,
                 'edinet_public_half_year_reports':edinet_public_half_year_reports}[source]
        status,rows=await resolve(session,identifier,period,cutoff,version=query)
        for item in rows:
            pages=item.pop('_pages_for_reader',None)
            text=item.pop('_text_for_reader',None)
            if status!='ok':
                continue
            if text:
                _continue_body(item,text,session,6000,include_complete=True)
                await asyncio.to_thread(_retain_report,session,source,item,[text])
                paging['next_step']='Use statement_read_offsets with read_public_source operation=read. Verify the table headings and units.'
            if pages:
                receipt=next(r for r in reversed(session.receipts) if r.get('sha256')==item['original_sha256'])
                row=dict(url=item['source_url'],sha256=item['original_sha256'],format='pdf',
                         title=item['title'],captured=receipt.get('captured_at') or datetime.now(timezone.utc).isoformat())
                view=session.technical_library.bind(row,pages,'publisher_live',1600,[])
                if view.get('items'):
                    doc=view['items'][0]['document_id']
                    # Short, non-citable page starters for orientation in long foreign-language PDFs.
                    openings=[(n,' '.join(page.split())[:58]) for n,page in enumerate(pages,1) if page.strip()]
                    navigation=dict(openings[:8])
                    for n,header in openings[8:]:
                        if len(navigation)>=12:
                            break
                        if re.search(r'[%％]',pages[n-1]) and re.search(r'[0-9０-９]',header):
                            navigation[n]=header
                    item.update(document_id=doc,body_length=view['window_length'],
                                pdf_page_hints=navigation,
                                readback=dict(operation='read',document_id=doc,pdf_page=1),
                                next_step='Page hints are navigation only. For explanations or comparisons read the relevant narrative page using read_public_source with document_id and pdf_page. A table alone cannot prove absent disclosure.')
                else:
                    item['continuation_status']=view['technical_status']
                await asyncio.to_thread(_retain_report,session,source,item,pages)
        return status,rows
    if source == 'afm_annual_reports':
        return await afm_annual_reports(session, identifier, period, cutoff, esef_only=query.lower()=='esef')
    if source == 'afm_interim_reports':
        return await afm_annual_reports(session, identifier, period, cutoff, interim=True)
    issuer_records = {'nse_annual_reports': nse_annual_reports, 'asx_annual_reports':asx_annual_reports,
                      'vanguard_fund_duration': vanguard_fund_duration}
    if source in issuer_records:
        status, items = await issuer_records[source](session, identifier, period, cutoff)
        return status, items

    if source == 'twse_annual_reports':
        return await read_mops_annual_reports(session, identifier, query, period, cutoff, limit,
                                              offset=offset, paging=paging)

    if source == 'cninfo_announcements':
        from sec_agent.research_foundation.company_disclosures import (
            cninfo_announcement_id, cninfo_announcement_metadata,
        )
        if identifier==query and re.fullmatch(r'\d{6}',identifier):
            raise ValueError('Need announcement_id. For a stock code use query_public_data if available, operation=data, interface=stock_zh_a_disclosure_report_cninfo.')
        if not re.fullmatch(r'\d{6,20}', identifier) or (query and not re.fullmatch(r'\d{6}', query)):
            raise ValueError('Provide a CNINFO announcement ID, optionally the issuer code in query')
        expected_date = date.fromisoformat(period) if period else None
        viewer = f'https://www.cninfo.com.cn/new/disclosure/detail?announcementId={identifier}'
        data = await session.cninfo_announcement(identifier, viewer)
        record = data['announcement']
        url = 'https://static.cninfo.com.cn/' + record['adjunctUrl']
        if cninfo_announcement_id(url) != identifier or (query and record['secCode'] != query):
            raise ProviderSchemaError('CNINFO announcement issuer or original mismatch')
        filed, title = cninfo_announcement_metadata(data, url)
        if filed > cutoff or (expected_date and expected_date != filed):
            return 'no_matching_returned_record', []
        return 'ok', [{'announcement_id':identifier,'issuer_code':record['secCode'],
                       'issuer_name':record.get('secName'),'title':title,
                       'filing_date':filed.isoformat(),'document_type':record.get('announcementType'),
                       'publisher_locator':viewer,'source_url':url}]

    if source == 'crossref':
        if identifier:
            if not DOI.fullmatch(identifier) or any(p in ('.', '..', '') for p in identifier.split('/')):
                raise ValueError('Provide a DOI, e.g. 10.1016/j.joule.2023.09.004')
            payload = await session.json(CROSSREF + '/' + quote(identifier, safe='/'))
            row = crossref_record(payload['message'])
            if row['DOI'].casefold() != identifier.casefold():
                raise ProviderSchemaError('Crossref DOI does not match the request')
            if not published_by(row, cutoff):
                return 'publication_cutoff_unverified', []
            return 'ok', [row]
        if not query:
            raise ValueError('Provide a DOI or article title')
        return await _paper_page(session,query,cutoff,offset,limit,paging,paper_pages)

    if source == 'clinical_trials':
        if not one_of_patterns(identifier.upper(), r'NCT[0-9]{8}'):
            raise ValueError('Provide an NCT registry identifier')
        nct = identifier.upper()
        return trial_record(await session.json(f'{TRIALS}/{nct}'), nct, cutoff)

    if source in ('github_public','github_comments'):
        if (not one_of_patterns(query, r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}')
                or query.split('/')[1] in ('.','..')
                or not one_of_patterns(identifier, r'(?:#[1-9][0-9]{0,9}|[A-Za-z0-9][A-Za-z0-9_.-]{0,100})')):
            raise ValueError('Provide owner/repository and an exact release tag or #issue-number')
        if source=='github_comments':
            if not identifier.startswith('#') or period or country or partner!='0' or flow!='M':
                raise ValueError('Use a repository and #issue-number without date or trade filters')
            if historical:
                return 'historical_vintage_unverified', []
            return await _github_comments(session,query,identifier[1:],page,paging)
        path = f'issues/{identifier[1:]}' if identifier.startswith('#') else f'releases/tags/{identifier}'
        try:
            row = await session.json(f'{GITHUB}{query}/{path}', headers={'Accept':'application/vnd.github+json'})
        except httpx.HTTPStatusError as exc:
            headers = exc.response.headers
            if exc.response.status_code not in (403,429) or headers.get('x-ratelimit-remaining') != '0':
                raise
            session.receipts[-1].update(rate_limited=True, rate_limit_reset=headers.get('x-ratelimit-reset'))
            public_path = path.replace('releases/tags/', 'releases/tag/')
            url = f'https://github.com/{query}/{public_path}'
            try:
                page = await session.fetch(url)
            except httpx.HTTPStatusError as redirect:
                # GitHub shares an issue number space. Only the same repository
                # and number's canonical public PR can replace this issue URL.
                target = f'https://github.com/{query}/pull/{identifier[1:]}'
                if (not identifier.startswith('#') or redirect.response.status_code not in (301,302,307,308)
                        or urljoin(url, redirect.response.headers.get('location','')) != target):
                    raise
                url = target
                page = await session.fetch(url)
            result = github_public_page(page,query,identifier,url,cutoff,historical,session=session)
        else:
            result = github_record(row, query, identifier, cutoff, historical,session=session)
        if result[0]=='ok' and identifier.startswith('#') and not historical:
            paging.update(comments_request=dict(source='github_comments',query=query,identifier=identifier,page=1))
        return result

    if source == 'bls_series':
        if not one_of_patterns(identifier, r'[A-Z0-9]{3,32}') or not one_of_patterns(period, r'[0-9]{4}(?::[0-9]{4})?'):
            raise ValueError('Provide an exact BLS series ID and YYYY or YYYY:YYYY')
        years = list(map(int, period.split(':')))
        if not 1913 <= years[0] <= years[-1] <= cutoff.year or years[-1] - years[0] >= 10:
            raise ValueError('Specify at most ten observation years within the cutoff')
        url = BLS + identifier
        payload = await session.json(url, params={'startyear':years[0], 'endyear':years[-1]})
        if payload.get('status') != 'REQUEST_SUCCEEDED':
            return 'provider_query_not_completed', []
        series = object_rows(payload['Results']['series'])
        if len(series) != 1 or series[0]['seriesID'] != identifier:
            raise ProviderSchemaError('Unexpected BLS series identity')
        rows = object_rows(series[0]['data'])
        if len({(r['year'], r['period']) for r in rows}) != len(rows):
            raise ProviderSchemaError('Duplicate BLS observation period')
        paging['years_without_rows'] = sorted(set(range(years[0], years[-1]+1)) -
                                              {int(r['year']) for r in rows if str(r['year']).isdigit()})
        if any(not one_of_patterns(str(row.get('year','')), r'[0-9]{4}')
               or not years[0] <= int(row['year']) <= years[-1] for row in rows):
            raise ProviderSchemaError('Unexpected BLS observation year')
        return 'ok', [{'series_id':identifier, **select(row,'year','period','periodName','value','footnotes'),
                       'source_url':f'https://data.bls.gov/timeseries/{identifier}'} for row in rows]

    if source == 'world_bank':
        iso = country.upper()
        code = identifier.upper()
        if not one_of_patterns(iso, r'[A-Z]{3}') or not one_of_patterns(code, r'[A-Z0-9._-]{2,40}') or not one_of_patterns(period, r'[0-9]{4}(?::[0-9]{4})?'):
            raise ValueError('Provide ISO alpha-3 country, World Bank indicator, and YYYY or YYYY:YYYY')
        years = list(map(int, period.split(':')))
        if years[0] > years[-1] or years[-1] > cutoff.year:
            raise ValueError('Invalid year range for research cutoff')
        payload = await session.json(f'{WORLD_BANK}/country/{iso}/indicator/{code}',
                                  params={'date': period, 'format': 'json', 'per_page': 1000})
        if not isinstance(payload, list) or len(payload) != 2 or not isinstance(payload[0], dict) or 'total' not in payload[0]:
            raise ProviderSchemaError('Expected the World Bank series response')
        result = []
        for row in object_rows(payload[1] if payload[1] is not None else []):
            if (row.get('countryiso3code') != iso or row.get('indicator', {}).get('id') != code
                    or not one_of_patterns(str(row.get('date', '')), r'[0-9]{4}')
                    or not years[0] <= int(row['date']) <= years[-1]):
                raise ProviderSchemaError('Unexpected World Bank country, series or year')
            result.append({**select(row, 'indicator', 'country', 'countryiso3code', 'date', 'value', 'decimal', 'unit', 'obs_status'),
                           'provider_last_updated': payload[0].get('lastupdated')})
        if str(payload[0]['total']) != str(len(result)):
            raise ProviderSchemaError('Incomplete World Bank series response')
        return 'ok', result

    if source == 'usaspending':
        if identifier:
            if not one_of_patterns(identifier, r'CONT_[A-Z0-9_-]{7,180}'):
                raise ValueError('Provide the generated USAspending contract identifier')
            row = await session.json(f'{USASPENDING}/awards/{identifier}/')
            if row.get('generated_unique_award_id') != identifier:
                raise ProviderSchemaError('Unexpected USAspending award ID')
            item = select(row,'generated_unique_award_id','piid','type','description','period_of_performance',
                          'date_signed','total_obligation','total_outlay')
            item.update(currency='USD', amount_scope='Current cumulative award totals, not period transactions '
                        'or recipient revenue. Missing or null amounts do not mean zero.')
            item['recipient'] = select(row.get('recipient') or {},'recipient_name','recipient_uei')
            for role in ('awarding_agency','funding_agency'):
                agency = row.get(role) or {}
                item[role] = {k:select(agency[k],'name','abbreviation') for k in ('toptier_agency','subtier_agency')
                              if isinstance(agency.get(k),dict)}
            item['source_url'] = f'https://www.usaspending.gov/award/{identifier}'
            return 'ok', [item]
        if not query or not one_of_patterns(period, r'[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}'):
            raise ValueError('Provide the contract recipient and YYYY-MM-DD/YYYY-MM-DD')
        start, end = map(date.fromisoformat, period.split('/'))
        if not start <= end <= cutoff:
            raise ValueError('Invalid award transaction date range for research cutoff')
        if offset % limit:
            raise ValueError('Keep the same limit and follow next_offset for contract searches')
        page_number = offset // limit + 1
        payload = await session.json(f'{USASPENDING}/search/spending_by_award/', post={
            'filters': {'time_period': [{'start_date': str(start), 'end_date': str(end)}],
                        'award_type_codes': ['A','B','C','D'], 'recipient_search_text': [query]},
            'fields': ['Award ID', 'Recipient Name', 'Awarding Agency', 'Awarding Sub Agency'],
            'limit': limit, 'page': page_number, 'sort': 'Award ID', 'order': 'asc'})
        items = []
        for row in object_rows(payload['results']):
            award_id = row.get('generated_internal_id', '')
            if not one_of_patterns(award_id, r'CONT_[A-Z0-9_-]{7,180}'):
                raise ProviderSchemaError('USAspending award identity is missing or malformed')
            items.append({**row, 'source_url': f'https://www.usaspending.gov/award/{award_id}'})
        meta = payload.get('page_metadata') or {}
        if (meta.get('page') != page_number or type(meta.get('hasNext')) is not bool
                or len(items) > limit or (meta['hasNext'] and len(items) != limit)
                or len({r['generated_internal_id'] for r in items}) != len(items)):
            raise ProviderSchemaError('Invalid contract page identity or continuation')
        paging.update(offset=offset, limit=limit, next_offset=offset+limit if meta['hasNext'] else None,
                      total_matches=None, page_number=page_number)
        return 'ok', items

    if source == 'treasury_auctions':
        cusip = identifier.upper()
        if not one_of_patterns(cusip, r'[A-Z0-9]{9}'):
            raise ValueError('Provide one nine-character Treasury CUSIP')
        if period:
            if re.fullmatch(r'[0-9]{4}', period):
                first = date(int(period), 1, 1)
            elif re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', period):
                first = date.fromisoformat(period)
            else:
                raise ValueError('Use an auction year YYYY or auction date YYYY-MM-DD')
            if first > cutoff:
                raise ValueError('Auction period is after the research cutoff')
        fields = ('cusip', 'security_type', 'security_term', 'auction_date', 'issue_date',
                  'maturity_date', 'high_yield', 'high_discnt_rate', 'high_investment_rate',
                  'bid_to_cover_ratio', 'total_accepted')
        # One CUSIP can have several reopenings. Page the complete issue locally.
        payload = await session.json(TREASURY, params={'fields': ','.join(fields),
            'filter': f'cusip:eq:{cusip},auction_date:lte:{cutoff}', 'sort': '-auction_date', 'page[size]': 100})
        records = object_rows(payload['data'])
        meta = payload.get('meta') or {}
        if (str(meta.get('total-count', len(records))) != str(len(records))
                or len(records) >= 100 and 'total-count' not in meta):
            raise ProviderSchemaError('Incomplete Treasury auction history')
        if any(row.get('cusip') != cusip or provider_date(row['auction_date']) > cutoff for row in records):
            raise ProviderSchemaError('Unexpected Treasury CUSIP or auction date')
        if len({row['auction_date'] for row in records}) != len(records):
            raise ProviderSchemaError('Ambiguous Treasury auction date')
        return 'ok', [row for row in records if row['auction_date'].startswith(period)]

    if source == 'un_comtrade':
        monthly = one_of_patterns(period, r'[0-9]{4}-?(?:0[1-9]|1[0-2])')
        period = period.replace('-', '') if monthly else period
        if not (one_of_patterns(identifier, r'(?:TOTAL|[0-9]{2}|[0-9]{4}|[0-9]{6})')
                and one_of_patterns(country, r'[0-9]{1,3}') and one_of_patterns(partner, r'[0-9]{1,3}')
                and (monthly or one_of_patterns(period, r'[0-9]{4}'))
                and period <= cutoff.strftime('%Y%m' if monthly else '%Y')):
            raise ValueError('Provide HS code, YYYY or YYYY-MM, and numeric reporter and partner (0 for World)')
        if flow not in ('M', 'X'):
            raise ValueError('Flow must be M for imports or X for exports')
        url = COMTRADE.replace('/C/A/', '/C/M/') if monthly else COMTRADE
        params = {'reporterCode': country, 'partnerCode': partner,
             'period': period, 'cmdCode': identifier, 'flowCode': flow, 'maxRecords': 500,
             'partner2Code': '0', 'customsCode': 'C00', 'motCode': '0'}
        expected = {'reporterCode': int(country), 'partnerCode': int(partner), 'period': int(period),
                    'cmdCode': identifier, 'flowCode': flow, 'partner2Code': 0, 'customsCode': 'C00', 'motCode': 0}
        status,rows = await _trade_batch(session,url,params,expected,'M' if monthly else 'A',paging)
        if status not in ('ok','no_matching_returned_record'):
            return status, []
        fields = ('period','reporterCode','partnerCode','cmdCode','flowCode','aggrLevel','classificationCode',
                  'primaryValue','netWgt','qty','qtyUnitCode','isReported','isAggregate','freqCode',
                  'isOriginalClassification','isNetWgtEstimated','isQtyEstimated','qtyUnitAbbr','cifvalue','fobvalue')
        return 'ok', [select(row, *fields) for row in rows]

    if source == 'eia_860m':
        month = year_month(period)
        if month > cutoff:
            raise ValueError('Edition starts after the research cutoff')
        if identifier and (not one_of_patterns(identifier, r'[0-9]{1,7}') or query not in EIA_SHEETS):
            raise ValueError('Provide an EIA plant ID and exact sheet name: ' + ', '.join(EIA_SHEETS))
        name = f'{month:%B}_generator{month:%Y}.xlsx'.lower()
        links = list(dict.fromkeys(u for u in eia_archive_links(await session.fetch(EIA)) if PurePosixPath(urlsplit(u).path).name.lower() == name))
        if len(links) != 1:
            return 'archive_locator_unconfirmed', []
        url = links[0]
        if not identifier:
            return 'catalog_only', [{'edition': period, 'source_url': url, 'role': 'workbook_locator'}]
        from sec_agent.research_foundation.eia_generator_inventory import generator_rows
        raw = await session.fetch(url, max_bytes=20 * 1024 * 1024)
        from zipfile import BadZipFile
        from lxml.etree import XMLSyntaxError
        try:
            rows = await asyncio.to_thread(generator_rows, raw, int(identifier), query, 5001)
            if len(rows) > 5000:
                raise ProviderSchemaError("Too many generators for a single plant")
        except (BadZipFile, XMLSyntaxError, ValueError) as exc:
            raise ProviderSchemaError('Invalid EIA workbook') from exc
        return 'ok', [{**row, 'edition': period, 'sheet': query, 'source_url': url} for row in rows]

    if not sec_identity:
        return 'authority_contact_not_configured', []
    slug, _ = HOLDINGS[source]
    raw = await session.fetch(SEC_DATA + slug, headers={'User-Agent':sec_identity})
    return 'catalog_only', holdings_links(raw, source, query)


def official_research_tool(*, research_as_of=None, sec_user_agent=None, transport=None, allow_vendor=True,
                           technical_library=None, report_root=None):
    # Bound to these grants only. A later page must not silently query a revised series.
    snapshots = {}
    notice_directories = public_series.NoticeDirectories()
    pending_reports = {}
    if report_root is None and transport is None and os.environ.get('FINSIGHT_HARNESS_STATE_ROOT'):
        report_root = os.path.join(os.environ['FINSIGHT_HARNESS_STATE_ROOT'],'public-report-packages')
    paper_pages = {}
    roles = {
        'crossref':'Registered DOI metadata and related-work navigation; article text is separate.',
        'clinical_trials':'Official study registration and posted status; sponsor statements and clinical or regulatory conclusions differ.',
        'github_public':'Current public release notes or issue report. Issue statements are user assertions; repository tags are not commit identities.',
        'github_comments':'公开议题或代码提案讨论。作者关系不等于官方确认，回复、关闭、合并、发布分开核对。',
        'bls_series':'BLS series observations as currently served; observation periods are not original release dates or vintages.',
        'world_bank':'World Development Indicators observations as currently served; prior publication vintage unverified.',
        'usaspending':'Official recorded contract/award identities; obligations and outlays are separate from revenue.',
        'treasury_auctions':'Treasury auction records; high yield, discount rate and secondary market trades have separate meanings.',
        'un_comtrade':'Public capped HS merchandise preview; trade value is reported USD, current published revision.',
        'miso_queue':'Current MISO queue. Keep distinct IDs. MW and inService do not establish operation or approval. Transmission owner identifies the grid owner only. Project ownership and corporate affiliations are unverified.',
        'miso_notices':'FERC filing notices. Cite the docket excerpt. Proposed dates are not orders or proof of operation. Applicants are filing parties only. Do not infer project ownership, corporate links or absence of links.',
        'nyfed_empire':'New York Fed manufacturing diffusion indices in points, current revision. surveyDate labels month, not publication. Current and expected series differ.',
        'nbs_releases':'China NBS latest index. Publication month differs from reference period. Read table headings and notes before using values.',
        'ccgp_awards':'中国政府采购网中标公告。按原文核对包号、计价单位、型号和代理费。中标不能证明履约。非标型号不能证明任何具体成本包含在报价中。',
        'ccgp_tenders':'中国政府采购网公开招标。预算、最高限价和中标价分开。',
        'ccgp_corrections':'中国政府采购网更正公告。须核对原公告编号、标包和更正事项，不自动覆盖原件。',
        'ccgp_terminations':'中国政府采购网终止公告。区分流标、废标、终止及部分标包，另查后续重新招标。',
        'eia_860m':'Preliminary monthly inventory; sheet/status and plant/generator ID retained. Capacity fields are MW.',
        'sec_filings':'SEC submissions bind CIK, exact form, accession, filing date and report date. The index identifies original documents and exhibits.',
        'sec_companyfacts':'SEC US-GAAP, IFRS or DEI company concept observations. Units, dates and amendments are retained individually.',
        'sec_13f':'SEC holdings from the filed information table, or public bulk archive locators when no manager is supplied.',
        'sec_nport':'SEC portfolio rows from the filed XML, or public bulk archive locators when no fund is supplied.',
        'twse_annual_reports':'Taiwan MOPS shareholder annual report directory. Official upload and report year are separate.',
        'cninfo_announcements':'CNINFO verified original announcement PDF and issuer by exact announcement ID.',
        'afm_annual_reports':'Dutch AFM register record, filing date and original locator; follow the official attachment.',
        'asx_annual_reports':'ASX annual report archive by local issuer code and year, with linked original.',
        'nse_annual_reports':'National Stock Exchange of India annual reports with original attachments and broadcast times.',
        'vanguard_fund_duration':'Publisher fact-sheet duration by exact fund and as-of date; first publication time unverified.',
        'fca_nsm_annual_reports':'FCA directory, exact disclosure version and publisher ESEF original with verified reporting period.',
        'esef_reports':'XBRL International 公开报告包。核对包摘要、LEI 和期末日。国家登记号、法定版本和公告日另核。',
        'edinet_public_annual_reports':'EDINET public search form and original PDF. Filing dates, issuer codes and report versions are read from the filing.',
        'sedar_plus_annual_reports':'English Canadian annual-report PDF from a verified SEDAR+ archive copy or the FinancialFilings SEDAR+ feed. The feed labels the version but does not verify the official filing number or complete revision history.',
        'sedar_plus_interim_reports':'English Canadian interim-report PDF from the FinancialFilings SEDAR+ feed. The feed labels the version but does not verify the official filing number or complete revision history.',
        'sedar_plus_annual_financial_statements':'Separately filed English audited annual financial statements from the FinancialFilings SEDAR+ feed.',
        'asx_periodic_attachments':'Official ASX Appendix 4D, 4C and 5B PDFs from an exact issuer and announcement date.',
        'twse_financial_snapshot':'Raw TWSE consolidated statement values for the exact snapshot quarter; currency scale and duration need filing-level confirmation.',
        'afm_interim_reports':'Dutch AFM half-year filing directory and exact publisher PDF by issuer and fiscal year.',
        'fca_nsm_half_year_reports':'FCA NSM half-year RNS original HTML with the report-period end verified in the body.',
        'edinet_public_half_year_reports':'EDINET public half-year PDF with the interim period verified from the cover.',
    }

    @tool(response_format='content_and_artifact')
    async def query_official_research_data(
        source: Literal['crossref','clinical_trials','world_bank','usaspending','treasury_auctions',
                        'un_comtrade','eia_860m','sec_13f','sec_nport','github_public','bls_series',
                        'sec_filings','sec_companyfacts','twse_annual_reports','cninfo_announcements',
                        'afm_annual_reports','asx_annual_reports','nse_annual_reports','vanguard_fund_duration',
                        'fca_nsm_annual_reports','edinet_public_annual_reports',
                        'sedar_plus_annual_reports','sedar_plus_interim_reports','sedar_plus_annual_financial_statements',
                        'asx_periodic_attachments','twse_financial_snapshot',
                        'afm_interim_reports','fca_nsm_half_year_reports','edinet_public_half_year_reports',
                        'miso_queue','nyfed_empire','nbs_releases','miso_notices','ccgp_awards',
                        'ccgp_tenders','ccgp_corrections','ccgp_terminations','github_comments','esef_reports'],
        identifier: str = '', query: str = '', period: str = '',
        country: str = '', partner: str = '0', flow: Literal['M','X'] = 'M', limit: int = 10,
        accession: str = '', series_id: str = '', unit: str = '', period_start: date | None = None,
        security_id: str = '', offset: int = 0, page: int | None = None,
        allow_official_alternative: bool = False,
    ):
        """Query maintained official public records, without generic web discovery.
        中国政府采购网中央和地方目录: ccgp_awards 中标、ccgp_tenders 公开招标、
        ccgp_corrections 更正、ccgp_terminations 终止。query 传标题片段，空格分隔的词须全部匹配，period 可传公告 YYYY-MM。
        page 从 1 开始，按 next_directory_page 续查。多项保留 page，用 identifier 单独读公告。
        miso_queue: identifier=project number or query=US state abbreviation, optional period=queue YYYY or YYYY-MM.
        miso_notices: identifier=MISO J-number to check FERC filings, optional period=publication YYYY or YYYY-MM.
        nyfed_empire: query=SA (adjusted) or NSA, period=survey YYYY or YYYY-MM, optional identifier=exact column.
        nbs_releases: latest Chinese releases by query=Chinese title fragment, period=publication YYYY or YYYY-MM,
        or identifier=returned article ID. For these sources follow next_offset with unchanged filters.
        crossref: identifier=DOI or query=article title. clinical_trials: identifier=NCT code.
        github_public: query=owner/repository and identifier=exact release tag or #issue-number.
        github_comments: use comments_request for discussion replies. Finish next_offset on this page,
        then set page=next_thread_page with offset=0. Not a historical snapshot or code review.
        Check record_type: GitHub shares a number space for issues and pull requests.
        For repository files and benchmark logs use read_public_source with
        query="tech: github OWNER/REPO tree main PATH_WORDS" and follow choices[].query.
        bls_series: identifier=series ID, period=YYYY or YYYY:YYYY (up to ten years).
        world_bank: identifier=indicator, country=ISO alpha-3, period=YYYY or YYYY:YYYY.
        Follow next_offset with the same limit and filters, even on page_filtered.
        provider_total counts upstream hits before filtering. Do not sum partial or changing pages.
        usaspending: identifier=generated contract ID, or query=recipient and period=start/end as ISO dates.
        treasury_auctions: identifier=CUSIP, optional period=auction YYYY or YYYY-MM-DD.
        Follow next_offset until null for all reopenings. Do not use issue or maturity dates.
        un_comtrade: identifier=HS code, country and partner=UN M49
        numeric codes (0 for World partner), period=YYYY or YYYY-MM, flow=M imports/X exports.
        eia_860m: period=YYYY-MM locates the linked workbook. Also set identifier=plant ID and
        query=Operating, Planned, Retired, or Canceled or Postponed to read rows from that exact sheet.
        Use plant_sheet_totals for calculated plant capacity when available. Do not sum subtotals.
        sec_filings: identifier=CIK or ticker, query=exact SEC form(s) comma-separated.
        Set period=report-date ISO, report-date calendar year, or give accession.
        Returns the verified filing index and original main document and attachment URLs.
        sec_companyfacts: identifier=CIK or ticker, query=exact XBRL tag (optional ifrs-full: or dei: prefix), period=ISO end date;
        optional period_start, unit and accession constrain the returned observations.
        sec_13f: identifier=manager CIK or ticker. sec_nport: identifier=fund ticker, series ID,
        or CIK plus series_id. Both require an exact ISO report period and optionally accession
        and security_id (CUSIP). For bulk archive locators leave identifier blank and optionally
        filter archive names with query. Follow next_offset with unchanged selectors until null.
        require_exact_accession lists filing choices only. Select a version before reading positions.
        offset_out_of_range means records exist. Restart at offset 0 and recheck the filing identity.
        For one 13F position use security_id if known. Otherwise find its CUSIP in rows.
        Use filing_security_total on its first row per page, computed across the entire filing.
        Cite this calculated subtotal once per accession/CUSIP. Do not sum pages or add it to
        individual rows. Without it check options, classes and amendments before reporting totals.
        twse_annual_reports: identifier=local stock code, period=Gregorian report year, query=zh or en.
        Returns the official MOPS upload time and current temporary file link.
        cninfo_announcements: identifier=announcement_id, query=issuer_code as filed,
        period=filing_date YYYY-MM-DD. With only a stock code, first use query_public_data
        if available, operation=data, interface=stock_zh_a_disclosure_report_cninfo.
        afm_annual_reports: identifier=exact AFM issuer name or register ID, period=YYYY.
        Only afm_annual_reports uses query=esef to restrict formats.
        esef_reports: identifier=LEI or exact entity name, period=YYYY-MM-DD, optional country=filing jurisdiction.
        On download_pending do other independent work first. Use next_request unchanged to check the background package. Never restart discovery.
        Omit query on first lookup. For multiple listings copy one returned package ID into query. An indexed copy does not prove the national amendment status.
        afm_interim_reports: identifier=exact AFM issuer name or register ID, period=fiscal year YYYY.
        Returns the AFM half-year report with the PDF locator, hash and opening pages when available.
        asx_annual_reports: identifier=ASX issuer code, period=YYYY.
        asx_periodic_attachments: identifier=ASX issuer code, period=announcement date YYYY-MM-DD,
        query=4D (half-year), 4C or 5B (quarterly cash flow).
        nse_annual_reports: identifier=NSE trading symbol or exact listed issuer name, period=e.g. 2024-2025.
        twse_financial_snapshot: identifier=TWSE stock code, period=YYYY-Qn, query=income or
        balance_sheet. Add :general, :financial, :holding, :broker or :insurance for the official
        table sector. Reports raw fields for the current snapshot only.
        vanguard_fund_duration: identifier=BND, period=exact YYYY-MM-DD. A latest edition
        with a different date is not substituted for the requested date.
        fca_nsm_annual_reports: identifier=issuer name or LEI, period=exact YYYY-MM-DD,
        query=original or latest. Opens the tagged ESEF filing from the FCA.
        FCA and EDINET: do independent work before continuing with next_request. After verification
        use read_public_source with document_id to read the saved text or a PDF page.
        fca_nsm_half_year_reports: identifier=issuer name or LEI, period=exact YYYY-MM-DD.
        Opens and verifies a uniquely matching RNS half-year report. Revision completeness is unverified.
        edinet_public_annual_reports: identifier=EDINET issuer name or code, period=YYYY
        or YYYY-MM, query=original or amended. Checks the public search result against its official PDF.
        edinet_public_half_year_reports: identifier=EDINET issuer name or code, period=YYYY-MM or
        YYYY-MM-DD, query=original or amended. Uses the PDF cover to distinguish the interim period.
        sedar_plus_annual_reports, sedar_plus_interim_reports or sedar_plus_annual_financial_statements:
        identifier=Canadian issuer name,
        period=exact YYYY-MM-DD, query=original or amended. Reads an archived verified original where
        available, or uses the configured FinancialFilings SEDAR+ feed for on-demand English PDFs.
        Use the returned readback and page (physical PDF page, starting at 1) to read another page.
        Only annual reports in the verified archive support an official document ID or issuer profile number.
        Vendor IDs cannot identify a regulator filing number or establish the latest revision.
        For annual reports, allow_official_alternative permits a separately labeled SEC EDGAR original
        PDF when the supplier lacks a match or is not configured. It does not fulfill a SEDAR+ identity requirement.
        Current snapshots with unknown historical revision are withheld for earlier research cutoffs.
        The tool returns publisher receipts and bounded items. Follow returned original locators for citations.
        """
        now = datetime.now(timezone.utc)
        base = {'source':source, 'research_as_of':research_as_of, 'captured_at':now.isoformat(),
                'writer_citable':False, 'numeric_fact_authority':False, 'semantics':roles[source],
                'receipts':[], 'items':[]}
        session = None
        try:
            cutoff = date.fromisoformat(str(research_as_of)[:10]) if research_as_of else now.date()
            local_day = (source in public_series.PROCUREMENT or source=='nbs_releases') and not research_as_of
            if local_day:
                cutoff = now.astimezone(timezone(timedelta(hours=8))).date()
                base.update(publisher_calendar='UTC+08:00', publication_cutoff=cutoff.isoformat())
            if not 1 <= limit <= 25 or any(len(value) > cap for value,cap in (
                (identifier,185),(query,180),(period,24),(country,3),(partner,3))):
                raise ValueError('Parameter lengths or limit exceed the documented bounds')
            sec_exact = source in SEC_FINANCIAL_SOURCES and (source not in HOLDINGS or bool(identifier.strip()))
            paged_series = (source in public_series.SOURCES or source in {'world_bank','bls_series','treasury_auctions','un_comtrade','github_comments','esef_reports'}
                            or (source == 'eia_860m' and bool(identifier.strip()))
                            or (source in HOLDINGS and not sec_exact))
            remote_page = (source == 'twse_annual_reports' or
                           (source in {'crossref','usaspending'} and not identifier.strip()))
            if (not sec_exact and any((accession, series_id, unit, period_start, security_id))
                    or offset < 0 or len(unit) > 32):
                raise ValueError('Check the SEC selectors, unit length and nonnegative offset')
            if offset and not (sec_exact or paged_series or remote_page or source in CANADIAN_DISCLOSURE_SOURCES):
                raise ValueError('This record does not support offset')
            cache_key = (source,identifier.strip(),query.strip(),period.strip(),country.strip(),
                         partner.strip(),flow,cutoff,page)
            can_reuse = paged_series and source not in HOLDINGS
            if page is not None and source not in CANADIAN_DISCLOSURE_SOURCES and source not in public_series.PROCUREMENT and source!='github_comments':
                raise ValueError('Page selection applies to Canadian disclosure PDFs, procurement directories and GitHub discussions')
            if allow_official_alternative and source != 'sedar_plus_annual_reports':
                raise ValueError('The SEC alternative applies to original Canadian annual reports')
            if cutoff > now.date() and not local_day:
                base.update(status='invalid_parameters', detail='Research cutoff is in the future')
            elif cutoff < now.date() and source in VINTAGE_UNVERIFIED and (source!='eia_860m' or identifier.strip()):
                base.update(status='historical_vintage_unverified',
                            detail='Current source data withheld for an earlier cutoff. Locate the contemporaneous original publication.')
            elif source in CANADIAN_DISCLOSURE_SOURCES:
                name = identifier.strip()
                snapshot = SEC_ANNUAL_SNAPSHOT.fullmatch(name) if source == 'sedar_plus_annual_reports' else None
                status, rows = MISSING_ARCHIVE, []
                if source == 'sedar_plus_annual_reports' and not snapshot and not SNAPSHOT.fullmatch(name):
                    status, rows = await sedar_annual_reports(name, period.strip(), cutoff,
                                                             version=query.strip(), page=page)
                if status == MISSING_ARCHIVE and not re.fullmatch(r'[a-f0-9]{64}|\d{9}', name):
                    async with httpx.AsyncClient(timeout=httpx.Timeout(20.), follow_redirects=False,
                                                transport=transport, **(http_options() if transport is None else {})) as client:
                        session = OfficialSession(client, supplied_transport=transport is not None)
                        async with asyncio.timeout(65):
                            if not snapshot and allow_vendor:
                                vendor_status, vendor_rows = await read_canadian_disclosure(
                                    session, source, name, period.strip(), cutoff, version=query.strip(), page=page)
                                if vendor_status != MISSING_ARCHIVE:
                                    status, rows = vendor_status, vendor_rows
                            if (not query.strip() or query.strip() == 'original') and (
                                snapshot or allow_official_alternative and status in (
                                    MISSING_ARCHIVE, 'no_matching_sedar_filing_from_provider')
                            ):
                                identity = sec_request_identity(sec_user_agent)
                                if identity:
                                    async def fetch_sec_annual(url, **kwargs):
                                        return await session.sec_fetch(url, identity=identity,
                                            use_test_transport=transport is not None, use_public_proxy=True, **kwargs)

                                    try:
                                        alternative, originals = await read_sec_annual_report(fetch_sec_annual,
                                            snapshot[2] if snapshot else name, period.strip(), cutoff, page=page,
                                            anchor=snapshot[1] if snapshot else None)
                                    except (SecRecordError, SecEdgarConnectorError, httpx.HTTPError):
                                        alternative, originals = 'sec_alternative_unavailable', []
                                else:
                                    alternative, originals = 'authority_contact_not_configured', []
                                base.update(requested_source='SEDAR+',
                                            requested_source_status=status if not snapshot
                                            else 'not_checked_for_sec_readback',
                                            official_alternative_status=alternative)
                                if originals:
                                    status, rows = 'official_alternative_read', originals
                                    base.update(source='sec_edgar', provider='SEC EDGAR',
                                                detail='Read the issuer’s original SEC exhibit. The SEDAR+ filing identity remains unverified.')
                                elif snapshot:
                                    status = alternative
                if status == MISSING_ARCHIVE and not allow_vendor:
                    status = 'archive_miss_vendor_not_granted'
                end = offset + limit
                if rows and offset >= len(rows):
                    status = 'offset_out_of_range'
                base.update(status=status, items=rows[offset:end], offset=offset,
                            total_matches=len(rows), next_offset=end if end<len(rows) else None)
            else:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(20.), follow_redirects=False, transport=transport,
                    headers={'User-Agent':'FinSight Research / public source client'},
                ) as client:
                    session = OfficialSession(client, supplied_transport=transport is not None)
                    session.notice_directories = notice_directories
                    session.report_root = report_root
                    session.pending_reports = pending_reports
                    if source in REGULATOR_SOURCES and report_root:
                        args=dict(source=source,identifier=identifier.strip(),period=period.strip(),query=query.strip())
                        session.regulator_files=RegulatorFiles(session,args,cutoff,transport)
                    async with asyncio.timeout(610 if report_root and (source in REGULATOR_SOURCES or source=='esef_reports' and query) else
                                               135 if source=='esef_reports' else 75):
                        identity = sec_request_identity(sec_user_agent)
                        if sec_exact and identity:
                            async def fetch_sec(url, **kwargs):
                                return await session.sec_fetch(url, identity=identity,
                                                               use_test_transport=transport is not None, **kwargs)
                            status, rows, total = await read_sec_records(
                                fetch_sec, source, identifier.strip(), query.strip(), period.strip(), cutoff,
                                accession=accession.strip(), series_id=series_id.strip().upper(), unit=unit.strip(),
                                period_start=period_start, security_id=security_id.strip().upper(),
                                offset=offset, limit=limit)
                            # A version list is a separate collection from a filing's positions.
                            # Broad unverified searches can require an accession with no iterable list.
                            choices = status == 'require_exact_accession' and bool(rows)
                            if choices:
                                rows = rows[offset:offset + limit]
                            cursor = None
                            if status == 'ok' or choices:
                                if total and offset >= total:
                                    status = 'offset_out_of_range'
                                elif rows and offset + len(rows) < total:
                                    cursor = offset + len(rows)
                            base.update(total_matches=total, offset=offset, provider='SEC EDGAR',
                                        next_offset=cursor)
                            if source == 'sec_filings' and status == 'ok':
                                for row in rows:
                                    if row.get('form') in {'13F-HR','13F-HR/A'} and row.get('report_date'):
                                        row['positions_request'] = dict(source='sec_13f', identifier=row['cik'],
                                            accession=row['accession'], period=row['report_date'])
                            if source == 'sec_companyfacts' and status == 'no_matching_returned_record':
                                base['next_step'] = ('No observation matched these selectors. Verify the tag, dates, '
                                    'unit and accession against the original statements. Do not infer zero.')
                        elif sec_exact:
                            status, rows = 'authority_contact_not_configured', []
                        else:
                            session.technical_library = technical_library
                            if can_reuse and offset and cache_key in snapshots:
                                status, rows, paging, session.receipts, captured = json.loads(snapshots[cache_key])
                                base.update(reused_snapshot=True, captured_at=captured)
                            else:
                                paging = {}
                                if can_reuse and not offset:
                                    snapshots.pop(cache_key, None)
                                status, rows = await execute(session,source,identifier.strip(),query.strip(),period.strip(),
                                                             country.strip(),partner.strip(),flow,limit,cutoff,cutoff < now.date(),
                                                             identity,offset=offset,paging=paging,paper_pages=paper_pages,page=page)
                                if can_reuse and status in {'ok','catalog_only'} and len(rows)>limit:
                                    snapshot = json.dumps([status, rows, paging, session.receipts, base['captured_at']])
                                    if len(snapshot) <= 2_000_000:
                                        if len(snapshots) >= 8:
                                            snapshots.pop(next(iter(snapshots)))
                                        snapshots[cache_key] = snapshot
                                if can_reuse and offset:
                                    base.update(reused_snapshot=False,
                                                next_step='New capture. Compare receipt hashes before combining pages.')
                            base.update(paging)
                    if paged_series and status in {'ok','catalog_only'}:
                        total = len(rows)
                        if source == 'eia_860m' and offset < total:
                            from sec_agent.research_foundation.eia_generator_inventory import operating_totals
                            if summary := operating_totals(rows):
                                base["plant_sheet_totals"] = summary
                        if offset and offset >= total:
                            status = 'offset_out_of_range'
                        rows = rows[offset:offset + limit]
                        cursor = offset + len(rows)
                        base.update(total_matches=total, offset=offset, next_offset=cursor if cursor < total else None)
                    if len(rows)>limit:
                        base.update(upstream_truncated=True, available_records=len(rows),
                                    next_step='Narrow the selection or raise limit up to 25. Do not infer completeness.')
                    base.update(status=status if rows or status!='ok' else 'no_matching_returned_record',
                                items=rows[:limit])
        except TransferStop as exc:
            base.update(exc.args[0])
        except (public_series.SourceFormatError, ProviderSchemaError, SecRecordError, MopsResponseError, ExternalSourceError, XMLSyntaxError, KeyError,
                TypeError, json.JSONDecodeError, IndexError) as exc:
            base.update(status='provider_response_invalid', error_type=type(exc).__name__)
        except ValueError as exc:
            base.update(status='invalid_parameters', detail=str(exc))
        except (httpx.HTTPError, requests.RequestException, SecEdgarConnectorError, TimeoutError) as exc:
            base.update(status='provider_unavailable', error_type=type(exc).__name__)
            if session and session.receipts and session.receipts[-1].get('http_status')==429:
                base.update(failure_reason='rate_limited',
                            next_step='Keep previous results. Wait for Retry-After where supplied. Resume only the missing page with unchanged filters.')
            if source == 'sec_companyfacts' and session and session.receipts:
                last = session.receipts[-1]
                if ('/api/xbrl/companyconcept/' in last.get('source_url','') and
                        (last.get('failure_code') == 'sec_http_404' or last.get('http_status') == 404)):
                    base.update(status='concept_endpoint_not_found',
                                next_step='Check the exact taxonomy and tag on the original statement. '
                                'This endpoint did not return the concept. Do not infer zero or a source outage.')
        if session is not None:
            base['receipts'] = session.receipts
        base['returned_rows'] = len(base['items'])
        return json.dumps(base,ensure_ascii=False,default=str), base

    return GrantedTool(query_official_research_data, 'read', 'Official research APIs and archived data navigation')
