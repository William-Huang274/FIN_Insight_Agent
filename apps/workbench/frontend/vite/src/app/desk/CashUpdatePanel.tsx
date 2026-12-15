import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react'
import {ArrowLeft,Save} from 'lucide-react'
import {companyChoices,type CompanyChoice} from '../entityPages'
import {Title} from './Overview'
import {useDesk} from './workspace'
import {asSource,textOf,today,type Entry} from './records'
import {loadSeries} from './cashInputs'
import {netCheck,type Guidance} from './cashUpdate'
import {columns as header,fmt,parseSeries,positive} from './cashOutlook'
import {buildUpdate,cashTable,columns,drivers,errorTable,inspectUpdate,method,scope} from './cashUpdate'
import './cash-outlook.css'

const blank={date:'',url:'',note:''}
function Table({titles,rows}:{titles:string[];rows:string[][]}){
  return <div className="co-scroll"><table><thead><tr>{titles.map(t=><th key={t}>{t}</th>)}</tr></thead>
    <tbody>{rows.map(r=><tr key={r[0]}>{r.map((x,i)=><td key={i}>{x}</td>)}</tr>)}</tbody></table></div>
}
export default function CashUpdatePanel(){
  const d=useDesk()
  const [catalog,list]=useState<CompanyChoice[]>([]),[id,select]=useState(''),[chosen,choose]=useState('')
  const [source,load]=useState(''),[base,setBase]=useState(''),[manual,mark]=useState(false)
  const [busy,wait]=useState(false),[err,fail]=useState(''),[event,setEvent]=useState(blank),[opinion,edit]=useState('')
  const [guidance,setGuidance]=useState<Guidance>({proceeds:'',annual:'',url:''})
  const [addition,setAddition]=useState(['','','','',''])
  const [picked,pick]=useState<string[]>([]),[confirmed,confirm]=useState(false),[saved,done]=useState<Entry>()
  const ctrl=useRef<AbortController|null>(null)
  useEffect(()=>()=>ctrl.current?.abort(),[])
  const originals=d.entries.filter(e=>['claim','forecast','document','sheet'].includes(e.kind))
  const original=originals.find(e=>e.id===id)
  const company=catalog.find(c=>c.entity_id===chosen)
  const subjects=d.entries.filter(e=>e.kind==='subject'&&original?.links.includes(e.id))
  const related=originals.filter(e=>e!==original&&(e.links.includes(id)||original?.links.includes(e.id)||e.sources.some(s=>s.kind==='entry'&&s.id===id)||subjects.some(x=>e.links.includes(x.id))))
  const linked=related.filter(e=>picked.includes(e.id))
  const indexed=useMemo(()=>{
    if(!source.trim())return []
    try{return parseSeries(source)}catch(e){return textOf(e)}
  },[source])
  const rows=typeof indexed==='string'?[]:indexed
  const end=rows.at(-1)?.period
  const append=end?(end.endsWith('Q4')?(Number(end.slice(0,4))+1)+'Q1':end.slice(0,5)+(Number(end[5])+1)):''
  const result=useMemo(()=>{
    if(!base||!source)return
    try{return inspectUpdate(source,base)}catch(e){return textOf(e)}
  },[base,source])
  const r=typeof result==='string'?undefined:result
  const reset=()=>{done(undefined);fail('');confirm(false)}
  const replace=(raw:string,custom:boolean)=>{
    reset();load(raw);mark(custom);setBase('');setGuidance({proceeds:'',annual:'',url:''});setAddition(['','','','',''])
  }
  const changeContext=()=>{reset();pick([]);edit('');setEvent(blank)}
  const dirty=!!(opinion||event.note||event.url||picked.length)
  async function act(fn:(signal:AbortSignal)=>Promise<void>){
    if(busy)return
    const c=new AbortController()
    ctrl.current=c;wait(true);fail('')
    try{await fn(c.signal)}catch(e){if(!c.signal.aborted)fail(textOf(e))}
    finally{if(!c.signal.aborted)wait(false)}
  }
  const locked=busy||d.locked
  const stale=!!(r&&r.target.slice(0,4)+'-'+['03-31','06-30','09-30','12-31'][Number(r.target[5])-1]<=today())
  const scenario=useMemo(()=>{
    try{return r?netCheck(r,guidance):''}catch(e){return textOf(e)}
  },[r,guidance])
  return <div className="adk-page co-page">
    <Title title={uiText("新披露复核")} crumb={uiText("跟踪与复盘 / 扩建现金")}><button className="adk-btn adk-border" onClick={()=>d.go('track')}><ArrowLeft/>{uiText("返回跟踪")}</button></Title>
    <section className="adk-panel co-setup">
      <div className="adk-row">
        <b>{uiText("原判断")}</b>
        <select aria-label={uiText("原判断或底稿")} className="adk-input" value={id} disabled={locked} onChange={e=>{
          if(dirty&&!saved&&!window.confirm(uiText("切换原判断将清除本次意见和补充披露。继续吗？")))return
          changeContext();select(e.target.value)
        }}><option value="">{uiText("选择判断、预测或底稿")}</option>{originals.map(x=><option key={x.id} value={x.id}>{x.title} · v{x.revision}</option>)}</select>
        {!catalog.length?<button className="adk-btn adk-border" disabled={locked} onClick={()=>void act(async signal=>{const all=await companyChoices(signal);if(!signal.aborted)list(all)})}>{uiText("选择数据库公司")}</button>:
          <><select aria-label={uiText("复核公司")} className="adk-input" value={chosen} disabled={locked} onChange={e=>{
            if((dirty||manual)&&!saved&&!window.confirm(uiText("切换公司将清除原表和本次意见。继续吗？")))return
            changeContext();choose(e.target.value);replace('',false)
          }}><option value="">{uiText("指定同一家公司")}</option>{catalog.map(x=><option value={x.entity_id} key={x.entity_id}>{x.name} · {x.ticker}</option>)}</select>
          <button className="adk-btn adk-border" disabled={!company||locked} onClick={()=>void act(async signal=>{
            if(!company||manual&&!window.confirm(uiText("改用数据库原表覆盖手工输入？")))return
            const raw=await loadSeries(company.entity_id,signal)
            if(!signal.aborted)replace(raw,false)
          })}>{busy?uiText("读取中…"):uiText("读取最新原表")}</button></>}
        {rows.length>4&&<select className="adk-input" aria-label={uiText("上次研究截至")} value={base} disabled={locked} onChange={e=>{reset();setBase(e.target.value)}}>
          <option value="">{uiText("上次研究截至…")}</option>{rows.slice(3,-1).reverse().map(x=><option value={x.period} key={x.period}>{x.period} · {x.date}</option>)}
        </select>}
      </div>
      {original&&<div><button className="adk-btn adk-quiet" onClick={()=>d.source(asSource(original))}>{uiText("核对原版 · v")}{original.revision}</button> {original.brief||original.forecast?.basis}
        {original.next_check&&<p>{uiText("原核对条件") + " "}{original.next_check}</p>}</div>}
      {company&&<details><summary>{manual?(uiText("手工输入 ·") + " "):''}{rows.length?rows[0].period+(" " + uiText("至") + " ")+rows.at(-1)!.period+(" " + uiText("· 资料齐备于") + " ")+rows.at(-1)!.date:uiText("核对或粘贴自然年累计原表")}</summary>
        <p>{uiText("库内按申报期取首次披露的 10-Q / 10-K。手工粘贴请从完整年度的 Q1 开始，购建填正数。半年与前三季为累计值。")}</p>
        <p>{header}</p><textarea aria-label={uiText("复核累计原表")} className="adk-input" value={source} rows={5} disabled={locked} onChange={e=>replace(e.target.value,true)}/>
        {rows.map(x=><a key={x.period} target="_blank" rel="noreferrer" href={x.url}>{x.period} ↗　</a>)}
      </details>}
      {append&&<details key={append}><summary>{uiText("补充下一期 ·") + " "}{append}{uiText("（仅本次复核）")}</summary>
        <div className="co-edit">{['原表公开日','年初至今经营现金','年初至今毛购建','申报原件网址','申报号与行名'].map((label,i)=>
          <label key={label}>{label}<input className="adk-input" type={i===0?'date':'text'} maxLength={i===3?1500:400} disabled={locked} value={addition[i]} onChange={e=>setAddition(addition.map((x,j)=>j===i?e.target.value:x))}/></label>)}</div>
        <button className="adk-btn adk-border" disabled={locked||addition.some(x=>!x.trim()||/[\t\n]/.test(x))} onClick={()=>{
          const raw=source.trim()+'\n'+[append,...addition.slice(0,4),'手工补录 / '+addition[4]].join('\t')
          try{parseSeries(raw);replace(raw,true);setBase(base)}catch(e){fail(textOf(e))}
        }}>{uiText("追加并核对")}</button>
        <small>{uiText("累计现金流，百万美元。保留库内版本，不改公共数据。")}</small>
      </details>}
      {typeof indexed==='string'&&<p role="alert">{indexed}</p>}
      {rows.length>0&&rows.length<5&&<p>{uiText("至少需要连续五季，才能比较滚动四季的变化。")}</p>}
      {typeof result==='string'&&<p role="alert">{result}</p>}
      {!r&&<small>{uiText("选择原判断与公司，读取现金流量表后指定研究基期。后续季度只用来核对。")}{scope}</small>}
      {!r&&err&&<p role="alert">{err}</p>}
    </section>
    {r&&company&&<div className="co-layout">
      <div className="co-left">
        <section className="adk-panel"><h2>{company.name} · {r.anchor} → {r.last.actual.period}</h2><p>{scope}</p>
          <div className="co-stats">{['原滚动余量','最新滚动余量','期间变化'].map((v,i)=><div key={v}><small>{v}</small><b>{[fmt(r.prior),fmt(r.last.after),positive(r.delta)][i]}</b></div>)}</div>
          <p>{r.watch}</p><Table titles={columns} rows={cashTable(r)}/>
          <small>{uiText("¹ 当季余量达到该值，滚动四季合计为零。等于前面三季余量合计的相反数。")}</small>
        </section>
        <section className="adk-panel"><h2>{uiText("模型检验 · 历史回放")}</h2><p>{method}</p>
          <Table titles={drivers} rows={errorTable(r)}/><p>{r.score}</p>
          <p>{uiText("偏差等于实际减预测。经营现金少于预期或购建高于预期都产生负贡献。模型和旧判断是否使用同一规则，需核对原稿。")}</p>
          {r.next&&<p className="co-watch">{r.target}{" " + uiText("试算　经营现金") + " "}{fmt(r.next.oc)}{uiText("，购建") + " "}{fmt(r.next.cap)}{uiText("，余量") + " "}{fmt(r.next.net)}{uiText("。距离滚动平衡门槛") + " "}{positive(r.next.net.minus(r.threshold))}。{stale?uiText("该季已结束，请补齐资料。"):uiText("尚待披露验证。")}</p>}
        </section>
        {r.last.actual.period.endsWith('Q3')&&r.next&&<section className="adk-panel"><h2>{uiText("全年净购建指引 · 可选")}</h2>
          <p>{uiText("限披露口径为购建付现减出售及激励的公司。输入同年累计金额，单位为百万美元。此处不改变毛额模型。")}</p>
          <div className="co-edit">{([['proceeds',uiText("前三季出售及激励回款")],['annual',uiText("全年净购建指引")],['url',uiText("指引原件网址")]] as const).map(([k,label])=>
            <label key={k}>{label}<input className="adk-input" disabled={locked} maxLength={k==='url'?1500:22} value={guidance[k]}
              onChange={e=>{reset();setGuidance({...guidance,[k]:e.target.value})}}/></label>)}</div>
          {scenario&&<p>{scenario}</p>}
        </section>}
      </div>
      <section className="adk-panel co-right">
        <h2>{uiText("哪些研究需要更新")}</h2>
        {original?<details open><summary>{uiText("共用研究对象或引用关系 ·") + " "}{related.length}{" " + uiText("项")}</summary>
          <p>{uiText("只勾选需复核的记录。原稿和模型参数保持不变。")}</p>
          <div style={{maxHeight:172,overflow:'auto'}}>{related.map(x=><div key={x.id}><label>
            <input type="checkbox" checked={picked.includes(x.id)} disabled={locked||linked.length>=12&&!picked.includes(x.id)}
              onChange={e=>{reset();pick(e.target.checked?[...picked,x.id]:picked.filter(k=>k!==x.id))}}/> {x.title} · v{x.revision}</label></div>)}</div>
        </details>:<p>{uiText("先选择原判断，核对关联稿件与模型。")}</p>}
        <details><summary>{uiText("补充披露或事件 · 单列，不并入现金流")}</summary>
          <div className="co-edit"><label>{uiText("公开日")}<input type="date" className="adk-input" disabled={locked} value={event.date} onChange={e=>{reset();setEvent({...event,date:e.target.value})}}/></label>
            <label>{uiText("原件网址")}<input className="adk-input" disabled={locked} type="url" maxLength={1500} value={event.url} onChange={e=>{reset();setEvent({...event,url:e.target.value})}}/></label></div>
          <label>{uiText("事件及影响")}<textarea className="adk-input" disabled={locked} maxLength={520} value={event.note} onChange={e=>{reset();setEvent({...event,note:e.target.value})}}/></label>
        </details>
        <label>{uiText("哪些假设要改，哪些仍待核实")}<textarea className="adk-input" rows={6} maxLength={1800} disabled={locked} value={opinion} onChange={e=>{reset();edit(e.target.value)}}/></label>
        <label><input type="checkbox" disabled={locked||!original} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>{" " + uiText("已核对公司、基期和原始口径，按历史回放保存")}</label>
        {err&&<p role="alert">{err}</p>}
        {!saved?<button className="adk-btn adk-primary" disabled={locked||d.ro||!confirmed||!opinion.trim()||!original}
          onClick={()=>void act(async signal=>{
            if(!original)return
            const item=await d.create(buildUpdate(r,company.name,original,linked,event,opinion,manual,guidance),false)
            if(!signal.aborted)done(item)
          })}><Save/>{uiText("另存增量复核稿")}</button>:
          <><button className="adk-btn adk-primary" onClick={()=>d.open(saved)}>{uiText("查看增量复核稿")}</button>
          <button className="adk-btn adk-border" onClick={()=>d.modal({mode:'publish',row:saved})}>{uiText("审核 AI 复用摘要")}</button>
          {r.next&&!stale&&<button className="adk-btn adk-border" onClick={()=>d.show({kind:'forecast',values:{
            title:company.name+'｜'+r.target+' 购建后现金余量',links:[saved.id,...subjects.map(x=>x.id)],sources:[asSource(saved)],next_check:r.watch,
            forecast:{metric:company.name+' 集团经营现金减购建付现',period:r.target+' 单季',unit:'百万美元',as_of:today(),expected:r.next!.net.toFixed(),basis:method+' '+r.brief+' 原表齐备于 '+r.last.actual.date+'。'}}})}>{uiText("核对并锁定下季预测")}</button>}</>}
      </section>
    </div>}
  </div>
}
