import { uiText } from '../i18n/locale';
import {usePersonalModels} from './PersonalModels';
import {useSponsoredModel} from './SponsoredModels';
import {useEffect,useRef,useState} from 'react';
import {Link} from 'react-router';
import {ArrowRight,Bookmark,FolderPlus,GitBranch,Search,X} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {defaultExecution,sponsoredExecution,sessionsApi,type Session} from '../api/reportSessions';
import {useWorkspaceProjects} from './workspaceProjects';
import {projectUrl} from './ProjectNavigation';
import {assignment,canJoin,editable,prefer,searchable,type Assignment,type ResearchRecord} from './questionGroups';
import {day,recordName} from './QuestionTimeline';

const message=(e:unknown)=>e instanceof Error?e.message:uiText("操作未确认，请重新读取目录。");
const labels:Record<Assignment,string>={link:uiText("关联为新一期"),separate:uiText("独立收纳"),reset:uiText("恢复默认收纳"),pin:uiText("设为我的参考"),unpin:uiText("取消参考")};
type Props={
  row?:ResearchRecord; all:ResearchRecord[]; follow:boolean; created?:string; pending:boolean; incomplete:boolean;
  close:()=>void; refresh:()=>void; saved:(key:string)=>void; done:(notice:string,record:ResearchRecord,target:ResearchRecord)=>void;
};
function Summary({row,label}:{row:ResearchRecord;label:string}){
  return <div className="qg-selection"><small>{label} · {row.project}</small>
    <strong>{row.question||row.title}</strong>
    <a href={row.url}>{recordName(row)} ↗</a>
    <small>{day(row.research_as_of||row.date)}{" " + uiText("· 编号末尾") + " "}{row.code?.slice(-8)}</small>
  </div>;
}
export function QuestionOrganizer({row,all,follow,created,pending,incomplete,close,refresh,saved,done}:Props){
  const ref=useRef<HTMLDialogElement>(null),lock=useRef(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const [mode,setMode]=useState<'new'|'pick'|'options'>(created?'pick':'options');
  const [chosen,choose]=useState(created||''),[query,search]=useState('');
  const [action,setAction]=useState<Assignment|null>(created?'link':null);
  useEffect(()=>{
    const dialog=ref.current!,previous=document.activeElement;
    dialog.showModal();
    return ()=>{dialog.close();if(previous instanceof HTMLElement&&previous.isConnected)previous.focus();};
  },[]);
  const selected=all.find(r=>r.key===chosen);
  const source=follow?selected:row,target=follow?row:selected;
  const sameOpening=all.filter(r=>source&&r.organizationProject===source.organizationProject&&r.question_scope_id===source.question_scope_id&&r.question_opening_id===source.question_opening_id);
  async function apply(){
    if(lock.current||!action||!row)return;
    const from=action==='link'?source:row,to=action==='link'?target:row;
    if(!from||!to)return;
    lock.current=true;setBusy(true);setError('');
    try{
      const {path,body}=assignment(from,action,to);
      await assetRequest(path,'PUT',body);
      done(labels[action]+'已保存。',from,to);
    }catch(e){
      setError(message(e)+(" " + uiText("请核对最新目录。原记录仍可单独打开，系统不会自动重试。")));
      refresh();
    }finally{lock.current=false;setBusy(false);}
  }
  const choices=new Map<string,ResearchRecord>();
  if(row&&mode==='pick'&&!created)for(const item of [...all].sort(prefer)){
    if(!canJoin(item,row)||!searchable(item).includes(query.trim().toLocaleLowerCase()))continue;
    const id=item.question_opening_id!;
    if(!choices.has(id))choices.set(id,item);
  }
  const valid=!!(source&&target&&canJoin(source,target));
  const moved=action==='link'||action==='reset'||action==='separate';
  return <dialog className="qg-dialog" ref={ref} aria-labelledby="qg-heading" onCancel={e=>{e.preventDefault();if(!busy)close();}}>
    <div className="qg-bar"><h2 id="qg-heading">{follow?uiText("追踪新一期"):uiText("整理这次研究")}</h2><button disabled={busy} aria-label={uiText("关闭整理窗口")} onClick={close}><X size={18}/></button></div>
    <p>{uiText("只调整你自己的目录。每次开题、报告版本和原链接都会保留。关联不会启动研究，也不会改变权限或额度。")}</p>
    {error&&<p role="alert">{error}</p>}
    {incomplete&&<p role="alert">{uiText("当前范围的目录未读完，暂时无法调整。")}<button disabled={busy} onClick={refresh}>{uiText("刷新目录")}</button></p>}
    {!row||!editable(row)?<p role="status">{pending?uiText("正在核对原记录…"):uiText("暂时无法整理这条记录。请检查当前账号、可见范围和原会话。")}</p>:<>
      <Summary row={row} label={follow?uiText("要追踪的问题"):uiText("当前记录")}/>
      {mode==='options'&&!action&&<div className="qg-options">
        {follow&&!incomplete&&row.canCreate!==false&&(row.organizationProject?
          <Link to={projectUrl(row.organizationProject,'research','organization')+'&followExecution='+encodeURIComponent(row.code!)}>
            <FolderPlus size={17}/>{uiText("新建本项目的共享研究") + " "}<ArrowRight size={16}/></Link>:
          <button onClick={()=>setMode('new')}><FolderPlus size={17}/>{uiText("新建个人研究草稿")}</button>)}
        <button onClick={()=>{setMode('pick');setAction('link');}}><GitBranch size={17}/>{follow?uiText("选择已有开题作为新一期"):uiText("把本次开题归到另一题或单列一期")}</button>
        {follow?<p>{uiText("新建时从空白问题开始。个人研究存稿后、组织研究准备好执行后，再确认关联。也可以直接选择同一范围的已有开题。")}</p>:<>
          {(row.is_reference||row.report||row.record_state==='submitted_answer')&&<button onClick={()=>setAction(row.is_reference?'unpin':'pin')}><Bookmark size={16}/>{labels[row.is_reference?'unpin':'pin']}</button>}
          {row.question_relation!=='separate'&&<button onClick={()=>setAction('separate')}>{uiText("独立收纳这次开题")}</button>}
          {row.question_relation&&row.question_relation!=='auto'&&<button onClick={()=>setAction('reset')}>{uiText("恢复默认收纳")}</button>}
        </>}
      </div>}
      {mode==='new'&&<NewPersonalEdition row={row} busy={busy} setBusy={setBusy} saved={saved}/>}
      {mode==='pick'&&<>
        {!created&&<>
          <p>{follow?uiText("选择要放到这个问题下的新一期。"):uiText("选择本次开题要归入的问题。")}{uiText("只列同一范围内的其他开题，同题同日也可以单列一期。")}</p>
          <label className="qg-find"><Search size={16}/><input type="search" aria-label={uiText("搜索可关联的开题")} placeholder={uiText("搜问题、旧标题或编号")} value={query} disabled={busy} onChange={e=>{search(e.target.value);choose('');}}/></label>
          <div className="qg-choices">
            {[...choices.values()].map(r=><label key={r.key}><input type="radio" name="opening" value={r.key} checked={r.key===chosen} disabled={busy} onChange={()=>choose(r.key)}/>
              <span><strong>{r.question||r.title}</strong><small>{recordName(r)} · {day(r.research_as_of||r.date)} · {r.code?.slice(-8)}</small></span></label>)}
            {!choices.size&&<p>{pending?uiText("正在读取同范围开题…"):uiText("暂时没有可选开题。请检查搜索词、项目归属与资助范围。")}</p>}
          </div>
        </>}
        {created&&!selected&&!pending&&<p>{uiText("暂未读到刚才的记录。")}<button disabled={busy} onClick={refresh}>{uiText("重新读取目录")}</button></p>}
        {selected&&<Summary row={selected} label={follow?uiText("将作为新一期"):uiText("归入这个问题")}/>}
        {chosen&&!valid&&<p role="status">{pending?uiText("正在核对本次开题…"):uiText("尚不能关联。请确认两条记录均可访问、属于不同开题，且项目归属和资助范围一致。已保存的记录会保留。")}</p>}
      </>}
      {action&&<div className="qg-confirm">
        {moved&&source&&<p>{uiText("这次开题共有") + " "}{sameOpening.length}{" " + uiText("条可见记录，将一起")}{action==='link'?uiText("作为单独一期收纳"):labels[action]}。{pending&&uiText("目录还在读取。")}</p>}
        {!moved&&<p>{action==='pin'?uiText("本题将优先打开这条参考记录。原来的参考选择会被替换，提交状态保持不变。"):uiText("本题将恢复按成果和时间展示。")}</p>}
        <button className="qg-primary" disabled={busy||pending||incomplete||(action==='link'&&!valid)} onClick={()=>void apply()}>{busy?uiText("正在保存…"):uiText("确认")+labels[action]}</button>
      </div>}
      {!created&&(mode!=='options'||action)&&<button className="qg-back" disabled={busy} onClick={()=>{setMode('options');setAction(null);choose('');setError('');}}>{uiText("返回选择")}</button>}
    </>}
  </dialog>;
}

// A separate blank composer leaves any unfinished regular draft, its files and
// the original study untouched. Only the funding scope can be reused.
function NewPersonalEdition({row,busy,setBusy,saved}:{row:ResearchRecord;busy:boolean;setBusy:(value:boolean)=>void;saved:(key:string)=>void}){
  const projects=useWorkspaceProjects(),lock=useRef(false);
  const [detail,setDetail]=useState<Session>(),[question,setQuestion]=useState(''),[exclude,setExclude]=useState(false);
  const [error,setError]=useState(''),[created,setCreated]=useState(''),[uncertain,setUncertain]=useState(false);
  useEffect(()=>{
    let active=true;
    void Promise.all([sessionsApi.state(row.thread!),sessionsApi.config()]).then(([s,config])=>{
      if(!active)return;
      if(!s||s.thread_id!==row.thread||s.business_task_id)throw Error(uiText("此类研究有单独的任务范围，请在原任务内处理。"));
      if(s.question_scope_id&&s.question_scope_id!==row.question_scope_id)throw Error(uiText("原研究的范围已变化，请关闭后刷新目录。"));
      if(s.sponsorship&&!s.sponsorship.project_id)throw Error(uiText("未能确认资助项目，请重新核对原研究。"));
      if(config.review_copy||!config.fresh_research_enabled)throw Error(uiText("当前工作台未开放新个人研究。"));
      setDetail(s);
    }).catch(e=>{if(active)setError(message(e));});
    return ()=>{active=false;};
  },[row.thread,row.question_scope_id]);
  const [effort,setEffort]=useState('default');
  const [model,setModel]=useState(defaultExecution.model);
  const personal=usePersonalModels(!!detail&&!detail.sponsorship,'research',model,{value:effort,change:setEffort,disabled:busy||uncertain});
  const choice=useSponsoredModel(detail?.sponsorship?{project_id:detail.sponsorship.project_id}:undefined,'research',{
    disabled:busy||uncertain,editing:!!question.trim(),
  });
  const project=projects.index.assignments[row.thread!];
  async function create(){
    if(!detail||lock.current||uncertain||choice.draftBlocked||personal.invalid||!question.trim())return;
    lock.current=true;setBusy(true);setError('');
    let id='';
    try{
      if(project&&!projects.index.projects.some(p=>p.id===project))throw Error(uiText("请先核对个人项目归属。"));
      const sponsor=detail.sponsorship?.project_id;
      const made=await sessionsApi.create({mode:'research',...(project?{personal_project_id:project}:{}),title:Array.from(question.trim()).slice(0,100).join(''),question:question.trim(),defer_start:true,
        ...(exclude?{exclude_research_history:true}:{}),...(sponsor?{sponsorship:choice.value}:{}),
        ...(!sponsor&&personal.wireEffort?{reasoning_effort:personal.wireEffort}:{}),
        execution:choice.value?sponsoredExecution(choice.value):{...defaultExecution,model}});
      id=made.thread_id;
      if(!id)throw Error(uiText("没有收到草稿编号。"));
      setCreated(id);
      if(project)await projects.reload();
      saved(id);
    }catch(e){setUncertain(true);setError(message(e)+(id?'':(" " + uiText("请先刷新目录核实是否已存稿，避免重复创建。"))));}
    finally{setBusy(false);lock.current=false;}
  }
  return <div className="qg-create">
    {error&&<p role="alert">{error}</p>}
    {projects.error&&<p role="alert">{projects.error} <button disabled={busy} onClick={()=>void projects.reload()}>{uiText("重新核对项目")}</button></p>}
    {created&&<a href={'/workspace/session?'+new URLSearchParams({thread:created,view:'report'})}>{uiText("打开已保存草稿")}</a>}
    {!detail&&!error&&<p role="status">{uiText("正在核对个人项目和资助范围…")}</p>}
    {detail&&<>
      {choice.panel}
      {!detail.sponsorship&&<div className="ma-choice"><div className="ma-controls">
        <label>{uiText("研究模型")}<select value={model} disabled={busy||uncertain} onChange={e=>{setModel(e.target.value as typeof model);setEffort('default');}}>{personal.options}</select></label>
        {personal.picker}
      </div>{personal.notice}</div>}
      <label>{uiText("本期研究问题")}<textarea rows={4} maxLength={16000} value={question} disabled={busy||uncertain} onChange={e=>setQuestion(e.target.value)} placeholder={uiText("写下新一期要核对的变化、时间范围和问题")}/></label>
      <p>{uiText("保存到「")}{row.project}{uiText("」，仅本人可见。使用普通研究，")}{detail.sponsorship?uiText("沿用同一组织项目资助"):uiText("使用个人研究通道")}{uiText("。不复制旧稿、附件或前题指定来源。保存后可以补充资料，启动时才检查额度和调用模型。")}</p>
      <label><input type="checkbox" checked={exclude} disabled={busy||uncertain} onChange={e=>setExclude(e.target.checked)}/>{uiText("本期不查历史研究、收藏和研究记忆")}</label>
      <p>{uiText("默认允许按权限查找相关历史。这项选择在存稿后固定。")}</p>
      <button className="qg-primary" disabled={busy||uncertain||choice.draftBlocked||personal.invalid||!projects.ready||!!projects.error||projects.saving||!question.trim()} onClick={()=>void create()}>{busy?uiText("正在存稿…"):uiText("保存草稿，下一步确认关联")}</button>
    </>}
  </div>;
}
