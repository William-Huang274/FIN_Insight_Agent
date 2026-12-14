import {browserOwner} from './IdentityBoundary';
import {House,FileSpreadsheet,Layers3,BriefcaseBusiness,CalendarCheck2,FolderOpenDot} from 'lucide-react';
import {Highlighter} from 'lucide-react';
import {ProjectThreads} from './ProjectThreads';
import {Search,SquarePen,PanelsTopLeft,ChevronDown} from 'lucide-react';
import './stream-layout.css';
import './session-shelf.css';
import {AccessLink,useModelAccess} from './ModelAccessContext';
import {accountsOf,hasFunds} from '../api/modelAccess';
import {money} from '../api/modelDisplay';
import {accountLabel,useIdentity} from './IdentityBoundary';
import {Cable,WalletCards,CircleUserRound,History,ChartNoAxesCombined,Library,BookOpen,Database,FileSearch,Files,FolderOpen,Layers,ListTodo,Settings,MessageSquare,Workflow} from 'lucide-react';
import type {WorkspaceProject} from './workspaceProjects';
import {createContext,useContext,useLayoutEffect,useState} from 'react';
import {useNavigate,useLocation} from 'react-router';
import {useWorkspaceProjects} from './workspaceProjects';
import './project-workspace.css';
import './fin-navigation.css';

function BalanceHint(){
  const {account:{busy,error,data}}=useModelAccess();
  const items=data?.items||[],first=items[0];
  const rows=first?accountsOf(first).filter(hasFunds):[];
  const shared=rows.length&&items.every(g=>{
    const other=accountsOf(g).filter(hasFunds);
    return other.length===rows.length&&rows.every(a=>other.some(b=>b.provider===a.provider&&b.pool_id===a.pool_id&&b.currency===a.currency&&b.available_micros===a.available_micros));
  });
  const hint=busy&&!data?'同步中…':error?'同步失败':data?.partial?'部分已同步':shared?'本人可用 '+rows.map(a=>money(a.available_micros,a.currency)).join(' · '):
    items.length?items.length+' 个资助项目':'';
  return hint?<span className="ma-nav-amount">{hint}</span>:null;
}

export const projectUrl=(id:string,view='overview',scope?:string)=>`/workspace/projects?${new URLSearchParams({project:id,view,...(scope?{scope}:{})})}`;
type Navigation = {project?:WorkspaceProject;projects:WorkspaceProject[];view?:string;global?:string;scope?:'organization'};
export const NavigationContext=createContext<(value:Partial<Navigation>)=>void>(()=>{});
// The page supplies project context. The same navigation stays mounted across routes.
export function ProjectNavigation({project,view,scope}:Navigation) {
  const publish=useContext(NavigationContext);
  const id=project?.id,name=project?.name;
  useLayoutEffect(()=>{
    publish({project:id?{id,name:name||id}:undefined,view,scope});
    return ()=>publish({});
  },[publish,id,name,view,scope]);
  return null;
}

const sections=[
  {id:'markets',href:'/workspace/markets',title:'市场行情',Icon:ChartNoAxesCombined},
  {id:'knowledge',href:'/workspace/assets?view=library',title:'知识库',Icon:Library},
  {id:'database',href:'/workspace/assets?view=financial-data',title:'财务数据库',Icon:Database},
  {id:'projects',href:'/workspace/projects',title:'所有项目',Icon:FolderOpen},
  {id:'personal',href:'/workspace/session?view=new',title:'新建个人研究',Icon:FileSearch},
  {id:'todo',href:'/workspace/session?view=all',title:'我的研究',Icon:ListTodo},
  {id:'assets',href:'/workspace/assets?view=files',title:'资料库',Icon:Files},
];
const secondary=[
  {id:'assistant',href:'/workspace/assistant',title:'通用对话',Icon:MessageSquare},
  {id:'models',href:'/workspace/session?view=models',title:'模型与额度',Icon:WalletCards},
  {id:'studio',href:'/workspace/session?view=studio',title:'研究配置',Icon:Workflow},
  {id:'preferences',href:'/workspace/session?view=preferences',title:'外观与偏好',Icon:Settings},
];
export function NavigationRail({project,view='overview',scope}:Partial<Navigation>){
  const identity=useIdentity();
  const {pathname,search}=useLocation();
  const navigate=useNavigate();
  const {projects,assignments}=useWorkspaceProjects().index;
  const params=new URLSearchParams(search);
  const page=params.get('view')||(!params.has('thread')?'new':null);
  const global=pathname==='/workspace/assets'
    ? ['financial-data','company-data','financial-history'].includes(page||'')?'database'
      : ['library','companies','institutions','policy'].includes(page||'')?'knowledge':'assets'
    : pathname==='/workspace/markets'?'markets':pathname==='/workspace/projects'?'projects'
    : pathname==='/workspace/assistant'?'assistant'
    : ['preferences','studio','models'].includes(page||'')?page:page==='new'||page==='home'?'personal':'todo';
  const title=project?.name||(global==='assets'&&page==='reports'?'研究报告':
    [...sections,...secondary].find(item=>item.id===global)?.title);
  useLayoutEffect(()=>{document.title=title?title+' · FinSight':'FinSight';},[title]);
  const [expanded,setExpanded]=useState(false);
  useLayoutEffect(()=>setExpanded(false),[pathname,search]);
  const [folder,fold]=useState<string|undefined>(),[query,find]=useState('');
  // A conversation's authorized directory is already known while the body is loading.
  // Retain that rail across same-project routes without granting access to the body.
  const assigned=pathname==='/workspace/assistant'?assignments[params.get('thread')||'']:
    pathname==='/workspace/projects'&&!params.has('scope')?params.get('project'):undefined;
  const personal=scope!=='organization'?(assigned?projects.find(p=>p.id===assigned):project):undefined;
  const pid=personal?.id||'';
  useLayoutEffect(()=>{fold(undefined);find('');},[pid,scope]);
  useLayoutEffect(()=>{if(window.self!==window.top&&params.has('pane'))document.documentElement.classList.add('ss-embedded')},[search]);
  useLayoutEffect(()=>{
    const thread=new URLSearchParams(search).get('thread')
    if(pid&&pathname==='/workspace/assistant'&&thread&&window.self===window.top)
      sessionStorage.setItem('fin.shelf.'+browserOwner+'.'+pid+'.recentThread',thread)
  },[pid,pathname,search])
  const recent=[...projects].sort((a,b)=>Number(b.id===pid)-Number(a.id===pid));
  const analyst=pid&&pathname==='/workspace/projects'&&!params.has('classic')&&!params.has('pane')&&!params.has('scope')&&page!=='highlights'
  const org=scope==='organization'&&project;
  return <aside className="pw-sidebar rd-rail" data-expanded={expanded}>
    <button className="pw-mobile-menu" aria-expanded={expanded} aria-label="展开或收起工作空间导航" onClick={()=>setExpanded(v=>!v)}>{expanded?'收起导航':'项目与会话'}</button>
    <a className="fs-brand" href="/workspace/projects?view=studio"><Layers size={21}/><strong>FinSight</strong></a>
    {analyst?<nav className="rd-analyst" aria-label="工作空间导航">
      {([['home','研究首页',House],['plan','工作计划',BriefcaseBusiness],['research','我的研究',Layers3],['models','模型库',FileSpreadsheet],['track','跟踪与复盘',CalendarCheck2],['files','文件与成果',FolderOpenDot]] as const)
        .map(([v,label,Glyph])=><a key={v} href={projectUrl(pid,'studio')+'&section='+v} aria-current={view===v?'page':undefined}><Glyph size={17}/>{label}</a>)}
      {!personal?.archived&&<a href={projectUrl(pid,'research')} aria-current={view==='researchRun'?'page':undefined}><SquarePen size={17}/>新建会话</a>}
    </nav>:<nav aria-label="工作空间导航">
      <a href={pid&&!projects.find(x=>x.id===pid)?.archived?projectUrl(pid,'research'):'/workspace/assistant'}><SquarePen size={17}/>新建会话</a>
      {(!pid||org)&&<><a aria-current={!project&&global==="todo"?"page":undefined} href="/workspace/session?view=all"><Search size={17}/>我的研究</a>
      <a href="/workspace/assistant?history=all"><MessageSquare size={17}/>全部对话</a></>}
      <a href={org?projectUrl(org.id,'overview','organization'):pid?projectUrl(pid,'studio'):'/workspace/projects'}><PanelsTopLeft size={17}/>研究工作台</a>
      {pid&&<a href={projectUrl(pid,'highlights')} aria-current={view==='highlights'?'page':undefined}><Highlighter size={17}/>我的高亮</a>}
    </nav>}
    {org&&<section><b>{org.name}</b><nav aria-label="组织项目导航">{[['overview','项目概览'],['research','组织研究'],['files','资料'],['results','成果'],['settings','项目管理']].map(([v,t])=><a key={v} href={projectUrl(org.id,v,'organization')} aria-current={view===v?'page':undefined}>{t}</a>)}</nav></section>}
    <section className="rd-folders"><a aria-label="所有项目" aria-current={!project&&global==="projects"?"page":undefined} href="/workspace/projects">所有项目 <span>＋</span></a>
    {recent.length>7&&<input type="search" aria-label="筛选项目" placeholder="筛选项目" value={query} onChange={e=>find(e.target.value)}/>}
    {recent.filter(x=>(!x.archived||x.id===pid)&&x.name.toLowerCase().includes(query.toLowerCase())).map(x=>{
      const open=(folder??pid)===x.id;
      return <div key={x.id}><div className="rd-folder"><button aria-expanded={open} aria-label={(open?'收起':'展开')+x.name+'的会话'} onClick={()=>fold(open?'':x.id)}><ChevronDown size={14}/></button>
        <a href={projectUrl(x.id,'studio')} title={x.name}><FolderOpen size={16}/><span>{x.name}</span></a>
        {!x.archived&&<a href={projectUrl(x.id,'research')} aria-label={'在'+x.name+'新建会话'} title="在项目中新建会话">＋</a>}</div>
        {open&&<ProjectThreads key={x.id} embedded project={x.id} current={params.get('thread')||undefined} revision={Object.keys(assignments).filter(t=>assignments[t]===x.id).sort().join(',')}/>}</div>;
    })}</section>
    <footer><details><summary>资料与研究</summary>{pid&&!org&&<><a href="/workspace/session?view=all">我的研究</a><a href="/workspace/assistant?history=all">全部对话</a></>}{sections.filter(x=>!['projects','todo'].includes(x.id)).map(({id,href,title,Icon})=><a key={id} aria-current={!project&&global===id?"page":undefined} href={href}><Icon size={16}/>{title}</a>)}</details>
      <a className="cn-wallet" aria-label="模型与额度" href="/workspace/session?view=models"><WalletCards size={16}/><span>模型与额度<BalanceHint/></span></a>
      <details className="cn-settings"><summary><Settings size={16}/>账号与设置</summary><AccessLink target={{tab:'connections'}}><Cable size={16}/>API 连接</AccessLink><AccessLink target={{tab:'usage'}}><ChartNoAxesCombined size={16}/>用量记录</AccessLink>{secondary.slice(2).map(({id,href,title,Icon})=><a key={id} href={href}><Icon size={16}/>{title}</a>)}{identity&&identity.mode!=='local'&&<a href="/workspace/account" title={accountLabel(identity)}><CircleUserRound size={16}/>我的账户</a>}</details>
    </footer>
  </aside>;
}
