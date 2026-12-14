"""Resolve one annual filing using the Japanese regulator's public search form."""

import asyncio
from datetime import date, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from .edinet_public_pdf import edinet_document_number, read_edinet_pdf


EDINET_SEARCH = 'https://disclosure2.edinet-fsa.go.jp/WEEK0010.aspx'
_ROWS = 'tr[id^="GridContainerRow_"]'
_RESULT_PATH = '/WEEE0030.aspx'
_PDF_NAVIGATION = re.compile(r'https://disclosure2dl\.edinet-fsa\.go\.jp/searchdocument/pdf/S[A-Z0-9]{7}\.pdf(?:[?#].*)?')


def _row_filing(cells, *, half_year=False):
    if len(cells) < 5:
        return None
    submitted, title, issuer_code, issuer_name = (normalize('NFKC', cell).strip() for cell in cells[:4])
    kind = '半期報告書' if half_year else '有価証券報告書'
    found = re.match(rf'^(訂正)?{kind}[^()]*\((\d{{4}}/\d{{2}}/\d{{2}})\s*[-–]\s*(\d{{4}}/\d{{2}}/\d{{2}})\)',title)
    if not found or not re.fullmatch(r'E[0-9]{5}',issuer_code):
        return None
    return {'filing_date':datetime.strptime(submitted,'%Y/%m/%d %H:%M').date(),
            'issuer_code':issuer_code,'issuer_name':issuer_name,'title':title,
            'report_period_start':date.fromisoformat(found[2].replace('/','-')),
            'report_period_end':date.fromisoformat(found[3].replace('/','-')),'amended':bool(found[1])}


def _edition_path(root, record, action):
    # The public action identifies a specific row. Do not persist or replay its argument.
    if not root or not action or 'Weee0030PdfClick(' not in action:
        return None
    identity=[action,record['issuer_code'],record['issuer_name'],record['filing_date'],
              record['report_period_start'],record['report_period_end'],record['amended'],record['title']]
    key=sha256(json.dumps(identity,default=str).encode()).hexdigest()
    return Path(root)/'edinet-links'/(key+'.json')


def _mapped_url(path):
    if path is None:
        return None
    try:
        entry=json.loads(path.read_text(encoding='utf8'))
        if (isinstance(entry,dict) and 0<=time.time()-entry['checked']<86400 and
                isinstance(entry['url'],str) and edinet_document_number(entry['url'])):
            return entry['url']
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return None


def _remember(row):
    path=row.pop('_edition_path',None)
    if path is None or row.get('directory_link_reused'):
        return
    temp=path.with_suffix('.'+uuid4().hex+'.tmp')
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        temp.write_text(json.dumps(dict(url=row['source_url'],checked=time.time())),encoding='utf8')
        os.replace(temp,path)
    except OSError:
        # A failed locator write must not invalidate an already verified filing.
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


async def _public_search(identifier, year, month, cutoff, amended, *, half_year=False,link_root=None):
    from playwright.async_api import Error, async_playwright

    try:
        async with async_playwright() as playwright:
            from .public_network import proxy_url
            proxy = proxy_url()
            options = {"proxy": {"server": proxy}} if proxy and proxy.startswith(("http://", "https://")) else {}
            async with await playwright.chromium.launch(headless=True, **options) as browser:
                page = await browser.new_page(accept_downloads=False)
                page.set_default_timeout(20_000)
                response = await page.goto(EDINET_SEARCH,wait_until='domcontentloaded')
                if response is None or response.status!=200 or urlsplit(page.url).netloc!=urlsplit(EDINET_SEARCH).netloc:
                    return 'provider_unavailable', None
                await page.locator('#W0018vD_KEYWORD').fill(identifier)
                if (date.today()-date(year,month or 12,1)).days > 290:
                    await page.locator('#W0018vD_KIKAN').select_option(label='全期間')
                await page.locator('#W0018BTNBTN_SEARCH').click()
                await page.wait_for_url(lambda url: urlsplit(str(url)).netloc==urlsplit(EDINET_SEARCH).netloc
                                        and urlsplit(str(url)).path.upper()==_RESULT_PATH.upper())
                rows = page.locator(_ROWS)
                await rows.first.wait_for()
                cells = await rows.evaluate_all('rows => rows.map(r => Array.from(r.cells, c => c.innerText))')
                qualified = []
                for index, values in enumerate(cells):
                    record = _row_filing(values, half_year=half_year)
                    if record is None or record['amended'] != amended or record['filing_date'] > cutoff:
                        continue
                    end = record['report_period_end']
                    start = record['report_period_start']
                    if half_year:
                        wanted = (year, month)
                        if not (start.year, start.month) <= wanted <= (end.year, end.month):
                            continue
                    elif end.year != year or (month is not None and end.month != month):
                        continue
                    if identifier.upper().startswith('E') and re.fullmatch(r'E[0-9]{5}',identifier,re.I):
                        if identifier.upper()!=record['issuer_code']:
                            continue
                    qualified.append((index,record))
                if not qualified or len(qualified) > (6 if half_year else 1):
                    return ('filing_identity_ambiguous' if qualified else 'no_matching_returned_record'), None
                records = []
                for index, record in qualified:
                    button=rows.nth(index).locator('a[onclick*="Weee0030PdfClick"]')
                    path=_edition_path(link_root,record,await button.get_attribute('onclick'))
                    if path:
                        record['_edition_path']=path
                    known=_mapped_url(path)
                    if known:
                        records.append({**record,'source_url':known,'directory_link_reused':True,
                                        'search_url':EDINET_SEARCH,'read_route':'official_edinet_public_search'})
                        continue
                    pdf = asyncio.get_running_loop().create_future()

                    def capture(request):
                        if not pdf.done() and request.is_navigation_request() and _PDF_NAVIGATION.fullmatch(request.url):
                            pdf.set_result(request.url)

                    page.context.on('request',capture)
                    try:
                        await button.click()
                        url = await asyncio.wait_for(pdf,timeout=12)
                    finally:
                        page.context.remove_listener('request',capture)
                    canonical = urlsplit(url)._replace(query='',fragment='').geturl()
                    if not edinet_document_number(canonical):
                        return 'filing_identity_unconfirmed', None
                    records.append({**record,'source_url':canonical,
                                    'search_url':EDINET_SEARCH,'read_route':'official_edinet_public_search'})
                return 'ok', records if half_year else records[0]
    except (Error, TimeoutError):
        return 'provider_unavailable', None


async def _resolve(session,*args,**kwargs):
    files=getattr(session,'regulator_files',None)
    if files:
        return await files.directory(_public_search,*args,link_root=session.report_root,**kwargs)
    return await _public_search(*args,**kwargs)


async def _original(session,row):
    files=getattr(session,'regulator_files',None)
    url=row['source_url']
    doc_id=edinet_document_number(url)
    identity=[doc_id,row['issuer_code'],str(row['filing_date']),row['amended']]
    body=await files.fetch(url,identity) if files else await session.fetch(url,max_bytes=24_000_000)
    pages=[] if getattr(session,'technical_library',None) is not None else None
    original=await asyncio.to_thread(read_edinet_pdf,body,url,200,doc_id,45_000,full_pages=pages)
    return original,pages,body


async def edinet_public_annual_reports(session, identifier, period, cutoff, *, version=''):
    if (not re.fullmatch(r'[\w .&’()\-]{2,80}',identifier) or not re.fullmatch(r'20\d{2}(?:-(?:0[1-9]|1[0-2]))?',period)
            or version not in {'','original','amended'}):
        raise ValueError('Provide an EDINET issuer name/code, YYYY or YYYY-MM, and original or amended.')
    year, month = int(period[:4]), int(period[5:]) if len(period)>4 else None
    if year > cutoff.year:
        raise ValueError('Report year is after the research cutoff')
    status, row = await _resolve(session,identifier,year,month,cutoff,version=='amended')
    if row is None:
        return status, []
    original,pages,body=await _original(session,row)
    window = original.pdf_window
    cover = window.edinet_filing
    if (cover is None or cover.issuer_code!=row['issuer_code'] or cover.filing_date!=row['filing_date']
            or cover.report_period_start!=row['report_period_start'] or cover.report_period_end!=row['report_period_end']
            or cover.filing_type!=('amended_annual_securities_report' if row['amended'] else 'annual_securities_report')):
        return 'filing_identity_unconfirmed', []
    _remember(row)
    session.report_bytes=body
    return 'ok', [{**row, **cover.model_dump(mode='json'), 'record_role':'official_annual_report_original',
                   'original_sha256':window.original_sha256,'original_read_method':original.extraction_method,
                   'page_count':window.page_count,'pages_checked':window.last_page,
                   'original_excerpt':original.extracted_text[:7000],'original_bytes':len(body),
                   '_pages_for_reader':pages}]


def _interim_period(row,cover):
    start,end=row['report_period_start'],row['report_period_end']
    a,b=cover.report_period_start,cover.report_period_end
    return dict(directory_fiscal_year_start=start.isoformat(),directory_fiscal_year_end=end.isoformat(),
                period_for_citation=f'{a} 至 {b}（所属会计年度 {start} 至 {end}）',
                period_note='用 period_for_citation 的日期引用。目录给出全年，封面给出中期。'
                            '未核实发行人自己的财年简称，勿从起止年份推断 FY 标签。只引用已经读到的页面。')


async def edinet_public_half_year_reports(session, identifier, period, cutoff, *, version=''):
    if (not re.fullmatch(r'[\w .&’()\-]{2,80}',identifier) or not re.fullmatch(r'20\d{2}-(?:0[1-9]|1[0-2])(?:-\d{2})?',period)
            or version not in {'','original','amended'}):
        raise ValueError('Provide an EDINET issuer name/code, exact half-year end YYYY-MM or YYYY-MM-DD, and version.')
    year, month = int(period[:4]), int(period[5:7])
    exact_day = date.fromisoformat(period) if len(period) == 10 else None
    if (year, month) > (cutoff.year, cutoff.month) or (exact_day and exact_day > cutoff):
        raise ValueError('Report month is after the research cutoff')
    status, candidates = await _resolve(session,identifier,year,month,cutoff,version=='amended',half_year=True)
    if not candidates:
        return status, []
    records = []
    for row in candidates:
        original,pages,body=await _original(session,row)
        window = original.pdf_window
        cover = window.edinet_filing
        expected_type = 'amended_half_year_securities_report' if row['amended'] else 'half_year_securities_report'
        if (cover is None or cover.filing_type != expected_type or cover.issuer_code != row['issuer_code']
                or cover.filing_date != row['filing_date'] or not
                row['report_period_start'] <= cover.report_period_start <= cover.report_period_end <= row['report_period_end']
                or (cover.report_period_end.year, cover.report_period_end.month) != (year, month)
                or (exact_day and cover.report_period_end != exact_day)):
            continue
        _remember(row)
        session.report_bytes=body
        records.append({**row,**_interim_period(row,cover),**cover.model_dump(mode='json'),
            'record_role':'official_half_year_report_original','original_sha256':window.original_sha256,
            'original_read_method':original.extraction_method,'original_bytes':len(body),'_pages_for_reader':pages,
            'page_count':window.page_count,'pages_checked':window.last_page,
            'original_excerpt':original.extracted_text[:7000]})
    if len(records) > 1:
        return 'filing_identity_ambiguous', [{k:v for k,v in r.items() if k!='_pages_for_reader'} for r in records]
    return ('ok' if records else 'report_period_unconfirmed'), records
