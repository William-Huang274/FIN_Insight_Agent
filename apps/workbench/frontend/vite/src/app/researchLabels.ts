import { uiText } from '../i18n/locale';
import type { Citation, Source } from "../api/reportSessions";

// Shared legacy branch aliases; unknown/new branches keep a descriptive prefix.
export const branchName: Record<string, string> = { Q1: uiText("收入、利润与现金"), Q2: uiText("客户需求质量"), Q3: uiText("量价与产品组合"),
  Q4: uiText("架构更新与交付"), Q5: uiText("供应链与成本"), Q6: uiText("模型与算力需求"), Q7: uiText("出口管制"), Q8: uiText("同行竞争"), Q9: uiText("反证与替代解释") };

export const roleName=(actor:string)=>branchName[actor.replace(/^specialist:/,'').split('_')[0]] ||
  ({conversation:uiText("研究助理"),user_context:uiText("用户"),lead:uiText("研究负责人"),specialist:uiText("研究员"),verifier:uiText("底稿核验"),counter:uiText("反证审查"),synthesis:uiText("综合研究"),writer:uiText("报告写作"),
    'issuer-financials-analyst':uiText("财务与现金流研究员"),'ma-comparability-analyst':uiText("并购与可比性研究员")} as Record<string,string>)[actor] || actor;

/** Display aliases only. Canonical identifiers remain intact for all requests. */
export const claimTitle = (id: string, citations: Record<string, Citation>) =>
  citations[id]?.claim.statement?.trim() || uiText("研究判断（引用编号 {0}）", id);
export const claimLabel = (id: string, citations: Record<string, Citation>) =>
  uiText("研究判断：{0}", claimTitle(id, citations));
export const sourceKind = (source: Source) => ({
  source_bound_passage: "原文摘录", reviewed_evidence: "已审阅资料", numeric_fact: "财务数据",
  non_authoritative_metric: "来源绑定计算", typed_gap: "数据边界记录",
} as Record<string, string>)[source.result_state || ""] || "研究来源";
export const sourceTitle = (source: Source) =>
  source.title && source.title !== source.source_id ? source.title : source.ticker || source.metric_id ? [source.ticker, source.metric_id, source.period_end].filter(Boolean).join(" · ") : uiText("{0}（来源编号 {1}）", sourceKind(source), source.source_id);
