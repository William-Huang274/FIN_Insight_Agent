import {displayNumber} from './FinancialDataViews'

// Display labels only. The underlying taxonomy, concept, unit and source identify a fact.
const concepts: Record<string, string> = {
  NetCashProvidedByUsedInOperatingActivities: '经营活动现金净流量',
  CashFlowsFromUsedInOperatingActivities: '经营活动现金净流量',
  Depreciation: '折旧',
  DepreciationDepletionAndAmortization: '折旧、折耗及摊销',
  DepreciationDepletionAndAmortizationPropertyPlantAndEquipment: '固定资产折旧、折耗及摊销',
  AmortizationOfIntangibleAssets: '无形资产摊销',
  ShareBasedCompensation: '股份支付费用',
  IncreaseDecreaseInAccountsReceivable: '应收账款增加（减少）',
  IncreaseDecreaseInInventories: '存货增加（减少）',
  IncreaseDecreaseInAccountsPayable: '应付账款增加（减少）',
  NetCashProvidedByUsedInInvestingActivities: '投资活动现金净流量',
  CashFlowsFromUsedInInvestingActivities: '投资活动现金净流量',
  PaymentsToAcquirePropertyPlantAndEquipment: '购建固定资产支付的现金',
  PurchaseOfPropertyPlantAndEquipment: '购建固定资产',
  PaymentsToAcquireProductiveAssets: '购建生产性资产支出',
  PaymentsToAcquireBusinessesNetOfCashAcquired: '收购业务支付的现金净额',
  PaymentsToAcquireInvestments: '购入投资支付的现金',
  ProceedsFromSaleMaturityAndCollectionsOfInvestments: '出售、到期及收回投资所得',
  PaymentsToAcquireAvailableForSaleSecuritiesDebt: '购入可供出售债券支出',
  ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities: '可供出售证券到期及提前偿还所得',
  ProceedsFromSaleOfAvailableForSaleSecuritiesDebt: '出售可供出售债券所得',
  NetCashProvidedByUsedInFinancingActivities: '筹资活动现金净流量',
  CashFlowsFromUsedInFinancingActivities: '筹资活动现金净流量',
  PaymentsForRepurchaseOfCommonStock: '回购普通股支出',
  PaymentsOfDividends: '支付股利',
  PaymentsOfDividendsCommonStock: '支付普通股股利',
  ProceedsFromIssuanceOfCommonStock: '发行普通股所得',
  ProceedsFromStockOptionsExercised: '股票期权行权所得',
  ProceedsFromPaymentsForOtherFinancingActivities: '其他筹资活动收支净额',
  ProceedsFromIssuanceOfLongTermDebt: '发行长期债务所得',
  RepaymentsOfLongTermDebt: '偿还长期债务',
  CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect: '现金及等价物净变动（含受限现金及汇率影响）',
  CashAndCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect: '现金及等价物净变动（含汇率影响）',
  IncreaseDecreaseInCashAndCashEquivalents: '现金及现金等价物净变动',
  EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents: '汇率变动对现金及等价物的影响（含受限现金）',
  Assets: '资产总计', TotalAssets: '资产总计', AssetsCurrent: '流动资产合计', CurrentAssets: '流动资产合计',
  CashAndCashEquivalentsAtCarryingValue: '现金及现金等价物账面价值',
  CashAndCashEquivalents: '现金及现金等价物', CashCashEquivalentsAndShortTermInvestments: '现金、现金等价物及短期投资',
  ShortTermInvestments: '短期投资', MarketableSecuritiesCurrent: '有价证券（流动）',
  AccountsReceivableNetCurrent: '应收账款净额', TradeAndOtherCurrentReceivables: '应收账款及其他流动应收款',
  InventoryNet: '存货净额', Inventories: '存货', PrepaidExpenseCurrent: '预付费用', OtherAssetsCurrent: '其他流动资产',
  AssetsNoncurrent: '非流动资产合计', NoncurrentAssets: '非流动资产合计',
  PropertyPlantAndEquipmentNet: '固定资产净额', PropertyPlantAndEquipment: '固定资产', InvestmentProperty: '投资性房地产',
  Goodwill: '商誉', IntangibleAssetsNetExcludingGoodwill: '无形资产净额（不含商誉）',
  IntangibleAssetsOtherThanGoodwill: '无形资产（不含商誉）', OperatingLeaseRightOfUseAsset: '经营租赁使用权资产',
  LongTermInvestments: '长期投资', OtherAssetsNoncurrent: '其他非流动资产', DeferredIncomeTaxAssetsNet: '递延所得税资产净额',
  Liabilities: '负债合计', TotalLiabilities: '负债合计', LiabilitiesCurrent: '流动负债合计', CurrentLiabilities: '流动负债合计',
  AccountsPayableCurrent: '应付账款', TradeAndOtherCurrentPayables: '应付账款及其他流动应付款',
  AccruedLiabilitiesCurrent: '应计负债（流动）', OtherLiabilitiesCurrent: '其他流动负债',
  LongTermDebtCurrent: '一年内到期的长期债务', ShortTermBorrowings: '短期借款',
  OperatingLeaseLiabilityCurrent: '经营租赁负债（流动）', EmployeeRelatedLiabilitiesCurrent: '职工相关流动负债',
  ContractWithCustomerLiabilityCurrent: '合同负债（流动）', IncomeTaxesPayableCurrent: '应付所得税（流动）',
  LiabilitiesNoncurrent: '非流动负债合计', NoncurrentLiabilities: '非流动负债合计',
  LongTermDebtNoncurrent: '长期债务（非流动）', OperatingLeaseLiabilityNoncurrent: '经营租赁负债（非流动）',
  OtherLiabilitiesNoncurrent: '其他非流动负债', DeferredIncomeTaxLiabilitiesNet: '递延所得税负债净额',
  ContractWithCustomerLiabilityNoncurrent: '合同负债（非流动）', CommonStockValue: '普通股股本',
  CommonStocksIncludingAdditionalPaidInCapital: '普通股股本及资本公积', AdditionalPaidInCapital: '资本公积',
  CommonStockSharesOutstanding: '发行在外普通股股数', CommonStockSharesIssued: '已发行普通股股数',
  CommonStockSharesAuthorized: '授权普通股股数', CommonStockParOrStatedValuePerShare: '普通股每股面值',
  EntityCommonStockSharesOutstanding: '发行在外普通股股数', IssuedCapital: '已发行股本', SharePremium: '股本溢价',
  RetainedEarningsAccumulatedDeficit: '留存收益（累计亏损）', RetainedEarnings: '留存收益',
  AccumulatedOtherComprehensiveIncomeLossNetOfTax: '累计其他综合收益（税后）', TreasuryStockValue: '库存股',
  StockholdersEquity: '股东权益', StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest: '股东权益（含少数股东权益）',
  Equity: '权益', EquityAttributableToOwnersOfParent: '归母权益', TotalEquity: '权益合计',
  LiabilitiesAndStockholdersEquity: '负债及股东权益合计', EquityAndLiabilities: '权益及负债合计', MinorityInterest: '少数股东权益',
  Revenue: '营业收入', Revenues: '营业收入', RevenueFromContractWithCustomerExcludingAssessedTax: '客户合同收入（不含代收税款）',
  RevenueFromContractWithCustomerIncludingAssessedTax: '客户合同收入（含代收税款）',
  SalesRevenueNet: '销售收入净额', SalesRevenueGoodsNet: '商品销售净收入', SalesRevenueServicesNet: '服务净收入', NetSales: '销售净额',
  CostOfRevenue: '营业成本', CostOfGoodsAndServicesSold: '商品及服务成本', CostOfGoodsSold: '商品销售成本', CostOfSales: '销售成本',
  GrossProfit: '毛利润', OperatingExpenses: '经营费用', ResearchAndDevelopmentExpense: '研发费用', ResearchAndDevelopmentExpenses: '研发费用',
  SellingGeneralAndAdministrativeExpense: '销售及管理费用', GeneralAndAdministrativeExpense: '一般及管理费用',
  SellingAndMarketingExpense: '销售及营销费用', SellingExpense: '销售费用', OperatingLeaseCost: '经营租赁成本',
  OtherNonoperatingIncomeExpense: '其他非经营损益', NonoperatingIncomeExpense: '非经营损益',
  InterestExpense: '利息支出', InterestIncomeExpenseNet: '利息收支净额', FinanceCosts: '财务费用',
  FinanceIncome: '财务收入', InvestmentGain: '投资收益', IncomeTaxExpenseBenefit: '所得税费用（收益）',
  IncomeTaxExpenseContinuingOperations: '持续经营所得税费用', EffectiveIncomeTaxRateContinuingOperations: '持续经营有效税率',
  OperatingIncomeLoss: '营业利润（亏损）', OperatingProfit: '营业利润', OperatingProfitLoss: '营业利润（亏损）',
  ProfitLossFromOperatingActivities: '经营活动损益', IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest: '持续经营税前利润（扣除特殊项及少数股东损益前）',
  ProfitLossBeforeTax: '税前损益', ProfitBeforeTax: '税前利润', NetIncomeLoss: '净利润（亏损）', ProfitLoss: '本期损益',
  ProfitForPeriod: '本期利润', ProfitOwners: '归母利润', ProfitLossAttributableToOwnersOfParent: '归母损益',
  NetIncomeLossAvailableToCommonStockholdersBasic: '归属普通股股东的净利润（基本）', NetIncomeLossAttributableToParent: '归母净利润',
  EarningsPerShareBasic: '基本每股收益', EarningsPerShareDiluted: '稀释每股收益',
  BasicEarningsLossPerShare: '基本每股收益', DilutedEarningsLossPerShare: '稀释每股收益',
  WeightedAverageNumberOfSharesOutstandingBasic: '基本加权平均股数', WeightedAverageNumberOfDilutedSharesOutstanding: '稀释加权平均股数',
  WeightedAverageNumberOfOrdinarySharesOutstanding: '加权平均普通股股数',
  WeightedAverageNumberOfDilutedOrdinarySharesOutstanding: '稀释加权平均普通股股数',
}

export function subject(concept: string, original: string) {
  const code = concept.replace(/^ifrs-full_/, '').split(':')[0]
  return Object.hasOwn(concepts, code) ? concepts[code] : original
}

// These labels describe the printed cash flow contribution, not a natural-sign balance change.
const cashLabels:Record<string,string> = {
  NetIncomeLoss:'净利润（亏损）', DeferredIncomeTaxesAndTaxCredits:'递延所得税', DeferredIncomeTaxExpenseBenefit:'递延所得税费用（收益）',
  DebtAndEquitySecuritiesGainLoss:'债权及权益证券损失（收益）净额', OtherNoncashIncomeExpense:'其他非现金调整',
  IncreaseDecreaseInAccountsReceivable:'应收账款变动', IncreaseDecreaseInInventories:'存货变动', IncreaseDecreaseInIncomeTaxes:'所得税净额变动',
  IncreaseDecreaseInOtherOperatingAssets:'其他经营资产变动', IncreaseDecreaseInAccountsPayable:'应付账款变动',
  IncreaseDecreaseInAccruedLiabilities:'应计费用及其他负债变动', IncreaseDecreaseInContractWithCustomerLiability:'递延收入变动',
  PaymentsToAcquireMarketableSecurities:'购买有价证券', ProceedsFromSaleAndMaturityOfMarketableSecurities:'有价证券到期及出售所得',
  PaymentsToAcquireOtherInvestments:'购买其他投资', ProceedsFromSaleAndMaturityOfOtherInvestments:'其他投资到期及出售所得',
  AcquisitionsNetOfCashAcquiredAndPurchasesOfIntangibleAndOtherAssets:'收购净支出及购买无形等资产',
  PaymentsForProceedsFromOtherInvestingActivities:'其他投资活动现金流',
  NetProceedsPaymentsRelatedToStockBasedAwardActivities:'股份奖励相关净收支',
  PaymentsOfOrdinaryDividends:'支付股利', ProceedsFromIssuanceOfConvertiblePreferredStock:'发行可转换优先股所得',
  ProceedsFromDebtNetOfIssuanceCosts:'发行债务所得净额', RepaymentsOfDebtAndCapitalLeaseObligations:'偿还债务及资本租赁款',
  ProceedsFromMinorityShareholders:'少数股东投入', CapitalExpendituresIncurredButNotYetPaid:'已发生尚未支付的资本开支',
  PaymentsRelatedToTaxWithholdingForShareBasedCompensation:'股份支付相关代扣税款',
  IncomeTaxesPaidNet:'支付所得税净额', InterestPaidNet:'支付利息净额', OtherDepreciationAndAmortization:'其他折旧及摊销',
}
export function cashSubject(code:string, original:string, slot?:string) {
  if (slot && code.startsWith('Cash')) return (slot==='opening'?'期初':'期末') +
    (original.toLowerCase().includes('restricted') ? '现金及等价物（含受限现金）' : '现金及现金等价物')
  return Object.hasOwn(cashLabels,code) ? cashLabels[code] : subject(code,original)
}
export const groupOrder = ['经营活动','投资活动','筹资活动','现金变动与调节','补充披露','资产','负债','所有者权益','收入与成本','费用与损益','利润与每股收益']
export const scales = { 百万: 1e6, 亿: 1e8, 原值: 1 }
export type Scale = keyof typeof scales
const units: Record<string,string> = {
  USD:'美元', CNY:'人民币', HKD:'港元', EUR:'欧元', JPY:'日元', KRW:'韩元', TWD:'新台币',
  GBP:'英镑', CAD:'加元', AUD:'澳元', INR:'卢比', CHF:'瑞郎', SGD:'新加坡元'
}
export function displayUnit(unit: string, scale: Scale) {
  if (Object.hasOwn(units, unit)) {
    return {divisor: scales[scale], text: (scale === '原值' ? '' : scale) + units[unit]}
  }
  const perShare = unit.match(/^([A-Z]{3})\/shares$/)
  if (perShare) return {divisor:1, text:(units[perShare[1]] || perShare[1]) + '/股'}
  const text = ({shares:'股', SH:'股', pure:'比率'} as Record<string,string>)[unit]
  return {divisor:1, text:text || unit}
}

export function amount(value: unknown, divisor: number, quote = false) {
  if (value == null || String(value).trim() === '') return '—'
  const raw = String(value).trim()
  const match = raw.match(/^([+-]?\d+)(?:\.(\d*))?(?:e([+-]?\d+))?$/i)
  if (!match) return raw
  const exponent = Number(match[3] || 0) - Math.log10(divisor)
  const fraction = match[2] || ''
  const precise = match[1] + (fraction ? '.' + fraction : '') + 'e' + exponent
  const n = Math.abs(Number(raw) / divisor)
  const places = n > 0 && n < 1 ? Math.min(12, 3 - Math.floor(Math.log10(n))) : 2
  if (quote) return displayNumber(value, places)
  if (divisor === 1) return displayNumber(value, Math.max(0,Math.min(20,fraction.length-exponent)))
  const rounded = displayNumber(precise, places)
  return rounded.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '')
}

export function periodKind(start?: string, end?: string, form?:string, reportEnd?:string) {
  if (!start) return '期末余额'
  const days = (Date.parse(end || '') - Date.parse(start)) / 86400000 + 1
  if (days >= 75 && days <= 105) return '单季'
  if (days >= 160 && days <= 200) return '半年累计'
  if (days >= 245 && days <= 295) return '九个月累计'
  if (days >= 340 && days <= 390) {
    // A 10-Q can show the same twelve-month window for several years.
    // Permit a 52/53-week fiscal calendar but not a different fiscal quarter.
    if (/^10-Q(?:\/A)?$/.test(form||'') && reportEnd && end) {
      const gap = (Date.parse(reportEnd) - Date.parse(end)) / 86400000
      if (gap >= 0 && Math.abs(gap - Math.round(gap / 365.25) * 365.25) <= 10) return '滚动十二个月'
    }
    return '全年'
  }
  return '其他期间'
}
