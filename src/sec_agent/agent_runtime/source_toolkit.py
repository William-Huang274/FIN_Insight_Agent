"""One scoped information/data toolkit, exported by the existing research MCP.

Provider implementations, wire names, authorization and receipts stay native.
This is composition and discoverability, not another execution/search layer.
"""
import json
import os
import re
from pathlib import Path
from typing import Literal

from langchain_core.tools import tool
from langchain.agents.middleware import AgentMiddleware, hook_config
from .conversation_agent import GrantedTool

CAPABILITIES = {
    'read_public_source': ('information', '跨地区网页搜索、SEC/公司原件、政府网站与已保存原文',
        'auto 使用现有搜索栈；可显式选 bing_china/bing/github/baidu/bilibili 与语言。搜索摘要不是已读原文；源站可限流或返回无关结果。'),
    'read_legislation': ('information', '美国 Congress 官方法案、程序动作、文本版本',
        '先定位法案，再列版本并按返回入口读全文；不是新闻或所有国家的法律搜索。'),
    'read_public_meetings': ('information', '美国得州哈里斯县公开会议与议项',
        '目录和行动状态保留原样；用正式纪要或附件核对是否已批准。'),
    'search_korean_disclosures': ('information', '韩国 OpenDART 韩文/英文申报目录',
        '支持年报、半年报、季报和重大事项。精确申报号可核完整 ZIP 和附件，原文分段回读。'),
    'read_korean_financial_statements': ('data', '韩国 OpenDART 官方结构化财务报表',
        '按股票代码、财政年、申报类型和合并/单体取数，保留原申报号、币种及当期、累计、比较值。'),
    'read_regional_disclosures': ('information', '台湾 TWSE 公司目录与当前重大讯息',
        '历史时点只可用当前身份定位，不把当前公告快照当历史档案。'),
    'read_market_prices': ('data', '带时间、交易时段与分页的市场 OHLCV',
        '盘中 OHLCV。基金净值先找基金数据接口；指定债券的日线、成交、估值和基准曲线分开查。'),
    'read_daily_market_observations': ('data', '基金或股票日收盘观测、H.10 日度汇率',
        '日频单独查询。基金收盘价与管理人净值分开。H.10 按观测日定位，多版时选官方发布日期。'),
    'read_bond_yield': ('data', '中美公开基准债券收益率',
        '查指定自然日与期限的基准曲线。美国按当年官方期限列核对，单券成交和估值另查。'),
    'read_market_expectations': ('data', 'Alpha Vantage 官方收入/EPS预测、预测修订、实际与预期差异',
        '当前供应商样本，按目标财政期间分页；非任意历史时点档案。缺失币种/口径保持未知，沿来源回执计算。'),
    'query_hithink': ('data', '同花顺官方 A股、指数、基金、期货、期权与标的定位',
        'catalog→describe→call 使用六域原生 schema。开放式基金在 fund 查询单位净值或复权净值，场内基金行情与净值分开。历史版本限制以回执为准。'),
    'query_public_data': ('data', 'AKTools/AKShare 多供应商公共数据与东方财富资讯发现',
        '不复权日线用 daily_prices，支持 CN_A、CN_ETF、HK、US。其他接口 search→describe→data，可查基金净值、沪深债券日线。A股预测 stock_profit_forecast_em，港股预测 stock_hk_profit_forecast_et。当前表不自动成为历史事实。'),
    'query_official_research_data': ('data', 'SEC 披露、财务和持仓，巨潮原件、台湾 MOPS 年报及官方统计',
        'SEC 传 CIK 或代码、表单与期间。巨潮传公告号。英台印荷有当地年报。MISO 队列与 FERC 公告分别查，另有纽约联储制造业、国家统计局最新发布、BLS 和月度贸易。按 next_offset 保持条件续读，勿将首屏当合计。'),
}


def source_tool_guidance(names):
    from sec_agent.research_foundation.regional_search import search_availability
    health = search_availability()
    health_note = ('\n当前部署已停用搜索入口：' + ', '.join(health['disabled_backends']) +
                  '（' + health['reason'] + '）。保留原查询使用 auto 或其他已配置入口；渠道故障不表示资料不存在。') if health['disabled_backends'] else ''
    organization_guide = ''
    if 'read_source_passages' in names:
        organization_guide = ('\n组织资料：用 find_source_documents 确认文件版本；范围不清时先按公司查看已登记的报告期和表单。'
            '用 search_source_content 传已选的 document_id 和查询，搜空先在该文件内调整关键词。'
            '用 read_source_passages 复制目标搜索结果的 read_location。一个位置只指向原搜索和原文件版本。'
            '隔了许多步骤时，到 browse_context 的 sources 分区按文件标题、期间或之前的关键词找旧回执，再用 read_saved_result 恢复。'
            '保留已找到的资料，按回执逐项补查缺件。\n')
        if 'read_public_source' in names:
            organization_guide += ('补查同一缺项先发一次外源检索，带上该项的公司、报告期和表单，收到回执后再决定下一步。'
                '若回执明确未发出请求且没有可用替代入口，报告该项缺口，保留已读原文。\n')
    available = [name for name in CAPABILITIES if name in names]
    if not available:
        return organization_guide
    intro = ('\n公开资料与数据由同一个研究 MCP 提供，分 information 与 data 两组。'
             '若专用工具未展开，先用 discover_source_tools 传 group=data 或 information，或直接传 tool_name。'
             '只调用当前已配置的入口。目录不可用不代表没有这项披露。'
             if 'discover_source_tools' in names else '\n当前公开资料与数据工具：')
    finance = ('\n公司申报、财务数值、行情和持仓优先用已授权的结构化工具。'
               '先用本地公司资料和财务库，再用 SEC 申报目录、财务概念及持仓接口。'
               '境外本地申报用市场登记，行情、净值、收益率曲线、交易所单券数据分别使用对应接口。'
               '通过原件地址读取文字，按接口保留公司、市场、期间、单位和版本。\n')
    if 'query_official_research_data' in names:
        finance += ('公开数据目录也含 GitHub、临床试验、论文、官方统计与采购。'
                    '已知 GitHub 仓库和编号或标签时，用 discover_source_tools(group=data) 展开 '
                    'query_official_research_data，source=github_public，query=owner/repo，'
                    'identifier=#编号或原版标签。先看 record_type，关闭不证明合并或随版本发布。')
        finance += ('查持仓用 sec_13f 或 sec_nport，按申报版本和证券核齐多行。'
                    '13F 目录返回的 positions_request 可直接交给 query_official_research_data。')
    return organization_guide + intro + '\n' + '\n'.join(f'{name}：{CAPABILITIES[name][1]}。' for name in available) + (
        finance + '\n网页搜索和原文读取使用 read_public_source；auto 复用现有搜索栈，'
        '也可明确选择 bing_china/bing/github 等入口和地区语言。'
        '按研究范围选择当地语言、机构或产品名称，不以英语索引代表全球。'
        '只发送公开检索词，保留研究截止日；搜索摘要、目录和当前数据不自动成为已读原件或历史事实。'
        '收到官方 API 或原件导航时沿准确入口读取；访问失败要与不存在区分，依据反馈换可用路径。'
        '各工具完整结果沿现有 read_saved_result 回读，不需要重新搜索已成功取得的材料。\n') + health_note


class AwardReview(AgentMiddleware):
    """Offer one bounded check of unsupported terms in an award-based answer."""

    def __init__(self, delivery):
        self.delivery = delivery

    @hook_config(can_jump_to=['model'])
    def after_model(self, state, runtime):
        from langchain_core.messages import AIMessage, ToolMessage
        from .conversation_agent import _turn_counts
        from .financial_review import provisional, turn
        messages = turn(state)
        if not messages or not isinstance(messages[-1], AIMessage) or provisional(messages):
            return None
        msg = messages[-1]
        if msg.tool_calls or msg.invalid_tool_calls or msg.additional_kwargs.get('delivery_final'):
            return None
        awards = [item for m in messages if isinstance(m, ToolMessage)
                  and m.name == 'query_official_research_data' and m.status == 'success'
                  and isinstance(m.artifact, dict) and m.artifact.get('source') == 'ccgp_awards'
                  and m.artifact.get('status') == 'ok' for item in m.artifact.get('items', [])
                  if isinstance(item, dict) and item.get('original_excerpt')]
        if not awards:
            return None
        cost = any(not a.get('evidence_fields', {}).get('fee_in_bid') for a in awards)
        method = any(a.get('method_evidence', {}).get('status')!='check_package' for a in awards)
        clauses = re.split(r'[。！？；\n]', msg.text)
        risky = any(
            (cost and re.search(r'代理.{0,4}费|该费|此费|支付方', c)
             and re.search(r'含|计入|计在|构成|在.{0,16}内|价外|包括|另付', c))
            or (method and re.search(r'竞争性|单一来源|独家采购|参与.{0,6}家|公开招标采购', c))
            for c in clauses)
        used, taken = _turn_counts(state)
        if not risky or used+1 >= self.delivery.limit or taken >= self.delivery.tool_limit:
            return None
        draft = msg.model_copy(update=dict(content='**阶段判断（需核对公告依据）**\n\n'+msg.text,
            additional_kwargs={**msg.additional_kwargs, 'financial_review_draft':True, 'award_review':True}))
        return dict(messages=[draft], jump_to='model')


def visible_source_tools(request):
    """Narrow only the model view. The registered tools remain the host's ceiling."""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
    from sec_agent.research_foundation.public_series import PROCUREMENT
    from .filing_scope import single_filing
    def name(t):
        return getattr(t, 'name', None)
    if not any(name(t) == 'discover_source_tools' for t in request.tools or ()):
        return request
    messages = request.state.get('messages', ())
    enabled = {'read_public_source'}
    locked = single_filing(messages)
    procurement = False
    esef = regulator = False
    procurement_granted = any(name(t) == 'query_official_research_data' for t in request.tools)
    if not locked:
        for msg in reversed(messages):
            if isinstance(msg, HumanMessage):
                if procurement_granted and re.search(r'\b(?:EDINET|FCA|NSM)\b', msg.text, re.I):
                    regulator = True
                if procurement_granted and re.search(r'\bESEF\b|欧洲单一电子报告', msg.text, re.I):
                    esef = True
                if procurement_granted and re.search(
                        r'中标|招标|流标|废标|投标|政府采购|采购(?:项目|公告|结果|人|方|编号|合同)|代理费',
                        msg.text):
                    # Expose only a tool already granted. This does not dispatch or select a publisher.
                    enabled.add('query_official_research_data')
                    procurement = True
                break
            if (procurement_granted and isinstance(msg, ToolMessage) and isinstance(msg.artifact, dict)
                    and msg.artifact.get('source') in ('fca_nsm_annual_reports','edinet_public_annual_reports',
                                                       'edinet_public_half_year_reports')):
                regulator = True
            if (procurement_granted and isinstance(msg, ToolMessage) and msg.status == 'success'
                    and msg.name == 'query_official_research_data' and isinstance(msg.artifact, dict)
                    and msg.artifact.get('source') == 'esef_reports'):
                esef = True
            if (isinstance(msg, ToolMessage) and msg.name == 'query_official_research_data'
                    and msg.status == 'success' and isinstance(msg.artifact, dict)
                    and isinstance(msg.artifact.get('source'), str)
                    and msg.artifact['source'] in PROCUREMENT and procurement_granted):
                procurement = True
            if (not isinstance(msg, ToolMessage) or msg.name != 'discover_source_tools'
                    or msg.status != 'success' or not isinstance(msg.artifact, dict)
                    or msg.artifact.get('status') != 'ok'):
                continue
            data = msg.artifact
            if isinstance(data.get('tool'), str):
                enabled.add(data['tool'])
            enabled.update(row['tool'] for row in data.get('tools') or ()
                           if isinstance(row, dict) and row.get('configured') is True
                           and isinstance(row.get('tool'), str))
    if regulator or esef:
        enabled.add('query_official_research_data')
        content = request.system_message.content if request.system_message else ''
        blocks = [dict(type='text',text=content)] if isinstance(content,str) else list(content)
        blocks.append(dict(type='text',text=(
            ('明确指定 FCA 或 EDINET 时使用相应监管目录。日本 PDF 用 pdf_page_hints 选页，按 document_id 和 pdf_page 读原页。问业绩说明、同比时先读对应说明段，再核表格。局部阅读不能推断全篇未披露。'
             if regulator else '欧洲 ESEF 先用 query_official_research_data 的 esef_reports，传登记全称或 LEI、期末日与两位辖区。首查省略 query。') +
            'download_pending 表示后台在取原件，保留已有材料，处理其他独立事项后必须原样调用 next_request 等待同一报告包。'
            '有 statement_read_offsets 时先读表，利润表看 ProfitLoss 或营业利润附近。用 read_public_source 的 operation=read，传 document_id、对应 offset 与 max_characters=4200。表内缺项再按原文语言搜索，'
            '优先验证正文表头、单位和期间。引用报告包网址与实际段落，完整保留含后缀的披露编号，不能将目录序号当法定修订次序。')))
        request=request.override(system_message=SystemMessage(content=blocks))
    visible = [t for t in request.tools if (name(t) not in CAPABILITIES or name(t) in enabled)
               and not (locked and name(t) == 'discover_source_tools')]
    if procurement:
        content = request.system_message.content if request.system_message else ''
        blocks = [dict(type='text',text=content)] if isinstance(content,str) else list(content)
        if isinstance(messages[-1], AIMessage) and messages[-1].additional_kwargs.get('award_review'):
            # Keep the unchecked answer in history, but don't let it act as a source
            # (or as an assistant prefix) when reconstructing the short final answer.
            if (request.messages and isinstance(request.messages[-1], AIMessage)
                    and request.messages[-1].additional_kwargs.get('award_review')):
                request = request.override(messages=list(request.messages[:-1]))
            blocks.append(dict(type='text',text=(
                '采购核验。用已读原文独立重建简短终稿。每个所问字段一行，仅给原值与单位。'
                '金额核对一行算式。代理费仅列金额和支付方，严禁推断报价有无包含该费用。'
                '型号栏仅引用原值，不能由标签推出设计、用途或生产方式。'
                '涉及市场代表性，仅以样本数量和可比数据是否充足为依据。'
                '保留其他所问事项及已读来源，省略未经要求的背景。附原文链接后结束。')))
            return request.override(tools=[],tool_choice=None,system_message=SystemMessage(content=blocks))
        # Only fixed host guidance enters the system message. No notice or user text.
        blocks.append(dict(type='text',text=(
            '采购核验。中国政府采购公告优先用 query_official_research_data 查对应类别，'
            '先用一个项目名短片段，按 next_directory_page 续查。original_excerpt 是已读原件，'
            '未截断且依据齐全时直接回答，不再搜读。公告编号不能当 document_id。'
            '区分招标预算、中标结果、合同与实际履约。只有回读过的原文可支持事实，'
            '搜索摘要不引用。未形成证据的采购方式、成本或交付义务一律省略。'
            '中标结果采用简短核对表，每个问题对应原文数值、单位和原文依据。'
            '只有明确要求时再解释采购方式、报价排名、竞争过程和单价构成。'
            '代理费单列金额和支付方。只有 fee_in_bid 或另读条款直接写明时才判断它计入或未计入报价。'
            '若问可比性，用一句话说明样本范围和缺失的比较依据，到此结束，不补写因果分析。'
            '引用公告标题、日期和公开链接，省略会话内部标识。')))
        return request.override(tools=visible, system_message=SystemMessage(content=blocks))
    return request.override(tools=visible) if len(visible) < len(request.tools) else request


def source_catalog(grants):
    bound = {g.tool.name: g for g in grants if g.tool.name in CAPABILITIES}

    @tool(response_format='content_and_artifact')
    async def discover_source_tools(group: Literal['all', 'information', 'data'] = 'all', tool_name: str = ''):
        """Discover this task's authorized information/data tools in one MCP.
        Call without tool_name for the grouped catalog, or supply a returned name
        for its exact native input schema. Then call that tool directly. Catalog
        presence means configured, not guaranteed live availability. Sources,
        cutoffs, errors and saved receipts remain with the native tool.
        """
        if tool_name:
            grant = bound.get(tool_name)
            if grant is None:
                out = {'status': 'unavailable_tool', 'available_tools': list(bound)}
            else:
                out = {'status': 'ok', 'tool': tool_name, 'group': CAPABILITIES[tool_name][0],
                       'description': grant.tool.description,
                       'input_schema': grant.tool.tool_call_schema.model_json_schema()}
        else:
            out = {'status': 'ok', 'groups': ['information', 'data'], 'tools': [
                {'tool': name, 'group': category, 'purpose': purpose, 'limits': limits,
                 'configured': name in bound}
                for name, (category, purpose, limits) in CAPABILITIES.items()
                if group == 'all' or group == category],
                'usage': 'Use local-language queries where relevant; inspect originals. '
                         'Configured does not mean live reachability or sufficient coverage. '
                         'Unavailable channels do not imply that a market has no information.',
                'not_integrated': ['MediaCrawler authenticated community content', 'EDINET API', 'J-Quants']}
        if not tool_name or tool_name == 'read_public_source':
            from sec_agent.research_foundation.regional_search import search_availability
            out['search_availability'] = search_availability()
            if tool_name == 'read_public_source' and tool_name in bound:
                out['procurement_award_directories'] = {
                    '中国政府采购网中央公告': 'https://www.ccgp.gov.cn/cggg/zygg/zbgg/index.htm',
                    '中国政府采购网地方公告': 'https://www.ccgp.gov.cn/cggg/dfgg/zbgg/index.htm',
                    'usage': 'Search one URL, read its directory, then open the matching notice. Check package, award, corrections and failed bids separately. A listing alone is not evidence of an award.'}
        return json.dumps(out, ensure_ascii=False), out

    return GrantedTool(discover_source_tools, 'read', '当前授权信息/数据能力目录及原生参数')


def source_tools(*, thread_id, run_id, method_digest, cache_root, research_as_of=None,
                 paid_search=None, sec_user_agent=None, imported_navigation=None, congress_api=None,
                 public_only=False):
    """Only called after the host admits public-source access for this task."""
    from .conversation_web import public_web_tool, public_source_scope
    from .technical_sources import TechnicalLibrary
    from .market_prices import market_price_tool
    from .daily_market import daily_market_tool
    from .regional_disclosures import regional_disclosure_tool
    from .legislation import legislation_tool
    from .public_data import public_data_tool
    from .hithink_data import hithink_data_tool
    from .market_expectations import market_expectations_tool
    from .korean_disclosures import korean_disclosure_tool, korean_financial_tool
    from .bond_yields import bond_yield_tool
    from .public_meetings import public_meeting_tool
    from .official_research import official_research_tool
    from .financial_query_routing import financial_lookup
    if public_only and any(value is not None for value in (paid_search, imported_navigation, congress_api)):
        raise ValueError('public_only_source_conflict')
    root = Path(cache_root)
    technical = TechnicalLibrary(public_source_scope(thread_id, run_id, method_digest, research_as_of))
    technical.report_root=Path(os.getenv('FINSIGHT_HARNESS_STATE_ROOT') or root)/'public-report-packages'
    daily_market = daily_market_tool(research_as_of=research_as_of)
    official = official_research_tool(research_as_of=research_as_of, sec_user_agent=sec_user_agent,
                                      allow_vendor=not public_only, technical_library=technical,
                                      report_root=technical.report_root)
    bond = bond_yield_tool(research_as_of=research_as_of)
    # The same scope applies to the automatic routes behind read_public_source.
    aktools = None if public_only else public_data_tool(research_as_of=research_as_of)
    korean = None if public_only else korean_disclosure_tool(research_as_of=research_as_of)
    auto_financial = financial_lookup(official.tool, bond.tool, aktools.tool if aktools else None,
                                      korean.tool if korean else None)
    grants = [
        public_web_tool(thread_id=thread_id, run_id=run_id, method_digest=method_digest,
            cache_root=root/'public-source-cache', research_as_of=research_as_of,
            paid_search=paid_search, sec_user_agent=sec_user_agent, imported_navigation=imported_navigation,
            daily_market=daily_market.tool, financial_source_lookup=auto_financial, technical_library=technical),
        market_price_tool(thread_id=thread_id, cache_root=root/'market-observations', research_as_of=research_as_of),
        daily_market,
        regional_disclosure_tool(thread_id=thread_id, cache_root=root/'regional-disclosures', research_as_of=research_as_of),
        bond,
        public_meeting_tool(research_as_of=research_as_of),
        official,
    ]
    if public_only:
        return [source_catalog(grants), *grants]
    grants.insert(4, legislation_tool(thread_id=thread_id, cache_root=root/'legislation-observations',
                                     research_as_of=research_as_of, api=congress_api))
    grants.extend(g for g in (aktools,
        market_expectations_tool(research_as_of=research_as_of),
        hithink_data_tool(research_as_of=research_as_of), korean,
        korean_financial_tool(research_as_of=research_as_of)) if g is not None)
    return [source_catalog(grants), *grants]
