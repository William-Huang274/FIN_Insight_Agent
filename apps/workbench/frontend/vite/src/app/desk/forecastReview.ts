import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {asSource,editionUrl,formatNumber,today,type Entry,type Forecast,type Start} from './records'
import type {TableSeed,TableSource} from './EditorBridge'

export type Point=Entry & {forecast:Forecast}
const Amount=Decimal.clone({precision:60})
export const isPoint=(r?:Entry):r is Point=>!!r&&!r.archived&&r.kind==='forecast'&&!!r.forecast
const identity=(v:string)=>v.normalize('NFKC').trim().replace(/\s+/g,' ')
const order=(a:Point,b:Point)=>a.forecast.as_of.localeCompare(b.forecast.as_of)||a.forecast.period.localeCompare(b.forecast.period,'zh-CN',{numeric:true})||a.id.localeCompare(b.id)
const delta=(r:Point)=>new Amount(r.forecast.actual!).minus(r.forecast.expected)
export const money=(value:Decimal)=>formatNumber(value.toFixed())
export const signed=(value:Decimal)=>(value.gt(0)?'+':'')+money(value)
export const end=(rows:Point[])=>rows[rows.length-1]

// Only explicit, compatible predecessor edges join periods. Subjects, tags and
// similar names alone cannot make independent views part of a single series.
export function forecastChains(items:Entry[]){
  const all=new Map(items.map(r=>[r.id,r]))
  const parent=new Map<string,string>()
  const subjects=(point:Point)=>point.links.filter(k=>{
    const s=all.get(k)
    return s?.kind==='subject'&&['公司','机构','非上市公司','上市公司'].includes(s.category)
  }).sort().join('/')
  const find=(key:string)=>{
    let root=key
    while(parent.has(root))root=parent.get(root)!
    while(parent.has(key)){
      const next=parent.get(key)!
      parent.set(key,root)
      key=next
    }
    return root
  }
  const rows=items.filter(isPoint).sort(order)
  for(const r of rows)for(const s of r.sources){
    if(s.kind!=='entry'||!s.version)continue
    const before=all.get(s.id)
    if(!isPoint(before)||before.origin!==r.origin||subjects(r)!==subjects(before))continue
    const f=r.forecast,g=before.forecast
    if(identity(f.metric)!==identity(g.metric)||identity(f.unit)!==identity(g.unit))continue
    const a=find(r.id),b=find(before.id)
    if(a!==b)parent.set(a,b)
  }
  const chains=new Map<string,Point[]>()
  for(const r of rows){
    const key=find(r.id)
    if(!chains.has(key))chains.set(key,[])
    chains.get(key)!.push(r)
  }
  return Array.from(chains.values()).sort((a,b)=>Number(b.length>1)-Number(a.length>1)||order(end(b),end(a)))
}
export function analyze(rows:Point[]){
  const deltas=new Map<string,Decimal>()
  let high=0,low=0,flips=0,worst:Point|undefined
  let total=new Amount(0),maximum=new Amount(0)
  const seen=new Set<string>(),repeated=new Set<string>()
  for(const row of rows){
    const f=row.forecast,period=identity(f.period)
    if(seen.has(period))repeated.add(period)
    seen.add(period)
    if(f.actual==null)continue
    const d=delta(row)
    deltas.set(row.id,d)
    if(d.gt(0))high++
    if(d.lt(0))low++
    if(new Amount(f.actual).times(f.expected).lt(0))flips++
    if(!worst||maximum.lt(d.abs())){worst=row;maximum=d.abs()}
    total=total.plus(d.abs())
  }
  const n=deltas.size
  const mean=n&&!repeated.size?total.div(n):undefined
  return {deltas,high,low,flips,worst,maximum,n,mean,repeated}
}
export function continuation(r:Point,items:Entry[]):Start{
  const f=r.forecast
  // Deliberately leave the information date blank in a replay. Today's date
  // would make next quarter's actual impossible to record and risk look-ahead.
  const as_of=r.origin==='replay'?'':today()
  return {kind:'forecast',values:{title:r.title.slice(0,170)+' · 下一期',links:r.links.filter(id=>items.some(v=>v.id===id)),
    tags:r.tags,sources:[asSource(r)],origin:r.origin,forecast:{metric:f.metric,period:'',unit:f.unit,expected:'',basis:'',as_of}}}
}
export function assessment(r:Point,items:Entry[]):Start{
  const f=r.forecast
  return {kind:'claim',values:{title:r.title.slice(0,170)+' · 复盘判断',category:'研究判断',links:[r.id,...r.links.filter(id=>items.some(v=>v.id===id))],
    origin:r.origin==='replay'?'replay':'manual',sources:[asSource(r),...f.proof?[f.proof]:[]],brief:f.finding,next_check:f.next_check}}
}

export async function comparisonSheet(p:string,rows:Point[],items:Entry[]):Promise<Start>{
  if(!rows.length||rows.length>96)throw Error(uiText("请按信息截止日选取 1 至 96 条记录，避免工作簿引用过多。"))
  const {fromSeed}=await import('./sheets/workbook')
  const last=end(rows)
  const {unit,metric}=last.forecast
  const refs:TableSource[]=[],cells:Record<string,TableSource>={}
  const header=[uiText("期间"),uiText("锁定预测"),uiText("实际值"),uiText("实际减预测"),uiText("绝对差"),uiText("相对差异"),uiText("信息截止日"),uiText("披露日期"),uiText("数值单位")]
  const seed:TableSeed={title:'预测复盘',rows:[header],sourceCells:cells,sources:refs}
  const links=new Set<string>()
  for(const [i,r] of rows.entries()){
    const f=r.forecast
    const src={title:r.title+' · v'+r.revision,unit,period:f.period,url:new URL(editionUrl(p,r.id,r.revision),location.origin).href,
      ref:['信息截至 '+f.as_of,metric,r.digest].join(' · ')}
    const actual=f.proof?{...src,title:f.proof.title,url:f.proof.url||src.url,
      ref:[src.ref,'实绩依据',f.proof.locator,f.proof.digest].filter(Boolean).join(' · ')}:undefined
    refs.push(src)
    if(actual)refs.push(actual)
    seed.rows.push([f.period,f.expected,f.actual??null,null,null,null,f.as_of,f.released_on||null,unit])
    for(const key of ['A','B','G','I'])cells[key+(i+2)]=src
    if(actual)for(const key of ['C','H'])cells[key+(i+2)]=actual
    links.add(r.id)
    for(const id of r.links)if(items.some(e=>e.id===id&&(e.kind==='subject'||e.kind==='work')))links.add(id)
  }
  if(links.size>160)throw Error(uiText("关联对象超过 160 项。请缩小复盘时段。"))
  const sheet=fromSeed(seed,'预测复盘')
  sheet.widths={0:175,1:125,2:125,3:135,4:115,5:110,6:130,7:130,8:105}
  for(const [i,r] of rows.entries()){
    const n=String(i+2)
    const f=r.forecast
    for(const col of ['A','G','H','I']){
      const cell=sheet.cells[col+n]
      if(cell){cell.literal=true;cell.format={number:'text'}}
    }
    const decimals=Math.max(new Amount(f.expected).decimalPlaces(),new Amount(f.actual??0).decimalPlaces())
    const format=decimals<=12?{number:'number' as const,decimals}:undefined
    for(const col of ['B','C'])if(sheet.cells[col+n])sheet.cells[col+n].format=format
    if(f.actual==null)continue
    sheet.cells['D'+n]={kind:'formula',raw:'=C'+n+'-B'+n,format}
    sheet.cells['E'+n]={kind:'formula',raw:'=ABS(D'+n+')',format}
    sheet.cells['F'+n]={kind:'formula',raw:'=IF(B'+n+'=0,"",D'+n+'/ABS(B'+n+'))',format:{number:'percent',decimals:2}}
  }
  const title=last.title.slice(0,142)+(" " + uiText("· 跨期复盘"))
  const brief=metric+'（'+unit+'）。原预测与实绩分别指向本次核对版本和披露。正数代表实际高于预测，预测为零时相对差异留空。'
  return {kind:'sheet',values:{title,brief,links:Array.from(links),sources:rows.map(asSource),origin:last.origin==='replay'?'replay':'manual'},
    data:{format:'finsight.sheet.v1',active:sheet.id,sheets:[sheet]}}
}
