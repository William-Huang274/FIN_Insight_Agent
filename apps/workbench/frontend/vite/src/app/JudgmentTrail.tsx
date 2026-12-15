import { uiText } from '../i18n/locale';
import Decimal from 'decimal.js';
import {useState} from 'react';
import './judgment-trail.css';

const labels = {retain:uiText("保留"), revise:uiText("修正"), reject:uiText("不沿用"), open:uiText("待核对"), background:uiText("仅作背景")};
type Change = {status:keyof typeof labels; view:string; reason:string; next_check:string; receipt:string};
export type ReadView = {
  cash?:CashPair; trials?:Trial[];
  ref:string; title:string; revision:number; url:string; receipt:string;
  excerpt:string; changes:Change[]; updates:number; linked:boolean; warning:boolean;
};

type CashPoint = {period:string; net:string};
type CashPair = {base:CashPoint; target:CashPoint; unit:string; change:string};
type Trial = {ref:string; alternate:string; change:string; flips:boolean};

function amount(value:string) {
  const number=new Decimal(value);
  if(number.isZero())return '0';
  if(number.abs().lt('0.005'))return number.toSignificantDigits(3).toString();
  const [d,f]=number.toDecimalPlaces(2).toFixed().split('.');
  return d.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(f?'.'+f:'');
}

function cash(point:CashPoint) {
  const n = new Decimal(point.net);
  return n.isZero()?'收支相抵':(n.isNeg()?'缺口 ':'余量 ')+amount(n.abs().toString());
}

function delta(value:string) {
  const n=new Decimal(value);
  return n.isZero()?'持平':(n.isNeg()?'减少 ':'增加 ')+amount(n.abs().toString());
}

function Source({row}:{row:ReadView}) {
  const title=row.title+' · v'+row.revision;
  return row.url.startsWith('/workspace/projects?')?
    <a href={row.url} target="_blank" rel="noreferrer">{title} ↗</a>:<span>{title}</span>;
}

function CashChecks({rows}:{rows:ReadView[]}) {
  const pairs=rows.filter(r=>r.cash);
  if(!pairs.length)return null;
  const reversal=pairs.some(r=>r.trials?.some(t=>t.flips));
  return <details className="jt-basis" data-alert={reversal}>
    <summary>{reversal?uiText("更换基期后，余量变化方向会反转"):uiText("核对模型基期与试算")} <small>{uiText("已读") + " "}{pairs.length}{" " + uiText("版")}</small></summary>
    <p>{uiText("现金余量为经营现金减现金购建。按读取时的假设重算，未修改模型。")}</p>
    {pairs.map(row=>{
      const {base,target,unit,change}=row.cash!;
      const point=base.period===target.period&&new Decimal(change).isZero();
      return <section key={row.ref}>
        <strong><Source row={row}/></strong>
        <div className="jt-cash-pair">
          {!point&&<span>{uiText("基期 ·") + " "}{base.period}<b>{cash(base)}</b></span>}
          <span>{uiText("试算 ·") + " "}{target.period}<b>{cash(target)}</b></span>
          {!point&&<span>{uiText("同版余量变化")}<b>{delta(change)}</b></span>}
          <small>{uiText("单位 ·") + " "}{unit}</small>
        </div>
        {row.warning&&<p>{uiText("该版有更正或后续修订，请回看来源。")}</p>}
        {row.trials?.map(t=>{
          const alt=pairs.find(r=>r.ref===t.alternate);
          if(!alt?.cash||row.ref!==t.ref||alt.cash.unit!==unit)return null;
          const against=alt.cash.target;
          return <div className="jt-rebase" key={alt.ref}>
            <strong>{t.flips?uiText("换一个基期，方向相反"):uiText("换一个基期，差额改变")}</strong>
            <p>{uiText("保持") + " "}{target.period}{" " + uiText("的试算不变。如果改用") + " "}{against.period}{" " + uiText("的")}{cash(against)}{" " + uiText("作参照， 现金余量将")}{delta(t.change)} {unit}。</p>
            <Source row={alt}/>
            <small>{uiText("仅作敏感性检查。使用前需确认主体、期间和付款口径一致。")}</small>
          </div>;
        })}
      </section>;
    })}
  </details>;
}

function Position({change}:{change:Change}) {
  return <dl>
    <dt>{uiText("原判断")}</dt><dd>{change.view}</dd>
    <dt>{uiText("本轮意见")}</dt><dd>{change.reason}</dd>
    <dt>{uiText("改判条件")}</dt><dd>{change.next_check}</dd>
  </dl>;
}

function preview(text:string) {
  // Compact plain text here. Keep the exact read window in the disclosure.
  const lines=text.split('\n').map(l=>l.trim()).filter(l=>l&&!/^#{1,6}\s/.test(l));
  return (lines.join(' ')||text).replace(/\[([^\]]+)\]\([^)]+\)/g,'$1')
    .replace(/\*\*|\x60/g,'').trim()||text;
}

function Version({row,final}:{row:ReadView;final:boolean}) {
  const current=row.changes.at(-1);
  return <li>
    <div className="jt-title">
      <span data-state={current?.status||'unknown'}>{current?labels[current.status]:uiText("未表态")}</span>
      <strong>{row.title} · v{row.revision}</strong>
      {final&&<small>{row.linked?uiText("回答含来源链接"):uiText("未见来源链接")}</small>}
    </div>
    {row.warning&&<p>{uiText("有修订或纠偏记录，请核对当前版本。")}</p>}
    {current?<Position change={current}/>:<p className="jt-preview">{preview(row.excerpt)}</p>}
    <details><summary>{uiText("核对已读版本")}{row.updates>1?uiText("与历次意见"):''}</summary>
      <p className="jt-original">{row.excerpt}</p>
      <small>{uiText("读取回执") + " "}{row.receipt}</small>
      {row.url.startsWith('/workspace/projects?')&&<a href={row.url} target="_blank" rel="noreferrer">{uiText("打开项目条目 ↗")}</a>}
      {row.updates>1&&<p>{uiText("共") + " "}{row.updates}{" " + uiText("次表态，按时间倒序展示最近") + " "}{row.changes.length}{" " + uiText("次。")}</p>}
      {row.changes.slice().reverse().map((c,i)=><div key={c.receipt}>
        <small>{uiText("第") + " "}{row.updates-i}{" " + uiText("次 ·") + " "}{labels[c.status]} · {c.receipt}</small>
        {i!==0&&<Position change={c}/>}
      </div>)}
    </details>
  </li>;
}

export function JudgmentTrail({rows,final,follow}:{rows:ReadView[];final:boolean;follow?:()=>void}) {
  const [expanded,setExpanded]=useState(false);
  const [filter,setFilter]=useState('all');
  const pending=rows.filter(r=>!r.changes.length||r.changes.at(-1)?.status==='open');
  const unlinked=rows.filter(r=>!r.linked);
  const shown=filter==='pending'?pending:filter==='links'&&final?unlinked:rows;
  return <section className="jt-panel" aria-label={uiText("判断与分歧")}>
    <button type="button" className="jt-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
      <strong>{uiText("判断与分歧")}</strong><span>{uiText("已读") + " "}{rows.length}{" " + uiText("版")}</span>
      <span>{uiText("待核对或未表态") + " "}{pending.length}</span>
      <span className="jt-arrow">{expanded?uiText("收起 ▴"):uiText("展开 ▾")}</span>
    </button>
    <CashChecks rows={rows}/>
    {expanded&&<>
      <p>{uiText("仅记录本次研究与续研实际读过的项目版本。意见来自阶段底稿，未表态代表没有单独登记。链接只反映原地址是否出现在回答中，不代表采纳。")}</p>
      <div className="jt-actions">
        <button type="button" aria-pressed={filter==='all'} onClick={()=>setFilter('all')}>{uiText("全部") + " "}{rows.length}</button>
        <button type="button" aria-pressed={filter==='pending'} onClick={()=>setFilter('pending')}>{uiText("待核对或未表态") + " "}{pending.length}</button>
        {final&&<button type="button" aria-pressed={filter==='links'} onClick={()=>setFilter('links')}>{uiText("未见来源链接") + " "}{unlinked.length}</button>}
        {follow&&<button type="button" onClick={follow}>{uiText("起草追问")}</button>}
      </div>
      {shown.length?<ul>{shown.map(r=><Version key={r.ref} row={r} final={final}/>)}</ul>:<p>{uiText("当前没有符合条件的版本。")}</p>}
    </>}
  </section>;
}
