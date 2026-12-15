import { uiText } from '../i18n/locale';
import ResearchMarkdown from './ResearchMarkdown';
import {deskUrl} from './ProjectThreads';
import {useProjectDirectory,type DirectoryPage} from './projectReads';
import {usePage,useThreadRow} from './directoryPages';
import {useRef,useState} from 'react';
import {useSearchParams} from 'react-router';
import {ArrowRight,BookOpen,Flag,FolderPlus,History,MessageSquare,Pencil,Plus,RefreshCw,Search,Target} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {chars,dateLabel,failure,kindName,newWorkUrl,partName,shortVersion,threadUrl,turnKeys,turnUrl,workPath,
  type ProjectWork as Directory,type WorkItem,type WorkOrigin,type WorkRecord} from '../api/projectWork';
import {projectUrl} from './ProjectNavigation';
import {Marks,WorkDialog} from './WorkDialog';
import {WorkCapture} from './WorkCapture';
import {WorkReader} from './WorkReader';
import {WorkTurnReader} from './WorkTurnReader';
import {WorkPicker} from './WorkPicker';

const filters=[['all',uiText("全部")],['important',uiText("重要")],['tracking',uiText("跟踪中")],['adopted',uiText("我已采用")],['recall',uiText("可供查找")]] as const;
const events={create:'整理了内容',update:'调整了整理设置',remove:'移除了整理记录',goal:'更新了项目目标'};
const time=(v?:string)=>Date.parse(v||'')||0;
export const recordOrigin=(r:WorkRecord):WorkOrigin=>({kind:r.kind,thread_id:r.thread_id,title:r.title,
  checkpoint_id:r.checkpoint_id,dialogue_sha256:r.dialogue_sha256,part:r.has_report?'report':'dialogue'});
function recordStatus(r:WorkRecord){
  if(r.status==='busy'||r.status==='running')return uiText("运行中");
  if(r.status==='error'||r.status==='failed')return uiText("执行失败");
  if(r.is_draft||r.phase==='draft'||r.status==='draft')return uiText("草稿");
  if(r.artifact_status==='submitted')return uiText("已提交");
  if(r.status==='interrupted')return uiText("已暂停，查看详情");
  if(r.phase==='human_review'||r.phase==='ready_for_human_review')return uiText("人工复核阶段");
  return r.has_report?uiText("已有报告"):uiText("已记录");
}

function IndexedTurns({project,base,row,open,query}:{project:string;base:DirectoryPage;row:WorkRecord;open?:(o:WorkOrigin)=>void;query:string}){
  const [expanded,set]=useState(false);
  const {record,pending,error}=useThreadRow(project,base,expanded?row.thread_id:'');
  if(!base.view)return <Turns record={row} open={open} query={query}/>;
  if(!row.checkpoint_id)return null;
  return <div><button aria-expanded={expanded} onClick={()=>set(v=>!v)}>{expanded?uiText("收起逐轮记录"):uiText("逐轮查看")}{row.question_count?' · '+row.question_count+(" " + uiText("次提问")):''}</button>
    {expanded&&(pending?<p role="status">{uiText("正在读取本次问答…")}</p>:error||!record||record.checkpoint_id!==row.checkpoint_id?
      <p role="alert">{error||uiText("会话版本已变化，请刷新清单。")}</p>:record.turns?.length?
      <Turns record={record} open={open} query={query} inline/>:<p>{uiText("本次没有可查看的轮次。")}</p>)}</div>;
}

function Turns({record,open,query,inline}:{inline?:boolean;record:WorkRecord;open?:(o:WorkOrigin)=>void;query:string}){
  const [limit,more]=useState(8),[params]=useSearchParams();
  const turns=record.turns||[];
  if(!turns.length)return null;
  const all=turns.map((turn,i)=>({turn,i})).reverse();
  const hits=query?all.filter(({turn:t})=>[t.question,t.last_answer].join(' ').toLocaleLowerCase().includes(query)):[];
  const rows=hits.length?hits:all;
  const body=<>
    {rows.slice(0,limit).map(({turn:t,i})=><div className="wk-turn" key={i}>
      <small>{uiText("第") + " "}{i+1}{" " + uiText("轮")}</small><p>{t.question||uiText("会话开始时的答复")}</p>
      <ResearchMarkdown>{t.last_answer||uiText("本轮还没有可显示的最终回答。")}</ResearchMarkdown>
      <div className="wk-actions">
        {turnUrl(params,record,t)&&<a href={turnUrl(params,record,t)!} target="_blank" rel="noopener noreferrer">{uiText("本轮原文")}</a>}
        {open&&record.checkpoint_id&&<button onClick={()=>open({...recordOrigin(record),part:'dialogue',turn:t})}>{uiText("查看原文并整理这一轮")}</button>}
      </div>
    </div>)}
    {rows.length>limit&&<button onClick={()=>more(n=>n+8)}>{uiText("查看更早的问答")}</button>}
  </>;
  return inline?<div className="wk-turns">{body}</div>:<details className="wk-turns" open={hits.length>0||undefined}>
    <summary>{uiText("逐轮查看 ·") + " "}{turns.length}{" " + uiText("轮")}{hits.length?(uiText("，匹配") + " ")+hits.length+(" " + uiText("轮")):''}</summary>{body}</details>;
}
function GoalEditor({project,work,close,done}:{project:string;work:Directory;close:()=>void;done:()=>void}){
  const [text,setText]=useState(work.current_goal||''),[reason,setReason]=useState(''),[busy,setBusy]=useState(false);
  const lock=useRef(false);
  const [error,warn]=useState(''),[latest,review]=useState<Directory>();
  async function compare(){
    try{
      const data=await assetRequest<Directory>(workPath(project)+'?view=records&limit=1');
      if(data.project?.id!==project)throw Error(uiText("暂时无法核对项目。"));
      review(data);warn('');
    }catch(e){review(undefined);warn(failure(e));}
  }
  async function save(){
    if(lock.current||error||!text.trim()||!reason.trim()||chars(text.trim())>500||chars(reason.trim())>500)return;
    lock.current=true;setBusy(true);
    try{
      await assetRequest(workPath(project)+'/goal','PUT',{revision:latest?.revision??work.revision,text:text.trim(),reason:reason.trim()});
      done();
    }catch(e){review(undefined);warn(failure(e)+(" " + uiText("输入已保留。请读取最新目标，确认是否已经保存。")));}
    finally{lock.current=false;setBusy(false);}
  }
  return <WorkDialog title={uiText("更新项目目标")} caption={uiText("保留之前的目标和变更原因")} close={close} locked={busy}>
    <form className="wk-form" onSubmit={e=>{e.preventDefault();void save();}}>
      <label>{uiText("当前要解决的问题")}<textarea rows={4} required value={text} disabled={busy} onChange={e=>setText(e.target.value)}/></label>
      <label>{uiText("为什么调整")}<textarea rows={3} required value={reason} disabled={busy} placeholder={uiText("写下新发现、范围变化或这次转向的原因")} onChange={e=>setReason(e.target.value)}/></label>
      <small>{uiText("每项最多 500 字。保存后可在项目动态回看。")}</small>
      {error&&<p role="alert">{error} <button type="button" onClick={()=>void compare()}>{uiText("读取最新目标")}</button></p>}
      {latest&&<p role="status">{uiText("项目当前目标为「")}{latest.current_goal||uiText("未填写")}{uiText("」。请核对后再保存。")}</p>}
      <button className="wk-primary" disabled={busy||!!error||!text.trim()||!reason.trim()||chars(text.trim())>500||chars(reason.trim())>500}>{uiText("保存新目标")}</button>
    </form>
  </WorkDialog>;
}

export function ProjectWork({project,archived}:{project:string;archived:boolean}){
  const [params,setParams]=useSearchParams(),item=params.get('item')||'';
  const {data:base,error:baseError,refresh}=useProjectDirectory(project);
  const [cursor,setCursor]=useState<{scope:string;page:number;snapshot:string}>();
  const [notice,tell]=useState('');
  const [goal,editGoal]=useState(false),[pick,choose]=useState(false),[origin,capture]=useState<WorkOrigin>();
  function nav(changes:Record<string,string>,replace=false){
    setParams(prev=>{
      const next=new URLSearchParams(prev);
      if(!('page' in changes)&&!('item' in changes))next.delete('page');
      for(const [key,value] of Object.entries(changes))if(value)next.set(key,value);else next.delete(key);
      return next;
    },{replace});
  }
  const read=(id:string)=>nav({item:id,section:params.get('section')||'records'});
  const section=params.get('section');
  const tab=section==='events'||section==='items'?section:!section&&item?'items':'records';
  const query=params.get('find')||'',needle=query.trim().toLocaleLowerCase();
  const filter=params.get('mark')||'all',tag=params.get('tag')||'';
  const selected=filters.find(([key])=>key===filter)?.[0]||'all';
  const indexed=!!base?.view,size=indexed?30:20;
  const requested=Math.min(1000000,Math.max(1,Math.floor(Number(params.get('page'))||1)));
  const scope=JSON.stringify([project,tab,needle,tag,selected]);
  const snapshot=cursor?.scope===scope&&cursor.page===requested?cursor.snapshot:'';
  const itemsView=tab==='items';
  const summary=usePage(project,base,tab==='events'?{view:'nodes'}:{view:'items',offset:'0',limit:'30'});
  const paged=tab!=='events'&&(requested>1||!!needle||itemsView&&(!!tag||selected!=='all'));
  const result=usePage(project,base,paged?{view:tab,offset:String((requested-1)*size),limit:String(size),query:query.trim(),
    ...(itemsView&&selected!=='all'?{mark:selected}:{}),...(itemsView&&tag?{tag}:{}),...(snapshot?{snapshot}:{})}:undefined);
  const head=indexed?summary.data:base;
  const selectedPage=paged?result.data:itemsView?head:base;
  const pending=indexed&&(result.pending||itemsView&&summary.pending||tab==='events'&&summary.pending);
  const pageError=result.error||summary.error;
  const work=base&&{...base,topics:head?.topics||[],items:(itemsView&&indexed?selectedPage:head)?.items||[],events:head?.events||[],
    records:(indexed&&tab==='records'?selectedPage:base)?.records||[]};
  const error=baseError;
  const topics=work?.topics?.map(t=>t.label)||[];
  const linked=useThreadRow(project,base,params.get('turn')||'');
  const search=(...values:(string|null|undefined)[])=>values.join(' ').toLocaleLowerCase().includes(needle);
  const items=(work?.items||[]).filter(v=>indexed||(selected==='all'||v[selected])&&(!tag||v.tags.includes(tag))&&
    search(v.title,v.note,v.source_title,v.preview,...v.tags)).sort((a,b)=>time(b.updated_at)-time(a.updated_at));
  const records=(work?.records||[]).filter(r=>indexed||search(r.title,r.question,r.last_question,r.last_answer,kindName(r.kind),recordStatus(r))||
    r.turns?.some(t=>search(t.question,t.last_answer)))
    .sort((a,b)=>time(b.updated_at)-time(a.updated_at));
  const changes=(work?.events||[]).filter(e=>search(e.title,e.reason,events[e.action])).sort((a,b)=>time(b.at)-time(a.at));
  const remote=indexed&&tab!=='events';
  const total=remote?selectedPage?.total||0:tab==='items'?items.length:tab==='events'?changes.length:records.length;
  const pages=Math.max(1,Math.ceil(total/size)),page=Math.min(pages,requested);
  function go(next:number){
    if(remote&&selectedPage?.snapshot)setCursor({scope,page:next,snapshot:selectedPage.snapshot});
    nav({page:String(next)});
  }
  const visible=<T,>(rows:T[])=>remote?rows:rows.slice((page-1)*size,page*size);
  const focus=head?.focus||[...(work?.items||[])].filter(v=>v.important||v.tracking).sort((a,b)=>time(b.updated_at)-time(a.updated_at));
  const tabs=[['records',uiText("工作清单"),base?.total??work?.records.length],['items',uiText("已整理"),head?.counts?.total??head?.items.length],['events',uiText("项目动态"),indexed&&tab!=='events'?undefined:work?.events?.length]] as const;
  function selectTab(section:string,mark='',topic=''){nav({section,mark,tag:topic,find:''});}
  function invalidate(){tell('');refresh(true);}
  function closeReader(){nav({item:'',revision:'',section:tab},true);}
  function closeTurn(){nav({...Object.fromEntries(turnKeys.map(k=>[k,''])),page:params.get('page')||''},true);}
  function excerptsChanged(){
    window.dispatchEvent(new CustomEvent('finsight-excerpts-changed',{detail:{project}}));
    window.dispatchEvent(new Event('finsight-project-change'));
  }
  function updated(removed:boolean){
    excerptsChanged();
    if(removed){closeReader();tell('已移除整理记录，原会话保留。');}
    refresh();
  }
  function saved(v:WorkItem){
    excerptsChanged();
    capture(undefined);nav({section:'items',mark:'',tag:'',find:'',page:''});
    tell('已保存「'+v.title+'」。');refresh();
  }
  return <section className="wk wk-project" aria-label={uiText("个人项目脉络")}>
    <div className="wk-actions wk-top">
      {!archived&&<>
        <a className="wk-primary" href={deskUrl(project)}>{uiText("会话与研究")}</a>
        <a className="wk-link" href={newWorkUrl(project,'conversation')}><MessageSquare size={16}/>{uiText("项目新对话")}</a>
        <a className="wk-link" href={newWorkUrl(project,'research')}><Plus size={16}/>{uiText("新建个人研究")}</a>
        <button onClick={()=>choose(true)}><FolderPlus size={16}/>{uiText("从已有会话整理")}</button>
      </>}
      <button className="wk-refresh" onClick={()=>{setCursor(undefined);refresh();}}><RefreshCw size={15}/>{uiText("刷新")}</button>
    </div>
    {notice&&<p role="status">{notice}</p>}
    {error?<p role="alert">{uiText("暂时无法读取项目脉络。")}{error}</p>:!work?<p role="status">{uiText("正在核对项目范围和各版本的读取权限…")}</p>:<>
      <div className="wk-goal">
        <div className="wk-bar"><strong><Target size={18}/>{uiText("当前目标")}</strong>{!archived&&<button onClick={()=>editGoal(true)}><Pencil size={14}/>{uiText("调整目标")}</button>}</div>
        <p>{work.current_goal||uiText("还没有写下目标。可以记录这段时间最想弄清的问题，之后再随研究进展调整。")}</p>
        <details><summary>{uiText("起点与目标变化 ·") + " "}{work.goals.length}</summary>
          {!work.goals.some(g=>g.mode!=='user'&&g.text===work.original_goal)&&<><h4>{uiText("最早可核对的项目说明")}</h4><p>{work.original_goal||uiText("当时没有记录说明。")}</p></>}
          {[...work.goals].sort((a,b)=>time(b.at)-time(a.at)).map((g,i)=><div className="wk-step" key={i}><small>{dateLabel(g.at)}{g.mode==='created'?(" " + uiText("· 建立项目")):g.mode&&g.mode!=='user'?(" " + uiText("· 最早可核对的项目说明")):''}</small><p>{g.text}</p><small>{g.reason}</small></div>)}
        </details>
      </div>
      {work.unavailable>0&&<p role="status">{uiText("有") + " "}{work.unavailable}{" " + uiText("项暂时无法核对，以下只显示当前可读内容。")}</p>}
      <div className="wk-layout">
        <section className="wk-main">
          <div className="wk-tabs" role="group" aria-label={uiText("查看项目工作")}>{tabs.map(([key,name,count])=>
            <button key={key} aria-pressed={tab===key} onClick={()=>selectTab(key)}>{name} <small>{count}</small></button>)}</div>
          {tab==='items'&&<div className="wk-chips">{filters.map(([key,name])=>
            <button key={key} aria-pressed={selected===key} onClick={()=>nav({mark:key})}>{name} {head?.counts?.[key==='all'?'total':key]??(indexed?'':key==='all'?work.items.length:work.items.filter(i=>i[key]).length)}</button>)}
            {tag&&<button aria-label={uiText("取消标签筛选")} onClick={()=>nav({tag:''})}>#{tag} ×</button>}</div>}
          <label className="wk-search"><Search size={16}/><input type="search" aria-label={uiText("搜索当前项目工作")} placeholder={tab==='records'?uiText("搜索标题、各轮问题、回答预览或状态"):tab==='items'?uiText("搜索标题、标签、备注或摘录预览"):uiText("搜索项目变化")}
            value={query} onChange={e=>nav({find:e.target.value},true)}/></label>
          <small>{tab==='records'?uiText("按会话查看原问题和结果。整理片段后，可在「已整理」中按版本查阅。"):tab==='items'?uiText("按保存时的版本阅读。重要、跟踪和本人采用可以分别调整。"):uiText("这里记录目标和整理操作的变化。")}</small>
          {pending&&<p role="status">{uiText("正在读取当前页…")}</p>}
          {(pageError||remote&&!pending&&requested>pages)&&<p role="alert">{pageError||uiText("目录已变化。")} <button onClick={()=>{setCursor(undefined);nav({page:""});refresh();}}>{uiText("重新读取第一页")}</button></p>}
          {!pending&&!pageError&&!total&&<div className="wk-empty">
            <BookOpen size={24}/><h3>{query||tag||selected!=='all'?uiText("当前筛选没有匹配内容"):tab==='records'?uiText("还没有归入本项目的会话"):tab==='items'?uiText("还没有整理过的内容"):uiText("还没有项目变化")}</h3>
            {query||tag||selected!=='all'?<button onClick={()=>selectTab(tab)}>{uiText("清除筛选")}</button>:
              !archived&&tab!=='events'&&<><p>{uiText("可以从新对话开始，也可以保留以前的一段判断、临时计算或整份报告。")}</p><button onClick={()=>choose(true)}>{uiText("选择已有会话")}</button></>}
          </div>}
          {tab==='records'?visible(records).map(r=><article key={r.thread_id} className="wk-row">
            <div className="wk-meta"><span>{kindName(r.kind)}</span><span>{recordStatus(r)}{r.has_report&&r.report_version?' · v'+r.report_version:''}</span>{!!r.answer_count&&<span>{r.answer_count}{" " + uiText("次回答")}</span>}<time>{dateLabel(r.updated_at)}</time></div>
            <h3><a href={threadUrl(r,r.has_report)}>{r.title||r.question||uiText("未命名工作")}</a></h3>
            {r.question&&r.question!==r.title&&<p className="wk-clamp">{r.question}</p>}
            {r.last_question&&r.last_question!==r.question&&<p className="wk-clamp"><strong>{uiText("最近问题")}</strong> {r.last_question}</p>}
            {r.last_answer&&<div className="wk-answer wk-clamp"><strong>{uiText("最近回答")}</strong><ResearchMarkdown>{r.last_answer}</ResearchMarkdown></div>}
            <div className="wk-actions"><a href={threadUrl(r,r.has_report)}>{r.has_report?uiText("打开报告"):uiText("打开会话")} <ArrowRight size={14}/></a>
              {r.evidence_url&&<a href={r.kind==='conversation'?threadUrl(r)+'&workEvidence=1':'/workspace/session?'+new URLSearchParams({thread:r.thread_id,view:'activity'})} title={uiText("前往原会话，查看当前可读的动作、资料和计算")}>{uiText("查阅过程与计算")}</a>}
              {!archived&&r.checkpoint_id&&<button onClick={()=>capture(recordOrigin(r))}>{uiText("整理整份或选段")}</button>}</div>
            <IndexedTurns project={project} base={base!} row={r} query={needle} open={archived?undefined:capture}/>
            {!!(r.saved?.length||work.items.some(v=>v.thread_id===r.thread_id))&&<div className="wk-chips"><small>{uiText("已整理")}</small>{(r.saved||work.items.filter(v=>v.thread_id===r.thread_id)).map(v=>
              <button key={v.id} onClick={()=>read(v.id)}>{v.title}</button>)}</div>}
          </article>):tab==='items'?visible(items).map(v=><article key={v.id} className="wk-row">
            <div className="wk-meta"><span>{partName(v.part)} · {v.source_title}</span><time>{dateLabel(v.updated_at)}</time></div>
            <h3><button className="wk-text" onClick={()=>read(v.id)}>{v.title}</button></h3>
            <Marks value={v}/>
            {v.note&&<p className="wk-note wk-clamp">{v.adopted?(uiText("我的采用说明 ·") + " "):''}{v.note}</p>}
            {v.preview&&<div className="wk-clamp"><ResearchMarkdown>{v.preview}</ResearchMarkdown></div>}
            <div className="wk-actions"><button onClick={()=>read(v.id)}>{uiText("查看原文")}{!archived?uiText("与整理"):''} <ArrowRight size={14}/></button>
              <small>{v.part==='report'&&v.report_version?uiText("报告 v")+v.report_version+' · ':''}{uiText("固定版本") + " "}<span title={v.checkpoint_id}>{shortVersion(v.checkpoint_id)}</span> · {(v.end-v.start).toLocaleString()}{" " + uiText("字符")}</small></div>
          </article>):visible(changes).map((e,i)=><div className="wk-step" key={i}>
            <small>{dateLabel(e.at)} · {events[e.action]}</small>
            {work.items.some(v=>v.id===e.id)?<button className="wk-text" onClick={()=>read(e.id)}>{e.title}</button>:<strong>{e.title}</strong>}
            {e.reason&&<p>{e.reason}</p>}
            {e.action!=='goal'&&typeof e.adopted==='boolean'&&<small>{uiText("当时的设置 ·") + " "}{[e.important?'重要':'',e.tracking?'跟踪中':'',e.adopted?'我已采用':'未标为采用',
                e.recall?'可供本项目查找':'不主动推荐',...(e.tags||[]).map(t=>'#'+t)].filter(Boolean).join(' · ')}
            </small>}
          </div>)}
          {pages>1&&<div className="wk-actions wk-pages"><button disabled={page<=1} onClick={()=>go(page-1)}>{uiText("上一页")}</button>
            <small>{page} / {pages}{" " + uiText("· 共") + " "}{total}{" " + uiText("项")}</small><button disabled={page>=pages} onClick={()=>go(page+1)}>{uiText("下一页")}</button></div>}
        </section>
        <aside className="wk-side">
          <section><h3><Flag size={16}/>{uiText("重点与跟踪")}</h3>
            {focus.length?focus.slice(0,5).map(v=><button className="wk-focus" key={v.id} onClick={()=>read(v.id)}>
              <small>{[v.important?'重要':'',v.tracking?'跟踪中':''].filter(Boolean).join(' · ')}</small>{v.title}</button>):<p>{uiText("整理时标为重要或加入跟踪，就能在这里随时回看。")}</p>}
            <div className="wk-actions"><button onClick={()=>selectTab('items','tracking')}>{uiText("全部跟踪")}</button><button onClick={()=>selectTab('items','adopted')}>{uiText("我已采用")}</button></div>
          </section>
          <section><h3>{uiText("项目分类")}</h3><div className="wk-chips">{work.topics.length?work.topics.map(t=>
            <button key={t.label} aria-pressed={tag===t.label} onClick={()=>selectTab('items','',tag===t.label?'':t.label)}>{t.label} · {t.count}</button>):<p>{uiText("给整理内容添加公司、行业或议题标签，同一条可以出现在多个分类里。")}</p>}</div></section>
          <section><h3>{uiText("相关入口")}</h3>
            <a href={projectUrl(project,'files')}>{uiText("项目资料") + " "}<ArrowRight size={14}/></a>
            <a href={projectUrl(project,'ongoing')}>{uiText("持续研究与跟踪表") + " "}<ArrowRight size={14}/></a>
            <a href={'/workspace/session?'+new URLSearchParams({view:'all',personalProject:project})}>{uiText("按研究问题查看") + " "}<ArrowRight size={14}/></a>
            <a href={projectUrl(project,'results')}>{uiText("全部项目成果") + " "}<ArrowRight size={14}/></a>
          </section>
          <section><h3><History size={16}/>{uiText("新会话怎样使用")}</h3><p>{uiText("从这里新建的对话和研究会归入本项目。助手可按问题相关性查找允许推荐的内容。旧判断仍需结合原始资料核实。")}</p></section>
        </aside>
      </div>
      {goal&&!archived&&<GoalEditor project={project} work={work} close={()=>editGoal(false)} done={()=>{editGoal(false);tell('项目目标已更新。');refresh();}}/>}
    </>}
    {item&&<WorkReader key={item+params.get("revision")} version={Number(params.get("revision"))||undefined} id={item} project={project} archived={archived} topics={topics} close={closeReader} changed={updated} invalid={invalidate}/>}
    {!item&&params.has('turn')&&<WorkTurnReader key={JSON.stringify(turnKeys.map(k=>params.getAll(k)))} project={project}
      params={params} record={linked.record} waiting={linked.pending||!work&&!error}
      close={closeTurn} invalid={invalidate} organize={archived?undefined:r=>{closeTurn();capture(r);}}/>}
    {pick&&!archived&&<WorkPicker project={project} assignedWork={()=>{choose(false);selectTab('records');refresh();}} assigned={work?.records||[]} close={()=>choose(false)} select={r=>{choose(false);capture(r);}}/>}
    {origin&&!archived&&<WorkCapture project={project} origin={origin} topics={topics} close={()=>capture(undefined)} onSaved={saved} onCommitted={invalidate} onInvalid={invalidate}/>}
  </section>;
}
