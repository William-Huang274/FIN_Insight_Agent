import { uiText, displayLocale } from '../i18n/locale';
import {RoundStream} from './RoundStream';
import {RoundTools,useRound} from './RoundTools';
import {fixedEffort} from '../api/modelDisplay';
import {useThreadModel} from './SponsoredModels';
import {ReportBody} from './ReportBody';
import {AssetContextBanner} from './AssetContextBanner';
import {ProjectAssetsPanel} from './ProjectAssetsPanel';
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BoundCitationMarkdown as Markdown } from "./BoundCitationMarkdown";
import {CitationReader,useCitationFocus,type SelectedClaim} from './CitationReader';
import {useEvidence} from './evidence';
import {EvidencePanel} from './EvidencePanel';
import {currentGeneration,eventKey,generation,mergeEvents} from './researchActivity';
import {LiveResearch,useSnapshots,RequestFailure,billingRevision} from './GenerationStatus';
import { ReportVersions } from "./ReportVersions";
import { ResearchGraph } from "./ResearchGraph";
import { useSearchParams } from "react-router";
import { pageTitles, taskViews } from "./WorkspaceNavigation";
import {ProjectNavigation,projectUrl} from './ProjectNavigation';
import { DataLibrary } from "./DataLibrary";
import { GlobalWorkspacePage, SessionLibrary } from "./WorkspacePages";
import { readMemory, writeMemory } from "./workspaceMemory";
import { RunWorkspace } from "./RunWorkspace";
import { WorkingNotes } from "./WorkingNotes";
import { UserContextMenu } from "./UserContextMenu";
import { ManualReview } from './ManualReview';
import {followUrl,statusLabel} from './questionGroups';
import { ResearchIndex } from './ResearchIndex';
import { SponsoredRecord } from './Sponsorship';
import {FixedHistoryScope} from './HistoryScope';
import type { Sponsorship } from '../api/reportSessions';
import {CurrentWorkProject} from './WorkProjectChoice';
import {CaptureButton} from './WorkCapture';
import { ResearchComposer } from './ResearchComposer';
import { useResearchDraft } from './ResearchDraft';
import {PreparedStudy} from './PreparedStudy';
import {deskUrl} from './ProjectThreads';
import { ExecutionPicker, executionReady } from "./ExecutionPicker";
import { defaultExecution, sponsoredExecution, type ExecutionOptions } from "../api/reportSessions";
import { branchName, claimLabel } from "./researchLabels";
import { ResearchStudio } from "./ResearchStudio";
import ReviewDraft from './ReviewDraft';
import { useWorkspaceProjects } from "./workspaceProjects";
import { ProjectLibrary } from "./ProjectLibrary";
import { SaveProjectReport } from './SaveProjectReport';
import type { ReportSnapshot } from "../api/reportSessions";
import {
  ArrowUp,
  Check,
  ChevronRight,
  Circle,
  FileText,
  Layers,
  LoaderCircle,
  MessageSquare,
  Plus,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
  Square,
  X,
} from "lucide-react";
import {
  sessionsApi,
  streamClient,
  type Citation,
  type Event,
  type Session,
  type ResearchConfiguration,
} from "../api/reportSessions";
import "./research-session.css";
import "./workspace-design.css";

const format = (n: number) => new Intl.NumberFormat("zh-CN").format(n);
const stageName: Record<string, string> = {
  lead: uiText("研究负责人"),
  counter: uiText("反证审查"),
  case_review: uiText("跨稿独立审查"),
  convergence: uiText("责任修订与报告交付"),
  report_verifier: uiText("报告终审"),
  synthesis: uiText("Lead · 综合研究判断"),
  research_verifier: uiText("研究判断复核"),
  responsibility_router: uiText("按问题责任回派"),
  writer: uiText("报告写作"),
  verifier: uiText("独立复核"),
  quick_writer: uiText("追问研究者"),
  human_guidance: uiText("用户补充意见"),
  issuer_truth_specialist: uiText("收入、利润与现金"),
  demand_quality_specialist: uiText("客户需求质量"),
  architecture_ramp_specialist: uiText("架构更新与交付"),
  units_asp_pvm_specialist: uiText("数量、价格与产品组合"),
  model_compute_specialist: uiText("模型与算力需求"),
  supply_price_specialist: uiText("供应链与成本传导"),
  competition_specialist: uiText("同行竞争与议价"),
  export_control_specialist: uiText("出口管制与区域风险"),
  counterevidence_specialist: uiText("反证与替代解释"),
  counterevidence_synthesis_specialist: uiText("反证与替代解释"),
};
const actorName = (actor: string) => {
  if (actor.startsWith("lead:")) return uiText("Lead · 研究任务规划");
  const branch = actor.match(/^specialist:(Q\d+)_/)?.[1];
  if (branch && branchName[branch]) return `${branch} · ${branchName[branch]}`;
  return stageName[actor] || (actor.startsWith("author_") ? uiText("{0} · 责任作者修订", actor.slice(7)) : actor);
};
const responsibilityName: Record<string, string> = { writer: uiText("报告表达"), research: uiText("上游研究"), data_tool: uiText("数据 / 工具"), human: uiText("人工处理") };
const phaseName: Record<string, string> = {
  single_agent_unreviewed: uiText("单 Agent 结果 · 未经独立复核"),
  draft: uiText("资料准备中 · 未调用模型"),
  needs_revision: uiText("有问题待修订"),
  ready_for_human_review: uiText("等待人工审阅"),
  human_reviewed_not_released: uiText("已人工审阅 · 未发布"),
  human_completed: uiText("人工修改后完成"),
  working: uiText("正在研究"),
  research_reviewing: uiText("专家底稿已提交 · 跨稿审查中"),
  research_writing: uiText("整合判断与撰写报告"),
  research_needs_attention: uiText("研究尚未完成 · 需要处理"),
  research_incomplete_acknowledged: uiText("已查看未完成研究"),
  research_orientation_submitted: uiText("预研究完成"),
};

function ManuscriptTitle({title}:{title:string}){
  if(Array.from(title).length<=78)return <h2 className="rs-report-title">{title}</h2>;
  return <details className="report-lead"><summary><strong>{uiText("报告摘要")}</strong><span>{title}</span><small>{uiText("展开全文")}</small></summary><p>{title}</p></details>;
}

export function ResearchSession() {
  const [params, setParams] = useSearchParams();
  const id = params.get("thread") || "";
  const requested=params.get("view");
  const page = requested==="home"?"new":requested || (id ? "graph" : "new");
  const [theme, setTheme] = useState(() => localStorage.getItem("finsight.theme") || "system");
  const [motion, setMotion] = useState(() => localStorage.getItem("finsight.motion") === "reduced");
  const [taskQuery, setTaskQuery] = useState("");
  const [taskFilter, setTaskFilter] = useState("");
  const dataPage = ["library", "financial-data"].includes(page);
  const globalPage = dataPage || ["home", "all", "completed", "inbox", "preferences", "studio", "project"].includes(page);
  const projects = useWorkspaceProjects();
  const [assetsOpen,setAssetsOpen]=useState(false),[assetProject,setAssetProject]=useState('');
  const closeAssets=useCallback(()=>setAssetsOpen(false),[]);
  const navigate = (view: string, thread = id) => {
    setParams(old => {
      const next=new URLSearchParams(old);
      next.set("view", view);
      next.delete("question");
      if(thread!==id) for(const key of ["level","topic","claim","project"])next.delete(key);
      if(thread){next.set("thread",thread);next.delete('workProject');}else next.delete("thread");
      return next;
    });
  };
  useEffect(() => { localStorage.setItem("finsight.theme", theme); localStorage.setItem("finsight.motion", motion ? "reduced" : "full"); }, [theme, motion]);
  const [configuration, setConfiguration] = useState<ResearchConfiguration | null>(null);
  const [configurationError, setConfigurationError] = useState("");
  const creating = page === "new";
  const {date,setDate,question:researchQuestion,setQuestion:setResearchQuestion,assistant:studioAssistant,
    files:uploadFiles,setFiles:setUploadFiles,materials:projectMaterials,setMaterials:setProjectMaterials,
    execution,excludeHistory,setExcludeHistory,setEffort,setModelDraft,setFundingChoice,setBuffers,setWorkProject,submitting,setSubmitting}=useResearchDraft();
  const suggested=creating?params.get('question'):null;
  const [proposal,setProposal]=useState('');
  useEffect(()=>{
    if(!suggested)return;
    const value=suggested.slice(0,16000);
    if(researchQuestion&&researchQuestion!==value)setProposal(value);
    else setResearchQuestion(value);
    setParams(old=>{const next=new URLSearchParams(old);next.delete('question');return next;},{replace:true});
  },[suggested]);
  const [listing,setListing]=useState(true);
  const [listError,setListError]=useState("");
  const [uploadStatus, setUploadStatus] = useState("");
  const [snapshotLost,setSnapshotLost]=useState(false);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [snapshot, setSnapshot] = useState<Session | null>(null);
  const currentThread = useRef(id); currentThread.current = id;
  const setSession = useCallback((value: Session | null) => {
    if (!value || value.thread_id === currentThread.current) setSnapshot(old=>old&&value&&JSON.stringify(old)===JSON.stringify(value)?old:value);
  }, []);
  const session = snapshot?.thread_id === id ? snapshot : null;
  const [historicalReport, setHistoricalReport] = useState<ReportSnapshot | null>(null);
  const displayedReport = historicalReport?.report || session?.report;
  const reportQuery = historicalReport ? `?checkpoint_id=${encodeURIComponent(historicalReport.checkpoint_id)}` : "";
  const [text, setText] = useState("");
  const [action, setAction] = useState<"ask" | "revise">("ask");
  const [answerMode, setAnswerMode] = useState<"quick" | "deep">("quick");

  const [actionExecution, setActionExecution] = useState<ExecutionOptions>(defaultExecution);
  const [usageRunId, setUsageRunId] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const tab = ["graph", "report", "conversation", "sources", "revisions"].includes(page) ? page : "graph";
  const setTab = (value: string) => navigate(value);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [taskDetails, setTaskDetails] = useState(false);
  const [outline, setOutline] = useState<{ id: string; label: string }[]>([]);
  const [activeHeading, setActiveHeading] = useState("");
  const reportArticle = useRef<HTMLElement>(null);
  const documentWindow = useRef<HTMLDivElement>(null);
  const reportScroll = useRef(0);
  const sourceReturnFocus = useRef<HTMLElement | null>(null);
  const inspectorClose = useRef<HTMLButtonElement>(null);
  const [inspector, setInspector] = useState<"review" | "activity">(
    "review",
  );
  useEffect(() => { if (page === "review") { setInspector(page); setInspectorOpen(true); setAssetsOpen(false); } else setInspectorOpen(false); }, [page, session?.thread_id]);
  const [selected,setSelected]=useState<SelectedClaim|null>(null);
  useEffect(() => { setHistoricalReport(null); setSelected(null);
    setInspectorOpen(page === "review"); setTaskDetails(false);
    setText(readMemory(`conversation:${id}`, ""));
  }, [id]);
  useEffect(() => {
    setOutline(Array.from(reportArticle.current?.querySelectorAll<HTMLElement>("[id^='report-section-']") || [])
      .map(h => ({ id: h.id, label: h.textContent || uiText("章节") })));
    setActiveHeading("");
  }, [displayedReport?.narrative_markdown]);
  useEffect(() => {
    reportScroll.current = readMemory(`reading:${id}:${historicalReport?.checkpoint_id || session?.report_version}`, 0);
    if (documentWindow.current) documentWindow.current.scrollTop = reportScroll.current;
    setSelected(null);
    setInspectorOpen(page === "review");
  }, [id, historicalReport?.checkpoint_id, session?.report_version]);
  useEffect(() => { if (tab === "report" && documentWindow.current) documentWindow.current.scrollTop = reportScroll.current; }, [tab]);
  const closeInspector = useCallback(() => {
    if (page === "review") navigate("graph");
    setInspectorOpen(false);
    requestAnimationFrame(() => {
      const origin = sourceReturnFocus.current;
      origin?.focus({preventScroll:true});
      if (tab === "report" && documentWindow.current) documentWindow.current.scrollTop = reportScroll.current;
    });
  }, [tab, page, id]);
  useEffect(() => {
    if (!inspectorOpen) return;
    inspectorClose.current?.focus({ preventScroll: true });
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") closeInspector(); };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [inspectorOpen, closeInspector]);
  const followFlow=useRef(true),[away,awayFromEnd]=useState(false);
  useEffect(()=>{followFlow.current=true;awayFromEnd(false);},[id,tab]);
  const conversationEnd = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (tab === "conversation"&&followFlow.current) conversationEnd.current?.scrollIntoView({ block: "end" });
  }, [id, tab, session?.conversation?.length,session?.activity_events?.length]);
  const [events, setEvents] = useState<Event[]>([]);
  const [connected, setConnected] = useState(false);

  const [reconnect, setReconnect] = useState(0);
  const listGeneration=useRef(0);
  const refresh = useCallback(async () => {
    const generation=++listGeneration.current;
    setListing(true);setListError("");
    try{await sessionsApi.list(items=>{if(generation===listGeneration.current)setSessions(items);});}
    catch(e){if(generation===listGeneration.current){setListError((e as Error).message);setSessions([]);}throw e;}
    finally{if(generation===listGeneration.current)setListing(false);}
  }, []);
  useEffect(() => {
    let active=true;
    const list=()=>refresh().catch(e=>setError(String(e.message)));
    sessionsApi.config().then(value=>{
      if(!active)return;
      setConfiguration(value);
      if(!value.review_copy)void list();else setListing(false);
    }).catch(e=>{
      if(!active)return;
      setConfigurationError(`无法读取当前服务的新研究配置：${String(e.message)}。新研究不会启动；请完成后台版本部署后再试。`);
      void list();
    });
    return ()=>{active=false;};
  }, [refresh]);
  useEffect(()=>{
    if((page==='all'||creating)&&configuration&&!configuration.review_copy)
      void refresh().catch(e=>setError(e.message));
  },[page]);
  const choose = (next: string, view='graph') => {
    navigate(view, next);
    setUsageRunId("");
    setSession(null);
    setEvents([]);
    setSelected(null);
    setError("");
  };
  useEffect(() => { setSession(null); setEvents([]); setUsageRunId(""); setError(""); }, [id]);
  useEffect(() => {
    if (!id) return;
    let disposed = false;
    let firstSnapshot = true;
    let timer: number | undefined;
    const update = async () => {
      let nextPollMs = 15000;
      try {
        const value = await sessionsApi.state(id);
        nextPollMs = value.status === "busy" ? 5000 : 15000;
        if (!disposed) {
          setSnapshotLost(false);
          setSession(value);
          if (firstSnapshot) {
            setActionExecution({ ...defaultExecution, ...value.execution });
            setInspector(page === "activity" || page === "review" ? page : value.status === "busy" ? "activity" : "review");
            firstSnapshot = false;
          }
        }
      } catch (e) {
        if (!disposed) {setSnapshotLost(true);setError((e as Error).message);}
      } finally {
        // Streaming carries live events; snapshots must not pile up when a
        // checkpoint read is slow, or poll an idle report at active-run speed.
        if (!disposed) timer = window.setTimeout(update, nextPollMs);
      }
    };
    update();
    return () => {
      disposed = true;
      window.clearTimeout(timer);

    };
  }, [id]);
  const activeRun = session?.runs?.find(
    (r) => r.status === "running" || r.status === "pending",
  );
  const busy = sending || !!activeRun || session?.status === "busy";
  const fixed=useThreadModel(id,session?.sponsorship,!!activeRun||session?.status==="busy",'research',
    billingRevision(mergeEvents(session?.activity_events??session?.model_events??[],events).filter(e=>e.run_id===activeRun?.run_id)));
  useEffect(() => {
    const run=activeRun?.run_id;
    if (!id || !run) return;
    const control=new AbortController();
    let timer:number|undefined;
    let delay=2500;
    const listen=async()=>{
      try {
        for await (const part of streamClient.runs.joinStream(id,run,{signal:control.signal})) {
          if(control.signal.aborted)return;
          setConnected(true);
          delay=2500;
          if(part.event!=="custom"||!part.data||typeof part.data!=="object")continue;
          if('run_id' in part.data&&part.data.run_id&&part.data.run_id!==run)continue;
          const event={...part.data,run_id:run} as Event;
          if(!event.kind||!event.actor||!event.event)continue;
          setEvents(old=>generation(event)?mergeEvents(old,[event]):old.some(e=>eventKey(e)===eventKey(event))?old:[...old,event]);
        }
      } catch {
        // A disconnected reader must never submit a second run. Snapshot polling continues.
      }
      if(control.signal.aborted)return;
      setConnected(false);
      timer=window.setTimeout(listen,delay);
      delay=Math.min(30000,delay*2);
      void sessionsApi.state(id).then(value=>{if(!control.signal.aborted)setSession(value);}).catch(()=>{});
    };
    void listen();
    return ()=>{control.abort();window.clearTimeout(timer);setConnected(false);};
  },[id,activeRun?.run_id,reconnect,setSession]);
  const allEvents=useMemo(()=>mergeEvents(session?.activity_events??session?.model_events??[],events),
    [session?.activity_events,session?.model_events,events]);
  const usageEvents=useMemo(()=>mergeEvents(session?.model_events??[],events),[session?.model_events,events]);
  const researchTasks = useMemo(() => {
    const map = new Map((session?.research_tasks || []).map((task) => [task.task_id, task]));
    const latestRunId = session?.runs?.[0]?.run_id;
    // Retain historical events for the timeline, but never project them onto current tasks.
    for (const e of allEvents) if (latestRunId && e.run_id === latestRunId && e.kind === "task" && e.task_id) {
      map.set(e.task_id, { task_id: e.task_id, owner_role: e.actor, objective: e.objective || "",
        dependency_ids: e.dependency_ids || [], status: e.status || e.event });
    }
    // Final native outcomes win over a partial retained stream after refresh.
    for (const task of session?.research_tasks || [])
      if (!["planned", "ready"].includes(task.status)) map.set(task.task_id, task);
    return [...map.values()];
  }, [session?.research_tasks, session?.runs?.[0]?.run_id, allEvents]);
  const models = useMemo(() => {
    const map = new Map<string, Event>();
    for (const e of usageEvents)
      if (e.kind === "model" && e.event === "outcome" && e.call_id)
        map.set(`${e.run_id}/${e.call_id}`, e);
    return [...map.values()];
  }, [usageEvents]);
  const totals = models.reduce(
    (a, e) => ({
      tokens: a.tokens + (e.total_tokens || 0),
      input: a.input + (e.input_tokens || 0),
      output: a.output + (e.output_tokens || 0),
    }),
    { tokens: 0, input: 0, output: 0 },
  );
  const usageRun = session?.runs?.find(r => r.run_id === usageRunId) || session?.runs?.[0];
  const cumulative = session?.cumulative_usage;
  const visibleEvents = usageRun ? usageEvents.filter(e => e.run_id === usageRun.run_id) : usageEvents;
  const visibleModels = visibleEvents.filter(e => e.kind === "model" && e.event === "outcome");
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  const canOrganize=!!session&&session.thread_id===id&&!configuration?.review_copy&&
    !session.business_task_id&&!sessions.find(s=>s.thread_id===id)?.business_task_id;
  const newSession = async (mode: "review" | "research" = "review", draft = false, sponsorship?:Sponsorship,workProject?:string,effort?:string,refs?:import("../api/desk").Ref[]) => {
    if(sending||submitting)return;
    if (uploadFiles.length + (projectMaterials?.documents.length || 0) > 12) { setError(uiText("项目资料与补充文件合计最多12份，请调整选择。")); return; }
    setSubmitting(true);
    setSending(true);
    setError("");
    try {
      const made = await sessionsApi.create(mode === "research" ? {
        ...(refs?.length?{desk_refs:refs}:{}),
        ...(configuration?.supports_research_as_of&&!studioAssistant&&date.day?{research_as_of:date.day}:{}),
        ...(excludeHistory?{exclude_research_history:true}:{}),
        ...(workProject?{personal_project_id:workProject}:{}),
        mode, title: researchQuestion.trim().slice(0, 100) || "新研究任务", question: researchQuestion, defer_start: draft || uploadFiles.length > 0 || !!projectMaterials,
        ...(projectMaterials ? {project_materials:{project_id:projectMaterials.project_id,document_ids:projectMaterials.documents.map(d=>d.document_id),sec_version:projectMaterials.sec_version}} : {}),
        ...(sponsorship ? {sponsorship} : studioAssistant ? {studio_assistant_id:studioAssistant} : {}),
        ...(!sponsorship&&effort?{reasoning_effort:effort}:{}),
        execution:sponsorship?sponsoredExecution(sponsorship):execution,
      } : { mode });
      setBuffers(old=>{const next=new Map(old);next.delete('round:new-study');return next;});
      setResearchQuestion('');
      setDate({day:'',ack:''});setFundingChoice(undefined);setEffort('default');setModelDraft(new Map());
      setWorkProject(undefined);
      setExcludeHistory(false);
      setUploadFiles([]);
      setProposal('');
      if(mounted.current&&['/workspace','/workspace/session'].includes(location.pathname)&&['new','home',null].includes(new URLSearchParams(location.search).get('view'))&&!currentThread.current)
        choose(made.thread_id,draft?'report':'conversation');
      if(workProject&&!projectMaterials)await projects.reload();
      if (mode === 'research' && projectMaterials) {
        setProjectMaterials(null);
        await projects.reload();
      }
      if (mode === "research" && uploadFiles.length) {
        for (const file of uploadFiles) {
          setUploadStatus(`正在解析 ${file.name}，尚未启动研究模型`);
          await sessionsApi.upload(made.thread_id, file);
        }
        setUploadStatus("");
      }
      if (mode === 'research' && !draft && (uploadFiles.length > 0 || projectMaterials)) await sessionsApi.start(made.thread_id);
      if (mode === "research") setInspector("activity");
      await refresh();
    } catch (e) {
      setError((e as Error).message);
      await refresh().catch(() => {});
    } finally {
      setSubmitting(false);
      setSending(false);
      setUploadStatus("");
    }
  };
  const round=useRound({project:projects.index.assignments[id]||session?.personal_project_id||'',slot:'study:'+id,day:session?.research_as_of?.slice(0,10),disabled:sending||!!busy,
    locked:session?.exclude_research_history?'本会话不查历史。':session?.business_task_id||session?.execution?.mode&&session.execution.mode!=='normal'?'仅个人普通研究支持项目复用。':''});
  const send = async (
    selectedAction: "ask" | "revise" | "accept" = action,
    message = text,
  ) => {
    if (!id || (selectedAction!=="accept"&&(fixed.blocked||round.block))) return;
    setSending(true);
    setError("");
    try {
      await sessionsApi.action(id, selectedAction, message, selectedAction === "ask" ? answerMode : "deep", undefined, selectedAction === "accept" ? undefined : session?.sponsorship?{...defaultExecution,model:"default"}:actionExecution,selectedAction==='accept'?undefined:round.wire.desk_refs);
      if(selectedAction!=='accept')round.clear();
      setUsageRunId("");
      setText("");
      writeMemory(`conversation:${id}`, "");
      navigate("conversation");
      setSession(await sessionsApi.state(id));
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  };
  const citationFocus=useCitationFocus();
  function dismissCitation(){setSelected(null);citationFocus.restore();}
  const cite=(key:string,citation:Citation,checkpoint?:string)=>{
    citationFocus.remember();
    const inReport=tab==='report';
    setSelected({key,citation,scope:id,checkpoint:checkpoint||session?.checkpoint_id,
      version:inReport?(historicalReport?.report_version||session?.report_version):undefined,
      index:inReport?Object.keys(displayedReport?.citations||{}).indexOf(key)+1:undefined});
  };
  async function loadCitation(source:string,offset:number){
    let checkpoint=selected?.checkpoint;
    if(!checkpoint&&selected?.version){
      const {versions}=await sessionsApi.versions(id);
      checkpoint=versions.find(v=>v.version===selected.version)?.checkpoint_id;
      if(!checkpoint)throw Error(uiText("无法确认所选报告版本，请重新打开这版报告。"));
    }
    return sessionsApi.source(id,source,offset,checkpoint);
  }
  const [reviewLookup,setReviewLookup]=useState<{text:string;version?:number;thread:string}>();
  const flowTrail=useEvidence({kind:'research-sessions',thread:id,enabled:page==='conversation'&&session?.thread_id===id,live:!!busy,revision:[session?.checkpoint_id,allEvents.length].join('/')});
  const liveSnapshots=useSnapshots(activeRun?.run_id,allEvents);
  useEffect(()=>{if(page==='conversation'&&followFlow.current&&activeRun)conversationEnd.current?.scrollIntoView({block:'end'});},[page,events,activeRun?.run_id]);
  const flowProgress=currentGeneration([...allEvents,...liveSnapshots],activeRun?.run_id,session?.activity_events);
  const turns=[session?.question||'',...(session?.conversation||[]).filter(m=>m.role==='user').map(m=>m.content)];
  const userMessages=session?.conversation?.filter(m=>m.role==='user')||[];
  const turnFor=(r:NonNullable<Session['runs']>[number])=>{
    if(r.request_message_id){
      const index=userMessages.findIndex(m=>m.request_message_id===r.request_message_id);
      if(index>=0)return index+2;
      if(r.request_turn!==1)return 0;
    }
    return r.request_turn&&turns[r.request_turn-1]&&turns[r.request_turn-1].trim()===r.request_message?.trim()?r.request_turn:0;
  };
  const flowFor=(turn:number)=>(session?.runs||[]).filter(r=>turnFor(r)===turn).slice().reverse().map(r=>
    <RoundStream key={r.run_id} heading={!turn?r.request_message||uiText("未关联原问的运行"):undefined} project={session?.personal_project_id||undefined}
      run={r} trail={flowTrail} events={allEvents.filter(e=>e.run_id===r.run_id)} live={activeRun?.run_id===r.run_id} tasks={r.run_id===session?.runs?.[0]?.run_id?session?.research_tasks:undefined}/>);
  const findings = session?.report_review?.findings || [];
  const readingReport=!!displayedReport&&page==='report'&&session?.thread_id===id;
  const reportTrail=useEvidence({kind:'research-sessions',thread:id,checkpoint:historicalReport?.checkpoint_id||(!busy?session?.checkpoint_id:undefined),
    version:historicalReport?.report_version||session?.report_version,enabled:readingReport,
    live:!historicalReport&&busy,revision:historicalReport?.checkpoint_id||session?.checkpoint_id});
  function trackSection(container:HTMLElement){
    const top=container.getBoundingClientRect().top+110;
    let current=outline[0]?.id||'';
    for(const h of outline){
      const el=document.getElementById(h.id);
      if(!el||el.getBoundingClientRect().top>top)break;
      current=h.id;
    }
    setActiveHeading(current);
  }
  const progressOnly=!!session&&!displayedReport&&!['conversation','review'].includes(page);
  const assigned=projects.index.assignments[id]||session?.personal_project_id||'';
  const projectContext=projects.index.projects.find(p=>p.id===(assigned||params.get('project')));
  const [reopen,setReopen]=useState('');
  const preparing=!!session&&!creating&&!globalPage&&(!!session.is_draft||reopen===id);
  useEffect(()=>{setReopen('');},[id]);
  useEffect(()=>{if(preparing){setInspectorOpen(false);setAssetsOpen(false);}},[preparing,page]);
  const uploadFile=async(file:File)=>{
    setSending(true);setUploadStatus('正在解析 '+file.name);
    try{await sessionsApi.upload(id,file);setSession(await sessionsApi.state(id));}
    catch(e){setError((e as Error).message);}finally{setSending(false);setUploadStatus('');}
  };
  if(configuration?.review_copy&&creating)return <div className="fs-workspace pw-shell" data-theme={theme}>
    <ProjectNavigation projects={projects.index.projects} global="personal"/>
    <main className="pw-main"><ReviewDraft question={researchQuestion} onChange={setResearchQuestion} projects={projects.index.projects} initialProject={projectContext?.id||projectMaterials?.project_id||''}/></main>
  </div>;
  return (
    <div data-theme={theme} data-motion={motion ? "reduced" : "full"} data-page={page} className={`rs-shell fs-workspace ${inspectorOpen ? "rs-has-inspector" : ""} ${assetsOpen?'fa-has-assets':''}`}>
      <ProjectNavigation project={projectContext} projects={projects.index.projects} view={page==='project'?'files':'research'}/>
      <main className="rs-main">
        {preparing&&<header className="rs-top"><div className="rs-breadcrumb">
          {assigned?<a href={projectUrl(assigned,'research')}>{projectContext?.name||uiText("项目会话")}</a>:<a href="/workspace/session?view=all">{uiText("我的研究")}</a>}
          / <b>{session?.is_draft?uiText("研究草稿"):uiText("另开研究")}</b></div>
          {assigned&&!projectContext?.archived&&<a className="pl-new pl-mobile" href={deskUrl(assigned)}>{uiText("新建会话")}</a>}
        </header>}
        {!preparing&&!creating&&page!=="all"&&<header className="rs-top">
          <div className="rs-breadcrumb">
            {projectContext?<a href={projectUrl(projectContext.id)}>{projectContext.name}</a>:<a href="/workspace/session?view=all">{uiText("我的研究")}</a>} / <b>{page === "library" ? uiText("公司资料库") : page === "financial-data" ? uiText("财务数据") : pageTitles[page] || uiText("研究工作区")}</b>
          </div>
          <button className="fa-project-open" onClick={()=>{setAssetProject(projects.index.assignments[id]||params.get('project')||projects.index.projects[0]?.id||'');setAssetsOpen(!assetsOpen);setInspectorOpen(false);}}><FileText size={15}/>{uiText("项目资料")}</button>

          <div className="rs-detail-actions" hidden={!session || globalPage || creating}>
            <button onClick={(e) => { sourceReturnFocus.current = e.currentTarget; navigate("review"); }}>{uiText("审查意见")}</button>
          </div>
        </header>}
        {id&&!preparing&&!globalPage&&!creating&&<nav className="pw-subviews" aria-label={uiText("当前研究视图")}>{taskViews.filter(v=>!session||displayedReport||!['report','sources','revisions'].includes(v.id)).map(v=><a key={v.id} aria-current={page===v.id?'page':undefined} href={`/workspace/session?${new URLSearchParams({thread:id,view:v.id})}`}><v.icon size={15}/>{v.id==='activity'&&activeRun?uiText("正在研究"):v.title}</a>)}</nav>}
        {configuration?.review_copy&&!creating&&<p role="status">{uiText("本地副本未连接正式研究任务。可在项目资料中阅读已导入的报告，或新建研究问题并存为项目文件。")}</p>}
        {projects.error && <p role="alert">{projects.error} <button onClick={()=>void projects.reload()}>{uiText("重新载入项目")}</button></p>}
        {projects.legacy && projects.ready && <p>{uiText("发现此浏览器的旧项目整理，原记录仍保留。")}<button disabled={projects.saving} onClick={()=>void projects.update(projects.legacy!)}>{uiText("导入到当前工作台")}</button></p>}
        {page === 'project' && (projects.index.projects.some(p=>p.id===params.get('project')) ? <ProjectLibrary key={params.get('project')} project={projects.index.projects.find(p=>p.id===params.get('project'))!} sessions={sessions.filter(s=>projects.index.assignments[s.thread_id]===params.get('project'))} navigate={navigate} onResearch={(documents,sec_version)=>{const project=projects.index.projects.find(p=>p.id===params.get('project'))!;setProjectMaterials({project_id:project.id,project_name:project.name,documents,sec_version});navigate('new','');}}/> : <section className="fs-page"><h1>{projects.ready?uiText("项目不存在或不属于当前工作区"):uiText("正在读取项目…")}</h1></section>)}

        {page === "studio" && <ResearchStudio />}
        {dataPage && <DataLibrary page={page} navigate={navigate} onSupplement={question=>{setResearchQuestion(question);navigate("new","");}} />}
        {page==="all"&&<ResearchIndex personal={sessions} personalLoading={listing} personalError={listError} reloadPersonal={refresh}/>}
        {globalPage && page!=="all" && !dataPage && page !== "home" && page !== "studio" && page !== "project" && <GlobalWorkspacePage page={page} sessions={sessions} navigate={navigate} query={taskQuery} onQuery={setTaskQuery} filter={taskFilter} onFilter={setTaskFilter} theme={theme} onTheme={setTheme} motion={motion} onMotion={setMotion} />}
        <div className="fs-session-view" hidden={globalPage}>
        {globalPage?null:id && !session && !creating ? <section className="rs-empty" role="status"><LoaderCircle className="rs-spin" /><h1>{uiText("正在读取已保存研究…")}</h1><p>{uiText("读取报告不会发起新的模型调用。")}</p></section> : !session || creating ? (
          <>
            {proposal&&<div className="rs-report-notice">{uiText("你还有未提交的问题。")}<button onClick={()=>{setResearchQuestion(proposal);setProposal('');}}>{uiText("改用刚选的问题")}</button><button onClick={()=>setProposal('')}>{uiText("保留原问题")}</button></div>}
            <ResearchComposer config={configuration} configError={configurationError} sessions={sessions} loading={listing}
              onKey={configured=>setConfiguration(previous=>previous&&({...previous,personal_key_configured:configured}))}
              busy={sending} submit={(draft,sponsorship,workProject,effort,refs)=>void newSession("research",draft,sponsorship,workProject,effort,refs)}/>
          </>
        ) : preparing ? (
          <PreparedStudy key={id} session={session} project={assigned} name={projectContext?.name} archived={projectContext?.archived}
            config={configuration} fixed={fixed} busy={busy||submitting} upload={uploadFile}
            returnToReport={session.is_draft?undefined:()=>setReopen('')}
            start={async()=>{
              if(busy||submitting)return;
              setSending(true);setError('');
              try{await sessionsApi.start(id);navigate("conversation");setSession(await sessionsApi.state(id));await refresh();}
              catch(e){setError((e as Error).message);}finally{setSending(false);}
            }}
            extras={<div className="wk wk-session">
              <AssetContextBanner context={session.asset_context}/>
              {canOrganize&&<CurrentWorkProject thread={id} known={session.personal_project_id} exclude={session.exclude_research_history} locked={!!session.asset_context||busy}/>}
              <WorkingNotes sponsored={!!session.sponsorship} endpoint={`/api/v1/research-sessions/${id}/working-notes`}/>
              <UserContextMenu endpoint={`/api/v1/research-sessions/${id}/user-context`}/>
              <a href={followUrl(id)}>{uiText("追踪新一期")}</a>
              <button onClick={()=>{setAssetProject(assigned);setAssetsOpen(true);}}>{uiText("项目资料")}</button>
            </div>}/>
        ) : (
          <>
            <div className="pl-sessionbar" hidden={page==="conversation"}>
              {assigned&&<a href={projectUrl(assigned,'research')}>{uiText("项目会话历史")}</a>}
              {session.can_respond&&<button className="pl-primary" onClick={()=>{navigate('conversation');requestAnimationFrame(()=>document.querySelector<HTMLTextAreaElement>('.rs-compose textarea')?.focus());}}>{uiText("继续追问")}</button>}
              {session.question&&canOrganize&&!session.asset_context&&!session.studio_assistant_id&&!session.research_guidance?.length&&<button disabled={busy} onClick={()=>setReopen(id)}>{uiText("按新设置另开")}</button>}
              {!projectContext?.archived&&<a href={assigned?deskUrl(assigned):'/workspace/session?view=new'}>{uiText("＋ 新建会话")}</a>}
            </div>
            <details className="rs-flow-settings" open={page!=='conversation'||taskDetails||fixed.needsAttention}>
              <summary>{uiText("研究设置、资料与费用 · 截至") + " "}{session.research_as_of?.slice(0,10)||uiText("未提供")} {session.report_version?(" " + uiText("· 报告 v"))+session.report_version:''}</summary>
            {page==="conversation"&&<div className="pl-sessionbar">{assigned&&<a href={projectUrl(assigned,"research")}>{uiText("项目会话历史")}</a>}{session.question&&canOrganize&&!session.asset_context&&!session.studio_assistant_id&&!session.research_guidance?.length&&<button disabled={busy} onClick={()=>setReopen(id)}>{uiText("按新设置另开")}</button>}{!projectContext?.archived&&<a href={assigned?deskUrl(assigned):"/workspace/session?view=new"}>{uiText("＋ 新建会话")}</a>}</div>}
            <section className="rs-heading">
              <div>
                {session.sponsorship&&<SponsoredRecord value={session.sponsorship} model={fixed.info}/>}
                {!session.sponsorship&&session.reasoning_effort&&<small>{uiText("本研究思维强度 ·") + " "}{fixedEffort(session.reasoning_effort)}{uiText("（创建时固定）")}</small>}
                {session.exclude_research_history&&<FixedHistoryScope/>}
                {session.archive_notice && <p role="status">{session.archive_notice}</p>}
                <h1>{session.title || sessions.find(s => s.thread_id === id)?.title || uiText("研究报告")}</h1>
                <p>{uiText("信息截止") + " "}{session.research_as_of?.slice(0, 10) || uiText("未提供")} <span>·</span>{" "}
                  {historicalReport ? uiText("正在阅读历史 v{0}", historicalReport.report_version) : uiText("当前报告 v{0}", session.report_version || "—")}
                  <button className="rs-task-toggle" aria-controls="task-details-panel" aria-expanded={taskDetails} onClick={() => setTaskDetails(v => !v)}>{uiText("任务说明与资料") + " "}<ChevronRight size={13} style={{transform: taskDetails ? "rotate(90deg)" : undefined}} /></button>
                  {!configuration?.review_copy&&<a className="rs-task-toggle" href={followUrl(id)}>{uiText("追踪新一期")}</a>}
                  <WorkingNotes sponsored={!!session.sponsorship} key={id} endpoint={`/api/v1/research-sessions/${id}/working-notes`}/>
                  <UserContextMenu key={`context:${id}`} endpoint={`/api/v1/research-sessions/${id}/user-context`}/>
                </p>
                {canOrganize&&<div className="wk wk-session">
                  <CurrentWorkProject key={id} thread={id} known={session.personal_project_id} exclude={session.exclude_research_history} locked={!!session.business_task_id||!!session.asset_context||busy}/>
                  <CaptureButton origin={{thread_id:id,kind:'research',title:session.title,part:displayedReport&&tab!=='conversation'?'report':'dialogue',checkpoint_id:historicalReport?.checkpoint_id||session.checkpoint_id}}/>
                </div>}
                <ManualReview key={`manual:${id}`} session={session} onSaved={async()=>{setSession(await sessionsApi.state(id));await refresh();}}/>
              </div>
              <span
                className={`rs-status ${busy ? "running" : session.phase === "needs_revision" ? "warning" : ""}`}
              >
                {busy ? (
                  <LoaderCircle size={14} className="rs-spin" />
                ) : (
                  <Circle size={8} />
                )}{" "}
                {session.execution_closed||session.record_state==='closed'||session.record_state==='unknown'?statusLabel(session,'查看记录'):session.is_draft ? (uploadStatus ? uiText("正在解析资料 · 未调用模型") : uiText("资料准备中 · 未调用模型")) : busy
                  ? uiText("Agent 正在执行")
                  : session.phase === "needs_revision" && session.report ? uiText("已有初稿 · 待修改")
                  : session.phase === "human_completed" ? uiText("人工修改 {0} 次 · 已完成", session.human_edit_count || 0) : session.runs?.[0]?.status === "interrupted"
                    ? uiText("已停止 · 原有结果和记录保留")
                    : session.status === "error"
                    ? uiText("本次执行失败 · 状态已保留")
                    : phaseName[session.phase || ""] || uiText("正在载入")}
              </span>
            </section>
            </details><div id="task-details-panel" className="rs-task-details" hidden={!taskDetails} onKeyDown={e => { if (e.key === "Escape") { setTaskDetails(false); document.querySelector<HTMLButtonElement>(".rs-task-toggle")?.focus(); } }}>
            <div className="fs-task-panel-bar"><strong>{uiText("任务说明与资料")}</strong><button onClick={() => { setTaskDetails(false); document.querySelector<HTMLButtonElement>(".rs-task-toggle")?.focus(); }}><X size={15} />{uiText("收起资料面板")}</button></div>
            <AssetContextBanner context={session.asset_context}/>{!!session.asset_input_revision&&<p className="rs-report-notice">{uiText("本次任务已采用资料输入 r")}{session.asset_input_revision}{uiText("。旧结果和引用保留；资料采用记录不代表研究影响已复核。可在“项目资料”查看版本与采用记录。")}</p>}{session.question && <div className="rs-task-question">{session.question}</div>}
            {uploadStatus && <div className="rs-report-notice">{uploadStatus}</div>}
            {!busy && (session.is_draft || session.can_upload) &&
              <label className="rs-upload-label">{uiText("补充本任务资料")}<input type="file" aria-label={uiText("补充本任务资料")} accept=".pdf,.docx,.md,.txt,.csv,.html,.htm,.png,.jpg,.jpeg,.webp"
                  disabled={sending} onChange={async (e) => { const file = e.target.files?.[0]; if (!file) return;
                    await uploadFile(file); e.target.value = "";
                  }} />
              </label>}
            {!!session.attachments?.length && <details className="rs-task-board"><summary>{uiText("本任务资料 ·") + " "}{session.attachments.length}{" " + uiText("份")}</summary>
              {session.attachments.map((file) => <p key={file.document_id}><a href={`/api/v1/research-sessions/${id}/attachments/${encodeURIComponent(file.document_id)}`}>{file.name}</a>{file.access_status&&file.access_status!=='active'&&(" " + uiText("· 使用已受限，请检查原项目"))}
                {" · "}{file.sections}{" " + uiText("个页面/章节")}{file.needs_vision ? (" " + uiText("· 可按需视觉识别")) : (" " + uiText("· 已解析，可检索"))}{file.project_origin&&(" " + uiText("· 项目资料快照，待核验"))}</p>)}
            </details>}
            {session.project_financial_data&&<div className="rs-report-notice" aria-label={uiText("本任务财务数据")}><span>{uiText("已保存项目SEC独立数据副本：")}{session.project_financial_data.project_origin.ticker}{uiText("。映射观测") + " "}{session.project_financial_data.counts.observations}{" " + uiText("条；原始标签、修订和期间仍需按研究问题核对。")}</span></div>}
            {session.project_access_error&&<p role="alert">{session.project_access_error}</p>}
            {session.research_stop_reason && <div className="rs-report-notice">
              <ShieldCheck size={17} /><span>{uiText("本次仍有未解决问题，已保留成果，不会自动整案重跑。")}{session.research_stop_reason === "material_findings_remain_after_targeted_correction" ? uiText("一轮定向修订后，重大问题仍未关闭。") :
                 session.research_stop_reason === "unresolved_data_or_author_response" ? uiText("数据、工具或责任作者仍有未解决项，请查看审查意见。") : session.research_stop_reason}
              </span></div>}
            {(researchTasks.length > 0 || (session.question && !session.report)) && (
              <details className="rs-task-board" open={!session.report}>
                <summary><Layers size={16} />{" " + uiText("本次研究分工") + " "}<span>{researchTasks.length ? uiText("当前任务视图 {0} 项", researchTasks.length) : uiText("任务摘要待同步")}{" " + uiText("· 按实际运行更新")}</span></summary>
                {!researchTasks.length && <p>{uiText("任务摘要尚未同步，可在“运行与费用”查看已记录的模型调用；这不表示研究尚未开始，也不会因此重新启动任务。")}</p>}
                <div className="rs-task-grid">{researchTasks.map((task) => (
                  <div className="rs-task-card" key={task.task_id}>
                    <div><strong>{actorName(task.owner_role || "研究专家")}</strong><span>{
                      ["submitted", "specialist_submission_accepted"].includes(task.status) ? uiText("已提交底稿") :
                      task.status === "running" ? uiText("研究中") : task.status === "error" ? uiText("执行失败") :
                      ["needs_attention", "specialist_human_review_handoff_emitted", "human_review_required"].includes(task.status) ? uiText("未完成 · 待处理") :
                      ["planned", "ready"].includes(task.status) ? uiText("等待执行") : uiText("状态待核实")
                    }</span></div>
                    <p>{task.objective}</p>
                    <small>{task.dependency_ids.length ? uiText("依赖：{0}", task.dependency_ids.join("、")) : uiText("可独立执行")}</small>
                  </div>
                ))}</div>
                {!!session.research_attempt_history?.length && <details><summary>{uiText("本任务各次研究尝试（保留未完成记录）")}</summary>
                  {session.research_attempt_history.map((attempt, i) => <p key={i}>{uiText("第") + " "}{i + 1}{" " + uiText("次 ·") + " "}{attempt.outcomes.filter(t => t.status === "submitted").length}{" " + uiText("份新底稿 ·") + " "}{attempt.outcomes.filter(t => t.status !== "submitted").map(t => `${t.task_id} 未完成`).join("、") || uiText("无未完成结果")}</p>)}
                </details>}
              </details>
            )}
            </div>
            {session.report && session.research_stop_reason && !taskDetails && <div className="rs-report-notice">
              <ShieldCheck size={16} /><span>{uiText("本次研究仍有未解决问题，已保存报告供审阅，不会自动重跑。")}</span>
              <button onClick={(e) => { sourceReturnFocus.current = e.currentTarget; setInspector("review"); setInspectorOpen(true); setAssetsOpen(false); }}>{uiText("查看未决审查")}</button>
            </div>}
            {(page === "activity" || progressOnly) && <RunWorkspace key={id} session={session} hidePreview={snapshotLost||session.thread_id!==id} unsettled={fixed.unsettled} currency={fixed.currency} events={allEvents} connected={connected} refresh={async () => { setSession(await sessionsApi.state(id)); await refresh(); }} onReport={() => setTab("report")} />}
            {(tab === "sources" || tab === "revisions") && displayedReport && <SessionLibrary key={`${id}:${historicalReport?.checkpoint_id || session.report_version}:${tab}`} session={session} checkpoint={historicalReport?.checkpoint_id||session.checkpoint_id} report={displayedReport} view={tab} />}
            <div className="rs-content-shell" data-tab={tab} hidden={tab === "sources" || tab === "revisions" || page === "activity" || page === "review" || progressOnly}>
            {displayedReport && <ResearchGraph key={`${id}:${historicalReport?.checkpoint_id || session.report_version}`} id={id} assistantId={session.studio_assistant_id}
              version={historicalReport?.report_version || session.report_version || 1} checkpoint={historicalReport?.checkpoint_id}
              report={displayedReport} digest={historicalReport?.report_digest || session.report_digest} canRevise={!historicalReport && !!session.can_respond}
              runs={session.runs || []} onRefresh={async () => { setSession(await sessionsApi.state(id)); await refresh(); }} active={tab === "graph"} onReport={() => setTab("report")} />}
            {tab === "report" && !!outline.length && <nav className="rs-outline" aria-label={uiText("报告目录")}>
              <label htmlFor="report-section-picker">{uiText("报告目录")}</label>
              <select id="report-section-picker" value={activeHeading} onChange={e => { setActiveHeading(e.target.value); document.getElementById(e.target.value)?.scrollIntoView({ block: "start" }); }}>
                <option value="">{uiText("选择章节")}</option>{outline.map(h => <option key={h.id} value={h.id}>{h.label}</option>)}
              </select>
              <div>{outline.map(h => <button key={h.id} aria-current={activeHeading === h.id ? "location" : undefined}
                onClick={() => { setActiveHeading(h.id); document.getElementById(h.id)?.scrollIntoView({ block: "start" }); }}>{h.label}</button>)}</div>
            </nav>}
            <div className={`rs-document rs-active-${tab}`} ref={documentWindow} onScroll={e => { if(tab==='conversation'){const el=e.currentTarget;followFlow.current=el.scrollHeight-el.scrollTop-el.clientHeight<110;awayFromEnd(!followFlow.current);} if (tab === "report" && !inspectorOpen) { trackSection(e.currentTarget); reportScroll.current = e.currentTarget.scrollTop; writeMemory(`reading:${id}:${historicalReport?.checkpoint_id || session?.report_version}`, reportScroll.current); } }}>
                <section className="rs-report-pane" aria-label={uiText("研究报告")}>
                  {session.report && <ReportVersions key={id} id={id} currentVersion={session.report_version || 1} onSelect={setHistoricalReport} />}
                  {!session.report&&<div className="rs-report-notice">{busy?uiText("研究进行中，可在运行与费用查看进度。"):uiText("本题暂时没有报告，可以查看已保存的对话与运行记录。")}</div>}
                  <article className="rs-prose" ref={reportArticle}>
                    {displayedReport&&<ManuscriptTitle title={displayedReport.title}/>}
                    {readingReport&&<div className="report-overview">
                      <div><strong>{historicalReport?uiText("历史稿"):uiText("当前稿")} v{historicalReport?.report_version||session.report_version||'—'}</strong>
                        <span>{outline.length}{" " + uiText("个章节")}</span><span>{Object.keys(displayedReport?.citations||{}).length}{" " + uiText("条引用记录")}</span>
                        {!historicalReport&&session.report_review&&<button onClick={e=>{sourceReturnFocus.current=e.currentTarget;setInspector('review');setInspectorOpen(true);setAssetsOpen(false);}}>
                          {busy?uiText("上次复核"):uiText("查看复核")} · {findings.length}{" " + uiText("条意见")}</button>}
                      </div>
                      <EvidencePanel key={reportTrail.key} trail={reportTrail} compact/>
                    </div>}
                    {displayedReport&&canOrganize&&<CaptureButton label={uiText("整理这版报告或选段")} origin={{thread_id:id,kind:'research',title:displayedReport.title||session.title,part:'report',checkpoint_id:historicalReport?.checkpoint_id||session.checkpoint_id}}/>}
                    {displayedReport && <details className="report-exports"><summary>{uiText("导出或保存这版报告")}</summary><div className="rs-export-actions"><span>{uiText("导出这版报告")}</span>
                      {([['html', uiText("网页阅读版")], ['pdf', 'PDF'], ['docx', 'Word'], ['pptx', 'PowerPoint'], ['md', 'Markdown']] as const).map(([format, label]) =>
                        <a key={format} href={`/api/v1/research-sessions/${id}/report/export/${format}${reportQuery}`} download>{label}</a>)}
                      {!!displayedReport.charts?.length && <a href="#report-chart-0">{uiText("查看") + " "}{displayedReport.charts.length}{" " + uiText("幅图表")}</a>}
                    </div>
                    <SaveProjectReport key={`${id}:${historicalReport?.checkpoint_id||session.report_digest}`} thread={id}
                      version={historicalReport?.report_version||session.report_version||1} digest={historicalReport?.report_digest||session.report_digest}
                      checkpoint={historicalReport?.checkpoint_id} projects={projects.index.projects}
                      onOpen={project=>setParams({view:'project',project})}/></details>}
                    {displayedReport?<ReportBody key={historicalReport?.checkpoint_id||session.report_version} report={displayedReport} lookup={!historicalReport&&reviewLookup?.thread===id&&reviewLookup.version===session.report_version?reviewLookup:undefined} onCitation={(key,c)=>cite(key,c,historicalReport?.checkpoint_id)} chartUrl={index=>`/api/v1/research-sessions/${id}/report/charts/${index}.png${reportQuery||`?v=${session.report_version}`}`}/>:<p>{uiText("报告尚未生成，请查看研究进展。")}</p>}
                  </article>
                </section>
                <div className="rs-conversation" aria-label={uiText("研究对话")}>
                  {session.question&&<div className="rs-message user">{session.question}</div>}{flowFor(1)}
                  {!session.question&&!session.conversation?.length && (
                    <div className="rs-conversation-empty">
                      <MessageSquare size={28} />
                      <h3>{uiText("从一个具体问题开始")}</h3>
                      <p>{uiText("例如：这个判断使用了哪些来源，还有哪些解释没有排除？")}</p>
                    </div>
                  )}
                  {session.conversation?.map((m, i) => (
                    <div key={i}><div className={`rs-message ${m.role}`}>
                      <span className="rs-message-label">
                        {m.role === "user"
                          ? uiText("你 · 公开反馈")
                          : m.role === "system" ? uiText("运行提示 · 不是模型回答") : uiText("研究 Agent")}
                      </span>
                      <div className="rs-prose">
                        <Markdown
                          text={m.content}
                          citations={m.citations}
                          onCitation={cite}
                        />
                      </div>
                      {canOrganize&&m.role!=="system"&&m.content&&<CaptureButton label={uiText("整理这段话")} hint={m.content} origin={{thread_id:id,kind:"research",title:session.title,part:"dialogue",checkpoint_id:session.checkpoint_id}}/>}
                    </div>{m.role==='user'&&flowFor(1+session.conversation!.slice(0,i+1).filter(x=>x.role==='user').length)}</div>
                  ))}
                  {flowFor(0)}
                  {page==="conversation"&&session.status==="error"&&<RequestFailure research events={allEvents.filter(e=>e.run_id===session.runs?.[0]?.run_id)}/>}
                  <RoundStream events={allEvents.filter(e=>!session.runs?.some(r=>r.run_id===e.run_id))} actions={(flowTrail.data?.actions||[]).filter(a=>!session.runs?.some(r=>r.run_id===a.run_id))} trail={flowTrail} heading={uiText("未绑定到具体轮次的记录")}/>
                  {page==="conversation"&&!!flowProgress.length&&!snapshotLost&&<LiveResearch rows={flowProgress} connected={connected}/>}
                  {flowTrail.more&&<button onClick={flowTrail.more}>{uiText("载入更多动作与来源")}</button>}
                  {flowTrail.error&&<button onClick={flowTrail.refresh}>{uiText("资料回执暂不可读，重新核对")}</button>}
                  {busy && (
                    <div className="rs-working">
                      <LoaderCircle size={16} className="rs-spin" />{" "}{uiText("正在按需读取材料与工具反馈。可在研究现场查看实时活动。")}</div>
                  )}
                  {displayedReport&&<section className="flow-report" aria-label={uiText("研究成果")}>
                    <FileText size={19}/>
                    <button onClick={()=>setTab("report")}>{historicalReport?uiText("历史稿"):uiText("阅读研究报告")} · v{historicalReport?.report_version||session.report_version} · {displayedReport.title} →</button>
                    {!historicalReport&&<small>{busy?uiText("上次保存的报告 · 研究仍在进行"):phaseName[session.phase||""]||(session.phase==="human_review"?uiText("等待人工审阅"):uiText("已保存"))} · {Object.keys(displayedReport.citations||{}).length}{" " + uiText("条引用记录")}</small>}
                    {!historicalReport&&session.report_review&&<>
                      <button onClick={e=>{sourceReturnFocus.current=e.currentTarget;setInspector("review");setInspectorOpen(true)}}>{busy?uiText("上次复核"):uiText("复核意见")} · {findings.length}</button>
                      {session.report_review.summary&&<p>{session.report_review.summary}</p>}
                    </>}
                  </section>}
                  <div ref={conversationEnd} />
                </div>
            </div>
            {away&&tab==='conversation'&&<button className="flow-jump" onClick={()=>{followFlow.current=true;awayFromEnd(false);conversationEnd.current?.scrollIntoView({block:'end'});}}>{uiText("回到最新 ↓")}</button>}
            <footer className="rs-compose">
              <textarea
                aria-label={uiText("问题或修订意见")}
                value={text}
                onChange={(e) => { setText(e.target.value); writeMemory(`conversation:${id}`, e.target.value); }}
                maxLength={16000}
                placeholder={
                  action === "ask"
                    ? uiText("追问这个判断的依据、口径或其他解释…")
                    : uiText("说明哪一处需要修订，以及你希望核实的问题…")
                }
                onKeyDown={(e) => {
                  if (
                    (e.ctrlKey || e.metaKey) &&
                    e.key === "Enter" &&
                    !busy &&
                    session.can_respond &&
                    text.trim()
                  ) {
                    e.preventDefault();
                    send();
                  }
                }}
              />

              <div className="rs-compose-tools"><RoundTools round={round} settings={()=>{const el=document.querySelector<HTMLDetailsElement>(".rs-flow-settings");if(el){el.open=true;el.scrollIntoView();}}}/>
                <div>
                  <button
                    className={action === "ask" ? "active" : ""}
                    onClick={() => setAction("ask")}
                  >
                    <MessageSquare size={14} />{" " + uiText("追问")}</button>
                  <button
                    className={action === "revise" ? "active" : ""}
                    onClick={() => setAction("revise")}
                  >
                    <FileText size={14} />{" " + uiText("定向修订")}</button>
                </div>
                <span>
                  {action === "ask"
                    ? uiText("回答问题，不自动重写报告")
                    : uiText("按实际责任路由修订并复核")}
                </span>
              </div>
              {action === "ask" && (
                <div className="rs-answer-mode">
                  <label htmlFor="answer-mode">{uiText("处理模式")}</label>
                  <select id="answer-mode" value={answerMode}
                    disabled={busy || sending}
                    onChange={(e) => setAnswerMode(e.target.value as "quick" | "deep")}>
                    <option value="quick">{uiText("简短回答")}</option>
                    <option value="deep">{uiText("深入分析")}</option>
                  </select>
                  <small>{answerMode === "quick" ? uiText("查数、出处与简短解释；资料按需读取") : uiText("复杂推断与多来源分析；通常耗时更长")}</small>
                </div>
              )}
              {session.sponsorship?<small>{uiText("组织资助 ·") + " "}{fixed.label} · {fixed.checking?uiText("核对额度中"):uiText("本会话固定")}</small>:<details className="flow-mode" open={!executionReady(actionExecution)}><summary>{uiText("模式与模型 ·") + " "}{({normal:"普通研究",standard:"团队研究",auto:"自由调度",selected:"指定专家",single:"单 Agent"} as Record<string,string>)[actionExecution.mode]} · {actionExecution.model==="default"?uiText("按角色配置"):actionExecution.model}</summary><ExecutionPicker value={actionExecution} onChange={setActionExecution} disabled={busy} action={action} assistantId={session.studio_assistant_id}/></details>}
              {session.research_guidance?.length ? <details><summary>{uiText("已保存的运行中意见（")}{session.research_guidance.length}）</summary>
                {session.research_guidance.map((g, i) => <p key={i}>{g.message}</p>)}
                <small>{uiText("在后续阶段交接时读取。以运行记录中的“用户补充意见”事件确认是否已送达。")}</small></details> : null}
              <div className="rs-compose-bottom">
                {!busy && session.can_continue_remaining && <button disabled={sending||fixed.blocked} onClick={async () => {
                  setSending(true); try { await sessionsApi.continueRemaining(id); setSession(await sessionsApi.state(id)); }
                  catch (e) { setError((e as Error).message); } finally { setSending(false); }
                }}>{uiText("继续未完成工作 · 新运行额度")}</button>}
                {busy&&!!round.refs.length&&<small>{uiText("运行中补充意见只接收文字。请移除选定版本，或等本轮结束再一并追问。")}</small>}
                  {busy && session.question && <button disabled={sending || !!round.refs.length || !text.trim()} onClick={async () => {
                  setSending(true); try { await sessionsApi.guidance(id, text); setText(""); setSession(await sessionsApi.state(id)); }
                  catch (e) { setError((e as Error).message); } finally { setSending(false); }
                }}>{uiText("补充意见 · 下阶段读取")}</button>}
                {!busy && session.phase === "research_needs_attention" && <button onClick={async () => {
                  try { await sessionsApi.acknowledgeIncomplete(id); setSession(await sessionsApi.state(id)); }
                  catch (e) { setError((e as Error).message); }
                }}>{uiText("确认已查看 · 不重跑")}</button>}
                <small>
                  {session.can_respond
                    ? uiText("模型可按需读取资料 · Ctrl / ⌘ + Enter 发送")
                    : busy
                      ? uiText("运行中可停止；不会自动重发未知结果的调用")
                      : uiText("当前不在可继续的人工审阅点")}
                </small>
                {busy && activeRun ? (
                  <button
                    className="rs-stop"
                    onClick={async () => {
                      try {
                        await sessionsApi.cancel(id, activeRun.run_id);
                        setSession(await sessionsApi.state(id));
                      } catch (e) {
                        setError((e as Error).message);
                      }
                    }}
                  >
                    <Square size={12} />{" " + uiText("停止")}</button>
                ) : session.can_abandon_question ? (
                  <button className="rs-stop" disabled={sending} onClick={async () => {
                    setSending(true);
                    try {
                      await sessionsApi.abandonQuestion(id);
                      setTab("conversation");
                      setSession(await sessionsApi.state(id));
                    } catch (e) { setError((e as Error).message); }
                    finally { setSending(false); }
                  }}>{uiText("返回审阅 · 不重试")}</button>
                ) : (
                  <button
                    className="rs-send"
                    aria-label={uiText("发送")}
                    disabled={!!round.block || !text.trim() || fixed.blocked || (!session.sponsorship&&!executionReady(actionExecution)) || !session.can_respond || busy}
                    onClick={() => send()}
                  >
                    <ArrowUp size={19} />
                  </button>
                )}
              </div>
            </footer>
            </div>
          </>
        )}
        </div>
        {error && (
          <div className="rs-error" role="alert">
            <span>{error}</span>
            <button aria-label={uiText("关闭提示")} onClick={() => setError("")}>
              <X size={15} />
            </button>
          </div>
        )}
      </main>
      {selected?.scope===id&&selected&&<CitationReader trail={tab==='report'&&selected.checkpoint===reportTrail.data?.checkpoint_id?reportTrail:undefined} selection={selected} load={loadCitation} onClose={dismissCitation}/>}
      {assetsOpen&&<ProjectAssetsPanel key={assetProject} projects={projects.index.projects} initialProject={assetProject} thread={id} onClose={closeAssets}/>}
      <aside className={`rs-inspector ${inspectorOpen ? "rs-inspector-open" : ""}`} aria-label={uiText("审查与运行详情")} hidden={assetsOpen || !inspectorOpen || globalPage || creating || page === "activity"}>
        <header>
          <span>
            <Radio size={16} /> {inspector === "review" ? uiText("审查意见") : uiText("运行与费用")}
          </span>
          <span className={connected ? "rs-live" : "rs-muted"}>
            {connected ? uiText("实时连接") : uiText("已保存状态")}
          </span>
          <button ref={inspectorClose} aria-label={uiText("关闭详情")} onClick={closeInspector}><span className="rs-return-label">{uiText("返回阅读")}</span><X size={16} /></button>
        </header>
        <div className="rs-inspector-tabs">
          <button
            className={inspector === "review" ? "active" : ""}
            onClick={() => setInspector("review")}
          >{uiText("审查") + " "}{findings.length > 0 && <b>{findings.length}</b>}
          </button>
          <button
            className={inspector === "activity" ? "active" : ""}
            onClick={() => setInspector("activity")}
          >{uiText("运行")}</button>
        </div>
        <div className="rs-inspector-content">
          {inspector === "review" && (
            <>
              <h3>{uiText("需要核实的判断")}</h3>
              {busy && <p>{session?.report_review ? uiText("运行中：下方是上一轮已保存的审查，本轮复核尚未完成。") : session?.workpaper_reviews?.length ? uiText("底稿审查已提交，下方保留原始发现；责任修订与报告终审仍在继续。") : uiText("研究正在进行，独立审查尚未交稿。可切换到“运行”查看当前活动。")}</p>}
              <p className="rs-helper">{uiText("复核意见由模型生成。请对照原文判断，也可以提出异议或交给作者修订。")}</p>
              {findings.map((f, i) => (
                <details
                  className="rs-finding"
                  key={f.finding_id}
                  open={i === 0}
                >
                  <summary>
                    <span className={`rs-severity ${f.severity}`}>
                      {f.severity === "material" ? uiText("重大") : uiText("建议")}
                    </span>
                    <span>
                      {f.finding_id.replace(/^R\d+_/, "").replaceAll("_", " ")}
                    </span>
                    <ChevronRight size={15} />
                  </summary>
                  <blockquote>{f.report_quote}</blockquote>
                  {readingReport&&!historicalReport&&f.report_quote&&<button onClick={()=>{
                    setInspectorOpen(false);
                    setReviewLookup({text:f.report_quote,version:session.report_version,thread:id});
                  }}>{uiText("在本版报告中查找这段话")}</button>}
                  <p>{f.diagnosis}</p>
                  {f.responsibility && <p className="rs-helper">{uiText("责任：")}{responsibilityName[f.responsibility]}
                    {!!f.paper_ids?.length && ` · ${f.paper_ids.join("、")}`}</p>}
                  <div className="rs-recommendation">{f.requested_change}</div>
                  <button
                    onClick={() => {
                      setAction("revise");
                      setText(
                        `请核查下面这条审查意见，原始资料优先于审查者意见。若成立，修订对应内容与重复结论；若不成立，保留有来源支撑的判断。\n原文：${f.report_quote}\n问题：${f.diagnosis}\n建议：${f.requested_change}`,
                      );
                    }}
                  >{uiText("作为修订反馈") + " "}<ChevronRight size={13} />
                  </button>
                </details>
              ))}
              {!findings.length && (
                <p className="rs-muted">
                  {session
                    ? session.report_review ? uiText("最终报告审查未列出问题；仍需人工判断。") : uiText("最终报告审查尚未提交；已完成的研究阶段审查见下方。")
                    : uiText("打开研究会话后显示真实审查结果。")}
                </p>
              )}
              {session?.report_review && (
                <details className="rs-review-summary">
                  <summary>{uiText("阅读完整审查摘要")}</summary>
                  <p>{session.report_review.summary}</p>
                  {session.report_review.unresolved_data_requests?.map(
                    (x, i) => (
                      <p key={i}>{x}</p>
                    ),
                  )}
                </details>
              )}
              {session?.synthesis_review && <details className="rs-review-summary">
                <summary>{uiText("Lead 综合判断的独立复核")}</summary>
                <p>{session.synthesis_review.summary}</p>
                {session.synthesis_review.findings.map(f => <div key={f.finding_id}>
                  <strong>{f.severity === "material" ? uiText("重大") : uiText("建议")} · {responsibilityName[f.responsibility || ""] || uiText("待定位")} {f.paper_ids?.join("、")}</strong>
                  <p>{f.diagnosis}</p><p>{f.requested_change}</p>
                </div>)}
                {session.synthesis_review.unresolved_data_requests?.map((item, i) => <p key={i}>{item}</p>)}
              </details>}
              {session?.workpaper_reviews?.map(review => <details className="rs-review-summary" key={review.actor}>
                <summary>{actorName(review.actor)}{" " + uiText("· 原始底稿审查（")}{review.findings.length}{" " + uiText("条）")}</summary>
                <p className="rs-helper">{uiText("这是研究中途的原始发现，是否已修正以随后综合复核和报告终审为准。")}</p>
                <p>{review.summary}</p>
                {review.findings.map(f => <div key={f.finding_id}>
                  <strong>{f.paper_id} · {f.severity === "material" ? uiText("重大") : uiText("建议")}</strong>
                  <blockquote>{f.problematic_quote}</blockquote><p>{f.diagnosis}</p><p>{f.requested_change}</p>
                </div>)}
              </details>)}
              {session?.can_accept && (
                <button
                  className="rs-accept"
                  onClick={() => send("accept", "")}
                >
                  <Check size={15} />{" " + uiText("人工确认本版 · 不发布")}</button>
              )}
            </>
          )}
          {inspector === "activity" && (
            <>
              <h3>{uiText("真实调用，不是模拟进度")}</h3>
              <div className="rs-answer-mode">
                <label htmlFor="usage-run">{uiText("查看请求用量与活动")}</label>
                <select id="usage-run" value={usageRun?.run_id || ""} onChange={e => setUsageRunId(e.target.value)}>
                  {session?.runs?.map(r => <option key={r.run_id} value={r.run_id}>
                    {new Date(r.created_at).toLocaleTimeString(displayLocale)} · {r.human_action === "research" ? uiText("完整新研究") : r.human_action === "continue_remaining" ? uiText("接续同任务余下流程") : r.human_action === "ask" ? (r.answer_mode === "quick" ? uiText("简短回答") : uiText("深入分析")) : r.human_action === "revise" ? uiText("报告修订") : r.human_action === "abandon_failed_question" ? uiText("放弃失败追问") : r.human_action === "return_stopped_question" ? uiText("停止后返回审阅") : uiText("载入 / 审阅")} · {r.status === "interrupted" ? uiText("已停止") : r.status}
                  </option>)}
                </select>
              </div>
              <div className="rs-usage">
                <div><small>{uiText("已知部分估费 · 非账单")}</small><strong>{usageRun?.cost_estimate ? `¥${usageRun.cost_estimate.known_cny.toFixed(3)}` : "—"}</strong>
                  <small>{uiText("未计入进行中 / 缺失用量；单价") + " "}{usageRun?.cost_estimate?.price_as_of || uiText("待确认")}</small></div>
                <div>
                  <small>{uiText("所选请求 · 已记录调用")}</small>
                  <strong>{usageRun?.usage?.recorded_requests ?? "—"}</strong>
                </div>
                <div>
                  <small>{uiText("所选请求 · 已报告 tokens")}</small>
                  <strong>{usageRun?.usage ? format(usageRun.usage.total_tokens) : "—"}</strong>
                </div>
              </div>
              <p className="rs-helper">
                {usageRun?.usage ? <>{uiText("输入") + " "}{format(usageRun.usage.input_tokens)}{" " + uiText("· 输出") + " "}{format(usageRun.usage.output_tokens)} · {usageRun.usage.unknown_or_pending_requests}{" " + uiText("次用量待定 / 未知。")}{usageRun.usage.partial_audit && uiText("审计记录尚不完整。")}</> : uiText("没有本次模型用量记录；载入报告或放弃追问不会发起模型调用。")}
              </p>
              <p className="rs-helper">
                {usageRun?.usage && <>{uiText("所选请求缓存：已知命中") + " "}{format(usageRun.usage.cache_hit_tokens || 0)}{" " + uiText("/ 未命中") + " "}{format(usageRun.usage.cache_miss_tokens || 0)} tokens；{usageRun.usage.unknown_cache_requests ?? uiText("未知")}{" " + uiText("次缓存明细待定。")}</>}
                {usageRun?.elapsed_ms !== undefined && <>{" " + uiText("执行耗时") + " "}{(usageRun.elapsed_ms / 1000).toFixed(1)}{" " + uiText("秒（含调度与工具）。")}</>}
              </p>
              {cumulative && <>
                <h4>{uiText("本任务累计 · 全部") + " "}{cumulative.native_runs}{" " + uiText("次原生运行")}</h4>
                <div className="rs-usage">
                  <div><small>{uiText("已知部分估费 · 非账单")}</small><strong>¥{cumulative.known_cny.toFixed(3)}</strong></div>
                  <div><small>{uiText("已记录模型调用")}</small><strong>{cumulative.recorded_requests}</strong></div>
                  <div><small>{uiText("已报告 tokens")}</small><strong>{format(cumulative.total_tokens)}</strong></div>
                </div>
                <p className="rs-helper">{uiText("输入") + " "}{format(cumulative.input_tokens)}{" " + uiText("· 输出") + " "}{format(cumulative.output_tokens)}{uiText("；缓存已知命中") + " "}{format(cumulative.cache_hit_tokens)}{" " + uiText("/ 未命中") + " "}{format(cumulative.cache_miss_tokens)}，{cumulative.unknown_cache_requests}{" " + uiText("次缓存明细未知。已记录模型耗时合计") + " "}{(cumulative.elapsed_ms / 1000).toFixed(1)}{" " + uiText("秒，")}{cumulative.unknown_elapsed_requests}{" " + uiText("次耗时未知。")}</p>
                <p className="rs-helper">{cumulative.unknown_or_pending_requests}{" " + uiText("次用量待定 / 未知，")}{cumulative.unpriced_requests}{" " + uiText("次未计价，")}{cumulative.missing_audit_runs}{" " + uiText("次运行缺少用量记录。")}{cumulative.partial_audit && uiText("存在未完整读取的审计记录。")}{cumulative.notice}</p>
              </>}
              <p className="rs-helper">{uiText("活动视图当前载入") + " "}{models.length}{" " + uiText("次模型结果记录、")}{format(totals.tokens)}{" " + uiText("个已报告 tokens。下方仅显示所选请求，最新事件在前；可在上方切换查看历史请求。")}</p>
              <div className="rs-agent-cards">
                {[...new Set(visibleEvents.filter(e => e.kind === "model").map(e => e.actor))].map((role) => (
                  <div key={role}>
                    <span className="rs-agent-avatar">
                      {role.startsWith("author_") ? "A" : role.charAt(0).toUpperCase()}
                    </span>
                    <span>
                      {actorName(role)}
                      <small>
                        {visibleModels.filter((x) => x.actor === role).length}{" "}{uiText("次已报告调用")}</small>
                    </span>
                  </div>
                ))}
              </div>
              <div className="rs-event-list">
                {[...visibleEvents].reverse().map((e, i) => (
                  <div key={i}>
                    <span
                      className={`rs-event-dot ${e.status === "error" || e.status === "provider_failed" ? "error" : ""}`}
                    />
                    <div>
                      <strong>{actorName(e.actor)}</strong>
                      <span>
                        {e.kind === "tool"
                          ? e.tool
                          : e.kind === "model"
                            ? e.model || uiText("模型")
                            : uiText("任务节点")}
                      </span>
                      <small>
                        {e.event === "started"
                          ? uiText("开始")
                          : e.error_type === "CancelledError"
                            ? uiText("已中断 · 用量未知")
                          : e.status === "handoff"
                            ? uiText("已交接")
                            : e.status === "success"
                              ? uiText("已返回")
                              : e.status || e.event}
                        {e.total_tokens !== undefined &&
                          ` · ${format(e.total_tokens)} tokens`}
                        {e.correction_round !== undefined && ` · ${e.correction_round ? "定向修订轮" : "首次执行"}`}
                        {!!e.responsible_paper_ids?.length && (" " + uiText("· 回派 {0}", e.responsible_paper_ids.join("、")))}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
              {!visibleEvents.length && (
                <p className="rs-muted">{uiText("提交追问或修订后，这里展示原生子 Agent 的模型与工具事件。已保存用量来自后端，不模拟动画。")}</p>
              )}
              <button
                className="rs-reconnect"
                disabled={!activeRun}
                onClick={() => setReconnect((n) => n + 1)}
              >
                <RefreshCw size={13} />{" " + uiText("重新连接事件流")}</button>
              <div className="rs-trace-note">
                LangSmith + PostgreSQL
                <br />{uiText("原生运行 ID")}{" "}
                <code>{usageRun?.run_id || uiText("尚未创建")}</code>
              </div>
            </>
          )}
        </div>
        <footer className="rs-inspector-footer">
          <ShieldCheck size={14} />{" " + uiText("展示公开依据，不展示私有思维链")}</footer>
      </aside>
    </div>
  );
}
