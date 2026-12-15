import { displayLocale, uiText } from '../i18n/locale';
import {type ReactNode} from 'react';
import {ArrowRight,Bookmark,ChevronDown,GitBranch,Layers3} from 'lucide-react';
import {editable, type QuestionGroup, type ResearchRecord} from './questionGroups';

export function day(value?:string|null){
  return value?.slice(0,10)||'日期未记录';
}
export function activityDate(row:ResearchRecord,withTime=false){
  const value=row.activity_at||row.date;
  if(!value)return '日期未记录';
  const date=new Date(value);
  if(!Number.isFinite(date.getTime()))return '日期未记录';
  if(withTime)return date.toLocaleString(displayLocale,{hour12:false});
  return date.toLocaleDateString(displayLocale);
}
export function recordName(r:ResearchRecord){
  return r.title+(r.version?' · v'+r.version:'')+' · '+r.status;
}

type Props={
  group:QuestionGroup; expanded:boolean; toggle:()=>void; follow:(r:ResearchRecord)=>void;
  renderRow:(r:ResearchRecord,matched:boolean,openingTitle:string)=>ReactNode; showMatches:boolean; organize:(r:ResearchRecord)=>void;
};
export function QuestionTimeline({group,expanded,toggle,follow,renderRow,showMatches,organize}:Props){
  const {primary,records,hits,editions,ordered}=group;
  const reference=ordered.find(r=>r.is_reference);
  const report=ordered.find(r=>r.record_state==='submitted_report');
  const answer=ordered.find(r=>r.record_state==='submitted_answer');
  const latest=records[0];
  const firstEditable=ordered.find(editable);
  const counts=[
    ['报告',records.filter(r=>r.record_state==='submitted_report').length],
    ['问答',records.filter(r=>r.record_state==='submitted_answer').length],
  ] as const;
  const flags=[
    ['运行中','running',records.filter(r=>r.running)],
    ['待处理','attention',records.filter(r=>r.attention)],
    ['待核实','unknown',records.filter(r=>r.record_state==='unknown')],
  ] as const;
  const shortcuts=[...new Set([primary,report,answer].filter((r):r is ResearchRecord=>!!r))];
  const hitKeys=new Set(hits.map(r=>r.key));
  const openings=editions.reduce((n,e)=>n+e.openings.length,0);
  const mainTitle=primary.title,question=primary.question?.trim();
  const titles=new Set(records.map(r=>r.title)).size;
  return <section className="qg-question">
    <div className="qg-meta"><span>{primary.origin}</span><span>{primary.project}</span>
      <span className="qg-time">{uiText("最近活动") + " "}{activityDate(latest)}</span></div>
    <h2><a href={primary.url} title={mainTitle}>{mainTitle}</a></h2>
    {question&&question!==mainTitle&&<div className="qg-subtitle" title={question}>{question}</div>}
    {primary.note&&<small>{primary.note}</small>}
    <div className="qg-summary">
      <span><Layers3 size={15}/>{editions.length}{" " + uiText("期 ·") + " "}{openings}{" " + uiText("次开题 ·") + " "}{records.length}{" " + uiText("条记录")}</span>
      {titles>1&&<span>{titles}{" " + uiText("个历史标题")}</span>}
      {counts.some(([,n])=>n>0)&&<span>{uiText("已提交") + " "}{counts.filter(([,n])=>n).map(([type,n])=>type+' '+n).join(' · ')}</span>}
      {flags.map(([name,kind,rows])=>rows.length>0&&<a key={kind} className={'qg-flag qg-'+kind} href={kind==='running'&&rows[0].activityUrl?rows[0].activityUrl:rows[0].url}
        title={uiText("打开最近一条")+name+uiText("记录")}>{name} {rows.length}</a>)}
    </div>
    <div className="qg-tools">
      {shortcuts.map(r=><a key={r.key} className="qg-open" href={r.url} title={recordName(r)}>
        {r===reference&&<><Bookmark size={14}/>{uiText("我的参考 ·") + " "}</>}
        {r===report?uiText("打开报告"):r===answer?uiText("打开问答"):r.report?uiText("查看稿件"):uiText("查看记录")}
        {r.version?' v'+r.version:''}<ArrowRight size={14}/></a>)}
      {!shortcuts.some(r=>r.record_state?.startsWith('submitted_'))&&<span>{primary.status}</span>}
      {firstEditable&&<button onClick={()=>follow(firstEditable)}><GitBranch size={14}/>{uiText("追踪新一期")}</button>}
      {records.length===1&&editable(primary)&&<button onClick={()=>organize(primary)}>{uiText("整理")}</button>}
      <button className="qg-toggle" aria-expanded={expanded} onClick={toggle}>{expanded?uiText("收起记录"):uiText("展开全部记录")}<ChevronDown size={15}/></button>
    </div>
    {latest!==primary&&!shortcuts.includes(latest)&&<div className="qg-latest">{uiText("最近一次 ·") + " "}<a href={latest.url}>{latest.status} · {latest.title}</a></div>}
    {showMatches&&!expanded&&<div className="qg-hits">
      <small>{uiText("符合筛选的记录 ·") + " "}{hits.length}</small>
      {hits.slice(0,3).map(r=><a key={r.key} href={r.url}>{recordName(r)} · {day(r.research_as_of||r.date)}</a>)}
      {hits.length>3&&<button onClick={toggle}>{uiText("展开查看其余") + " "}{hits.length-3}{" " + uiText("条匹配")}</button>}
    </div>}
    {expanded&&question&&question!==mainTitle&&<details className="qg-original"><summary>{uiText("完整原问")}</summary><p>{question}</p></details>}
    {expanded&&<div className="qg-timeline">
      {editions.map(({first,openings:sets})=><section className="qg-edition" key={first.key}>
        <h3>{first.research_as_of?(uiText("截至") + " ")+day(first.research_as_of):uiText("未记录截止日")}
          <small>{sets.length}{" " + uiText("次开题")}{first.question_relation==='linked'?(" " + uiText("· 手动关联")):first.question_relation==='separate'?(" " + uiText("· 独立收纳")):''}</small></h3>
        {sets.map(rows=><section className="qg-opening" key={rows[0].key}>
          <div className="qg-opening-title">{rows[0].title} <small>{rows.length}{" " + uiText("条记录")}</small></div>
          {rows[0].question&&rows[0].question.trim()!==question&&rows[0].question!==rows[0].title&&<p>{rows[0].question}</p>}
          {rows.map(r=>renderRow(r,showMatches&&hitKeys.has(r.key),rows[0].title))}
        </section>)}
      </section>)}
    </div>}
  </section>;
}
