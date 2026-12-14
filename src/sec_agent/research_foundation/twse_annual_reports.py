"""Resolve historical shareholder annual reports through the official MOPS directory."""

from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup


MOPS_ARCHIVE = 'https://doc.twse.com.tw/server-java/t57sb01'
_FILE_CALL = re.compile(r'javascript:readfile2?\("F","([0-9]{4,6})","([A-Za-z0-9_]+\.pdf)"\);')
_DATE = re.compile(r'(\d{2,3})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})')


class MopsResponseError(RuntimeError):
    """MOPS did not return identifiable records or a matching download."""


def annual_report_rows(raw, code, year, cutoff):
    soup = BeautifulSoup(raw, 'html.parser', from_encoding='big5')
    headings = ('證券代號', '資料年度', '電子檔案', '上傳日期')
    tables = [table for table in soup.find_all('table')
              if (first := table.find('tr')) and
              all(label in first.get_text(' ', strip=True) for label in headings)]
    if not tables:
        if soup.find('form', action='/server-java/t57sb01') and any(
                note in soup.get_text(strip=True) for note in ('查無資料', '無符合', '查無符合')):
            return []
        raise MopsResponseError('Official annual-report table not recognised')

    items = []
    for row in tables[0].find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) < 10:
            continue
        values = [cell.get_text(' ', strip=True) for cell in cells]
        if values[0] != code or values[1] != f'{year-1911} 年' or '股東會年報' not in values[5]:
            continue
        anchor = cells[7].find('a', href=True)
        file = _FILE_CALL.fullmatch(anchor['href']) if anchor else None
        timestamp = _DATE.fullmatch(values[9])
        if (not file or file[1] != code or file[2] != values[7] or not timestamp or
                not re.fullmatch(rf'{year}_{code}_\d{{8}}F(?:04|E4|11|E6)\.pdf', file[2])):
            raise MopsResponseError('Official annual-report identity could not be bound')
        revised = file[2].endswith(('F11.pdf', 'FE6.pdf'))
        english = file[2].endswith(('FE4.pdf', 'FE6.pdf'))
        if revised != ('股東會後修訂本' in values[5]) or english != ('英文版' in values[5]):
            raise MopsResponseError('Report version or language conflicts with the official label')
        y, month, day, hour, minute, second = map(int, timestamp.groups())
        try:
            uploaded = datetime(y+1911, month, day, hour, minute, second,
                                tzinfo=timezone(timedelta(hours=8)))
        except ValueError as exc:
            raise MopsResponseError('Official upload date is invalid') from exc
        if uploaded.date() > cutoff:
            continue
        items.append({'market': 'TWSE_MOPS', 'issuer_code': code, 'report_year': year,
                      'document_type':'shareholder_annual_report', 'official_label': values[5],
                      'language': 'en' if english else 'zh',
                      'edition': 'post_meeting_revision' if revised else 'meeting_edition',
                      'published_at': uploaded.isoformat(), 'filename': file[2],
                      'retained_note': values[6] or None})
    return items


def pdf_download_url(raw, filename):
    soup = BeautifulSoup(raw, 'html.parser', from_encoding='big5')
    pattern = re.compile(rf'/pdf/{re.escape(filename.removesuffix(".pdf"))}_\d{{8}}_\d{{6}}\.pdf')
    paths = {a['href'] for a in soup.find_all('a', href=True) if pattern.fullmatch(a['href'])}
    if len(paths) != 1:
        raise MopsResponseError('Official one-file download could not be matched')
    return urljoin(MOPS_ARCHIVE, paths.pop())


async def read_mops_annual_reports(session, identifier, query, period, cutoff, limit, *, offset=0, paging=None):
    if (not re.fullmatch(r'[0-9]{4,6}', identifier) or not re.fullmatch(r'(?:19|20)\d{2}', period)
            or int(period) < 1990 or query not in ('', 'zh', 'en')):
        raise ValueError('Provide exact TWSE issuer code, Gregorian report year and optional zh/en')
    year = int(period)
    if date(year, 1, 1) > cutoff:
        return 'after_research_cutoff', []
    versions = {}
    for meeting_year in (year + 1, year):
        if meeting_year > cutoff.year:
            continue
        params = {'step': 1, 'co_id': identifier, 'year': meeting_year - 1911, 'mtype': 'F'}
        candidates = annual_report_rows(await session.fetch(MOPS_ARCHIVE, params=params), identifier, year, cutoff)
        for row in candidates:
            if not query or row['language'] == query:
                versions[row['filename'], row['published_at']] = {**row, 'meeting_year': meeting_year,
                    'directory_url': MOPS_ARCHIVE + '?' + urlencode(params)}
        if versions:
            break
    results = []
    ordered = sorted(versions.values(), key=lambda item: (item['published_at'], item['filename']), reverse=True)
    if paging is not None:
        paging.update(total_matches=len(ordered),offset=offset,
                      next_offset=offset+limit if offset+limit<len(ordered) else None)
    if offset and offset >= len(ordered):
        return 'offset_out_of_range', []
    for row in ordered[offset:offset+limit]:
        params = {'step': 9, 'kind': 'F', 'co_id': identifier, 'filename': row['filename']}
        download = await session.fetch(MOPS_ARCHIVE, params=params)
        url = pdf_download_url(download, row['filename'])
        results.append({**row, 'source_url': url,
                        'download_request_url': MOPS_ARCHIVE + '?' + urlencode(params),
                        'temporary_pdf_url': True})
    return ('ok' if results else 'no_matching_returned_record'), results
