import { uiText } from '../../i18n/locale';
import {useMemo,useState} from 'react'
import {ArrowRight,FileSpreadsheet} from 'lucide-react'
import Decimal from 'decimal.js'
import {link} from '../../api/desk'
import type {TableSeed,TableSource} from './EditorBridge'
import {Field,Filter,Modal,SearchBox,useDesk} from './workspace'
import {cardOf,includes,readEntry,textOf,type Entry,type Source} from './records'
import {subjectLinks} from './organization'

type Peer={name:string;ticker?:string;entity_id:string}
type Point={value:unknown;row:Record<string,any>}
type Line={name:string;original:string;unit:string;summary:boolean;group:string;cells:Map<string,Point[]>}
type Column=[string,{start:string;end:string;kind:string}]
type Props={title:string;basis:string;peers:Peer[];rows:[string,Line][];periods:Column[];units:(m:Line)=>{divisor:number;text:string};partial:boolean;close:()=>void}
export function columnName(index:number){
  let s=''
  for(let i=index+1;i>0;i=Math.floor((i-1)/26))s=String.fromCharCode(65+(i-1)%26)+s
  return s
}
const address=(r:number,c:number)=>columnName(c)+(r+1)
const dValue=(x:unknown):Decimal|null=>{
  if(x==null||x==='')return null
  try{const n=new Decimal(String(x));return n.isFinite()?n:null}catch{return null}
}
// A period end is never evidence that a filing was available. For prices
// the trade date limits observations, not a provider's later revisions.
const observed=(p:Point)=>String(p.row.filed_at||p.row.trade_date||'').slice(0,10)
const allowed=(p:Point,asOf:string)=>!asOf||(/^\d{4}-\d{2}-\d{2}$/.test(observed(p))&&observed(p)<=asOf)
function factAt(points:Point[],asOf:string){
  const candidates=points.filter(p=>allowed(p,asOf)).sort((a,b)=>observed(b).localeCompare(observed(a)))
  if(!candidates.length)return {}
  const disagrees=(p:Point)=>{
    const value=dValue(p.value),first=dValue(candidates[0].value)
    return value&&first?!value.equals(first):p.value!==candidates[0].value
  }
  const newest=observed(candidates[0]),different=candidates.some(disagrees)
  return {candidate:candidates[0],different,ambiguous:different&&(!newest||candidates.some(p=>observed(p)===newest&&disagrees(p)))}
}
export function makeSeed(p:string,props:Props,metrics:[string,Line][],periods:Column[],transpose:boolean,asOf:string,revisions:boolean,omitBlank=false){
  const {peers,units,basis}=props
  const sources=new Map<string,Source>()
  const sourceCells:Record<string,TableSource>={}
  let unresolved=0,missing=0,different=0,used=0
  const data:(number|string|null)[][]=[]
  const labels=peers.map(t=>t.ticker||t.name)
  const suffix=(r:Line)=>[r.name,units(r).text].filter(Boolean).join(' · ')
  const colName=(per:Column)=>[per[1].end,per[1].kind].filter(Boolean).join(' · ')
  // An issuer can report a similar item using a different taxonomy or slot.
  // Drop only entire absent series, never values in dispute or a reported zero.
  const allSeries=metrics.flatMap(entry=>labels.map((label,index)=>({entry,label,index})))
  const series=transpose||!omitBlank?allSeries:allSeries.filter(({entry,index})=>
    periods.some(([date])=>entry[1].cells.get(index+'|'+date)?.some(p=>allowed(p,asOf)&&p.value!=null)))
  const omitted=allSeries.length-series.length
  const header=transpose?[uiText("科目 / 单位"),...periods.flatMap(date=>labels.map(l=>l+' · '+colName(date)))]:[uiText("期间"),...series.map(({entry,label})=>label+' · '+suffix(entry[1]))]
  data.push(header)
  function read(entry:[string,Line],period:Column,index:number,row:number,col:number){
    const [,metric]=entry,peer=peers[index],unit=units(metric),points=metric.cells.get(index+'|'+period[0])||[]
    const {candidate,different:conflict,ambiguous}=factAt(points,asOf)
    if(conflict)different++
    if(ambiguous||conflict&&!revisions){unresolved++;return null}
    if(!candidate||candidate.value==null){missing++;return null}
    const r=candidate.row
    const ref=String(r.source_id||r.selection_id||r.id||r.accession||'')
    const digest=String(r.payload?.source_sha256||r.source_sha256||'').slice(0,128)
    const locator=String(r.locator||r.payload?.locator||'')
    const context=String(r.context_id||r.payload?.context_id||'')
    const key=[peer.entity_id,ref,r.accession,observed(candidate),digest].join('|')
    const href=r.source_id&&!r.trade_date?link(p,'library',{company:peer.entity_id,doc:String(r.source_id),...(r.label?{originalFind:String(r.label)}:{})}):''
    const url=href?new URL(href,window.location.origin).href:[r.citation_url,r.payload?.filing_url,r.source_url,r.url].find(v=>typeof v==='string'&&/^https?:\/\//.test(v))
    const title=[labels[index],r.form||props.title,r.filed_at||r.trade_date,r.label||metric.original].filter(Boolean).join(' · ')
    if(!sources.has(key))sources.set(key,{kind:'disclosure',id:(ref||key).slice(0,512),version:String(r.filed_at||r.trade_date||''),title:[peer.name,r.form||props.title,r.filed_at||r.trade_date].filter(Boolean).join(' · ').slice(0,180),locator:[r.accession,basis].filter(Boolean).join(' · ').slice(0,600),digest,...url&&url.length<=2000?{url}:{}})
    sourceCells[address(row,col)]={
      title,period:period[0],unit:unit.text,url,
      ref:[ref,r.accession,r.taxonomy,r.concept,r.slot,r.selection_id,r.cusip,locator&&'原文 '+locator,context&&'上下文 '+context,
           basis,'列示值 '+String(candidate.value)+' '+metric.unit,
           r.tagged_value!=null&&String(candidate.value)!==String(r.tagged_value)?'标签值 '+r.tagged_value:'',
           conflict?'选最新披露':'',digest&&'SHA-256 '+digest].filter(Boolean).join(' · '),
    }
    used++
    const number=dValue(candidate.value)
    if(!number)return String(candidate.value)
    const value=number.div(unit.divisor)
    return value.sd()>15?value.toFixed():value.toNumber()
  }
  if(transpose)metrics.forEach((m,i)=>data.push([suffix(m[1]),...periods.flatMap((period,j)=>peers.map((peer,k)=>read(m,period,k,i+1,1+j*peers.length+k)))]))
  else periods.forEach((period,i)=>data.push([colName(period),...series.map(({entry,index},j)=>read(entry,period,index,i+1,j+1))]))
  const title=labels.join('、')+' '+props.title
  const seed:TableSeed={title,rows:data,sourceCells}
  return {seed,omitted,unresolved,missing,different,used,sources:[...sources.values()]}
}
export default function DataExport(props:Props){
  const d=useDesk(),{title,peers,rows,periods,close}=props
  const [search,find]=useState(''),[mode,setMode]=useState('series'),[asOf,setAsOf]=useState(''),[latest,accept]=useState(false)
  const [replay,setReplay]=useState(false)
  const [omitBlank,omit]=useState(peers.length>1)
  const choose=rows.filter(([,r])=>r.summary)
  const [metrics,pick]=useState(()=>new Set((choose.length?choose:rows).slice(0,8).map(([id])=>id)))
  const [dates,mark]=useState(()=>new Set(periods.slice(0,8).map(([label])=>label)))
  const [target,setTarget]=useState(''),[busy,wait]=useState(false),[error,fail]=useState('')
  const sheets=d.entries.filter(r=>r.kind==='sheet'&&r.state!=='adopted')
  const found=rows.filter(([id,r])=>includes(search,r.name,r.original,r.group,id))
  const selected=rows.filter(([id])=>metrics.has(id))
  const eligible=useMemo(()=>!asOf?periods:periods.filter(([id,v])=>v.end<=asOf&&
    rows.some(([,metric])=>peers.some((_,k)=>metric.cells.get(k+'|'+id)?.some(p=>allowed(p,asOf))))),[asOf,rows,peers,periods])
  const chosen=eligible.filter(([id])=>dates.has(id)).reverse()
  const width=1+peers.length*(mode==='series'?selected.length:chosen.length),height=1+(mode==='series'?chosen.length:selected.length)
  const valid=width<=256&&height<=5000&&width*height<=60000&&width>1&&height>1
  const result=useMemo(()=>valid?makeSeed(d.p,props,selected,chosen,mode!=='series',asOf,latest,omitBlank):null,[metrics,dates,mode,asOf,latest,omitBlank,rows,peers,periods])
  async function create(){
    if(!result||!result.used||busy)return
    wait(true);fail('')
    try{
      const {seed,sources}=result
      const brief=[props.basis,asOf?'按披露日截至 '+asOf:'',props.partial?'当前已加载范围':'',result.omitted?'移除 '+result.omitted+' 列无披露组合':'',result.unresolved?result.unresolved+' 处披露差异留空':'',result.different&&latest?'取最晚披露版本':'',result.missing?'缺失值留空':''].filter(Boolean).join(' · ')
      if(target){
        const row=sheets.find(s=>s.id===target)
        if(!row)throw Error(uiText("请选择现有工作簿。"))
        const buffer=d.pool.at(row.id)
        await buffer.flush()
        const current=buffer.get().file||await readEntry(d.p,row.id)
        const {appendTable}=await import('./sheets/workbook')
        const payload=appendTable(current.data,seed)
        const joined=new Map([...current.sources,...sources].map(s=>[[s.kind,s.id,s.version].join('|'),s]))
        const card=cardOf({...current,sources:[...joined.values()].slice(0,160)})
        const saved=await d.write({card,id:current.id,base:current.revision,data:payload,reason:'追加 '+seed.title+' · '+brief,action:'edit'})
        d.open(saved)
      }else{
        const card=cardOf({kind:'sheet',origin:replay?'replay':'manual',title:seed.title.slice(0,175),category:peers.length>1?'同业比较':'财务数据',brief,sources:sources.slice(0,160),tags:peers.map(p=>(p.ticker||p.name).slice(0,180))})
        card.links=subjectLinks(card,d.entries,d.prefs.auto)
        await d.create({kind:'sheet',values:card,data:{seed}})
      }
      close()
      d.notify(uiText("数据与逐格来源已写入工作簿"))
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  function toggle(next:Set<string>,id:string,cb:(s:Set<string>)=>void){const s=new Set(next);s.has(id)?s.delete(id):s.add(id);cb(s)}
  return <Modal wide onClose={close} block={busy} title={(uiText("写入工作簿 ·") + " ")+title}>
    <div className="adk-form"><div className="adk-form-body">
      <div className="adk-row">{peers.map(t=><span className="adk-tag" key={t.entity_id}>{t.ticker||t.name}</span>)}<span>{props.basis}</span><div className="adk-grow"/>
        <Filter label={uiText("排列方式")} value={mode} onChange={setMode} items={[['series',uiText("期间按行 · 适合制图")],['matrix',uiText("科目按行 · 适合建模")]]}/></div>
      <div className="adk-grid2">
        <div className="adk-picker"><div className="adk-row"><b>{uiText("科目") + " "}{selected.length}</b><div className="adk-grow"/><button className="adk-btn" onClick={()=>pick(new Set(found.map(([id])=>id)))}>{uiText("全选筛选结果")}</button><button className="adk-btn" onClick={()=>pick(new Set())}>{uiText("清空")}</button></div>
          <SearchBox label={uiText("查找中英文科目")} value={search} onChange={find}/>
          <div className="adk-options adk-metrics">{found.slice(0,350).map(([id,r])=><label className="adk-check" key={id} title={r.original}><input type="checkbox" checked={metrics.has(id)} onChange={()=>toggle(metrics,id,pick)}/><span>{r.name}</span><small>{props.units(r).text}</small></label>)}
            {found.length>350&&<small>{uiText("仅展示前 350 条，请缩小筛选范围。")}</small>}</div>
        </div>
        <div className="adk-picker"><div className="adk-row"><b>{uiText("期间") + " "}{chosen.length}</b><div className="adk-grow"/><button className="adk-btn" onClick={()=>mark(new Set(eligible.map(([id])=>id)))}>{uiText("全部")}</button><button className="adk-btn" onClick={()=>mark(new Set())}>{uiText("清空")}</button></div>
          <div className="adk-options adk-periods">{!eligible.length&&<p>{uiText("当前范围内没有符合日期的记录。")}</p>}{eligible.map(([id,v])=><label className="adk-check" key={id}><input type="checkbox" checked={dates.has(id)} onChange={()=>toggle(dates,id,mark)}/><span>{id}</span><small>{v.kind}</small></label>)}</div>
        </div>
      </div>
      <div className="adk-grid2">
        <Field label={uiText("写入位置")}><select className="adk-input" value={target} onChange={e=>setTarget(e.target.value)}><option value="">{uiText("创建新工作簿")}</option>{sheets.map(s=><option key={s.id} value={s.id}>{uiText("追加到") + " "}{s.title}</option>)}</select></Field>
        <Field label={uiText("披露日上限")} small={uiText("仅写入该日已披露的版本。行情按交易日筛选，复权数据可能含事后调整。")}><input type="date" className="adk-input" value={asOf} onChange={e=>setAsOf(e.target.value)}/></Field>
      </div>
      {!target&&<label className="adk-check"><input type="checkbox" checked={replay} onChange={e=>setReplay(e.target.checked)}/>{uiText("标记为历史回放（披露日上限需单独设置）")}</label>}
      {props.partial&&<small>{uiText("仅含已加载的部分数据，需要更多期间时请先在原表加载。")}</small>}
      {mode==='series'&&peers.length>1&&<label className="adk-check"><input type="checkbox" checked={omitBlank} onChange={e=>omit(e.target.checked)}/>{uiText("略过所选期间均无披露的同业科目列")}{result?.omitted?'（'+result.omitted+(" " + uiText("列）")):''}</label>}
      {result?<div className="adk-subtle">{width-result.omitted}{" " + uiText("列 ×") + " "}{height}{" " + uiText("行 ·") + " "}{result.used}{" " + uiText("个有值单元格 ·") + " "}{result.missing}{" " + uiText("处缺失保留空白。单元格保留各自的单位、原值及来源。")}{!!result.different&&<label className="adk-check"><input type="checkbox" checked={latest} onChange={e=>accept(e.target.checked)}/>{result.different}{" " + uiText("处有多次不同披露，选择披露日最晚的版本。仍有歧义的") + " "}{result.unresolved}{" " + uiText("处留空。")}</label>}</div>:<p role="alert">{uiText("请选择期间和指标，控制在 5,000 行、256 列和 60,000 格以内。")}</p>}
    </div><footer>{error&&<span role="alert">{error}</span>}<button className="adk-btn" disabled={busy} onClick={close}>{uiText("取消")}</button>
      <button className="adk-btn adk-primary" disabled={busy||!result?.used} onClick={()=>void create()}><FileSpreadsheet/>{target?uiText("追加工作表"):uiText("创建工作簿")}<ArrowRight/></button>
    </footer></div>
  </Modal>
}
