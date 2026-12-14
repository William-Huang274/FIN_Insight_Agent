import {RoundStream} from './RoundStream';
import {Unsettled} from './ReservationDetails';
import type {UnsettledCall} from '../api/modelAccess';
import {LiveResearch,RequestFailure,useSnapshots} from './GenerationStatus';
import {currentGeneration,generation} from './researchActivity';
import {useEvidence} from './evidence';
import {actionSummary,EvidencePanel,ActionSources} from './EvidencePanel';
import {ActivityFilters,type ActivityFilter,showsActivity} from './ActivityFilters';
import {sourceLabel} from './researchActivity';
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ChevronDown, FileText, Radio, Square } from "lucide-react";
import {activities} from './researchActivity';
import {CallActivity,CurrentActivity} from './ActivityTimeline';
import {HistoryActivity} from './HistoryActivity';
import './activity.css';
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from "remark-gfm";
import { sessionsApi, type Event, type Session } from "../api/reportSessions";
import { branchName, claimLabel } from "./researchLabels";
import { executionModeName } from "./ExecutionPicker";
import { useSearchParams } from "react-router";
import { ContextUsage } from "./ContextUsage";
import { PublicActivity } from "./PublicActivity";
import { TaskOutcomeCard } from "./TaskOutcomeCard";
import { ResearchFeedback } from "./ResearchFeedback";

const statusName = (s: string) => ({planned:"已计划", ready:"待执行", needs_attention:"待处理", running:"执行中", pending:"等待执行", success:"运行完成", interrupted:"已停止 / 到达等待点", error:"执行失败", submitted:"底稿已提交", handoff:"已交接结果"} as Record<string,string>)[s] || s;
const needsAttention = (phase?: string) => phase === "research_needs_attention";
const actionName = (s?: string) => ({ask:"追问", revise:"修订", research:"新研究", orientation:"Lead 预研究", continue_remaining:"继续研究", abandon_failed_question:"结束失败追问", return_stopped_question:"返回审阅"} as Record<string,string>)[s || ""] || "任务操作";
const nodeName = (s: string) => branchName[s.replace(/^specialist:/, "").split("_")[0]] || ({history:"历史查阅",research:"研究流程",writer:"报告写作与修订", quick_writer:"追问研究者", specialist:"研究者", lead:"研究负责人", research_configuration:"研究配置", verifier:"底稿核验", report_verifier:"报告复核", counter:"反证审查", synthesis:"综合研究", research_verifier:"判断复核", human_guidance:"用户补充意见", responsibility_router:"责任分派"} as Record<string,string>)[s] || `研究节点 ${s}`;
const toolName = (s: string) => sourceLabel(s) || ({read_current_source:"读取引用来源", read_current_report:"阅读当前报告", read_current_workpaper:"阅读研究底稿", research_artifact_catalog:"查看资料目录", read_source_document:"检索和阅读文献", query_company_financial_facts:"查询财务数据", calculate_research_metric:"核算研究指标", report_research_progress:"更新研究进展", submit_answer:"提交回答", submit_case_report:"提交报告", submit_report_edits:"提交报告修改"} as Record<string,string>)[s] || `调用工具 ${s}`;

/** Native events rendered as a conversation; public commentary is distinct from private reasoning. */
export function RunWorkspace({ session, events, connected, refresh, onReport,unsettled,currency,hidePreview }: { hidePreview?:boolean;unsettled?:UnsettledCall[];currency?:string;session: Session; events: Event[]; connected: boolean; refresh:()=>Promise<void>; onReport:()=>void }) {
  const [, setParams] = useSearchParams();
  const [chosenRun, setChosenRun] = useState(""); const [actor, setActor] = useState("");
  const [query, setQuery] = useState(""); const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false); const [notice, setNotice] = useState("");
  const [follow, setFollow] = useState(false); const [newEvents, setNewEvents] = useState(false);
  const history = useRef<HTMLDetailsElement>(null); const feed = useRef<HTMLDivElement>(null);
  const run = session.runs?.find(r => r.run_id === chosenRun) ||
    session.runs?.find(r=>r.status==='running'||r.status==='pending') || session.runs?.[0];
  const live = run?.status === "running" || run?.status === "pending" || (!run&&session.status==='busy');
  const failures = (session.research_failures || []).filter(f => f.run_id === run?.run_id);
  const incomplete = !live && (run?.status === "error" || failures.length > 0 ||
    (run?.run_id === session.runs?.[0]?.run_id && needsAttention(session.phase)));
  const recorded = useMemo(() => {
    const rows = events.filter(e => !run || e.run_id === run.run_id);
    // Recover saved handoffs when a live event was missed, without duplicating it.
    for (const saved of session.task_outcome_history || []) {
      const note = saved.task_outcome;
      if (saved.run_id !== run?.run_id || rows.some(e=>e.task_outcome?.task_id===note.task_id && e.task_outcome?.attempt_id===note.attempt_id && e.task_outcome?.artifact_digest===note.artifact_digest)) continue;
      rows.push({kind:"task", actor:session.research_tasks?.find(t=>t.task_id===note.task_id)?.owner_role || "research", event:"outcome", run_id:saved.run_id || undefined, task_id:note.task_id, task_outcome:note});
    }
    return rows.sort((a,b) => (a.recorded_at || "").localeCompare(b.recorded_at || ""));
  }, [events, run?.run_id, session.task_outcome_history, session.research_tasks]);
  const snapshots=useSnapshots(live?run?.run_id:undefined,recorded);
  const progress=currentGeneration([...recorded,...snapshots],live?run?.run_id:undefined,session.activity_events);
  const runFailed=!live&&(run?.status==='error'||run?.status==='failed'||recorded.some(e=>e.event==='failure'));
  const actors = [...new Set(recorded.map(e => e.actor))];
  const rows=useMemo(()=>activities(recorded.filter(e=>!generation(e))),[recorded]);
  const [filter,setFilter]=useState<ActivityFilter>('all');
  const trail=useEvidence({kind:'research-sessions',thread:session.thread_id,run:run?.run_id,
    enabled:!!run,live,revision:[session.checkpoint_id,recorded.filter(e=>((e.kind==='tool'||e.kind==='model')&&e.event==='outcome')||(e.kind==='stage'&&!!e.call_id)).length].join('/')});
  const matched=new Map(trail.data?.actions.filter(a=>a.run_id===run?.run_id&&a.call_id).map(a=>[a.call_id,a]));
  const lastCall=recorded.at(-1)?.call_id;
  const latestAction=lastCall?matched.get(lastCall):undefined;
  const [onlyMaterials,setOnlyMaterials]=useState(false);
  const byActor=rows.filter(r=>!actor||r.first.actor===actor);
  const linked=byActor.filter(r=>r.first.call_id&&matched.has(r.first.call_id));
  const visible=onlyMaterials?linked:byActor.filter(r=>showsActivity(r,filter));
  const labels={node:nodeName,tool:toolName};
  useEffect(()=>{setOnlyMaterials(false);setFilter('all');setActor('');setFollow(live);setNewEvents(false);},[run?.run_id]);
  useEffect(() => { if (follow && feed.current) { feed.current.scrollTop = feed.current.scrollHeight; setNewEvents(false); } else if(live)setNewEvents(true); }, [recorded.length, follow,live]);
  const describe = (e: Event) => e.objective || (e.kind === "task" ? `${e.event === "started" ? "开始研究" : "研究状态更新"}：${e.task_id || nodeName(e.actor)}` : e.event === "started" ? "开始处理本阶段。" : e.event === "outcome" ? `本阶段已返回结果${e.status ? `：${statusName(e.status)}` : ""}。` : e.event === "applied" ? "已读取本次运行配置。" : e.event==="output"?"已记录阶段输出。":e.event==="progress"?"已更新研究进度。":`阶段记录 · ${e.event}`);
  return <section className="fs-run-workspace fs-run-conversation">
    <div className="fs-run-heading">
      <div><h2>{live?'研究动态':'运行记录'}</h2>{!live&&<p>{run&&run===session.runs?.[0]&&session.phase==="needs_revision"&&session.report?"报告待修改":run?statusName(run.status):'尚无运行'}</p>}</div>
      <button onClick={refresh}>刷新状态</button>{session.report&&<button onClick={onReport}><FileText size={15}/>阅读当前报告</button>}
      {live&&run&&<button disabled={!live || sending} onClick={async () => { if (!run) return; setSending(true); try { await sessionsApi.cancel(session.thread_id, run.run_id); setNotice("已请求停止，已产生结果保留。"); await refresh(); } catch(e) { setNotice((e as Error).message); } finally { setSending(false); } }}><Square size={12}/>停止</button>}
    </div>
    {notice&&<p role="status">{notice}</p>}
    <div className="pr-run-tools"><details ref={history} className="fs-run-history"><summary>{actionName(run?.human_action)} · {run?.created_at ? new Date(run.created_at).toLocaleString("zh-CN") : "选择运行"}<ChevronDown size={15}/></summary><div><input aria-label="搜索运行记录" value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索追问、修订或日期…"/>{session.runs?.filter(r => `${actionName(r.human_action)} ${r.created_at} ${r.run_id}`.includes(query)).map(r => <button key={r.run_id} aria-pressed={run?.run_id === r.run_id} onClick={() => { setChosenRun(r.run_id); if (history.current) history.current.open = false; }}>{actionName(r.human_action)} · {new Date(r.created_at).toLocaleString("zh-CN")} · {statusName(r.status)}</button>)}</div></details>
    {run?.human_action === "ask" && <button onClick={() => setParams(p => { p.set("view", "conversation"); return p; })}>查看追问与回答</button>}
    {run?.execution && <p className="fs-run-config">{executionModeName[run.execution.mode]} · {run.execution.model === "default" ? "模型按角色配置" : run.execution.model} · 本次运行已固定</p>}
    {run?.revision_target && <p className="fs-run-target">{claimLabel(run.revision_target.citation_id, session.report?.citations || {})} · 基线 v{run.revision_target.base_version}</p>}
    <details className="fs-run-meter"><summary>查看运行用量</summary><ContextUsage usage={run?.context_usage} nodeName={nodeName}/></details></div>
    {!live && session.status !== "busy" && run?.run_id === session.runs?.[0]?.run_id && session.can_continue_remaining &&
      <section className="fs-live-failure" aria-label="接续未完成工作">
        <strong>从已有成果接着完成</strong>
        <p>从保存的任务或审查继续；本次使用所选配置的新运行额度，累计用量保留。</p>
        <button disabled={sending} onClick={async () => {
          setSending(true);
          try { await sessionsApi.continueRemaining(session.thread_id); setNotice("已发起接续，保留已有成果。"); await refresh(); }
          catch(e) { setNotice((e as Error).message); }
          finally { setSending(false); }
        }}>接着完成 · 保留已有成果</button>
      </section>}
    <div className="fs-live-layout"><div className="fs-live-main">{runFailed&&<RequestFailure research events={recorded}/>}
      {currency&&<Unsettled calls={unsettled} currency={currency} ids={new Set(recorded.map(e=>e.call_id||"").filter(Boolean))}/>}
      {progress.length?<LiveResearch rows={hidePreview?progress.map(e=>({...e,preview_text:undefined})):progress} connected={connected}/>:<CurrentActivity latest={latestAction?actionSummary(latestAction,trail.data?.items||[]):undefined} rows={rows} last={recorded.at(-1)} live={live} connected={connected} labels={labels}/>}<ActivityFilters value={onlyMaterials?undefined:filter} change={next=>{setOnlyMaterials(false);setFilter(next);}} rows={byActor} linked={linked.length} selectLinked={()=>setOnlyMaterials(true)}/><div className="fs-live-feed" ref={feed} role="log" aria-label="Agent 活动流" aria-live="polite" onScroll={() => { const el = feed.current!; setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 70); }}>
      <details className="pr-request"><summary>{actionName(run?.human_action)} · 查看原问题</summary><p>{run?.request_message||session.question||session.title}</p></details>
      {!actor&&!onlyMaterials&&filter==='all'&&<RoundStream key={run?.run_id} run={run} project={session.personal_project_id||undefined} events={recorded} tasks={run?.run_id===session.runs?.[0]?.run_id?session.research_tasks:undefined} trail={trail} live={live}/>}
      <details open={!!actor||onlyMaterials||filter!=='all'}><summary>逐项活动与筛选结果</summary>
      {visible.map((row,i)=>{
        const e=row.last;
        const action=e.call_id?matched.get(e.call_id):undefined;
        const key=[row.first.call_id,row.first.recorded_at,e.kind,e.event,i].join('/');
        if(e.kind==='model'||e.kind==='tool')return <div className="trail-call" key={key}>
          <CallActivity row={row} live={live} labels={labels}/>
          {e.kind==='tool'&&<ActionSources trail={trail} run={run?.run_id} call={row.first.call_id}/>}
        </div>;
        return <article className="fs-live-entry message" key={key}><header><Radio size={15}/><strong>{nodeName(e.actor)}</strong><time>{e.recorded_at&&new Date(e.recorded_at).toLocaleTimeString('zh-CN')}</time></header>
          <div className="fs-live-prose">{e.event === "output" && <strong className="fs-live-output-label">{e.status === "recovered_candidate" ? "从历史提交记录恢复的候选输出" : "模型输出 · 候选内容"}</strong>}{e.task_outcome ? <TaskOutcomeCard note={e.task_outcome}/> : <>{action&&<strong>{actionSummary(action,trail.data?.items||[])}</strong>}{(!action||e.objective)&&<PublicActivity text={describe(e)}/>}{e.summary_truncated&&<small>此处展示已保存的摘要。</small>}</>}{e.status === "planned" && !action && <small>计划中的动作，执行结果见后续工具记录</small>}{e.event === "output" && <small>保留模型原文；提交校验与独立复核结果以对应阶段为准。</small>}{action&&<ActionSources trail={trail} call={e.call_id} run={run?.run_id}/>}</div>
        </article>;
      })}
      </details>
      {!visible.length&&<p>{onlyMaterials||actor||filter!=='all'?'当前筛选下没有活动。':live?'等待第一条活动…':'没有已保存的公开活动。'}</p>}
      {incomplete && !runFailed && <section className="fs-live-failure" aria-label="失败说明"><strong>研究未完成 · 已产生的输出仍可查看</strong><p>{recorded.filter(e => e.error_type).at(-1)?.error_type ? `系统记录：${recorded.filter(e => e.error_type).at(-1)?.error_type}。` : failures.length ? "以下底稿尚未通过提交校验或完成研究。" : "本次历史记录没有保存可展示的详细系统错误。"} {run?.run_id === session.runs?.[0]?.run_id && session.research_stop_reason}</p><p>模型候选输出不代表提交已通过校验。未收到模型的失败说明时，不推测模型理由。</p></section>}
      {failures.map((failure, index) => <section className="fs-live-prose fs-live-failure" aria-label="未完成底稿" key={`${failure.task_id}:${index}`}>
        <h3>{session.research_tasks?.find(t => t.task_id === failure.task_id)?.objective || "研究节点未完成"}</h3>
        <p>已执行 {failure.model_turns ?? "未记录"} 轮模型调用、{failure.tool_actions ?? "未记录"} 次工具操作，保留 {failure.saved_observations} 条资料读取结果。</p>
        <strong>最后提交内容 · 未通过验收</strong>
        {failure.model_explanation && <aside aria-label="模型交接说明"><strong>模型交接说明</strong><p>{failure.model_explanation}</p></aside>}
        <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={{img:()=>null}}>{failure.candidate.narrative_markdown || failure.candidate.summary || failure.candidate.thesis || "该节点没有保存可展示的完整提交内容。"}</ReactMarkdown>
        <details><summary>查看提交校验与停止原因</summary><p>{failure.reason || "未记录停止原因"}</p>{failure.feedback_codes.map(code => <p key={code}>{code}</p>)}{failure.validation_issues.map((issue, i) => <p key={i}>{issue.location.join(" · ")}：{issue.message}</p>)}</details>
      </section>)}

      {!live && !!visible.length && <p className="fs-live-end">本次运行{run?.status === "success" ? needsAttention(session.phase) && run.run_id === session.runs?.[0]?.run_id ? "已停止在需要处理的研究问题，尚未形成可审阅报告" : "已结束，结果仍需审阅" : statusName(run?.status || "")}。{!recorded.some(e => e.event === "progress") && "这条历史记录未保存文字进展，仅列示实际阶段和调用。"}</p>}
    </div>{newEvents && <button className="fs-jump-latest" onClick={() => setFollow(true)}><ArrowDown size={15}/>查看最新活动</button>}
    {live&&run&&<div className="fs-live-composer"><label htmlFor="run-guidance">参与这次研究</label><textarea id="run-guidance" value={message} onChange={e => setMessage(e.target.value)} placeholder="补充需要核实的范围、来源或假设…" disabled={!live || !session.question || sending}/><footer><span>意见在后续阶段读取</span><button disabled={!live || !session.question || !message.trim() || sending} onClick={async () => { setSending(true); try { await sessionsApi.guidance(session.thread_id, message); setMessage(""); setNotice("意见已保存，等待后续阶段读取。"); await refresh(); } catch(e) { setNotice((e as Error).message); } finally { setSending(false); } }}>发送补充</button></footer></div>}</div>
    <aside className="fs-live-context">{run&&<EvidencePanel key={trail.key} trail={trail}/>}<HistoryActivity events={recorded} finished={!!run&&!live&&!session.exclude_research_history}/>{run?.run_id===session.runs?.[0]?.run_id&&<>
      <h3>研究成果</h3>
      {session.report?<><button onClick={onReport}>阅读报告 · v{session.report_version}</button><p>已关联 {Object.keys(session.report.citations||{}).length} 条引用</p></>:<p>暂无报告</p>}
      {!!session.research_tasks?.length&&<section className="pr-plan"><h3>任务分工</h3>{session.research_tasks.map(t=><details key={t.task_id}><summary>{nodeName(t.owner_role||'research')} · {statusName(t.status)}</summary>{t.objective}</details>)}</section>}
    </>}<h3>按执行者查看</h3><button aria-pressed={!actor} onClick={() => setActor("")}>全部活动</button>{actors.map(a => <button key={a} aria-pressed={actor === a} onClick={() => setActor(a)}>{nodeName(a)}</button>)}<details><summary>已开始的任务</summary>{recorded.filter(e => e.kind === "task" && e.event === "started").map(e => <p key={e.task_id}>{e.objective}</p>)}</details><div className="fs-live-cost"><h3>本次用量</h3><strong>{run?.cost_estimate ? `¥${run.cost_estimate.known_cny.toFixed(4)}` : "未记录"}</strong><p>{run?.usage?.total_tokens?.toLocaleString() ?? "未记录"} tokens</p><small>未知或待计价请求：{run?.cost_estimate?.unknown_or_pending_requests ?? "未记录"}</small></div><small>展示公开进展、工具与结果；原始私有推理不进入页面。</small></aside></div>
    <ResearchFeedback key={`${session.thread_id}:${run?.run_id || ''}`} threadId={session.thread_id} runId={run?.run_id} live={live}/>
  </section>;
}
