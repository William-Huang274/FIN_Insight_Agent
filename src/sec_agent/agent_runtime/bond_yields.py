"""Exact daily benchmark yield observations from FRED and ChinaBond."""
from csv import DictReader
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
import json
from typing import Literal
from urllib.parse import urlencode

from bs4 import BeautifulSoup
import httpx
from langchain_core.tools import tool

from sec_agent.research_foundation.external_sources import ExternalSourceError, PublicURLGuard, StaticHTTPPageFetcher
from .conversation_agent import GrantedTool
from .market_prices import task_cutoff


FRED = {'3m':'DGS3MO', '6m':'DGS6MO', '1y':'DGS1', '3y':'DGS3',
        '5y':'DGS5', '7y':'DGS7', '10y':'DGS10', '30y':'DGS30'}
TREASURY_TERMS = {**{f'{n}m':f'{n} Mo' for n in (1,2,3,4,6)}, '1.5m':'1.5 Month',
                  **{f'{n}y':f'{n} Yr' for n in (1,2,3,5,7,10,20,30)}}
CHINA = {'china_government':'中债国债收益率曲线',
         'china_aaa_bank':'中债商业银行普通债收益率曲线(AAA)',
         'china_aaa_notes':'中债中短期票据收益率曲线(AAA)'}
CHINA_TERMS = dict(zip(FRED, ('3 月', '6 月', '1 年', '3 年', '5 年', '7 年', '10 年', '30 年')))
LOCAL_TERMS = {'1y':'oneYear', '3y':'threeYear', '5y':'fiveYear', '7y':'sevenYear',
               '10y':'tenYear', '30y':'thirtyYear'}
POLICY_TERMS = {'1y','3y','5y','7y','10y'}
CDB_LABEL = '中债国开债收益率曲线（到期）'


def treasury_csv_url(year):
    return (f'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
            f'daily-treasury-rates.csv/{year}/all?field_tdr_date_value={year}'
            '&format=csv&page=_all&type=daily_treasury_yield_curve')


def observed_yield(text, *, curve, tenor, day, annual_csv=False):
    if curve == 'us_treasury' and annual_csv:
        series = TREASURY_TERMS[tenor]
        table = DictReader(StringIO(text.lstrip('\ufeff')))
        labels = table.fieldnames or []
        if labels[:1] != ['Date'] or len(labels) != len(set(labels)) or '10 Yr' not in labels:
            raise ValueError('bond_provider_series_mismatch')
        if series not in labels:
            raise ValueError('tenor_not_in_annual_table')
        rows = []
        for row in table:
            observed = datetime.strptime(row['Date'], '%m/%d/%Y').date().isoformat()
            if observed[:4] != day[:4] or None in row or row[series] is None:
                raise ValueError('bond_provider_year_or_columns_mismatch')
            if observed == day:
                rows.append(row[series])
    elif curve == 'us_treasury':
        series = FRED[tenor]
        table = DictReader(StringIO(text.lstrip('\ufeff')))
        if table.fieldnames != ['observation_date', series]:
            raise ValueError('bond_provider_series_mismatch')
        rows = [row[series] for row in table if row['observation_date'] == day]
    elif curve == 'china_local_government':
        data = json.loads(text)
        if data.get('flag') != '0' or not isinstance(data.get('heList'), list):
            raise ValueError('bond_provider_curve_unconfirmed')
        if any(row.get('workTime') != day for row in data['heList']):
            raise ValueError('bond_provider_day_mismatch')
        rows = [row[LOCAL_TERMS[tenor]] for row in data['heList']]
    elif curve == 'china_policy_bank_cdb':
        soup = BeautifulSoup(text, 'html.parser')
        dates = [soup.select('#'+key) for key in ('searchDate','dlDate')]
        if any(len(nodes) != 1 or nodes[0].get('value') != day for nodes in dates):
            raise ValueError('bond_provider_day_mismatch')
        keys = ['曲线名称','关键期限(年)','查询日收益率(%)']
        headers = [row for row in soup.find_all('tr')
                   if [cell.get_text(strip=True) for cell in row.find_all(['th','td'],recursive=False)][:3] == keys]
        if len(headers) != 1:
            raise ValueError('bond_provider_curve_unconfirmed')
        data = [[cell.get_text(strip=True) for cell in row.find_all(['td','th'],recursive=False)]
                for row in headers[0].find_parent('table').find_all('tr')[1:]]
        if not data or len(data[0]) != 8 or data[0][0] != CDB_LABEL or any(len(row) != 7 for row in data[1:]):
            raise ValueError('bond_provider_curve_unconfirmed')
        rows = [row[1] for row in (data[0][1:], *data[1:]) if row[0] == tenor[:-1]]
    else:
        soup = BeautifulSoup(text, 'html.parser')
        table = next((candidate for candidate in soup.find_all('table')
                      if candidate.find('th') and candidate.find('th').get_text(strip=True) == f'{day}(%)'), None)
        if table is None:
            raise ValueError('bond_provider_day_mismatch')
        columns = [cell.get_text(' ',strip=True) for cell in table.find('tr').find_all('th')]
        if columns.count(CHINA_TERMS[tenor]) != 1:
            raise ValueError('bond_provider_tenor_mismatch')
        column = columns.index(CHINA_TERMS[tenor])
        rows = [cells[column] for row in table.find_all('tr')[1:]
                if (cells := [cell.get_text(' ',strip=True) for cell in row.find_all(['td','th'],recursive=False)])
                and cells[0] == CHINA[curve] and len(cells) == len(columns)]
    if len(rows) > 1:
        raise ValueError('bond_provider_observation_ambiguous')
    if not rows or rows[0].strip() in {'', '.', '--', 'N/A'}:
        return None
    value = rows[0].strip()
    if not Decimal(value).is_finite():
        raise ValueError('bond_provider_yield_invalid')
    return value


def bond_yield_tool(*, research_as_of=None, fetcher=None):
    source = fetcher or StaticHTTPPageFetcher(guard=PublicURLGuard(), maximum_redirects=0,
        maximum_response_bytes=500_000, user_agent=f'python-httpx/{httpx.__version__}')
    cutoff = task_cutoff(research_as_of)

    @tool(response_format='content_and_artifact')
    async def read_bond_yield(curve: Literal['us_treasury','china_government','china_aaa_bank','china_aaa_notes',
                                             'china_local_government','china_policy_bank_cdb'],
                              observation_date: date,
                              tenor: Literal['1m','1.5m','2m','3m','4m','6m','1y','2y','3y','5y','7y','10y','20y','30y']):
        """Read one explicitly dated official benchmark yield percentage.

        US Treasury and FRED provide daily yields. 1m, 1.5m, 2m, 4m, 2y and 20y
        are US only. Not every tenor exists in historical releases. ChinaBond
        publishes government, local government, CDB, AAA ordinary bank bond
        and AAA short/medium note curves. The CDB route covers the date displayed
        on the current publisher page. Use an exact observation date and tenor. This curve
        observation is neither an individual bond trade, auction, nor live quote.
        Empty dates are kept empty. No automatic previous trading day selection.
        """
        day = observation_date.isoformat()
        request = {'curve':curve, 'observation_date':day, 'tenor':tenor}
        if cutoff and observation_date >= cutoff.date():
            body = {'status':'after_research_cutoff','request':request,'items':[]}
            return json.dumps(body), body
        if ((curve != 'us_treasury' and tenor not in CHINA_TERMS)
                or (curve == 'china_local_government' and tenor not in LOCAL_TERMS)
                or (curve == 'china_policy_bank_cdb' and tenor not in POLICY_TERMS)):
            body = {'status':'tenor_not_supported_for_curve','request':request,'items':[]}
            return json.dumps(body), body
        annual = curve == 'us_treasury' and tenor not in FRED
        if annual:
            url = treasury_csv_url(observation_date.year)
            provider, currency = 'U.S. Treasury daily par yield curve', 'USD'
        elif curve == 'us_treasury':
            url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?' + urlencode(
                {'id':FRED[tenor], 'cosd':day, 'coed':day})
            provider, currency = 'FRED / U.S. Treasury', 'USD'
        elif curve == 'china_local_government':
            url = 'https://yield.chinabond.com.cn/cbweb-czb-web/czb/historyQuery?' + urlencode(
                {'startDate':day,'endDate':day,'gjqx':tenor[:-1],'locale':'cn_ZH','qxmc':'2'})
            provider, currency = 'MOF / ChinaBond', 'CNY'
        elif curve == 'china_policy_bank_cdb':
            url = 'https://yield.chinabond.com.cn/gkh/yield'
            provider, currency = 'CDB / ChinaBond', 'CNY'
        else:
            url = 'https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/queryGjqxInfo?' + urlencode(
                {'workTime':day, 'locale':'zh_CN'})
            provider, currency = 'ChinaBond', 'CNY'
        body = {'request':request,'source_url':url,'provider':provider,'currency':currency,
                'observation_kind':'benchmark_yield_curve','unit':'percent','items':[]}
        try:
            try:
                captured = await source.fetch(url, timeout_seconds=18)
            except ExternalSourceError as error:
                if curve != 'us_treasury' or annual:
                    raise
                annual = True
                body['initial_attempt'] = {'source_url':url, 'code':error.code}
                url = treasury_csv_url(observation_date.year)
                provider = 'U.S. Treasury daily par yield curve'
                body.update(source_url=url, provider=provider)
                captured = await source.fetch(url, timeout_seconds=18)
            if annual and captured.final_url != url:
                raise ValueError('bond_provider_series_mismatch')
            value = observed_yield(captured.html, curve=curve, tenor=tenor, day=day, annual_csv=annual)
        except ExternalSourceError as exc:
            body.update(status='provider_unavailable', code=exc.code)
        except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
            body.update(status='tenor_not_in_annual_table' if str(exc)=='tenor_not_in_annual_table'
                        else 'source_identity_unconfirmed', code=str(exc))
        else:
            body.update(status='ok' if value is not None else 'no_observation_on_requested_day',
                yield_pct=value, observation_date=day, tenor=tenor,
                source_payload_sha256=sha256(captured.html.encode()).hexdigest(),
                availability='current publisher snapshot for requested observation day')
            if value is not None:
                statement = json.dumps({**request,'yield_pct':value,'unit':'percent',
                                        'provider':provider,'currency':currency},ensure_ascii=False,sort_keys=True)
                digest = sha256(statement.encode()).hexdigest()
                doc = 'WEB::BOND::' + digest
                body['items'] = [dict(result_state='source_bound_passage', document_id=doc,
                    passage_id=f'PASSAGE::{doc}::0::{digest[:16]}', passage=statement, content_sha256=digest,
                    source_url=captured.final_url, title=f'{provider} {curve} {tenor} {day}',
                    source_role='external_public_source_unverified', source_read_method='official_bond_curve_observation',
                    writer_citable=True, numeric_fact_authority=False,
                    source_locator={'source_url':captured.final_url,'document_id':doc,'content_sha256':digest,
                      'character_start':0,'character_end':len(statement),'capture_receipt_digest':body['source_payload_sha256']})]
        return json.dumps(body,ensure_ascii=False), body

    return GrantedTool(read_bond_yield, 'read', '指定观察日的公开基准收益率曲线')
