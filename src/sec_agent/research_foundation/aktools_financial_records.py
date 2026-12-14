"""Preserve the source roles of common AKTools financial records."""

from datetime import date
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import parse_qs, urlsplit

from .company_disclosures import cninfo_announcement_id


CNINFO_DISCLOSURES = 'stock_zh_a_disclosure_report_cninfo'
NAV = {'fund_open_fund_info_em', 'fund_etf_fund_info_em'}
BOND = {'bond_zh_hs_daily', 'bond_zh_hs_cov_daily'}

# Keyed by exchange and code so a ticker from another market cannot inherit
# these dates. Add a record from the manager's liquidation or exchange notice.
FUND_LIFECYCLE = {
    ('XSHG', '511280'): {
        'fund_code': '511280',
        'market': 'XSHG',
        'first_operating_date': '2018-05-03',
        'last_operating_date': '2021-08-03',
        'delisting_date': '2021-10-22',
        'source_url': 'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2021-09-14/511280_20210914_1_WGfAMpXe.pdf',
        'delisting_source_url': 'https://www.sse.com.cn/disclosure/announcement/listing/c/c_20211021_5611660.shtml',
    },
}


def fund_nav_scope(interface, parameters):
    """Classify an explicitly dated ETF NAV request using registered lifecycle evidence."""
    if interface != 'fund_etf_fund_info_em':
        return None
    lifecycle = FUND_LIFECYCLE.get(('XSHG', parameters.get('fund')))
    if not lifecycle:
        return None
    stamps = [parameters.get(field, '') for field in ('start_date', 'end_date')]
    if not all(re.fullmatch(r'\d{8}', stamp) for stamp in stamps):
        return None
    start, end = map(date.fromisoformat, stamps)
    if start > end:
        raise ValueError('Start date must be on or before end date.')
    first = date.fromisoformat(lifecycle['first_operating_date'])
    last = date.fromisoformat(lifecycle['last_operating_date'])
    lower, upper = max(start, first), min(end, last)
    record = {**lifecycle, 'record_role': 'fund_lifecycle',
              'requested_start_date': start.isoformat(), 'requested_end_date': end.isoformat()}
    if lower > upper:
        return record, None
    bounded = {**parameters, 'start_date': lower.strftime('%Y%m%d'), 'end_date': upper.strftime('%Y%m%d')}
    return record, bounded


def announcement_window(parameters):
    """An exact issuer and bounded filing days permit past CNINFO navigation."""
    if not re.fullmatch(r'\d{6}', parameters.get('symbol', '')):
        return None
    stamps = (parameters.get('start_date', ''), parameters.get('end_date', ''))
    if not all(re.fullmatch(r'\d{8}', stamp) for stamp in stamps):
        return None
    try:
        start, end = (date.fromisoformat(stamp) for stamp in stamps)
    except ValueError:
        return None
    return (start, end) if 0 <= (end - start).days <= 366 else None


def _day(value):
    if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|T| )', value):
        raise ValueError('Missing provider observation date')
    return date.fromisoformat(value[:10])


def _decimal(value):
    if value is None:
        return None
    try:
        numeric = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('Invalid provider numeric field') from exc
    if not numeric.is_finite() or abs(numeric.adjusted()) > 100:
        raise ValueError('Invalid provider numeric field')
    return format(numeric, 'f')


def _announcements(parameters, rows):
    code = parameters['symbol']
    window = announcement_window(parameters)
    if not window:
        return []
    output = []
    for row in rows:
        if str(row['代码']).zfill(6) != code:
            raise ValueError('CNINFO result issuer differs from request')
        stamp = _day(row['公告时间'])
        if not window[0] <= stamp <= window[1]:
            raise ValueError('CNINFO result date outside request')
        url = urlsplit(row['公告链接'])
        if (url.scheme not in {'http','https'} or url.netloc not in {'www.cninfo.com.cn','static.cninfo.com.cn'}
                or url.fragment or not row['公告标题']):
            raise ValueError('CNINFO original locator not verified')
        original_url = url._replace(scheme='https').geturl()
        announcement_id = cninfo_announcement_id(original_url)
        if url.netloc == 'www.cninfo.com.cn' and url.path == '/new/disclosure/detail':
            params = parse_qs(url.query, keep_blank_values=True)
            ids = params.get('announcementId', [])
            if (len(ids) != 1 or not re.fullmatch(r'\d{6,20}', ids[0])
                    or params.get('stockCode', [code]) != [code]
                    or params.get('announcementTime', [stamp.isoformat()]) != [stamp.isoformat()]):
                raise ValueError('CNINFO viewer identity differs from its directory record')
            announcement_id = ids[0]
        output.append({'issuer_code': code,'issuer_name': row.get('简称'),'market': parameters.get('market'),
                       'filing_date': stamp.isoformat(),'provider_filing_timestamp': row['公告时间'],
                       'document_title': row['公告标题'],'source_url': original_url,
                       'announcement_id': announcement_id,
                       'requested_category': parameters.get('category'),
                       'record_role': 'disclosure_locator'})
    return output


def normalized_aktools_records(interface, parameters, data):
    """Return structured aliases while leaving the authoritative vendor payload intact."""
    if interface not in {CNINFO_DISCLOSURES, *NAV, *BOND}:
        return None
    rows = data.get('rows') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    if interface == CNINFO_DISCLOSURES:
        return _announcements(parameters, rows) if announcement_window(parameters) else None
    code = parameters.get('fund' if interface == 'fund_etf_fund_info_em' else 'symbol')
    if interface in NAV:
        if (not code or not re.fullmatch(r'\d{6}', code) or
                interface == 'fund_open_fund_info_em' and parameters.get('indicator') != '单位净值走势'):
            return None
        return [{'fund_code': code,'observation_date': _day(row['净值日期']).isoformat(),
                 'record_role': 'fund_nav', 'unit_nav': _decimal(row['单位净值']),'unit':'per_share',
                 'daily_return_pct': _decimal(row.get('日增长率')), 'currency': None} for row in rows]
    if not code or not re.fullmatch(r'(?:sz|sh)\d{6}', code):
        return None
    return [{'security_code':code[2:], 'market': 'XSHG' if code.startswith('sh') else 'XSHE',
             'observation_date':_day(row['date']).isoformat(), 'record_role':'exchange_bond_daily_bar',
             **{field:_decimal(row[field]) for field in ('open','high','low','close','volume')},
             'currency':None,'volume_unit':None} for row in rows]
