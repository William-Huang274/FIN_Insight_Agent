"""Public queue, survey and statistical release readers with explicit time semantics."""
import asyncio
import csv
import io
import json
import re
from datetime import date, datetime
from time import monotonic
from urllib.parse import urljoin
from weakref import WeakValueDictionary

from lxml import html
from lxml.etree import ParserError

MISO = 'https://www.misoenergy.org/api/giqueue/getprojects'
NY = 'https://www.newyorkfed.org/medialibrary/media/survey/empire/data/'
NBS = 'https://www.stats.gov.cn/sj/zxfb/'
PROCUREMENT = {'ccgp_awards':'zbgg', 'ccgp_tenders':'gkzb',
               'ccgp_corrections':'gzgg', 'ccgp_terminations':'fblbgg'}
SOURCES = {'miso_queue', 'nyfed_empire', 'nbs_releases', 'miso_notices', *PROCUREMENT}


class SourceFormatError(RuntimeError):
    """A source cannot be bound to the expected publication or record layout."""


def _month(value):
    if value and not re.fullmatch(r'[0-9]{4}(?:-(?:0[1-9]|1[012]))?', value):
        raise ValueError('Use YYYY or YYYY-MM')


def _published(value, fmt):
    try:
        return datetime.strptime(value, fmt).date()
    except ValueError as exc:
        raise SourceFormatError from exc


async def _queue(session, identifier, query, period, paging):
    key, state = identifier.upper(), query.upper()
    if not key and not state:
        raise ValueError('Specify an exact project number or a two-letter state')
    if state and not re.fullmatch('[A-Z]{2}', state):
        raise ValueError('Use a two-letter state')
    records = await session.json(MISO, max_bytes=8_000_000)
    if not isinstance(records, list) or not records:
        raise SourceFormatError
    matches, seen = [], set()
    missing_state = missing_date = 0
    for item in records:
        if not isinstance(item, dict) or not item.get('projectNumber') or not item.get('applicationStatus'):
            raise SourceFormatError
        record_id = item.get('id')
        if not isinstance(record_id, int) or record_id in seen:
            raise SourceFormatError
        seen.add(record_id)
        missing_state += not item.get('state')
        missing_date += not item.get('queueDate')
        if key and item['projectNumber'].upper() != key:
            continue
        if state and item.get('state') != state:
            continue
        if period and not (item.get('queueDate') or '').startswith(period):
            continue
        matches.append(item)
    paging.update(source_rows=len(records), source_missing_state=missing_state,
                  source_missing_queue_date=missing_date, match_key='projectNumber + id',
                  queue_date_basis='Reported queueDate, without timezone conversion')
    return 'ok', matches


async def _survey(session, identifier, query, period, paging):
    mode = query.upper()
    if mode not in ('SA', 'NSA') or not period:
        raise ValueError('Set query=SA or NSA and period=YYYY or YYYY-MM')
    key = identifier.upper()
    stem = 'seasonallyadjusted' if mode == 'SA' else 'notseasonallyadjusted'
    raw = await session.fetch(NY + 'esms_' + stem + '_diffusion.csv')
    table = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), strict=True)
    fields = table.fieldnames or []
    suffix = 'DISA' if mode == 'SA' else 'DINA'
    if (not fields or fields[0] != 'surveyDate' or 'GAC'+suffix not in fields
            or len(set(fields)) != len(fields) or not all(k.endswith(suffix) for k in fields[1:])):
        raise SourceFormatError
    if key and key not in fields[1:]:
        raise ValueError('Choose a column for this adjustment or omit identifier to list all series')
    rows, months = [], set()
    for row in table:
        day = _published(row['surveyDate'], '%Y-%m-%d').isoformat()
        if None in row or day[:7] in months:
            raise SourceFormatError
        months.add(day[:7])
        values = {}
        for name in fields[1:]:
            value = row[name]
            if value != 'ND' and not re.fullmatch(r'-?\d+(?:\.\d+)?', value or ''):
                raise SourceFormatError
            if not key or key == name:
                values[name] = None if value == 'ND' else float(value)
        if day.startswith(period):
            rows.append(dict(surveyDate=day, adjustment=mode, diffusion_indices=values))
    if not months:
        raise SourceFormatError
    paging.update(series_definitions=NY+'diffusion_idx.pdf', source_months=len(months),
                  first_month=min(months), last_month=max(months), missing_value='ND -> null')
    return 'ok', rows


def _text(node):
    return ' '.join(''.join(node.itertext()).split())


def _blocks(root):
    table = 0
    for n in root.xpath('.//p[not(ancestor::table)] | .//table[not(ancestor::table)]'):
        if n.tag == 'p':
            text = _text(n)
            if text:
                yield dict(paragraph=text)
            continue
        table += 1
        for number, tr in enumerate(n.xpath('./tr|./tbody/tr|./thead/tr|./tfoot/tr'), 1):
            cells = []
            for c in tr.xpath('./th|./td'):
                cell = {'text': _text(c)}
                for attr in ('colspan', 'rowspan'):
                    if attr in c.attrib:
                        cell[attr] = int(c.get(attr))
                cells.append(cell)
            if cells:
                yield dict(table=table, row=number, cells=cells)


async def _releases(session, identifier, query, period, paging, cutoff):
    if not (identifier or query or period) or (identifier and not re.fullmatch('[0-9]+', identifier)):
        raise ValueError('Select by title fragment, release period or numeric article ID')
    index = html.fromstring((await session.fetch(NBS)).decode('utf-8-sig'))
    entries = {}
    for a in index.xpath('//li/a[@href and @title]'):
        match = re.fullmatch(r'\./([0-9]{6})/t([0-9]{8})_([0-9]+)\.html', a.get('href'))
        if not match:
            continue
        month, day, code = match.groups()
        dates = a.xpath('../span')
        if not dates or not a.get('title').strip():
            raise SourceFormatError
        published = _published(_text(dates[0]), '%Y-%m-%d')
        # Path timestamps can predate publication. Only compare publisher dates.
        if day[:6] != month:
            raise SourceFormatError
        entry = dict(identifier=code, title=a.get('title').strip(), published=published.isoformat(),
                     url=urljoin(NBS, a.get('href')))
        if entries.setdefault(code, entry) != entry:
            raise SourceFormatError
    if not entries:
        raise SourceFormatError
    rows = [r for k,r in entries.items() if (not identifier or k == identifier)
            and query in r['title'] and r['published'].startswith(period) and r['published'] <= cutoff.isoformat()]
    paging.update(scope='Latest release index only', index_size=len(entries))
    if not rows and query and not identifier:
        alternatives = [r for r in entries.values() if r['published'].startswith(period)
                        and r['published'] <= cutoff.isoformat()]
        if alternatives:
            paging.update(title_options=alternatives[:15],
                          next_step='No exact title substring. These are navigation only. Select a relevant title ID, omit query and verify the indicator in the body.')
    if len(rows) != 1:
        if rows:
            paging.update(next_step='Select one identifier to open its original release.')
        return ('catalog_only' if rows else 'no_match_in_latest_index'), rows
    item = rows[0]
    paging.update(publication=item)
    article = html.fromstring((await session.fetch(item['url'], max_bytes=6_000_000)).decode('utf-8-sig'))
    dates = article.xpath('//meta[@name="PubDate"]/@content')
    titles = article.xpath('//meta[@name="ArticleTitle"]/@content')
    if len(dates)!=1 or len(titles)!=1 or titles[0].strip()!=item['title'] or (
            _published(dates[0][:10], '%Y/%m/%d').isoformat()!=item['published']):
        return 'publication_identity_conflict', []
    item['publisher_timestamp'] = dates[0]
    roots = article.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," txt-content ")]')
    if not roots:
        raise SourceFormatError
    blocks = list(_blocks(roots[0]))
    if not any(r.get('paragraph') for r in blocks):
        raise SourceFormatError
    return 'ok', blocks


def _notice_entries(raw, number, published, key):
    """Bound each excerpt to one notice and one docket inside the official PDF."""
    from io import BytesIO
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        pdf = PdfReader(BytesIO(raw))
        if not 1 <= len(pdf.pages) <= 40:
            raise SourceFormatError
        pages = [' '.join(page.extract_text().split()).replace('–','-') for page in pdf.pages]
    except (PdfReadError, ValueError, OSError) as exc:
        raise SourceFormatError from exc
    text = ' '.join(pages)
    day = f'{published:%B} {published.day}, {published.year}'
    if not any('Federal Register /' in page and day in page[:160] for page in pages):
        raise SourceFormatError
    bodies = text.split('FR Doc. ')
    target = [bodies[i-1] for i,b in enumerate(bodies) if i and b.startswith(number+' ')]
    if len(target) != 1:
        raise SourceFormatError
    entries = []
    for block in target[0].split('Docket Numbers: ')[1:]:
        if not re.search(r'\b'+re.escape(key)+r'\b',block) or 'Midcontinent Independent System Operator' not in block:
            continue
        docket = re.match(r'([A-Z]{1,5}\d+-\d+-\d+)\.',block)
        filed = re.search(r'Filed Date: (\d{1,2}/\d{1,2}/\d{2})\. Accession Number: (\d{8}-\d{4})\.',block)
        if not docket or not filed or key not in block[:filed.start()] or filed.end()>2400:
            continue
        date_filed = _published(filed[1], '%m/%d/%y')
        if date_filed > published or not filed[2].startswith(date_filed.strftime('%Y%m%d')):
            continue
        entries.append(dict(project_number=key, docket=docket[1], accession=filed[2],
                            filed=date_filed.isoformat(), published=published.isoformat(),
                            document_number=number, excerpt='Docket Numbers: '+block[:filed.end()]))
    return entries


async def _notices(session, identifier, query, period, paging, cutoff):
    import asyncio
    import httpx
    key = identifier.upper()
    if not re.fullmatch(r'J[0-9]{1,7}',key) or query:
        raise ValueError('Use a MISO J-number, optionally with publication year or month')
    agency = 'federal-energy-regulatory-commission'
    params = {'conditions[agencies][]':agency,'conditions[term]':f'"{key}" "Midcontinent"',
              'per_page':20,'order':'newest','fields[]':['document_number','publication_date','title',
                                                           'pdf_url','html_url','raw_text_url','agencies']}
    index = await session.json('https://www.federalregister.gov/api/v1/documents.json',params=params)
    candidates = index.get('results', [] if index.get('count')==0 else None)
    if not isinstance(candidates,list) or not isinstance(index['count'],int):
        raise SourceFormatError
    eligible = []
    for obj in candidates:
        published = _published(obj['publication_date'],'%Y-%m-%d')
        if published > cutoff or not obj['publication_date'].startswith(period):
            continue
        number = obj['document_number']
        if not re.fullmatch(r'[0-9]{4}-[0-9]{1,7}',number) or not any(
                a.get('slug')==agency for a in obj['agencies']):
            raise SourceFormatError
        url = f'https://www.govinfo.gov/content/pkg/FR-{published}/pdf/{number}.pdf'
        if obj.get('pdf_url') != url:
            raise SourceFormatError
        eligible.append((url,number,published))
    items, gaps = [], []
    for url, number, published in eligible[:3]:
        try:
            raw = await session.fetch(url,max_bytes=8_000_000)
            rows = await asyncio.to_thread(_notice_entries,raw,number,published,key)
            items.extend(dict(row,source_url=url) for row in rows)
            if not rows:
                gaps.append(number)
        except (httpx.HTTPError, SourceFormatError, ValueError):
            gaps.append(number)
    paging.update(index_hits=index['count'], unchecked_or_unconfirmed=gaps+[n for _,n,_ in eligible[3:]],
                  index_truncated=index['count']>len(candidates), scope='First 20 matches, up to three eligible PDFs')
    return ('ok' if items else 'notice_evidence_unconfirmed'), items


class NoticeDirectories:
    """Short, grant-local reuse of public directory pages. Never cache a query or its notices."""

    def __init__(self):
        self.pages = {}
        self.locks = WeakValueDictionary()

    async def read(self, session, url):
        # The only callers generate this URL from four fixed kinds, two scopes and 25 pages.
        lock = self.locks.setdefault((asyncio.get_running_loop(), url), asyncio.Lock())
        async with lock:
            cached = self.pages.get(url)
            if cached and monotonic() < cached[0]:
                _, data, receipt = cached
                session.receipts.append(dict(receipt, reused_directory=True))
                return html.fromstring(data)
            raw = await session.fetch(url)
            data = raw.decode('utf-8-sig')
            doc = html.fromstring(data)
            nav = re.search(r'Pager\(\{\s*size:\s*(\d+),\s*current:\s*(\d+)', ' '.join(doc.xpath('//script/text()')))
            if nav and not url.endswith('/index'+('_'+nav[2] if int(nav[2]) else '')+'.htm'):
                raise SourceFormatError
            links = [a for a in doc.xpath('//li/a[@title and @href]')
                     if re.fullmatch(r'\./[0-9]{6}/t[0-9]{8}_[0-9]{5,13}\.htm', a.get('href'))]
            if (len(raw) <= 250_000 and links and all(
                    a.xpath('../em') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', _text(a.xpath('../em')[0])[:10])
                    for a in links)):
                if len(self.pages) >= 16:
                    self.pages.pop(next(iter(self.pages)))
                receipt = session.receipts[-1]
                receipt['directory_captured_at'] = datetime.now().astimezone().isoformat()
                self.pages[url] = (monotonic()+90, data, dict(receipt))
            return doc


def _award_basis(title, text):
    """A form heading is not a selected procurement method."""
    methods = r'公开招标|邀请招标|竞争性谈判|竞争性磋商|单一来源(?:采购)?|询价|框架协议采购'
    labels = re.findall(r'(?:^|[\s、。；])采购方式\s*[：:]\s*(' + methods + r')(?=$|[\s，。；;、（(])', text)
    in_title = re.findall(r'(?<![非不])(?:' + methods + r')', title)
    matches = sorted(set(in_title + labels))
    # Keep original clauses, including negative wording. The payer is not a price term.
    clauses = [s.strip() for s in re.split(r'[。；;\n]', text) if 0 < len(s.strip()) <= 240]
    fee = r'代理(?:服务)?费(?:用)?'
    price = r'(?:投标|响应)?报价|成交价|中标价|合同价'
    def evidence(*patterns):
        return [s for s in clauses if all(re.search(p, s) for p in patterns)][:2]
    return dict(
        evidence_fields=dict(
            fee_payer=evidence(fee, r'支付|交纳|缴纳|承担|收取'),
            fee_in_bid=evidence(fee, price, r'包含|包括|计入|列入|含在|含于|另计|不含'),
            bidder_count=evidence(r'[零一二两三四五六七八九十百\d]+\s*家', r'投标人|供应商|响应人')),
        method_evidence=dict(title_terms=in_title, explicit_labels=labels,
                             status='check_multiple_methods' if len(matches)>1 else
                                    'check_package' if matches else 'not_established'),
        interpretation=('evidence_fields 是待核对的原句。空数组表示未提取到相关条款。'
                        'fee_payer 仅说明支付关系，fee_in_bid 才检查费用归属，bidder_count 须核对参与阶段及标包。'
                        '名单栏名和推荐理由都不能代替采购方式字段。'))


async def _procurement(session, source, identifier, query, period, paging, cutoff, page):
    import httpx
    if not query and not identifier or identifier and not re.fullmatch('[0-9]{5,13}',identifier):
        raise ValueError('Supply an exact Chinese title fragment or returned notice ID')
    kind = PROCUREMENT[source]
    terms = query.casefold().split()
    if not terms and not identifier:
        raise ValueError('Supply at least one title fragment')
    if page is not None and not 1 <= page <= 25:
        raise ValueError('Use a directory page from 1 through 25')
    current = page or 1
    suffix = '' if current == 1 else f'_{current-1}'
    results, incomplete, more = {}, [], []
    for section in ('zygg','dfgg'):
        root = f'https://www.ccgp.gov.cn/cggg/{section}/{kind}/index{suffix}.htm'
        try:
            doc = await session.notice_directories.read(session, root)
            nav = re.search(r'Pager\(\{\s*size:\s*(\d+),\s*current:\s*(\d+)', ' '.join(doc.xpath('//script/text()')))
            if nav and int(nav[2]) != current-1:
                incomplete.append(root)
                continue
            if nav and current < min(25,int(nav[1])):
                more.append(section)
            count = 0
            for a in doc.xpath('//li/a[@title and @href]'):
                match = re.fullmatch(r'\./[0-9]{6}/t[0-9]{8}_([0-9]{5,13})\.htm',a.get('href'))
                if not match:
                    continue
                count += 1
                stamp = a.xpath('../em')
                if not stamp:
                    incomplete.append(root)
                    continue
                date_str = _text(stamp[0])[:10]
                day = _published(date_str,'%Y-%m-%d')
                title = a.get('title').strip()
                if day > cutoff or not date_str.startswith(period):
                    continue
                code = match[1]
                if (identifier and code!=identifier) or not all(t in title.casefold() for t in terms):
                    continue
                href = urljoin(root,a.get('href'))
                results[href] = dict(identifier=code,section=section,title=title,published=date_str,
                                     source_url=href,directory_page=current,notice_type=source)
            if not count:
                incomplete.append(root)
        except (httpx.HTTPError, SourceFormatError, UnicodeError, ParserError):
            incomplete.append(root)
    paging.update(scope='One central and local directory page per request', incomplete_indexes=sorted(set(incomplete)),
                  directory_page=current, next_directory_page=current+1 if more else None)
    if len(results)!=1:
        if results:
            paging.update(next_step='Keep source and page, select one identifier and omit query for the original.')
            return 'catalog_only',list(results.values())
        if more:
            paging.update(next_step='当前目录页未匹配。检查标题里是否使用全名或缩写，可仅保留项目特征词。条件无误时用 next_directory_page 作为 page 并把 offset 设为 0。不能据此否定历史公告。')
        return ('directory_incomplete' if incomplete else 'no_match_in_latest_index'),[]
    item = next(iter(results.values()))
    paging.update(publication=item)
    doc = html.fromstring((await session.fetch(item['source_url'], max_bytes=4_000_000)).decode('utf-8-sig'))
    dates = doc.xpath('//meta[@name="PubDate"]/@content')
    titles = [_text(x) for x in doc.xpath('//h2')]
    if len(dates)!=1 or dates[0][:10]!=item['published'] or item['title'] not in titles:
        return 'publication_identity_conflict',[]
    bodies = doc.xpath('//div[contains(concat(" ",normalize-space(@class)," ")," vF_detail_content ")]')
    if len(bodies)!=1:
        raise SourceFormatError
    for node in bodies[0].xpath('.//style|.//script|.//noscript|.//template'):
        node.drop_tree()
    text = ' '.join(' '.join(bodies[0].itertext()).split())
    if len(text)<60:
        raise SourceFormatError
    item['publisher_timestamp']=dates[0]
    if source == 'ccgp_awards':
        item.update(_award_basis(item['title'], text))
    paging.update(original_characters=len(text))
    paging['claim_limits'] = ('按包号逐项引用原文。中标、招标、更正、终止是不同事件。未逐项列明的单价构成、'
                              '技术配置、采购方式及后续合同履行均为未知，不用行业惯例填空。')
    tables = []
    for table in bodies[0].xpath('.//table[not(ancestor::table)]'):
        rows = [[_text(c) for c in tr.xpath('./th|./td')] for tr in table.xpath('./tr|./tbody/tr|./thead/tr|./tfoot/tr')]
        if table.xpath('.//table|.//*[@rowspan>1 or @colspan>1]'):
            paging['table_layout_note'] = '原表有合并单元格或嵌套。按原始单元格顺序展示，不能按列号直接配对。'
        if rows and any(rows):
            tables.append(rows)
    if tables:
        paging.update(table_count=len(tables))
        if len(json.dumps(tables,ensure_ascii=False))<=3200:
            item = dict(item,table_rows=tables)
        else:
            paging.update(tables_require_original=True)
    return 'ok',[dict(item,original_body=text)]


async def public_series(session, source, identifier, query, period, paging, cutoff, *, page=None):
    _month(period)
    try:
        if source in PROCUREMENT:
            return await _procurement(session, source, identifier, query, period, paging, cutoff, page)
        if source == 'miso_queue':
            return await _queue(session, identifier, query, period, paging)
        if source == 'miso_notices':
            return await _notices(session, identifier, query, period, paging, cutoff)
        if source == 'nyfed_empire':
            return await _survey(session, identifier, query, period, paging)
        if source == 'nbs_releases':
            return await _releases(session, identifier, query, period, paging, cutoff)
        raise ValueError('Unknown public series')
    except (ParserError, csv.Error, UnicodeError, TypeError, AttributeError, KeyError) as exc:
        raise SourceFormatError from exc
