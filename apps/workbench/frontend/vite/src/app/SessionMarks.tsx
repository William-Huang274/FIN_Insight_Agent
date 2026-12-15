import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react'
import {assetRequest} from '../api/assetWorkspace'
import {fieldsOf,itemPath,workPath,workUrl,threadUrl,type WorkItem} from '../api/projectWork'
import {link} from '../api/desk'
import './session-shelf.css'

type Mark=WorkItem&{anchor?:{message:string;turn:number;quote:string}}
const tag='会话高亮'
export function useMarks(p:string,thread=''){
 const [list,set]=useState<Mark[]>([]),[error,fail]=useState(''),[tick,bump]=useState(0)
 const refresh=()=>bump(x=>x+1)
 useEffect(()=>{
  if(!p)return
  let generation=0
  async function read(){
   const g=++generation
   try{
    const rows:Mark[]=[]
    let offset:number|null=0,snapshot=''
    while(offset!=null){
     const params=new URLSearchParams({view:'items',tag,highlights_only:'true',...(thread?{thread_id:thread}:{}),limit:'100',offset:String(offset),...(snapshot?{snapshot}:{})})
     const res:{project:{id:string},items:Mark[],snapshot?:string,next_offset?:number|null}=await assetRequest(workPath(p)+'?'+params)
     if(g!==generation)return
     if(res.project.id!==p||snapshot&&res.snapshot!==snapshot||res.next_offset!=null&&res.next_offset<=offset)throw Error(uiText("目录已变更，请重试"))
     rows.push(...res.items.filter(i=>i.tags.includes(tag)&&(!thread||i.thread_id===thread)))
     offset=res.next_offset??null;snapshot=res.snapshot||''
    }
    set(rows);fail('')
   }catch(e){if(g===generation){set([]);fail((e as Error).message)}}
  }
  void read();window.addEventListener('focus',read)
  return ()=>{generation++;window.removeEventListener('focus',read)}
 },[p,thread,tick])
 async function clear(i:Mark){
  try{await assetRequest(itemPath(p,i.id),'PUT',{...fieldsOf(i),tags:i.tags.filter(t=>t!==tag),revision:i.revision});set(old=>old.filter(x=>x.id!==i.id));refresh()}catch(e){fail((e as Error).message)}
 }
 return {list,error,clear,refresh}
}
export function Highlights({p}:{p:string}){
 const {list,error,clear,refresh}=useMarks(p)
 const [q,find]=useState('')
 const rows=list.filter(i=>[i.anchor?.quote,i.title,i.source_title,i.preview,i.note].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
 return <section className="ss-marks"><header><h1>{uiText("我的高亮")}</h1><button onClick={refresh}>{uiText("刷新")}</button></header>
 <input type="search" aria-label={uiText("搜索高亮")} placeholder={uiText("搜索原句、会话或备注")} value={q} onChange={e=>find(e.target.value)}/>
 {error&&<p role="alert">{error}</p>}{!error&&!rows.length&&<p>{q?uiText("没有匹配的原句"):uiText("在项目对话里选中文字，右键选择「高亮」即可在这里回看。")}</p>}
 {rows.map(i=><article key={i.id}><small>{i.source_title} · {i.updated_at.slice(0,10)}</small><blockquote>{i.anchor?.quote||i.preview}</blockquote>
 <a href={threadUrl(i)+'&highlight='+i.id}>{uiText("定位原会话")}</a> <a href={workUrl(p,i.id)}>{uiText("查看固定原文")}</a> <button title={uiText("保留项目片段，仅移除高亮标签")} onClick={()=>clear(i)}>{uiText("取消高亮")}</button></article>)}
 <small>{uiText("取消高亮会保留项目片段。高亮本身不代表已采用，也不会自动开启跨会话复用。")}</small></section>
}
function locate(root:Element,s:string){
 const text=root.textContent||'',at=text.indexOf(s)
 if(at<0||text.indexOf(s,at+1)>=0)return
 const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT),r=new Range()
 let pos=0
 for(let node=walk.nextNode();node;node=walk.nextNode()){
  const end=pos+(node.textContent?.length||0)
  if(at>=pos&&at<end)r.setStart(node,at-pos)
  if(at+s.length<=end){r.setEnd(node,at+s.length-pos);return r}
  pos=end
 }
}
export function MarkMenu({p,thread,checkpoint,append}:{p:string;thread:string;checkpoint:string;append:(s:string)=>void}){
 const {list,clear,refresh,error}=useMarks(p,thread)
 const [menu,set]=useState<{x:number;y:number;quote:string;message:string}>(),[note,say]=useState('')
 const visited=useRef(''),attempt=useRef('')
 useEffect(()=>{
  function open(e:MouseEvent){
   const sel=window.getSelection(),quote=sel?.toString().trim(),el=(e.target as Element).closest<HTMLElement>('[data-quote-id]')
   if(!el?.dataset.quoteId||!quote||!el.contains(sel!.anchorNode)||!el.contains(sel!.focusNode))return
   e.preventDefault();e.stopPropagation();say('');set({quote,message:el.dataset.quoteId,x:Math.max(6,Math.min(e.clientX,innerWidth-218)),y:Math.max(6,Math.min(e.clientY,innerHeight-190))})
  }
  const close=(e:Event)=>{if(!(e.target as Element)?.closest?.('.ss-menu'))set(undefined)}
  const esc=(e:KeyboardEvent)=>{if(e.key==='Escape')set(undefined)}
  document.addEventListener('contextmenu',open,true);document.addEventListener('pointerdown',close);document.addEventListener('keydown',esc)
  return ()=>{document.removeEventListener('contextmenu',open,true);document.removeEventListener('pointerdown',close);document.removeEventListener('keydown',esc)}
 },[])
 useEffect(()=>{
  const registry=(CSS as any).highlights,Paint=(window as any).Highlight
  const target=new URLSearchParams(location.search).get('highlight')
  const root=document.querySelector('.fs-assistant-main')
  if(!root)return
  let frame=0
  function paint(){
   const ranges:Range[]=[]
   for(const i of list){
    const a=i.anchor;if(!a)continue
    const jump=target===i.id&&visited.current!==target
    const el=root!.querySelector('[data-quote-id="'+CSS.escape(a.message)+'"]')
    if(!el&&jump&&attempt.current!==target&&a.turn>0){const toggle=root!.querySelectorAll('.chat-turn')[a.turn-1]?.querySelector<HTMLButtonElement>('.chat-turn-toggle[aria-expanded=false]');if(toggle){attempt.current=i.id;toggle.click()}}
    const r=el&&locate(el,a.quote)
    if(r){ranges.push(r);if(jump){visited.current=i.id;requestAnimationFrame(()=>{const box=r.getBoundingClientRect();el!.scrollIntoView({block:'center'});const sc=el!.closest('.chat-turn')?.parentElement;let v=sc;while(v&&v.scrollHeight<=v.clientHeight)v=v.parentElement;if(v&&box.height)v.scrollTop+=r.getBoundingClientRect().top-v.getBoundingClientRect().top-v.clientHeight/3})}}
   }
   if(registry&&Paint)registry.set('fin-saved',new Paint(...ranges))
  }
  if(!list.length){registry?.delete('fin-saved');return}
  const obs=new MutationObserver(()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(paint)})
  obs.observe(root,{childList:true,subtree:true,characterData:true});paint()
  return ()=>{cancelAnimationFrame(frame);obs.disconnect();registry?.delete('fin-saved')}
 },[list])
 const existing=menu&&list.find(x=>x.anchor?.message===menu.message&&x.anchor.quote===menu.quote)
 async function save(){
  if(!menu)return
  set(undefined)
  try{await assetRequest(workPath(p)+'/highlights','POST',{thread_id:thread,checkpoint_id:checkpoint,message_id:menu.message,quote:menu.quote});refresh();say('已保存到我的高亮')}catch(e){say((e as Error).message+' 请核对原文和已保存内容。')}
 }
 return <>{menu&&<div role="menu" className="ss-menu" style={{left:menu.x,top:menu.y}}>
 <button role="menuitem" onClick={()=>existing?(set(undefined),void clear(existing)):void save()}>{existing?uiText("取消高亮"):uiText("高亮")}</button>
 <button role="menuitem" onClick={()=>{append('> '+menu.quote.replaceAll('\n','\n> ')+'\n\n');set(undefined)}}>{uiText("添加到当前会话")}</button>
 <a role="menuitem" href={link(p,'highlights')} target="_blank" rel="noopener">{uiText("我的高亮 ↗")}</a>
 </div>}{error&&<a className="ss-toast" href={link(p,"highlights")} target="_blank" rel="noopener">{uiText("高亮未同步，打开核对 ↗")}</a>}{note&&<div role="status" className="ss-toast">{note} <button onClick={()=>say('')}>{uiText("关闭")}</button></div>}</>
}
