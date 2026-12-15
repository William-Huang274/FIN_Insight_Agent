import { uiText, displayLocale } from '../i18n/locale';
import {ExampleSetup} from './ExampleSetup';
import {ProjectStudio} from './ProjectStudio';
import {DeskPane,pref} from './DeskPane';
import {Panel as ContinuityPanel} from './ResearchContinuity';
import {Highlights} from './SessionMarks';
import {FinancialFields} from './FinancialFields';
import {ArchiveTabs} from './ResearchArchive';
import {ResearchReview} from './ResearchReview';
import {DeskTabs,ResearchDesk} from './ResearchDesk';
import {lazy,Suspense,useEffect,useRef,useState} from 'react';
import {ProjectComposer} from './ProjectComposer';
import {ProjectThreads,deskUrl} from './ProjectThreads';
import type {ResearchConfiguration} from '../api/reportSessions';
import {browserOwner} from './IdentityBoundary';
import {Navigate,useSearchParams} from 'react-router';
import {FolderOpen,Plus,RefreshCw} from 'lucide-react';
import {sessionsApi,type Session} from '../api/reportSessions';
import {businessRequest,type BusinessTask} from '../api/businessResearch';
import {useWorkspaceProjects} from './workspaceProjects';
import {ProjectNavigation,projectUrl} from './ProjectNavigation';
import {ProjectWork} from './ProjectWork';
import {OngoingResearch} from './OngoingResearch';

import ProjectResearchWorkspace from './ProjectResearchWorkspace';
import {isResearchComplete,sessionStatus} from './WorkspaceNavigation';
import {OrganizationProjectPage,OrganizationProjectHub} from './OrganizationProjects';
import './research-session.css';
import './workspace-design.css';

// Opening a model or a question does not require the document reader or
// its embedded chat. Keep the rest of the project usable while those load.
const Catalog=lazy(()=>import('./ProjectCatalog').then(m=>({default:m.ProjectCatalog})));
function ProjectCatalog(props:React.ComponentProps<typeof Catalog>){
  return <Suspense fallback={<p role="status">{uiText("正在打开项目资料…")}</p>}><Catalog {...props}/></Suspense>;
}

export default function ProjectWorkspace(){
  const [params]=useSearchParams();
  const projects=useWorkspaceProjects()
  const id=params.get('project')||''
  const project=projects.index.projects.find(row=>row.id===id)
  if(params.get('scope')==='organization')return <OrganizationProjectPage key={id}/>
  if(!id&&params.get('view')==='studio'){
    if(!projects.ready&&!projects.error)return <p role="status">{uiText("正在读取项目…")}</p>
    const available=projects.index.projects.filter(p=>!p.archived)
    const last=localStorage.getItem('fin.analyst.'+browserOwner+'.project')
    const chosen=available.find(p=>p.id===last)||available.find(p=>projects.index.pinned.includes(p.id))||available[0]
    if(chosen)return <Navigate replace to={'/workspace/projects?'+new URLSearchParams({project:chosen.id,view:'studio'})}/>
  }
  if(id&&!projects.ready&&!projects.error)return <p role="status">{uiText("正在打开项目…")}</p>;
  if(projects.ready&&project&&params.get('view')!=='highlights'){
    return <ProjectStudio key={id} project={project} legacy={<PersonalProjectWorkspace embedded/>}/>
  }
  return <PersonalProjectWorkspace/>;
}

function PersonalProjectWorkspace({embedded=false}:{embedded?:boolean}){
  const projects=useWorkspaceProjects(),[params,setParams]=useSearchParams();
  const id=params.get('project')||'',requested=params.get('view')||'overview';
  // Older project links name the overview. Open the selected document at
  // the top, keeping the original URL so closing it restores the overview.
  const database=requested==='database'||(requested==='scenarios'&&(params.has('register')||params.has('field')));
  const view=params.get('task')?'intake':database?'database':requested==='overview'&&params.get('asset')?'files':requested;
  const selected=projects.index.projects.find(p=>p.id===id);
  const [query,setQuery]=useState(''),[sort,setSort]=useState('name'),[archived,setArchived]=useState(false);
  const [name,setName]=useState(''),[description,setDescription]=useState(''),[message,setMessage]=useState('');
  const [sessions,setSessions]=useState<Session[]>([]),[nativeError,setNativeError]=useState('');
  const [business,setBusiness]=useState<BusinessTask[]>([]),[businessError,setBusinessError]=useState(''),[enabled,setEnabled]=useState<boolean|null>(null);
  const [configError,setConfigError]=useState('');
  const [loading,setLoading]=useState(false),[revision,refresh]=useState(0),[offset,setOffset]=useState(0),[next,setNext]=useState<number|null>(null);
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{setName(selected?.name||'');setDescription(selected?.description||'');},[id,selected?.name,selected?.description]);
  useEffect(()=>{setMessage('');setOffset(0);},[id]);
  const [config,setConfig]=useState<ResearchConfiguration|null>(null);
  const [reviewCopy,setReviewCopy]=useState(false);
  // Only the overview, results and legacy research list render session rows.
  const focusedReview=view==="overview"&&!!params.get("review")&&!reviewCopy;
  const needsRows=!focusedReview&&!!selected&&(view==='overview'||view==='results'||(view==='research'&&(selected.archived||reviewCopy)));
  const needsConfig=!id||['overview','research','results'].includes(view);
  const needsTasks=needsRows&&view!=='results';
  useEffect(()=>{
    if(!needsConfig)return;
    let alive=true;
    setNativeError('');
    void sessionsApi.config().then(value=>{
      if(alive){setConfig(value);setReviewCopy(!!value.review_copy);}
    }).catch(()=>{if(alive){setConfig(null);setNativeError('研究设置读取失败');}});
    return()=>{alive=false;};
  },[revision,needsConfig]);
  useEffect(()=>{
    if(!needsRows||!config||config.review_copy)return;
    let alive=true;
    void sessionsApi.list().then(rows=>{if(alive)setSessions(rows);}).catch(e=>{if(alive)setNativeError(e.message);});
    return()=>{alive=false;};
  },[needsRows,config,id]);
  useEffect(()=>{if(!needsConfig)return;let alive=true;setConfigError('');businessRequest<{enabled:boolean}>('config').then(c=>alive&&setEnabled(c.enabled)).catch(e=>alive&&setConfigError(e.message));return()=>{alive=false;};},[revision,needsConfig]);
  useEffect(()=>{let alive=true;setBusiness([]);setNext(null);setBusinessError('');setLoading(false);if(!enabled||!needsTasks)return;setLoading(true);
    businessRequest<{items:BusinessTask[];next_offset:number|null}>(`tasks?project_id=${id}&offset=${offset}`).then(v=>{if(alive){setBusiness(v.items);setNext(v.next_offset);}}).catch(e=>alive&&setBusinessError(e.message)).finally(()=>alive&&setLoading(false));return()=>{alive=false;};
  },[id,needsTasks,enabled,offset,revision]);
  const native=sessions.filter(s=>projects.index.assignments[s.thread_id]===id);
  const nativeById=new Map(sessions.map(s=>[s.thread_id,s]));
  const businessThreads=new Set([...business.map(t=>t.thread_id),...native.filter(s=>s.business_task_id&&enabled).map(s=>s.thread_id)]);
  const complete=native.filter(s=>s.has_report===true||(s.has_report==null&&isResearchComplete(s)));
  const href=(s:Session)=>`/workspace/session?${new URLSearchParams({thread:s.thread_id,view:s.is_draft?'report':s.status==='busy'?'activity':s.has_report||isResearchComplete(s)?'report':'activity',project:id})}`;
  const save=async()=>{if(!selected||!name.trim())return;const ok=await projects.update({...projects.index,projects:projects.index.projects.map(p=>p.id===id?{...p,name:name.trim(),description:description.trim()}:p)});if(ok)setMessage(uiText("项目设置已保存。"));};
  const create=async()=>{if(!name.trim())return;const key=crypto.randomUUID();if(await projects.update({...projects.index,projects:[...projects.index.projects,{id:key,name:name.trim(),description:description.trim(),archived:false}]})){dialog.current?.close();setParams({project:key});}};
  const archive=async()=>{if(!selected)return;if(await projects.update({...projects.index,projects:projects.index.projects.map(p=>p.id===id?{...p,archived:!p.archived}:p)}))setMessage(selected.archived?uiText("项目已恢复。"):uiText("项目已归档，资料和研究仍然保留。"));};
  const desk=!!selected&&!reviewCopy&&!selected.archived&&(view==='overview'||view==='research');
  const newResearch=enabled===false?`/workspace/session?view=project&project=${id}`:projectUrl(id,'intake');
  const researchRows=<>{business.map(t=>{const s=t.thread_id?nativeById.get(t.thread_id):undefined;const settled=t.start.status==='received';return <a className="pw-row" key={t.id} href={s&&settled?href(s):`${projectUrl(id,'intake')}&task=${t.id}`}><span><strong>{t.title}</strong><small>{new Date(t.created_at).toLocaleString(displayLocale)}</small></span><span>{s&&settled?sessionStatus(s):t.start.status==='unknown'||t.prepare.status==='unknown'?uiText("提交结果待核对"):settled?uiText("运行已受理"):t.prepare.status==='received'?uiText("待确认启动"):uiText("草稿准备")}</span></a>;})}{offset===0&&native.filter(s=>!businessThreads.has(s.thread_id)).map(s=><a key={s.thread_id} className="pw-row" href={href(s)}><span><strong>{s.title}</strong><small>{s.updated_at?new Date(s.updated_at).toLocaleString(displayLocale):uiText("更新时间未记录")}</small></span><span>{sessionStatus(s)}</span></a>)}{!loading&&!business.length&&!native.length&&!nativeError&&!businessError&&<p className="pw-empty">{uiText("暂无关联的运行任务。已保存的报告可以从项目成果打开。")}</p>}</>;
  const visible=projects.index.projects.filter(p=>!!p.archived===archived&&`${p.name} ${p.description||''}`.toLowerCase().includes(query.toLowerCase()));
  if(sort==='name')visible.sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'));else visible.reverse();
  if(requested==='highlights'&&selected&&projects.ready)return <div className="fs-workspace pw-shell" data-theme={localStorage.getItem('finsight.theme')||'system'}><ProjectNavigation project={selected} projects={projects.index.projects} view="highlights"/><main className="pw-main"><header className="pw-top"><a href={projectUrl(id)}>{selected.name}</a>{" " + uiText("/ 我的高亮")}</header><Highlights key={id} p={id}/></main></div>;
  return <div className="fs-workspace pw-shell" data-theme={localStorage.getItem('finsight.theme')||'system'}>{!embedded&&<ProjectNavigation project={selected} projects={projects.index.projects} view={view==='intake'?'research':view}/>}<main className="pw-main"><header className="pw-top" hidden={embedded}><a href="/workspace/projects">{uiText("所有项目")}</a>{selected&&<><span>/</span><a href={projectUrl(id)}>{selected.name}</a><span>/</span><span>{{library:'知识库',database:'数据库',network:'证据网',scenarios:'研究模型',overview:'项目概览',work:'项目脉络',ongoing:'持续研究',research:'研究',files:'资料',results:'成果',settings:'项目管理',intake:'准备研究'}[view]}</span>{sessionStorage.getItem(pref(id)+'.recentThread')&&<a className="desk-back" href={'/workspace/assistant?thread='+encodeURIComponent(sessionStorage.getItem(pref(id)+'.recentThread')!)}>{uiText("返回会话")}</a>}</>}</header><div className="pw-content">
    {reviewCopy&&<p className="pw-muted">{uiText("本地副本 · 可查阅项目文件、保存研究问题。正式环境的任务与组织空间未连接。")}</p>}
    {projects.error&&<p role="alert">{projects.error} <button onClick={()=>void projects.reload()}>{uiText("重新载入项目")}</button></p>}{message&&<p role="status">{message}</p>}
    {!projects.ready?<p role="status">{uiText("正在读取项目…")}</p>:id&&!selected?<section><h1>{uiText("此项目不存在或不可访问")}</h1><a href="/workspace/projects">{uiText("返回项目列表")}</a></section>:!selected?<>
      <header className="pw-title"><div><h1>{uiText("项目")}</h1><p>{uiText("集中管理研究、资料与成果。")}</p></div><button className="pw-primary" onClick={()=>{setName('');setDescription('');dialog.current?.showModal();}}><Plus size={17}/>{uiText("新建项目")}</button></header>
      <ExampleSetup config={config} ready={projects.ready} empty={!projects.index.projects.length} create={async data=>{
        // Reopen a previously saved example in either language. Never rename
        // a project (or rewrite an existing workbook) on a locale change.
        const title=uiText("Amazon · 现金流预测复验");
        const description=uiText("七季历史回放 · 公开案例");
        const existing=projects.index.projects.find(p=>!p.archived&&(
          (p.name==='Amazon · 现金流预测复验'&&p.description==='七季历史回放 · 公开案例')||
          (p.name==='Amazon · Cash flow forecast review'&&p.description==='Seven-quarter replay · Public example')
        ));
        const pid=existing?.id||crypto.randomUUID();
        if(!existing&&!await projects.update({...projects.index,projects:[...projects.index.projects,{id:pid,name:title,description,archived:false}]}))throw Error(uiText("项目未保存，请检查项目列表。"));
        const url='/api/v1/projects/'+pid+'/workspace';
        const check=await fetch(url,{cache:'no-store'});
        if(!check.ok)throw Error(uiText("无法打开已创建的项目，重试可继续。"));
        const {items}=await check.json();
        const file=items.find((v:{id:string})=>v.id===pid);
        if(!file&&!items.length){
          const result=await fetch(url,{method:'PUT',headers:{'X-Workbench-Request':'1','Content-Type':'application/json'},
            body:JSON.stringify({id:pid,base:0,card:{title,kind:'sheet'},data})});
          if(!result.ok)throw Error(uiText("示例工作簿保存失败，再次打开可继续。"));
        }
        if(!file&&items.length) {
          setParams({project:pid,view:'studio',section:'models'});
          return;
        }
        setParams({project:pid,view:'studio',section:'record',id:pid});
      }}/>
      <OrganizationProjectHub/>
      <h2>{uiText("个人项目")}</h2>
      <div className="pw-toolbar"><input aria-label={uiText("搜索项目")} placeholder={uiText("搜索项目名称或说明")} value={query} onChange={e=>setQuery(e.target.value)}/><select aria-label={uiText("项目状态")} value={archived?'archived':'active'} onChange={e=>setArchived(e.target.value==='archived')}><option value="active">{uiText("进行中的项目")}</option><option value="archived">{uiText("已归档项目")}</option></select><select aria-label={uiText("项目排序")} value={sort} onChange={e=>setSort(e.target.value)}><option value="name">{uiText("按项目名称")}</option><option value="created">{uiText("最近添加")}</option></select></div>
      <div className="pw-grid">{visible.map(p=><article className="pw-card" key={p.id}><FolderOpen size={22}/><h2><a href={projectUrl(p.id,'studio')}>{p.name}</a></h2><p>{p.description||uiText("尚未填写项目说明")}</p><footer><a href={projectUrl(p.id,'studio')}>{uiText("打开工作台 →")}</a><a href={projectUrl(p.id,'research')}>{uiText("新建会话")}</a></footer></article>)}</div>{!visible.length&&<p className="pw-empty">{projects.index.projects.length?uiText("没有符合条件的项目。"):uiText("创建一个项目，开始整理研究与资料。")}</p>}
    </>:<>
      <header className="pw-title" hidden={['library','database','work','network','scenarios','files','results','ongoing'].includes(view)||view==="research"&&desk}><div><h1>{view==='overview'?selected.name:{network:'证据网',scenarios:'研究模型',work:'会话整理',ongoing:'持续研究',research:'项目研究',files:'项目资料',results:'项目成果',settings:'项目管理',intake:'准备一项研究'}[view]||selected.name}</h1><p>{selected.archived?uiText("已归档 · 研究与资料仍然保留"):view==='overview'?selected.description||uiText("围绕项目目标推进研究。"):selected.name}</p></div>{!desk&&view!=='settings'&&view!=='intake'&&view!=='ongoing'&&view!=='work'&&!selected.archived&&<a className="pw-primary" href={reviewCopy?newResearch:deskUrl(id)}><Plus size={17}/>{uiText("新建会话")}</a>}</header>
      {!embedded&&view!=="research"&&<DeskTabs project={id} view={view}/>}
      {desk&&<><div className="pl-layout">
        <div className="pl-main">{!config&&nativeError?<p role="alert">{uiText("暂时无法核对研究设置。")}<button onClick={()=>refresh(n=>n+1)}>{uiText("重试")}</button></p>:
          <ProjectComposer key={id} project={id} config={config}/>}</div>

      </div>
      <div className="pl-links"><a href={newResearch}>{enabled?uiText("打开原项目任务表单"):uiText("从项目资料准备研究")}</a>
        <a href={projectUrl(id,'files')}>{uiText("管理项目资料")}</a></div></>}
      {view==='library'&&<ArchiveTabs key={id+view} p={id} docs ro={!!selected.archived}><iframe className="desk-library" title={uiText("公共知识库")} src="/workspace/assets?view=library&pane=1"/></ArchiveTabs>}
      {view==="database"&&<ArchiveTabs key={id+view} p={id} docs={false} ro={!!selected.archived}><FinancialFields key={id} p={id} ro={!!selected.archived}/></ArchiveTabs>}
      {view==='overview'&&!reviewCopy&&<><ResearchReview key={id} p={id}/>{focusedReview?<a href={projectUrl(id,"overview")}>{uiText("返回完整项目概览与记忆 →")}</a>:<ContinuityPanel p={id} startMemory/>}</>}
      {!focusedReview&&["overview","network","scenarios"].includes(view)&&<ResearchDesk key={id+view} project={id} view={view} archived={!!selected.archived}/>}
      {view==='overview'&&<div className="wk wk-overview"><div><strong>{uiText("项目脉络")}</strong><p>{uiText("查看项目目标、历次问答和研究，整理要跟踪的判断与原文。")}</p></div><a className="wk-primary" href={projectUrl(id,'work')}>{uiText("打开项目脉络 →")}</a></div>}
      {(focusedReview||['library','network','scenarios','database'].includes(view)||view==='research'&&desk)?null:view==='work'?<ProjectWork key={id} project={id} archived={!!selected.archived}/>:view==='ongoing'?<OngoingResearch key={id+params.get('track')+params.get('v')} project={id} archived={!!selected.archived}/>:view==='intake'?<ProjectResearchWorkspace embedded/>:view==='files'?<ProjectCatalog project={selected}/>:view==='settings'?<div className="pw-card"><form className="pw-settings" onSubmit={e=>{e.preventDefault();void save();}}><label>{uiText("项目名称")}<input maxLength={60} required value={name} onChange={e=>setName(e.target.value)}/></label><label>{uiText("项目说明")}<textarea maxLength={500} value={description} onChange={e=>setDescription(e.target.value)}/></label><div className="pw-toolbar"><button className="pw-primary" disabled={projects.saving||!name.trim()}>{uiText("保存修改")}</button><button type="button" disabled={projects.saving} onClick={()=>void archive()}>{selected.archived?uiText("恢复项目"):uiText("归档项目")}</button></div></form><p className="pw-muted">{uiText("归档用于整理项目，不删除资料、不停止已有研究，也不改变访问权限。成员分工与报告审批将在后续阶段接入。")}</p></div>:<>
        {(nativeError||businessError||configError)&&<p role="alert">{uiText("部分研究记录读取失败：")}{nativeError||businessError||configError} <button onClick={()=>refresh(n=>n+1)}>{uiText("重新读取")}</button></p>}
        <nav className="pw-toolbar" aria-label={uiText("本项目研究目录")}><a href={'/workspace/session?'+new URLSearchParams({view:'all',personalProject:id})}>{uiText("浏览本项目的研究与旧题目 →")}</a><a href={'/workspace/assets?'+new URLSearchParams({view:'reports',personalProject:id})}>{uiText("查看本项目全部报告 →")}</a></nav>
        {view==='results'?<><section className="pw-panel"><header><h2>{uiText("个人任务生成的报告")}</h2></header>{complete.map(s=><a key={s.thread_id} className="pw-row" href={href(s)}><span>{s.title}</span><span>{uiText("打开报告 →")}</span></a>)}{!complete.length&&!nativeError&&<p className="pw-empty">{uiText("暂无关联的个人任务报告。归档文件列在下方。")}</p>}</section><h2>{uiText("保存的研究成果")}</h2><ProjectCatalog project={selected} role="report"/></>:<><section className="pw-panel"><header><h2>{view==='overview'?uiText("继续推进"):uiText("研究记录")}</h2><button onClick={()=>refresh(n=>n+1)}><RefreshCw size={15}/>{uiText("刷新")}</button></header>{loading&&<p role="status">{uiText("正在读取研究…")}</p>}{researchRows}</section>{enabled&&<div className="pw-toolbar"><button disabled={!offset||loading} onClick={()=>setOffset(Math.max(0,offset-50))}>{uiText("上一页研究")}</button><button disabled={next===null||loading} onClick={()=>next!==null&&setOffset(next)}>{uiText("下一页研究")}</button></div>}{view==='overview'&&<><h2>{uiText("项目资料")}</h2><ProjectCatalog project={selected}/></>}</>}
      </>}
    </>}
    <dialog ref={dialog} className="pw-dialog" aria-label={uiText("新建项目")}><h2>{uiText("新建项目")}</h2><form className="pw-settings" onSubmit={e=>{e.preventDefault();void create();}}><label>{uiText("项目名称")}<input autoFocus required maxLength={60} value={name} onChange={e=>setName(e.target.value)}/></label><label>{uiText("项目说明")}<textarea maxLength={500} value={description} onChange={e=>setDescription(e.target.value)}/></label>{projects.error&&<p role="alert">{projects.error}</p>}<div className="pw-toolbar"><button disabled={projects.saving||!name.trim()} className="pw-primary">{uiText("创建项目")}</button><button type="button" disabled={projects.saving} onClick={()=>dialog.current?.close()}>{uiText("取消")}</button></div></form></dialog>
  </div></main>{!embedded&&selected&&view!=="research"&&<DeskPane key={id+view} p={id} current={view}/>}</div>;
}
