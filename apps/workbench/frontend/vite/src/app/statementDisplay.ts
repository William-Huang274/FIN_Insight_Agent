import { english, uiText } from '../i18n/locale';
import {displayNumber} from './FinancialDataViews'

// Display labels only. The underlying taxonomy, concept, unit and source identify a fact.
const concepts: Record<string, string> = {
  NetCashProvidedByUsedInOperatingActivities: uiText("经营活动现金净流量"),
  CashFlowsFromUsedInOperatingActivities: uiText("经营活动现金净流量"),
  Depreciation: uiText("折旧"),
  DepreciationDepletionAndAmortization: uiText("折旧、折耗及摊销"),
  DepreciationDepletionAndAmortizationPropertyPlantAndEquipment: uiText("固定资产折旧、折耗及摊销"),
  AmortizationOfIntangibleAssets: uiText("无形资产摊销"),
  ShareBasedCompensation: uiText("股份支付费用"),
  IncreaseDecreaseInAccountsReceivable: uiText("应收账款增加（减少）"),
  IncreaseDecreaseInInventories: uiText("存货增加（减少）"),
  IncreaseDecreaseInAccountsPayable: uiText("应付账款增加（减少）"),
  NetCashProvidedByUsedInInvestingActivities: uiText("投资活动现金净流量"),
  CashFlowsFromUsedInInvestingActivities: uiText("投资活动现金净流量"),
  PaymentsToAcquirePropertyPlantAndEquipment: uiText("购建固定资产支付的现金"),
  PurchaseOfPropertyPlantAndEquipment: uiText("购建固定资产"),
  PaymentsToAcquireProductiveAssets: uiText("购建生产性资产支出"),
  PaymentsToAcquireBusinessesNetOfCashAcquired: uiText("收购业务支付的现金净额"),
  PaymentsToAcquireInvestments: uiText("购入投资支付的现金"),
  ProceedsFromSaleMaturityAndCollectionsOfInvestments: uiText("出售、到期及收回投资所得"),
  PaymentsToAcquireAvailableForSaleSecuritiesDebt: uiText("购入可供出售债券支出"),
  ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities: uiText("可供出售证券到期及提前偿还所得"),
  ProceedsFromSaleOfAvailableForSaleSecuritiesDebt: uiText("出售可供出售债券所得"),
  NetCashProvidedByUsedInFinancingActivities: uiText("筹资活动现金净流量"),
  CashFlowsFromUsedInFinancingActivities: uiText("筹资活动现金净流量"),
  PaymentsForRepurchaseOfCommonStock: uiText("回购普通股支出"),
  PaymentsOfDividends: uiText("支付股利"),
  PaymentsOfDividendsCommonStock: uiText("支付普通股股利"),
  ProceedsFromIssuanceOfCommonStock: uiText("发行普通股所得"),
  ProceedsFromStockOptionsExercised: uiText("股票期权行权所得"),
  ProceedsFromPaymentsForOtherFinancingActivities: uiText("其他筹资活动收支净额"),
  ProceedsFromIssuanceOfLongTermDebt: uiText("发行长期债务所得"),
  RepaymentsOfLongTermDebt: uiText("偿还长期债务"),
  CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect: uiText("现金及等价物净变动（含受限现金及汇率影响）"),
  CashAndCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect: uiText("现金及等价物净变动（含汇率影响）"),
  IncreaseDecreaseInCashAndCashEquivalents: uiText("现金及现金等价物净变动"),
  EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents: uiText("汇率变动对现金及等价物的影响（含受限现金）"),
  Assets: uiText("资产总计"), TotalAssets: uiText("资产总计"), AssetsCurrent: uiText("流动资产合计"), CurrentAssets: uiText("流动资产合计"),
  CashAndCashEquivalentsAtCarryingValue: uiText("现金及现金等价物账面价值"),
  CashAndCashEquivalents: uiText("现金及现金等价物"), CashCashEquivalentsAndShortTermInvestments: uiText("现金、现金等价物及短期投资"),
  ShortTermInvestments: uiText("短期投资"), MarketableSecuritiesCurrent: uiText("有价证券（流动）"),
  AccountsReceivableNetCurrent: uiText("应收账款净额"), TradeAndOtherCurrentReceivables: uiText("应收账款及其他流动应收款"),
  InventoryNet: uiText("存货净额"), Inventories: uiText("存货"), PrepaidExpenseCurrent: uiText("预付费用"), OtherAssetsCurrent: uiText("其他流动资产"),
  AssetsNoncurrent: uiText("非流动资产合计"), NoncurrentAssets: uiText("非流动资产合计"),
  PropertyPlantAndEquipmentNet: uiText("固定资产净额"), PropertyPlantAndEquipment: uiText("固定资产"), InvestmentProperty: uiText("投资性房地产"),
  Goodwill: uiText("商誉"), IntangibleAssetsNetExcludingGoodwill: uiText("无形资产净额（不含商誉）"),
  IntangibleAssetsOtherThanGoodwill: uiText("无形资产（不含商誉）"), OperatingLeaseRightOfUseAsset: uiText("经营租赁使用权资产"),
  LongTermInvestments: uiText("长期投资"), OtherAssetsNoncurrent: uiText("其他非流动资产"), DeferredIncomeTaxAssetsNet: uiText("递延所得税资产净额"),
  Liabilities: uiText("负债合计"), TotalLiabilities: uiText("负债合计"), LiabilitiesCurrent: uiText("流动负债合计"), CurrentLiabilities: uiText("流动负债合计"),
  AccountsPayableCurrent: uiText("应付账款"), TradeAndOtherCurrentPayables: uiText("应付账款及其他流动应付款"),
  AccruedLiabilitiesCurrent: uiText("应计负债（流动）"), OtherLiabilitiesCurrent: uiText("其他流动负债"),
  LongTermDebtCurrent: uiText("一年内到期的长期债务"), ShortTermBorrowings: uiText("短期借款"),
  OperatingLeaseLiabilityCurrent: uiText("经营租赁负债（流动）"), EmployeeRelatedLiabilitiesCurrent: uiText("职工相关流动负债"),
  ContractWithCustomerLiabilityCurrent: uiText("合同负债（流动）"), IncomeTaxesPayableCurrent: uiText("应付所得税（流动）"),
  LiabilitiesNoncurrent: uiText("非流动负债合计"), NoncurrentLiabilities: uiText("非流动负债合计"),
  LongTermDebtNoncurrent: uiText("长期债务（非流动）"), OperatingLeaseLiabilityNoncurrent: uiText("经营租赁负债（非流动）"),
  OtherLiabilitiesNoncurrent: uiText("其他非流动负债"), DeferredIncomeTaxLiabilitiesNet: uiText("递延所得税负债净额"),
  ContractWithCustomerLiabilityNoncurrent: uiText("合同负债（非流动）"), CommonStockValue: uiText("普通股股本"),
  CommonStocksIncludingAdditionalPaidInCapital: uiText("普通股股本及资本公积"), AdditionalPaidInCapital: uiText("资本公积"),
  CommonStockSharesOutstanding: uiText("发行在外普通股股数"), CommonStockSharesIssued: uiText("已发行普通股股数"),
  CommonStockSharesAuthorized: uiText("授权普通股股数"), CommonStockParOrStatedValuePerShare: uiText("普通股每股面值"),
  EntityCommonStockSharesOutstanding: uiText("发行在外普通股股数"), IssuedCapital: uiText("已发行股本"), SharePremium: uiText("股本溢价"),
  RetainedEarningsAccumulatedDeficit: uiText("留存收益（累计亏损）"), RetainedEarnings: uiText("留存收益"),
  AccumulatedOtherComprehensiveIncomeLossNetOfTax: uiText("累计其他综合收益（税后）"), TreasuryStockValue: uiText("库存股"),
  StockholdersEquity: uiText("股东权益"), StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest: uiText("股东权益（含少数股东权益）"),
  Equity: uiText("权益"), EquityAttributableToOwnersOfParent: uiText("归母权益"), TotalEquity: uiText("权益合计"),
  LiabilitiesAndStockholdersEquity: uiText("负债及股东权益合计"), EquityAndLiabilities: uiText("权益及负债合计"), MinorityInterest: uiText("少数股东权益"),
  Revenue: uiText("营业收入"), Revenues: uiText("营业收入"), RevenueFromContractWithCustomerExcludingAssessedTax: uiText("客户合同收入（不含代收税款）"),
  RevenueFromContractWithCustomerIncludingAssessedTax: uiText("客户合同收入（含代收税款）"),
  SalesRevenueNet: uiText("销售收入净额"), SalesRevenueGoodsNet: uiText("商品销售净收入"), SalesRevenueServicesNet: uiText("服务净收入"), NetSales: uiText("销售净额"),
  CostOfRevenue: uiText("营业成本"), CostOfGoodsAndServicesSold: uiText("商品及服务成本"), CostOfGoodsSold: uiText("商品销售成本"), CostOfSales: uiText("销售成本"),
  GrossProfit: uiText("毛利润"), OperatingExpenses: uiText("经营费用"), ResearchAndDevelopmentExpense: uiText("研发费用"), ResearchAndDevelopmentExpenses: uiText("研发费用"),
  SellingGeneralAndAdministrativeExpense: uiText("销售及管理费用"), GeneralAndAdministrativeExpense: uiText("一般及管理费用"),
  SellingAndMarketingExpense: uiText("销售及营销费用"), SellingExpense: uiText("销售费用"), OperatingLeaseCost: uiText("经营租赁成本"),
  OtherNonoperatingIncomeExpense: uiText("其他非经营损益"), NonoperatingIncomeExpense: uiText("非经营损益"),
  InterestExpense: uiText("利息支出"), InterestIncomeExpenseNet: uiText("利息收支净额"), FinanceCosts: uiText("财务费用"),
  FinanceIncome: uiText("财务收入"), InvestmentGain: uiText("投资收益"), IncomeTaxExpenseBenefit: uiText("所得税费用（收益）"),
  IncomeTaxExpenseContinuingOperations: uiText("持续经营所得税费用"), EffectiveIncomeTaxRateContinuingOperations: uiText("持续经营有效税率"),
  OperatingIncomeLoss: uiText("营业利润（亏损）"), OperatingProfit: uiText("营业利润"), OperatingProfitLoss: uiText("营业利润（亏损）"),
  ProfitLossFromOperatingActivities: uiText("经营活动损益"), IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest: uiText("持续经营税前利润（扣除特殊项及少数股东损益前）"),
  ProfitLossBeforeTax: uiText("税前损益"), ProfitBeforeTax: uiText("税前利润"), NetIncomeLoss: uiText("净利润（亏损）"), ProfitLoss: uiText("本期损益"),
  ProfitForPeriod: uiText("本期利润"), ProfitOwners: uiText("归母利润"), ProfitLossAttributableToOwnersOfParent: uiText("归母损益"),
  NetIncomeLossAvailableToCommonStockholdersBasic: uiText("归属普通股股东的净利润（基本）"), NetIncomeLossAttributableToParent: uiText("归母净利润"),
  EarningsPerShareBasic: uiText("基本每股收益"), EarningsPerShareDiluted: uiText("稀释每股收益"),
  BasicEarningsLossPerShare: uiText("基本每股收益"), DilutedEarningsLossPerShare: uiText("稀释每股收益"),
  WeightedAverageNumberOfSharesOutstandingBasic: uiText("基本加权平均股数"), WeightedAverageNumberOfDilutedSharesOutstanding: uiText("稀释加权平均股数"),
  WeightedAverageNumberOfOrdinarySharesOutstanding: uiText("加权平均普通股股数"),
  WeightedAverageNumberOfDilutedOrdinarySharesOutstanding: uiText("稀释加权平均普通股股数"),
}

export function subject(concept: string, original: string) {
  const code = concept.replace(/^ifrs-full_/, '').split(':')[0]
  return Object.hasOwn(concepts, code) ? concepts[code] : original
}

// These labels describe the printed cash flow contribution, not a natural-sign balance change.
const cashLabels:Record<string,string> = {
  NetIncomeLoss:uiText("净利润（亏损）"), DeferredIncomeTaxesAndTaxCredits:uiText("递延所得税"), DeferredIncomeTaxExpenseBenefit:uiText("递延所得税费用（收益）"),
  DebtAndEquitySecuritiesGainLoss:uiText("债权及权益证券损失（收益）净额"), OtherNoncashIncomeExpense:uiText("其他非现金调整"),
  IncreaseDecreaseInAccountsReceivable:uiText("应收账款变动"), IncreaseDecreaseInInventories:uiText("存货变动"), IncreaseDecreaseInIncomeTaxes:uiText("所得税净额变动"),
  IncreaseDecreaseInOtherOperatingAssets:uiText("其他经营资产变动"), IncreaseDecreaseInAccountsPayable:uiText("应付账款变动"),
  IncreaseDecreaseInAccruedLiabilities:uiText("应计费用及其他负债变动"), IncreaseDecreaseInContractWithCustomerLiability:uiText("递延收入变动"),
  PaymentsToAcquireMarketableSecurities:uiText("购买有价证券"), ProceedsFromSaleAndMaturityOfMarketableSecurities:uiText("有价证券到期及出售所得"),
  PaymentsToAcquireOtherInvestments:uiText("购买其他投资"), ProceedsFromSaleAndMaturityOfOtherInvestments:uiText("其他投资到期及出售所得"),
  AcquisitionsNetOfCashAcquiredAndPurchasesOfIntangibleAndOtherAssets:uiText("收购净支出及购买无形等资产"),
  PaymentsForProceedsFromOtherInvestingActivities:uiText("其他投资活动现金流"),
  NetProceedsPaymentsRelatedToStockBasedAwardActivities:uiText("股份奖励相关净收支"),
  PaymentsOfOrdinaryDividends:uiText("支付股利"), ProceedsFromIssuanceOfConvertiblePreferredStock:uiText("发行可转换优先股所得"),
  ProceedsFromDebtNetOfIssuanceCosts:uiText("发行债务所得净额"), RepaymentsOfDebtAndCapitalLeaseObligations:uiText("偿还债务及资本租赁款"),
  ProceedsFromMinorityShareholders:uiText("少数股东投入"), CapitalExpendituresIncurredButNotYetPaid:uiText("已发生尚未支付的资本开支"),
  PaymentsRelatedToTaxWithholdingForShareBasedCompensation:uiText("股份支付相关代扣税款"),
  IncomeTaxesPaidNet:uiText("支付所得税净额"), InterestPaidNet:uiText("支付利息净额"), OtherDepreciationAndAmortization:uiText("其他折旧及摊销"),
}
export function cashSubject(code:string, original:string, slot?:string) {
  if (slot && code.startsWith('Cash')) return (slot==='opening'?uiText("期初"):uiText("期末")) +
    (english?' ':'') + (original.toLowerCase().includes('restricted') ? uiText("现金及等价物（含受限现金）") : uiText("现金及现金等价物"))
  return Object.hasOwn(cashLabels,code) ? cashLabels[code] : subject(code,original)
}
export const groupOrder = ['经营活动','投资活动','筹资活动','现金变动与调节','补充披露','资产','负债','所有者权益','收入与成本','费用与损益','利润与每股收益']
export const scales = { 百万: 1e6, 亿: 1e8, 原值: 1 }
export type Scale = keyof typeof scales
const units: Record<string,string> = {
  USD:uiText("美元"), CNY:uiText("人民币"), HKD:uiText("港元"), EUR:uiText("欧元"), JPY:uiText("日元"), KRW:uiText("韩元"), TWD:uiText("新台币"),
  GBP:uiText("英镑"), CAD:uiText("加元"), AUD:uiText("澳元"), INR:uiText("卢比"), CHF:uiText("瑞郎"), SGD:uiText("新加坡元")
}
export function displayUnit(unit: string, scale: Scale) {
  if (Object.hasOwn(units, unit)) {
    return {divisor: scales[scale], text: english
      ? [unit, scale === '原值' ? '' : uiText(scale)].join(' ').trim()
      : (scale === '原值' ? '' : scale) + units[unit]}
  }
  const perShare = unit.match(/^([A-Z]{3})\/shares$/)
  if (perShare) return {divisor:1, text:(units[perShare[1]] || perShare[1]) + uiText("/股")}
  const text = ({shares:uiText("股"), SH:uiText("股"), pure:uiText("比率")} as Record<string,string>)[unit]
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
