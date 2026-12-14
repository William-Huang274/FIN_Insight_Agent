"""Official OpenDART disclosure discovery, with filing-date boundaries."""
import asyncio
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from pathlib import PurePosixPath
from typing import Literal
from zipfile import BadZipFile, ZipFile

import httpx
from langchain_core.tools import tool
from lxml import etree, html
from sec_agent.research_foundation.public_network import http_options, proxy_url
from .conversation_agent import GrantedTool


# Exact exchange-to-DART identifiers from regulator records. SK hynix was
# checked against OpenDART company.json and the public FSS company profile.
_VERIFIED_STOCK_CODES = {'005930': '00126380', '000660': '00164779'}
FILING_TYPES = {'annual': 'A001', 'half_year': 'A002', 'quarterly': 'A003'}
STATEMENT_REPORTS = {'annual': '11011', 'half_year': '11012', 'q1': '11013', 'q3': '11014'}
_DART_XML_TEXT_DELIMITERS = re.compile(
    rb'<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>'
    rb'|&(?!#[0-9]+;|#x[0-9A-Fa-f]+;|[A-Za-z_:][A-Za-z0-9_.:-]*;)'
    rb'|<(?=[\s0-9=\x80-\xff])',
    re.S,
)


def _dart_key():
    return next((os.environ[name].strip() for name in ('OPENDART_API_KEY', 'OPENDART', 'OpenDart', 'DART_API_KEY')
                 if os.environ.get(name, '').strip()), '')


async def _dart_corporation(client, key, stock_code):
    if fixed := _VERIFIED_STOCK_CODES.get(stock_code):
        return fixed
    matches = await _issuer_codes(client, key, stock_code)
    return next(iter(matches)) if len(matches) == 1 else None


async def _download_zip(client, endpoint, params, maximum):
    async with client.stream('GET', 'https://opendart.fss.or.kr/api/' + endpoint, params=params) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > maximum:
                raise ValueError('OpenDART archive is larger than expected')
            body.extend(chunk)
    return body


async def _issuer_codes(client, key, stock_code):
    body = await _download_zip(client, 'corpCode.xml', {'crtfc_key':key}, 6_000_000)
    with ZipFile(BytesIO(body)) as archive:
        entry = archive.getinfo('CORPCODE.xml')
        if entry.file_size > 30_000_000:
            raise ValueError('OpenDART issuer directory is larger than expected')
        with archive.open(entry) as stream:
            rows = etree.iterparse(stream, events=('end',), tag='list', resolve_entities=False, no_network=True)
            matches = set()
            for _, row in rows:
                code = (row.findtext('corp_code') or '').strip()
                if (row.findtext('stock_code') or '').strip() == stock_code and re.fullmatch(r'\d{8}', code):
                    matches.add(code)
                row.clear()
                while row.getprevious() is not None:
                    del row.getparent()[0]
    return matches


def _dart_xml(data):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        return etree.fromstring(data, parser=parser), 0
    except etree.XMLSyntaxError:
        # DART element names are ASCII. Never reinterpret a non-ASCII markup
        # pair or XML with custom entity declarations as literal issuer text.
        if b'<!DOCTYPE' in data or re.search(rb'</[\x80-\xff]',data):
            raise
    # Some issuer text uses raw '&' and '<' (including bracketed captions).
    # Keep the original bytes. The reading copy still has to parse strictly.
    parts = []
    start = escaped = 0
    replacement = {b'&':b'&amp;', b'<':b'&lt;'}
    for match in _DART_XML_TEXT_DELIMITERS.finditer(data):
        if delimiter := replacement.get(match[0]):
            parts.extend((data[start:match.start()], delimiter))
            start = match.end()
            escaped += 1
    parts.append(data[start:])
    return etree.fromstring(b''.join(parts), parser=parser), escaped


async def _filing_original(client, key, row, *, member='', offset=0, expected_archive_sha256='',
                           cached_payload=None):
    receipt = row['rcept_no']
    body = cached_payload if cached_payload is not None else await _download_zip(
        client, 'document.xml', {'crtfc_key':key,'rcept_no':receipt}, 30_000_000)
    digest = sha256(body).hexdigest()
    if expected_archive_sha256 and digest != expected_archive_sha256:
        raise ValueError('OpenDART package digest changed')
    with ZipFile(BytesIO(body)) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        names = [entry.filename for entry in entries]
        if (not entries or len(entries) > 120 or len(names) != len(set(names))
                or sum(entry.file_size for entry in entries) > 90_000_000
                or any(PurePosixPath(name).name != name or '\\' in name for name in names)):
            raise ValueError('OpenDART filing package exceeds the supported member contract')
        main = receipt + '.xml'
        selected = member or main
        if main not in names or selected not in names or not selected.lower().endswith('.xml'):
            raise ValueError('OpenDART main or requested XML member is missing')
        inventory = []
        xml = part = b''
        for entry in entries:
            content = archive.read(entry)
            inventory.append({'member': entry.filename, 'bytes': len(content), 'sha256': sha256(content).hexdigest()})
            if entry.filename == main:
                xml = content
            if entry.filename == selected:
                part = content
    root, main_escapes = _dart_xml(xml)
    issuer = root.find('./COMPANY-NAME')
    if root.tag != 'DOCUMENT' or issuer is None or issuer.get('AREGCIK') != row['corp_code']:
        raise ValueError('OpenDART filing company differs from its directory record')
    node, escaped = (root, main_escapes) if selected == main else _dart_xml(part)
    body_node = node.find('./BODY') if node.tag == 'DOCUMENT' else node
    text = '\n'.join(piece for t in body_node.itertext() if (piece := ' '.join(t.split()))) if body_node is not None else ''
    if not text or offset >= len(text):
        raise ValueError('OpenDART original does not contain the requested text window')
    limit = min(len(text), offset + 6000)
    result = {'endpoint':'https://opendart.fss.or.kr/api/document.xml', 'receipt_number':receipt,
            'archive_sha256':digest, 'document_sha256':sha256(xml).hexdigest(),
            'document_name':root.findtext('./DOCUMENT-NAME'), 'attachments':[name for name in names if name != main],
            'attachment_count':len(names) - 1, 'original_bytes':len(xml), 'archive_bytes':len(body),
            'package_members':inventory, 'selected_member':selected, 'member_text_characters':len(text),
            'original_text_parser_escapes':escaped, 'main_xml_parser_escapes':main_escapes,
            'package_complete':True, 'character_offset':offset, 'next_offset':limit if limit < len(text) else None,
            'original_text_excerpt':text[offset:limit], 'full_text_returned':offset == 0 and limit == len(text)}
    return result, body


def _archive_readback(original, filing, language):
    return {'tool':'search_korean_disclosures', 'arguments':{
        'corporation_code':filing['corp_code'], 'receipt_number':filing['rcept_no'],
        'start_date':filing['filing_date'], 'end_date':filing['filing_date'],
        'language':language, 'include_original':True, 'original_format':'archive',
        'member':original['selected_member'], 'expected_archive_sha256':original['archive_sha256']}}


async def _korean_public_excerpt(client, row):
    receipt = row['rcept_no']
    landing = await client.get(row['original_url'])
    landing.raise_for_status()
    if len(landing.content) > 2_000_000:
        raise ValueError('DART viewer page exceeds the body limit')
    call = re.findall(
        rf'\bviewDoc\("{receipt}",\s*"(\d{{1,12}})",\s*"(\d{{1,5}})",\s*"(\d{{1,9}})",\s*'
        r'"(\d{1,9})",\s*"(dart[0-9]+\.xsd)"(?:,\s*"")?\)',landing.text)
    if len(set(call)) != 1:
        raise ValueError('DART initial document span is ambiguous')
    [(document, element, offset, length, dtd)] = set(call)
    if not 0 < int(length) <= 300_000:
        raise ValueError('DART initial document span exceeds the excerpt limit')
    response = await client.get('https://dart.fss.or.kr/report/viewer.do',params={
        'rcpNo':receipt,'dcmNo':document,'eleId':element,'offset':offset,'length':length,'dtd':dtd})
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError('DART original viewer response exceeds the body limit')
    page = html.fromstring(response.text)
    text = ' '.join(' '.join(page.xpath('//body//text()[not(ancestor::script or ancestor::style)]')).split())
    if len(text) < 150 or re.sub(r'\s+', '', row['corp_name']) not in re.sub(r'\s+', '', text):
        raise ValueError('DART viewing excerpt does not identify the filing issuer')
    return {'method':'official_dart_viewer','receipt_number':receipt,'document_id':document,
            'element_id':element,'source_url':str(response.request.url),
            'source_sha256':sha256(response.content).hexdigest(),
            'original_text_excerpt':text[:6000], 'full_text_returned':False}


def korean_disclosure_tool(*, research_as_of=None, transport=None):
    key = _dart_key()
    if not key and transport is None:
        return None
    cached_archives = OrderedDict()

    @tool(response_format='content_and_artifact')
    async def search_korean_disclosures(start_date: str = '', end_date: str = '',
                                       corporation_code: str = '',
                                       language: Literal['ko', 'en'] = 'ko',
                                       page: int = 1, limit: int = 20,
                                       stock_code: str = '', annual_report_year: int | None = None,
                                       include_original: bool = False,
                                       filing_type: Literal['annual', 'half_year', 'quarterly', 'major_event'] | None = None,
                                       receipt_number: str = '',
                                       original_format: Literal['preview', 'archive'] = 'preview',
                                       member: str = '', character_offset: int = 0,
                                       expected_archive_sha256: str = ''):
        """Search official Korean OpenDART filings by publication dates YYYY-MM-DD.
        With no corporation_code search at most three months; returned corp_code
        identifies the issuer (not its stock ticker). ko/en select official Korean
        or English catalogs; their coverage can differ. All revisions are retained.
        Use a six-digit stock_code instead of corporation_code for a listed issuer.
        Set annual_report_year for a business report ending in that calendar year.
        With an annual report year and issuer, filing dates may be omitted.
        filing_type can filter periodic reports or major-event reports. Set receipt_number with the
        issuer to select an exact previously found version. include_original with original_format=archive
        retrieves and checks the complete official ZIP and lists the exact member hashes. The result
        includes a bounded text window. Read another window with the returned member, next_offset and
        expected_archive_sha256. The default preview keeps the public viewer proof.
        """
        out = dict(provider='opendart', research_as_of=research_as_of,
                   captured_at=datetime.now(timezone.utc).isoformat(), writer_citable=False)
        try:
            cutoff = date.fromisoformat(str(research_as_of)[:10]) if research_as_of else datetime.now(timezone.utc).date()
            if stock_code and (corporation_code or not re.fullmatch(r'\d{6}', stock_code)):
                raise ValueError('stock_code')
            if receipt_number:
                if not (re.fullmatch(r'\d{14}', receipt_number) and (stock_code or corporation_code)):
                    raise ValueError('receipt_number')
                receipt_day = date.fromisoformat(receipt_number[:8])
                if not start_date and not end_date:
                    # A DART receipt's prefix can precede its catalog filing
                    # date. Find the exact identity within a bounded window.
                    start_date = receipt_day.isoformat()
                    end_date = (receipt_day + timedelta(days=min(7,max(0,(cutoff-receipt_day).days)))).isoformat()
                    limit = 100
            if (len(member) > 160 or character_offset < 0 or
                (expected_archive_sha256 and not re.fullmatch(r'[a-f0-9]{64}', expected_archive_sha256))
                or (member or character_offset or expected_archive_sha256) and not (
                    include_original and original_format == 'archive' and receipt_number)):
                raise ValueError('archive member and offset require an exact receipt and archive read')
            if annual_report_year is not None:
                if not (1999 <= annual_report_year <= cutoff.year and (stock_code or corporation_code)):
                    raise ValueError('annual_report_year')
                if filing_type and filing_type != 'annual':
                    raise ValueError('annual_report_year conflicts with filing type')
                if not start_date and not end_date:
                    start_date, end_date = f'{annual_report_year}-01-01', cutoff.isoformat()
            start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
            if start > end or end > cutoff or not 1 <= limit <= 100 or page < 1:
                raise ValueError('date_or_pagination')
            if corporation_code and not re.fullmatch(r'\d{8}', corporation_code):
                raise ValueError('corporation_code')
            if not (corporation_code or stock_code) and (end-start).days > 90:
                raise ValueError('limit_to_90_days_without_corporation_code')
        except ValueError:
            out.update(status='invalid_parameters', detail='Use valid YYYY-MM-DD dates <= cutoff, '
                       'one eight-digit corporation code or six-digit stock code, page>=1 and limit=1..100. '
                       'Issuer-free filing windows may span up to 90 days.')
            return json.dumps(out), out
        base = 'https://engopendart.fss.or.kr/engapi' if language == 'en' else 'https://opendart.fss.or.kr/api'
        out['source_url'] = base+'/list.json'
        cache_key = (language, receipt_number, expected_archive_sha256)
        cached = cached_archives.get(cache_key) if expected_archive_sha256 else None
        if (cached and include_original and original_format == 'archive' and page == 1
                and not filing_type and annual_report_year is None):
            filing, body = cached
            if ((not corporation_code or corporation_code == filing['corp_code'])
                    and (not stock_code or stock_code == filing['stock_code'])
                    and start <= date.fromisoformat(filing['filing_date']) <= end):
                cached_archives.move_to_end(cache_key)
                out.update(status='ok', provider_status='000', rows=[filing], total_count=1, total_page=1,
                           page=1, requested_date_window=[start.isoformat(),end.isoformat()],
                           directory_readback='verified_archive_cache')
                try:
                    original, _ = await _filing_original(None, '', filing, member=member, offset=character_offset,
                        expected_archive_sha256=expected_archive_sha256, cached_payload=body)
                    original.update(network_route='verified_archive_cache',
                                    readback=_archive_readback(original, filing, language))
                    out.update(original=original, original_status='ok',
                               coverage='Verified official ZIP from this session; text is paginated.')
                except (BadZipFile, KeyError, ValueError, etree.LxmlError) as exc:
                    out.update(original_status='original_unavailable', original_error_type=type(exc).__name__)
                return json.dumps(out, ensure_ascii=False), out
        query_start, query_end = start, end
        if start == end:
            # The directory can return 013 for a same-day range containing a
            # published receipt. Widen the provider lookup and filter by day.
            query_start = start - timedelta(days=min(3,(start-date.min).days))
            query_end = end + timedelta(days=min(3,(cutoff-end).days))
        params = dict(crtfc_key=key, bgn_de=query_start.strftime('%Y%m%d'), end_de=query_end.strftime('%Y%m%d'),
                      page_no=page, page_count=limit, last_reprt_at='N', sort='date', sort_mth='desc')
        if filing_type == 'major_event':
            params['pblntf_ty'] = 'B'
        elif filing_type or annual_report_year is not None:
            params['pblntf_detail_ty'] = FILING_TYPES[filing_type or 'annual']
        try:
            async with asyncio.timeout(35), httpx.AsyncClient(timeout=12, trust_env=False, transport=transport) as client:
                if stock_code:
                    corporation_code = await _dart_corporation(client, key, stock_code)
                    if corporation_code is None:
                        out.update(status='issuer_identity_unconfirmed', rows=[], stock_code=stock_code)
                        return json.dumps(out, ensure_ascii=False), out
                if corporation_code:
                    params['corp_code'] = corporation_code
                response = await client.get(base+'/list.json', params=params)
            if response.status_code != 200:
                out.update(status='provider_error', http_status=response.status_code)
            else:
                data = response.json()
                code = data.get('status')
                rows = data.get('list', []) if code == '000' else []
                visible = []
                for row in rows:
                    day = str(row.get('rcept_dt', ''))
                    receipt = str(row.get('rcept_no', ''))
                    if (not re.fullmatch(r'\d{14}', receipt) or not re.fullmatch(r'\d{8}', day)
                            or not start.strftime('%Y%m%d') <= day <= end.strftime('%Y%m%d')
                            or (receipt_number and receipt_number != receipt)
                            or (corporation_code and row.get('corp_code') != corporation_code)
                            or (stock_code and row.get('stock_code') != stock_code)):
                        continue
                    report = re.search(r'\((\d{4})\.(0[1-9]|1[0-2])\)\s*$', row.get('report_nm', ''))
                    if annual_report_year is not None and (not report or int(report[1]) != annual_report_year):
                        continue
                    if filing_type == 'major_event' and not re.search(
                            r'주요사항보고서|\breport on major (?:matters|issues)\b', row.get('report_nm', ''), re.I):
                        continue
                    url = ('https://englishdart.fss.or.kr/dsbh001/main.do?rcpNo=' if language == 'en'
                           else 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=') + receipt
                    visible.append({**row, 'original_url': url, 'source_url': url,
                                    'filing_date': date.fromisoformat(day).isoformat(),
                                    'report_period_end_month': f'{report[1]}-{report[2]}' if report else None})
                out.update(status='ok' if code in {'000', '013'} else 'provider_error',
                           provider_status=code, rows=visible,
                           provider_date_window=[query_start.isoformat(),query_end.isoformat()],
                           requested_date_window=[start.isoformat(),end.isoformat()],
                           page=page, total_page=data.get('total_page'), total_count=data.get('total_count'),
                           coverage='Official filing catalog only; read the identified version before citing contents.')
                if include_original and len(visible) == 1 and (receipt_number or str(data.get('total_page')) == '1'):
                    try:
                        archive_read = original_format == 'archive' or language == 'en'
                        proxy = proxy_url() if archive_read and transport is None else None
                        [filing] = visible
                        timeout = httpx.Timeout(55, connect=12) if archive_read else 12
                        async with asyncio.timeout(65 if archive_read else 25), httpx.AsyncClient(
                                timeout=timeout, trust_env=False, transport=transport, proxy=proxy) as client:
                            if archive_read:
                                original, body = await _filing_original(client, key, filing, member=member,
                                    offset=character_offset, expected_archive_sha256=expected_archive_sha256)
                                key_for_archive = (language, filing['rcept_no'], original['archive_sha256'])
                                cached_archives[key_for_archive] = (filing.copy(), body)
                                cached_archives.move_to_end(key_for_archive)
                                if len(cached_archives) > 2:
                                    cached_archives.popitem(last=False)
                                original['readback'] = _archive_readback(original, filing, language)
                            else:
                                original = await _korean_public_excerpt(client, filing)
                        original['network_route'] = 'configured_public_proxy' if proxy else 'direct'
                        out['original'] = original
                        out.update(original_status='ok', coverage=(
                            'Complete official ZIP and exact member inventory; text is paginated.' if archive_read
                            else 'Exact official original excerpt.'))
                    except (BadZipFile, KeyError, ValueError, etree.LxmlError, httpx.HTTPError, TimeoutError) as exc:
                        out.update(original_status='original_unavailable', original_error_type=type(exc).__name__)
                elif include_original:
                    out['original_status'] = 'filing_identity_not_unique' if visible else 'no_matching_returned_record'
        except (BadZipFile, KeyError, ValueError, etree.XMLSyntaxError) as exc:
            out.update(status='provider_response_invalid', error_type=type(exc).__name__, rows=[])
        except (httpx.HTTPError, TimeoutError) as exc:
            out.update(status='provider_unavailable', error_type=type(exc).__name__,
                       detail='OpenDART request failed; no automatic retry. This is not absence of filings.')
        return json.dumps(out, ensure_ascii=False), out

    return GrantedTool(search_korean_disclosures, 'read', '韩国官方 OpenDART 中英公告目录、申报日期及原件定位')


def korean_financial_tool(*, research_as_of=None, transport=None):
    key = _dart_key()
    if not key and transport is None:
        return None

    @tool(response_format='content_and_artifact')
    async def read_korean_financial_statements(
        fiscal_year: int, report: Literal['annual', 'half_year', 'q1', 'q3'],
        scope: Literal['CFS', 'OFS'], stock_code: str = '', corporation_code: str = '',
        statement: Literal['', 'BS', 'IS', 'CIS', 'CF', 'SCE'] = '',
        account_id: str = '', offset: int = 0, limit: int = 25,
    ):
        """Read Korean FSS OpenDART structured financial statement lines. Give a six-digit stock
        code or eight-digit DART corporation code, fiscal year, report type, and CFS (consolidated)
        or OFS (separate). Keep provider currency, current, cumulative and comparative values distinct.
        Optionally filter by statement and exact account_id. Rows link the actual filing receipt.
        An API response supports the structured values it exposes; request the filing ZIP for notes.
        """
        endpoint = 'https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json'
        out = {'source_url':endpoint, 'research_as_of':research_as_of, 'fiscal_year':fiscal_year,
               'report_kind':report, 'statement_scope':scope, 'items':[], 'numeric_fact_authority':False}
        cutoff = date.fromisoformat(str(research_as_of)[:10]) if research_as_of else datetime.now(timezone.utc).date()
        identity_valid = (re.fullmatch(r'\d{6}', stock_code) and not corporation_code) or (
            re.fullmatch(r'\d{8}', corporation_code) and not stock_code)
        if not identity_valid or not 2015 <= fiscal_year <= cutoff.year or not 1 <= limit <= 100 or offset < 0 or len(account_id) > 140:
            out.update(status='invalid_parameters')
            return json.dumps(out, ensure_ascii=False), out
        code = STATEMENT_REPORTS[report]
        upstream_stage = 'issuer_directory' if stock_code else 'structured_statement'
        try:
            async with asyncio.timeout(30), httpx.AsyncClient(timeout=15, transport=transport,
                    **(http_options() if transport is None else {})) as client:
                if stock_code:
                    corporation_code = await _dart_corporation(client, key, stock_code)
                if not corporation_code:
                    out.update(status='issuer_identity_unconfirmed')
                    return json.dumps(out, ensure_ascii=False), out
                upstream_stage = 'structured_statement'
                response = await client.get(endpoint, params={'crtfc_key':key, 'corp_code':corporation_code,
                    'bsns_year':fiscal_year, 'reprt_code':code, 'fs_div':scope})
                response.raise_for_status()
                if len(response.content) > 3_000_000:
                    raise ValueError('OpenDART response exceeds contract')
                payload = response.json()
            provider_status = payload.get('status')
            out.update(provider_status=provider_status, provider_response_sha256=sha256(response.content).hexdigest(),
                       corporation_code=corporation_code, stock_code=stock_code or None)
            if provider_status != '000':
                out['status'] = 'no_matching_returned_record' if provider_status == '013' else 'provider_error'
                return json.dumps(out, ensure_ascii=False), out
            rows = payload.get('list')
            if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) or
                (row.get('corp_code'), row.get('bsns_year'), row.get('reprt_code')) !=
                (corporation_code, str(fiscal_year), code) for row in rows):
                raise ValueError('OpenDART statement identity mismatch')
            receipts = {row.get('rcept_no') for row in rows}
            if len(receipts) != 1 or not re.fullmatch(r'\d{14}', next(iter(receipts)) or ''):
                raise ValueError('OpenDART statement version not unique')
            [receipt] = receipts
            filed = date.fromisoformat(receipt[:8])
            if filed > cutoff:
                out.update(status='after_research_cutoff')
                return json.dumps(out, ensure_ascii=False), out
            matches = [row for row in rows if (not statement or row.get('sj_div') == statement)
                       and (not account_id or row.get('account_id') == account_id)]
            source = f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}'
            items = [{**row, 'statement_scope':scope, 'filing_date':filed.isoformat(), 'source_url':source}
                     for row in matches[offset:offset+limit]]
            out.update(status='ok' if items else 'no_matching_returned_record', items=items,
                receipt_number=receipt, original_url=source, offset=offset, total_matches=len(matches),
                next_offset=offset+limit if offset+limit < len(matches) else None,
                revision_history_complete=False, numeric_fact_authority=bool(items))
        except (KeyError, TypeError, ValueError, BadZipFile):
            out.update(status='provider_response_invalid')
        except (httpx.HTTPError, TimeoutError) as exc:
            out.update(status='provider_unavailable',failed_stage=upstream_stage,error_type=type(exc).__name__)
        return json.dumps(out, ensure_ascii=False), out

    return GrantedTool(read_korean_financial_statements, 'read', 'OpenDART 金融监督院按申报返回的结构化财务报表')
