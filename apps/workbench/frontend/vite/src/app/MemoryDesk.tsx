import { uiText } from '../i18n/locale';
import {readPage,useExcerptSaved} from './projectReads'
import ResearchMarkdown from './ResearchMarkdown'
import {WorkReader} from './WorkReader'
import {useEffect,useState} from 'react'
import {assetRequest} from '../api/assetWorkspace'
import {chars,itemPath,threadUrl,workUrl,type WorkItem} from '../api/projectWork'
import {ContinuityList} from './ResearchContinuity'
import {BookOpen,FileText,History} from 'lucide-react'

const eligible=(i:WorkItem)=>i.recall&&(i.important||i.tracking||i.adopted)
const filters=[uiText("全部摘录"),uiText("可自动回忆"),uiText("仅留存"),uiText("跟踪中")]
export function MemoryDesk({p,ro,thread,manage=false}:{p:string;ro:boolean;thread:string;manage?:boolean}){
 const [tab,choose]=useState(thread?'uses':manage?'manage':'active')
 const [seen,set]=useState<string[]>([tab])
 function visit(id:string){choose(id);set(old=>old.includes(id)?old:[...old,id])}
 return <section className="paper-library rf">
 <header><h2>{uiText("研究记忆")}</h2>
 <button aria-pressed={tab==='active'} onClick={()=>visit('active')}><BookOpen/>{uiText("可自动回忆")}</button>
 <button aria-pressed={tab==='manage'} onClick={()=>visit('manage')}>{uiText("全部摘录与设置")}</button>
 <button aria-pressed={tab==='uses'} onClick={()=>visit('uses')}><History/>{uiText("实际使用记录")}</button>
 <a href={workUrl(p)}>{uiText("从会话整理")}</a></header>
 {seen.includes('active')&&<div className="rf-active" hidden={tab!=='active'}><ContinuityList p={p} startMemory usesOnly/></div>}
 {seen.includes('manage')&&<div hidden={tab!=='manage'}><Manage p={p} ro={ro}/></div>}
 {seen.includes('uses')&&<div hidden={tab!=='uses'}><ContinuityList p={p} thread={thread} usesOnly/></div>}
 </section>
}
function Manage({p,ro}:{p:string;ro:boolean}){
 const changed=useExcerptSaved()
 const [unavailable,missing]=useState(0)
 const [reader,open]=useState(''),[initial,start]=useState(true)
 const [rows,set]=useState<WorkItem[]>([]),[error,fail]=useState(''),[busy,lock]=useState(false)
 const [tick,refresh]=useState(0),[filter,choose]=useState(0),[id,pick]=useState(''),[q,query]=useState('')
 const [detail,expand]=useState(false)

 useEffect(()=>{
  let live=true
  async function read(){
   lock(true);fail('')
   const block:WorkItem[]=[]
   let offset=0,snapshot=''
   while(live){
    const page=await readPage(p,{view:'items',limit:'100',offset:String(offset),...(snapshot?{snapshot}:{})})
    if(!live)return
    missing(page.unavailable||0);block.push(...page.items);set([...block]);snapshot=page.snapshot||'';start(false)
    if(!page.next_offset||page.next_offset<=offset)return
    offset=page.next_offset
   }
  }
  read().catch(e=>live&&(set([]),fail(e.message))).finally(()=>{if(live){start(false);lock(false)}})
  return ()=>{live=false}
 },[p,tick])
 useEffect(()=>{
  const reset=()=>{start(true);set([]);open('');refresh(n=>n+1)}
  const sync=(event:Event)=>{
   if((event as CustomEvent).detail?.project===p)refresh(n=>n+1)
  }
  window.addEventListener('finsight-identity-restored',reset)
  window.addEventListener('finsight-excerpts-changed',sync)
  return ()=>{
   window.removeEventListener('finsight-identity-restored',reset)
   window.removeEventListener('finsight-excerpts-changed',sync)
  }
 },[p])
 function invalidate(){
  start(true);set([]);refresh(n=>n+1)
 }
 function onChange(removed:boolean){
  if(removed){open('');set(old=>old.filter(row=>row.id!==reader))}
  changed(p)
  window.dispatchEvent(new Event('finsight-project-change'))
 }
 const matches=(r:WorkItem,f:number)=>[true,eligible(r),!eligible(r),r.tracking][f]
 const found=rows.filter(r=>matches(r,filter)&&[r.title,r.note,...r.tags,r.preview,r.source_title].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
 const selected=found.find(r=>r.id===id)||found[0]
 async function change(i:WorkItem,patch:Partial<Pick<WorkItem,'tracking'|'recall'>>){
  const {revision,title,note,tags,adopted,important,tracking,recall}=i
  lock(true);fail('')
  try{
   const next=await assetRequest<WorkItem>(itemPath(p,i.id),'PUT',{revision,title,note,tags,adopted,important,tracking,recall,...patch})
   if(next.id!==i.id||next.revision<=revision)throw Error(uiText("未能核实保存回执，请刷新摘录。"))
   set(old=>old.map(r=>r.id===next.id?next:r))
   changed(p,false)
   window.dispatchEvent(new Event('finsight-project-change'))
  }catch(e){if([401,403,404,409].includes((e as {status:number}).status))invalidate();fail((e as Error).message)}finally{lock(false)}
 }
 if(initial&&!reader)return <p role="status">{uiText("正在核对摘录与原文版本…")}</p>
 const length=selected?selected.end-selected.start:0
 const more=!!selected&&length>chars(selected.preview)
 return <><nav><button disabled={busy} onClick={()=>refresh(tick+1)}>{uiText("刷新摘录")}</button>{filters.map((label,f)=><button key={label} aria-pressed={filter===f} onClick={()=>choose(f)}>{label} {rows.filter(r=>matches(r,f)).length}</button>)}<input type="search" placeholder={uiText("查找主题、备注或原句")} aria-label={uiText("检索摘录")} value={q} onChange={e=>query(e.target.value)}/></nav>
 {unavailable>0&&<p role="status">{uiText("有") + " "}{unavailable}{" " + uiText("项暂时无法核对，只列出仍可读取的摘录。")}</p>}
 {error&&<p role="alert">{error}</p>}
 {selected?<div className="rf-memory"><aside>{found.map(r=><button key={r.id} aria-pressed={selected===r} onClick={()=>{if(selected.id!==r.id)expand(false);pick(r.id)}}><small>{eligible(r)?uiText("可自动回忆"):uiText("仅留存")}{r.tracking&&(" " + uiText("· 跟踪中"))}{r.adopted&&(" " + uiText("· 已采用"))}</small>{r.title}</button>)}</aside>
 <article><small>{uiText("来源 ·") + " "}{selected.source_title} · v{selected.revision}</small>
 <h2>{selected.title}</h2><p>{selected.note||uiText("未添加整理备注")}</p>
 <div className="rf-quote-view">
   <div><small>{more?uiText("原文预览"):uiText("原文")}{" " + uiText("· 共") + " "}{length.toLocaleString()}{" " + uiText("字符")}</small>
     <button type="button" onClick={()=>open(selected.id)}><FileText/>{uiText("原文与整理设置")}</button></div>
   <ResearchMarkdown>{selected.preview+(more?'…':'')}</ResearchMarkdown>
 </div><small>{selected.tags.join('  ·  ')}</small>
 <h3>{eligible(selected)?uiText("已允许按问题匹配"):uiText("不会自动带入新对话")}</h3>
 <p>{!selected.recall?uiText("此摘录未开启回忆。"):eligible(selected)?uiText("允许回忆，且已标为重要、跟踪或采用。实际命中可在使用记录中查看。"):uiText("开启回忆后还需标为重要、跟踪或采用才能参与匹配。")}</p>
 <nav>{!ro&&<><button disabled={busy} onClick={()=>change(selected,{recall:!selected.recall})}>{selected.recall?uiText("停止回忆"):uiText("允许回忆")}</button><button disabled={busy} onClick={()=>change(selected,{tracking:!selected.tracking})}>{selected.tracking?uiText("取消跟踪"):uiText("加入跟踪")}</button></>}
 <a href={threadUrl(selected)}>{uiText("原会话 ↗")}</a></nav>
 <details key={selected.id} onToggle={e=>expand(e.currentTarget.open)}><summary>{uiText("这条摘录的使用记录")}</summary>{detail&&<ContinuityList key={selected.id} p={p} kind="item" ident={selected.id}/> }</details>
 </article></div>:!error&&<p>{busy?uiText("正在读取摘录…"):uiText("没有匹配的摘录")}</p>}
 {reader&&<WorkReader project={p} id={reader} topics={[...new Set(rows.flatMap(i=>i.tags))]} archived={ro} close={()=>open('')} changed={onChange} invalid={invalidate}/>}</>
}
