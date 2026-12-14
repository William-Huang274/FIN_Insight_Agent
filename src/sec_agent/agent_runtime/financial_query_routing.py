"""Route explicitly scoped financial lookups to the existing native tools."""

from calendar import monthrange
from datetime import date, datetime
import re

from sec_agent.research_foundation.fund_filings import _DAY, _date, nport_query
from sec_agent.research_foundation.sec_concept_observations import sec_concept_query


_FILING = re.compile(r'\b(?:SEC|EDGAR)\b.*?\b(?:form\s+)?(10-K|10-Q|8-K|20-F|40-F|6-K)(/A)?\b', re.I)
_CIK = re.compile(r'\bCIK\s*:?\s*(\d{1,10})\b', re.I)
_ACCESSION = re.compile(r'(?<!\d)\d{10}-\d{2}-\d{6}(?!\d)')
_SEC_ORIGINAL = re.compile(r'https://www\.sec\.gov/Archives/edgar/data/(\d{1,10})/(\d{18})/'
                           r'(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*')
_MARKET_YEAR = re.compile(r'(?<!\d)(20\d{2})(?:年|\s+annual\s+report|\s+年報)(?!\d)', re.I)
_CN_MONTH = re.compile(r'(?<!\d)(20\d{2})年\s*(\d{1,2})月')
_YIELD_TERMS = {'三个月':'3m','六个月':'6m','一年':'1y','三年':'3y','五年':'5y','七年':'7y',
                '十年':'10y','三十年':'30y'}
_REPORT_YEAR = re.compile(r'(?<!\d)(20\d{2})(?!\d)')
_SPACED_ZH_DAY = re.compile(r'(?<!\d)20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日')
_ENGLISH_MONTHS = ('january','february','march','april','may','june','july','august',
                   'september','october','november','december')
_ISSUER_POSSESSIVE = re.compile(r"^(?:find|locate|read|show)\s+(?:the\s+)?(.+?)[’']s\s+", re.I)
_DAY_MONTH_YEAR = re.compile(r'\b\d{1,2}\s+(?:'+'|'.join(_ENGLISH_MONTHS)+r')\s+20\d{2}\b',re.I)
_EDINET_PERIOD = re.compile(r'(?<!\d)(20\d{2})年\s*(0?[1-9]|1[0-2])月(?:期|末)')
_EDINET_NAME = r'(?<![A-Za-z0-9_])EDINET(?![A-Za-z0-9_])'
_EDINET_ISSUER = re.compile(_EDINET_NAME+r'(?:で|の)?[\s、,，]+([\w・()（）]{2,50}?)の20\d{2}年',re.I)
_EDINET_CODE = re.compile(r'\bE[0-9]{5}\b',re.I)
_EDINET_DOCUMENT = re.compile(r'\bS[0-9A-Z]{7}\b',re.I)
_EDINET_HALF_YEAR = r'(?<!四)半期報告書|half[- ]year report|半年报|中期报告'
_EDINET_ANNUAL = r'有価証券報告書|annual securities report|年报'
_EDINET_VERSION = r'訂正(?:半期報告書|有価証券報告書)|\bamended\b|修订版|更正版'


def _one(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def _days(query):
    results = {_date(match[0]) for pattern in (_DAY, _SPACED_ZH_DAY) for match in pattern.finditer(query)} - {None}
    for match in _DAY_MONTH_YEAR.finditer(query):
        try:
            results.add(datetime.strptime(match[0],'%d %B %Y').date())
        except ValueError:
            continue
    return results


def _edinet_kind(query):
    if not re.search(_EDINET_NAME,query,re.I):
        return None
    return _one(kind for kind,pattern in (('half_year',_EDINET_HALF_YEAR),('annual',_EDINET_ANNUAL))
                if re.search(pattern,query,re.I))


def _edinet_months(query, kind):
    local = (re.findall(r'(?<!\d)(20\d{2})年\s*(0?[1-9]|1[0-2])月',query)
             if kind == 'half_year' else _EDINET_PERIOD.findall(query))
    iso = re.findall(r'(?<!\d)(20\d{2})-(0[1-9]|1[0-2])(?![\d-])',query)
    return {f'{year}-{int(month):02d}' for year,month in (*local,*iso)}


def _edinet_request(query, issuer, kind):
    named = _EDINET_ISSUER.search(query) or _ISSUER_POSSESSIVE.search(query)
    codes = {code.upper() for code in _EDINET_CODE.findall(query)}
    name = _one(codes) or issuer or (named[1] if named else None)
    days = _days(query)
    months = _edinet_months(query, kind) | {day.strftime('%Y-%m') for day in days}
    month = _one(months)
    if (not name or len(codes) > 1 or _EDINET_DOCUMENT.search(query) or not month or len(days) > 1
            or re.search(r'\blatest\b|最新版',query,re.I)):
        return None
    day = _one(days)
    period = day.isoformat() if day and kind == 'half_year' else month
    return 'official', {'source':f'edinet_public_{kind}_reports','identifier':name,'period':period,
                        'query':'amended' if re.search(_EDINET_VERSION,query,re.I) else 'original'}


def _edinet_recovery(query, original):
    kind = _edinet_kind(query)
    if (not kind or not original or re.search(r'https?://|\bsite:',query,re.I)
            or _EDINET_DOCUMENT.search(query) or _days(query) or _edinet_months(query,kind)):
        return None
    code = _one(value.upper() for value in _EDINET_CODE.findall(query))
    original_request = _financial_request(original)
    if not code or not original_request or original_request[0]!='official':
        return None
    _, fields = original_request
    years = set(_REPORT_YEAR.findall(query))
    if (fields['source']!=f'edinet_public_{kind}_reports' or fields['identifier']!=code
            or (years and years!={fields['period'][:4]})
            or re.search(r'\blatest\b|最新版',query,re.I)
            or (re.search(_EDINET_VERSION,query,re.I) and fields['query']!='amended')
            or (re.search(r'\boriginal\b|原版|原本',query,re.I) and fields['query']!='original')):
        return None
    return fields


def _holdings_directory(query, issuer):
    """In an explicit manager-first 13F lookup the holding is a second identity."""
    from sec_agent.research_foundation.company_disclosures import issuer_words
    forms = list(re.finditer(r'\b13F(?:-HR)?(?:/A)?\b', query, re.I))
    if not issuer or len(forms) != 1 or _ACCESSION.search(query):
        return None
    form = forms[0]
    prefix = re.sub(r"(?:[’']s)?\s*(?:SEC\s+)?(?:Form\s+)?$", '', query[:form.start()].strip()+' ', flags=re.I)
    if not issuer_words(issuer) or issuer_words(prefix) != issuer_words(issuer):
        return None
    day = _one(_days(query[form.end():]))
    if not day or (day.month,day.day) not in {(3,31),(6,30),(9,30),(12,31)}:
        return None
    if re.search(r'\b(?:filed|filing date|submitted|published|amendment|amended)\b|提交日|公告日|修订',query,re.I):
        return None
    if not re.search(r'\b(?:shares?|positions?|holdings?|cusip)\b|持股|持仓|股数', query[form.end():],re.I):
        return None
    forms = '13F-HR/A' if form[0].upper().endswith('/A') else '13F-HR,13F-HR/A'
    return 'official', dict(source='sec_filings', identifier=issuer, period=day.isoformat(), query=forms)


def _financial_request(query, issuer=None):
    if re.search(r'https?://|\bsite:', query, re.I):
        return None
    if re.search(r'\b(?:FCA\s+NSM|National Storage Mechanism)\b', query, re.I) and re.search(
            r'\b(?:half[- ]year|interim results)\b|半年报|中期报告', query, re.I):
        named = _ISSUER_POSSESSIVE.search(query)
        lei = re.search(r'\bLEI\s*:?\s*([A-Z0-9]{20})\b',query,re.I)
        if (day := _one(_days(query))) and (lei or issuer or named) and not re.search(
                r'\b(?:amended|latest|original version|revised)\b|修订|最新版', query, re.I):
            return 'official', {'source':'fca_nsm_half_year_reports',
                                'identifier':lei[1].upper() if lei else issuer or named[1],
                                'period':day.isoformat()}
    if re.search(r'\b(?:FCA\s+NSM|National Storage Mechanism)\b',query,re.I) and re.search(r'annual (?:report|financial report)|年报',query,re.I):
        named = _ISSUER_POSSESSIVE.search(query)
        lei = re.search(r'\bLEI\s*:?\s*([A-Z0-9]{20})\b',query,re.I)
        if (day := _one(_days(query))) and (lei or issuer or named):
            return 'official', {'source':'fca_nsm_annual_reports','identifier':lei[1].upper() if lei else issuer or named[1],
                                'period':day.isoformat(),'query':'original' if re.search(r'\boriginal\b|原版',query,re.I) else 'latest'}
    if re.search(r'\bSEDAR\+(?=\W|$)|\bCanadian (?:filing|disclosure)|加拿大(?:证券披露|披露|申报|原版|原始|年报|中期)',query,re.I):
        named = (re.search(r"\b(?:filing|disclosure)\s+(?:of|for)\s+(.+?)[’']s\s+",query,re.I)
                 or _ISSUER_POSSESSIVE.search(query)
                 or re.search(r'(?:帮我)?(?:查找|查一下|找一下|给我看|读取)\s*([^，。]{2,80}?)\s*(?:截至|的报告期)',query))
        annual = re.search(r'\bannual (?:report|filing)\b|年报|年報',query,re.I)
        interim = re.search(r'\binterim financial (?:statements|report)\b|中期财务(?:报表|报告)',query,re.I)
        statements = re.search(r'\baudited annual financial statements\b|经审计的年度财务报表',query,re.I)
        if (day := _one(_days(query))) and (issuer or named) and sum(map(bool,(annual,interim,statements))) == 1:
            version = 'original'
            if re.search(r'\b(?:latest|most recent)\b|最新版',query,re.I):
                version = 'latest'
            elif re.search(r'\b(?:amended|revised|restated)\s+(?:annual|interim|filing|version)|修订版|更正版',query,re.I):
                version = 'amended'
            source = ('sedar_plus_annual_financial_statements' if statements else
                      'sedar_plus_annual_reports' if annual else 'sedar_plus_interim_reports')
            arguments = {'source':source,'identifier':issuer or named[1], 'period':day.isoformat(),'query':version}
            sedar_only = re.search(r'\b(?:only|exclusively)\s+(?:(?:from|in|use|the)\s+)*SEDAR\+|'
                                   r'SEDAR\+\s+(?:only|exclusively)\b|\bno (?:substitutes|alternatives)\b|'
                                   r'(?:仅限|仅查|只查|只用)\s*SEDAR\+', query, re.I)
            if annual and version == 'original' and not sedar_only:
                arguments['allow_official_alternative'] = True
            return 'official', arguments
    if kind := _edinet_kind(query):
        return _edinet_request(query,issuer,kind)
    if re.search(r'\b(?:OpenDART|DART)\b|电子公示系统|電子公示系統|전자공시시스템', query, re.I):
        code = _one(re.findall(r'(?<!\d)\d{6}(?!\d)', query))
        year = _one(re.findall(r'(?<!\d)(20\d{2})\s*(?:annual\b|사업보고서|年[度]?(?:报|報))',query,re.I))
        if code and year:
            arguments = {'stock_code':code, 'annual_report_year':int(year), 'limit':100, 'include_original':True}
            if re.search(r'\b(?:full|complete|zip|attachments?)\b|完整|附件', query, re.I):
                arguments['original_format'] = 'archive'
            filing_month = _one(re.findall(r'\b('+'|'.join(_ENGLISH_MONTHS)+r')\s+(20\d{2})\b',query.lower()))
            if filing_month:
                month = _ENGLISH_MONTHS.index(filing_month[0]) + 1
                filed_year = int(filing_month[1])
                arguments.update(start_date=date(filed_year,month,1).isoformat(),
                                 end_date=date(filed_year,month,monthrange(filed_year,month)[1]).isoformat())
            return 'korean', arguments
        if code and (filed := _one(_days(query))) and re.search(r'\b(?:filed|published)\b|提交|披露日', query, re.I):
            filing_types = (
                ('half_year', r'\bhalf[ -]year\b|\bsemiannual\b|中期|半年|반기보고서'),
                ('quarterly', r'\bquarterly\b|季报|季報|분기보고서'),
                ('major_event', r'\b(?:major[- ]event|major issues)\b|重大事项|重大事[項项]|주요사항'),
            )
            kind = _one(k for k, pattern in filing_types if re.search(pattern, query, re.I))
            if kind:
                return 'korean', {'stock_code':code, 'filing_type':kind,
                    'start_date':filed.isoformat(), 'end_date':filed.isoformat(),
                    'limit':100, 'include_original':True, 'original_format':'archive'}
    if re.search(r'\bAFM\b', query, re.I) and re.search(r'\bESEF\b|annual financial report',query,re.I):
        issuer_label = _ISSUER_POSSESSIVE.search(query)
        year = _one(_REPORT_YEAR.findall(query))
        if year and (issuer or issuer_label):
            return 'official', {'source':'afm_annual_reports','identifier':issuer or issuer_label[1].strip(),
                                'period':year,'query':'esef' if re.search(r'\bESEF\b',query,re.I) else ''}
    if (re.search(r'\bAFM\b', query, re.I) and re.search(r'\b(?:half[- ]year(?:ly)?|interim)\b|半年报|中期报告', query, re.I)
            and not re.search(r'\b(?:amended|latest|revised)\b|修订|最新版', query, re.I)):
        named = _ISSUER_POSSESSIVE.search(query)
        if (year := _one(_REPORT_YEAR.findall(query))) and (issuer or named) and not _days(query):
            return 'official', {'source':'afm_interim_reports','identifier':issuer or named[1],'period':year}
    if re.search(r'\bNSE\b|National Stock Exchange of India|印度国家证券交易所',query,re.I):
        year_pair = _one(re.findall(r'(?<!\d)(20\d{2})\s*[-–/]\s*(20\d{2}|\d{2})\b',query))
        issuer_label = _ISSUER_POSSESSIVE.search(query)
        explicit = re.search(r'\b(?:ticker|symbol|NSE\s*:)\s*:?\s*([A-Z][A-Z0-9&-]{1,19})\b',query)
        if (year_pair and (issuer or issuer_label or explicit)
                and re.search(r'annual report|年报|年報',query,re.I)):
            first,last=year_pair
            return 'official', {'source':'nse_annual_reports','identifier':explicit[1] if explicit else issuer or issuer_label[1].strip(),
                                'period':first+'-'+(first[:2]+last if len(last)==2 else last)}
    if re.search(r'\bASX\b',query,re.I) and re.search(r'annual report|年报|年報',query,re.I):
        code = _one(re.findall(r'\b(?:ASX\s*:\s*|symbol\s*:\s*)([A-Z0-9]{3})\b',query))
        year = _one(_REPORT_YEAR.findall(query))
        if code and year:
            return 'official', {'source':'asx_annual_reports','identifier':code,'period':year}
    if re.search(r'\bASX\b', query, re.I):
        code = _one(re.findall(r'\b(?:ASX\s*:\s*|symbol\s*:\s*)([A-Z0-9]{3})\b', query))
        appendix = _one(re.findall(r'\bAppendix\s+(4D|4C|5B)\b', query, re.I))
        if code and appendix and (day := _one(_days(query))):
            return 'official', {'source':'asx_periodic_attachments','identifier':code,
                                'period':day.isoformat(),'query':appendix.upper()}
    if re.search(r'\bBND\b',query,re.I) and re.search(r'\bduration\b|久期',query,re.I):
        if day := _one(_days(query)):
            return 'official', {'source':'vanguard_fund_duration','identifier':'BND','period':day.isoformat()}
    if re.search(r'\bETF\b',query,re.I) and re.search(r'净值|淨值|\bNAV\b',query,re.I):
        code = _one(re.findall(r'(?<!\d)5\d{5}(?!\d)',query))
        dates = sorted(_days(query))
        if code and 1 <= len(dates) <= 2:
            return 'etf_nav', {'operation':'data','interface':'fund_etf_fund_info_em','parameters':{
                'fund':code, 'start_date':dates[0].strftime('%Y%m%d'),'end_date':dates[-1].strftime('%Y%m%d')}}
    if concept := sec_concept_query(query):
        cik, tag, day = concept
        return 'official', {'source':'sec_companyfacts','identifier':str(cik),'query':tag,'period':day.isoformat()}

    if selection := nport_query(query):
        day, forms, filed = selection
        if filed or forms == ('NPORT-P/A',):
            return None
        fund = re.search(r'\b(?:filing\s+for|holdings\s+for|of)\s+(?:the\s+)?([^.;?]+?)\s+for\s+the\s+(?:reporting|report)\s+period', query, re.I)
        ticker = re.search(r'\b(?:ticker|symbol)\s*:?\s*([A-Z][A-Z0-9.-]{0,14})\b', query)
        identifier = (ticker[1] if ticker else fund[1].strip() if fund else issuer)
        if identifier:
            return 'official', {'source':'sec_nport','identifier':identifier,'period':day.isoformat()}
    if scoped := _holdings_directory(query, issuer):
        return scoped
    if re.search(r'\b13F-HR\b', query, re.I) and re.search(r'information table|holdings', query, re.I):
        cik = _CIK.search(query)
        manager = re.search(r'\b(?:find|show|read|locate)\s+(?:the\s+)?(.+?)(?:[’\x27]s)\s+(?:SEC\s+)?Form\s+13F-HR', query, re.I)
        day = _one(_days(query))
        if day and (who := issuer or (cik[1] if cik else manager[1].strip() if manager else None)):
            return 'official', {'source':'sec_13f','identifier':who,'period':day.isoformat()}

    sec_name = _ISSUER_POSSESSIVE.search(query)
    if (match := _FILING.search(query)) and (issuer or _CIK.search(query) or sec_name):
        accession = _one(m[0] for m in _ACCESSION.finditer(query))
        day = _one(_days(query))
        if accession or day and re.search(r'\b(?:report date|reporting period|period ended|period ending)\b',query,re.I):
            form = match[1].upper() + (match[2].upper() if match[2] else '')
            cik = _CIK.search(query)
            return 'official', {'source':'sec_filings','identifier':issuer or (cik[1] if cik else sec_name[1]),
                                'query':form,'accession':accession or '', 'period':day.isoformat() if day else ''}

    if re.search(r'公開資訊觀測站|\bMOPS\b|台灣證券交易所', query, re.I) and re.search(r'年報|annual report', query, re.I):
        year = _one(m[1] for m in _MARKET_YEAR.finditer(query))
        code = _one(
            value for value in re.findall(r'(?<!\d)\d{4,6}(?!\d)',query) if value != year)
        if code and year:
            query_language = 'en' if '英文' in query else 'zh' if '中文' in query else ''
            return 'official', {'source':'twse_annual_reports','identifier':code,
                                'period':year,'query':query_language}
    if '巨潮' in query and re.search(r'年报|年度报告', query):
        code = _one(re.findall(r'(?<!\d)\d{6}(?!\d)', query))
        year = _one(m[1] for m in _MARKET_YEAR.finditer(query)) or _one(
            re.findall(r'(20\d{2})年(?:年度报告|度报告|年报|度年报)',query))
        month = _one(_CN_MONTH.findall(query))
        if code and year and month and 1 <= int(month[1]) <= 12:
            y,m = map(int,month)
            return 'cninfo', {'operation':'data','interface':'stock_zh_a_disclosure_report_cninfo',
                              'parameters':{'symbol':code,'market':'沪深京','category':'年报',
                                'start_date':date(y,m,1).strftime('%Y%m%d'),
                                'end_date':date(y,m,monthrange(y,m)[1]).strftime('%Y%m%d')},
                              'report_year':year}
    if '中债' in query and '曲线' in query and '国债' in query and '收益率' in query:
        day = _one(_days(query))
        tenor = _one(value for label,value in _YIELD_TERMS.items()
                     if re.search(r'(?<![零一二三四五六七八九十])' + label + r'(?:期|期限)', query))
        if day and tenor:
            return 'bond', {'curve':'china_government','observation_date':day,'tenor':tenor}
    return None


def financial_lookup(official, bond, aktools, korean=None):
    async def historical_market(query, reader, scope):
        from .historical_market_lookup import lookup_historical_market
        return await lookup_historical_market(query, _days(query), reader, scope, aktools)

    async def lookup(query, issuer=None):
        request = _financial_request(query, issuer)
        if request is None:
            return None
        route, arguments = request
        if route in {'korean','etf_nav'}:
            grant, tool_name = ((korean,'search_korean_disclosures') if route=='korean'
                                else (aktools,'query_public_data'))
            if grant is None:
                return {'status':'provider_not_configured','requested_data_route':tool_name,'items':[]}
            _, result = await grant.coroutine(**arguments)
            items = result.get('rows') if route=='korean' else result.get('items') or result.get('financial_records')
            return {**result, 'requested_data_route':tool_name, 'items':items or []}
        if route == 'cninfo':
            if aktools is None:
                return {'status':'provider_not_configured','requested_data_route':'query_public_data','items':[]}
            year = arguments.pop('report_year')
            _, directory = await aktools.coroutine(**arguments)
            if directory.get('status') != 'ok':
                return {**directory,'requested_data_route':aktools.name,'items':[]}
            reports = [row for row in directory.get('financial_records', [])
                       if year in row['document_title'] and re.search(r'年报|年度报告', row['document_title'])
                       and not re.search(r'摘要|英文|取消', row['document_title']) and row['announcement_id']]
            if len(reports) != 1:
                return {'status':'require_exact_announcement' if reports else 'no_matching_returned_record',
                        'requested_data_route':aktools.name,'items':reports}
            [report] = reports
            _, result = await official.coroutine(source='cninfo_announcements',identifier=report['announcement_id'],
                                                  query=report['issuer_code'],period=report['filing_date'])
            return {**result,'requested_data_route':official.name,'lookup_steps':[aktools.name,official.name]}
        tool = official if route == 'official' else bond
        if tool is None:
            return {'status':'provider_not_configured','requested_data_route':'read_bond_yield','items':[]}
        _, result = await tool.coroutine(**arguments)
        return {**result,'requested_data_route':tool.name}

    async def filing_identity(url, issuer):
        match = _SEC_ORIGINAL.fullmatch(url)
        if not match or issuer:
            return None
        cik, digits = match.groups()
        accession = f'{digits[:10]}-{digits[10:12]}-{digits[12:]}'
        _, result = await official.coroutine(source='sec_filings',identifier=cik,accession=accession)
        for package in result.get('items', []):
            related = [record for record in package['documents'] if record['source_url'] == url]
            if related or url in {package['primary_document_url'], package['filing_index_url']}:
                fields = {key:value for key,value in package.items() if key != 'documents'}
                return {**fields,'selected_document': related[0] if related else None,
                        'document_count':len(package['documents']),
                        'requested_data_route':official.name,'receipts':result['receipts']}
        return None

    async def recover_edinet_scope(query, original_question):
        if fields := _edinet_recovery(query,original_question):
            _, result = await official.coroutine(**fields)
            return {**result,'requested_data_route':official.name,'original_question_scope_reused':True}
        if _edinet_kind(query) and not re.search(r'https?://|\bsite:',query,re.I):
            return {'status':'edinet_search_scope_unconfirmed','items':[],
                    'guidance':'E plus five digits is the EDINET issuer code. Copy the issuer, report kind, '
                               'and exact end month (YYYY-MM) from the question. Use the EDINET official data route. '
                               'For a specific S-prefixed filing, use its original PDF locator.'}
        return None

    lookup.filing_identity = filing_identity
    lookup.recover_edinet_scope = recover_edinet_scope
    lookup.historical_market = historical_market
    return lookup
