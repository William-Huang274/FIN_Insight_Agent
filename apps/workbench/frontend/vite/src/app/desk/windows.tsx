import { uiText } from '../../i18n/locale';
import {useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import {useLocation,useNavigate} from 'react-router'
import {ArrowUpRight,ChevronDown,ChevronLeft,ChevronRight,Columns2,FileSearch,Folder,Maximize2,Minimize2,PanelLeft,Plus,Rows2,Settings2,Sparkles,X} from 'lucide-react'
import {link} from '../../api/desk'
import {pref} from '../DeskPane'
import {homeUrl,keyOf,sourceUrl,referencedSource,type Source,type Entry} from './records'
import {kindIcon,labels,Menu,sourceIcon,useDesk,type Icon} from './workspace'

export type SheetWindow={key:string;screen:string;search:string;id:string;source?:Source}
const primary=['home','plan','research','files','track','inbox','templates','record','source','cycle','models']
const legacy:Record<string,[string,Record<string,string>?]>={
  scenarios:['scenarios',{section:'assumptions'}],materials:['files'],archive:['library',{archive:'1'}],fields:['database',{section:'fields'}],quote:['database',{section:'market'}],
  receipts:['database',{archive:'1'}],review:['overview',{section:'review'}],events:['work',{section:'events'}],
  project:['overview',{section:'overview'}],researchRun:['research'],
}
export function address(p:string,screen:string,id?:string){
  if(primary.includes(screen))return homeUrl(p,screen,id)
  if(screen==='database'&&id)return link(p,'database',{ticker:id,section:'entities'})
  const [v,more]=legacy[screen]||[screen]
  return link(p,v,more)
}
export function windowOf(search:string):SheetWindow{
  const q=new URLSearchParams(search),v=q.get('view')||'overview'
  const section=q.get('section')||'',id=q.get('id')||''
  const archive=q.has('archive')||q.has('record')
  if(v==='studio'){
    const screen=primary.includes(section)?section:'home'
    return {key:screen==='record'&&id?id:screen==='source'?'source/'+id:'app/'+screen,screen,search,id}
  }
  const screen=v==='files'||v==='overview'&&q.has('asset')?'materials':
    v==='scenarios'&&(q.has('field')||q.has('register'))?'fields':
    v==='database'&&archive?'receipts':v==='database'&&(section==='fields'||q.has('entry')||q.has('field')||q.has('register'))?'fields':
    v==='database'&&section==='market'?'quote':v==='library'&&archive?'archive':
    v==='work'&&section==='events'?'events':v==='overview'&&(section==='review'||q.has('review'))?'review':
    v==='overview'?'project':v==='research'?'researchRun':v
  return {key:'native/'+screen,screen,search,id}
}
// Restore only the comparison pane on a reload of the same page in this
// browser tab. Do not persist drafts, question text, import actions or files.
const comparisonKeys=new Set(['project','view','section','id','ticker','model','field','revision','layout','archive','v'])
function restorable(p:string,search:string){
  if(!search.startsWith('?')||search.length>1024)return false
  const q=new URLSearchParams(search)
  return q.get('project')===p&&Array.from(q.keys()).every(k=>comparisonKeys.has(k))
}
function previousPane(p:string,search:string):SheetWindow|undefined{
  try{
    const record=JSON.parse(sessionStorage.getItem(pref(p)+'.comparison')||'null')
    if(record?.main===search&&restorable(p,search)&&restorable(p,record.pane)){
      const other=windowOf(record.pane)
      if(other.key!==windowOf(search).key)return other
    }
  }catch{ /* Invalid saved preferences are ignored. */ }
}
export function useWindows(p:string){
  const navigate=useNavigate(),loc=useLocation()
  const active=windowOf(loc.search)
  const [restored]=useState(()=>previousPane(p,loc.search))
  const [items,set]=useState<SheetWindow[]>(()=>restored?[active,restored]:[active])
  const sources=useRef(new Map<string,Source>())
  const [second,split]=useState(restored?.key||''),[stacked,stack]=useState(()=>sessionStorage.getItem(pref(p)+'.stacked')==='1')
  const [ratio,resize]=useState(()=>Math.min(80,Math.max(20,Number(sessionStorage.getItem(pref(p)+'.split'))||50)))
  const [selected,focus]=useState('')
  const anchor=second!==active.key&&items.find(i=>i.key===second)?second:''
  const list=items.some(i=>i.key===active.key)?items.map(i=>i.key===active.key?active:i):[...items,active]
  const comparison=list.find(item=>item.key===anchor)?.search
  useLayoutEffect(()=>{
    const key=pref(p)+'.comparison'
    if(comparison&&restorable(p,comparison)&&restorable(p,active.search))
      sessionStorage.setItem(key,JSON.stringify({main:active.search,pane:comparison}))
    else sessionStorage.removeItem(key)
  },[p,active.search,comparison])
  const visible=anchor?[active.key,anchor]:[active.key]
  const focused=selected===anchor&&anchor?anchor:active.key
  useLayoutEffect(()=>{
    if(!items.some(i=>i.key===active.key&&i.search===active.search)){
      set(old=>old.some(t=>t.key===active.key)?old.map(t=>t.key===active.key?active:t):[...old,active])
    }
    if(selected)focus('')
    if(active.key===second)split('')
  },[loc.search])
  function visit(href:string,replace=false){
    const path=new URL(href,location.origin)
    if(path.origin!==location.origin)return
    if(second&&windowOf(path.search).key===second)split(active.key)
    navigate(path.pathname+path.search,{replace})
  }
  const go=(screen:string,id?:string)=>visit(address(p,screen,id))
  const open=(row:Entry)=>go(row.kind==='folder'?'files':'record',row.id)
  function source(s:Source){
    const id=keyOf(s)
    sources.current.set(id,s)
    go('source',id)
  }
  const pick=(item:SheetWindow)=>{
    if(selected)focus('')
    if(item.search!==active.search)visit('/workspace/projects'+item.search)
  }
  const changeSplit=(key:string,vertical:boolean)=>{
    split(key);stack(vertical);focus('')
    sessionStorage.setItem(pref(p)+'.stacked',vertical?'1':'0')
  }
  function closeTab(key:string){
    const rest=list.filter(t=>t.key!==key)
    if(key===second)split('')
    if(key===active.key){
      const previous=[...rest].reverse().find(t=>t.key!==anchor)||rest.at(-1)
      visit(previous?'/workspace/projects'+previous.search:homeUrl(p),true)
      if(previous?.key===anchor)split('')
    }
    sources.current.delete(key.replace(/^source\//,''))
    set(rest);focus('')
  }
  return {list,visible,active,go,open,source,visit,focus,focused,sources:sources.current,pick,anchor,changeSplit,closeTab,stacked,ratio,
    resize:(n:number)=>{resize(n);sessionStorage.setItem(pref(p)+'.split',String(n))}}
}
export type Windows=ReturnType<typeof useWindows>
export function useTabLabel(windows:Windows){
  const d=useDesk()
  return (tab:SheetWindow):[string,Icon]=>{
    if(tab.screen==='record'){
      const e=d.index.items.find(e=>e.id===tab.id)
      if(e)return [e.title,kindIcon[e.kind]]
    }
    if(tab.screen==='source'){
      const s=windows.sources.get(tab.id)||d.materials.find(m=>keyOf(m)===tab.id)||referencedSource(tab.id,d.index)
      if(s)return [s.kind==='entry'?s.title+' · v'+s.version:s.title,sourceIcon[s.kind]]
      return [uiText("资料原文"),FileSearch]
    }
    return labels[tab.screen]||[uiText("研究工作台"),Folder]
  }
}
export function Divider({value,change,vertical=false,reverse=false,label,min=22,max=78,reset=50}:{value:number;change:(size:number)=>void;vertical?:boolean;reverse?:boolean;label:string;min?:number;max?:number;reset?:number}){
  const set=(n:number)=>change(Math.min(max,Math.max(min,Math.round(n))))
  return <div className={'adk-divider '+(vertical?'adk-horizontal':'adk-vertical')} role="separator" aria-label={label}
    aria-valuenow={value} aria-valuemin={min} aria-valuemax={max} aria-orientation={vertical?'horizontal':'vertical'} title={label+uiText("，双击还原")}
    tabIndex={0} onKeyDown={e=>{
      const delta=({ArrowLeft:-2,ArrowUp:-2,ArrowRight:2,ArrowDown:2} as Record<string,number>)[e.key]
      if(delta){e.preventDefault();set(value+delta*(reverse?-1:1))}
    }}
    onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId)}}
    onPointerMove={e=>{
      if(!e.currentTarget.hasPointerCapture(e.pointerId))return
      const r=e.currentTarget.parentElement!.getBoundingClientRect()
      const size=vertical?(e.clientY-r.top)/r.height:(e.clientX-r.left)/r.width
      set(100*(reverse?1-size:size))
    }}
    onPointerUp={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId)}}
    onDoubleClick={()=>set(reset)}/>
}
export function TabBar({windows:w}:{windows:Windows}){
  const d=useDesk(),describe=useTabLabel(w),ref=useRef<HTMLDivElement>(null)
  useLayoutEffect(()=>{
    const strip=ref.current,btn=strip?.querySelector<HTMLElement>('[aria-selected=true]')
    if(!btn||!strip)return
    const edge=btn.offsetLeft+btn.offsetWidth+32
    if(btn.offsetLeft<strip.scrollLeft)strip.scrollLeft=btn.offsetLeft
    else if(edge>strip.scrollLeft+strip.clientWidth)strip.scrollLeft=edge-strip.clientWidth
  },[w.active.key])
  const close=async(t:SheetWindow)=>{
    try{
      const state=d.pool.cached(t.key)
      if(state?.dirty||state?.saving)await d.pool.at(t.key).flush()
      if(d.pool.cached(t.key)?.dirty)throw Error(uiText("请先保存本次更改。"))
      w.closeTab(t.key)
      d.pool.close(t.key)
      d.noteSelection(t.key,null)
    }catch(e){w.pick(t);d.notify((e as Error).message)}
  }
  return <div className="adk-tabbar">
    <div className="adk-tabstrip" role="tablist" aria-label={uiText("已打开的工作区")} ref={ref} onWheel={e=>{
      if(!e.deltaX&&e.currentTarget.scrollWidth>e.currentTarget.clientWidth)e.currentTarget.scrollLeft+=e.deltaY
    }}>{w.list.map(t=>{
      const [label,Glyph]=describe(t)
      return <div key={t.key} className={'adk-tab'+(t.key===w.active.key?' adk-current':w.anchor===t.key?' adk-reference':'')}>
        <button role="tab" aria-selected={t.key===w.active.key} title={label} onClick={()=>w.pick(t)}>
          <Glyph/><span className="adk-ellipsis">{label}</span></button>
        {(w.list.length>1||t.screen!=='home')&&<button title={(uiText("关闭") + " ")+label} aria-label={(uiText("关闭") + " ")+label} onClick={()=>void close(t)}><X/></button>}
      </div>
    })}</div>
    <button className="adk-btn adk-icon" title={uiText("所有已打开的页面")} onClick={()=>d.modal({mode:'tabs'})}><ChevronDown/></button>
    {!d.ro&&<button className="adk-btn adk-icon" title={uiText("新建")} onClick={()=>d.modal({mode:'create'})}><Plus/></button>}
  </div>
}
const libraryGroups=[['database','fields','quote','receipts'],['library','materials','archive','papers'],['models','scenarios','ongoing','network','memory','work','events','results','review']]
export function DeskHeader({windows:w,compact,collapse,assistant,busy}:{windows:Windows;compact:boolean;collapse:()=>void;assistant:boolean;busy:boolean}){
  const d=useDesk(),describe=useTabLabel(w)
  const destinations=(group:string[])=>group.map(v=>{
    const [title,Glyph]=labels[v]
    return <button key={v} onClick={()=>d.go(v)}><Glyph/>{title}</button>
  })
  const peers=w.list.filter(t=>t.key!==w.active.key)
  const [full,focus]=useState(false)
  useLayoutEffect(()=>{
    if(!full)return
    const cancel=(e:KeyboardEvent)=>{
      if(e.key==='Escape'&&!e.defaultPrevented&&!document.querySelector('dialog[open],.adk-pop[open]'))focus(false)
    }
    window.addEventListener('keydown',cancel)
    return ()=>window.removeEventListener('keydown',cancel)
  },[full])
  const open='/workspace/projects'+w.active.search
  return <header className="adk-header" data-full={full}>
    <button className="adk-btn adk-icon adk-collapse" onClick={collapse} title={compact?uiText("展开左侧导航"):uiText("收起左侧导航")} aria-pressed={compact}>{compact?<PanelLeft/>:<PanelLeft/>}</button>
    <Menu title={uiText("当前项目")} label={<><Folder/><strong className="adk-ellipsis">{d.project.name}</strong><ChevronDown/></>} variant="adk-project">
      <button onClick={()=>d.go('home')}>{uiText("研究首页")}</button>
      {destinations(['project','settings'])}<a href="/workspace/projects">{uiText("切换或新建项目")}</a>
      <hr/><button onClick={()=>d.modal({mode:'preferences'})}><Settings2/>{uiText("整理偏好")}</button>
    </Menu>
    {d.ro&&<small>{uiText("只读")}</small>}
    <div className="adk-headlinks">{destinations(['database','library','models'])}</div>
    <Menu title={uiText("数据与资料")} label={<>{uiText("研究工具")}<ChevronDown/></>}>
      {libraryGroups.map((g,i)=><div key={i} className="adk-menu-group">{destinations(g)}</div>)}
      <hr/>{destinations(['researchRun','highlights'])}<a href="/workspace/assistant" target="_blank" rel="noreferrer">{uiText("自由对话")}<ArrowUpRight/></a>
    </Menu>
    <div className="adk-grow"/>
    <button className="adk-btn adk-icon adk-full" title={full?uiText("退出专注"):uiText("全屏工作台")} aria-pressed={full} onClick={()=>focus(!full)}>
      {full?<Minimize2/>:<Maximize2/>}
    </button>
    <Menu title={uiText("分屏布局")} align="right" variant={w.anchor?'adk-picked':''} label={<>{w.stacked?<Rows2/>:<Columns2/>}<span>{uiText("分屏")}</span><ChevronDown/></>}>
      {w.anchor&&<><button onClick={()=>w.changeSplit('',false)}>{uiText("取消分屏")}</button>
      <button onClick={()=>w.changeSplit(w.anchor,!w.stacked)}>{w.stacked?uiText("改为左右分屏"):uiText("改为上下分屏")}</button><hr/></>}
      <small>{uiText("选择对照页")}</small>
      {peers.map(t=>{
        const [title,Glyph]=describe(t)
        return <div className="adk-peer" key={t.key}>
          <button onClick={()=>w.changeSplit(t.key,false)} title={title}><Glyph/><span className="adk-ellipsis">{title}</span></button>
          <button title={(uiText("左右分屏") + " ")+title} onClick={()=>w.changeSplit(t.key,false)}><Columns2/></button>
          <button title={(uiText("上下分屏") + " ")+title} onClick={()=>w.changeSplit(t.key,true)}><Rows2/></button>
        </div>
      })}
      {!peers.length&&<p>{uiText("先打开另一份文件，或在右侧对照以下内容。")}</p>}
      {['database','files','research'].filter(t=>t!==w.active.screen&&!peers.some(i=>i.screen===t)).map(t=>
        <button key={t} onClick={()=>{w.changeSplit(w.active.key,false);d.go(t)}}><Columns2/>{labels[t][0]}</button>)}
      <hr/><a href={open} target="_blank" rel="noreferrer" aria-label={uiText("在独立窗口打开当前工作")}><ArrowUpRight/>{uiText("独立窗口打开当前页")}</a>
    </Menu>
    <button className={'adk-btn adk-ai-toggle'+(assistant?' adk-picked':'')} aria-pressed={assistant} title={uiText("AI 助手")} onClick={d.assist}><Sparkles/><span>{uiText("AI 助手")}</span>{busy&&<i/>}</button>
  </header>
}
