import { uiText } from '../../i18n/locale';
import {assetRequest, type AssetRef} from '../../api/assetWorkspace'
import {link, type Scenario, type Desk, current} from '../../api/desk'
import {threadUrl, type ProjectWork, type WorkRecord} from '../../api/projectWork'
import type {Content} from './EditorBridge'

export const types={subject:uiText("研究对象"),work:uiText("研究工作"),claim:uiText("研究判断"),forecast:uiText("预测"),document:uiText("文稿"),sheet:uiText("工作簿"),deck:uiText("演示文稿"),figure:uiText("图表"),folder:uiText("文件夹"),settings:uiText("偏好")}
export type Kind=keyof typeof types
export const status={draft:uiText("草稿"),active:uiText("进行中"),done:uiText("已完成"),review:uiText("待核实"),adopted:uiText("已采用"),rejected:uiText("保留异议"),locked:uiText("待披露"),checked:uiText("已复盘")}
export const positions={support:uiText("支持"),oppose:uiText("反对"),uncertain:uiText("暂不确定"),'':uiText("暂未标明立场")}
export const origins={manual:uiText("我创建"),assistant:uiText("AI 起草"),catalog:uiText("资料整理"),replay:uiText("历史回放")}
export const sourceNames={document:uiText("项目文件"),sec:uiText("财务快照"),model:uiText("模型"),question:uiText("研究问题"),item:uiText("研究记忆"),thread:uiText("会话"),entry:uiText("版本"),field:uiText("财务字段"),disclosure:uiText("披露"),web:uiText("网页"),archive:uiText("研究归档"),receipt:uiText("取数回执")}
export const roleNames:Record<string,string>={database:uiText("原始快照"),passage:uiText("原件选段"),working:uiText("工作稿"),primary:uiText("专题主稿"),alternative:uiText("备选与异议"),scenario:uiText("情景试算"),history:uiText("历史参考"),test:uiText("验收记录"),capture:uiText("摘录"),report:uiText("报告"),adopted:uiText("已采用"),reference:uiText("参考"),pending:uiText("待核实"),tracked:uiText("跟踪中"),draft:uiText("草稿")}
export const fileKinds:Kind[]=['document','sheet','deck','figure']
export const deliverables:Kind[]=[...fileKinds,'claim','forecast']
export type Source={
  kind:keyof typeof sourceNames
  id:string
  title:string
  version?:string
  digest?:string
  locator?:string
  period?:string
  unit?:string
  url?:string
}
export type Material=Source & {
  role:string
  folder:string
  preview:string
  updated_at:string
  sequence?:number
  model?:Scenario
  thread?:WorkRecord
  tags?:string[]
  recall?:boolean
}
export type Forecast={
  metric:string; period:string; unit:string; expected:string; as_of:string; basis:string
  actual?:string|null; released_on?:string|null; finding?:string; next_check?:string; proof?:Source|null
}
export type Card={
  title:string; kind:Kind; category:string; state:keyof typeof status; brief:string
  tags:string[]; links:string[]; sources:Source[]; due:string|null; owner_label:string
  origin:keyof typeof origins; forecast:Forecast|null; next_check:string
  position:''|'support'|'oppose'|'uncertain'; archived:boolean; starred:boolean
}
export type Entry=Card & {
  id:string; revision:number; updated_at:string; reason:string; action:string; digest:string
  variance?:{delta:string;pct:string|null}|null
}
export type FileData=Entry & {data:Content}
export type Shared={id:string; document:string; revision:number; version:number; title:string; active:boolean}
export type Index={items:Entry[]; bytes:number; capacity:number; shared:Record<string,Shared>}
export type Library={items:Material[]; filing:number; folders:string[]}
export type Change={id:string; base:number; card:Card; data?:Content; action?:'edit'|'review'|'save'|'restore'|'organize'|'assistant'; confirm?:boolean; reason?:string}
export type Start={kind:Kind; confirm?:boolean; reason?:string; values?:Partial<Card>; data?:Content; id?:string}
export type Option={auto:boolean; conversations:boolean; suggestions:boolean; hidden:string[]; excluded:string[]}
export const defaults:Option={auto:true,conversations:true,suggestions:true,hidden:[],excluded:[]}
export const root=(p:string)=>'projects/'+encodeURIComponent(p)+'/workspace'
export const readEntry=(p:string,id:string,revision?:number)=>assetRequest<FileData>(root(p)+'/'+encodeURIComponent(id)+(revision?'?revision='+revision:''))
export const save=(p:string,body:Change)=>assetRequest<Entry>(root(p),'PUT',body)
export const history=(p:string,id:string,before?:number)=>assetRequest<{items:Entry[];before:number|null}>(root(p)+'/'+id+'/versions'+(before?'?before='+before:''))
export const share=(p:string,id:string,body:{revision:number;previous:number;title?:string;text?:string;confirm:true;stop?:boolean})=>assetRequest<Shared>(root(p)+'/'+id+'/publication','POST',body)
export function cardOf(values:Partial<Card>): Card{
  const {title='',kind='document',category='',state='draft',brief='',tags=[],links=[],sources=[],due=null,
    owner_label='',origin='manual',forecast=null,next_check='',position='',archived=false,starred=false}=values
  return {title,kind,category,state,brief,tags,links,sources,due,owner_label,origin,forecast,next_check,position,archived,starred}
}
export function refOf({kind,id,title,version,digest,locator,period,unit,url}:Source):Source{
  return {kind,id,title:title.slice(0,200),version,digest,locator,period,unit,url}
}
export const asSource=(r:Entry):Source=>({kind:'entry',id:r.id,title:r.title,version:String(r.revision),digest:r.digest})
export const keyOf=(s:Source)=>[s.kind,s.id,s.version||''].join('/')
export const stableKey=(s:Source)=>s.kind+'/'+s.id
export const assetRef=(project:string,s:Source):AssetRef=>({project_id:project,kind:s.kind==='sec'?'sec':'document',asset_id:s.id,version_id:s.version||'',digest:s.digest||''})
export function addSource(list:Source[],s:Source){
  return list.some(a=>keyOf(a)===keyOf(s))?list:[...list,refOf(s)]
}
export const dateLabel=(at?:string|null,withTime=false)=>{
  if(!at)return '—'
  if(at.length<=10)return at
  const d=new Date(at)
  return Number.isFinite(+d)?d.toLocaleString('sv-SE',{year:'numeric',month:'2-digit',day:'2-digit',...(withTime?{hour:'2-digit',minute:'2-digit'}:{})}):at.slice(0,10)
}
export const today=()=>dateLabel(new Date().toISOString())
export const formatNumber=(s:string|number)=>String(s).replace(/^(-?\d+)(\..+)?$/,(_,a,b)=>a.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(b||''))
export const titleFor=(s:Source)=>s.title+(s.version&&/^\d+$/.test(s.version)?' · v'+s.version:'')
export const homeUrl=(p:string,section='home',id='')=>link(p,'studio',{section,...(id?{id}:{})})
export const editionUrl=(p:string,id:string,revision:number)=>homeUrl(p,'source','entry/'+id+'/'+revision)
// A bookmark may outlive the entry that first cited the file. Resolve only
// records already present in this project's authorized directory. The
// server will independently check the requested version when we read it.
export function storedEdition(key:string,index:Index):Source|undefined{
  if(!key.startsWith('entry/'))return
  const [,id,version,...rest]=key.split('/')
  if(rest.length||!/^[1-9]\d{0,14}$/.test(version))return
  const row=index.items.find(r=>r.id===id&&r.kind!=='settings')
  if(!row)return
  return {kind:'entry',id,title:row.title,version,digest:row.revision===Number(version)?row.digest:undefined}
}
export function referencedSource(key:string,index:Index):Source|undefined{
  if(key.startsWith('entry/'))return storedEdition(key,index)
  for(const e of index.items){
    if(!inProject(e))continue
    const source=e.sources.find(s=>keyOf(s)===key)
    if(source)return source
    if(e.forecast?.proof&&keyOf(e.forecast.proof)===key)return e.forecast.proof
  }
}
export const listOf=(text:string)=>Array.from(new Set(text.split(/[,，、;\n；]/).map(x=>x.trim()).filter(Boolean)))
export const textOf=(e:unknown)=>e instanceof Error?e.message:uiText("操作未完成，请稍后重试。")
export const normalize=(s:string)=>s.normalize('NFKC').toLowerCase().trim()
export const includes=(q:string,...parts:unknown[])=>!q||normalize(parts.filter(Boolean).join(' ')).includes(normalize(q))
export const tagsOf=(s:Entry|Material)=>[s.title,...s.tags||[],'brief' in s?s.brief:s.preview].join(' ')
export function sourceUrl(p:string,s:Source){
  switch(s.kind){
    case 'document':case 'sec':return link(p,'files',{asset:s.id,version:s.version||''})
    case 'model':return link(p,'scenarios',{model:s.id,revision:s.version||''})
    case 'item':return s.locator==='document'?link(p,'network',{document:s.id}):link(p,'work',{item:s.id,revision:s.version||''})
    case 'question':return link(p,'network',{question:s.id,revision:s.version||''})
    case 'entry':return homeUrl(p,'record',s.id)
    case 'thread':return threadUrl({thread_id:s.id,kind:s.locator==='research'?'research':'conversation'})
    case 'field':return link(p,'database',{section:'fields',field:s.id,revision:s.version||''})
    case 'archive':return link(p,'library',{record:s.id})
    case 'receipt':return link(p,'database',{record:s.id})
    default:return s.url&&validSourceUrl(s.url)?s.url:''
  }
}
export function sourceList(lib?:Library,desk?:Omit<Desk,'work'>,work?:ProjectWork,threads?:ProjectWork){
  const items:Material[]=[...lib?.items||[]]
  const native=current(desk?.models||[])
  for(const model of native)items.push({kind:'model',id:model.id,version:String(model.revision),title:model.title,unit:model.unit,period:model.period,updated_at:model.updated_at,preview:model.reason||model.period,role:'scenario',folder:'',model})
  for(const q of current(desk?.questions||[]))items.push({kind:'question',id:q.id,title:q.title,version:String(q.revision),updated_at:q.updated_at,preview:[q.hypothesis,...q.conditions].filter(Boolean).join(' · '),role:q.status==='closed'?'history':'tracked',folder:''})
  for(const m of current(desk?.documents||[]))items.push({kind:'item',id:m.id,version:String(m.revision),title:m.title,updated_at:m.updated_at,preview:m.preview||'',role:'passage',folder:'原件选段',locator:'document'})
  for(const m of work?.items||[])items.push({kind:'item',id:m.id,version:String(m.revision),title:m.title,updated_at:m.updated_at,preview:m.note||m.preview||'',tags:m.tags||[],recall:m.recall,role:m.adopted?'adopted':m.tracking?'tracked':m.important?'pending':'reference',folder:''})
  for(const t of threads?.records||[])items.push({kind:'thread',id:t.thread_id,version:t.checkpoint_id||'',title:t.title||t.question||'项目会话',updated_at:t.updated_at||'',preview:t.last_question||t.question||'',role:t.filing==='archived'?'history':t.is_draft?'draft':'reference',folder:'',thread:t,locator:t.kind})
  return items.sort((a,b)=>(b.updated_at||'').localeCompare(a.updated_at||''))
}
export function prefsOf(item?:FileData):Option{
  const d=item?.data||{}
  return {auto:d.auto!==false,conversations:d.conversations!==false,suggestions:d.suggestions!==false,hidden:Array.isArray(d.hidden)?d.hidden:[],excluded:Array.isArray(d.excluded)?d.excluded:[]}
}
export function byDate(a:Entry,b:Entry){return (a.due||'9999').localeCompare(b.due||'9999')||b.updated_at.localeCompare(a.updated_at)}
export const dueSoon=(r:Entry)=>!!r.due&&!['done','checked','rejected'].includes(r.state)
export const inProject=(e:Entry)=>!e.archived&&e.kind!=='settings'

// Use the current project's visible heads, never a second catalog or an
// automatic HTTP request to a source. A source may have many citing records.
export function projectWebSources(entries:Entry[]){
  const byKey=new Map<string,Source>()
  for(const item of entries){
    if(!inProject(item))continue
    for(const source of item.sources){
      if(source.kind!=='web'||!source.url||byKey.has(keyOf(source)))continue
      byKey.set(keyOf(source),source)
    }
  }
  return [...byKey.values()]
}
export const matchesSource=(q:string,s:Source)=>includes(q,s.title,s.period,s.locator,s.url,sourceNames[s.kind])
export const sourceHint=(s:Source)=>[sourceNames[s.kind],s.period,s.version&&/^\d+$/.test(s.version)&&'v'+s.version].filter(Boolean).join(' · ')

export function validSourceUrl(address:string){
  if(!/^https?:\/\/[^\s]+$/.test(address))return false
  try{
    const parsed=new URL(address)
    return !!parsed.hostname&&!parsed.username&&!parsed.password
  }catch{return false}
}

// Distinct annotations of the same page should not change earlier citations.
// Reuse the identifier when the description is unchanged, including long URLs.
export function identifyWebSource(row:Omit<Source,'id'>,known:Source[]):Source{
  const url=row.url||''
  const match=known.find(s=>s.kind==='web'&&s.url===url&&s.title===row.title&&
    (s.period||'')===(row.period||'')&&(s.locator||'')===(row.locator||'')&&(s.unit||'')===(row.unit||''))
  if(match)return refOf(match)
  const id=url.length<=512&&!known.some(s=>s.kind==='web'&&s.id===url)?url:crypto.randomUUID()
  return {...row,id}
}
