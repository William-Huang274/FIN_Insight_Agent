import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {useSearchParams} from 'react-router'
import {ArrowUpRight,RefreshCw} from 'lucide-react'
import {assetRequest} from '../api/assetWorkspace'
import {desk} from '../api/desk'
import {readPage,useProjectDirectory} from './projectReads'
import {WorkingNotes,PassageBasis,RevisionText,type Passage,relation,type ReviewLink,type PriorChange,priorLabel} from './WorkingNotes'
import Markdown from './ResearchMarkdown'
import './research-review.css'

type Answer={message:string;title:string;text:string;digest:string;passages:{title:string;group:string;start:number;end:number}[]}
type RecordRow={new:boolean;kind:string;title:string;grade:string;url:string;period?:string;value?:string;unit?:string;allowed:boolean}
type Prior={kind:string;mode:string;id:string;revision:number;title:string;url:string}
type Revision={prior?:PriorChange[];links?:ReviewLink[];pid:string;title:string;base:number;current:number;result:number|null;pending:boolean;total:number;edits:Passage[]}
type Review={written?:{id:string;version:number;title:string}[];view?:string;watch?:{note:string;version:number;title:string}|null;delivery?:{status:string;reason:string;pid:string;decisions?:string;result?:number;base:number}|null;revisions?:Revision[];objections?:{original_title:string;original_url:string;comment:string;reason:string;revision:number}[];history?:Prior[];checkpoint:string;pending:boolean;writable:boolean;selected:Answer|null;previous:Answer|null;answers:Answer[];
 archive:{rows:RecordRow[];partial:boolean};changes:{title:string;status:string;url?:string;latest_url?:string;values?:{period:string;value:string;unit:string}[];revision?:number;current?:number}[];more:boolean;
 papers:{id:string;title:string;version:number}[];proposals:{title:string;base:number;pid:string}[]}

export function ResearchReview({p}:{p:string}){
 const [params,setParams]=useSearchParams()
 const {data}=useProjectDirectory(p)
 const [query,search]=useState('')
 const [offset,page]=useState(0)
 const [result,set]=useState<typeof data>()
 const [error,fail]=useState(false)
 useEffect(()=>{
  set(undefined);fail(false)
  if(!query&&!offset)return
  let live=true
  const t=setTimeout(()=>readPage(p,{view:'records',query,offset:String(offset),limit:'30'}).then(x=>{if(live)set(x)}).catch(()=>{if(live)fail(true)}),200)
  return()=>{live=false;clearTimeout(t)}
 },[p,query,offset])
 const list=query||offset?result:data
 const rows=list?.records?.filter(x=>x.kind==='conversation'&&!x.is_draft)||[]
 const tid=params.get('review')||data?.records?.find(x=>x.kind==='conversation'&&!x.is_draft)?.thread_id||''
 const message=params.get('answer')||''
 function select(t:string,m=''){
  const v=new URLSearchParams(params);v.set('review',t);if(m)v.set('answer',m);else v.delete('answer');setParams(v,{preventScrollReset:true})
 }
 return <section className="rr" aria-label={uiText("研究变化")}>
 <div className="rr-line"><h2>{uiText("研究变化")}</h2>
 <input type="search" aria-label={uiText("查找复盘会话")} placeholder={uiText("查找会话")} value={query} onChange={e=>{search(e.target.value);page(0)}}/>
 <select aria-label={uiText("复盘会话")} value={tid} onChange={e=>select(e.target.value)}>
 {!rows.some(x=>x.thread_id===tid)&&<option value={tid} disabled>{tid?uiText("已选会话"):uiText("选择会话")}</option>}
 {rows.map(x=><option key={x.thread_id} value={x.thread_id}>{x.title||x.question}</option>)}</select>
 {!!offset&&<button onClick={()=>page(Math.max(0,offset-30))}>{uiText("上一页")}</button>}
 {list?.next_offset!=null&&<button onClick={()=>page(list.next_offset!)}>{uiText("下一页")}</button>}</div>
 {error?<p role="alert">{uiText("会话目录暂不可读。")}</p>:list&&!rows.length&&<small>{uiText("本页没有匹配的研究对话。")}</small>}
 {tid&&<Report key={p+tid+message} p={p} tid={tid} message={message} choose={m=>select(tid,m)}/>}
 </section>
}

function Report({p,tid,message,choose}:{p:string;tid:string;message:string;choose:(m:string)=>void}){
 const path=desk(p)+'/review/'+encodeURIComponent(tid)
 const [x,set]=useState<Review>()
 const [tab,open]=useState(()=>[1,2].find(i=>String(i)===new URLSearchParams(location.search).get("panel"))||0),[loading,load]=useState(false)
 const [destination,selectPaper]=useState('')
 const [wide,focus]=useState(false)
 const [parallel,split]=useState(false)
 const [evidence,show]=useState<Review|null>()
 const [tick,refresh]=useState(0),[error,fail]=useState(''),[notice,tell]=useState('')
 const [target,pick]=useState(''),[busy,wait]=useState(false)
 useEffect(()=>{
  let serial=0
  function read(){
   if(document.hidden){serial++;return}
   const n=++serial
   assetRequest<Review>(path+'?message='+encodeURIComponent(message)+'&view=summary').then(v=>{if(!Array.isArray(v?.papers)||!Array.isArray(v?.proposals)||!Array.isArray(v?.answers))throw Error();if(n===serial){set(v);show(v?.archive&&Array.isArray(v.archive.rows)&&Array.isArray(v.changes)?v:null);fail('')}}).catch(()=>{if(n===serial){set(undefined);fail(uiText("暂时无法核对这次研究。请检查会话归属和访问权限。"))}})
  }
  read();document.addEventListener('visibilitychange',read)
  return()=>{serial++;document.removeEventListener('visibilitychange',read)}
 },[path,message,tick])
 const a=x?.selected, paper=x?.papers.find(v=>v.id+':'+v.version===target)
 useEffect(()=>{
  if(tab!==2||x?.view!=='summary'||document.hidden)return
  let live=true
  load(true)
  assetRequest<Review>(path+'?message='+encodeURIComponent(message)).then(v=>{
    if(!live)return
    if(v.checkpoint!==x.checkpoint||v.selected?.digest!==a?.digest||!v.archive||!v.changes)throw Error()
    show(v)
  }).catch(()=>{if(live){show(null);set(undefined);fail(uiText("依据或访问权限发生变化，请重新核对。"))}}).finally(()=>{if(live)load(false)})
  const hide=()=>{if(document.hidden){live=false;show(undefined)}}
  document.addEventListener('visibilitychange',hide)
  return()=>{live=false;document.removeEventListener('visibilitychange',hide)}
 },[tab,x,path,message,a?.digest])
 async function watch(stop:boolean){
  const t=x?.papers.find(v=>v.id+':'+v.version===destination)
  if(!stop&&!t)return
  wait(true)
  try{
   await assetRequest(path+'/watch','POST',{note:stop?'':t!.id,base:stop?0:t!.version})
   tell(stop?'已关闭交付检查。':'已设置。后续研究可提交修改，等你决定。')
   selectPaper('')
  }catch(e){tell((e as Error).message)}
  finally{wait(false);refresh(i=>i+1)}
 }
 const modern=x?.view==='summary'
 const delivery=x?.delivery
 const status:Record<string,string>={submitted:uiText("已提交"),missing:uiText("主研究未登记底稿决定"),checking:uiText("尚无最终回执"),keep:uiText("建议保留原稿"),uncertain:uiText("需人工核实"),conflict:uiText("需重新对照"),limited:uiText("未执行完整检查"),failed:uiText("核对未完成")}
 async function save(){
  if(!x||!a||busy||(target&&!paper))return
  wait(true);tell('')
  try{
   const v=await assetRequest<{unchanged?:boolean;proposed?:boolean}>(path+'/paper','POST',{checkpoint:x.checkpoint,message:a.message,digest:a.digest,target:paper?.id||'',base:paper?.version||0})
   tell(v.proposed?'已送审。打开工作底稿逐段决定，原稿仍保留。':v.unchanged?'已有关联底稿，保留了现有编辑。':'已保存可编辑副本。打开工作底稿查看。')
   pick('')
  }catch(e){tell((e as Error).message)}
  finally{wait(false);refresh(i=>i+1)}
 }
 return <>
 <div className="rr-line"><a href={'/workspace/assistant?thread='+encodeURIComponent(tid)} target="_blank" rel="noopener">{uiText("原会话") + " "}<ArrowUpRight size={14}/></a>
 <button disabled={busy} onClick={()=>refresh(i=>i+1)}><RefreshCw size={14}/>{" " + uiText("重新核对")}</button></div>
 {!x?<p role="status">{error||uiText("正在核对原答、归档和底稿…")}</p>:<>
 <div className={wide?'rr-focus':'rr-body'} onKeyDown={e=>{if(e.key==='Escape'&&!document.querySelector('dialog[open]'))focus(false)}}>
 {modern&&<nav className="rr-tabs" aria-label={uiText("研究审阅")}>
 {['本次交付','底稿审阅 · '+x.proposals.length,'依据与历史'].map((label,i)=><button key={i} aria-pressed={tab===i} onClick={()=>open(i)}>{label}</button>)}
 <button aria-pressed={parallel} onClick={()=>split(!parallel)}>{parallel?uiText("收起对照"):uiText("并排对照")}</button>
 <a href={'/workspace/projects?'+new URLSearchParams({project:p,view:'overview',review:tid,answer:message,panel:String(tab)})} target="_blank" rel="noopener">{uiText("独立窗口 ↗")}</a>
 <button onClick={()=>focus(!wide)}>{wide?uiText("退出全屏"):uiText("全屏")}</button></nav>}
 <div className={modern&&parallel&&tab!==2?'rr-columns':''}>
 <section hidden={modern&&tab!==0&&(!parallel||tab===2)}>
 {modern&&<article className="rr-receipt"><strong>{delivery?(status[delivery.status]||uiText("待核实")):x.written?.length?uiText("本轮已写入研究底稿"):uiText("这份回答没有单独的交付回执")}</strong>
 {delivery&&<><small>{" " + uiText("· 原稿 v")}{delivery.base}{delivery.pid?(delivery.decisions?(delivery.result?(" " + uiText("· 已合入 v"))+delivery.result:(" " + uiText("· 已保留原稿"))):(" " + uiText("· 等待审阅"))):''}</small><p>{delivery.reason}</p>
 {delivery.pid&&<WorkingNotes project={p} reviewId={delivery.pid} endpoint={'/api/v1/conversations/'+tid+'/working-notes'} onReviewed={()=>refresh(i=>i+1)}/>}</>}
 {x.written?.map(w=><div className="rr-line" key={w.id+':'+w.version}><span>{uiText("已写入「")}{w.title}」v{w.version}</span>
 <WorkingNotes project={p} saved={w} endpoint={'/api/v1/conversations/'+tid+'/working-notes'}/></div>)}
 <button onClick={()=>open(1)}>{x.watch?uiText("正在跟踪「")+x.watch.title+uiText("」 · 管理"):uiText("设置自动送审")}</button></article>}
 <div className="rr-line"><strong role="status">{x.proposals.length?(uiText("本会话有") + " ")+x.proposals.length+(" " + uiText("项已提交的待审修改")):uiText("本会话当前没有待审修改")}</strong>
 {a&&<button onClick={()=>{if(modern){open(1);requestAnimationFrame(()=>document.getElementById('rr-paper')?.focus())}else document.getElementById('rr-paper')?.focus()}}>{uiText("用原答对照底稿")}</button>}</div>
 {!x.proposals.length&&<small>{uiText("回答中的文字建议不会自动改稿。可在下方选择已有底稿，生成整篇对照后逐段审阅。")}</small>}
 {x.pending&&<p>{uiText("最近一次提问尚无完整回答。已交付的旧答仍可查看。")}</p>}
 {a&&<><select aria-label={uiText("对照回答")} value={a.message} onChange={e=>choose(e.target.value)}>{x.answers.map((v,i)=><option key={v.message} value={v.message}>{uiText("第") + " "}{i+1}{" " + uiText("份完整回答 ·") + " "}{v.title.replace(/\*\*|`/g,'')}</option>)}</select>
 <a href={'/api/v1/conversations/'+encodeURIComponent(tid)+'/messages/'+encodeURIComponent(a.message)+'/export/md?checkpoint_id='+encodeURIComponent(x.checkpoint)} target="_blank" rel="noopener">{uiText("下载这版原答")}</a>
 <h3>{uiText("判断与假设")}</h3><small>{uiText("以下按原答标题摘取，保留模型的措辞。项目判断仍由你决定。")}</small>
 {x.previous&&<details open><summary>{uiText("两次原答开头")}</summary><div className="rr-pair">
 {[x.previous,a].map((v,i)=><div key={v.message}><small>{i?uiText("这一次"):uiText("上一次")}</small><Markdown>{opening(v.text)}</Markdown></div>)}</div>
 <small>{uiText("按原文并列节选。请结合期间、口径和下方完整回答判断是否改判。")}</small></details>}
 <Passages a={a}/>
 {x.previous&&<details><summary>{uiText("对照同会话上一份完整回答")}</summary><div className="rr-pair"><div><h4>{uiText("上一次")}</h4><Markdown>{x.previous.text}</Markdown></div><div><h4>{uiText("这一次")}</h4><Markdown>{a.text}</Markdown></div></div></details>}</>}
 {!a&&<p>{uiText("尚无可整理的完整回答。阶段稿保留在原会话。")}</p>}
 {modern&&a&&<details><summary>{uiText("阅读全文")}</summary><Markdown>{a.text}</Markdown></details>}
 </section><section hidden={modern&&tab!==1&&(!parallel||tab===2)}>
 {modern&&<article><h3>{uiText("自动送审")}</h3><p>{x.watch?uiText("跟踪「")+x.watch.title+uiText("」当前 v")+x.watch.version:uiText("本会话尚未指定底稿")}</p>
 <small>{uiText("主研究 Agent 在本轮读取跟踪稿与审阅记录，并登记修改建议、保留理由或待核实问题。接受的修改才进入新版。")}</small>
 <div className="rr-line"><select aria-label={uiText("自动送审底稿")} value={destination} onChange={e=>selectPaper(e.target.value)}><option value="">{uiText("选择会话底稿")}</option>{x.papers.map(t=><option key={t.id} value={t.id+':'+t.version}>{t.title} · v{t.version}</option>)}</select>
 <button disabled={busy||!x.writable||!x.papers.some(t=>t.id+':'+t.version===destination)} onClick={()=>watch(false)}>{uiText("确认跟踪")}</button>
 {x.watch&&<button disabled={busy} onClick={()=>watch(true)}>{uiText("关闭自动送审")}</button>}</div></article>}
 {!!x.revisions?.length&&<section className="rr-revisions"><h3>{uiText("会话底稿有哪些变化")}</h3>
 <small>{uiText("按整场会话汇总，优先显示待审建议，最多列出 12 份。下方切换原答不会改变审阅记录。")}</small>
 {x.revisions.map((r,i)=><article key={r.pid}>
 <div className="rr-line"><strong>{r.title}</strong><WorkingNotes project={p} reviewId={r.pid} endpoint={'/api/v1/conversations/'+tid+'/working-notes'} onReviewed={()=>refresh(i=>i+1)}/></div>
 <small>{uiText("原稿 v")}{r.base} · {r.pending?(r.base===r.current?uiText("待审，原稿未改"):uiText("原稿已更新，请重新对照后提议")):r.result?uiText("已合入 v")+r.result:uiText("已保留原稿")}{" " + uiText("· 当前 v")}{r.current}</small>
 <details open={!modern&&i===0&&r.pending}><summary>{uiText("对照") + " "}{r.total}{" " + uiText("处修改")}</summary>
 {r.prior?.map((v,k)=><p key={k}>{priorLabel(v)}</p>)}
 {r.links?.map((l,k)=><p key={k} className="rr-dependency">{relation(l)}</p>)}
 {r.edits.map((e,j)=><section key={j}><b>{uiText("原稿第") + " "}{e.line}{" " + uiText("行 ·") + " "}{e.accepted==null?uiText("待审"):e.accepted?uiText("已接受"):uiText("已否决")}</b>
 <div className="rr-pair"><div><small>{uiText("原文")}</small><RevisionText text={e.old||uiText("（新增）")}/></div><div><small>{uiText("建议改为")}</small><RevisionText text={e.new||uiText("（删除）")}/></div></div>
 {e.truncated&&<small>{uiText("这里只显示节选，逐段审阅可看全文。")}</small>}<PassageBasis edit={e} project={p} thread={tid}/></section>)}
 {r.edits.length<r.total&&<small>{uiText("其余修改请打开逐段审阅。")}</small>}</details></article>)}</section>}
 <h3 id="rr-paper" tabIndex={-1}>{uiText("底稿审阅")}</h3>
 <div className="rr-line"><span>{x.papers.length}{" " + uiText("份会话底稿 ·") + " "}{x.proposals.length}{" " + uiText("项待审")}</span>
 <WorkingNotes project={p} endpoint={'/api/v1/conversations/'+tid+'/working-notes'} onReviewed={()=>refresh(i=>i+1)}/></div>
 {x.proposals.filter(v=>!x.revisions?.some(r=>r.pid===v.pid)).map(v=><p key={v.pid}>{uiText("待审 ·") + " "}{v.title}{" " + uiText("· 原稿 v")}{v.base}</p>)}
 {a&&x.writable&&<><div className="rr-line"><select aria-label={uiText("底稿去向")} value={target} disabled={busy} onChange={e=>pick(e.target.value)}>
 <option value="">{uiText("另存这份回答")}</option>{x.papers.map(v=><option key={v.id} value={v.id+':'+v.version}>{uiText("对照「")}{v.title}」v{v.version}</option>)}</select>
 <button disabled={busy||!!target&&!paper} onClick={save}>{busy?uiText("正在保存…"):target?uiText("生成逐段修改建议"):uiText("保存为协作底稿")}</button></div>
 <small>{target&&!paper?uiText("底稿版本已改变，请重新选择。"):target?uiText("将整份回答与所选版本对照。原稿独有的段落可能列为删除建议，审阅前不改正文。"):uiText("保留来源和原答。重复保存不会覆盖编辑。")}</small></>}
 {notice&&<p role="status">{notice}</p>}
 </section><section hidden={modern&&tab!==2}>
 {a&&evidence?.history?.length?<PriorWork p={p} rows={evidence.history} a={a}/>:null}
 {!!evidence?.objections?.length&&<><h3>{uiText("关联原判断的现行主管意见")}</h3>
 {evidence.objections.map((v,i)=><article key={i}><a href={v.original_url} target="_blank" rel="noopener">{v.original_title}</a>{" " + uiText("· 意见 v")}{v.revision}<p>{v.comment}</p><p>{v.reason}</p></article>)}</>}
 <h3>{uiText("整个会话用过的依据")}</h3>
 {evidence?<> {!!evidence.changes.length&&<strong>{evidence.changes.length}{" " + uiText("条使用记录需复核")}</strong>}
 {evidence.changes.map((v,i)=><p key={i}>{v.url?<a href={v.url} target="_blank" rel="noopener">{v.title}{" " + uiText("· 当时 v")}{v.revision}</a>:v.title} {v.latest_url&&<a href={v.latest_url} target="_blank" rel="noopener">{uiText("查看当前 v")}{v.current}</a>} {v.status==='review'&&uiText("依据待复核")}{v.values&&<strong> · {v.values.map(y=>y.period+' '+y.value+' '+y.unit).join(' → ')}</strong>}</p>)}
 {!evidence.changes.length&&<small>{uiText("已核对的项目引用中，未发现版本变化或失效提示。")}</small>}
 {evidence.more&&<small>{uiText("仅核对最近 80 条使用记录。")}</small>}
 <Archive data={evidence.archive}/></>:<p role="status">{loading&&modern?uiText("正在核对引用和访问权限…"):evidence===null?uiText("依据暂不可读，请重新核对。"):uiText("正在核对归档、引用版本和复用权限…")}</p>}
 </section></div></div></>}
 </>
}

function PriorWork({p,rows,a}:{p:string;rows:Prior[];a:Answer}){
 const [pick,select]=useState('')
 const items=rows.filter((r,i)=>r.kind==='item'&&rows.findIndex(v=>v.id===r.id&&v.revision===r.revision)===i)
 const prev=items.find(r=>r.id+':'+r.revision===pick)
 return <details><summary>{uiText("对照会话用过的项目材料 ·") + " "}{rows.length}{" " + uiText("条记录")}</summary>
 <small>{uiText("范围覆盖整个会话。记忆提示、实际读取与最终引用分别记录。")}</small>
 {items.length>0&&<div className="rr-line"><select aria-label={uiText("选择历史原文对照")} value={pick} onChange={e=>select(e.target.value)}>
 <option value="">{uiText("选择一份旧材料并排对照")}</option>
 {items.map(r=><option key={r.id+':'+r.revision} value={r.id+':'+r.revision}>{r.title} · v{r.revision}</option>)}</select></div>}
 {prev&&<div className="rr-pair"><Historical key={pick} p={p} row={prev}/><div><h4>{uiText("所选回答")}</h4><Markdown>{a.text}</Markdown></div></div>}
 {rows.map((r,i)=><div key={i} className="rr-row">{r.mode==='memory'?uiText("记忆提示"):r.mode==='read'?uiText("实际读取"):uiText("使用记录")} · <a href={r.url} target="_blank" rel="noopener">{r.title} · v{r.revision}</a></div>)}
 </details>
}
function Historical({p,row}:{p:string;row:Prior}){
 const [limit,more]=useState(8000)
 const [text,set]=useState<string|null>(),[total,count]=useState(0)
 useEffect(()=>{
  let serial=0
  async function load(){
   const n=++serial
   if(document.hidden){set(undefined);count(0);return}
   let body='',offset=0
   try{
    // Project documents and conversation excerpts share the item reference type.
    // Resolve the exact excerpt, never substitute a newer whole document.
    if(new URL(row.url,location.origin).searchParams.has('document')){
     const v=await assetRequest<{items:{kind:string;id:string;revision:number;text:string}[]}>(desk(p)+'/resolve','POST',{desk_refs:[{kind:'item',id:row.id,revision:row.revision}]})
     const item=v.items[0]
     if(v.items.length!==1||item.kind!=='item'||item.id!==row.id||item.revision!==row.revision||!item.text)throw Error()
     if(n===serial){set(item.text);count(0)}
     return
    }
    do{
     const v=await assetRequest<{text:string;offset:number;end_offset:number;characters:number;item:{revision:number}}>('projects/'+p+'/work/items/'+encodeURIComponent(row.id)+'?revision='+row.revision+'&offset='+offset)
     if(n!==serial)return
     if(v.item.revision!==row.revision||v.offset!==offset||v.end_offset<=offset)throw Error()
     body+=v.text;offset=v.end_offset
     if(offset>=limit||offset>=v.characters){set(body);count(v.characters);return}
    }while(n===serial)
   }catch{if(n===serial){set(null);count(0)}}
  }
  load();document.addEventListener('visibilitychange',load)
  return()=>{serial++;document.removeEventListener('visibilitychange',load)}
 },[p,row.id,row.revision,row.url,limit])
 return <div><h4>{row.title} · v{row.revision}</h4>{text?<Markdown>{text}</Markdown>:text===null?uiText("此版暂不可读，请核对授权。"):uiText("正在核对原文…")}{total>limit&&<button onClick={()=>more(limit+8000)}>{uiText("继续读原文")}</button>}</div>
}
function opening(text:string){
 const paragraphs=text.trim().split(/\r?\n\s*\r?\n/)
 const selected=paragraphs.slice(0,3).join('\n\n')
 const chars=Array.from(selected)
 return chars.length>900?chars.slice(0,900).join('')+'…':selected
}

// Outline blocks sometimes stop at the heading before a bold lead or a table.
// Use source code-point offsets and stop at the next peer or parent heading.
function passage(chars:string[],start:number,end:number){
 const exact=chars.slice(start,end).join('')
 const heading=/^ {0,3}(#{1,6})[ \t]+[^\n]+$/.exec(exact.trim())
 if(!heading)return exact
 const tail=chars.slice(start).join('').split('\n')
 let fence=''
 for(let i=1;i<tail.length;i++){
  const marker=/^ {0,3}(`{3,}|~{3,})(.*)$/.exec(tail[i])
  if(marker){
   if(!fence)fence=marker[1]
   else if(marker[1].startsWith(fence)&&!marker[2].trim())fence=''
  }
  const next=/^ {0,3}(#{1,6})(?:[ \t]|$)/.exec(tail[i])
  if(!fence&&next&&next[1].length<=heading[1].length)return tail.slice(0,i).join('\n')
 }
 return tail.join('\n')
}

function Passages({a}:{a:Answer}){
 const chars=Array.from(a.text)
 return <>{['与此前研究的比较','假设与复核条件'].map((g,i)=>{
  const rows=a.passages.filter(r=>r.group===g)
  return rows.length?<details key={g} open={!i}><summary>{g} · {rows.length}</summary>{rows.map(r=><div key={r.start}><Markdown>{passage(chars,r.start,r.end)}</Markdown></div>)}</details>:<p key={g}>{uiText("原答没有单列「")}{g}」。</p>
 })}</>
}
function Archive({data}:{data:Review['archive']}){
 const [q,search]=useState('')
 const grades:Record<string,string>={calculated:'计算',scenario:'情景',project_input:'项目输入',external_value:'外部数值',quoted:'引述',disclosure:'披露',third_party:'第三方'}
 return <><p>{uiText("按首次存入项目的时间区分新增与复查。新归档可能包含历史数据和试算。")}</p>
 {data.partial&&<small>{uiText("仅显示最近 400 项可读材料。")}</small>}
 <input type="search" aria-label={uiText("筛选归档")} placeholder={uiText("筛选名称、期间或数值")} value={q} onChange={e=>search(e.target.value)}/>
 {[true,false].map(fresh=>{
 const rows=data.rows.filter(v=>v.new===fresh&&[v.title,v.value,v.period,grades[v.grade]].join(' ').toLowerCase().includes(q.toLowerCase()))
 return <details key={String(fresh)}><summary>{fresh?uiText("本会话新增归档"):uiText("再次查阅")} · {rows.length}</summary>
 {['原件','数据与计算'].map((name,i)=>{const group=rows.filter(v=>(v.kind==='document')===!i)
 return group.length?<details key={name}><summary>{name} · {group.length}</summary>{group.map(v=><div className="rr-row" key={v.url}><a target="_blank" rel="noopener" href={v.url}>{v.title}</a> {String(v.period||'')} {String(v.value??'')} {v.unit}<small>{grades[v.grade]||name} · {v.allowed?uiText("可复用"):uiText("不可自动复用")}</small></div>)}</details>:null})}</details>
 })}</>
}
