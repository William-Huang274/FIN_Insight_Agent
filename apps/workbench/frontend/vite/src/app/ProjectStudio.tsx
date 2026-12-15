import { uiText } from '../i18n/locale';
import './workspace-type.css'
import {lazy, Suspense, useLayoutEffect, useState, type ReactNode} from 'react'
import {Link, Routes, Route, useLocation, useSearchParams} from 'react-router'
import {ArrowLeft, BookOpen, Database, Files, History, Network, SlidersHorizontal, Folder, ChevronDown} from 'lucide-react'
import {link} from '../api/desk'
import {DeskPane, pref} from './DeskPane'
import {WorkSurfaceVisible} from './WorkDialog'
import {ProjectNavigation} from './ProjectNavigation'
import {useWorkspaceProjects, type WorkspaceProject} from './workspaceProjects'
import {ArchiveTabs} from './ResearchArchive'
import {FinancialFields} from './FinancialFields'
import {ActivityFiles} from './ActivityFiles'
import {ProjectWork} from './ProjectWork'
import {ProjectWorkpapers} from './ProjectWorkpapers'
import {MemoryDesk} from './MemoryDesk'
import {ResearchReview} from './ResearchReview'
import {ResearchDesk} from './ResearchDesk'
import {OngoingResearch} from './OngoingResearch'
import './project-studio.css'
import AnalystDesk from './desk/AnalystDesk'

const StockTape=lazy(()=>import('./StockTape'))
const EntityAnalysis=lazy(()=>import('./EntityAnalysis'))
const Canvas = lazy(()=>import('./PersonalCanvas').then(m=>({default:m.PersonalCanvas})))
const Knowledge = lazy(()=>import('./KnowledgeDesk'))
const Companies = lazy(()=>import('./CompanyWorkspace'))
const Catalog = lazy(()=>import('./ProjectCatalog').then(m=>({default:m.ProjectCatalog})))
const tabs = [
  ['library',uiText("知识库"),BookOpen],['database',uiText("数据库"),Database],['papers',uiText("底稿与记忆"),Files],
  ['scenarios',uiText("模型"),SlidersHorizontal],['network',uiText("关系网"),Network],
] as const
type Tab = typeof tabs[number][0]
const menu:Record<string,string>={overview:uiText("项目概览与复盘"),work:uiText("会话整理"),ongoing:uiText("持续跟踪"),results:uiText("报告与成果"),research:uiText("新建会话"),settings:uiText("项目管理")}
function category(q:URLSearchParams):Tab|'project'{
  const v=q.get('view')
  if(q.has('task'))return 'project'
  if(v==='scenarios'&&(q.has('field')||q.has('register')))return 'database'
  if(v==='memory')return 'papers'
  if(v==='files'||v==='overview'&&q.has('asset'))return 'library'
  if(v==='work'&&q.get('mark')==='recall')return 'papers'
  if(v==='work'||v==='results'||v==='overview'&&(q.has('review')||q.get('section')==='review'))return 'papers'
  if(v==='ongoing')return 'scenarios'
  return tabs.find(([key])=>key===v)?.[0]||'project'
}
type Links=Record<string,string>
function remembered(key:string,p:string):Links{
  try{
    const values=JSON.parse(sessionStorage.getItem(key)||'{}')
    return Object.fromEntries(Object.entries(values).filter(([tab,raw])=>{
      if(typeof raw!=='string'||!raw.startsWith('?'))return false
      const q=new URLSearchParams(raw)
      return q.get('project')===p&&!q.has('scope')&&!q.has('pane')&&category(q)===tab
    })) as Links
  }catch{return {}}
}
function sectionLinks(p:string,entries:[string,string,string?][],active:string){
  return <nav className="studio-sections" aria-label={uiText("当前模块视图")}>{entries.map(([id,label,href])=>
    <Link key={id} aria-current={id===active?'page':undefined} to={href||link(p,id)}>{label}</Link>)}</nav>
}
function Content({project,legacy}:{project:WorkspaceProject;legacy:ReactNode}){
  const [q]=useSearchParams(),p=project.id,ro=!!project.archived
  const v=q.get('view')||'overview',section=q.get('section'),tab=category(q)
  const files=v==='files'||v==='overview'&&q.has('asset')
  const archive=q.has('archive')||q.has('record')
  if(tab==='library')return <>{sectionLinks(p,[['library',uiText("公开原文")],['catalog',uiText("分类浏览"),link(p,'library',{layout:'catalog'})],['files',uiText("项目文件")],['archive',uiText("研究归档"),link(p,'library',{archive:'1'})]],files?'files':archive?'archive':q.get('layout')==='catalog'?'catalog':'library')}
    {files?<Catalog project={project}/>:<ArchiveTabs controlled key={p+v} p={p} docs ro={ro}>
    {q.get('layout')==='catalog'?<Companies materials/>:<Knowledge/>}</ArchiveTabs>}</>
  if(tab==='database')return <>{sectionLinks(p,[['entities',uiText("实体数据"),link(p,'database',{section:'entities'})],['database',uiText("财务字段与公式"),link(p,'database',{section:'fields'})],['archive',uiText("研究取数与计算"),link(p,'database',{archive:'1'})],['market',uiText("市场行情"),link(p,'database',{section:'market'})]],section==='market'?'market':archive?'archive':(section==='fields'||q.has('entry')||q.has('field')||q.has('register')||v==='scenarios')?'database':'entities')}
    {!archive&&v==='database'&&(!section||section==='entities')&&!q.has('entry')&&!q.has('field')&&!q.has('register')?<EntityAnalysis project={p}/>:section==='market'?<StockTape/>:<ArchiveTabs controlled key={p} p={p} docs={false} ro={ro}><FinancialFields p={p} ro={ro} managed/></ArchiveTabs>}</>
  if(tab==='papers')return <>{sectionLinks(p,[['papers',uiText("工作底稿")],['memory',uiText("研究记忆")],['events',uiText("项目动态"),link(p,'work',{section:'events'})],['results',uiText("报告与成果")],['review',uiText("修改与审阅"),link(p,'overview',{section:'review',...(q.get('review')?{review:q.get('review')!}:{})})]],v==='overview'?'review':section==='events'?'events':q.get('mark')==='recall'?'memory':v)}
    <PaperViews key={p} p={p} ro={ro} mode={v==='work'?(section==='events'?'events':q.get('mark')==='recall'?'memory':'work'):v==='memory'&&section==='items'?'manage':v} thread={q.get('sourceThread')||''}/>
    {v==='overview'?<ResearchReview p={p}/>:v==='results'?legacy:null}</>
  if(tab==='scenarios')return <>{sectionLinks(p,[['models',uiText("模型库"),link(p,'studio',{section:'models'})],['scenarios',uiText("假设与试算"),link(p,'scenarios',{section:'assumptions'})],['ongoing',uiText("持续跟踪")]],v)}
    {v==='ongoing'?<OngoingResearch key={q.get('track')+':'+q.get('v')} project={p} archived={ro}/>:<ResearchDesk project={p} view="scenarios" archived={ro}/>}</>
  if(tab==='network'){
    const evidence=q.has('question')||q.has('attach')||q.has('document')||section==='evidence'
    return <>{sectionLinks(p,[['canvas',uiText("个人画布"),link(p,'network')],['evidence',uiText("跟踪问题与证据"),link(p,'network',{section:'evidence'})]],evidence?'evidence':'canvas')}
      {evidence?<ResearchDesk project={p} view="network" archived={ro}/>:<Canvas p={p} ro={ro}/>}</>
  }
  return <>{legacy}</>
}

type StudioProps={project:WorkspaceProject;legacy:ReactNode}
export function ProjectStudio({project,legacy}:StudioProps){
  const [params]=useSearchParams()
  if(params.has('pane')||window.self!==window.top||params.has('classic'))return <PreviousStudio project={project} legacy={legacy}/>
  return <AnalystDesk key={project.id} project={project} native={(search,visible)=>
    <WorkSurfaceVisible.Provider value={visible}><Routes location={{pathname:'/workspace/projects',search}}>
      <Route path="*" element={<Suspense fallback={<p role="status">{uiText("正在打开材料…")}</p>}><Content project={project} legacy={legacy}/></Suspense>}/>
    </Routes></WorkSurfaceVisible.Provider>}/>
}
function PreviousStudio({project,legacy}:StudioProps){
  const p=project.id,loc=useLocation(),projects=useWorkspaceProjects(),key=pref(p)+'.studio'
  const [paths,setPaths]=useState(()=>remembered(key,p))
  const request=new URLSearchParams(loc.search),embedded=window.self!==window.top
  const landing=request.get('view')==='studio'||!request.has('view')&&Array.from(request.keys()).every(k=>['project','view','pane'].includes(k))
  const last=sessionStorage.getItem(key+'.last')
  const fallback=last&&tabs.some(([id])=>id===last)?last:'library'
  const search=landing?(paths[fallback]||'?'+new URLSearchParams({project:p,view:fallback})):loc.search
  const q=new URLSearchParams(search),active=category(q)
  const [visited,visit]=useState<Links>({})
  useLayoutEffect(()=>{
    visit(old=>old[active]===search?old:{...old,[active]:search})
    if(embedded||active==='project')return
    sessionStorage.setItem(key+'.last',active)
    setPaths(old=>{if(old[active]===search)return old
      const next={...old,[active]:search};sessionStorage.setItem(key,JSON.stringify(next));return next})
  },[search,active,key,embedded])
  const thread=sessionStorage.getItem(pref(p)+'.recentThread')
  const activeHref='/workspace/projects'+search
  return <div className="fs-workspace pw-shell studio-shell"><ProjectNavigation project={project} projects={projects.index.projects} view={active}/>
    <main className="studio-main">
    {!embedded&&<><header className="studio-head"><div><a href="/workspace/projects">{project.name}</a><span>/</span><h1>{uiText("研究工作台")}</h1></div>
      {thread&&<a href={'/workspace/assistant?thread='+encodeURIComponent(thread)}><ArrowLeft size={15}/>{uiText("返回会话")}</a>}
      <details className="studio-menu"><summary><Folder size={16}/>{uiText("项目")}<ChevronDown size={14}/></summary><div>
        {Object.entries(menu).map(([v,title])=><a key={v} href={v==='overview'?link(p,'overview',{section:'overview'}):link(p,v)}>{title}</a>)}</div></details></header>
      <nav className="studio-tabs" aria-label={uiText("研究工作台")}>{tabs.map(([id,title,Icon])=><a key={id}
        aria-current={active===id?'page':undefined} href={paths[id]?'/workspace/projects'+paths[id]:link(p,id)}><Icon size={17}/>{title}</a>)}</nav></>}
    {Object.entries({...visited,[active]:search}).map(([id,path])=><section className="studio-page" hidden={id!==active} key={id} aria-label={tabs.find(([name])=>name===id)?.[1]||uiText("项目管理与研究")}>
      <WorkSurfaceVisible.Provider value={id===active}><Routes location={{pathname:'/workspace/projects',search:path}}><Route path="*" element={<Suspense fallback={<p role="status">{uiText("正在打开材料…")}</p>}><Content project={project} legacy={legacy}/></Suspense>}/></Routes></WorkSurfaceVisible.Provider>
    </section>)}</main>
    {!embedded&&<DeskPane p={p} current={active} activeHref={activeHref}/>}</div>
}
function PaperViews({p,mode,ro,thread}:{p:string;mode:string;ro:boolean;thread:string}){
 const [seen,remember]=useState<string[]>([])
 useLayoutEffect(()=>{if(!seen.includes(mode))remember([...seen,mode])},[mode,seen])
 return <>
 {(mode==='papers'||seen.includes('papers'))&&<div hidden={mode!=='papers'}><ProjectWorkpapers project={p} ro={ro}/></div>}
 {(['memory','manage'].includes(mode)||seen.includes('memory')||seen.includes('manage'))&&<div hidden={!['memory','manage'].includes(mode)}><MemoryDesk p={p} ro={ro} thread={thread} manage={mode==='manage'}/></div>}
 {(mode==='events'||seen.includes('events'))&&<div hidden={mode!=='events'}><ActivityFiles project={p}/></div>}
 {mode==='work'&&<ProjectWork project={p} archived={ro}/>}
 </>
}
