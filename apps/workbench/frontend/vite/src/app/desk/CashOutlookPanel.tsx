import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react'
import {ArrowLeft,ArrowRight,Save} from 'lucide-react'
import {companyChoices,type CompanyChoice} from '../entityPages'
import {Title} from './Overview'
import {useDesk} from './workspace'
import {readEntry,textOf,today,type Entry} from './records'
import {loadSeries} from './cashInputs'
import {columns,fmt,label,method,positive,replay,scenario,parseSeries} from './cashOutlook'
import {record,category,lockDraft,inputs,detail,periodHead,scoreHead,scorecard,type Plan} from './cashReport'
import './cash-outlook.css'

const blank:Plan={name:'',raw:'',subject:'',entity:'',validation:2,test:2,inputs:['0','0','0','0'],note:'',choice:-1}
const issues=(e:unknown)=>e instanceof Error?e.message:'请核对输入。'
function Grid({head,body,chosen}:{head:string[];body:string[][];chosen?:number}){
  return <div className="co-scroll" tabIndex={0}><table><thead><tr>{head.map(h=><th key={h}>{h}</th>)}</tr></thead>
    <tbody>{body.map((row,i)=><tr key={i} data-chosen={chosen===i}>{row.map((v,k)=><td key={k}>{v}</td>)}</tr>)}</tbody></table></div>
}
function nameFor(v:CompanyChoice){return v.name+(v.ticker?' · '+v.ticker:'')}
export default function CashOutlook(){
  const d=useDesk()
  const [plan,set]=useState<Plan>(blank),[catalog,list]=useState<CompanyChoice[]>([]),[choice,choose]=useState('')
  const [busy,wait]=useState(false),[error,fail]=useState(''),[parent,base]=useState<Entry>(),[stored,save]=useState<Entry>()
  const [last,select]=useState(''),[edited,mark]=useState(false),[source,expand]=useState(true)
  const [extra,line]=useState(['','','','',''])
  const ctrl=useRef<AbortController|null>(null)
  useEffect(()=>()=>ctrl.current?.abort(),[])
  const change=(v:Partial<Plan>)=>{set(old=>({...old,...v}));save(undefined);mark(true);fail('')}
  const previous=d.entries.filter(e=>e.kind==='document'&&e.category===category)
  const objects=d.entries.filter(e=>e.kind==='subject')
  const chosen=catalog.find(c=>nameFor(c)===choice)
  const analysis=useMemo(()=>{
    if(!plan.raw.trim())return null
    try{return replay(plan.raw,plan.validation,plan.test)}catch(e){return issues(e)}
  },[plan.raw,plan.test,plan.validation])
  const r=typeof analysis==='string'?null:analysis
  const sim=useMemo(()=>{
    if(!r)return null
    try{return scenario(r,plan.inputs[0],plan.inputs[1],plan.inputs[2],plan.inputs[3],plan.choice)}catch(e){return issues(e)}
  },[r,plan.inputs,plan.choice])
  const s=typeof sim==='string'?null:sim
  const stale=r&&r.target.slice(0,4)+'-'+['03-31','06-30','09-30','12-31'][Number(r.target[5])-1]<=today()
  async function act(fn:(signal:AbortSignal)=>Promise<void>){
    if(busy)return
    const c=new AbortController()
    ctrl.current=c;wait(true);fail('')
    try{await fn(c.signal)}catch(e){if(!c.signal.aborted)fail(textOf(e))}
    finally{if(!c.signal.aborted)wait(false)}
  }
  function replace(p:Plan,old?:Entry){
    if(edited&&!window.confirm(uiText("载入将覆盖本页未保存的试算。继续吗？")))return
    set(p);base(old);save(old);mark(false);expand(true);line(['','','','',''])
  }
  async function restore(signal:AbortSignal){
    const ref=previous.find(e=>e.id===last)
    if(!ref)return
    const v=await readEntry(d.p,ref.id,1)
    const p=v.data.cashPlan as Plan
    if(v.id!==ref.id||v.revision!==1||!p||typeof p.raw!=='string'||typeof p.name!=='string'||typeof p.note!=='string'||
      !Array.isArray(p.inputs)||p.inputs.length!==4||p.inputs.some(x=>typeof x!=='string'))throw Error(uiText("这份文稿的初版没有可恢复的试算。"))
    if(!signal.aborted)replace({...p,subject:objects.some(o=>o.id===p.subject)?p.subject:''},v)
  }
  const disabled=busy||d.locked||d.ro
  const canSave=!!r&&!!s&&plan.name.trim()&&plan.note.trim()
  const preset=async(signal:AbortSignal)=>{
    if(!chosen)return
    const raw=await loadSeries(chosen.entity_id,signal)
    if(!signal.aborted)replace({...blank,entity:chosen.entity_id,name:chosen.name,raw})
  }
  return <div className="adk-page co-page">
    <Title title={uiText("扩建现金预测")} crumb={uiText("跟踪与复盘 / 业务模型")}>
      <button className="adk-btn adk-border" onClick={()=>d.go('track')}><ArrowLeft/>{uiText("返回跟踪")}</button>
      {stored&&<button className="adk-btn adk-border" onClick={()=>d.open(stored)}>{uiText("查看预测底稿")}</button>}
      {stored&&<button className="adk-btn adk-border" onClick={()=>d.go('track','budget')}>{uiText("年度资金复核")}</button>}
    </Title>
    <section className="adk-panel co-setup">
      <div className="adk-row"><b>{uiText("现金流量表")}</b><span className="adk-subtle">{uiText("自然年 · 百万美元 · 经营活动现金流减现金购建毛额")}</span><div className="adk-grow"/>
      {!!previous.length&&<><select className="adk-input" aria-label={uiText("已存现金预测")} value={last} onChange={e=>select(e.target.value)}>
        <option value="">{uiText("从已存底稿恢复")}</option>{previous.map(p=><option value={p.id} key={p.id}>{p.title} · {p.updated_at.slice(0,16)}</option>)}</select>
        <button disabled={busy||!last} className="adk-btn adk-border" onClick={()=>void act(restore)}>{uiText("读取初版")}</button></>}</div>
      <div className="adk-row">
        {!catalog.length?<button className="adk-btn adk-border" disabled={busy} onClick={()=>void act(async signal=>{const all=await companyChoices(signal);if(!signal.aborted)list(all)})}>{uiText("选择数据库公司")}</button>:<>
          <input className="adk-input" list="co-companies" placeholder={uiText("输入股票代码或名称")} aria-label={uiText("数据库公司")} value={choice} onChange={e=>choose(e.target.value)}/>
          <datalist id="co-companies">{catalog.map(c=><option key={c.entity_id} value={nameFor(c)}/>)}</datalist>
          <button className="adk-btn adk-border" disabled={busy||!chosen} onClick={()=>void act(preset)}>{uiText("读取现金流量表")}</button></>}
        <input className="adk-input" aria-label={uiText("预测主体")} placeholder={uiText("预测主体名称")} disabled={busy||!!plan.entity} value={plan.name} maxLength={90} onChange={e=>change({name:e.target.value})}/>
        <select className="adk-input" aria-label={uiText("关联研究对象")} disabled={busy} value={plan.subject} onChange={e=>change({subject:e.target.value})}>
          <option value="">{uiText("关联研究对象（可选）")}</option>{objects.map(o=><option value={o.id} key={o.id}>{o.title}</option>)}</select>
        <button disabled={busy} className="adk-btn adk-quiet" onClick={()=>{replace(blank)}}>{uiText("新试算")}</button>
      </div>
      {busy&&<p role="status">{uiText("正在核对数据与版本…")}</p>}
      {error&&<p role="alert">{error}</p>}
      <details open={source} onToggle={e=>expand(e.currentTarget.open)}>
        <summary>{uiText("核对或粘贴累计原表")}{r?'　'+r.rows[0].period+' – '+r.rows.at(-1)!.period+' · '+r.rows.length+(" " + uiText("季")):''}</summary>
        <p>{uiText("从首年 Q1 开始，按下列顺序从 Excel 粘贴，每季一行。日期填该期所需原表全部齐备的日期。购建为正数，版本定位可省略。")}</p>
        <p className="co-hint">{columns}</p>
        <textarea className="adk-input" aria-label={uiText("累计原表")} disabled={busy} value={plan.raw} rows={5} maxLength={190000} spellCheck={false}
          placeholder={uiText("期间格式为 2024Q1，日期格式为 2024-04-26，各列用制表符分隔")} onChange={e=>change({raw:e.target.value})}/>
        <small>{uiText("自动读取 US GAAP 自然年 10-Q、10-K 同期两项，选库内最早收录的当期申报。比较列不补缺。补录或修改后须自行核对原件。")}</small>
        {r&&<details key={r.target}><summary>{uiText("补录") + " "}{r.target}{" " + uiText("原表")}</summary>
          <div className="co-edit">
          {['资料齐备日期','本年累计经营现金','本年累计现金购建','原表网址','申报号或定位'].map((v,i)=><label key={v}>{v}
            <input className="adk-input" type={i===0?'date':'text'} maxLength={i===3?1600:160} value={extra[i]} disabled={busy} onChange={e=>line(extra.map((x,j)=>i===j?e.target.value:x))}/></label>)}
          </div>
          <button className="adk-btn adk-border" disabled={busy||extra.some(x=>!x.trim()||/[\t\n]/.test(x))} onClick={()=>{
            const raw=plan.raw.trim()+'\n'+[r.target,...extra.slice(0,4),'手工补录 / '+extra[4]].join('\t')
            try{parseSeries(raw);change({raw});line(['','','','',''])}catch(e){fail(issues(e))}
          }}>{uiText("追加当期并重算")}</button>
          <p>{uiText("追加后测试窗口随之向后滚动。要保留旧结果请先保存底稿。")}</p>
        </details>}
      </details>
      <div className="adk-row">
        <label>{uiText("验证季数") + " "}<input type="number" min="1" max="73" disabled={busy} className="adk-input" value={plan.validation} onChange={e=>change({validation:Number(e.target.value)})}/></label>
        <label>{uiText("测试季数") + " "}<input type="number" min="1" max="73" disabled={busy} className="adk-input" value={plan.test} onChange={e=>change({test:Number(e.target.value)})}/></label>
        <span>{r?(uiText("初始训练") + " ")+r.train+(" " + uiText("季 · 最近一期资料齐备于") + " ")+r.cutoff:uiText("默认至少 10 季，初始训练至少 6 季")}</span>
      </div>
      {typeof analysis==='string'&&<p role="alert">{analysis}</p>}
    </section>
    {r&&<div className="co-layout">
      <div className="co-left">
        <section className="adk-panel">
          <h2>{uiText("验证期选择 ·") + " "}{label[r.selected]}</h2>
          <p>{uiText("按验证期平均绝对误差（MAE）选取。测试期只检验，调整分段后须重新判断样本外表现。")}</p>
          <Grid head={scoreHead} body={scorecard(r)} chosen={r.selected}/>
          <p>{method}{" " + uiText("同分时优先采用表中靠前的方法。")}</p>
          {r.results.some(v=>v.mae.lt(r.results[r.selected].mae))&&<p className="co-watch">{uiText("验证期选中的方法在测试期表现落后。保留原选择，避免按测试结果倒推最优方法。")}</p>}
          {r.forecasts.some(x=>x.net.lt(0))&&r.forecasts.some(x=>x.net.gt(0))&&<p className="co-watch">{uiText("各方法对下季能否覆盖购建给出相反判断。请切换情景基准，对照现金和付款假设。")}</p>}
        </section>
        <section className="adk-panel"><h2>{uiText("各季偏差从哪里来")}</h2>
          <Grid head={periodHead} body={detail(r)}/>
          <p>{uiText("偏差为实际减预测。经营现金贡献加购建贡献应等于偏差，表内数值保留最多三位小数。")}</p>
          <details><summary>{uiText("逐季还原与原表")}</summary>
          <Grid head={['期间','经营现金','现金购建','净余量','资料齐备日']} body={r.rows.map(v=>[v.period,fmt(v.oc),fmt(v.cap),fmt(v.net),v.date])}/>
          {r.rows.map(v=><a href={v.url} key={v.period} target="_blank" rel="noreferrer">{v.period} ↗　</a>)}</details>
        </section>
      </div>
      <section className="adk-panel co-right">
        <h2>{r.target}{" " + uiText("· 购建后的现金余量")}</h2>
        <label>{uiText("情景基准") + " "}<select className="adk-input" aria-label={uiText("情景基准")} value={plan.choice} disabled={busy} onChange={e=>change({choice:Number(e.target.value)})}>
          <option value="-1">{uiText("沿用验证期选择")}</option>
          {label.map((name,i)=><option key={name} value={i}>{name}</option>)}
        </select></label>
        <p>{uiText("切换方法只改变本期情景，左侧回测保留验证期选择。")}</p>
        {s&&<div className="co-stats">{['基准','情景','年内累计'].map((v,i)=><div key={v}><small>{v}</small><b>{fmt([s.base.net,s.adjusted.net,s.cumulative][i])}</b></div>)}</div>}
        <div className="co-edit">{inputs.map((v,i)=><label key={v}>{v}<input className="adk-input" aria-label={v} disabled={busy} value={plan.inputs[i]} maxLength={22} onChange={e=>change({inputs:plan.inputs.map((x,j)=>i===j?e.target.value:x)})}/></label>)}</div>
        <p>{uiText("交付量与单价按比例相乘。净递延为正时减少付款，为负时补付。以上均为假设。")}</p>
        {s?<><Grid head={['构成','基准','情景','余量变化']} body={[
          ['经营现金',fmt(s.base.oc),fmt(s.adjusted.oc),positive(s.adjusted.oc.minus(s.base.oc))],
          ['现金购建',fmt(s.base.cap),fmt(s.adjusted.cap),positive(s.base.cap.minus(s.adjusted.cap))]]}/>
          <p className="co-watch">{uiText("当季购建超过") + " "}{fmt(s.adjusted.oc)}{uiText("，当季余量转负。计入此前本年余量") + " "}{fmt(r.carry)}{uiText("，累计收支平衡对应的购建额为") + " "}{fmt(s.threshold)}。</p>
        </>:<p role="alert">{sim as string}</p>}
        <label>{uiText("假设依据与下次核对事项")}<textarea className="adk-input" rows={3} maxLength={700} value={plan.note} disabled={busy} onChange={e=>change({note:e.target.value})}/></label>
        {stale&&<p role="alert">{uiText("目标季已经结束。请补充最新原表，当前仅能保存历史回放。")}</p>}
        <div className="adk-row">
          {!stored?<button className="adk-btn adk-primary" disabled={disabled||!canSave} onClick={()=>void act(async()=>{if(s){const item=await d.create(record(plan,r,s,parent),false);save(item);base(item);mark(false);select(item.id)}})}><Save/>{uiText("保存预测底稿")}</button>:
          <button className="adk-btn adk-primary" disabled={disabled||stale||!s||!canSave} onClick={()=>{if(s)d.show(lockDraft(plan,r,s,stored))}}>{uiText("核对并锁定预测")}<ArrowRight/></button>}
          <span>{stored?uiText("已保存 · v")+stored.revision:uiText("保存后可核对并锁定")}</span>
        </div>
      </section>
    </div>}
  </div>
}
