import { uiText } from '../i18n/locale';
import {useEffect,useMemo,useState} from 'react';
import {ArrowRight,FileText,FolderOpen,History,Pin,RefreshCw,Search} from 'lucide-react';
import {useSearchParams} from 'react-router';
import {sessionsApi,type Session} from '../api/reportSessions';
import {assetRequest,type AssetVersion} from '../api/assetWorkspace';
import {businessRequest} from '../api/businessResearch';
import {projectUrl} from './ProjectNavigation';
import {sessionStatus} from './WorkspaceNavigation';
import {useWorkspaceProjects} from './workspaceProjects';
import {archiveLabel,archiveRank,archiveTitle,archiveVersion} from './archiveDisplay';
import {accountLabel,useIdentity} from './IdentityBoundary';
import {activityDate,QuestionTimeline} from './QuestionTimeline';
import {QuestionOrganizer} from './QuestionOrganizer';
import {editable,identified,isRunning,needsAttention,orgKey,questionGroups,recordState,searchable,statusLabel,timeOf,type GroupFields,type ResearchRecord as RecordRow} from './questionGroups';
import './research-index.css';
import './question-groups.css';

type OrgProject={id:string;name:string;organization_name:string;role?:string;archived?:boolean};
type Execution=GroupFields & {execution_id:string;run_id?:string|null;summary_available?:boolean;summary_unavailable_reason?:string;title:string;created_at?:string;question?:string;status?:string;phase?:string;has_report?:boolean|null;report_version?:number;artifact_kind?:string;artifact_status?:string};
type Saved={project_id:string;project_name:string;current:AssetVersion};
type Page<T>={items:T[];next_offset:number|null};
async function pages<T>(read:(offset:number)=>Promise<Page<T>>,accept:(rows:T[])=>void,active:()=>boolean){
  let offset=0;
  while(active()){
    const page=await read(offset);
    if(!active())return;
    accept(page.items);
    if(page.next_offset==null)return;
    if(page.next_offset<=offset)throw Error(uiText("目录分页未继续，请重试。"));
    offset=page.next_offset;
  }
}
const message=(e:unknown)=>e instanceof Error?e.message:uiText("暂时无法读取");
export function ResearchIndex({reports=false,personal,personalLoading=false,personalError,reloadPersonal}:{
  reports?:boolean;personal?:Session[];personalLoading?:boolean;personalError?:string;reloadPersonal?:()=>Promise<void>;
}){
  const projects=useWorkspaceProjects(),{index}=projects;
  const identity=useIdentity();
  const [params,setParams]=useSearchParams();
  const projectId=params.get('personalProject')||'';
  const focus=reports?'':params.get('focus')||'';
  const layout=params.get('layout');
  const grouped=!reports&&(layout==='questions'||(layout!=='records'&&!focus&&params.get('availability')!=='unknown'));
  const follow=params.get('follow')||'',organize=follow||params.get('organize')||'';
  const [notice,setNotice]=useState<{text:string;row:RecordRow}|null>(null);
  const projectQuery=projectId?'&project_id='+encodeURIComponent(projectId):'';
  const term=params.get('search')||'',origin=params.get('from')||'',state=params.get('state')||'';
  const [data,setData]=useState<RecordRow[]>([]),[own,setOwn]=useState<Session[]>([]);
  type Source='archive'|'organization'|'personal';
  const [errors,setErrors]=useState<{source:Source;text:string;project?:string}[]>([]),[revision,refresh]=useState(0);
  const [loadedProjects,setLoadedProjects]=useState<string[]>([]);
  const [waiting,setWaiting]=useState({archive:true,organization:true,personal:true});
  const loading=waiting.archive||waiting.organization||waiting.personal;
  const supplied=personal!==undefined;
  useEffect(()=>{
    let live=true;
    const active=()=>live;
    const warn=(source:Source,scope:string,e:unknown,project?:string)=>{if(live)setErrors(old=>[...old,{source,project,text:scope+' · '+message(e)}]);};
    const done=(source:Source)=>{if(live)setWaiting(old=>({...old,[source]:false}));};
    const append=(batch:RecordRow[])=>{if(live)setData(old=>[...old,...batch]);};
    setWaiting({archive:true,organization:!projectId,personal:!supplied});setErrors([]);setLoadedProjects([]);setData([]);setOwn([]);
    const files=pages<Saved>(offset=>assetRequest('asset-workspace/catalog?role=report&limit=100&offset='+offset+projectQuery),
      items=>append(items.map(({project_id,project_name,current:v})=>({
        key:'file/'+project_id+'/'+v.ref.version_id,title:v.title,project:project_name,personalProject:project_id,origin:'项目报告',date:v.created_at,
        status:v.access_status==='active'?archiveLabel(v.title)||'项目留存':'使用受限',report:true,
        archive:!!archiveLabel(v.title),version:archiveLabel(v.title)?undefined:v.sequence,
        url:'/workspace/assets?'+new URLSearchParams({view:'files',project:project_id,asset:v.ref.version_id}),
      }))),active).catch(e=>warn('archive',uiText("项目报告"),e));
    // Historical questions have no run or report. Keep them searchable without inventing either.
    const questions=reports?Promise.resolve():pages<Saved>(
      offset=>assetRequest('asset-workspace/catalog?role=document&query='+encodeURIComponent('【历史题目】')+'&limit=100&offset='+offset+projectQuery),
      items=>append(items.filter(x=>archiveLabel(x.current.title)==='历史题目').map(({project_id,project_name,current:v})=>({
        key:'question/'+project_id+'/'+v.ref.version_id,title:v.title,project:project_name,personalProject:project_id,origin:'历史题目',archive:true,
        status:'仅题目',report:false,url:'/workspace/assets?'+new URLSearchParams({view:'files',project:project_id,asset:v.ref.version_id}),
      }))),active).catch(e=>warn('archive',uiText("历史题目"),e));
    const organization=async()=>{
      if(projectId)return;
      const config=await businessRequest<{organization_projects?:boolean}>('config');
      if(!config.organization_projects)return;
      const found=new Map<string,OrgProject>();
      for(const archived of [false,true])await pages<OrgProject>(
        offset=>businessRequest('workspaces/projects?archived='+archived+'&offset='+offset),
        items=>items.forEach(p=>found.set(p.id,p)),active);
      const queue=[...found.values()];
      const worker=async()=>{
        while(live&&queue.length){
          const p=queue.shift()!;
          await pages<Execution>(offset=>assetRequest('organization-projects/'+p.id+'/research?offset='+offset),
            items=>append(items.map(e=>({
              ...e,key:orgKey(p.id,e.execution_id),organizationProject:p.id,canCreate:!p.archived&&['manager','researcher'].includes(p.role||''),
              record_state:recordState(e),running:isRunning(e),attention:needsAttention(e),title:e.title||e.question||'未命名研究',project:p.organization_name+' / '+p.name,origin:'组织研究',
              question:e.question,date:e.created_at,code:e.execution_id,report:e.summary_available===false?undefined:e.has_report??undefined,version:e.report_version,
              note:e.summary_available===false?(e.summary_unavailable_reason==='native_thread_missing'?'历史会话缺失，无法核实报告':'摘要暂不可读')+' · '+(e.run_id?'有运行编号':'暂无运行编号')+' · 记录编号 '+e.execution_id:undefined,
              status:statusLabel(e,e.status?sessionStatus({thread_id:e.execution_id,title:e.title,status:e.status,phase:e.phase}):'查看原记录'),
              url:projectUrl(p.id,'results','organization')+'&execution='+encodeURIComponent(e.execution_id),
            }))),active).then(()=>{if(live)setLoadedProjects(old=>[...old,p.id]);}).catch(e=>warn('organization',p.name,e,p.id));
        }
      };
      await Promise.all([worker(),worker(),worker()]);
    };
    const native=supplied?Promise.resolve():sessionsApi.list(items=>{if(live)setOwn(items);}).catch(e=>warn('personal',uiText("个人研究"),e));
    void native.finally(()=>done('personal'));
    void Promise.all([files,questions]).finally(()=>done('archive'));
    void organization().catch(e=>warn('organization',uiText("组织研究"),e)).finally(()=>done('organization'));
    return ()=>{live=false;};
  },[revision,supplied,reports,projectId]);
  const all=useMemo(()=>{
    const rows=new Map(data.map(r=>[r.key,r]));
    for(const s of personal||own){
      const project=index.projects.find(p=>p.id===index.assignments[s.thread_id]);
      const has=s.has_report??(s.report?true:undefined);
      const view=has||s.is_draft?'report':isRunning(s)?'activity':'graph';
      rows.set(s.thread_id,{...s,record_state:recordState(s),running:isRunning(s),activityUrl:'/workspace/session?'+new URLSearchParams({thread:s.thread_id,view:'activity'}),attention:needsAttention(s),canCreate:!s.business_task_id,key:s.thread_id,thread:s.thread_id,code:s.thread_id,title:s.title||s.question||'未命名研究',question:s.question,
        project:project?.name||'未分组',personalProject:project?.id,origin:'个人研究',status:sessionStatus(s),date:s.updated_at,report:has,version:s.report_version,
        url:'/workspace/session?'+new URLSearchParams({thread:s.thread_id,view})});
    }
    const pinned=(r:RecordRow)=>Number(!!r.thread&&index.pinned.includes(r.thread));
    const rank=(r:RecordRow)=>r.archive?archiveRank(r.title):0;
    return [...rows.values()].filter(r=>!projectId||r.personalProject===projectId).sort((a,b)=>pinned(b)-pinned(a)||rank(a)-rank(b)||timeOf(b)-timeOf(a)||a.key.localeCompare(b.key));
  },[personal,own,data,index,reports,projectId]);
  const unknown=all.filter(r=>r.report==null||r.record_state==='unknown').length;
  const unresolved=params.get('availability')==='unknown';
  const available=all.filter(r=>!reports||r.report===true);
  const archiveCount=available.filter(r=>r.archive).length;
  const orgCount=available.filter(r=>r.origin==='组织研究').length;
  const filtered=!!(term||state||origin||unresolved||focus);
  const query=term.trim().toLocaleLowerCase();
  const scoped=available.filter(r=>(!unresolved||r.report==null||r.record_state==='unknown')&&(!origin||(origin==='历史研究'?r.archive:r.origin===origin))&&
    (!query||searchable(r).includes(query)));
  const states=scoped.filter(r=>!state||r.status===state);
  const flags=[['running',uiText("运行中"),(r:RecordRow)=>!!r.running],
    ['attention',uiText("待处理"),(r:RecordRow)=>!!r.attention],
    ['unknown',uiText("待核实"),(r:RecordRow)=>r.record_state==='unknown']] as const;
  const matches=states.filter(flags.find(([id])=>id===focus)?.[2]||(()=>true));
  const groups=questionGroups(available,new Set(matches.map(r=>r.key)),grouped);
  const groupedCount=groups.filter(g=>grouped&&identified(g.primary)).length;
  const size=25,offset=Math.min(Math.floor(Math.max(0,Number(params.get('offset'))||0)/size)*size,Math.max(0,Math.floor((groups.length-1)/size)*size));
  const change=(key:string,value:string,replace=false)=>setParams(prev=>{
    const next=new URLSearchParams(prev);
    if(!['offset','expanded'].includes(key))next.delete('offset');
    if(value)next.set(key,value);else next.delete(key);
    return next;
  },{replace});
  const save=(id:string,project?:string)=>{
    const assignments={...index.assignments};
    let pinned=index.pinned;
    if(project===undefined)pinned=pinned.includes(id)?pinned.filter(x=>x!==id):[...pinned,id];
    else if(project)assignments[id]=project;
    else delete assignments[id];
    void projects.update({...index,assignments,pinned}).then(ok=>{if(ok&&project!==undefined)reload();});
  };
  const directory=new URLSearchParams({view:reports?'reports':'all'});
  for(const key of ['personalProject','search','from','state','availability','offset','layout','focus','expanded']){
    const value=params.get(key);
    if(value)directory.set(key,value);
  }
  const projectLink=projectId?'&personalProject='+encodeURIComponent(projectId):'';
  const showSource=(value:string)=>{
    const next=new URLSearchParams(params);
    for(const key of ['search','from','state','offset','availability','focus','expanded'])next.delete(key);
    if(value)next.set('from',value);
    setParams(next);
  };
  const source:Source|undefined=origin==='组织研究'?'organization':origin==='个人研究'?'personal':origin?'archive':undefined;
  const pending=(s?:Source)=>s?waiting[s]||(s==='personal'&&personalLoading):loading||personalLoading;
  const incomplete=(s?:Source)=>!!(personalError&&(!s||s==='personal'))||errors.some(e=>!s||s===e.source);
  const count=(n:number,s?:Source)=>pending(s)?(n?n+'+':'读取中'):incomplete(s)?(n?'已读 '+n:'未核实'):n;
  const finished=!pending(source)&&!incomplete(source);
  const account=identity&&identity.mode!=='local'?<a href="/workspace/account">{accountLabel(identity)}</a>:null;
  const reload=()=>{
    refresh(n=>n+1);
    void reloadPersonal?.().catch(e=>setErrors(old=>[...old,{source:'personal',text:message(e)}]));
  };
  const modal=(value?:'follow'|'organize',key?:string,created?:string,expand?:string)=>{
    setParams(prev=>{
      const next=new URLSearchParams(prev);
      for(const k of ['follow','organize','editionRecord'])next.delete(k);
      if(value&&key)next.set(value,key);
      if(created)next.set('editionRecord',created);
      if(expand)next.set('expanded',expand);
      return next;
    },{replace:true});
  };
  const editing=all.find(r=>r.key===organize);
  const editingSource=organize.startsWith('org/')?'organization':'personal';
  const editingProject=editing?.organizationProject;
  const readyProject=!!editingProject&&loadedProjects.includes(editingProject);
  const editingIncomplete=editingProject?errors.some(e=>e.source==='organization'&&(!e.project||e.project===editingProject)):incomplete(editingSource);
  const openFollow=(r:RecordRow)=>modal('follow',r.key);
  const renderRow=(r:RecordRow,matched=false,openingTitle?:string)=><article key={r.key} className={matched?'qg-match':undefined}>
      <a href={r.origin==='项目报告'||r.origin==='历史题目'?r.url+'&directory='+encodeURIComponent(directory.toString()):focus==='running'&&r.activityUrl?r.activityUrl:r.url}>{r.report?<FileText size={19}/>:<History size={19}/>}<span><strong>{openingTitle?r.status:archiveTitle(r.title)}{openingTitle&&r.version?' · v'+r.version:''}</strong>
        {openingTitle&&r.title!==openingTitle&&<small>{r.title} · </small>}
        <small>{!openingTitle&&uiText(r.origin)+' · '+r.project}{r.archive&&archiveVersion(r.title)&&' · '+archiveVersion(r.title)}{!openingTitle&&r.version?' · v'+r.version:''}{openingTitle?(r.activity_at?(uiText("更新于") + " "):'')+activityDate(r,true):(r.activity_at||r.date)&&(r.archive?(" " + uiText("· 归档于") + " "):r.activity_at?(" " + uiText("· 更新于") + " "):' · ')+activityDate(r)}{r.code&&' · '+r.code.slice(-8)}{r.is_reference&&(" " + uiText("· 我的参考"))}{matched&&(" " + uiText("· 符合筛选"))}</small>{r.note&&<small style={{display:'block'}}>{r.note}</small>}</span>
        {!openingTitle&&<small>{r.status}</small>}<ArrowRight size={16}/></a>
      {(r.thread||editable(r))&&<div>{editable(r)&&<>
        {(!grouped||reports)&&<button onClick={()=>openFollow(r)}>{uiText("追踪新一期")}</button>}
        <button onClick={()=>modal('organize',r.key)}>{uiText("整理")}</button></>}
        {r.thread&&<><button disabled={!projects.ready||projects.saving} aria-label={(uiText("置顶") + " ")+r.title} aria-pressed={index.pinned.includes(r.thread)} onClick={()=>save(r.thread!)}><Pin size={14}/></button>
        <label><FolderOpen size={14}/><select disabled={!projects.ready||projects.saving} aria-label={(uiText("项目归属") + " ")+r.title} value={index.assignments[r.thread]||''} onChange={e=>save(r.thread!,e.target.value)}>
          <option value="">{uiText("未分组")}</option>{index.projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label></>}</div>}
    </article>;
  return <section className="ri-list" aria-label={reports?uiText("研究报告"):uiText("我的研究")}>
    <header><div>{!reports&&<span className="pr-label">RESEARCH HISTORY</span>}<h1>{reports?uiText("研究报告"):uiText("我的研究")}</h1>
      <p>{reports?uiText("报告生成后自动出现在这里。打开原研究可查看版本、引用和审阅状态。"):uiText("同一道问题的历次研究放在一起，优先显示参考稿、已提交报告和问答。没有明确关联的旧文件单独保留。")}</p></div>
      <a className="ri-new" href="/workspace/session?view=new">{uiText("＋ 新建个人研究")}</a></header>
    {projectId&&<p>{uiText("当前项目 ·") + " "}{index.projects.find(p=>p.id===projectId)?.name||uiText("个人项目")}　<a href={reports?'/workspace/assets?view=reports':'/workspace/session?view=all'}>{uiText("查看所有项目")}</a></p>}
    <nav>{reports?<a href={'/workspace/session?view=all'+projectLink}>{uiText("全部研究记录")}</a>:<><a href={'/workspace/assets?view=reports'+projectLink}>{uiText("研究报告")}</a><a href="/workspace/session?view=inbox">{uiText("个人待审阅")}</a><a href="/workspace/session?view=completed">{uiText("个人已完成")}</a></>}</nav>
    {unresolved&&<p>{uiText("正在查看报告状态待核实的记录。")}<a href="/workspace/session?view=all">{uiText("返回完整列表")}</a></p>}
    <div className="ri-scope">
      <div className="ri-sources" role="group" aria-label={uiText("快速查看研究")}>
        <button aria-pressed={!origin&&!unresolved} onClick={()=>showSource('')}>{uiText("全部记录") + " "}<b>{count(available.length)}</b></button>
        <button aria-pressed={origin==='历史研究'} onClick={()=>showSource('历史研究')}>{uiText("历史研究") + " "}<b>{count(archiveCount,'archive')}</b></button>
        {!projectId&&<button aria-pressed={origin==='组织研究'} onClick={()=>showSource('组织研究')}>{uiText("组织研究") + " "}<b>{count(orgCount,'organization')}</b></button>}
      </div>
      {account&&<span>{uiText("当前账户") + " "}{account}</span>}
    </div>
    {!reports&&<div className="qg-controls">
      <div className="qg-switch" role="group" aria-label={uiText("目录显示方式")}>
        <button aria-pressed={grouped} onClick={()=>change('layout',focus||unresolved?'questions':'')}>{uiText("按问题")}</button>
        <button aria-pressed={!grouped} onClick={()=>change('layout','records')}>{uiText("逐条记录")}</button>
      </div>
      <div className="qg-filters" role="group" aria-label={uiText("需要关注的记录")}>{flags.map(([id,label,test])=>
        <button key={id} aria-pressed={focus===id} onClick={()=>setParams(prev=>{const next=new URLSearchParams(prev);next.delete('offset');if(layout==='questions')next.delete('layout');if(focus===id)next.delete('focus');else next.set('focus',id);return next;})}>{label} <b>{count(states.filter(test).length,source)}</b></button>)}</div>
    </div>}
    <div className="ri-filter">
      <label><Search size={16}/><input aria-label={uiText("搜索研究记录")} type="search" placeholder={uiText("搜索标题、问题、项目、日期或编号")} value={term} onChange={e=>change('search',e.target.value,true)}/></label>
      <select aria-label={uiText("记录来源")} value={origin} onChange={e=>{const next=new URLSearchParams(params);next.delete('offset');next.delete('state');next.set('from',e.target.value);setParams(next);}}><option value="">{uiText("全部来源")}</option>{['个人研究','历史研究',...(projectId?[]:['组织研究']),'项目报告',...(reports?[]:['历史题目'])].map(x=><option key={x}>{x}</option>)}</select>
      <select aria-label={uiText("研究状态")} value={state} onChange={e=>change('state',e.target.value)}><option value="">{uiText("全部状态")}</option>{[...new Set([...scoped.map(r=>r.status),state])].filter(Boolean).map(x=><option key={x}>{x}</option>)}</select>
      <button disabled={loading||personalLoading} onClick={reload}><RefreshCw size={14}/>{uiText("刷新")}</button>
    </div>
    {personalError&&<p role="alert">{uiText("个人目录未读完。")}{personalError}</p>}
    {notice&&<p className="qg-notice" role="status">{notice.text} <a href={notice.row.url}>{uiText("打开")}{notice.row.title}</a> <button onClick={()=>setNotice(null)}>{uiText("知道了")}</button></p>}
    {errors.map((e,i)=><p key={i} role="alert">{uiText("部分目录未读完。")}{e.text}</p>)}
    {reports&&unknown>0&&<p>{uiText("另有") + " "}{unknown}{" " + uiText("条记录尚不能确认是否包含报告，")}<a href={'/workspace/session?view=all&availability=unknown'+projectLink}>{uiText("查看这些记录")}</a>。</p>}
    {archiveCount>0&&(origin==='历史研究'||(reports&&!origin))&&<div className="ri-shortcuts" aria-label={uiText("历史记录筛选")}>{['历史交付','原版文件','历史稿','试跑',...(reports?[]:['仅题目'])].map(x=><button key={x} aria-pressed={state===x} onClick={()=>change('state',state===x?'':x)}>{x} · {count(available.filter(r=>r.archive&&r.status===x).length,'archive')}</button>)}</div>}
    <div className="qg-totals">
      {!!groupedCount&&<strong>{groupedCount}{" " + uiText("个研究问题")}{groups.length>groupedCount?' · '+(groups.length-groupedCount)+(" " + uiText("条独立记录")):''}{!finished?(" " + uiText("· 当前已读取")):''}</strong>}
      <p role="status">{finished?uiText("共 {0} 条记录", matches.length):pending(source)
      ?(matches.length?uiText("已找到 {0} 条记录，可先打开。正在读取其余记录…", matches.length):`正在读取${origin||'研究目录'}…`)
      :uiText("仅显示已读取的 {0} 条记录，请刷新重试。", matches.length)}</p>
      {filtered&&<button className="ri-clear" onClick={()=>showSource('')}>{uiText("清除筛选，查看全部记录")}</button>}
    </div>
    <div className="ri-rows">{groups.slice(offset,offset+size).map(g=>{
      if(!grouped||!identified(g.primary))return renderRow(g.primary);
      const expanded=g.records.some(r=>r.key===params.get('expanded'));
      return <QuestionTimeline key={g.key} group={g} expanded={expanded} toggle={()=>change('expanded',expanded?'':g.primary.key,true)}
        follow={openFollow} organize={r=>modal('organize',r.key)} renderRow={renderRow} showMatches={!!(query||focus||state||unresolved)}/>;
    })}</div>
    {organize&&<QuestionOrganizer key={organize+'-'+params.get('editionRecord')} row={editing} all={all} follow={!!follow}
      created={params.get('editionRecord')||undefined} pending={!readyProject&&pending(editingSource)} incomplete={editingIncomplete}
      close={()=>{modal();if(params.has('editionRecord'))reload();}} refresh={reload}
      saved={key=>{modal('follow',follow,key);reload();}}
      done={(text,row,target)=>{setNotice({text,row});modal(undefined,undefined,undefined,target.key);reload();}}/>}
    {!matches.length&&finished&&<section className="ri-empty">
      <History size={24} aria-hidden="true"/>
      <h2>{available.length?uiText("当前筛选没有匹配的记录"):projectId?uiText("这个项目里没有可见记录"):reports?uiText("当前账户暂无可读取的报告"):uiText("当前账户还看不到研究记录")}</h2>
      {available.length>0?<p>{uiText("当前范围共有") + " "}{available.length}{" " + uiText("条记录。")}{origin==='组织研究'&&uiText("个人归档的旧报告和题目在「历史研究」中。")}</p>
        :projectId?<p>{uiText("可以返回所有项目，查找保存原研究的项目。")}</p>
        :<p>{account?uiText("请核对登录账户。个人历史跟随原账户，组织记录还需要项目和资料权限。"):uiText("可以从已有项目查找资料，或新建一项研究。")}</p>}
      <div>
        {archiveCount>0&&origin!=='历史研究'&&<button onClick={()=>showSource('历史研究')}>{uiText("查看") + " "}{archiveCount}{" " + uiText("条历史研究")}</button>}
        {reports&&<a href="/workspace/session?view=all">{uiText("查看全部研究和题目")}</a>}
        {account&&<a href="/workspace/account">{uiText("查看或切换账户")}</a>}
        <a href="/workspace/projects">{uiText("查看项目权限")}</a>
      </div>
    </section>}
    {groups.length>size&&<footer><button disabled={!offset} onClick={()=>change('offset',String(offset-size))}>{uiText("上一页")}</button>{offset+1}–{Math.min(offset+size,groups.length)} / {groups.length}<button disabled={offset+size>=groups.length} onClick={()=>change('offset',String(offset+size))}>{uiText("下一页")}</button></footer>}
  </section>;
}
