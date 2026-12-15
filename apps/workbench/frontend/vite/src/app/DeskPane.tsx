import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {Columns2,ExternalLink,Maximize,Minimize,X} from 'lucide-react'
import {link} from '../api/desk'
import {browserOwner} from './IdentityBoundary'
export const pref=(p:string)=>'fin.shelf.'+browserOwner+'.'+p

export function openVisiblePage(e:React.MouseEvent<HTMLAnchorElement>){
 const pane=e.currentTarget.closest('.ss-shelf,.ss-split')?.querySelector<HTMLIFrameElement>('iframe:not([hidden])')
 if(!pane)return
 try{
  const target=new URL(pane.contentWindow!.location.href)
  if(target.origin!==location.origin||!target.pathname.startsWith('/workspace/'))return
  target.searchParams.delete('pane')
  e.currentTarget.href=target.href
 }catch{/* During navigation the original, authorized entry remains available. */}
}
const names:Record<string,string>={library:uiText("知识库"),database:uiText("数据库"),papers:uiText("底稿与记忆"),work:uiText("会话整理"),scenarios:uiText("研究模型"),memory:uiText("记忆"),network:uiText("关系网"),files:uiText("资料与成果"),overview:uiText("概览")}
export function DeskPane({p,current,activeHref=location.href}:{p:string;current:string;activeHref?:string}){
 const key=pref(p)+'.split'
 const saved=sessionStorage.getItem(key)??sessionStorage.getItem(key+'.'+current)??''
 const initial=Object.hasOwn(names,saved)?saved:''
 const [tab,pick]=useState(initial),[pages,set]=useState(initial?[initial]:[]),[wide,expand]=useState(false)

 function choose(t:string){pick(t);sessionStorage.setItem(key,t);if(t&&!pages.includes(t))set(old=>[...old,t]);expand(false)}
 const href=(t:string)=>link(p,t)
 const [stacked,stack]=useState(()=>sessionStorage.getItem(key+'.stack')==='1')
 const [ratio,resize]=useState(()=>{const v=Number(sessionStorage.getItem(key+'.ratio'));return v>=25&&v<=75?v:50})
 const [focus,full]=useState(false)
 useEffect(()=>{
  if(!focus&&!wide)return
  const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented){expand(false);full(false)}}
  window.addEventListener('keydown',escape)
  return ()=>window.removeEventListener('keydown',escape)
 },[focus,wide])
 if(window.self!==window.top)return null
 return <><div className="ss-tools"><button className="desk-focus" aria-pressed={focus} onClick={()=>full(!focus)}><Maximize size={15}/>{focus?uiText("退出专注"):uiText("全屏工作台")}</button><button aria-expanded={!!tab} onClick={()=>choose(tab?'':pages.at(-1)||(current==='database'?'files':'database'))}><Columns2 size={16}/>{tab?uiText("收起分屏"):uiText("分屏")}</button><a aria-label={uiText("在独立窗口打开当前工作")} target="_blank" rel="noopener" href={activeHref}><ExternalLink size={16}/>{uiText("独立窗口")}</a></div>
 <section hidden={!tab} ref={el=>{if(el)el.parentElement?.style.setProperty('--pane-ratio',ratio+'%')}} data-stacked={stacked} className={'ss-split'+(wide?' ss-full':'')} aria-label={uiText("并排工作区")}><header>
 <select aria-label={uiText("并排查看")} value={tab} onChange={e=>choose(e.target.value)}>{Object.entries(names).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
 <strong/><button aria-label={uiText("切换分屏方向")} aria-pressed={stacked} onClick={()=>{stack(!stacked);sessionStorage.setItem(key+'.stack',stacked?'0':'1')}}>{stacked?uiText("左右"):uiText("上下")}</button><label className="studio-ratio">{uiText("比例")}<input aria-label={uiText("调整分屏比例")} type="range" min="25" max="75" value={ratio} onChange={e=>{const next=Number(e.target.value);resize(next);sessionStorage.setItem(key+'.ratio',String(next))}}/></label><a onClick={openVisiblePage} href={tab?href(tab):undefined} aria-label={uiText("独立打开右侧材料")} target="_blank" rel="noopener"><ExternalLink size={16}/></a>
 <button aria-label={wide?uiText("退出全屏"):uiText("全屏右侧")} onClick={()=>expand(!wide)}>{wide?<Minimize/>:<Maximize/>}</button><button aria-label={uiText("收起右侧")} onClick={()=>choose('')}><X/></button></header>
 <nav className="ss-pages">{pages.map(t=><span key={t}><button aria-pressed={tab===t} onClick={()=>choose(t)}>{names[t]}</button><button aria-label={uiText("关闭")+names[t]} onClick={()=>{if(!confirm(uiText("关闭此页签？请先保存其中的编辑。")))return;const next=pages.filter(x=>x!==t);set(next);if(tab===t)choose(next.at(-1)||'')}}>×</button></span>)}</nav>
 {pages.map(t=><iframe key={t} hidden={t!==tab} title={(uiText("并排 ·") + " ")+names[t]} src={href(t)+'&pane=1'}/>)}</section></>
}
