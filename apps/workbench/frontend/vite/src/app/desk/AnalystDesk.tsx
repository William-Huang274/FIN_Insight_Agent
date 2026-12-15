import { uiText } from '../../i18n/locale';
import {Component,lazy,memo,Suspense,useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState,type CSSProperties,type ReactNode} from 'react'
import {AlertCircle,GripVertical,LoaderCircle,X} from 'lucide-react'
import {ProjectNavigation} from '../ProjectNavigation'
import {useWorkspaceProjects,type WorkspaceProject} from '../workspaceProjects'
import {browserOwner} from '../IdentityBoundary'
import {pref} from '../DeskPane'
import {DeskContext,Empty,Modal,useDesk,WithDirectory,type DeskState,type Focus,type ModalState} from './workspace'
import {useLibrary} from './useLibrary'
import {homeUrl,keyOf,referencedSource,types,type Entry,type Source} from './records'
import {DeskHeader,Divider,TabBar,useTabLabel,useWindows,type SheetWindow,type Windows} from './windows'
import {FilesPage,Plan,ResearchPage,Tracking} from './Directory'
import {Home,Templates} from './Overview'
import {RecordPage} from './RecordPage'
import {restoredTask} from './assistance'
import './desk.css'
import './desk-content.css'
import './desk-panels.css'

const ModelStudio=lazy(()=>import('./ModelStudio'))
const Modals=lazy(()=>import('./Dialogs'))
const ResearchCycle=lazy(()=>import('./ResearchCycle'))
const Partner=lazy(()=>import('./Partner'))
const SourcePage=lazy(()=>import('./SourcePage'))
type Render=(search:string,visible:boolean)=>ReactNode
class SafeWindow extends Component<{children:ReactNode},{failed:boolean}>{
  state={failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  componentDidCatch(error:Error){console.error('Workspace editor error',error.name)}
  render(){return this.state.failed?<Empty action={<button className="adk-btn adk-border" onClick={()=>this.setState({failed:false})}>{uiText("重新打开")}</button>}>{uiText("当前区域无法显示，其他页面仍可继续使用。")}</Empty>:this.props.children}
}
function Page({tab,source,native,visible}:{tab:SheetWindow;source?:Source;native:Render;visible:boolean}){
  const d=useDesk()
  const q=new URLSearchParams(tab.search)
  if(tab.key.startsWith('native/'))return <div className="fs-workspace pw-shell studio-shell adk-native"><section className="studio-page">
    {native(tab.search,visible)}
  </section></div>
  switch(tab.screen){
    case 'models':return <ModelStudio key={tab.id} review={tab.id==='trials'}/>
    case 'cycle':return <ResearchCycle key={d.p+tab.id} id={tab.id} visible={visible}/>
    case 'research':return <ResearchPage/>
    case 'plan':return <Plan/>
    case 'track':return <Tracking key={tab.id} drill={tab.id}/>
    case 'inbox':return <ResearchPage inbox/>
    case 'record':return <RecordPage id={tab.id}/>
    case 'files':return <FilesPage key={tab.search} startFolder={tab.id} scope={q.get('filter')||''}/>
    case 'templates':return <Templates/>
    case 'source':{
      const item=source||d.materials.find(m=>keyOf(m)===tab.id)||referencedSource(tab.id,d.index)
      return item?<SourcePage source={item}/>:<Empty>{d.pending?uiText("正在核对资料…"):uiText("这一版本不在当前目录，请回到原件检查权限或版本。")}</Empty>
    }
    default:return <Home/>
  }
}
// An inactive document must stay mounted (undo, selection, pending save), but a
// tab change or a drag outside it need not render the whole document. Allow
// data and permission changes through. Native pages have their own lifetimes.
type PaneProps={name:string;desk:DeskState;tab:SheetWindow;source?:Source;native:Render;visible:boolean}
const Pane=memo(function Pane({name,desk,...props}:PaneProps){
  return <DeskContext.Provider value={desk}>
    <SafeWindow><Suspense fallback={<Empty>{uiText("正在打开")}{name}…</Empty>}><Page {...props}/></Suspense></SafeWindow>
  </DeskContext.Provider>
},(a,b)=>{
  if(a.visible||b.visible||b.tab.key.startsWith('native/'))return false
  const x=a.desk,y=b.desk
  return a.tab.search===b.tab.search&&a.source===b.source&&x.project===y.project&&x.pool===y.pool
    &&x.ro===y.ro&&x.locked===y.locked&&x.index===y.index&&x.indexed===y.indexed
    &&x.materials===y.materials&&x.prefs===y.prefs&&x.pending===y.pending&&x.problem===y.problem
})
function WindowsView({windows:w,native}:{windows:Windows;native:Render}){
  const desk=useDesk(),describe=useTabLabel(w)
  const second=w.list.find(t=>t.key===w.anchor)
  const visible=w.visible
  return <div className={'adk-panels'+(second?w.stacked?' adk-split-y':' adk-split-x':'')} style={{'--ratio':w.ratio+'%'} as CSSProperties}>
    {w.list.map(t=>{
      const show=visible.includes(t.key),[name,Glyph]=describe(t)
      const focus=show&&second&&w.focused!==t.key?()=>w.focus(t.key):undefined
      return <section key={t.key} className={'adk-window'+(t.key===w.anchor?' adk-second':' adk-first')} role="tabpanel" aria-label={name}
        data-focused={w.focused===t.key} hidden={!show} onFocusCapture={focus} onPointerDownCapture={focus}>
        {show&&second&&<header className="adk-minihead"><Glyph/><span className="adk-ellipsis">{name}</span>
          <div className="adk-grow"/><button title={(uiText("单独查看") + " ")+name} className="adk-btn adk-icon" onClick={()=>{
            if(t.key===w.anchor)w.visit('/workspace/projects'+t.search)
            w.changeSplit('',false)
          }}><X/></button></header>}
        <Pane name={name} desk={desk} tab={t} visible={show} native={native} source={w.sources.get(t.id)}/>
      </section>
    })}
    {second&&<Divider value={w.ratio} change={w.resize} vertical={w.stacked} min={20} max={80} label={uiText("调整工作区比例")}/>}
  </div>
}
function TabList({windows:w,close}:{windows:Windows;close:()=>void}){
  const describe=useTabLabel(w)
  return <Modal title={uiText("已打开的页面")} onClose={close}><div className="adk-form-body">
    {w.list.map(t=>{
      const [label,Glyph]=describe(t)
      return <button key={t.key} className="adk-line" aria-pressed={w.active.key===t.key} onClick={()=>{w.pick(t);close()}}>
        <Glyph/><span className="adk-ellipsis">{label}</span></button>
    })}
  </div></Modal>
}
export default function AnalystDesk({project,native}:{project:WorkspaceProject;native:Render}){
  const p=project.id,ro=!!project.archived,key=pref(p)+'.analyst'
  const projects=useWorkspaceProjects()
  const w=useWindows(p)
  const [notice,message]=useState(''),clock=useRef<number|undefined>(undefined)
  const notify=useCallback((value:string)=>{
    message(value);window.clearTimeout(clock.current);clock.current=window.setTimeout(()=>message(''),5500)
  },[])
  const [dialog,modal]=useState<ModalState|null>(null)
  const [compact,collapse]=useState(()=>sessionStorage.getItem(key+'.compact')==='1')
  const [side,reveal]=useState(false),[mounted,mount]=useState(()=>!!restoredTask(pref(p)+'.partner.task')),[running,mark]=useState(false)
  // Direct links into the existing reader and model pages need only their own metadata.
  // Warm the shared directory once when the first workspace consumer opens.
  const requestedLibrary=useRef(false)
  const [lookup,warm]=useState(false)
  const needsLibrary=lookup||!!dialog||mounted||w.list.some(t=>!t.key.startsWith('native/')||t.screen==='database'||t.screen==='events')
  useLayoutEffect(()=>{if(needsLibrary)requestedLibrary.current=true},[needsLibrary])
  const data=useLibrary(p,ro,notify,w.open,needsLibrary||requestedLibrary.current)
  const [width,resize]=useState(()=>Math.min(65,Math.max(23,Number(sessionStorage.getItem(key+'.side'))||33)))
  const selections=useRef(new Map<string,Focus>()),last=useRef(0)
  const [requested,send]=useState<Focus>()
  const showAssistant=()=>{mount(true);reveal(true)}
  const selection:DeskState['noteSelection']=(id,s)=>{
    if(s)selections.current.set(id,{id,selection:s,epoch:++last.current})
    else selections.current.delete(id)
  }
  const ask:DeskState['ask']=(entry,s)=>{
    const id=entry?.id||w.focused
    selection(id,s)
    send(selections.current.get(id))
    showAssistant()
  }
  const current=()=>data.pool.cached(w.focused)?.file||data.entries.find(r=>r.id===w.focused)
  const desk:DeskState={project,...data,captions:w.list.map(t=>t.screen),modal,notify,go:w.go,open:w.open,source:w.source,
    warmLibrary:()=>warm(true),
    show:start=>modal({mode:'new',start:{...start,id:start.id||crypto.randomUUID()}}),
    ask,noteSelection:selection,latestSelection:()=>selections.current.get(w.focused),
    compare:(row,source)=>{
      const other='source/'+keyOf(source)
      w.open(row)
      w.changeSplit(other,false)
    },
    active:w.focused,visible:w.visible,current,assist:()=>{if(side)reveal(false);else showAssistant()},
    browse:(kind,folder)=>w.visit(homeUrl(p,'files',folder)+(kind?'&filter='+kind:'')),
  }
  useLayoutEffect(()=>{
    if(!ro)localStorage.setItem('fin.analyst.'+browserOwner+'.project',p)
    const keydown=(e:KeyboardEvent)=>{
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){
        e.preventDefault();modal({mode:'find'})
      }
    }
    window.addEventListener('keydown',keydown)
    return ()=>{window.removeEventListener('keydown',keydown);window.clearTimeout(clock.current)}
  },[p,ro])
  if(data.locked)return <div className="adk"><Empty action={<a href="/workspace/projects">{uiText("返回项目")}</a>}>{data.problem||uiText("当前项目不可用。")}</Empty></div>
  const expanded=()=>{sessionStorage.setItem(key+'.compact',compact?'0':'1');collapse(!compact)}
  return <DeskContext.Provider value={desk}>
    <ProjectNavigation project={project} projects={projects.index.projects} view={w.active.screen}/>
    <main className={'adk adk-shell'+(compact?' adk-compact':'')} aria-label={uiText("研究工作台")}>
      <DeskHeader windows={w} compact={compact} collapse={expanded} assistant={side} busy={running}/>
      {data.problem&&<div role="status" className="adk-problem"><AlertCircle/>{data.problem}<button className="adk-btn adk-border" disabled={data.pending} onClick={()=>data.refresh(true)}>{uiText("重新读取")}</button></div>}
      <div className={'adk-workbench'+(side?' adk-ai-open':'')} style={{'--side':width+'%'} as CSSProperties}>
        <div className="adk-window-stack">
          <TabBar windows={w}/>
          <WindowsView windows={w} native={native}/>
        </div>
        {side&&<Divider reverse min={22} max={65} reset={33} label={uiText("调整助手宽度")} value={width} change={n=>{resize(n);sessionStorage.setItem(key+'.side',String(n))}}/>}
        {mounted&&<aside hidden={!side} aria-label={uiText("研究助手")} className="adk-assistant">
          <SafeWindow><Suspense fallback={<Empty>{uiText("正在打开研究助手…")}</Empty>}>
            <Partner focus={requested} onBusy={mark} visible={side} close={()=>reveal(false)}/>
          </Suspense></SafeWindow>
        </aside>}
      </div>
      {data.pending&&<span className="adk-loading" role="status" aria-label={uiText("正在核对项目目录")}/>}
      {dialog?.mode==='tabs'?<TabList windows={w} close={()=>modal(null)}/>:dialog?<Suspense fallback={null}><WithDirectory close={()=>modal(null)}><Modals state={dialog}/></WithDirectory></Suspense>:null}
      {notice&&<div className="adk-toast" role="status">{notice}<button className="adk-btn adk-icon" onClick={()=>message('')}><X/></button></div>}
    </main>
  </DeskContext.Provider>
}
