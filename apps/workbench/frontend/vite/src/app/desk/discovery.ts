import { uiText } from '../../i18n/locale';
import {asSource,inProject,normalize,roleNames,sourceNames,types,type Entry,type Material,type Source} from './records'
import {changes,conflicts} from './organization'

// These are retrieval hints only. Never replace the analyst's question, cash
// flow definitions, approved editions or an actual model read with a match.
const aliases=[
  /谷歌|谷哥|\b(?:googl?|google|alphabet)\b/i, /微软|\b(?:msft|microsoft|azure)\b/i,
  /亚马逊|\b(?:amzn|amazon|aws)\b/i, /英伟达|\b(?:nvda|nvidia)\b/i, /苹果|\b(?:apple|aapl)\b/i,
  /脸书|\b(?:meta|facebook)\b/i, /特斯拉|\b(?:tsla|tesla)\b/i, /台积电|\b(?:tsm|tsmc)\b/i
]
const topics:[string,RegExp][]=[
  ['扩建投资',/扩建|扩产|扩张|资本开支|资本支出|购建|capex/i],
  ['资金覆盖',/钱.{0,6}够|自筹|缺口|现金|预算|资金|试算|垫资|覆盖/],
  ['判断变化',/分歧|反方|没谈拢|改判|推翻|失效|扩大|收窄|异议|不同意/],
  ['付款安排',/设备款|支付|应付|付款|交付|租赁/],
  ['云业务',/云业务|云增长|云服务|cloud|azure|aws/i],
  ['算力',/推理|训练|算力|gpu|tpu/i],['回款',/回款|应收|账期/]
]
export type Match={source:Source;row?:Entry;group:string;label:string;score:number;reason:string;check:string;note:string}
const byScore=(a:Match,b:Match)=>b.score-a.score
export function discoverLocal(text:string,items:Entry[],materials:Material[],day:string){
  const query=normalize(text).slice(0,600)
  const issuers=aliases.filter(re=>re.test(query))
  const years=new Set(query.match(/(?:19|20)\d{2}/g)||[])
  for(const [word,delta] of [['明年',1],['今年',0],['去年',-1],['后年',2]] as const)
    if(query.includes(word))years.add(String(Number(day.slice(0,4))+delta))
  const words=new Set(query.match(/[a-z0-9]{2,}/g)||[])
  for(const m of query.matchAll(/(?=([\u3400-\u9fff]{2}))/g))words.add(m[1])
  const themes=topics.filter(([,re])=>re.test(query))
  const keywords=[...words].filter(w=>!issuers.some(re=>re.test(w))&&!years.has(w))
  const rows=items.filter(r=>inProject(r)&&r.kind!=='folder')
  const subjects=new Map(rows.filter(r=>r.kind==='subject').map(r=>[r.id,r.title]))
  const results:Match[]=[]
  function add(source:Source,group:string,label:string,related:string,note:string,check:string,row?:Entry){
    const title=normalize(source.title),scope=title+' '+normalize(related)
    const direct=issuers.some(re=>re.test(title)),company=direct||issuers.some(re=>re.test(scope))
    if(issuers.length&&!company)return
    const matched=keywords.filter(w=>scope.includes(w))
    const year=Array.from(years).find(y=>scope.includes(y))
    const found=themes.filter(([,re])=>re.test(scope)).map(([name])=>name)
    // If the analyst specified a topic, an issuer or year by itself is too
    // broad. Keep company-only browsing available for short directory queries.
    if(themes.length&&!found.length)return
    if(!themes.length&&years.size&&!year&&!matched.length)return
    if(!company&&!found.length&&!matched.length&&!year)return
    const score=(direct?12:company?9:0)+(year?11:0)+found.length*5+Math.min(matched.length*2,8)
      +(title.includes(query)?8:0)+(row?.starred?1:0)-(row?.origin==='replay'?6:0)
    const reason=[company?uiText("同一对象"):'',year,...found,...(!found.length&&!company&&!year?matched.slice(0,2):[])].filter(Boolean).join(' · ')
    results.push({source,group,label,score,reason,check,note,row})
  }
  for(const row of rows){
    if(!['document','sheet','claim','forecast','work'].includes(row.kind))continue
    const scope=[...row.links.map(k=>subjects.get(k)),...row.tags,row.category,row.forecast?.period].join(' ')
    add(asSource(row),row.kind,types[row.kind],scope,row.brief,row.next_check||row.forecast?.next_check||'',row)
  }
  for(const m of materials){
    if(m.recall===false||['history','test'].includes(m.role)||!['document','item','model','question'].includes(m.kind))continue
    const group=['primary','alternative'].includes(m.role)?m.role:m.kind
    add(m,group,m.kind==='model'?'试算模型':roleNames[group]||sourceNames[m.kind],
      [m.folder,m.period,...m.tags||[]].join(' '),m.preview,'')
  }
  results.sort(byScore)
  const chosen:Match[]=[]
  const pick=(r?:Match)=>{if(r&&!chosen.includes(r))chosen.push(r)}
  const first=(group:string)=>results.find(r=>r.group===group)
  const claims=results.filter(r=>r.group==='claim')
  const candidates=new Set(claims.map(r=>r.row))
  const pairs=conflicts(rows.filter(r=>candidates.has(r)||r.kind==='work'))
  const pair=claims.map(r=>pairs.find(p=>p.a===r.row||p.b===r.row)).find(Boolean)
  const opposed=pair?claims.filter(r=>r.row===pair.a||r.row===pair.b):[]
  pick(results[0])
  if(opposed.length===2)opposed.forEach(pick)
  for(const group of ['primary','alternative','model','sheet','document','forecast','question','claim','item','work'])pick(first(group))
  const shown=chosen.slice(0,10)
  const selected=new Set(results.map(r=>r.row?.id))
  const updates=changes(rows,materials).filter(c=>selected.has(c.entry.id))
  return {shown,updates,opposed:opposed.length===2?opposed:[],remaining:results.filter(r=>!shown.includes(r)),years:[...years]}
}
