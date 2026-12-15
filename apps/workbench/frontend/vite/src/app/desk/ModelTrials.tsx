import { displayLocale, uiText } from '../../i18n/locale';
import {useEffect,useMemo,useState} from 'react'
import {ArrowLeft,ArrowUpRight,History,CheckCircle2} from 'lucide-react'
import type Decimal from 'decimal.js'
import {cardOf,editionUrl,textOf,type Entry} from './records'
import {useDesk} from './workspace'
import {baseOf,trialReader,type Review} from './trialReview'
import './model-trials.css'

const fmt=(n:Decimal)=>n.toNumber().toLocaleString(displayLocale,{maximumFractionDigits:2})
const stateText=(e:Entry)=>e.state==='adopted'?uiText("已采用"):e.state==='rejected'?uiText("未采用"):uiText("待核实")
const drivers=[
  [uiText("采购"),uiText("订单金额与可取消比例能否解释未来采购？")],
  [uiText("交付"),uiText("交付量变化能否领先下一季设备投入？")],
  [uiText("确认"),uiText("验收与资产入账之间是否存在跨季差异？")],
  [uiText("付款"),uiText("付款节点和应付变化能否解释现金支出的偏差？")],
  [uiText("投用"),uiText("交付到实际投用的间隔如何影响收入起点？")],
  [uiText("折旧"),uiText("折旧起算时间和使用寿命变化对成本有多大影响？")],
  [uiText("其他"),uiText("哪些新增事实可以区分两种解释？")]
]

function groupOf(e:Entry){
  const s=baseOf(e)!
  return JSON.stringify([s.id,s.version,s.digest])
}
function summary(e:Entry){
  const m=e.brief.match(/· ([A-Z]+[0-9]+–[A-Z]+[0-9]+) · (.+?) · MAE ([0-9.]+) → ([0-9.]+)。/)
  const number=(s:string)=>Number(s).toLocaleString(displayLocale,{maximumFractionDigits:2})
  return m?<><span className="mt-idea">{e.brief.slice((m.index??0)+m[0].length)}</span><span>{m[1]} · {m[2]}</span><br/>MAE　{number(m[3])} → {number(m[4])}</>:e.brief||e.title
}

function Decision({entry:e,trial:t,onBusy,onSaved}:{entry:Entry;trial:Review;onBusy:(x:boolean)=>void;onSaved:(row:Entry)=>void}){
  const d=useDesk(),saved=e.action==='review'?e.reason.split('\n'):[]
  const [driver,choose]=useState(drivers.find(([k])=>k===saved[0])?.[0]||'其他')
  const [idea,type]=useState(saved[1]||''),[basis,explain]=useState(saved.slice(2).join('\n'))
  const [next,track]=useState(e.next_check||''),[state,set]=useState<Entry['state']>(['adopted','rejected'].includes(e.state)?e.state:'review')
  const [busy,wait]=useState(false),[note,tell]=useState(''),[confirm,accept]=useState(false)
  const critical=state==='adopted'||e.state==='adopted'
  const disabled=busy||d.locked||d.ro
  async function submit(){
    if(!idea.trim()||!basis.trim()||!next.trim())return tell('请记录假设、判断依据和下次复查条件。')
    wait(true);onBusy(true)
    try{
      const row=await d.write({id:e.id,base:e.revision,action:'review',confirm:critical&&confirm,
        reason:[driver,idea.trim(),basis.trim()].join('\n'),card:cardOf({...e,state,next_check:next.trim()})})
      onSaved(row)
      tell('已保存评审 v'+row.revision+'，工作簿公式未改动。');accept(false)
    }catch(err){tell(textOf(err))}finally{wait(false);onBusy(false)}
  }
  return <div className="mt-decision">
    <h3>{uiText("研究员判断")}</h3>
    <p>{uiText("记录可以被后续披露检验的假设。保存后，获授权的新会话能查阅判断依据与复查条件。")}</p>
    <fieldset disabled={disabled}>
      <label>{uiText("业务环节")}<select value={driver} onChange={ev=>choose(ev.target.value)}>{drivers.map(([k])=><option key={k}>{k}</option>)}</select></label>
      <label>{uiText("业务假设")}<input maxLength={230} value={idea} onChange={ev=>type(ev.target.value)} placeholder={drivers.find(([k])=>driver===k)?.[1]}/></label>
      <label>{uiText("评审决定")}<select value={state} onChange={ev=>{set(ev.target.value as Entry['state']);accept(false)}}>
        <option value="review">{uiText("继续跟踪")}</option><option value="rejected">{uiText("不采用")}</option><option value="adopted">{uiText("采用此候选")}</option>
      </select></label>
      <label>{uiText("判断依据")}<textarea rows={2} maxLength={600} value={basis} onChange={ev=>explain(ev.target.value)} placeholder={uiText("结合误差和披露证据，哪些结果支持或推翻假设？")}/></label>
      <label className="mt-wide">{uiText("下次复查条件")}<input maxLength={780} value={next} onChange={ev=>track(ev.target.value)} placeholder={uiText("下次跟踪哪项数据？达到什么条件时重新验证？")}/></label>
      {critical&&<label className="mt-wide mt-confirm"><input type="checkbox" checked={confirm} onChange={ev=>accept(ev.target.checked)}/>{uiText("确认更改") + " "}{t.q.sheet}{" " + uiText("候选的采用状态，保留原件和其他版本。")}</label>}
    </fieldset>
    <div className="mt-line"><button className="adk-btn adk-primary" onClick={submit} disabled={disabled||(critical&&!confirm)}>{uiText("保存评审")}</button>
      <span role="status">{note}</span><button className="adk-btn" onClick={()=>d.modal({mode:'versions',row:e})}><History/>{uiText("评审与版本历史")}</button></div>
  </div>
}

function Results({trial:t,entry:e,onBusy,onSaved}:{trial:Review;entry:Entry;onBusy:(x:boolean)=>void;onSaved:(row:Entry)=>void}){
  const d=useDesk()
  const [index,pick]=useState(t.rows.indexOf(t.worst))
  const r=t.rows[index]||t.worst
  const high=Math.max(1,t.baseline[3].toNumber(),t.proposed[3].toNumber())
  return <>
    <div className="mt-head"><div><small>{t.q.sheet}　/　{t.rows[0].period} – {t.rows.at(-1)!.period}　·　{t.q.unit}</small>
    <h2>{t.method||t.q.start+' – '+t.q.end}</h2></div><span><CheckCircle2/>{uiText("逐期核对通过")}</span></div>
    <p><strong>{uiText("提交说明") + " "}</strong>{t.q.reason}</p>
    {e.action==='review'&&<p role="note"><strong>{uiText("上次评审 ·") + " "}{stateText(e)}</strong>　{e.reason.split('\n').join(' · ')}{" " + uiText("下次复查") + " "}{e.next_check}</p>}
    <div className="mt-line">
      <a href={editionUrl(d.p,t.q.id,t.q.revision)} target="_blank" rel="noopener noreferrer">{uiText("原件 v")}{t.q.revision}<ArrowUpRight/></a>
      <a href={editionUrl(d.p,e.id,e.revision)} target="_blank" rel="noopener noreferrer">{uiText("候选 v")}{e.revision}<ArrowUpRight/></a>
      {/^[a-f\d-]{36}$/i.test(t.thread)&&<a href={'/workspace/assistant?thread='+t.thread} target="_blank" rel="noopener noreferrer">{uiText("来源会话")}<ArrowUpRight/></a>}
    </div>
    <div className="mt-metrics">{['平均绝对误差 MAE','均方根误差 RMSE','平均偏差','最大绝对误差'].map((label,i)=>{
      const a=t.baseline[i],b=t.proposed[i],change=b.abs().cmp(a.abs())
      return <div key={label}><small>{label}</small><b>{fmt(b)}</b><small>{uiText("原") + " "}{fmt(a)}　<span data-trend={change}>{change===0?uiText("持平"):change>0?uiText("变差"):uiText("改善")}</span></small></div>
    })}</div>
    <div className="mt-line"><h3>{uiText("逐期对照")}</h3><span data-trend="-1">{t.wins}{" " + uiText("期改善")}</span><span data-trend="1">{t.losses}{" " + uiText("期变差")}</span><span>{t.ties}{" " + uiText("期持平")}</span></div>
    <p>{uiText("偏差为实际减预测，负数表示高估。候选最大绝对误差出现在") + " "}{t.worst.period}{uiText("。点选期间可核对当期公式。")}</p>
    <div className="mt-scroll"><table><thead><tr>{['期间','实际','原预测','候选预测','原偏差','候选偏差','绝对误差对比'].map(s=><th key={s}>{s}</th>)}</tr></thead><tbody>
      {t.rows.map((row,i)=><tr key={row.period} data-picked={row===r} onClick={()=>pick(i)}>
        <td><button onClick={()=>pick(i)} aria-pressed={row===r}>{row.period}</button></td>
        {[row.value,row.old,row.next,row.e,row.delta].map((x,j)=><td key={j}>{fmt(x)}</td>)}
        <td data-trend={row.change}><div className="mt-bars" aria-hidden="true"><i style={{width:100*row.e.abs().toNumber()/high+'%'}}/><i style={{width:100*row.delta.abs().toNumber()/high+'%'}}/></div>{row.change===0?uiText("持平"):row.change>0?uiText("变差"):uiText("改善")}</td>
      </tr>)}</tbody></table></div>
    {r.parts&&<section className="mt-parts" aria-label={uiText("偏差归因")}>
      <h3>{r.period}{" " + uiText("· 偏差归因")}</h3>
      <p>{uiText("实际") + " "}{r.parts.expense} {fmt(r.parts.paid)}{uiText("，原预测") + " "}{fmt(r.parts.firstOut)}{uiText("，候选预测") + " "}{fmt(r.parts.nextOut)}{uiText("。以下两项相加得到当期余额偏差。")}</p>
      <div className="mt-scroll"><table><thead><tr><th>{uiText("对余额的影响")}</th><th>{uiText("原预测")}</th><th>{uiText("候选预测")}</th><th>{uiText("变化")}</th></tr></thead>
        <tbody>{[[r.parts.income,r.e.minus(r.parts.original),r.delta.minus(r.parts.candidate)],[r.parts.expense,r.parts.original,r.parts.candidate]].map(([label,u,v])=>
          <tr key={String(label)}><td>{String(label)}</td><td>{fmt(u as Decimal)}</td><td>{fmt(v as Decimal)}</td><td>{fmt((v as Decimal).minus(u as Decimal))}</td></tr>)}</tbody></table></div>
      {r.parts.source&&<small>{uiText("数据来源") + " "}{r.parts.source.title}　{r.parts.source.period}　{r.parts.source.ref}</small>}
      <p>{uiText("公式分解只说明误差来自哪一项。采购、交付、入账和付款时点仍需结合原始披露核对。")}</p>
    </section>}
    <div className="mt-fx"><b>{r.period}　{r.edit}</b><div>{uiText("原件") + " "}<code>{r.oldFormula}</code></div><div>{uiText("候选") + " "}<code>{r.newFormula}</code></div></div>
    <small>{uiText("已核对原件、候选和复验页。历史同窗对照不能证明未来表现，披露时点与业务解释仍需核实。")}</small>
    <Decision entry={e} trial={t} onBusy={onBusy} onSaved={onSaved}/>
  </>
}

export default function ModelTrials({close}:{close:()=>void}){
  const d=useDesk()
  const list=d.entries.filter(e=>e.kind==='sheet'&&e.category==='模型候选'&&baseOf(e)).sort((a,b)=>b.updated_at.localeCompare(a.updated_at))
  const [id,pick]=useState(list[0]?.id),[busy,wait]=useState(false)
  const e=list.find(x=>x.id===id)||list[0]
  const loader=useMemo(()=>trialReader(d.p),[d.p])
  const [result,set]=useState<{key:string;trial?:Review;error?:string}>()
  const key=d.p+'/'+e?.id+'/'+e?.digest
  const cache=useMemo(()=>new Map<string,Review>(),[d.p])
  useEffect(()=>{
    if(!e||busy)return
    let current=true
    const known=cache.get(key)
    if(known)set({key,trial:known})
    else loader(e).then(trial=>{
      if(cache.size>=12)cache.delete(cache.keys().next().value!)
      cache.set(key,trial);if(current)set({key,trial})
    }).catch(err=>{if(current)set({key,error:textOf(err)})})
    return ()=>{current=false}
  },[key,loader,busy,cache])
  const bases=Array.from(new Set(list.map(groupOf)))
  return <div className="adk-page ms-page mt-page"><div className="mt-line">
    <button className="adk-btn adk-border" disabled={busy} onClick={close}><ArrowLeft/>{uiText("模型库")}</button><h1>{uiText("模型复验")}</h1><small>{bases.length}{" " + uiText("个原件版本 ·") + " "}{list.length}{" " + uiText("个候选")}</small></div>
    {!e?<p>{uiText("暂无复验记录。新建项目会话并授权工作簿，要求助手修改一处假设并在副本上回测。")}</p>:
      <div className="mt-body"><div className="mt-list">{bases.map(hash=>{
        const children=list.filter(x=>groupOf(x)===hash),base=baseOf(children[0])!
        return <div key={hash}><strong>{base.title} · v{base.version}</strong>
          {children.map(c=><button key={c.id} aria-pressed={c===e} disabled={busy} onClick={()=>pick(c.id)}>
            <b>{c.title.split(' · ').slice(1,2).join('')||c.title}</b><span>{stateText(c)} · v{c.revision}</span>
            <small title={c.brief}>{summary(c)}</small></button>)}</div>
      })}</div>
      <div className="mt-report">{result?.key!==key?<p role="status">{uiText("正在核对两版公式及逐期结果…")}</p>:result.trial?
        <Results key={e.id} trial={result.trial} entry={e} onBusy={wait} onSaved={row=>{const next=d.p+'/'+row.id+'/'+row.digest;cache.set(next,result.trial!);set({key:next,trial:result.trial})}}/>:<div role="alert">{result.error}<button className="adk-btn" onClick={()=>d.open(e)}>{uiText("查看候选")}</button></div>}</div></div>}
  </div>
}
