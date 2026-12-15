import { uiText } from '../i18n/locale';
import {useEffect,useState,useRef} from 'react'
import {pref,openVisiblePage} from './DeskPane'
import {PanelRight,Maximize,Minimize,X,ExternalLink,BookOpen,Database,Files,SlidersHorizontal,History} from 'lucide-react'
import {assetRequest} from '../api/assetWorkspace'
import {desk,link,type Ref,type Desk} from '../api/desk'
import {workUrl} from '../api/projectWork'
import {itemLabel,stageName,type Trail,type Selection} from './evidence'
import {EvidenceBrowser} from './EvidencePanel'
import {ConversationMemory,type ContextMemory} from './ConversationMemory'
import {WorkingNotes} from './WorkingNotes'
export {pref} from './DeskPane'
import './session-shelf.css'
import {Panel} from './ResearchContinuity'
import {ArchiveList} from './ResearchArchive'

const tabs=[uiText("知识库"),uiText("数据库"),uiText("底稿"),uiText("模型"),uiText("记忆")]
const icons=[BookOpen,Database,Files,SlidersHorizontal,History]

export function ShelfButton({open,onClick}:{open:boolean;onClick:()=>void}){
 return <button className="ss-toggle" aria-label={uiText("项目工作区")} title={uiText("项目工作区")} aria-expanded={open} onClick={onClick}><PanelRight size={18}/><span>{uiText("工作区")}</span></button>
}
type Row={group:string;title:string;url?:string;source?:Selection}
function detail(row:Row){
 const x=row.source?.item
 if(!x)return ''
 const pos=x.source_offset??x.original?.passage_offset
 return [x.page!=null?'第 '+x.page+' 页':'',x.value!=null?String(x.value)+' '+(x.unit||''):'',
  row.source?.binding?.claim?.slice(0,90)||x.quotes?.[0]?.slice(0,90),
  pos!=null?'原文位置 '+pos:'',x.characters?x.characters+' 字符':''].filter(Boolean).join(' · ')
}
function grouped(list:Row[],choose:(row:Row)=>void){
 // A shared title is only a display group. Never coalesce distinct source identities.
 const byTitle=new Map<string,Row[]>()
 for(const row of list){
  if(!byTitle.has(row.title))byTitle.set(row.title,[])
  byTitle.get(row.title)!.push(row)
 }
 return Array.from(byTitle,([title,items])=>{
  if(items.length===1)return <button key={title} onClick={()=>choose(items[0])}>{title}</button>
  return <details key={title} className="ss-group ss-same"><summary>{title} · {items.length}{" " + uiText("条记录")}</summary>
   {items.map((row,i)=><button key={row.url||row.source!.item.id} onClick={()=>choose(row)}>{uiText("第") + " "}{i+1}{" " + uiText("条") + " "}{detail(row)||uiText("查看原始记录")}</button>)}
  </details>
 })
}
type Fields={rows:{id:string;title:string;period:string;revision:number}[],reads:{thread:string;id:string;revision:number}[]}
type Props={answer?:string;p:string;thread:string;trail:Trail;refs?:Ref[];memory?:ContextMemory;sponsored:boolean;close:()=>void}
export function SessionShelf({p,thread,answer,trail,refs=[],memory,sponsored,close}:Props){
 const key=pref(p)+'.'+thread
 const [tab,choose]=useState(()=>Math.max(0,tabs.indexOf(sessionStorage.getItem(key)||'')))
 const [full,expand]=useState(false),[all,scope]=useState(false),[q,find]=useState('')
 const [view,show]=useState<Selection>(),[catalog,set]=useState<Row[]>([]),[error,fail]=useState('')
 const [pending,wait]=useState(false)
 const [selected,select]=useState(''),[pages,open]=useState<Record<string,string>>({})
 const urls=[link(p,'library'),link(p,'database'),link(p,'papers'),link(p,'scenarios'),link(p,'memory',{sourceThread:thread})]
 const launch=(url:string,title:string)=>{open(x=>({...x,[url]:title}));select(url)}
 useEffect(()=>{
  set([]);fail('');wait(tab===1||tab===3)
  let i=0
  async function load(){
   const n=++i
   try{
    const items:Row[]=[]
    if(tab===1){
     const f=await assetRequest<Fields>(desk(p)+'/fields')
     for(const r of f.reads||[])if(r.thread===thread){
      const row=f.rows.find(x=>x.id===r.id)
      if(row)items.push({group:'项目字段 · 已读版本',title:(row.revision===r.revision?row.title+' · '+row.period:'查看历史字段（现名 '+row.title+'）')+' · v'+r.revision,url:link(p,'database',{field:r.id,revision:String(r.revision)})})
     }
    }
    if(tab===3){
     const d=await assetRequest<Desk>(desk(p)+'?view=models')
     for(const m of d.models||[]){
      const chosen=refs.some(r=>r.kind==='model'&&r.id===m.id&&r.revision===m.revision)
      if(all||chosen)items.push({group:chosen?'会话指定 · 采用情况见原答':'项目模型',title:m.title+' · '+m.period+' · v'+m.revision,url:link(p,'scenarios',{model:m.id,revision:String(m.revision)})})
     }
    }
    if(tab===2)for(const r of refs)if(r.kind==='item')items.push({group:'会话指定片段',title:'查看指定原文 · v'+r.revision,url:workUrl(p,r.id)+'&revision='+r.revision})
    if(n===i){set(items);fail('')}
   }catch(e){if(n===i){set([]);fail((e as Error).message)}}finally{if(n===i)wait(false)}
  }
  void load();window.addEventListener('focus',load)
  return ()=>{i++;window.removeEventListener('focus',load)}
 },[p,thread,tab,all,JSON.stringify(refs)])
 const rows=new Map<string,Row>()
 if(tab<2){
  const add=(s:Selection)=>{
   const a=s.item
   if((tab===1)!==(['financial','calculation'].includes(a.kind)||['data','calculated'].includes(a.stage)))return
   if(a.stage==='candidate'&&!all)return
   rows.set(a.id,{group:s.binding?'正文引用':stageName[a.stage]||'查阅记录',title:itemLabel(a)+(a.period_end?' · '+a.period_end:''),source:s})
  }
  for(const item of trail.data?.items||[])if(['read','data','calculated','cited','candidate'].includes(item.stage))add({item})
  for(const binding of trail.data?.citations||[])for(const item of binding.sources)add({item,binding})
 }
 for(const x of catalog)rows.set(x.url!,x)
 for(const a of trail.data?.actions||[])for(const x of a.project_reads||[]){
  if(x.project!==p||!x.url.startsWith('/workspace/projects?'))continue
  if(({field:1,model:3,item:2,question:4} as Record<string,number>)[x.kind]===tab)
   rows.set(x.url,{group:'按版本读取',title:x.title+' · v'+x.revision,url:x.url})
 }
 const matches=Array.from(rows.values()).filter(x=>(x.title+x.group+detail(x)).toLowerCase().includes(q.trim().toLowerCase()))
 const groups=Array.from(new Set(matches.map(x=>x.group)))
 const refresh=useRef(trail.refresh);refresh.current=trail.refresh
 useEffect(()=>{const check=()=>refresh.current();window.addEventListener('focus',check);return ()=>window.removeEventListener('focus',check)},[])
 return <aside className={'ss-shelf'+(full?' ss-full':'')} aria-label={uiText("项目工作区")}>
 <header><strong>{uiText("项目工作区")}</strong><button aria-label={full?uiText("恢复分屏"):uiText("全屏工作区")} onClick={()=>expand(!full)}>{full?<Minimize/>:<Maximize/>}</button><a title={uiText("独立窗口")} aria-label={uiText("独立窗口")} target="_blank" rel="noopener" onClick={openVisiblePage} href={selected||urls[tab]}><ExternalLink/></a><button aria-label={uiText("收起工作区")} onClick={close}><X/></button></header>
 <nav aria-label={uiText("会话资产")}>{tabs.map((t,i)=>{const Icon=icons[i];return <button key={t} aria-pressed={!selected&&i===tab} onClick={()=>{choose(i);sessionStorage.setItem(key,t);select('');scope(false);find('');set([])}}><Icon/>{t}</button>})}</nav>
 {Object.keys(pages).length>0&&<nav className="ss-pages" aria-label={uiText("已打开材料")}>{Object.entries(pages).map(([url,title])=><span key={url}><button title={title} aria-pressed={selected===url} onClick={()=>select(url)}>{title}</button><button aria-label={uiText("关闭")+title} onClick={()=>{if(!confirm(uiText("关闭此页签？请先保存其中的编辑。")))return;open(x=>Object.fromEntries(Object.entries(x).filter(([u])=>u!==url)));if(selected===url)select('')}}>×</button></span>)}</nav>}
 <div className="ss-body" hidden={!!selected}>
 <div className="ss-scope">{tab===3&&<a href={link(p,'studio',{section:'models'})} target="_blank" rel="noreferrer">{uiText("模型库 ↗")}</a>}<button aria-pressed={!all} onClick={()=>scope(false)}>{uiText("本会话")}</button>{tab===3?<button aria-pressed={all} onClick={()=>scope(true)}>{uiText("全部模型")}</button>:<button onClick={()=>launch(urls[tab],['知识库','数据库','工作底稿','','项目记忆'][tab])}>{['浏览整个知识库','浏览整个数据库','浏览项目底稿','','浏览项目记忆'][tab]} →</button>}</div>
 {tab<4&&<input type="search" aria-label={uiText("筛选会话资产")} placeholder={uiText("查找")+tabs[tab]} value={q} onChange={e=>find(e.target.value)}/>}
 {tab<2&&<details key={tab} className="ss-group"><summary>{tab===0?uiText("本会话归档"):uiText("本会话取数与计算")}</summary><ArchiveList p={p} docs={tab===0} thread={thread} term={q} launch={launch} rev={String(trail.data?.actions.length)}/><a href={link(p,tab===0?'library':'database',{archive:'1'})} target="_blank" rel="noopener">{uiText("查看全项目归档 ↗")}</a></details>}
 {error&&<p role="alert">{error}</p>}
 {tab===2&&<div><WorkingNotes answer={answer} key={thread} project={p} shelf endpoint={'/api/v1/conversations/'+thread+'/working-notes'} sponsored={sponsored}/><button onClick={()=>launch('/workspace/projects?'+new URLSearchParams({project:p,view:'overview',review:thread,...(answer?{answer}:{})}),'会话审阅')}>{uiText("对照原答与底稿 →")}</button><button onClick={()=>launch(link(p,'files'),'项目资料与成果')}>{uiText("项目资料与成果 →")}</button></div>}
 {tab===4&&<><Panel p={p} thread={thread} title={uiText("本会话用过什么 · 核对变化")}/><Panel p={p} thread={thread} startMemory title={uiText("相关项目记忆与主管意见")}/><ConversationMemory thread={thread} memory={memory}/><button onClick={()=>launch(link(p,'highlights'),'我的高亮')}>{uiText("查看标记过的原句")}</button></>}
 {groups.map(g=><details key={tab+g} className="ss-group"><summary>{g} · {matches.filter(x=>x.group===g).length}</summary>{grouped(matches.filter(x=>x.group===g),x=>x.source?show(x.source):launch(x.url!,x.title))}</details>)}
 {trail.loading&&<p role="status">{uiText("核对查阅记录中…")}</p>}
 {trail.error&&<p role="alert">{trail.error}</p>}
 {trail.more&&<button disabled={trail.loading} onClick={trail.more}>{uiText("载入更早的查阅记录")}</button>}
 {pending&&<p role="status">{uiText("正在核对")}{tabs[tab]}{uiText("目录…")}</p>}
 {!pending&&!error&&!trail.error&&!groups.length&&!trail.loading&&[0,1,3].includes(tab)&&<p>{q?uiText("没有匹配项"):uiText("当前已载入记录中没有可核对的")+tabs[tab]+uiText("条目。")}</p>}
 {tab===0&&<button onClick={()=>launch(link(p,'files'),'项目文件')}>{uiText("查看项目文件")}</button>}
 </div>
 {Object.entries(pages).map(([url,title])=><iframe key={url} hidden={selected!==url} title={title} src={url+(url.includes('?')?'&':'?')+'pane=1'}/>)}
 {view&&trail.data&&!trail.error&&<EvidenceBrowser trail={trail} initial={view} close={()=>show(undefined)}/>}
 </aside>
}
export function AnswerSources({trail,id,checked}:{trail:Trail;id:string;checked:boolean}){
 const [choice,set]=useState<Selection>()
 const rows=(trail.data?.citations||[]).filter(b=>b.message_id===id).flatMap(binding=>binding.sources.map(item=>({item,binding})))
 if(!rows.length&&checked)return <div className="ss-change">{trail.error||(!trail.data?uiText("正在核对引用…"):uiText("已载入记录中暂无绑定到这条回答的引用。"))}{trail.more&&<button disabled={trail.loading} onClick={trail.more}>{uiText("继续加载")}</button>}</div>
 return rows.length?<details className="ss-group"><summary>{uiText("引用文献与数据 ·") + " "}{rows.length}</summary>{rows.map((s,i)=><button key={i} onClick={()=>set(s)}>{itemLabel(s.item)}</button>)}{trail.more&&<button disabled={trail.loading} onClick={trail.more}>{uiText("继续加载会话引用")}</button>}{choice&&!trail.error&&<EvidenceBrowser trail={trail} initial={choice} close={()=>set(undefined)}/>}</details>:null
}
