import { uiText } from '../i18n/locale';
import {UsedVersions} from './RoundStream';
import {useEffect,useState,type ReactNode} from 'react';
import {ArrowUp,FileText,Paperclip,PencilLine,Plus} from 'lucide-react';
import {sessionsApi,type ResearchConfiguration,type Session} from '../api/reportSessions';
import {modelName,fixedEffort} from '../api/modelDisplay';
import {failure} from '../api/projectWork';
import {executionModeName} from './ExecutionPicker';
import {ProjectThreads,HistoryJump} from './ProjectThreads';
import {FixedHistoryScope} from './HistoryScope';
import {SponsoredRecord} from './Sponsorship';
import {ProjectComposer} from './ProjectComposer';
import {requestedDay} from './ResearchDate';
import {carriedLimit,pendingCheck,verifySaved} from './launchChecks';
import type {useThreadModel} from './SponsoredModels';

type Props={
  session:Session;config:ResearchConfiguration|null;project:string;name?:string;archived?:boolean;
  fixed:ReturnType<typeof useThreadModel>;busy:boolean;start:()=>Promise<void>;upload:(file:File)=>Promise<void>;
  extras:ReactNode;returnToReport?:()=>void;
};
export function PreparedStudy({session:s,config,project,name,archived,fixed,busy,start,upload,extras,returnToReport}:Props){
  const [edit,setEdit]=useState<'keep'|'hint'|null>(returnToReport?'keep':null);
  const [ack,confirm]=useState(''),[error,warn]=useState(''),[checking,check]=useState(true),[retry,refresh]=useState(0);
  const day=s.research_as_of?.slice(0,10)||'',hint=requestedDay(s.question||''),different=!!hint&&hint!==day;
  const files=s.attachments||[],mode=s.sponsorship?'普通研究':s.execution?executionModeName[s.execution.mode]:'原研究配置';
  const model=s.sponsorship?fixed.label:modelName(s.execution?.model)+' · 思维强度 · '+fixedEffort(s.reasoning_effort);
  const limit=fixed.row&&fixed.currency&&fixed.provider?{model:fixed.model,strength:fixed.strength||s.reasoning_effort||'default',
    currency:fixed.currency,provider:fixed.provider,limit:carriedLimit(fixed.row.limit_micros,fixed.row.used_micros,fixed.row.held_micros)}:undefined;
  const special=s.sponsorship&&s.execution?.mode!=='normal'||s.asset_context||s.asset_input_revision||s.business_task_id||s.studio_assistant_id||s.research_guidance?.length;
  const unavailable=archived?uiText("项目已归档。"):special?uiText("此题有专属配置、补充要求或交接资料，请从原入口核对后另开。"):
    s.personal_project_id&&project!==s.personal_project_id?uiText("正在核对项目归属。"):
    !s.question?uiText("没有可复用的完整题目。"):s.sponsorship&&!limit?uiText("需先核对本会话的资助与限额。"):
    !config?.supports_research_as_of?uiText("当前服务暂不能指定新稿的资料截止日。"):'';
  const stopped=archived||s.execution_closed||s.record_state==='closed'||s.record_state==='unknown';
  const reason=stopped?uiText("该记录无法直接启动。"):s.project_access_error||
    (s.project_materials_ready===false?uiText("资料还没有准备完成。"):files.some(f=>f.access_status&&f.access_status!=='active')?uiText("有资料已不可用，请核对来源。"):
    fixed.blocked?uiText("本会话暂时不能启动，请核对模型和额度。"):
    !s.sponsorship&&config?.personal_key_required&&!config.personal_key_configured?uiText("请先配置个人密钥。"):'');
  useEffect(()=>{
    if(returnToReport)return;
    let live=true;check(true);warn('');
    void (async()=>{const pending=pendingCheck(s.thread_id);if(pending)await verifySaved(s,pending);})()
      .catch(e=>{if(live)warn(failure(e));}).finally(()=>{if(live)check(false);});
    return ()=>{live=false;};
  },[s.thread_id,s.attachments?.length,retry]);
  return <div className="pl-scroll"><div className="pl-layout">
    <div className="pl-main">
      {edit&&!unavailable?<ProjectComposer key={s.thread_id} project={project} source={s} limit={limit} config={config} useHint={edit==='hint'}
        cancel={returnToReport||(()=>setEdit(null))}/>:returnToReport?<><p role="status">{unavailable}</p><button onClick={returnToReport}>{uiText("返回原研究")}</button></>:
      <>
        <div className="pl-heading"><h1>{uiText("继续研究草稿")}</h1>{project&&<HistoryJump/>}<span className="pl-status">{uiText("已保存 · 尚未启动")}</span></div>
        <article className="pl-paper">
          <UsedVersions project={project} refs={s.desk_refs}/>
          <div className="pl-question">{s.question||s.title}</div>
          <div className={s.sponsorship?'pl-facts sp-record':'pl-facts'}><span>{mode}</span><span>{model}</span><span>{uiText("研究资料截止日") + " "}<b>{day||uiText("未记录")}</b></span>
            <span>{files.length}{" " + uiText("份附件")}</span></div>
          {!unavailable&&<div className="pl-fixed-note">{uiText("要换模型、思维强度或截止日，可另存新稿。原稿和资料会保留。")}</div>}
          {different&&<div className="launch-warning" role="alert">
            <strong>{uiText("题目要求截至") + " "}{hint}{uiText("，这份草稿")}{day?(uiText("固定为") + " ")+day:uiText("未记录日期")}。</strong>
            {!unavailable&&<button className="pl-primary" disabled={busy} onClick={()=>setEdit('hint')}>{uiText("按") + " "}{hint}{" " + uiText("另开草稿")}</button>}
            <label><input type="checkbox" checked={ack===day+'|'+hint} onChange={e=>confirm(e.target.checked?day+'|'+hint:'')}/>{uiText("仍按原稿日期开始，已核对资料时间")}</label>
          </div>}
          {error&&<p role="alert">{error} <button onClick={()=>refresh(v=>v+1)}>{uiText("重新核对")}</button></p>}
          {reason&&<p role="status">{reason}</p>}
          <div className="pl-actions">
            <small>{s.sponsorship?uiText("使用组织额度"):uiText("使用个人渠道")} · {s.exclude_research_history?uiText("不查历史"):uiText("可查授权历史")}</small>
            <button disabled={busy||!!unavailable} onClick={()=>setEdit('keep')}> <PencilLine size={15}/>{uiText("改题目、模型或日期")}</button>
            <button className="pl-primary" disabled={busy||checking||!!error||!!reason||different&&ack!==day+'|'+hint} onClick={()=>void start()}>
              {busy?uiText("操作中…"):uiText("开始研究")}<ArrowUp size={16}/></button>
          </div>
        </article>
        {unavailable&&<small>{unavailable}</small>}
        {s.sponsorship&&<div className="pl-cost"><SponsoredRecord value={s.sponsorship} model={fixed.cost}/></div>}
        {s.exclude_research_history&&<FixedHistoryScope/>}
        <section className="pl-files">
          <div className="pl-heading"><h2>{uiText("本次资料") + " "}<small>{files.length}</small></h2>
            <label className="pl-upload"><Paperclip size={15}/>{uiText("添加附件")}<input type="file" aria-label={uiText("补充本任务资料")} disabled={busy}
              accept=".pdf,.docx,.md,.txt,.csv,.html,.htm,.png,.jpg,.jpeg,.webp" onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void upload(f);}}/></label>
          </div>
          {files.map(f=><a key={f.document_id} href={'/api/v1/research-sessions/'+encodeURIComponent(s.thread_id)+'/attachments/'+encodeURIComponent(f.document_id)}>
            <FileText size={16}/><span>{f.name}</span><small>{f.access_status&&f.access_status!=='active'?uiText("不可用"):f.project_origin?uiText("项目快照"):uiText("本次上传")} · {f.sections}{" " + uiText("节")}</small></a>)}
          {s.project_financial_data&&<p>{uiText("财务快照 ·") + " "}{s.project_financial_data.project_origin.ticker}</p>}
          {!files.length&&!s.project_financial_data&&<p>{uiText("没有手选附件。研究仍可按权限查阅资料库。")}</p>}
        </section>
        <details className="pl-extra"><summary>{uiText("项目归属、底稿与更多设置")}</summary>{extras}</details>
      </>}
    </div>
    {project?null:
      <div className="pl-side"><a className="pl-new" href="/workspace/session?view=new"><Plus size={16}/>{uiText("新建研究")}</a>
        <a href="/workspace/assistant">{uiText("新建对话")}</a><a href="/workspace/session?view=all">{uiText("我的研究")}</a></div>}
  </div></div>;
}
