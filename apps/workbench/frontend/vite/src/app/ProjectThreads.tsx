import { uiText } from '../i18n/locale';
import {Archive,ArchiveRestore,Pin,PinOff} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {workPath} from '../api/projectWork';
import {useState} from 'react';
import {BookOpen,ChevronRight,MessageSquare,Plus,RefreshCw,Search} from 'lucide-react';
import {useProjectDirectory} from './projectReads';
import {usePage} from './directoryPages';
import {dateLabel,threadUrl,type WorkRecord} from '../api/projectWork';
import {projectUrl} from './ProjectNavigation';
import './project-launch.css';

export const deskUrl=(project:string)=>projectUrl(project,'research');
export function HistoryJump(){
  return <button className="pl-jump" type="button" onClick={()=>{
    const menu=document.querySelector<HTMLButtonElement>('.rd-rail .pw-mobile-menu[aria-expanded=false]');
    if(menu?.offsetWidth)menu.click();
    const list=document.querySelector<HTMLElement>('.rd-rail .pt-list, .pl-layout .pt-list');
    list?.focus({preventScroll:true});list?.scrollIntoView({block:'start'});
  }}>{uiText("查看项目历史 ↓")}</button>;
}
export const openThread=(r:WorkRecord)=>r.kind==='research'&&r.is_draft
  ?'/workspace/session?'+new URLSearchParams({thread:r.thread_id,view:'graph'}):threadUrl(r,false);

export function ProjectThreads({project,current,archived,embedded=false,revision='',onNew}:{
  project:string;current?:string;archived?:boolean;embedded?:boolean;revision?:string;onNew?:()=>void;
}){
  const [query,setQuery]=useState(''),[limit,more]=useState(8);
  const {data,error,loading:busy,refresh,activity}=useProjectDirectory(project,revision);
  const q=query.trim().toLowerCase(),base=data?.project.id===project?data:undefined;
  const [cursor,move]=useState<{project:string;query:string;offset:number;snapshot:string}>();
  const offset=cursor?.project===project&&cursor.query===q?cursor.offset:0;
  const [archive,showArchive]=useState(false),[notice,say]=useState('');
  const filtered=archive||!!base?.has_archive;
  async function file(r:WorkRecord,state:string){
    try{await assetRequest(workPath(project)+'/filing/'+r.thread_id,'PUT',{state,previous:r.filing||'normal'});say('');move(undefined);refresh(true)}
    catch(e){say((e as Error).message)}
  }
  const page=usePage(project,base,q||offset||filtered?{...(filtered?{shelf:archive?'archived':'active'}:{}),view:'records',offset:String(offset),limit:'30',query:query.trim(),
    ...(offset?{snapshot:cursor!.snapshot}:{})}:undefined);
  const loaded=base?.view&&(q||offset||filtered)?page.data:base;
  const rows=(loaded?.records||[]).filter(r=>loaded?.view||!q||[r.title,r.question,r.last_question,r.last_answer,...(r.turns||[]).map(t=>t.question)].join(' ').toLowerCase().includes(q))
    .sort((a,b)=>Number(b.filing==='pinned')-Number(a.filing==='pinned')||(b.updated_at||'').localeCompare(a.updated_at||''));
  const shown=loaded?.view&&((loaded.total??0)>30||offset)?30:limit;
  return <section className="pt-list" tabIndex={-1} onClick={e=>{if((e.target as Element).closest('a')){onNew?.();if(q){setQuery('');move(undefined);more(8)}}}} aria-label={uiText("本项目会话")}>
    {!archived&&!embedded&&<a className="pl-new" href={deskUrl(project)}><Plus size={17}/>{uiText("新建会话 · 聊天或研究")}</a>}
    <div className="pt-head"><strong>{uiText("项目会话") + " "}{base&&<small>{base.total??base.records.length}</small>}</strong>
      <button type="button" disabled={busy} title={uiText("刷新项目会话")} aria-label={uiText("刷新项目会话")} onClick={()=>{move(undefined);refresh();}}><RefreshCw size={14}/></button></div>
    {notice&&<p role="alert">{notice}</p>}{(archive||base?.has_archive)&&<button onClick={()=>{showArchive(!archive);move(undefined)}}>{archive?uiText("返回活动会话"):uiText("查看已归档会话")}</button>}
    {(!!base?.records.length||!!query)&&<label className="pt-search"><Search size={15}/><input aria-label={uiText("搜索项目会话")} placeholder={uiText("搜索对话或研究")} value={query} onChange={e=>{setQuery(e.target.value);move(undefined);more(8);}}/></label>}
    {error&&<p role="alert">{error}{uiText("，可重试或打开项目脉络。")}</p>}
    {page.error&&<p role="alert">{page.error} <button onClick={()=>{move(undefined);refresh(true);}}>{uiText("重新读取目录")}</button></p>}
    {(page.pending||busy&&!loaded)&&<p role="status">{uiText("正在读取会话…")}</p>}
    {loaded&&!rows.length&&<p>{q?uiText("没有匹配的会话。"):archived?uiText("没有可查看的会话。"):uiText("还没有会话。发出第一个问题后，可以在这里继续。")}</p>}
    {rows.slice(0,shown).map(r=>{
      const chat=r.kind==='conversation',active=r.thread_id===current,title=r.title||r.question||uiText("未命名会话");
      const running=(chat?activity.get(r.thread_id):undefined)??(r.status==='busy');
      const action=active?uiText("当前"):chat?uiText("继续对话"):r.is_draft?uiText("继续草稿"):r.status==='busy'?uiText("看进展"):r.has_report?uiText("阅读报告"):uiText("打开研究");
      const pinned=r.filing==='pinned',stored=r.filing==='archived';
      return <div className="ss-thread" key={r.thread_id}><a className="pt-item" aria-current={active?'page':undefined} href={openThread(r)} title={r.question||title}>
        <span>{chat?<MessageSquare size={14}/>:<BookOpen size={14}/>}{chat?uiText("对话"):uiText("研究")} · {dateLabel(r.updated_at).slice(0,10)}</span>
        <b>{pinned&&<Pin size={12}/>}{title}</b>{embedded&&(r.is_draft||running)&&<small className="pt-kind">{running?uiText("运行中"):uiText("草稿")}</small>}<span className="pt-go">{action}<ChevronRight size={13}/></span>
      </a>{!archived&&<span className="ss-file">{!stored&&<button aria-label={(pinned?(uiText("取消置顶") + " "):(uiText("置顶") + " "))+title} title={pinned?uiText("取消置顶"):uiText("置顶")} onClick={()=>file(r,pinned?'normal':'pinned')}>{pinned?<PinOff/>:<Pin/>}</button>}<button aria-label={(stored?(uiText("恢复") + " "):(uiText("归档") + " "))+title} title={stored?uiText("恢复会话"):uiText("归档会话")} onClick={()=>file(r,stored?'normal':'archived')}>{stored?<ArchiveRestore/>:<Archive/>}</button></span>}</div>;
    })}
    {rows.length>shown&&<button type="button" onClick={()=>more(limit+20)}>{uiText("显示更多（剩") + " "}{rows.length-shown}）</button>}
    {loaded?.view&&(offset>0||loaded.next_offset!=null)&&<div className="pt-pages">
      <button disabled={!offset} onClick={()=>{move({project,query:q,offset:Math.max(0,offset-30),snapshot:loaded.snapshot!});more(30);}}>{uiText("上一页")}</button>
      <small>{offset+1}–{offset+Math.min(shown,rows.length)} / {loaded.total}</small>
      <button disabled={loaded.next_offset==null} onClick={()=>{move({project,query:q,offset:loaded.next_offset!,snapshot:loaded.snapshot!});more(30);}}>{uiText("下一页")}</button>
    </div>}
    {!!loaded?.unavailable&&<small>{uiText("部分记录暂时无法读取")}</small>}
    <a className="pt-all" href="/workspace/assistant?history=all">{uiText("查找其他对话 →")}</a>
    <a className="pt-all" href={projectUrl(project,'work')}>{uiText("查看项目脉络与完整记录 →")}</a>
  </section>;
}
