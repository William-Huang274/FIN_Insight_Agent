"""Daily public closes and time-bound Federal Reserve H.10 observations."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Literal
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from langchain_core.tools import tool

from sec_agent.research_foundation.external_sources import ExternalSourceError, PublicURLGuard, StaticHTTPPageFetcher
from sec_agent.research_foundation.publication_metadata import explicit_day
from .conversation_agent import GrantedTool
from .market_prices import task_cutoff


_H10 = 'https://www.federalreserve.gov/releases/h10/'
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
# Preserve the published orientation. Asterisked rows are USD per foreign unit.
_H10_SYMBOLS = {
    'AUD/USD': ('*AUSTRALIA', 'DOLLAR'), 'USD/BRL': ('BRAZIL', 'REAL'),
    'USD/CAD': ('CANADA', 'DOLLAR'), 'USD/CNY': ('CHINA, P.R.', 'YUAN'),
    'USD/DKK': ('DENMARK', 'KRONE'), 'EUR/USD': ('*EMU MEMBERS', 'EURO'),
    'USD/HKD': ('HONG KONG', 'DOLLAR'), 'USD/INR': ('INDIA', 'RUPEE'),
    'USD/JPY': ('JAPAN', 'YEN'), 'USD/MYR': ('MALAYSIA', 'RINGGIT'),
    'USD/MXN': ('MEXICO', 'PESO'), 'NZD/USD': ('*NEW ZEALAND', 'DOLLAR'),
    'USD/NOK': ('NORWAY', 'KRONE'), 'USD/SGD': ('SINGAPORE', 'DOLLAR'),
    'USD/ZAR': ('SOUTH AFRICA', 'RAND'), 'USD/KRW': ('SOUTH KOREA', 'WON'),
    'USD/LKR': ('SRI LANKA', 'RUPEE'), 'USD/SEK': ('SWEDEN', 'KRONA'),
    'USD/CHF': ('SWITZERLAND', 'FRANC'), 'USD/TWD': ('TAIWAN', 'DOLLAR'),
    'USD/THB': ('THAILAND', 'BAHT'), 'GBP/USD': ('*UNITED KINGDOM', 'POUND'),
    'USD/VES': ('VENEZUELA', 'BOLIVAR'),
}


def _positive_decimal(value):
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise ValueError('invalid_daily_value')
    return str(number)


def h10_observations(html, release, symbol):
    soup = BeautifulSoup(html, 'html.parser')
    headlines = [node.get_text(' ', strip=True) for node in soup.select('.dates')
                 if node.get_text(' ', strip=True).startswith('Release Date:')]
    tables = soup.select('table.statistics')
    if len(headlines) != 1 or explicit_day(headlines[0].partition(':')[2]) != release or len(tables) != 1:
        raise ValueError('h10_release_identity_unconfirmed')
    rows = [[cell.get_text(' ', strip=True) for cell in row.find_all(['th', 'td'], recursive=False)]
            for row in tables[0].select('tr')]
    if not rows or rows[0][:2] != ['COUNTRY', 'CURRENCY']:
        raise ValueError('h10_table_unconfirmed')
    keys = rows[0][2:]
    country, currency_name = _H10_SYMBOLS[symbol]
    base, quote_currency = symbol.split('/')
    if country.startswith('*') and not re.search(
            r'\*\s*U\.S\. dollars per currency unit', ' '.join(soup.stripped_strings)):
        raise ValueError('h10_quote_direction_unconfirmed')
    observations = [row[2:] for row in rows if row[:2] == [country, currency_name]]
    if len(observations) != 1 or len(observations[0]) != len(keys) or not 1 <= len(keys) <= 7:
        raise ValueError('h10_series_unconfirmed')
    dates = []
    for label in keys:
        stamp = re.fullmatch(r'([A-Za-z]{3})\.?\s+(\d{1,2})', label)
        if not stamp:
            raise ValueError('h10_observation_date_unconfirmed')
        month = _MONTHS.index(stamp[1])+1
        year = release.year - (month > release.month)
        day = date(year, month, int(stamp[2]))
        if not 1 <= (release - day).days <= 21:
            raise ValueError('h10_observation_date_unconfirmed')
        dates.append(day)
    if dates != sorted(set(dates)):
        raise ValueError('duplicate_or_unordered_daily_observations')
    if symbol == 'USD/VES' and min(dates) < date(2021, 10, 1):
        raise ValueError('h10_bolivar_denomination_unverified')
    return [{'observation_date':day.isoformat(), 'value':_positive_decimal(value),
             'unit':f'{quote_currency} per {base}', 'published_on':release.isoformat()}
            for day, value in zip(dates, observations[0]) if value not in {'', '.', 'ND', 'N/A', '--'}]


def daily_closes(payload, symbol, start, end, current):
    chart = payload['chart']
    if chart.get('error') or len(chart.get('result') or []) != 1:
        raise ValueError('daily_provider_series_unavailable')
    result = chart['result'][0]
    meta = result['meta']
    if (meta.get('symbol', '').upper() != symbol or meta.get('dataGranularity') != '1d'
            or meta.get('instrumentType') not in {'MUTUALFUND', 'ETF', 'EQUITY'}
            or not re.fullmatch(r'[A-Z]{3}', meta.get('currency') or '')):
        raise ValueError('daily_provider_identity_or_interval_mismatch')
    zone = ZoneInfo(meta['exchangeTimezoneName'])
    latest = current.astimezone(zone).date()
    prices = result['indicators']['quote'][0]['close']
    stamps = result['timestamp']
    if len(prices) != len(stamps):
        raise ValueError('daily_provider_series_shape_mismatch')
    rows = {}
    for raw, price in zip(stamps, prices):
        day = datetime.fromtimestamp(raw, zone).date()
        if not start <= day <= end or day >= latest:
            continue
        if day in rows:
            raise ValueError('duplicate_daily_observation')
        rows[day] = None if price is None else {
            'observation_date':day.isoformat(), 'value':_positive_decimal(price),
            'unit':meta['currency'], 'published_on':None}
    return [value for _, value in sorted(rows.items()) if value is not None], {
        'exchange_timezone':zone.key, 'instrument_type':meta['instrumentType']}


def daily_close_query(query):
    """Translate only a single explicit security/date/close request."""
    if not re.search(r'\b(?:historical close|closing price|market close|close price|close on)\b|收[盘盤](?:价|價)?',
                     query, re.I):
        return None
    if re.search(r'(?<!未)(?:复权|復權)|净值|淨值|收益率|成交量|\b(?:nav|adjusted|yield|volume|comparison|compare)\b'
                 r'|https?://|\bsite:', query, re.I):
        return None
    found = re.findall(r'(?<!\d)(20\d{2})\s*[-年]\s*(\d{1,2})\s*[-月]\s*(\d{1,2})(?:\s*日)?(?!\d)', query)
    months = re.findall(r'\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(20\d{2})\b', query)
    try:
        days = {date(int(y), int(m), int(d)) for y, m, d in found}
        for month, day, year in months:
            for fmt in ('%B %d %Y', '%b %d %Y'):
                try:
                    days.add(datetime.strptime(f'{month} {day} {year}', fmt).date())
                    break
                except ValueError:
                    continue
            else:
                return None
    except ValueError:
        return None
    symbols = set(re.findall(r'(?<![A-Za-z0-9.])[A-Z][A-Z0-9.]{1,10}(?![A-Za-z0-9.])', query))
    symbols -= {'ETF', 'USD', 'US', 'NYSE', 'NASDAQ', 'NYSEARCA', 'CLOSE'}
    if len(symbols) != 1 or len(days) != 1:
        return None
    return symbols.pop(), days.pop()


def daily_market_tool(*, research_as_of=None, fetcher=None, clock=None):
    source = fetcher or StaticHTTPPageFetcher(guard=PublicURLGuard(), maximum_redirects=0,
        maximum_response_bytes=3_000_000, user_agent='Mozilla/5.0 FinSight public research reader')
    cutoff = task_cutoff(research_as_of)
    now = clock or (lambda: datetime.now(timezone.utc))

    @tool(response_format='content_and_artifact')
    async def read_daily_market_observations(
            source_kind: Literal['provider_daily_close', 'fed_h10'], symbol: str,
            start_date: date, end_date: date, release_date: date | None = None):
        """Read daily observations for an exact fund/equity ticker or H.10 pair.

        provider_daily_close returns the vendor close field, not manager NAV or a
        historical availability archive. fed_h10 uses EUR/USD, GBP/USD, AUD/USD,
        NZD/USD or USD/XXX (e.g. USD/CNY). Use the published direction.
        For H.10, provide an observation week or day. A unique eligible release
        is located automatically. For multiple versions use an exact release_date.
        Its daily values are New York noon buying rates;
        the observed date and official release date are separate.
        """
        symbol = symbol.strip().upper()
        body = {'source_kind':source_kind, 'symbol':symbol, 'start_date':start_date.isoformat(),
                'end_date':end_date.isoformat(), 'items':[]}
        if start_date > end_date or (end_date-start_date).days > 90:
            return _reply(body, 'invalid_date_window')
        current = now()
        latest = min(cutoff, current) if cutoff else current
        if end_date >= latest.date():
            return _reply(body, 'after_research_cutoff_or_incomplete_day')
        try:
            if source_kind == 'fed_h10':
                if symbol not in _H10_SYMBOLS:
                    body['release_archive'] = _H10 + 'default.htm'
                    body['supported_pairs'] = list(_H10_SYMBOLS)
                    body['next_step'] = 'Use a listed pair and a release_date. Never relabel a reciprocal.'
                    return _reply(body, 'require_supported_pair_and_exact_release_date')
                # A capture dated only to the day cannot establish an earlier
                # intraday release. A closed New York day is the safe bound.
                date_only_cutoff = research_as_of and ('T' not in research_as_of or
                    task_cutoff(research_as_of).time() == time.min)
                def eligible(day):
                    release_end = datetime.combine(day+timedelta(days=1), time.min,
                                                   ZoneInfo('America/New_York'))
                    return release_end <= current and (not cutoff or (
                        day < cutoff.date() if date_only_cutoff else release_end <= cutoff))

                if release_date is None:
                    monday = start_date - timedelta(days=start_date.weekday())
                    if (end_date - monday).days > 6:
                        body['next_step'] = 'Request one observation week at a time.'
                        return _reply(body, 'require_one_observation_week')
                    next_week = monday + timedelta(days=7)
                    if not eligible(next_week):
                        return _reply(body, 'release_after_research_cutoff_or_not_confirmed')
                    calendar_url = _H10 + 'releaseDates.json'
                    archive = await source.fetch(calendar_url, timeout_seconds=20)
                    if archive.final_url != calendar_url or not archive.html:
                        raise ValueError('h10_calendar_identity_unconfirmed')
                    dates = {datetime.strptime(token, '%Y%m%d').date()
                             for year in json.loads(archive.html) for month in year['Months']
                             for token in month['Dates'] if str(token)[:4] in
                             {str(next_week.year), str((next_week+timedelta(days=6)).year)}}
                    candidates = sorted(day for day in dates if 0 <= (day-next_week).days < 7 and eligible(day))
                    body.update(release_calendar=calendar_url,
                                release_candidates=[day.isoformat() for day in candidates])
                    if not candidates:
                        return _reply(body, 'no_eligible_release_confirmed')
                    if len(candidates) > 1:
                        body['next_step'] = 'Use an exact release_date. Compare versions before claiming a revision.'
                        return _reply(body, 'multiple_release_dates')
                    release_date = candidates[0]
                if not eligible(release_date):
                    return _reply(body, 'release_after_research_cutoff_or_not_confirmed')
                body['release_date'] = release_date.isoformat()
                url = _H10 + release_date.strftime('%Y%m%d') + '/'
                description = 'Federal Reserve H.10 New York noon buying rate'
            elif release_date is None and re.fullmatch(r'[A-Z0-9][A-Z0-9.\-]{0,18}', symbol):
                left = datetime.combine(start_date-timedelta(days=1), time.min, timezone.utc)
                right = datetime.combine(end_date+timedelta(days=2), time.min, timezone.utc)
                params = {
                    'period1':int(left.timestamp()), 'period2':int(min(right, current).timestamp()),
                    'interval':'1d', 'includePrePost':'false'}
                url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + quote(symbol, safe='') + '?' + urlencode(
                    sorted(params.items()))
                description = 'Yahoo Finance provider daily close; official NAV not verified'
            else:
                return _reply(body, 'invalid_symbol_or_release_date')
            page = await source.fetch(url, timeout_seconds=20)
            if page.final_url != url or not page.html:
                raise ValueError('daily_source_identity_unconfirmed')
            details = {}
            if source_kind == 'fed_h10':
                rows = [r for r in h10_observations(page.html, release_date, symbol)
                        if start_date.isoformat() <= r['observation_date'] <= end_date.isoformat()]
                availability = 'official_release_day_verified'
            else:
                rows, details = daily_closes(json.loads(page.html), symbol, start_date, end_date, latest)
                availability = 'historical_observation_from_current_response_publication_unverified'
        except ExternalSourceError as exc:
            body['code'] = exc.code
            return _reply(body, 'provider_unavailable')
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            body['code'] = str(exc)
            return _reply(body, 'source_identity_unconfirmed')
        body.update(source_url=page.final_url, availability=availability, observations=rows, **details)
        if rows:
            statement = json.dumps({'description':description, 'symbol':symbol, 'availability':availability,
                                    'observations':rows}, ensure_ascii=False, sort_keys=True)
            digest = sha256(statement.encode()).hexdigest()
            doc = 'WEB::DAILY::' + digest
            body['items'] = [dict(result_state='source_bound_passage', document_id=doc,
                passage_id=f'PASSAGE::{doc}::0::{digest[:16]}', passage=statement, content_sha256=digest,
                source_url=page.final_url, title=f'{description}: {symbol}',
                source_read_method=source_kind, source_role='external_public_source_unverified',
                writer_citable=True, numeric_fact_authority=False,
                source_locator={'source_url':page.final_url, 'document_id':doc,'content_sha256':digest,
                    'character_start':0,'character_end':len(statement),
                    'capture_receipt_digest':sha256(page.html.encode()).hexdigest()})]
        return _reply(body, 'ok' if rows else 'no_observation_in_requested_window')

    return GrantedTool(read_daily_market_observations, 'read', '日频收盘观测及 H.10 指定发布期汇率')


def _reply(body, status):
    body['status'] = status
    return json.dumps(body, ensure_ascii=False), body
