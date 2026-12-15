import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react'
import {ChevronRight, X} from 'lucide-react'
import {assetRequest} from '../api/assetWorkspace'
import Markdown from './ResearchMarkdown'
import {desk} from '../api/desk'
import {RevisionText,PassageBasis,PriorBasis,relation,includeRequired,type Change} from './WorkingNotes'
import './answer-paper-review.css'

type Revision=Pick<Change,'pid'|'title'|'note'|'base'|'version'|'result'|'decisions'> & {total:number;rationale?:string}
type Summary={message:string;reason?:string;status?:string;revisions:Revision[];writable:boolean}
export type ReviewTarget={project:string;thread:string;message:string;paper:Revision;writable:boolean}

export function AnswerChanges({project,thread,message,text,latest,refresh,open}:{project:string;thread:string;message:string;text:string;latest:boolean;refresh:number;open:(target:ReviewTarget)=>void}){
  const anchor=useRef<HTMLDivElement>(null)
  const [visible,show]=useState(false),[tick,retry]=useState(0)
  const [value,set]=useState<Summary>(),[error,fail]=useState(false)
  useEffect(()=>{
    const node=anchor.current
    if(!node)return
    const observer=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting)){show(true);observer.disconnect()}},{rootMargin:'220px'})
    observer.observe(node)
    return ()=>observer.disconnect()
  },[])
  useEffect(()=>{
    if(!visible&&!latest)return
    let token=0
    const read=async()=>{
      const id=++token
      if(document.hidden)return
      try{
        const data=await assetRequest<Summary>(desk(project)+'/review/'+encodeURIComponent(thread)+'?'+new URLSearchParams({message,view:'answer'}))
        if(data.message!==message||!Array.isArray(data.revisions))throw Error()
        if(id===token){set(data);fail(false)}
      }catch{if(id===token){set(undefined);fail(true)}}
    }
    void read()
    document.addEventListener('visibilitychange',read)
    return ()=>{token++;document.removeEventListener('visibilitychange',read)}
  },[project,thread,message,visible||latest,tick,refresh])
  // Quote only an explicit comparison by the author, including its qualifications.
  const comparison=text.split(/(?<=[。！？])|\n/).map(s=>s.trim()).find(s=>
    s.length<=480&&/本轮(?:改变|修正|调整|改判)的是|相较上次.{0,48}(?:调整为|改为)|本轮判断由.{1,80}调整为/.test(s))
  const reason=comparison||value?.revisions.find(r=>r.rationale)?.rationale||value?.reason
  return <div ref={anchor} className="ans-change">{error?<button onClick={()=>retry(i=>i+1)}>{uiText("重新读取本轮底稿变化")}</button>:
    (comparison||value?.revisions.length||value?.status)?<section aria-label={uiText("本轮判断变化")}>
    <strong>{(value?.revisions.length||comparison)?uiText("本轮判断变化"):value?.status==='keep'?uiText("本轮保留原判断"):uiText("本轮底稿")}</strong>
    {reason&&<Markdown>{reason}</Markdown>}
    {value?.revisions.map(paper=><button className="ans-review-link" key={paper.pid} onClick={()=>open({project,thread,message,paper,writable:value.writable})}>
      <span>{paper.title}</span><b>{paper.decisions?(uiText("查看") + " ")+paper.total+(" " + uiText("处审阅记录")):paper.total+(" " + uiText("处修改待审"))}</b><ChevronRight size={15}/></button>)}
    </section>:null}</div>
}

export function AnswerPaperReview({target,close,updated}:{target:ReviewTarget;close:()=>void;updated:()=>void}){
  const {paper,thread,project}=target
  const endpoint='conversations/'+encodeURIComponent(thread)+'/working-notes'
  const path=endpoint+'/proposals/'+encodeURIComponent(paper.pid)
  const [item,set]=useState<Change>(),[choices,choose]=useState<(boolean|undefined)[]>([]),[ack,acknowledge]=useState(false)
  const [tick,reload]=useState(0),[busy,wait]=useState(false),[error,fail]=useState(''),[verified,verify]=useState(false)
  const heading=useRef<HTMLHeadingElement>(null)
  useEffect(()=>{heading.current?.focus({preventScroll:true})},[])
  useEffect(()=>{
    let token=0
    const read=async()=>{
      const seq=++token
      verify(false)
      if(document.hidden)return
      try{
        const v=await assetRequest<Change>(path)
        if(v.pid!==paper.pid||v.note!==paper.note||v.base!==paper.base||!Array.isArray(v.chunks))throw Error()
        if(seq===token){
          const len=v.chunks.filter(c=>c.changed).length
          choose(old=>v.decisions??(old.length===len?old:Array(len).fill(undefined)))
          set(v);verify(true);fail('')
        }
      }catch{if(seq===token){set(undefined);fail(uiText("暂时无法核对这份底稿，请重新读取。"))}}
    }
    void read();document.addEventListener('visibilitychange',read)
    return ()=>{token++;document.removeEventListener('visibilitychange',read)}
  },[path,paper.pid,paper.note,paper.base,tick])
  const rows=item?.chunks.filter(c=>c.changed)||[],links=item?.links||[]
  const remaining=choices.filter(v=>v===undefined).length
  const missing=includeRequired(choices,links).some((v,i)=>v&&!choices[i])
  const split=links.some(l=>l.kind==='hint'&&l.rows.some(i=>choices[i]===true)&&l.rows.some(i=>choices[i]===false))
  const stale=!!item&&item.version!==item.base
  const blocked=choices.some((v,i)=>v&&(stale||item?.prior?.some(l=>l.row===i&&l.status!=='accepted')))
  async function submit(){
    if(!verified||busy||remaining||!item||item.decisions||!target.writable||missing||blocked||(split&&!ack))return
    wait(true)
    try{
      await assetRequest(path,'POST',{choices,acknowledge:ack})
      verify(false);updated();reload(i=>i+1)
    }catch(e){fail((e as Error).message||uiText("提交未确认，请重新读取审阅状态。"));verify(false)}
    finally{wait(false)}
  }
  return <aside className="ss-shelf ans-panel" aria-label={uiText("本轮底稿审阅")} onKeyDown={e=>{if(e.key==='Escape'&&!busy)close()}}>
    <header><div><small>{uiText("本轮底稿审阅")}</small><h2 ref={heading} tabIndex={-1}>{paper.title}</h2></div><button disabled={busy} onClick={close} aria-label={uiText("关闭本轮审阅")}><X size={18}/></button></header>
    {error&&<p role="alert">{error} <button onClick={()=>reload(i=>i+1)}>{uiText("重新读取")}</button></p>}
    {!verified||!item?(!error&&<p role="status">{uiText("正在核对底稿版本…")}</p>):<>
      <div className="ans-version" aria-live="polite"><b>{uiText("当前生效 · 第") + " "}{item.version}{" " + uiText("版")}</b>
        <span>{item.decisions?(item.decisions.some(Boolean)?(uiText("本次合入第") + " ")+item.result+(" " + uiText("版")):uiText("本次全部否决，保留原稿")):(uiText("这") + " ")+rows.length+(" " + uiText("处建议基于第") + " ")+item.base+(" " + uiText("版"))}</span></div>
      <div className="ans-edits">{rows.map((c,i)=><section key={i} aria-label={(uiText("第") + " ")+(i+1)+(" " + uiText("处修改"))}>
        <div className="ans-rowhead"><strong>{uiText("第") + " "}{i+1}{" " + uiText("处")}</strong><small>{({fact:'事实',method:'方法',judgment:'判断',other:'其他',assumption:'假设'} as Record<string,string>)[c.kind||'']}</small></div>
        <div className="ans-diff"><div><small>{uiText("原文")}</small><RevisionText text={c.old||uiText("（新增）")}/></div><div><small>{uiText("建议改为")}</small><RevisionText text={c.new||uiText("（删除）")}/></div></div>
        <details><summary>{uiText("理由与依据")}</summary><PassageBasis edit={c} project={project} thread={thread}/></details>
        {links.filter(l=>l.rows.includes(i)).map((l,j)=><p key={j}>{relation(l)}</p>)}
        {item.prior?.filter(l=>l.row===i).map((l,j)=><PriorBasis key={j} endpoint={'/api/v1/'+endpoint} l={l}/>)}
        {item.decisions?<b>{item.decisions[i]?uiText("已接受"):uiText("已否决")}</b>:<div className="ans-options">{[true,false].map(v=><button key={String(v)} aria-pressed={choices[i]===v}
          disabled={busy||!target.writable||(v&&(stale||item.prior?.some(l=>l.row===i&&l.status!=='accepted')))} onClick={()=>{acknowledge(false);choose(old=>old.map((w,j)=>i===j?v:w))}}>{v?uiText("接受"):uiText("否决")}</button>)}</div>}
      </section>)}</div>
      {!item.decisions&&<footer>{stale&&<small>{uiText("底稿已更新，旧建议可否决。")}</small>}{missing&&<small>{uiText("请先处理上方标出的前置或成组修改。")}</small>}
        {split&&<label><input type="checkbox" checked={ack} onChange={e=>acknowledge(e.target.checked)}/>{uiText("已核对关联修改的不同选择")}</label>}
        <span>{target.writable?(remaining?(uiText("还有") + " ")+remaining+(" " + uiText("处待选择")):(uiText("已选完") + " ")+rows.length+(" " + uiText("处"))):uiText("只读")}</span>
        <button className="fs-primary" disabled={!target.writable||busy||!!remaining||blocked||missing||(split&&!ack)} onClick={()=>void submit()}>{busy?uiText("提交中…"):uiText("提交审阅")}</button></footer>}
    </>}
  </aside>
}
