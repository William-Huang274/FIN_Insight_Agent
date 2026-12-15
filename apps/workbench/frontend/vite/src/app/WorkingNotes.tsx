import { uiText } from '../i18n/locale';
import PaperEditor from './PaperEditor'
import {SectionLinks} from './SectionLinks'
import {PaperPins} from './FieldPins';
import { useEffect, useRef, useState } from "react";
import ReactMarkdown, {hasFormatting} from './ResearchMarkdown';
import remarkGfm from "remark-gfm";
import { BookOpen, Download, RefreshCw, X } from "lucide-react";
import "./working-notes.css";
import { roleName } from './researchLabels';

type Proposal={pid:string;note:string;title:string;base:number;version:number;created:string;reviewed?:string;result?:number;decisions:boolean[]|null}
export type Passage={line:number;kind?:string;old:string;new:string;reason?:string;evidence?:string;impact?:string;accepted?:boolean|null;truncated?:boolean}
export function RevisionText({text}:{text:string}){
 const [raw,setRaw]=useState(false)
 if(!hasFormatting(text))return <div className="wp-verbatim">{text}</div>
 return <div className="wp-readable">
 {raw?<div className="wp-verbatim">{text}</div>:<ReactMarkdown components={{code:({children,className})=>{
   const id=String(children)
   if(!className&&/^(CALC|SRC|PASSAGE|NUMFACT|DOC)::[\w.:-]{8,}$/.test(id))
     return <small title={id}>{id.startsWith('CALC::')?uiText("计算"):uiText("来源")} · {id.slice(-5)}</small>
   return <code className={className}>{children}</code>
 }}}>{text}</ReactMarkdown>}
 <button type="button" className="reading-switch" aria-pressed={raw} onClick={()=>setRaw(!raw)}>{raw?uiText("返回排版阅读"):uiText("查看逐字原文与编号")}</button></div>
}
export function PassageBasis({edit:c,project,thread}:{edit:Passage;project?:string;thread?:string}){
 const refs=Array.from(new Set([c.old,c.new,c.reason,c.impact,c.evidence].join(' ').match(/\bCALC::[a-zA-Z0-9_-]{8,}/g)||[]))
 const names:Record<string,string>={fact:uiText("事实"),assumption:uiText("假设"),judgment:uiText("判断"),method:uiText("方法"),other:uiText("其他")}
 return <>{c.reason?<div className="wp-basis"><strong>{names[c.kind||'']||uiText("修改")}{" " + uiText("· 为什么要改")}</strong><p>{c.reason}</p>
 <strong>{uiText("对研究的影响")}</strong><p>{c.impact}</p><details><summary>{uiText("提议所据材料与假设")}</summary><RevisionText text={c.evidence||uiText("未提供单独依据")}/></details></div>:null}{thread&&refs.length>0&&<SectionLinks refs={refs} p={project} thread={thread} short/>}</>
}
export type ReviewLink={kind:"requires"|"group"|"hint";rows:number[];label:string}
export function relation(l:ReviewLink){
  const ids=l.rows.map(i=>i+1)
  if(l.kind==="requires")return "接受第 "+ids[0]+" 处须同时接受第 "+ids[1]+" 处"
  return "第 "+ids.join("、")+" 处"+(l.kind==="group"?"须一起决定 · ":"建议对照 · ")+l.label
}
export function includeRequired(choices:(boolean|undefined)[],links:ReviewLink[]){
  const next=choices.slice()
  let changed=true
  while(changed){
    changed=false
    for(const {kind,rows} of links){
      if(kind==="hint"||!(kind==="requires"?next[rows[0]]:rows.some(i=>next[i])))continue
      for(const i of rows)if(!next[i]){next[i]=true;changed=true}
    }
  }
  return next
}
export type PriorChange={row:number;title:string;proposal:string;change:number;status:'pending'|'accepted'|'rejected'|'outdated'}
export function priorLabel(l:PriorChange){
  return (uiText("第") + " ")+(l.row+1)+(" " + uiText("处依赖「"))+l.title+(uiText("」的修改") + " ")+l.change+' · '+({pending:uiText("待审"),accepted:uiText("已接受，版本有效"),rejected:uiText("已否决"),outdated:uiText("底稿已更新，需重新核对")}[l.status])
}
export function PriorBasis({endpoint,l}:{endpoint:string;l:PriorChange}){
  const [excerpt,set]=useState<Passage|null>(),[loading,wait]=useState(false)
  async function read(){
    wait(true)
    try{
      const res=await fetch(endpoint+'/proposals/'+encodeURIComponent(l.proposal),{cache:'no-store'})
      if(!res.ok)throw Error()
      const data:Change=await res.json()
      const row=data.chunks.filter(c=>c.changed)[l.change-1]
      if(data.pid!==l.proposal||!row)throw Error()
      set(row)
    }catch{set(null)}finally{wait(false)}
  }
  return <details onToggle={e=>{if(e.currentTarget.open){void read()}else set(undefined)}}>
    <summary>{priorLabel(l)}</summary>{loading?uiText("正在核对前置修改…"):excerpt?
    <div className="rr-pair"><div><small>{uiText("原文")}</small><RevisionText text={excerpt.old||uiText("（新增）")}/></div><div><small>{uiText("建议")}</small><RevisionText text={excerpt.new||uiText("（删除）")}/></div></div>
    :excerpt===null?uiText("这处修改暂不可读。"):null}</details>
}
export type Change=Proposal & {prior?:PriorChange[];links?:ReviewLink[];acknowledged?:boolean;rationale?:string;chunks:(Passage & {changed:boolean})[]}
type Item = { id:string; actor:string; title:string; version:number; preview:string; origin?:string; editable?:boolean };
type Note = Item & { body:string; next_offset:number|null; is_current:boolean };

export function WorkingNotes({ endpoint, sponsored, shelf, project, onReviewed, reviewId, saved, answer }: { saved?:{id:string;version:number};answer?:string;reviewId?:string;onReviewed?:()=>void;project?:string;endpoint:string;sponsored?:boolean;shelf?:boolean }) {
  const [proposals,setProposals]=useState<Proposal[]>([]),[change,show]=useState<Change|null>(null)
  const [choices,choose]=useState<(boolean|undefined)[]>([])
  const [full,expand]=useState(false)
  const [ack,confirmSplit]=useState(false)
  const links=change?.links||[]
  const closure=includeRequired(choices,links)
  const needed=closure.flatMap((v,i)=>v&&!choices[i]?[i+1]:[])
  const split=links.filter(l=>l.kind==="hint"&&l.rows.some(i=>choices[i]===true)&&l.rows.some(i=>choices[i]===false))
  async function inspectChange(pid:string,all=false){
    setBusy(true);setNotice("");show(null)
    try{
      const res=await fetch(endpoint+"/proposals/"+encodeURIComponent(pid),{cache:"no-store"})
      if(!res.ok)throw Error(uiText("无法查看建议，请刷新核对权限。"))
      const c:Change=await res.json()
      choose(c.decisions??Array(c.chunks.filter(x=>x.changed).length).fill(undefined))
      confirmSplit(false);expand(all);show(c)
      requestAnimationFrame(()=>dialog.current?.querySelector(".wp-change")?.scrollIntoView({block:"center"}))
    }catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
  }
  async function decide(values:(boolean|undefined)[]){
    if(!change||values.some(v=>v===undefined))return
    setBusy(true)
    try{
      const res=await fetch(endpoint+"/proposals/"+change.pid,{method:"POST",headers:{"Content-Type":"application/json","X-Workbench-Request":"1"},body:JSON.stringify({choices:values,...(ack&&values===choices?{acknowledge:true}:{})})})
      const data=await res.json()
      if(!res.ok)throw Error(data.detail||uiText("未能提交，请刷新核对。"))
      show(null);await list();await read(change.note);setNotice(data.saved?uiText("已合并所选段落，保存为 v")+data.version:uiText("已记录审阅，底稿未变。"))
    }catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
  }
  const [queue,queueState]=useState<'loading'|'ready'|'error'>('loading')
  const [pending,pin]=useState<Proposal[]>([])
  const [epoch,recheck]=useState(0)
  useEffect(()=>{
    if(!shelf)return
    let serial=0,timer=0
    const load=async()=>{
      const seq=++serial
      if(document.hidden){pin([]);queueState("loading");return}
      try{
        const res=await fetch(endpoint+"/proposals",{cache:"no-store"})
        if(!res.ok)throw Error()
        const data=await res.json()
        if(!Array.isArray(data.proposals))throw Error()
        if(seq===serial){pin(data.proposals.filter((x:Proposal)=>!x.decisions));queueState("ready")}
      }catch{if(seq===serial){pin([]);queueState("error")}}
    }
    const recheck=()=>{serial++;window.clearTimeout(timer);if(document.hidden)void load();else timer=window.setTimeout(load,80)}
    queueState("loading");void load();document.addEventListener("visibilitychange",recheck);window.addEventListener("focus",recheck)
    return ()=>{serial++;window.clearTimeout(timer);document.removeEventListener("visibilitychange",recheck);window.removeEventListener("focus",recheck)}
  },[shelf,endpoint,epoch,answer])
  const dialog = useRef<HTMLDialogElement>(null);
  const [items,setItems]=useState<Item[]>([]), [note,setNote]=useState<Note|null>(null);
  const [query,setQuery]=useState(""), [notice,setNotice]=useState(""), [busy,setBusy]=useState(false);
  const [next,setNext]=useState<number|null>(null);
  const [instruction,setInstruction]=useState(''),[revisionLink,setRevisionLink]=useState('');
  const [model,setModel]=useState('deepseek-v4-flash'),[harness,setHarness]=useState('native');
  const [editing,setEditing]=useState(false),[draft,setDraft]=useState(''),[baseline,setBaseline]=useState('');
  // The project list has no billing detail. Check only when opening a note,
  // and keep manual editing available if that lookup is not authorized.
  const [personal,setPersonal]=useState('');
  const independent=sponsored===false||(sponsored===undefined&&personal===endpoint);
  async function checkChannel(){
    if(sponsored!==undefined)return;
    setPersonal('');
    const path=endpoint.match(/^(\/api\/v1\/(?:conversations|research-sessions)\/([^/?]+))\/working-notes$/);
    if(!path)return;
    try{
      const res=await fetch(path[1],{cache:'no-store'});
      if(!res.ok)return;
      const task=await res.json();
      if(task.thread_id===path[2]&&!task.sponsorship)setPersonal(endpoint);
    }catch{ /* The original task still provides the appropriate controls. */ }
  }
  const dirty=editing&&draft!==baseline;
  function close(){if(dirty){setNotice(uiText("正文有未保存修改，请先保存或取消编辑。"));return;}dialog.current?.close();}
  async function edit(){
    if(!note)return;setBusy(true);setNotice('');
    try{const data=await get({note_id:note.id,download:'true',version:String(note.version)});setDraft(data.markdown);setBaseline(data.markdown);setEditing(true);}
    catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  async function restore(){
    if(!note||note.is_current||dirty)return
    setBusy(true);setNotice("")
    try{
      const [old,latest]=await Promise.all([get({note_id:note.id,version:String(note.version),download:"true"}),get({note_id:note.id,download:"true"})])
      if(!old.markdown||!latest.markdown||!latest.version)throw Error(uiText("请重新核对底稿版本。"))
      setNote({...note,body:latest.markdown,version:latest.version,is_current:true,next_offset:null})
      setBaseline(latest.markdown);setDraft(old.markdown);setEditing(true)
      setNotice(old.markdown===latest.markdown?uiText("两版正文相同。"):uiText("已将 v")+note.version+(" " + uiText("放入编辑框。核对并保存后才会生成新版本。")))
    }catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
  }
  async function save(){
    if(!note)return;setBusy(true);setNotice('');
    try{const r=await fetch(endpoint,{method:'PUT',headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify({note_id:note.id,version:note.version,body:draft})});const data=await r.json();
      if(!r.ok)throw new Error(data.detail||uiText("保存失败"));setEditing(false);setNote({...note,version:data.version,body:draft,next_offset:null,is_current:true});await list();setNotice(data.notice);
    }catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  async function revise(){
    if(!independent||!note||!instruction.trim())return;setBusy(true);setNotice('');
    try{const response=await fetch(`${endpoint}/revise`,{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify({note_id:note.id,version:note.version,instruction,model,harness})});
      const data=await response.json();if(!response.ok)throw new Error(data.detail||uiText("修订请求未完成"));
      setRevisionLink(`/workspace/assistant?thread=${data.thread_id}`);setNotice(data.notice);setInstruction('');
    }catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  async function get(params:Record<string,string>) {
    const response=await fetch(`${endpoint}?${new URLSearchParams(params)}`);
    const data=await response.json();
    if(!response.ok) throw new Error(typeof data.detail==="string" ? data.detail : uiText("工作底稿暂不可读取"));
    return data;
  }
  async function list(offset=0) {
    setBusy(true); setNotice("");
    show(null);setProposals([]);try {const data=await get({query,offset:String(offset)});setProposals(data.proposals||[]);setItems(old=>offset?[...old,...(data.items||[])]:[...(data.items||[]),...(data.checkpoint_items||[])]);setNext(data.next_offset??null);setNotice(data.notice||"");}
    catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  async function read(id:string,version?:number,offset=0) {
    if(dirty){setNotice(uiText("请先保存或取消正文修改。"));return;}
    setBusy(true);setNotice("");
    try {const data=await get({note_id:id,offset:String(offset),...(version?{version:String(version)}:{})});
      if(!data.found) throw new Error(data.notice||uiText("底稿不可读取"));
      setNote(old=>({...data,body:offset?(old?.body||"")+data.body:data.body}));
    }catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  async function download() {
    if(!note)return;setBusy(true);
    try {const data=await get({note_id:note.id,download:"true",version:String(note.version)});
      if(typeof data.markdown!=="string")throw new Error(uiText("正文下载失败"));
      const url=URL.createObjectURL(new Blob([data.markdown],{type:"text/markdown;charset=utf-8"}));
      const a=document.createElement("a");a.href=url;a.download="finsight-working-note.md";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(e){setNotice((e as Error).message);}finally{setBusy(false);}
  }
  let changeIndex=-1
  return <>{shelf&&<p role="status">{queue==="loading"?uiText("正在核对底稿审阅队列…"):queue==="error"?uiText("暂时无法核对待审修改。"):pending.length?(uiText("本会话有") + " ")+pending.length+(" " + uiText("项已提交的待审修改。")):uiText("当前没有待审修改。回答里的建议需提交后才会列在这里。")}</p>}{shelf&&queue==="ready"&&pending.map(x=><button key={x.pid} className="fs-context-menu-button" onClick={()=>{dialog.current?.showModal();void list().then(()=>inspectChange(x.pid,true))}}>{uiText("待审 ·") + " "}{x.title} · v{x.base}</button>)}<button className="fs-context-menu-button" onClick={()=>{dialog.current?.showModal();void list().then(()=>{if(reviewId)void inspectChange(reviewId,true);else if(saved)void read(saved.id,saved.version)});void checkChannel();}}><BookOpen size={15}/>{reviewId?uiText("打开逐段审阅"):saved?uiText("查看当时写入的版本"):uiText("工作底稿")}</button>
    <dialog onClose={()=>{recheck(v=>v+1);onReviewed?.()}} ref={dialog} className="fs-working-notes" aria-label={uiText("工作底稿")} onCancel={e=>{if(dirty){e.preventDefault();close();}}} onClick={e=>{if(e.target===dialog.current)close();}}>
      <header><div><h2>{uiText("工作底稿")}</h2><p>{uiText("按责任角色浏览已保存的内容。支持自然语言底稿直接编辑；历史提交保留原件。")}</p></div><button aria-label={uiText("关闭工作底稿")} onClick={close}><X size={20}/></button></header>
      <form onSubmit={e=>{e.preventDefault();void list();}}><input aria-label={uiText("检索工作底稿")} placeholder={uiText("输入简短关键词，或留空浏览…")} value={query} onChange={e=>setQuery(e.target.value)}/><button disabled={busy}>{uiText("检索")}</button><button type="button" disabled={busy} onClick={()=>void list()}><RefreshCw size={15}/>{uiText("刷新")}</button></form>
      {notice&&<p role="status">{notice}</p>}
      {!editing&&proposals.length>0&&<section className="wp-review" aria-label={uiText("底稿修改审阅")}>
        {proposals.filter(x=>!x.decisions).map(x=><button key={x.pid} disabled={busy} onClick={()=>void inspectChange(x.pid)} onDoubleClick={()=>{expand(true);requestAnimationFrame(()=>dialog.current?.querySelector(".wp-change")?.scrollIntoView({block:"center"}))}}>{uiText("待审 ·") + " "}{x.title}{" " + uiText("· 基于 v")}{x.base}</button>)}
        {proposals.some(x=>x.decisions)&&<details><summary>{uiText("审阅记录")}</summary>{proposals.filter(x=>x.decisions).map(x=><button key={x.pid} disabled={busy} onClick={()=>void inspectChange(x.pid)}>{x.title} · {x.result?uiText("合入 v")+x.result:uiText("保留原稿")} · {new Date(x.reviewed!).toLocaleString()}</button>)}</details>}
        {change&&<div key={change.pid}><h3>{change.title}{" " + uiText("· 修改建议 · 原稿 v")}{change.base}</h3>{change.rationale&&<p>{change.rationale}</p>}
        <button onClick={()=>{expand(!full);requestAnimationFrame(()=>dialog.current?.querySelector(".wp-change")?.scrollIntoView({block:"center"}))}}>{full?uiText("只看变化"):uiText("在全文中查看")}</button> <button onClick={()=>show(null)}>{uiText("关闭对照")}</button>
        {!change.decisions&&change.version!==change.base&&<p role="alert">{uiText("底稿已到 v")}{change.version}{uiText("，请基于新版重新提议。仍可否决旧建议。")}</p>}
        {change.chunks.map((c,i)=>{
          if(!c.changed)return full?<div className="wp-lines" key={i}><RevisionText text={c.old}/></div>:null
          const index=++changeIndex
          return <section key={i} className="wp-change" aria-label={(uiText("第") + " ")+(index+1)+(" " + uiText("处修改"))}><small>{uiText("修改") + " "}{index+1}{" " + uiText("· 原稿第") + " "}{c.line}{" " + uiText("行")}</small>
            {change.prior?.filter(l=>l.row===index).map((l,k)=><PriorBasis key={k} l={l} endpoint={endpoint}/>)}
            {links.filter(l=>l.rows.includes(index)).map((l,k)=><div className="rr-dependency" key={k}>{relation(l)} {l.rows.filter(j=>j!==index).map(j=><button key={j} onClick={()=>dialog.current?.querySelectorAll(".wp-change")[j]?.scrollIntoView({block:"center"})}>{uiText("看第") + " "}{j+1}{" " + uiText("处")}</button>)}</div>)}
            {c.old&&<div className="wp-lines wp-old"><small>{uiText("− 原文")}</small><RevisionText text={c.old}/></div>}{c.new&&<div className="wp-lines wp-new"><small>{uiText("＋ 建议")}</small><RevisionText text={c.new}/></div>}
            <PassageBasis edit={c} project={project} thread={endpoint.match(/\/conversations\/([^/]+)\/working-notes$/)?.[1]}/>{change.decisions?<strong>{choices[index]?uiText("已接受"):uiText("已否决")}</strong>:[true,false].map(v=><button key={String(v)} disabled={busy||(v&&(change.base!==change.version||change.prior?.some(l=>l.row===index&&l.status!=="accepted")))} aria-pressed={choices[index]===v} onClick={()=>{confirmSplit(false);choose(old=>old.map((x,k)=>k===index?v:x))}}>{v?uiText("接受这处"):uiText("否决这处")}</button>)}
          </section>})}
        {change.acknowledged&&<p>{uiText("审阅时已确认分开处理相关修改。")}</p>}
        {!change.decisions&&!!needed.length&&<p role="alert">{uiText("当前选择缺少关联修改。")}<button disabled={busy||change.base!==change.version} onClick={()=>{choose(closure);confirmSplit(false)}}>{uiText("同时选为接受第") + " "}{needed.join("、")}{" " + uiText("处")}</button>{uiText("，或返回调整选择。")}</p>}
        {!change.decisions&&!!split.length&&<div>{split.map((l,k)=><p key={k}>{relation(l)}</p>)}<label><input type="checkbox" checked={ack} onChange={e=>confirmSplit(e.target.checked)}/>{uiText("已核对上述关联，仍分开处理")}</label></div>}
        {!change.decisions&&<footer><button disabled={busy||choices.includes(undefined)||!!needed.length||!!split.length&&!ack||change.prior?.some(l=>choices[l.row]&&l.status!=="accepted")} onClick={()=>void decide(choices)}>{uiText("提交逐段选择")}</button> <button disabled={busy||change.base!==change.version||change.prior?.some(l=>l.status!=="accepted")} onClick={()=>void decide(choices.map(()=>true))}>{uiText("全部接受")}</button> <button disabled={busy} onClick={()=>void decide(choices.map(()=>false))}>{uiText("全部否决")}</button></footer>}</div>}
      </section>}
      {revisionLink&&<a href={revisionLink}>{uiText("查看本次修订的实时过程与结果 →")}</a>}
      <div style={change&&!editing?{display:"none"}:undefined} className={`fs-working-notes-body ${note?'':'fs-notes-gallery'}`}><nav aria-label={uiText("底稿目录")}>{!items.length&&!busy&&<p>{query?uiText("没有匹配的底稿，可清空搜索查看全部。"):uiText("当前研究尚无已保存的工作底稿。")}</p>}{items.map(i=><button disabled={busy} key={i.id} onClick={()=>void read(i.id)} aria-current={note?.id===i.id?"true":undefined}><small className="fs-note-role"><BookOpen size={15}/>{roleName(i.actor)} · {i.editable===false?i.origin:uiText("版本 {0}", i.version)}</small><strong>{i.title}</strong><span className="fs-note-thumbnail">{i.preview}</span><small>{uiText("打开底稿 →")}</small></button>)}{next!==null&&<button disabled={busy} onClick={()=>void list(next)}>{uiText("更多底稿")}</button>}</nav>
      {note&&<article><div className="fs-working-notes-version"><h3>{note.title}</h3><span>{note.editable===false?uiText("历史提交快照 · 原件只读"):`版本 ${note.version} · ${note.is_current?'当前版本':'历史版本'}`}</span><button disabled={busy||dirty} onClick={()=>{setNote(null);setEditing(false);}}>{uiText("返回全部底稿")}</button>{note.editable!==false&&<><button disabled={busy||editing||note.version<=1} onClick={()=>void read(note.id,note.version-1)}>{uiText("上一版本")}</button><button disabled={busy||editing} onClick={()=>void read(note.id)}>{uiText("最新版本")}</button>{!note.is_current&&<button disabled={busy||editing} onClick={()=>void restore()}>{uiText("用此版起草修订")}</button>}<button disabled={busy||editing||!note.is_current} onClick={()=>void edit()}>{uiText("直接编辑正文")}</button></>}<button disabled={busy} onClick={()=>void download()}><Download size={15}/>{uiText("下载正文")}</button></div>
        {project&&!editing&&note.editable!==false&&<PaperPins key={note.id+note.version} p={project} thread={endpoint.split('/').at(-2)!} note={note.id} version={note.version} body={note.body}/>}
        {editing?<div className="fs-note-editor"><PaperEditor value={draft} onChange={setDraft}/><p>{uiText("保存为新版本，保留旧版；不会启动模型或自动修改正式报告。")}</p><button disabled={busy||!draft.trim()||!dirty} onClick={()=>void save()}>{uiText("保存新版本")}</button><button disabled={busy} onClick={()=>setEditing(false)}>{uiText("取消编辑")}</button></div>:<ReactMarkdown remarkPlugins={[remarkGfm]}>{note.body}</ReactMarkdown>}
        {!editing&&note.next_offset!==null&&<button disabled={busy} onClick={()=>void read(note.id,note.version,note.next_offset!)}>{uiText("继续阅读")}</button>}</article>}</div>
      {!change&&note&&note.editable!==false&&!editing&&!independent&&<p>{sponsored?
        uiText("如需模型协助，请在本会话提出修订要求，继续使用本题授权的模型和额度。独立修订会另开个人对话。"):
        uiText("需要模型协助修订时，请先打开任务，核对本题费用来源。")}</p>}
      {!change&&note&&note.editable!==false&&!editing&&independent&&<details><summary>{uiText("需要模型协助修改")}</summary><p>{uiText("独立修订会新建个人对话，按个人通道计费。完成后刷新底稿，逐段审阅建议。")}</p><form onSubmit={e=>{e.preventDefault();void revise();}} className="fs-working-note-revision"><label>{uiText("针对「")}{note.title} · v{note.version}{uiText("」提出修改")}<textarea aria-label={uiText("底稿修改意见")} value={instruction} onChange={e=>setInstruction(e.target.value)} placeholder={uiText("说明哪些判断、依据或后续安排需要调整…")}/></label><select aria-label={uiText("修订模型")} value={model} onChange={e=>setModel(e.target.value)}><option value="deepseek-v4-flash">DeepSeek Flash</option><option value="deepseek-v4-pro">DeepSeek Pro</option></select><select aria-label={uiText("修订执行方式")} value={harness} onChange={e=>setHarness(e.target.value)}><option value="native">{uiText("当前 Agent")}</option><option value="hermes">{uiText("Hermes · 工作底稿试用")}</option></select><button disabled={busy||!note.is_current||!instruction.trim()}>{uiText("交给责任 Agent 修订")}</button></form></details>}
    </dialog></>;
}
