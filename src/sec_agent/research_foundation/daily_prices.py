"""Unadjusted daily OHLC only. Never substitute turnover, NAV or intraday quotes."""
import asyncio
from datetime import datetime, timedelta, timezone
from math import isfinite
import re


def _routes(market, symbol, window):
    if market == 'CN_A' and re.fullmatch(r'sh6\d{5}|sz[03]\d{5}', symbol):
        return [('stock_zh_a_hist', dict(symbol=symbol[2:], period='daily', adjust='', **window)),
                ('stock_zh_a_hist_tx', dict(symbol=symbol, adjust='', **window))]
    if market == 'CN_ETF' and re.fullmatch(r'sh5\d{5}|sz1[56]\d{4}', symbol):
        return [('fund_etf_hist_em', dict(symbol=symbol[2:], period='daily', adjust='', **window)),
                ('fund_etf_hist_sina', dict(symbol=symbol))]
    if market == 'HK' and re.fullmatch(r'[0-9]{5}', symbol):
        return [('stock_hk_hist', dict(symbol=symbol, period='daily', adjust='', **window)),
                ('stock_hk_daily', dict(symbol=symbol, adjust=''))]
    if market == 'US' and re.fullmatch(r'[A-Z]{1,6}', symbol):
        return [('stock_us_daily', dict(symbol=symbol, adjust=''))]
    raise ValueError('Use an exchange-qualified symbol matching the selected market')


def _normalize(payload, name, symbol, start, end, offset, *, calendar=False):
    if not isinstance(payload, dict) or payload.get('name') != name:
        raise ValueError
    raw = payload['rows']
    total = payload['total_rows']
    if type(total) is not int or total < 0:
        raise ValueError
    base = max(0,total+offset) if offset<0 else offset
    if (not isinstance(raw, list)
            or len(raw) != min(total-base, 1000) or payload.get('returned_rows',len(raw)) != len(raw)
            or payload.get('offset',base) != base):
        raise ValueError
    rows, dates = [], []
    for item in raw:
        raw_day = item.get('trade_date') if name=='tool_trade_date_hist_sina' else item.get('日期', item.get('date'))
        day = datetime.strptime(str(raw_day)[:10], '%Y-%m-%d').date()
        dates.append(day)
        if not start <= day <= end:
            continue
        for key in ('股票代码', '基金代码', '证券代码', 'symbol'):
            if key in item and str(item[key]) not in (symbol, symbol.removeprefix('sh').removeprefix('sz')):
                raise ValueError
        bar = {'date':day.isoformat()}
        if calendar:
            rows.append(bar)
            continue
        for field, cn in [('open','开盘'),('high','最高'),('low','最低'),('close','收盘')]:
            value = item.get(field, item.get(cn))
            if isinstance(value, bool) or not isfinite(float(value)) or float(value) <= 0:
                raise ValueError
            bar[field] = float(value)
        if not all(bar['low'] <= bar[k] <= bar['high'] for k in ('open','close')):
            raise ValueError
        rows.append(bar)
    if len(set(dates)) != len(dates) or dates != sorted(dates):
        raise ValueError
    if dates and base and start < dates[0]:
        return [], 'earlier', base
    if dates and base+len(dates)<total and end > dates[-1]:
        return [], 'later', base
    if calendar and (not dates or dates[-1]<end or dates[0]>start):
        return [], 'reference_span_unconfirmed', base
    return rows, 'ok' if rows else 'no_matching_returned_record', base


async def _window(client, args, symbol, start, end, attempt, *, calendar=False):
    # Overlap the binary search by the longest permissible interval.
    # Only emit one whole window, never a union across changing captures.
    lower, upper, total = 0, None, None
    for n in range(6):
        attempt['requests'] = n+1
        result = await client.call_tool('get_data', args.copy())
        if result.is_error:
            msg = ' '.join(getattr(b,'text','') for b in result.content)
            return [], 'rate_limited' if any(t in msg for t in ('限流','访问频率','429')) else 'provider_error'
        table = result.structured_content
        if isinstance(table,dict) and set(table)=={'result'}:
            table = table['result']
        rows,status,base = _normalize(table,args['name'],symbol,start,end,args['offset'],calendar=calendar)
        if total is not None and total != table['total_rows']:
            return [], 'snapshot_changed'
        total = table['total_rows']
        if status not in ('earlier','later'):
            attempt['window_start'] = base
            return rows,status
        if upper is None:
            upper = total-1000
        if status == 'earlier':
            upper = base-1
        else:
            lower = base+1
        if upper < lower:
            break
        if upper-lower < 900:
            args['offset'] = lower if status=='earlier' else upper
        else:
            args['offset'] = (lower+upper)//2
    return [], 'outside_provider_window'


_DAY_REFERENCES = {
    'CN_A': ('tool_trade_date_hist_sina', {}, 'vendor_calendar'),
    'CN_ETF': ('tool_trade_date_hist_sina', {}, 'vendor_calendar'),
    'HK': ('stock_hk_index_daily_sina', {'symbol':'HSI'}, 'index_trading_dates'),
    'US': ('index_us_stock_sina', {'symbol':'.INX'}, 'index_trading_dates'),
}


async def _coverage(client, market, start, end, days, cache):
    """Use a reference only to diagnose missing days. Never invent a price or a holiday."""
    name, args, kind = _DAY_REFERENCES[market]
    key = (name, start, end)
    if key not in cache:
        attempt = {}
        try:
            async with asyncio.timeout(8):
                dates, status = await _window(
                    client, dict(name=name, params=args, offset=-1000, max_rows=1000),
                    args.get('symbol',''), start, end, attempt, calendar=True)
        except Exception as exc:
            # Reference transport/schema failures must not destroy a good price response.
            dates, status = [], type(exc).__name__
        if status not in ('ok','no_matching_returned_record'):
            return dict(source=name, status='reference_unverified', cause=status)
        if len(cache)>=8:
            cache.pop(next(iter(cache)))
        cache[key] = frozenset(r['date'] for r in dates)
    reference = cache[key]
    missing = sorted(reference-days)
    extra = sorted(days-reference)
    status = ('reference_conflict' if extra else 'missing_observations' if missing
              else 'no_reference_sessions' if not reference else 'matches_reference')
    return dict(source=name, basis=kind, status=status, reference_days=len(reference),
                missing_dates=missing, unexpected_dates=extra)


def _guard_changes(receipt, rows):
    # A discontinuity can also be an actual move. Only flag comparisons, never repair prices.
    flags = [b['date'] for a,b in zip(rows,rows[1:])
             if abs(b['open']/a['close']-1) >= 0.40]
    if flags:
        receipt.update(check_corporate_actions_before_return=flags,
                       comparison_note='Large gap from preceding close to next open. Verify splits and other corporate actions before calculating a return. The price gap does not identify its cause.')



async def _explain_listing(client, symbol, days, check):
    """Classify pre-listing dates only with a matching CNINFO IPO record."""
    missing = check.get('missing_dates') or []
    if not missing or (days and min(days) <= missing[0]):
        return check
    name = 'stock_ipo_summary_cninfo'
    args = dict(name=name, params={'symbol':symbol[2:]}, offset=0, max_rows=2)
    try:
        async with asyncio.timeout(6):
            response = await client.call_tool('get_data', args)
        if response.is_error:
            return check
        table = response.structured_content
        if isinstance(table,dict) and set(table)=={'result'}:
            table = table['result']
        if table['name']!=name or table.get('total_rows')!=1 or table.get('offset',0)!=0:
            return check
        [record] = table['rows']
        if str(record['股票代码']) != symbol[2:]:
            return check
        listed = datetime.strptime(str(record['上市日期'])[:10],'%Y-%m-%d').date().isoformat()
    except Exception:
        return check
    if days and min(days)<listed:
        return dict(check, status='listing_date_conflict')
    before = [d for d in missing if d<listed]
    if not before:
        return check
    remaining = [d for d in missing if d>=listed]
    status = 'matches_listed_sessions' if days else 'before_listing'
    return dict(check, listing_date=listed, listing_source=name, before_listing=before,
                missing_dates=remaining, status='missing_observations' if remaining else status)


async def daily_prices(client, market, params, cooldown, now, *, reference_cache=None):
    """Try one independent reader on primary failure. Never splice two price series."""
    if set(params) != {'symbol','start_date','end_date'}:
        raise ValueError('Supply only symbol, start_date and end_date for unadjusted prices')
    symbol = params['symbol']
    window = {key:params[key] for key in ('start_date','end_date')}
    if not all(re.fullmatch(r'[0-9]{8}', d) for d in window.values()):
        raise ValueError('Use YYYYMMDD')
    start, end = (datetime.strptime(d, '%Y%m%d').date() for d in window.values())
    if not 0 <= (end-start).days <= 90 or end >= datetime.now(timezone.utc).date():
        raise ValueError('Choose an ordered interval up to 91 calendar days')
    attempts = []
    receipt = dict(market=market, symbol=symbol, adjustment='none', frequency='daily',
                   window=window, attempts=attempts, fields='open high low close',
                   scope='Vendor observations only. Missing days are not confirmed trading holidays.')
    routes = _routes(market,symbol,window)
    if market=='CN_ETF':
        from .aktools_financial_records import FUND_LIFECYCLE
        venue='XSHG' if symbol.startswith('sh') else 'XSHE'
        life=FUND_LIFECYCLE.get((venue,symbol[2:]))
        if life and start.isoformat() >= life['delisting_date']:
            return dict(receipt,status='outside_listing_period',provider_called=False,
                        fund_lifecycle=life,items=[],returned_rows=0)
    weekdays = {(start+timedelta(days=k)).isoformat() for k in range((end-start).days+1)
                if (start+timedelta(days=k)).weekday()<5}
    if reference_cache is None:
        reference_cache = {}
    chosen = None
    for name, values in routes:
        primary = 'period' in values
        attempt = dict(interface=name, dispatched=False)
        attempts.append(attempt)
        if primary and cooldown.get('until',0) > now():
            attempt.update(status='cooldown')
            continue
        attempt['dispatched'] = True
        args = dict(name=name, params=values, max_rows=1000,
                    offset=0 if 'start_date' in values else -1000)
        try:
            rows, status = await _window(client, args, symbol, start, end, attempt)
            if primary and status=='rate_limited':
                cooldown['until'] = now()+300
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            attempt.update(status='provider_response_invalid')
            continue
        attempt.update(status=status)
        if status not in ('ok','no_matching_returned_record'):
            continue
        days = {r['date'] for r in rows}
        check = dict(status='all_weekdays_observed')
        if days != weekdays or not days:
            check = await _coverage(client, market, start, end, days, reference_cache)
            if market=='CN_A' and check['status']=='missing_observations':
                check = await _explain_listing(client, symbol, days, check)
        attempt['date_check'] = check['status']
        if not rows:
            if chosen is None:
                receipt['coverage'] = check
            if check['status'] in ('no_reference_sessions','before_listing'):
                break
            continue
        if chosen:
            old = {r['date']:r for r in chosen[1]}
            if any(old[r['date']]!=r for r in rows if r['date'] in old):
                receipt['overlap_disagrees'] = True
                break
            if not days > old.keys():
                break
        chosen = name,rows,check
        if check['status']!='missing_observations':
            break
    if chosen:
        name,rows,check = chosen
        _guard_changes(receipt,rows)
        status = 'ok' if check['status'] in ('all_weekdays_observed','matches_reference','matches_listed_sessions') else 'coverage_unconfirmed'
        if check['status']=='missing_observations':
            status = 'partial_observations'
        receipt.update(status=status, interface=name, returned_rows=len(rows), items=rows,
                       fallback_used=name!=routes[0][0],first=rows[0]['date'],last=rows[-1]['date'],coverage=check)
        return receipt
    receipt.update(status='daily_prices_unconfirmed', items=[], returned_rows=0,
                   next_step='Check the trading dates, instrument identity and provider window. Do not infer zero.')
    reason = receipt.get('coverage',{}).get('status')
    if reason=='no_reference_sessions':
        receipt.update(status=reason, next_step='No reference sessions in this interval. Do not infer a security suspension or zero price. Verify holiday status with the venue calendar.')
    elif reason=='before_listing':
        receipt.update(status='outside_listing_period', next_step='The requested reference dates precede the reported IPO listing date.')
    return receipt
