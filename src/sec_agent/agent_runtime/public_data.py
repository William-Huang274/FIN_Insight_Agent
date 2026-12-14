"""Read-only AKTools MCP bridge; no FIN-owned financial website scrapers."""
import asyncio
from hashlib import sha256
from datetime import date, datetime, timezone
import json
import os
import re
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from langchain_core.tools import tool
from sec_agent.research_foundation.aktools_financial_records import (
    CNINFO_DISCLOSURES, announcement_window, fund_nav_scope, normalized_aktools_records,
)
from .conversation_agent import GrantedTool
from sec_agent.research_foundation.daily_prices import daily_prices
from sec_agent.research_foundation.cninfo_codes import current_disclosures


_CONTROL = frozenset({'get_token','set_token','get_proxies','set_proxies','get_timeout','set_timeout','pro_api'})
_PRIVATE = frozenset({'token','api_key','cookie','proxies','password','authorization','headers','secret'})
_DAILY_FUTURES = {f'futures_daily_{venue}' for venue in ('shfe','dce','czce','gfex','ine','cffex')}
_DAILY_FUTURES.add('futures_hist_daily_cffex')


def _contract_rows(table, interface, day, contract):
    """Single-day exchange tables only. Never substitute a continuous series."""
    rows=table.get('rows')
    if (table.get('offset')!=0 or not isinstance(rows,list) or table.get('name')!=interface
            or table.get('total_rows')!=len(rows) or table.get('returned_rows')!=len(rows)):
        raise ValueError('incomplete_exchange_table')
    matches=[]
    for row in rows:
        if not isinstance(row,dict) or str(row.get('date','')).replace('-','')!=day:
            raise ValueError('unverified_exchange_date')
        if str(row.get('symbol','')).strip().upper()==contract:
            matches.append(row)
    if len(matches)>1:
        raise ValueError('ambiguous_contract')
    return {**table,'rows':matches,'total_rows':len(matches),'returned_rows':len(matches)}


def interface_scope(spec):
    """Derive discovery hints only from the installed provider's declaration."""
    name = spec['name']
    params = {p['name'] for p in spec.get('params', [])}
    if name in _CONTROL:
        role = 'configuration_only'
    elif name in {'search','list_categories','interface_info'}:
        role = 'catalog_only'
    else:
        role = 'data_candidate'
    if {'start_date','end_date'} <= params or {'start_day','end_day'} <= params:
        time_filter = 'date_range'
    elif params & {'date','trade_date','year'}:
        time_filter = 'date_or_year'
    elif 'period' in params:
        time_filter = 'period_parameter_check_meaning'
    else:
        time_filter = 'no_standard_date_parameter'
    return dict(role=role, time_filter=time_filter, provider_group=name.split('_')[0],
                access_parameter_present=bool(params & _PRIVATE),
                columns_documented=bool(spec.get('outputs')), historical_coverage_verified=False)


def _page(data, name, offset, limit, *, requested_start):
    if not isinstance(data,dict) or not isinstance(data.get('rows'),list):
        raise ValueError('missing_rows')
    rows = data['rows']
    total = data.get('total_rows')
    start = data.get('offset', requested_start)
    if (data.get('name',name)!=name or any(not isinstance(row,dict) for row in rows)
            or type(start) is not int or start<0 or data.get('returned_rows',len(rows))!=len(rows)
            or (total is not None and (type(total) is not int or total<0 or start+len(rows)>total
                                        or start!=min(total,requested_start)))):
        raise ValueError('invalid_metadata')
    if total is None and (data.get('truncated') or len(rows)>=limit or offset):
        raise ValueError('missing_count')
    local = max(0,offset-start)
    selected = rows[local:local+limit]
    end=offset+len(selected)
    if total is not None and end<total and not selected:
        raise ValueError('missing_page')
    result = {k:v for k,v in data.items() if k!='csv_url'}
    result.update(rows=selected,offset=offset,returned_rows=len(selected),
                  truncated=total>len(selected) if total is not None else None,
                  next_offset=end if total is not None and end<total else None)
    return result


async def _complete_menu(client, query, menu):
    """Reconcile MCP's ranked prefix with the native AKShare search interface."""
    if not isinstance(menu, dict) or not isinstance(menu.get('items'), list):
        return menu
    prefix, total = menu['items'], menu.get('total')
    if type(total) is not int or not 0 < len(prefix) < total <= 1000 or not query.strip():
        return menu
    try:
        response = await client.call_tool('get_data', {'name':'search',
            'params':{'query':query, 'limit':'1000'}, 'offset':0, 'max_rows':total})
        if response.is_error:
            return menu
        table = response.structured_content
        if isinstance(table,dict) and set(table)=={'result'}:
            table=table['result']
        rows=table['rows']
        if (table['name']!='search' or table['offset']!=0 or table['total_rows']!=total
                or table['truncated'] or not isinstance(rows,list) or len(rows)!=total):
            return menu
        names = [row['接口名'] for row in rows]
        if (any(not isinstance(name,str) or not name.isidentifier() for name in names)
                or len(set(names))!=total or names[:len(prefix)]!=[r['name'] for r in prefix]):
            return menu
        more = [{'name':row['接口名'], 'title':row.get('描述'), 'category':row.get('类目'),
                 'source':None} for row in rows[len(prefix):]]
        return {**menu, 'items':prefix+more, 'supplement':'akshare.search',
                'next_step':'Use describe to verify parameters and source before data access.'}
    except Exception:
        # Failure of the optional menu extension must not discard valid hits.
        return menu


def public_data_tool(*, research_as_of=None, endpoint=None, client_factory=None, original_reader=None):
    endpoint = endpoint or os.environ.get('FIN_AKTOOLS_MCP_URL', '')
    if not endpoint and not client_factory:
        return None
    parsed = urlsplit(endpoint)
    if not client_factory and (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.query):
        raise ValueError('aktools_endpoint_invalid')

    menus = {}
    tables = {}
    cooldown = {}
    reference_cache = {}
    directory = {}

    @tool(response_format='content_and_artifact')
    async def query_public_data(operation: Literal['search', 'describe', 'data', 'daily_prices'],
                                query: str = '', interface: str = '',
                                parameters: dict[str, str] | None = None,
                                offset: int = 0, limit: int = 20, contract: str = ''):
        """Discover and call maintained AKShare interfaces through AKTools MCP.
        daily_prices: unadjusted daily OHLC only. interface=CN_A, CN_ETF, HK or US.
        parameters: symbol (sh/sz + six digits, HK five digits or US ticker),
        start_date and end_date YYYYMMDD, up to 91 days. Returns all observed bars;
        one alternate on vendor errors except US. No adjusted prices, NAV or volume.
        Inspect coverage before interpreting missing dates. Index days cannot prove
        trading suspensions. Check corporate actions before comparing raw prices.
        A股公告按证券代码查: operation=data, interface=stock_zh_a_disclosure_report_cninfo,
        parameters={symbol:六位代码,market:沪深京,category:年报或半年报或一季报,start_date:YYYYMMDD,end_date:YYYYMMDD}。
        日期指公告日，年报一般查下一年。保留原件证券代码。search 只查接口名称。
        search: Chinese/English keywords such as 东方财富 新闻 or 同花顺 主营.
        Keep the query and follow next_offset. For upstream_truncated, narrow the keyword.
        describe: exact returned interface name, to read its parameters, source,
        units and coverage. data: that name and documented string parameters.
        Follow next_offset with unchanged parameters. A new capture beyond a
        saved window must be checked before combining rows. Never send credentials.
        For current data only, offset=-N requests the last N rows (up to 1000).
        Check observed_dates and ordering. The last row need not be the latest.
        For a specific Chinese futures contract use futures_daily_<exchange>,
        parameters.date=YYYYMMDD and contract=exact delivery code. Read settle,
        not close, pre_settle or the futures_settle_* margin and fee schedules.
        Returned tables are current vendor responses, not archived financial
        disclosures. With an exact market code and bounded dates, CNINFO can
        return dated original disclosure locators for historical tasks. Other
        current vendor snapshots require vintage qualification. A current
        data response is saved for read_saved_result, but is not automatically a
        verified citation or source-bound calculation input. No arbitrary URLs,
        credentials, code execution or trading operations are accepted.
        """
        now = datetime.now(timezone.utc)
        visible = {'provider': 'aktools', 'operation': operation,
                   'captured_at': now.isoformat(), 'research_as_of': research_as_of,
                   'writer_citable': False, 'numeric_fact_authority': False}
        if not 1 <= limit <= 100 or offset < -1000 or (offset<0 and operation!='data'):
            visible.update(status='invalid_parameters', detail='limit=1..100; negative offsets for current data only')
            return json.dumps(visible, ensure_ascii=False), visible
        historical = bool(research_as_of and str(research_as_of)[:10] < now.date().isoformat())
        if historical and offset<0:
            visible.update(status='invalid_parameters',detail='For historical locators start at 0.')
            return json.dumps(visible),visible
        requested = parameters or {}
        contract=contract.strip().upper()
        if contract and (operation!='data' or interface not in _DAILY_FUTURES or offset
                         or not re.fullmatch(r'[A-Z]{1,3}[0-9]{3,4}',contract)):
            visible.update(status='invalid_parameters',detail='Use a dated exchange daily table, exact contract and offset 0.')
            return json.dumps(visible),visible
        if operation=='data' and interface in _DAILY_FUTURES:
            try:
                day=date.fromisoformat(requested.get('date','')).strftime('%Y%m%d')
            except ValueError:
                visible.update(status='invalid_parameters',detail='Provide an explicit trading date YYYYMMDD.')
                return json.dumps(visible),visible
            requested={**requested,'date':day}
            if interface=='futures_daily_cffex':
                visible['requested_interface']=interface
                interface='futures_hist_daily_cffex'
            visible.update(interface=interface,requested_trading_day=day,
                           data_role='exchange_daily_futures',price_fields={'close':'close','settle':'settlement',
                           'pre_settle':'previous_settlement'})
        elif interface.startswith('futures_settle_') or interface=='futures_settle':
            visible['data_role']='settlement_parameters_not_daily_price'
        if ((operation!='search' and (interface.strip().lower() in _CONTROL or not interface.isidentifier()))
                or any(key.lower().strip() in _PRIVATE for key in requested)):
            visible.update(status='unsupported_research_request',provider_called=False)
            return json.dumps(visible),visible
        if operation == 'data':
            try:
                nav_scope = fund_nav_scope(interface, requested)
            except ValueError:
                visible.update(status='invalid_parameters', detail='Use an ordered, valid ETF NAV date window.')
                return json.dumps(visible, ensure_ascii=False), visible
            if nav_scope:
                lifecycle, scoped = nav_scope
                visible['fund_lifecycle'] = lifecycle
                if scoped is None:
                    visible.update(status='outside_fund_lifecycle', items=[lifecycle],
                                   financial_records=[], provider_called=False,
                                   detail='The requested dates fall outside the official fund operating period.')
                    return json.dumps(visible, ensure_ascii=False), visible
                requested = scoped
        window = announcement_window(requested) if interface == CNINFO_DISCLOSURES else None
        dated_announcements = bool(window and (not historical or window[1].isoformat() <= str(research_as_of)[:10]))
        if operation == 'data' and historical and interface != 'stock_news_em' and not dated_announcements:
            visible.update(status='historical_vintage_unverified',
                detail='AKTools returns current vendor data. No historical publication vintage has been established; use a dated original. No remote data request made.')
            return json.dumps(visible, ensure_ascii=False), visible
        if operation=='daily_prices' and (offset or query or historical):
            visible.update(status='historical_vintage_unverified' if historical else 'invalid_parameters',
                           provider_called=False)
            return json.dumps(visible),visible
        names = {'search':'search_interfaces','describe':'describe_interface','data':'get_data','daily_prices':'get_data'}
        args = ({'keyword': query} if operation == 'search' else {'name': interface})
        if operation == 'data':
            # AKTools materializes the entire vendor table even for a single row.
            # Keep a bounded window in this grant and only expose the requested page.
            window = limit if historical else 1000
            args.update(params=requested, offset=offset, max_rows=window)
            key = (interface,tuple(sorted(requested.items())),contract)
            if offset<=0:
                tables.pop(key,None)
        try:
            from mcp import Client
            from mcp.client.streamable_http import streamable_http_client
            import httpx2
            token = os.environ.get('FIN_AKTOOLS_TOKEN', '')
            headers = {'Authorization': 'Bearer ' + token} if token else {}
            if (operation=='data' and offset and key in tables
                    and tables[key][0]<=offset<tables[key][1]):
                start, _, stamp, raw = tables[key]
                data=json.loads(raw)
                visible.update(captured_at=stamp,reused_snapshot=True,provider_called=False)
            elif operation=='search' and offset and query in menus:
                visible['captured_at'], data = json.loads(menus[query])
                visible['reused_snapshot'] = True
            else:
                if operation=='search':
                    menus.pop(query,None)
                async with asyncio.timeout(45):
                    async with httpx2.AsyncClient(headers=headers, timeout=40, trust_env=False) as http:
                        async with (client_factory() if client_factory else Client(
                                streamable_http_client(endpoint, http_client=http), read_timeout_seconds=40)) as client:
                            if operation=='daily_prices':
                                try:
                                    visible.update(await daily_prices(client,interface,requested,cooldown,monotonic,
                                                                      reference_cache=reference_cache))
                                except ValueError:
                                    visible.update(status='invalid_parameters',
                                                   detail='Check market, symbol and unadjusted YYYYMMDD date window.')
                                return json.dumps(visible,ensure_ascii=False),visible
                            result = await client.call_tool(names[operation], args)
                            if result.is_error:
                                visible.update(status='provider_error',feedback=[b.text for b in result.content if getattr(b,'type','')=='text'])
                                return json.dumps(visible,ensure_ascii=False),visible
                            data=result.structured_content
                            if data is None:
                                data=[b.text for b in result.content if getattr(b,'type','')=='text']
                            if isinstance(data,dict) and set(data)=={'result'}:
                                data=data['result']
                            if operation=='search':
                                data=await _complete_menu(client,query,data)
            if operation=='describe' and isinstance(data,dict) and data.get('name')==interface:
                visible['coverage']=interface_scope(data)
                if visible['coverage']['access_parameter_present']:
                    allowed=[p for p in data.get('params',[]) if p['name'] not in _PRIVATE]
                    data={k:v for k,v in data.items() if k not in {'example','doc','params'}}
                    data['params']=allowed
                    visible['access_note']='Only host-managed access is permitted. Do not supply credentials.'
            if operation=='data':
                reused = visible.get('reused_snapshot',False)
                if offset<0:
                    total=data.get('total_rows') if isinstance(data,dict) else None
                    if type(total) is not int or total<0:
                        visible.update(status='provider_page_unconfirmed')
                        return json.dumps(visible),visible
                    offset=max(0,total+offset)
                if not reused:
                    start=offset
                    raw=json.dumps(data,ensure_ascii=False,sort_keys=True,default=str)
                try:
                    if contract:
                        visible.update(contract=contract,source_table_rows=data.get('total_rows'))
                        data=_contract_rows(data,interface,day,contract)
                    page=_page(data,interface,offset,limit,requested_start=start)
                except ValueError:
                    visible.update(status='provider_page_unconfirmed',next_step='Check provider row counts and read a narrower date range.')
                    return json.dumps(visible),visible
                if not historical and not reused:
                    visible.update(reused_snapshot=False,provider_called=True)
                    if args['offset']>0:
                        visible['next_step']='New capture. Check version and overlapping records before combining pages.'
                    if page['next_offset'] and len(raw)<=4_000_000 and len(data['rows'])>limit:
                        if len(tables)>=4 and key not in tables:
                            tables.pop(next(iter(tables)))
                        tables[key]=(start,start+len(data['rows']),visible['captured_at'],raw)
                if not historical and data['rows']:
                    for field in ('date','日期','净值日期'):
                        try:
                            days=[date.fromisoformat(str(row[field])[:10]) for row in data['rows']]
                        except (KeyError, ValueError):
                            continue
                        visible['observed_dates']=dict(field=field,first=min(days).isoformat(),
                            last=max(days).isoformat(),scope='capture_window',row_count=len(days),
                            full_table=len(days)==data.get('total_rows') and not contract)
                        if interface=='macro_china_rmb' and max(days)<now.date():
                            visible['next_step']='Check the requested day against the observed span. For later central parity data inspect currency_boc_safe, including its quote units.'
                        break
                if interface in _DAILY_FUTURES or interface=='futures_zh_daily_sina':
                    if any(str(r.get('settle')) in ('0','0.0','0.00') and r.get('close') for r in page['rows']):
                        visible.update(settlement_unverified=True,
                                       next_step='Zero settlement with a quoted close. Verify against exchange daily data before use.')
                data=page
                if not historical:
                    visible.update(total_matches=data.get('total_rows'),offset=offset,next_offset=data['next_offset'],
                                   returned_rows=data['returned_rows'],window_start=start,
                                   window_sha256=sha256(raw.encode()).hexdigest())
                    if not data['rows']:
                        visible.update(status='offset_out_of_range' if data.get('total_rows') else 'no_matching_returned_record',
                                       result=data,next_step='Empty vendor window. Verify availability and instrument dates. Do not infer zero.')
                        return json.dumps(visible,ensure_ascii=False),visible
            if operation == 'data' and historical and interface == 'stock_news_em':
                # AKShare documents 发布时间 as news publication time. This
                # is a locator menu, not approval of article text/version.
                rows = data.get('rows', []) if isinstance(data, dict) else []
                total = data.get('total_rows', offset + len(rows)) if isinstance(data, dict) else 0
                rows = [r for r in rows if r.get('发布时间') and
                        str(r['发布时间'])[:10] <= str(research_as_of)[:10]]
                data = {'name': interface, 'rows': [
                    {k: r[k] for k in ('新闻标题', '新闻链接', '发布时间', '文章来源') if k in r}
                    for r in rows], 'returned_rows': len(rows),
                    'availability': 'publication-filtered candidate locators only; verify article version through read_public_source',
                    'next_offset': offset + limit if offset + limit < total else None,
                    'coverage': 'recent-news interface, not a complete archive'}
            if operation=='data' and historical:
                visible.update(offset=offset,next_offset=data.get('next_offset'),returned_rows=len(data['rows']))
            # Search returns one menu. Only get_data accepts remote offsets.
            if operation == 'search' and isinstance(data, dict) and isinstance(data.get('items'), list):
                items = data['items']
                total = data.get('total')
                if total is not None and (type(total) is not int or total < len(items)):
                    visible.update(status='provider_response_invalid')
                    return json.dumps(visible), visible
                if len(items)>limit and not offset:
                    snapshot = json.dumps([visible['captured_at'],data],ensure_ascii=False)
                    if len(snapshot)<=1_000_000:
                        if len(menus)>=8:
                            menus.pop(next(iter(menus)))
                        menus[query] = snapshot
                cursor = offset + limit
                data = {**data, 'items': [i for i in items[offset:cursor] if i.get('name') not in _CONTROL]}
                if len(data['items'])!=len(items[offset:cursor]):
                    visible['excluded_control_entries']=len(items[offset:cursor])-len(data['items'])
                visible.update(total_matches=total, available_rows=len(items),offset=offset,
                               returned_rows=len(data['items']), next_offset=cursor if cursor<len(items) else None,
                               upstream_truncated=total>len(items) if total is not None else None)
                if offset and offset>=len(items):
                    visible.update(status='offset_out_of_range',result=data)
                    return json.dumps(visible,ensure_ascii=False),visible
            visible.update(status='ok', result=data)
            from sec_agent.research_foundation.forecast_originals import FORECAST_INTERFACES, read_forecast_original
            if operation == 'data':
                try:
                    if interface==CNINFO_DISCLOSURES and not historical and announcement_window(requested):
                        records = await current_disclosures(requested, data, directory)
                    else:
                        records = normalized_aktools_records(interface, requested, data)
                except (KeyError, TypeError, ValueError):
                    visible.update(status='provider_record_identity_unconfirmed')
                    if historical or interface==CNINFO_DISCLOSURES:
                        visible.pop('result', None)
                    return json.dumps(visible, ensure_ascii=False, default=str), visible
                if records is not None:
                    if nav_scope:
                        bounds = [datetime.strptime(requested[k], '%Y%m%d').date().isoformat()
                                  for k in ('start_date', 'end_date')]
                        if any(not bounds[0] <= row['observation_date'] <= bounds[1] for row in records):
                            visible.pop('result', None)
                            visible.update(status='provider_record_identity_unconfirmed')
                            return json.dumps(visible, ensure_ascii=False, default=str), visible
                    visible['financial_records'] = records
                    if interface==CNINFO_DISCLOSURES:
                        visible['next_step']=('选择对应完整报告。query_official_research_data 的 cninfo_announcements '
                            '用 identifier=announcement_id、query=issuer_code、period=filing_date。'
                            '将返回的 PDF 地址交给 read_public_source 搜索并读取。代码对照不证明变更生效日。')
                    if historical and interface == CNINFO_DISCLOSURES:
                        visible['result'] = {'rows': records, 'role': 'dated_disclosure_locators',
                                             'returned_rows': len(records), 'next_offset': data.get('next_offset')}
            if operation == 'data' and interface in FORECAST_INTERFACES and not historical:
                from sec_agent.research_foundation.public_provider_cache import PublicProviderCache
                from pathlib import Path
                import tempfile
                root = Path(os.environ.get('FIN_PUBLIC_DATA_CACHE_ROOT') or Path(tempfile.gettempdir()) / 'finsight-public-data')
                reader = original_reader or read_forecast_original
                async def capture():
                    return await reader(interface, parameters or {})
                original = await PublicProviderCache(root, provider='forecast_originals', daily_limit=1000).get(
                    {'interface': interface, 'parameters': parameters or {}}, capture)
                visible['original'] = {k:v for k,v in original.items() if k != 'item'}
                visible['items'] = [original['item']] if original.get('item') else []
                visible['data_semantics'] = {
                    'normalized_table_currency': None, 'normalized_table_unit': None,
                    'forecast_published_at': None,
                    'report_count_is_not_analyst_count': interface == 'stock_profit_forecast_em',
                    'instruction': 'Read the exact original passage for header units and periods. No automatic unit restoration or historic-vintage inference; unavailable originals leave the normalized values unbound.'}
        except Exception as exc:
            # Do not echo transport exception strings containing credential URLs.
            visible.update(status='provider_unavailable', error_type=type(exc).__name__,
                           detail='AKTools request did not complete. This is not evidence of missing financial data; no automatic retry.')
        return json.dumps(visible, ensure_ascii=False, default=str), visible

    return GrantedTool(query_public_data, 'read', 'AKTools 原生 MCP：查找财经接口、查看参数和有界取数')
