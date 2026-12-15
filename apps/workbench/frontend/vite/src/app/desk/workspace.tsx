import { uiText } from '../../i18n/locale';
import {createContext,useContext,useEffect,useLayoutEffect,useRef,type ReactNode,type ComponentType} from 'react'
import {Activity,Archive,BarChart3,BookOpen,BookmarkCheck,BriefcaseBusiness,CalendarCheck2,ChartNoAxesCombined,Check,ChevronRight,CircleHelp,Database,FileChartColumn,FileSpreadsheet,FileText,Files,Folder,History,House,Layers3,Library,MessagesSquare,Network,NotebookPen,PanelTop,PanelsTopLeft,Presentation,Search,Settings2,SlidersHorizontal,Target,X} from 'lucide-react'
import type {WorkspaceProject} from '../workspaceProjects'
import type {Content,Selection,Figure} from './EditorBridge'
import {keyOf,sourceNames,type Entry,type Kind,type Material,type Change,type Option,type Source,type Start,type Index} from './records'
import type {WorkEvent} from '../../api/projectWork'
import type {Buffers} from './buffers'

export type Icon=typeof House
export const kindIcon:Record<Kind,Icon>={subject:Layers3,work:BriefcaseBusiness,claim:BookmarkCheck,forecast:Target,document:FileText,sheet:FileSpreadsheet,deck:Presentation,figure:BarChart3,folder:Folder,settings:Settings2}
export const sourceIcon:Record<Source['kind'],Icon>={model:SlidersHorizontal,thread:MessagesSquare,question:CircleHelp,entry:History,item:NotebookPen,document:FileText,sec:Database,web:BookOpen,archive:Archive,receipt:FileChartColumn,field:Database,disclosure:BookOpen}
export const labels:Record<string,[string,Icon]>={
  cycle:[uiText("深度研究"),BookOpen],
  home:[uiText("研究首页"),House],research:[uiText("研究对象"),Layers3],plan:[uiText("工作计划"),BriefcaseBusiness],files:[uiText("文件与成果"),Files],
  track:[uiText("跟踪与复盘"),CalendarCheck2],inbox:[uiText("待整理"),Archive],templates:[uiText("模板"),PanelsTopLeft],
  library:[uiText("知识库"),BookOpen],materials:[uiText("项目资料"),Library],database:[uiText("实体数据"),Database],fields:[uiText("字段与公式"),Database],
  quote:[uiText("市场行情"),ChartNoAxesCombined],archive:[uiText("研究归档"),Archive],receipts:[uiText("取数与计算"),FileChartColumn],papers:[uiText("工作底稿"),Files],
  models:[uiText("模型"),FileSpreadsheet],scenarios:[uiText("假设与试算"),SlidersHorizontal],ongoing:[uiText("持续跟踪"),History],memory:[uiText("研究记忆"),History],events:[uiText("项目动态"),Activity],
  highlights:[uiText("我的高亮"),NotebookPen],network:[uiText("关系网"),Network],results:[uiText("研究报告"),FileChartColumn],review:[uiText("修改与审阅"),NotebookPen],
  work:[uiText("会话整理"),MessagesSquare],researchRun:[uiText("个人研究"),Search],settings:[uiText("项目管理"),Settings2],project:[uiText("项目概览"),PanelTop],
}
export type Focus={id:string; selection:Selection; epoch:number}
export type ModalState={mode:'new';start:Start}|{mode:'edit'|'about'|'subjectSources'|'review'|'versions'|'publish';row:Entry}|{mode:'find'|'preferences'|'create'|'tabs'}
export type DeskState={
  project:WorkspaceProject; p:string; ro:boolean
  warmLibrary:()=>void
  index:Index; indexed:boolean; sourcesReady:boolean; workEvents?:WorkEvent[]; entries:Entry[]; materials:Material[]; prefs:Option; pool:Buffers; captions:string[]
  problem:string; pending:boolean; locked:boolean; refresh:(full?:boolean)=>void
  modal:(m:ModalState|null)=>void; notify:(msg:string)=>void
  go:(section:string,id?:string)=>void; open:(r:Entry)=>void; source:(s:Source)=>void
  show:(s:Start)=>void; create:(s:Start,open?:boolean)=>Promise<Entry>
  write:(c:Change)=>Promise<Entry>; configure:(v:Partial<Option>)=>Promise<void>
  archive:(e:Entry,flag:boolean)=>Promise<void>; pin:(e:Entry)=>Promise<void>
  published:(id:string,s:Index['shared'][string])=>void
  ask:(entry:Entry|undefined,s:Selection)=>void
  noteSelection:(id:string,s:Selection|null)=>void; latestSelection:()=>Focus|undefined
  compare:(e:Entry,source:Source)=>void
  active:string; visible:string[]; assist:()=>void; figure:(f:Figure,id:string)=>Promise<void>
  current:()=>Entry|undefined; browse:(kind?:Kind,ext?:string)=>void
}
export const DeskContext=createContext<DeskState|null>(null)
export function useDesk(){
  const d=useContext(DeskContext)
  if(!d)throw Error('Missing analyst context')
  return d
}
export const useOptionalDesk=()=>useContext(DeskContext)
export function Modal({title,onClose,children,wide=false,block=false}:{title:string;onClose:()=>void;children:ReactNode;wide?:boolean;block?:boolean}){
  const ref=useRef<HTMLDialogElement>(null)
  useLayoutEffect(()=>{
    const dlg=ref.current!
    dlg.showModal()
    dlg.querySelector<HTMLElement>('[data-focus]')?.focus()
    return ()=>dlg.close()
  },[])
  return <dialog aria-label={title} ref={ref} className={'adk adk-dialog'+(wide?' adk-wide':'')} onCancel={e=>{e.preventDefault();if(!block)onClose()}}>
    <header className="adk-dialog-head"><strong>{title}</strong><button type="button" disabled={block} className="adk-btn adk-icon" aria-label={uiText("关闭窗口")} onClick={onClose}><X/></button></header>
    {children}
  </dialog>
}
// Selection dialogs initialise their own editable ordering once. Only mount those
// controls when the first complete directory is available. Never reset a selection
// on a later refresh, and never hold up an independent editor or its save.
export function WithDirectory({children,close}:{children:ReactNode;close:()=>void}){
  const d=useDesk()
  if(d.indexed)return <>{children}</>
  const failed=!d.pending&&!!d.problem
  return <Modal title={uiText("项目目录")} onClose={close}>
    <div className="adk-form-body"><p role="status">{failed?d.problem:uiText("正在核对项目关联和版本…")}</p></div>
    <footer><button className="adk-btn adk-border" onClick={close}>{uiText("取消")}</button>
      {failed&&<button className="adk-btn adk-primary" onClick={()=>d.refresh()}>{uiText("重试读取目录")}</button>}</footer>
  </Modal>
}
export function Menu({label,title,children,align='left',variant=''}:{label:ReactNode;title:string;children:ReactNode;align?:'left'|'right';variant?:string}){
  const ref=useRef<HTMLDetailsElement>(null)
  useEffect(()=>{
    function close(e:Event){if(!ref.current?.contains(e.target as Node))ref.current?.removeAttribute('open')}
    window.addEventListener('pointerdown',close)
    window.addEventListener('focusin',close)
    return ()=>{window.removeEventListener('pointerdown',close);window.removeEventListener('focusin',close)}
  },[])
  return <details className="adk-pop" ref={ref} onKeyDown={e=>{if(e.key==='Escape'){ref.current?.removeAttribute('open');ref.current?.querySelector('summary')?.focus()}}}>
    <summary title={title} aria-label={title} className={'adk-btn '+variant}>{label}</summary>
    <div className={'adk-menu adk-'+align} onClick={e=>{if((e.target as Element).closest('a,button'))ref.current?.removeAttribute('open')}}>{children}</div>
  </details>
}
export function Empty({children,action,icon:Glyph=Folder}:{children:ReactNode;action?:ReactNode;icon?:Icon}){
  return <div className="adk-empty"><Glyph size={24}/><span>{children}</span>{action}</div>
}
export function SearchBox({value,onChange,label}:{value:string;onChange:(t:string)=>void;label:string}){
  return <label className="adk-search"><Search size={15}/><input type="search" value={value} aria-label={label} placeholder={label} onChange={e=>onChange(e.currentTarget.value)}/></label>
}
export function SourceButton({s,onRemove}:{s:Source;onRemove?:()=>void}){
  const {source}=useDesk(),Icon=sourceIcon[s.kind]
  return <div className="adk-linkrow"><button type="button" className="adk-line" onClick={()=>source(s)} title={s.kind==='web'?[s.title,s.locator,s.url].filter(Boolean).join(' · '):s.title}>
    <Icon/><span className="adk-ellipsis">{s.title}</span><small>{s.kind==='web'&&s.period&&s.period+' · '}{sourceNames[s.kind]}{s.version&&/^\d+$/.test(s.version)?' v'+s.version:''}</small><ChevronRight/>
  </button>{onRemove&&<button type="button" className="adk-btn adk-icon" aria-label={(uiText("解除关联") + " ")+s.title} onClick={onRemove}><X/></button>}</div>
}
export function Field({label,children,small}:{label:string;children:ReactNode;small?:string}){
  return <label className="adk-field"><span>{label}{small&&<small>{small}</small>}</span>{children}</label>
}
export function Filter({items,value,onChange,label}:{items:[string,string,number?][];value:string;onChange:(s:string)=>void;label:string}){
  return <div className="adk-filter" role="group" aria-label={label}>{items.map(([k,title,n])=><button key={k} type="button" className="adk-btn" onClick={()=>onChange(k)} aria-pressed={value===k}>{title}{n!=null&&<small>{n}</small>}</button>)}</div>
}
export function PickButton({title,active,icon:Glyph,onPick,hint}:{title:string;active:boolean;icon:Icon;onPick:()=>void;hint?:string}){
  return <button type="button" title={title} className="adk-line" aria-pressed={active} onClick={onPick}>
    <Glyph/><span className="adk-ellipsis">{title}</span>{hint&&<small>{hint}</small>}{active&&<Check/>}
  </button>
}
export function Note({value,onChange,label,placeholder,rows=4,max=2400}:{value:string;onChange:(v:string)=>void;label:string;placeholder?:string;rows?:number;max?:number}){
  return <textarea className="adk-input" aria-label={label} rows={rows} value={value} placeholder={placeholder} maxLength={max} onChange={e=>onChange(e.currentTarget.value)}/>
}
