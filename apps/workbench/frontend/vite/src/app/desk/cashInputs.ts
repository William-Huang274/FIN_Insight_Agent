import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {columns} from './cashOutlook'
import {today} from './records'

const cash='NetCashProvidedByUsedInOperatingActivities',cap='PaymentsToAcquirePropertyPlantAndEquipment'
type Fact={id:string;source_id:string;entity_id:string;accession:string;concept:string;taxonomy:string;period_start:string;period_end:string;report_end?:string;unit:string;value:string;form:string;filed_at:string;filing_url?:string}
type Grid={items:Fact[];release?:string;next_offset:number|null;total:number}
const productive='PaymentsToAcquireProductiveAssets'
type Detail=Fact&{statement_release_sha256?:string;statement_occurrences?:{
  statement:string;source_id:string;raw_label:string;dimensions:unknown[];is_current:number;in_label:number;locator?:string;displayed?:string
}[]}
// Some companies include software and intangibles. Validate the original
// statement line and revision for this broader tag before using it as PP&E.
async function verifiedAssets(entity:string,release:string,signal:AbortSignal){
  const verified=new Map<string,Detail&{lineSource:string}>()
  let offset=0
  for(;;){
    const q=new URLSearchParams({kind:'financial',account:'cashflow',query:productive,view:'detail',limit:'100',offset:String(offset),as_of:today()})
    const res=await fetch('/api/v1/data-library/companies/'+encodeURIComponent(entity)+'/data?'+q,{signal})
    if(!res.ok)throw Error(uiText("无法核对购建原始行名，请重试或逐期核对原件。"))
    const page:Grid=await res.json()
    for(const row of page.items as Detail[]){
      if(row.entity_id!==entity||row.concept!==productive||!release||row.statement_release_sha256!==release)continue
      // Company Facts and the filed iXBRL page have separate source IDs.
      // Occurrences are already joined on fact_id. Keep the unique current
      // filing locator alongside the dataset ID, never borrow a comparison.
      const lines=row.statement_occurrences?.filter(x=>x.statement==='cashflow'&&x.is_current&&!x.in_label)
      if(lines?.length===1&&lines[0].source_id&&lines[0].dimensions?.length===0&&
        (!lines[0].displayed||new Decimal(lines[0].displayed).abs().eq(row.value))&&
        /^(?:purchases of|investment in|additions to) property(?:,? plant,?)? and equipment$/i.test(lines[0].raw_label.trim()))
        verified.set(row.id,{...row,lineSource:[lines[0].source_id,lines[0].locator].filter(Boolean).join('#')})
    }
    if(page.next_offset===null)break
    if(!page.items.length||page.next_offset!==offset+page.items.length||page.next_offset>=18000)throw Error(uiText("购建明细分页异常。"))
    offset=page.next_offset
  }
  return verified
}
function filing(r:Fact){
  const digits=r.accession.replaceAll('-','')
  return /^https:\/\/www\.sec\.gov\/Archives\//i.test(r.filing_url||'')?r.filing_url!:
    'https://www.sec.gov/Archives/edgar/data/'+Number(digits.slice(0,10))+'/'+digits+'/'+r.accession+'-index.htm'
}

export async function loadSeries(entity:string,signal:AbortSignal){
  let offset=0,release='',total=-1
  const reports=new Map<string,Fact[]>()
  for(;;){
    const q=new URLSearchParams({kind:'financial',account:'cashflow',view:'statement',limit:'900',offset:String(offset),as_of:today()})
    const res=await fetch('/api/v1/data-library/companies/'+encodeURIComponent(entity)+'/data?'+q,{signal})
    if(!res.ok)throw Error(uiText("现金流量表读取失败（")+res.status+'）')
    const part:Grid=await res.json()
    if(!Array.isArray(part.items)||!Number.isSafeInteger(part.total)||part.total>18000||
       offset&&((part.release||'')!==release||part.total!==total))throw Error(uiText("数据范围过大或版本已变，请重新核对原表。"))
    release=part.release||''
    total=part.total
    for(const r of part.items){
      if(r.entity_id!==entity||r.taxonomy!=='us-gaap'||![cash,cap,productive].includes(r.concept)||r.unit!=='USD'||
        r.period_end!==r.report_end||!['10-Q','10-K','10-Q/A','10-K/A'].includes(r.form)||
        !/^\d{10}-\d\d-\d{6}$/.test(r.accession)||r.period_start!==r.period_end.slice(0,4)+'-01-01'||
        !/^\d{4}-(03-31|06-30|09-30|12-31)$/.test(r.period_end)||r.filed_at>today())continue
      const group=reports.get(r.period_end)||[]
      group.push(r)
      reports.set(r.period_end,group)
    }
    offset+=part.items.length
    if(part.next_offset===null&&offset===total)break
    if(!part.items.length||part.next_offset!==offset||offset>=total)throw Error(uiText("原表分页不完整，请重读。"))
  }
  const periods=Array.from(reports.keys()).sort()
  const first=periods.findIndex(v=>v.endsWith('03-31'))
  if(first<0)throw Error(uiText("没有可核对的自然年累计原表。可改用下方的底稿输入。"))
  const assets=periods.some(p=>reports.get(p)!.some(r=>r.concept===productive))?await verifiedAssets(entity,release,signal):undefined
  const lines=periods.slice(first).map(end=>{
    const all=reports.get(end)!
    const initial=all.reduce((a,b)=>a.filed_at<=b.filed_at?a:b)
    const rows=all.filter(r=>r.filed_at===initial.filed_at)
    const oc=rows.filter(r=>r.concept===cash),spend=rows.filter(r=>{
      if(r.concept!==productive)return r.concept===cap
      const proof=assets?.get(r.id)
      return proof&&proof.accession===r.accession&&proof.source_id===r.source_id&&proof.value===r.value&&
        proof.period_start===r.period_start&&proof.period_end===end&&proof.unit===r.unit
    })
    if(!spend.length&&rows.some(r=>r.concept===productive))throw Error(end+(" " + uiText("的生产性资产可能包含软件或无形资产，未能确认单独的设备购建行。请查阅原表。")))
    if(oc.length!==1||spend.length!==1||oc[0].source_id!==spend[0].source_id||oc[0].accession!==spend[0].accession||
      rows.some(r=>!r.id||!r.source_id||!/^-?\d+(\.\d+)?$/.test(r.value)))
      throw Error(end+(" " + uiText("同一首报的两行不唯一或有缺失，请核对公司和原表。")))
    return [end.slice(0,4)+'Q'+Number(end.slice(5,7))/3,initial.filed_at,
      ...[oc[0],spend[0]].map(r=>new Decimal(r.value).div(1e6).toFixed()),filing(initial),
      [initial.accession,initial.source_id,oc[0].id,spend[0].id,release,spend[0].concept,assets?.get(spend[0].id)?.lineSource].filter(Boolean).join(' / ')].join('\t')
  })
  return [columns,...lines].join('\n')
}
