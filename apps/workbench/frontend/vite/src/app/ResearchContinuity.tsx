import { uiText } from '../i18n/locale';
import {SectionLinks} from './SectionLinks'
import {useEffect,useState} from 'react'
import {BookOpen,GitBranch,History,ArrowUpRight} from 'lucide-react'
import {assetRequest} from '../api/assetWorkspace'
import {desk,link} from '../api/desk'
import ResearchMarkdown from './ResearchMarkdown'
import './research-continuity.css'

type Outline={sections:{title:string;group:string;start:number;end:number;refs:string[]}[]}
export function AnswerOutline({message,p,thread}:{p?:string;thread:string;message:{content:string;research_outline?:Outline}}){
 const sections=message.research_outline?.sections
 if(!sections?.length||sections.length===1&&!sections[0].refs.length)return null
 return <details className="rc-outline"><summary>{uiText("按段复盘 ·") + " "}{sections.length}{" " + uiText("段")}</summary>
 <small>{uiText("按原答标题分组。编号表示该段提及的材料，核对依据请查看原引用。")}</small>
 {sections.map(s=><details key={s.start}><summary>{s.group!=='原文'&&<span>{s.group}</span>}{s.title}{!!s.refs.length&&<small> · {s.refs.length}{" " + uiText("项引用")}</small>}</summary>
 <Section text={message.content} start={s.start} end={s.end} refs={s.refs} p={p} thread={thread}/>
 {!!s.refs.length&&<details><summary>{uiText("查看原文引用标识")}</summary>{s.refs.map(r=><code key={r}>{r}</code>)}</details>}</details>)}
 </details>
}
function Section({text,start,end,refs,p,thread}:{text:string;start:number;end:number;refs:string[];p?:string;thread:string}){
 return <><SectionBody text={text} start={start} end={end}/><SectionLinks refs={refs} p={p} thread={thread}/>
 <Quote text={text} start={start} end={end}/></>
}
function SectionBody({text,start,end}:{text:string;start:number;end:number}){
 const [visible,set]=useState(false)
 return <details onToggle={e=>{if(e.target===e.currentTarget)set(e.currentTarget.open)}}><summary>{uiText("阅读这段及原文链接")}</summary>{visible&&<ResearchMarkdown>{Array.from(text).slice(start,end).join('')}</ResearchMarkdown>}</details>
}
function Quote({text,start,end}:{text:string;start:number;end:number}){
 const [visible,set]=useState(false)
 return <details onToggle={e=>set(e.currentTarget.open)}><summary>{uiText("逐字核对")}</summary>{visible&&<p>{Array.from(text).slice(start,end).join('')}</p>}</details>
}

type Row={research?:boolean;id?:string;ref?:{id:string;revision:number};title:string;thread:string;url?:string;latest_url?:string;status:string;mode:string;revision?:number;current?:number;flags?:string[];note?:string;excerpt?:string;shortened?:boolean;source_warning?:string;reviews?:{category?:string;comment:string;reason:string}[];matched?:string[];review_count?:number;kind?:string;run_id?:string;at?:string}
type Page={rows:Row[];next_offset:number|null}
const states:Record<string,string>={changed:uiText("已有修订"),current:uiText("所读版本仍为当前版"),review:uiText("待复核"),pinned:uiText("固定归档"),unavailable:uiText("请重新核对")}
const modes:Record<string,string>={read:uiText("工具读取"),selected:uiText("随问题指定"),memory:uiText("记忆检索"),review:uiText("主管复核")}
const flags:Record<string,string>={important:'重要',tracking:'跟踪',adopted:'已标记采用'}
const kinds:Record<string,string>={paper:uiText("底稿"),item:uiText("片段"),question:uiText("判断"),model:uiText("模型"),field:uiText("字段或公式"),archive:uiText("归档"),correction:uiText("主管意见")}
export function ContinuityList({p,usesOnly=false,thread='',startMemory=false,kind='',ident='',revision}:{p:string;usesOnly?:boolean;thread?:string;startMemory?:boolean;kind?:string;ident?:string;revision?:number}){
 const [memory,switchView]=useState(startMemory),[q,search]=useState(''),[offsets,move]=useState([0]),[tick,refresh]=useState(0)
 const [selection,select]=useState('')
 const [data,set]=useState<{key:string;page?:Page;error?:boolean}>()
 const query=new URLSearchParams({view:memory?'memory':'uses',offset:String(offsets.at(-1)),...(thread&&!memory?{thread}:{}),...(memory?{q}:{}),...(ident?{kind,ident}:{}),...(revision?{revision:String(revision)}:{})})
 const url=desk(p)+'/continuity?'+query,key=url+'#'+tick
 useEffect(()=>{
  let live=true,serial=0
  const read=()=>{const n=++serial;assetRequest<Page>(url).then(page=>{if(live&&n===serial)set({key,page})}).catch(()=>{if(live&&n===serial)set({key,error:true})})}
  const timer=setTimeout(read,q?200:0)
  const visible=()=>{if(document.visibilityState==='visible')read()}
  window.addEventListener('finsight-identity-restored',visible);window.addEventListener('finsight-project-change',visible)
  return ()=>{live=false;clearTimeout(timer);window.removeEventListener('finsight-identity-restored',visible);window.removeEventListener('finsight-project-change',visible)}
 },[key,url,q])
 const result=data?.key===key?data:undefined,page=result?.page
 const memoryDesk=startMemory&&!ident&&memory
 const rowId=(r:Row)=>[r.ref?.id||r.id||r.title,r.thread,r.ref?.revision||r.revision].join('/')
 const selected=page?.rows.find(r=>rowId(r)===selection)||page?.rows[0]
 return <div className="rc-list">
 <div className="rc-tools">{!ident&&!usesOnly&&<>{[true,false].map(v=><button key={String(v)} aria-pressed={memory===v} onClick={()=>{switchView(v);move([0])}}>{v?<BookOpen size={15}/>:<History size={15}/>}{v?uiText("项目记忆"):thread?uiText("本会话使用记录"):uiText("使用与变化")}</button>)}</>}<button onClick={()=>refresh(tick+1)}>{uiText("重新核对")}</button>{usesOnly&&memory&&page&&<b>{uiText("本页可回忆") + " "}{page.rows.length}{" " + uiText("条")}</b>}{usesOnly&&!memory&&<small>{thread?uiText("本会话"):uiText("全项目")}{" " + uiText("· 记录检索、指定和工具读取，是否采用以审阅为准。")}</small>}</div>
 {memory?<><input type="search" aria-label={uiText("查找项目记忆")} maxLength={160} placeholder={uiText("按主题、标签或备注查找")} value={q} onChange={e=>{search(e.target.value);move([0])}}/>
 <small>{uiText("允许回忆且标为重要、跟踪或采用的片段。普通项目对话按问题匹配。")}{usesOnly?uiText("在「全部摘录与设置」调整范围。"):<a target="_blank" rel="noopener" href={link(p,'work')}>{uiText("调整标记或停止回忆 ↗")}</a>}</small></>:<small>{uiText("列出已记录的读取和上游依据。是否采纳请核对原答。早期会话可能缺少记录。")}</small>}
 {!page&&<p role="status">{result?.error?uiText("暂时无法核对，请检查访问权限后重试。"):uiText("正在核对来源与版本…")}</p>}
 {page&&!page.rows.length&&<p>{uiText("当前范围没有可显示的记录。")}</p>}
 <div className={memoryDesk&&selected?'memory-columns':''}>{memoryDesk&&selected&&<aside aria-label={uiText("记忆目录")}>{page?.rows.map(r=><button key={rowId(r)} aria-pressed={r===selected} onClick={()=>select(rowId(r))}><small>{r.flags?.map(f=>flags[f]).join(' · ')||uiText("研究记录")}</small><b>{r.title}</b></button>)}</aside>}
 {(memoryDesk?(selected?[selected]:[]):page?.rows)?.map((r,i)=><article key={key+i}>
 <small>{memory?r.flags?.map(f=>flags[f]).join(' · '):[modes[r.mode],kinds[r.kind||''],r.at?.slice(0,10)].filter(Boolean).join(' · ')}</small>
 <div>{r.url?<a href={r.url} target="_blank" rel="noopener">{r.title} <ArrowUpRight size={14}/></a>:r.title}</div>
 {memory?<>{r.source_warning&&<p className="rc-warn">{r.source_warning}</p>}{!!r.matched?.length&&<small>{uiText("匹配到") + " "}{r.matched.join('、')}</small>}<p>{r.note||(!usesOnly?r.excerpt:'')}{!usesOnly&&r.shortened?'…':''}</p>{usesOnly&&r.excerpt&&<><ResearchMarkdown>{r.shortened?r.excerpt.replace(/\[[^\]\n]*\]\([^\)\n]*$/,'…'):r.excerpt}</ResearchMarkdown>{r.shortened&&r.url&&<a href={r.url}>{uiText("查看完整摘录与标记 →")}</a>}</>}{!usesOnly&&r.note&&<details><summary>{uiText("查看原句")}</summary>{r.excerpt}</details>}
 {r.reviews?.map((v,j)=><blockquote key={j}><b>{v.category==="objection"?uiText("主管异议 · 待核对"):uiText("主管意见")}</b> {v.comment}<br/>{v.reason}</blockquote>)}{(r.review_count||0)>3&&<small>{uiText("仅列前三项，完整意见见项目概览。")}</small>}</>:<div className={['changed','review','unavailable'].includes(r.status)?'rc-warn':''}>{states[r.status]} {r.revision?' · v'+r.revision:''} {r.latest_url&&<a href={r.latest_url} target="_blank" rel="noopener">{uiText("查看 v")}{r.current} ↗</a>}</div>}
 <a target="_blank" rel="noopener" href={(r.research?'/workspace/session?view=report&thread=':'/workspace/assistant?thread=')+encodeURIComponent(r.thread)}>{uiText("查看会话 ↗")}</a>
 {!ident&&r.ref&&<Impact p={p} kind="item" ident={r.ref.id} revision={r.ref.revision}/>}
 {!ident&&r.id&&r.revision&&['field','question','item'].includes(r.kind||'')&&<Impact p={p} kind={r.kind!} ident={r.id} revision={r.revision}/>}
 {!ident&&(r.ref||r.id)&&<Panel p={p} kind={r.ref?'item':r.kind} ident={r.ref?.id||r.id} title={uiText("哪些会话用过它")}/>}
 </article>)}</div>
 <div className="rc-tools">{offsets.length>1&&<button onClick={()=>move(offsets.slice(0,-1))}>{uiText("上一页")}</button>}{page?.next_offset!=null&&<button onClick={()=>move([...offsets,page.next_offset!])}>{uiText("下一页")}</button>}</div>
 </div>
}
export function Panel({title='项目记忆与使用记录',...props}:Parameters<typeof ContinuityList>[0]&{title?:string}){
 const [open,set]=useState(false)
 return <details className="rc-panel" onToggle={e=>{if(e.target===e.currentTarget)set(e.currentTarget.open)}}><summary><GitBranch size={16}/> {title}</summary>{open&&<ContinuityList key={props.p+props.thread} {...props}/>}</details>
}

type ImpactRow={value?:string;unit?:string;latest_value?:string;excerpt?:string;paper?:{thread:string;research:boolean;note:string;version:number;line:number};kind:string;id:string;title:string;url?:string;revision:number;current?:number;pending?:boolean;parents:string[];depth:number;relation?:string}
type ImpactPage={rows:ImpactRow[];partial:boolean}
export function Impact({p,kind,ident,revision}:{p:string;kind:string;ident:string;revision:number}){
 const url=desk(p)+'/impact?'+new URLSearchParams({kind,ident,revision:String(revision)})
 const [open,set]=useState(false),[tick,bump]=useState(0)
 const [state,put]=useState<{url:string;page?:ImpactPage;failed?:boolean}>()
 useEffect(()=>{
  if(!open)return
  let seq=0
  const load=()=>{
   const n=++seq
   if(document.hidden){put(undefined);return}
   assetRequest<ImpactPage>(url).then(page=>{if(n===seq)put({url,page})}).catch(()=>{if(n===seq)put({url,failed:true})})
  }
  load();document.addEventListener('visibilitychange',load);window.addEventListener('focus',load)
  return ()=>{seq++;document.removeEventListener('visibilitychange',load);window.removeEventListener('focus',load)}
 },[open,url,tick])
 const value=state?.url===url?state:undefined
 return <details className="rc-panel" open={open} onToggle={e=>{if(e.target===e.currentTarget){set(e.currentTarget.open);if(!e.currentTarget.open)put(undefined)}}}>
 <summary><GitBranch size={16}/>{uiText("查看这一版的影响范围")}</summary>
 {open&&<div className="rc-list"><div className="rc-tools"><small>{uiText("仅列可核对的固定引用。读取记录不能证明结论已采用。")}</small><button onClick={()=>bump(tick+1)}>{uiText("重新核对")}</button></div>
 {value?.failed?<p role="status">{uiText("暂时无法核对，请检查权限或重试。")}</p>:!value?.page?<p>{uiText("正在核对版本和引用…")}</p>:<>
 {value.page.rows.length===1&&<p>{uiText("没有找到其他可见的绑定项。可展开下方记录核对哪些会话读过这一版。")}</p>}
 {value.page.rows.map(r=><article key={[r.kind,r.id,r.revision,r.relation].join('/')}>
 <small>{!r.depth?uiText("所查版本"):r.kind==='note'?uiText("跟踪判断"):r.depth===1?uiText("直接关联"):(uiText("经过") + " ")+r.depth+(" " + uiText("层引用"))} · {kinds[r.kind]||uiText("记录")} v{r.revision}</small>
 <div>{r.url?<a target="_blank" rel="noopener" href={r.url}>{r.title} ↗</a>:r.title}</div>
 {!!r.parents.length&&<small>{uiText("关联到") + " "}{r.parents.join('、')}</small>}
 {r.current!=null&&r.current!==r.revision&&<p className="rc-warn">{uiText("当前已到 v")}{r.current}{uiText("，历史记录仍指向 v")}{r.revision}。</p>}
 {r.value!=null&&<p>{uiText("原值") + " "}{r.value} {r.unit}{r.current!==r.revision&&(" " + uiText("· 现值") + " ")+r.latest_value}</p>}
 {r.paper&&<><blockquote>{r.excerpt}</blockquote><OriginalPaper pin={r.paper}/><a href={(r.paper.research?'/workspace/session?thread=':'/workspace/assistant?thread=')+r.paper.thread} target="_blank" rel="noopener">{uiText("打开来源会话 ↗")}</a></>}
 {r.pending&&<p className="rc-warn">{uiText("依据已变化或仍待复核，请核对后再沿用。")}</p>}
 {r.kind!=='note'&&r.kind!=='paper'&&<Panel p={p} kind={r.kind} ident={r.id} revision={r.revision} title={uiText("读取这一版的会话")}/>}
 </article>)}
 {value.page.partial&&<p>{uiText("下游较多，当前仅展示部分。可从下游字段继续查看。")}</p>}</>}
 </div>}</details>
}

function OriginalPaper({pin}:{pin:NonNullable<ImpactRow['paper']>}){
 const [body,set]=useState<string[]>(),[open,show]=useState(false)
 useEffect(()=>{if(!open)return
 let seq=0
 const read=()=>{const i=++seq;set(undefined);if(document.hidden)return
 assetRequest<{markdown:string}>((pin.research?'research-sessions':'conversations')+'/'+pin.thread+'/working-notes?download=true&note_id='+pin.note+'&version='+pin.version).then(x=>{if(seq===i)set(x.markdown.split('\n'))}).catch(()=>{if(seq===i)set([])})}
 read();document.addEventListener('visibilitychange',read)
 return()=>{seq++;document.removeEventListener('visibilitychange',read)}
 },[open,pin])
 return <details onToggle={e=>show(e.currentTarget.open)}><summary>{uiText("定位到这版原稿第") + " "}{pin.line}{" " + uiText("行")}</summary>
 {open&&(!body?uiText("正在核对原稿…"):!body.length?uiText("原稿暂不可读"):<pre style={{whiteSpace:'pre-wrap',maxHeight:380,overflow:'auto'}} ref={el=>{if(el){const m=el.querySelector('mark');if(m)el.scrollTop=m.getBoundingClientRect().top-el.getBoundingClientRect().top-90}}}>{body.slice(0,pin.line-1).join('\n')}{'\n'}<mark>{body[pin.line-1]}</mark>{'\n'}{body.slice(pin.line).join('\n')}</pre>)}</details>
}
