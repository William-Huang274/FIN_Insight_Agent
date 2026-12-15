import { uiText } from '../i18n/locale';
import {ReadingLink} from './ResearchMarkdown';
import { useMemo, useState } from "react";
import { parsePatch } from "diff";
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from "remark-gfm";
import { remarkBoundCitations } from "./remarkBoundCitations";
import { ReportNote } from './ReportNote';
import type { ReportDiff } from "../api/reportSessions";
import './bound-citations.css';

/** Interpret the server's immutable patch with jsdiff; never regenerate report text. */
export function ReportDiffView({ value, proseOnly=false }: { value: ReportDiff; proseOnly?:boolean }) {
  const [context, setContext] = useState(false);
  const parsed = useMemo(() => {
    try { return { hunks: parsePatch(value.diff).flatMap(p => p.hunks), error: "" }; }
    catch { return { hunks: [], error: "无法呈现这份差异，请展开原始记录核对。" }; }
  }, [value.diff]);
  return <section className="fs-diff" aria-label={uiText("报告修订前后对照")}>
    <header><div><strong>v{value.before_version} → v{value.after_version}</strong><span>{parsed.hunks.length}{" " + uiText("处变化")}{proseOnly ? (" " + uiText("· 正文对照")) : ` · ${value.citations_changed ? "引用有变化" : "引用未变"} · ${value.charts_changed ? "图表有变化" : "图表未变"}`}</span></div>
      <label><input type="checkbox" checked={context} onChange={e => setContext(e.target.checked)} />{uiText("显示邻近上下文")}</label></header>
    {value.reason && <details className="fs-diff-reason"><summary>{uiText("修订请求与基线说明")}</summary><p>{value.reason}</p></details>}
    {parsed.error && <p role="alert">{parsed.error}</p>}
    {!value.diff && <p>{uiText("报告正文没有变化。")}</p>}
    {parsed.hunks.map((h, i) => <div className="fs-diff-pair" key={i}>{["before", "after"].map(side => {
      const sign = side === "before" ? "-" : "+";
      const ids=(side==='before'?value.before_citation_ids:value.after_citation_ids)||[];
      const text = h.lines.filter(line => line.startsWith(sign) || line.startsWith(" ")).map(line => context || line.startsWith(sign) ? line.slice(1) : "").join("\n").trim();
      return <section key={side} className={`fs-diff-side ${side}`} aria-label={side === "before" ? uiText("修订前") : uiText("修订后")}>
        <h4>{side === "before" ? uiText("修订前") : uiText("修订后")} <span>v{side === "before" ? value.before_version : value.after_version}{" " + uiText("· 第") + " "}{i + 1}{" " + uiText("处")}</span></h4>
        <div className="fs-diff-prose"><ReactMarkdown remarkPlugins={[remarkGfm, [remarkBoundCitations, { ids }]]} skipHtml components={{ table: ({children}) => <div className="fs-report-table" role="region" aria-label={uiText("版本对照数据表，可横向滚动")} tabIndex={0}><table>{children}</table></div>, blockquote: ({children}) => <ReportNote>{children}</ReportNote>, img: ({alt}) => <span>{alt}</span>, a: ({children,href,node}) => href?.startsWith('#claim:')?<sup title={uiText("编号对应此版本；切换到该版本可查看引用依据。")}>[{children}]</sup>:<ReadingLink node={node} href={href}>{children}</ReadingLink> }}>{text || (side === "before" ? uiText("此处为新增内容。") : uiText("此处内容已删除。"))}</ReactMarkdown></div>
      </section>;
    })}</div>)}
    <details className="fs-diff-raw"><summary>{uiText("原始差异记录")}</summary><pre>{value.diff}</pre></details>
  </section>;
}
