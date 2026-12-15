import { uiText } from '../i18n/locale';
import {useRunDirections, SendDirection, DirectionNotes, type Direction} from './RunDirections';
import {JudgmentTrail} from './JudgmentTrail';
import {SessionShelf,ShelfButton,AnswerSources,pref} from './SessionShelf';
import {AnswerChanges, AnswerPaperReview, type ReviewTarget} from './AnswerPaperReview';
import {AnswerOutline} from './ResearchContinuity';
import {Changes} from './ResearchArchive';
import {MarkMenu} from './SessionMarks';
import {Fragment} from 'react';
import {DeferredTurn,type ConversationIndex} from './DeferredTurn';
import type {Message} from './conversationTurns';
import {Transcript,AnswerTail} from './ConversationHistory';
import {conversationTurns,blockFailed,type ActivityBlock} from './conversationTurns';
import {RoundStream} from './RoundStream';
import {RoundTools,useRound} from './RoundTools';
import {Unsettled} from './ReservationDetails';
import {AnswerPreview,RequestFailure,useSnapshots,billingRevision} from './GenerationStatus';
import {currentGeneration,generation,stageLabel,elapsed} from './researchActivity';
import {fixedEffort} from '../api/modelDisplay';
import {usePersonalModels} from './PersonalModels';
import {useSponsoredModel,useThreadModel} from './SponsoredModels';
import {useEvidence} from './evidence';
import {EvidenceBrowser,EvidencePanel,ActionSources} from './EvidencePanel';
import {AnswerEvidence} from './AnswerEvidence';
import { PersonalResearchKey } from "./PersonalResearchKey";
import {AssetContextBanner} from './AssetContextBanner';
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import {ResearchRequest,handoff as reviewPrompt} from './ResearchRequest';

import { ChevronDown, Files, Settings2, ArrowUp, GitBranch, Layers, Link, MessageSquare, Paperclip, Plus, Square, X } from "lucide-react";
import { ContextUsage } from "./ContextUsage";
import { WorkingNotes } from "./WorkingNotes";
import { UserContextMenu } from "./UserContextMenu";
import { ConversationMemory, type ContextMemory } from "./ConversationMemory";
import {activities, activityState, isHistoryReceipt, mergeEvents, sourceLabel} from "./researchActivity";
import {HistoryActivity} from "./HistoryActivity";
import {SponsoredRecord,useSponsorship} from './Sponsorship';
import {CurrentWorkProject,useNewWorkProject} from './WorkProjectChoice';
import {CaptureButton} from './WorkCapture';
import {FixedHistoryScope,HistoryScope} from './HistoryScope';
import type {Sponsorship} from '../api/reportSessions';
import {useNewSessionBudget} from "./NewSessionBudget";
import type { Event, Session, ResearchConfiguration } from "../api/reportSessions";
import {conversationRequest as request,uploadConversation} from '../api/conversationRequest';
import {ProjectThreads,deskUrl} from './ProjectThreads';
import {ProjectNavigation} from './ProjectNavigation';
import {useWorkspaceProjects} from './workspaceProjects';
import {useConversationActivity} from './projectReads';
import {useBuffer,useResearchDraft} from './ResearchDraft';
import "./research-session.css";
import "./workspace-design.css";

import {SinceRequest} from './ActivityTimeline';

type Handoff = {source_thread:string;checkpoint_id:string;note:string};
type HandoffPreview = Handoff & {title:string;message_count:number;evidence_count:number;latest_user_request:string;notice:string};
type Approval = {id:string;value:{action_requests:{name:string;args:Record<string,unknown>;description?:string}[]}};
type Conversation = { directions?:Direction[]|null; desk_refs?:import("../api/desk").Ref[]; reasoning_effort?:string|null; personal_project_id?:string|null; exclude_research_history?:boolean; sponsorship?:Sponsorship; asset_input?:{finsight_asset_revision?:number;finsight_asset_memory?:{version:number;body:string}}; asset_context?:import('../api/assetWorkspace').AssetContext; harness?:string; thread_id: string; title: string; status: string; messages: Message[]; events: Event[]; runs: NonNullable<Session["runs"]>; permissions_notice: string; attachments?: {document_id:string;name:string}[];handoff?:Handoff;checkpoint_id?:string;approvals?:Approval[];approval_sources?:Record<string,{title:string;preview:string;source_url?:string;source_role?:string;unit?:string;period_start?:string;period_end?:string;accession_numbers?:string[]}> };

import type {Assistance} from './desk/assistance'
type EmbeddedConversation={thread:string;onThread:(id:string)=>void;onResearch:(checkpoint:string,question:string)=>Promise<void>;onRemember:(text:string)=>void};
import {ResearchDiscovery} from './desk/ResearchDiscovery'
// Preview only the public checkpoint. Leave the full wording and source IDs available.
function checkpointPreview(content:string){
  const parts=/^\*\*阶段底稿（尚未定稿）\*\*\s+([\s\S]+?)\s+\*\*目前依据\*\*[\s\S]+?\*\*仍待核对\*\*\s+([\s\S]+)/.exec(content.trim());
  if(!parts)return null;
  const excerpt=(body:string)=>{
    const plain=body.replace(/（(?:均为\s+)?revision\s+\d+、state=\w+、is_trial_copy=\w+[^（）]*）/gi,'')
      .replace(/（报 [a-z]+(?:_[a-z]+)+）/g,'').replace(/\*\*/g,'').trim();
    const first=plain.split(/(?<=[。！？])|\n/)[0];
    const colon=first.search(/[：:]/);
    if(colon>24&&first.length>90)return first.slice(0,colon)+'…';
    return first.length<=132?first:first.slice(0,128)+'…';
  };
  return [excerpt(parts[1]),excerpt(parts[2])];
}

export default function ConversationWorkspace({embedded,partner}:{embedded?:EmbeddedConversation;partner?:Assistance}={}) {
  const [params, setUrlParams] = useSearchParams(); const id = partner?.thread ?? embedded?.thread ?? params.get("thread") ?? "";
  const setParams=(value:{thread?:string})=>{if(embedded||partner)(partner||embedded)!.onThread(value.thread||'');else setUrlParams(value);};
  const [threads, setThreads] = useState<Conversation[]>([]), [stored, setSession] = useState<Conversation | null>(null);
  const session=stored?.thread_id===id?stored:null;
  const projects=useWorkspaceProjects();
  const {setBuffers}=useResearchDraft();
  const projectId=!embedded&&id&&session?.thread_id===id?(projects.index.assignments[id]||session.personal_project_id||''):'';
  const project=partner?undefined:projects.index.projects.find(p=>p.id===projectId);
  const bufferId=id||(partner?'side:'+partner.project:'new:'+JSON.stringify([params.get('workProject'),!!embedded]));
  const [text, setText] = useBuffer('chat-text:'+bufferId,()=>''), [error, setError] = useState(""), [sending, setSending] = useState(false);
  const [effort,setEffort]=useState('default');
  const [model, setModel] = useState("deepseek-v4-flash"), [permission, setPermission] = useState("request_standard");
  const [live, setLive] = useState<Event[]>([]); const current = useRef(id); current.current = id;
  const allChats=!embedded&&!id&&params.get('history')==='all';
  const [navOpen,setNavOpen]=useState(allChats);
  useEffect(()=>{setNavOpen(allChats);},[allChats]);
  const [files,setFiles]=useBuffer('chat-files:'+bufferId,()=>[] as File[]);
  // The URL can change before React commits the new composer. Keep the
  // source visible until the destination owns the same text and files.
  const transfer=useRef<{from:string;to:string;text:string;files:File[]}|null>(null);
  useEffect(()=>{
    const moved=transfer.current;
    if(!moved||id!==moved.to)return;
    transfer.current=null;
    setBuffers(old=>{
      const next=new Map(old);
      for(const [prefix,value] of [['chat-text:',moved.text],['chat-files:',moved.files]] as const){
        if(old.get(prefix+moved.from)===value&&old.get(prefix+moved.to)===value)next.delete(prefix+moved.from);
      }
      return next;
    });
  },[id,setBuffers]);
  function carry(thread:string,remaining:File[]){
    setBuffers(old=>new Map(old).set('chat-text:'+thread,text).set('chat-files:'+thread,remaining));
  }
  const uploadInput = useRef<HTMLInputElement>(null);
  const handoffDialog = useRef<HTMLDialogElement>(null);
  const [handoff, setHandoff] = useState<HandoffPreview | null>(null), [handoffNote, setHandoffNote] = useState("");
  const [copied, setCopied] = useState(false);
  const [harness,setHarness]=useState('native');
  const [excludeHistory,setExcludeHistory]=useState(false);
  const [bookProject,permitBooks]=useState('');
  useEffect(()=>{permitBooks('')},[id,excludeHistory]);
  useEffect(()=>{if(id)setExcludeHistory(false);},[id]);
  const [keyStatus,setKeyStatus]=useState<Pick<ResearchConfiguration,'personal_keys_enabled'|'personal_key_required'|'personal_key_configured'|'personal_budget'>|null>(null);
  useEffect(()=>{
    let live=true;
    fetch('/api/v1/personal-research-key',{cache:'no-store'}).then(async response=>{
      if(response.ok && live){const value=await response.json();if(live)setKeyStatus(value);}
    }).catch(()=>{});
    return ()=>{live=false;};
  },[]);
  const [draft,setDraft]=useState<{run:string;messages:Record<string,string>}>();
  const [connected,setConnected]=useState(false);
  const [above,setAbove]=useState(false);
  useEffect(()=>setAbove(false),[id]);
  const reading = useRef<HTMLDivElement>(null), followBottom = useRef(true);
  const [showTrail,setShowTrail]=useState(false);
  useEffect(()=>{followBottom.current=true;setShowTrail(params.get('workEvidence')==='1');},[id]);
  const ticket=useRef(0),poll=useRef<()=>void>(()=>{});
  const [syncLost,setSyncLost]=useState(false);
  // A successful POST owns the question until the first authorized read.
  // Retain only the analyst's text, never the attached selection or file data.
  const [submitted,markSubmitted]=useState<{thread:string;question:string}|null>(null);
  const confirming=!!id&&submitted?.thread===id;
  const visible=useRef(session as (Conversation&ConversationIndex)|null);visible.current=session;
  const latestDetail=async(check=false)=>{
    const old=visible.current;
    const token=check&&old?.thread_id===id&&old.view==='latest'?old.snapshot:'';
    const value=await request<Conversation&ConversationIndex>(`/${id}?view=latest`+(token?'&snapshot='+encodeURIComponent(token):''));
    if(token&&old&&value.view==='unchanged'&&value.snapshot===token&&value.thread_id===id)return old;
    if(value.thread_id!==id||!Array.isArray(value.messages)||!Array.isArray(value.runs)||!Array.isArray(value.events)||
      (value.view&&value.view!=='full'&&(value.view!=='latest'||!value.snapshot||!Array.isArray(value.deferred_turns))))throw Error(uiText("无法核对会话版本。"));
    return value;
  };
  const refresh=async()=>{
    const n=++ticket.current;
    try{
      const value=await latestDetail();
      if(current.current===id&&ticket.current===n){setSession(value);setSyncLost(false);}
    }catch(e){
      if(current.current===id&&ticket.current===n&&visible.current?.view==='latest'){
        setSession(null);setLive([]);setDraft(undefined);setSyncLost(true);
      }
      throw e;
    }
  };
  const [nextPage,setNextPage]=useState<number|null>(null),[loadingMore,setLoadingMore]=useState(false);
  const directory=useRef(0);
  async function list(offset:number){
    const n=++directory.current;
    setLoadingMore(true);
    try{
      const rows=await request<Conversation[]>('?offset='+offset+'&limit=100');
      if(n!==directory.current)return;
      const known=new Set((offset?threads:[]).map(t=>t.thread_id));
      const fresh=rows.filter(t=>!known.has(t.thread_id));
      if(offset&&rows.length&&!fresh.length)throw Error(uiText("对话目录未继续翻页，请重新打开核对。"));
      setThreads(offset?[...threads,...fresh]:fresh);
      setNextPage(rows.length===100?offset+100:null);
    }catch(e){if(n===directory.current)setError((e as Error).message);}
    finally{if(n===directory.current)setLoadingMore(false);}
  }
  const listNeeded=!partner&&(!id||(!project&&(!projects.index.assignments[id]||!!session)));
  useEffect(()=>{if(listNeeded&&!sending)void list(0);return ()=>{++directory.current;};},[id,sending,listNeeded]);
  useEffect(() => { setSession(null); setSyncLost(false); setLive([]); setError(""); }, [id]);
  useEffect(() => {
    // The new thread ID arrives before the projects list finishes updating.
    // Reading on both ID and submit transitions used to launch two identical
    // detail requests and invalidate the first receipt in a cold conversation.
    if (!id || sending) return;
    let closed = false, loading = false, idleReads = 0, syncFailures=0;
    let timer: number | undefined;
    const load = async () => {
      window.clearTimeout(timer);
      if (closed || document.hidden || loading) return;
      loading = true;
      let delay = 3000;
      const n=++ticket.current;
      try {
        const value = await latestDetail(true);
        syncFailures=0;
        if (!closed&&ticket.current===n) {
          setSession(old=>old&&(old===value||JSON.stringify(old)===JSON.stringify(value))?old:value);
          markSubmitted(prev=>prev?.thread===id?null:prev);
          setSyncLost(false);
        }
        if (value.runs.some(run => ["running", "pending"].includes(run.status))) {
          idleReads=0;
          delay=2500;
        } else if(partner&&!value.approvals?.length&&value.status!=='busy'){
          // The completed assistant remains mounted alongside other files.
          // Recheck on focus, visibility, a new send or explicit sync only.
          delay=0;
        } else if (++idleReads>3) delay=12000;
      } catch(e) {
        delay=Math.min(30000,1500*2**Math.min(5,syncFailures++));
        if(!closed&&ticket.current===n){
          if([401,403,404].includes((e as {status?:number}).status||0)||visible.current?.view==='latest'){
            setSession(null);setLive([]);setDraft(undefined);
          }
          markSubmitted(prev=>prev?.thread===id?null:prev);
          setSyncLost(true);
        }
      } finally {
        loading = false;
        if (delay && !closed && !document.hidden) timer = window.setTimeout(load, delay);
      }
    };
    poll.current=load;
    void load();
    document.addEventListener("visibilitychange", load);
    window.addEventListener('focus',load);
    window.addEventListener('pageshow',load);
    window.addEventListener('online',load);
    return () => {
      closed = true;
      poll.current=()=>{};
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", load);
      window.removeEventListener('focus',load);
      window.removeEventListener('pageshow',load);
      window.removeEventListener('online',load);
    };
  }, [id, sending, !!partner]);
  const suggested=!partner&&!embedded&&!id?params.get("question"):null;
  const [proposal,setProposal]=useState("");
  useEffect(()=>{
    if(!suggested)return;
    const value=suggested.slice(0,15500);
    if(text.trim()&&text!==value)setProposal(value);
    else setText(value);
    setUrlParams(previous=>{const next=new URLSearchParams(previous);next.delete("question");return next;},{replace:true});
  },[suggested]);
  const prefilled=useRef('');
  useEffect(()=>{if(session?.asset_context && !session.messages.length && prefilled.current!==id){setText(session.asset_context.question);prefilled.current=id;}},[session,id]);
  const active = session?.runs.find(r => ["running","pending"].includes(r.status));
  const directions=useRunDirections(id,active?.run_id,session?.thread_id===id?session.directions:null);
  const currentRun=active||session?.runs[0];
  useConversationActivity(projectId,id,session&&!syncLost?(!!active||session.status==='busy'):undefined);
  const currentEvents=useMemo(()=>currentRun?mergeEvents(session?.events||[],active?live:[]).filter(e=>e.run_id===currentRun.run_id):[],[session,live,active,currentRun]);
  const snapshots=useSnapshots(active?.run_id,currentEvents);
  const progress=currentGeneration([...currentEvents,...snapshots],active?.run_id,session?.events);
  const delivered=session?.messages.at(-1)?.role==='assistant'&&session.messages.at(-1)?.final_answer;
  const draftMessages=active&&draft?.run===active.run_id&&!snapshots.length&&!delivered?draft.messages:undefined;
  const awaitingApproval = !!session?.approvals?.length;

  useEffect(() => {
    setDraft(undefined);
    setConnected(false);
    setLive([]);
    if (!id || !active) return;
    const run=active.run_id;
    const stream=new EventSource(`/api/v1/conversations/${id}/runs/${run}/stream`);
    const seen=new Set<string>();
    let closed=false;
    const accept=(message:MessageEvent)=>{
      if(closed||current.current!==id||(message.lastEventId&&seen.has(message.lastEventId)))return false;
      if(message.lastEventId)seen.add(message.lastEventId);
      return true;
    };
    stream.onopen=()=>{if(!closed)setConnected(true);};
    // A legacy delta has no stable offset. After a gap wait for the saved
    // answer instead of concatenating a possibly repeated or truncated tail.
    let gap=false;
    let lastGap=0
    stream.onerror=()=>{if(!closed){gap=true;setConnected(false);setDraft(undefined);
      if(Date.now()-lastGap>5000){lastGap=Date.now();poll.current()}
    }};
    stream.addEventListener("assistant_delta",event=>{
      const message=event as MessageEvent;
      if(gap||session?.sponsorship?.model?.startsWith("gpt-")||!accept(message))return;
      let value;
      try{value=JSON.parse(message.data);}catch{return;}
      if(!value||typeof value.id!=='string'||!value.id||typeof value.text!=='string'||(value.run_id&&value.run_id!==run))return;
      setDraft(old=>{
        const rows=old?.run===run?old.messages:{};
        return {run,messages:{...rows,[value.id]:(Object.hasOwn(rows,value.id)?rows[value.id]:'')+value.text}};
      });
    });
    stream.addEventListener("custom",event=>{
      const message=event as MessageEvent;
      if(closed||current.current!==id)return;
      let value:Event;
      try{value=JSON.parse(message.data);}catch{return;}
      if(!value||!value.kind||!value.event||(!generation(value)&&!accept(message)))return;
      // This stream belongs to one run. A saved receipt may later supply the same event.
      if(value.run_id&&value.run_id!==run)return;
      setLive(rows=>mergeEvents(rows,[{...value,run_id:run}]));
      if(value.event==="failure"||generation(value)&&["completed","failed","withdrawn"].includes(value.status||""))poll.current();
    });
    return ()=>{closed=true;stream.close();};
  }, [id, active?.run_id,session?.sponsorship?.model]);
  const budget=useNewSessionBudget(keyStatus?.personal_budget?.conversation,'conversation');
  const funding=useSponsorship({excludeHistory,enabled:!embedded&&!id&&harness==='native',
    preferOrganization:budget.blocked||!!keyStatus?.personal_key_required&&!keyStatus.personal_key_configured,disabled:sending});
  const choice=useSponsoredModel(funding.sponsor,'conversation',{disabled:sending,editing:!!(text.trim()||files.length),reservation:funding.reservation});
  // Once a thread exists, the saved record owns its cap and model. Do not
  // carry an earlier unsent limit into a later blank conversation.
  useEffect(()=>{if(id){choice.reset();setEffort('default');}},[id]);
  const sponsored=id?(session?.thread_id===id?session.sponsorship:undefined):funding.sponsor;
  const personal=usePersonalModels(!embedded&&!id&&!sponsored&&harness==='native'&&!!keyStatus?.personal_key_configured,'conversation',model,{value:effort,change:setEffort,disabled:sending});
  const fixed=useThreadModel(id,id?sponsored:undefined,!!active,'conversation',billingRevision(currentEvents));
  const conflict=funding.sponsor?.preferred_execution_id?'如需关闭历史，请先取消关联原对话。':undefined;
  const workProject=useNewWorkProject({materials:partner?.project,enabled:!embedded&&!id&&harness==='native',exclude:excludeHistory,disabled:sending});
  const [extras,showExtras]=useState(false);
  useEffect(()=>showExtras(false),[id]);
  const round=useRound({project:id?projectId:workProject.id||'',slot:'chat:'+bufferId,disabled:sending||!!active,
    initial:id&&session?.thread_id===id&&!session.runs?.length?session.desk_refs:undefined,
    locked:embedded||(id?session?.harness:harness)==='hermes'?'当前入口不支持项目复用。':(id?session?.exclude_research_history:excludeHistory)?'本会话不查历史，不能带入工作台版本。':''});
  const creationOptions={...round.wire,...(workProject.id&&bookProject===workProject.id&&!excludeHistory&&harness==='native'?{workbook_access:true}:{}),...(personal.wireEffort?{reasoning_effort:personal.wireEffort}:{}),...(workProject.id?{personal_project_id:workProject.id}:{}),...(choice.value?{sponsorship:choice.value}:{}),
    ...(excludeHistory?{exclude_research_history:true}:{})};
  const createEmpty = async () => {
    if(round.block || id || sending || embedded || choice.draftBlocked||personal.invalid|| workProject.blocked || harness!=="native" || funding.loading || (excludeHistory&&conflict))return;
    setSending(true);setError("");
    try {
      const created=await request<{thread_id:string}>("/drafts",{title:"新对话",harness,...creationOptions});
      if(workProject.id)await workProject.reload();
      if(!current.current){
        transfer.current={from:bufferId,to:created.thread_id,text,files};
        carry(created.thread_id,files);round.clear();
        setParams({thread:created.thread_id});
      }
    } catch(e){setError((e as Error).message);} finally {setSending(false);}
  };
  const failing=currentEvents.some(e=>e.event==='failure');
  const incomplete=failing||!active&&(session?.status==='error'||currentRun?.status==='error'||currentRun?.status==='failed');
  const events=currentEvents.filter(e=>e.kind==="tool"||e.kind==="model");
  const calls=activities(events);
  const pending=calls.filter(row=>row.pending&&row.first.call_id&&!snapshots.some(e=>e.call_id===row.first.call_id&&['completed','failed','withdrawn'].includes(e.status||'')));
  const lastSnapshot=snapshots.at(-1);
  const recent=calls.find(row=>row.last===events.at(-1));
  const label=(e:Event)=>sourceLabel(e.tool)||e.model||(e.tool?uiText("查阅资料"):uiText("助理"));
  const headline=failing?uiText("本轮失败，正在核对记录"):progress.length?stageLabel(progress[0]):pending.length?
    (pending[0].first.kind==='model'?uiText("等待模型响应"):uiText("等待返回 · 工具"))+' · '+label(pending[0].first):
    lastSnapshot&&recent&&recent.first.call_id===lastSnapshot.call_id&&recent.pending?stageLabel(lastSnapshot):
    recent?(uiText("最近动态 ·") + " ")+label(recent.first)+' · '+activityState(recent,true):uiText("请求已提交，等待首条进度");
  const canInspect=!!id&&session?.thread_id===id&&session.harness!=='hermes'&&!!(session.runs.length||session.messages.length);
  const index=session as (Conversation&ConversationIndex)|null;
  const indexed=index?.view==='latest';
  const [inspected,inspect]=useState('');
  useEffect(()=>{inspect('');},[id]);
  useEffect(()=>{if(showTrail||active)inspect(id);},[id,showTrail,!!active]);
  const shelfKey=pref(projectId)+'.open';
  const [drawer,setDrawer]=useState(()=>sessionStorage.getItem(shelfKey)==='1'?shelfKey:'');
  const [visited,visit]=useState('');
  const [paperReview,setPaperReview]=useState<ReviewTarget|null>(null)
  const [paperRefresh,refreshPaper]=useState({message:'',tick:0})
  const paperOpener=useRef<HTMLElement|null>(null)
  const activePaper=project&&!syncLost&&session?.thread_id===id&&paperReview?.thread===id&&paperReview.project===projectId?paperReview:null
  useEffect(()=>{setPaperReview(null)},[id,projectId,syncLost])
  function closePaper(){
    setPaperReview(null)
    requestAnimationFrame(()=>paperOpener.current?.focus({preventScroll:true}))
  }
  const shelfOpen=drawer===shelfKey||(!drawer&&sessionStorage.getItem(shelfKey)==='1');
  function toggleShelf(){if(activePaper){setPaperReview(null);setDrawer(shelfKey);visit(shelfKey);return}sessionStorage.setItem(shelfKey,shelfOpen?'0':'1');setDrawer(shelfOpen?'closed':shelfKey);visit(shelfKey);if(!shelfOpen)inspect(id)}
  const projectBar=!partner&&!embedded&&!!session&&session.thread_id===id&&session.harness!=='hermes';
  const taskTitle=useMemo(()=>reviewPrompt(session?.messages.find(m=>m.role==='user')?.content||'')?.question,[session?.messages])
  const hasMarkers=useMemo(()=>session?.messages.some(m=>m.final_answer&&/\[(?:[A-Z]{2,16}::|(?:S|R|C)\d+\])/.test(m.content)),[session?.messages]);
  const needsEvidence=shelfOpen||!indexed||!!active||showTrail||inspected===id||!!hasMarkers;
  const receipt=indexed&&canInspect&&!needsEvidence&&<button type="button" className="chat-receipt" aria-label={uiText("载入资料、引用与工具回执")} onClick={()=>inspect(id)}><Files size={15}/>{uiText("资料、引用与工具回执")}</button>
  const trail=useEvidence({kind:'conversations',thread:id,enabled:canInspect&&needsEvidence,live:!!active,
    checkpoint:indexed&&!active?session?.checkpoint_id:undefined,
    revision:[session?.checkpoint_id,currentRun?.run_id,calls.filter(c=>c.last.kind==='tool'&&!c.pending).length].join('/')});
  const incompatible=!!partner&&(id?!!session&&projectId!==partner.project:harness!=='native'||workProject.id!==partner.project)
  const blocked=confirming||incompatible||(id?syncLost||session?.thread_id!==id||fixed.blocked:harness==="native"&&(workProject.blocked||!!(excludeHistory&&conflict)||funding.loading||(sponsored?funding.blocked||choice.sendBlocked:budget.blocked||personal.blocked)));
  const send = async () => { if (round.block || blocked || !text.trim() || sending || active || awaitingApproval) return; setSending(true); setError("");
    try {
      const question=text+(partner?.context||'')
      if(partner&&question.length>15500)throw Error(uiText("问题与附加内容超过 15,500 字，请缩小选区或精简提问。"))
      let target = id;
      if(files.length && !target) { target = (await request<{thread_id:string}>("/drafts", {title:text.slice(0,80),harness,...creationOptions})).thread_id; carry(target,files);setParams({thread:target});if(workProject.id)await workProject.reload(); }
      for(const file of files) {
        await uploadConversation(target,file);
        if(!id)carry(target,files.slice(files.indexOf(file)+1));
        setFiles(pending=>pending.filter(f=>f!==file));
      }
      const result = await request<{thread_id:string;run_id:string}>(target ? `/${target}/messages` : "", {...round.wire,message:question + (files.length ? `\n\n本轮附带资料：${files.map(f=>f.name).join("、")}。请通过对话资料工具读取。` : ""), model:sponsored?((id?fixed.model:choice.value?.model)==="deepseek-v4-pro"?"deepseek-v4-pro":"deepseek-v4-flash"):model, permission_mode:permission,harness:id?(session?.harness||"native"):harness,...(!target?creationOptions:{})});
      markSubmitted({thread:result.thread_id||target,question:text.length>400?text.slice(0,399)+'…':text});
      partner?.onSubmitted(result.thread_id||target,result.run_id);
      round.clear();followBottom.current=true;
      setText(current=>current===text?'':current);
      if(!id&&target)setBuffers(old=>old.get('chat-text:'+target)===text?new Map(old).set('chat-text:'+target,''):old);
      setLive([]);
      if(!id){
        setParams({thread:result.thread_id});
        if(!target&&workProject.id)await workProject.reload();
      }
      // Exiting the submitting state starts the single post-write read.
    }
    catch(e) {
      const status=(e as {status?:number}).status
      if(e instanceof TypeError||e instanceof SyntaxError||status&&status>=500){
        setError(uiText("提交回执未确认。已保留输入，请先核对会话进度。同一页面重试时请保持原问题与设置不变。"))
      }else setError((e as Error).message)
    } finally { setSending(false); }
  };
  const history=useMemo(()=>conversationTurns(session?.messages||[],session?.runs||[],
    [...(session?.events||[]).filter(e=>!currentRun||e.run_id!==currentRun.run_id),...currentEvents],trail.data),
    [session,currentRun,currentEvents,trail.data]);
  const {turns,intro,unbound}=history;
  const newest=turns.at(-1);
  const last=newest?.answers.at(-1);
  const statusHandler=partner?.onStatus
  useEffect(()=>{
    if(!statusHandler)return
    const finished=!!session&&session.thread_id===id&&!active&&!sending&&!confirming&&!incomplete&&!syncLost&&!awaitingApproval&&last?.role==='assistant'
    statusHandler({thread:id,run:currentRun?.run_id||'',checkpoint:session?.checkpoint_id||'',title:session?.title||'',
      answer:finished?last?.content||'':'',answerId:finished?last?.id||session?.checkpoint_id||'':'',busy:!!active||sending||confirming,waiting:!!awaitingApproval,
      incomplete:!!(incomplete||syncLost),project:projectId})
  },[id,currentRun?.run_id,session?.checkpoint_id,session?.title,projectId,last?.id,last?.content,!!active,sending,confirming,!!incomplete,!!awaitingApproval,syncLost,statusHandler])
  // Load a bounded number of additional pages for older conversations.
  // A long or incomplete archive stays unassigned until the reader loads the rest.
  useEffect(()=>{
    if(!indexed&&!active&&!trail.loading&&trail.more&&trail.data!.next_offset!<200&&
       unbound.some(b=>b.run&&!b.run.request_message_id))trail.more();
  },[active,trail.loading,trail.data,unbound]);
  const [archive,setArchive]=useState('');
  const separate=unbound.find(b=>b.run&&b.run===currentRun&&(!newest||!!active||incomplete||awaitingApproval));
  const older=unbound.filter(b=>b!==separate);
  const renderMessage=(message:Conversation['messages'][number],i:number,at?:string)=>{
    const supporting=<> {message.final_answer&&<AnswerOutline message={message} p={projectId||undefined} thread={id}/>}{!embedded&&session!.thread_id===id&&session!.harness!=='hermes'&&session!.checkpoint_id&&message.role==='assistant'&&
          <CaptureButton label={uiText("整理这段回答")} hint={message.content} origin={{messageId:message.id,thread_id:id,kind:'conversation',part:'dialogue',title:session!.title,checkpoint_id:session!.checkpoint_id}}/>}{project&&message.final_answer&&message.id&&indexed&&!needsEvidence&&<button type="button" className="flow-more" onClick={()=>inspect(id)}>{uiText("核对本轮引用")}</button>}{message.final_answer&&message.id&&<AnswerSources trail={trail} id={message.id} checked={indexed&&inspected===id&&!!project}/>}{message.final_answer && session!.checkpoint_id && <nav className="fs-answer-exports" aria-label={uiText("导出这条回答")}>{indexed&&!needsEvidence&&<button type="button" onClick={()=>setShowTrail(true)}>{uiText("查阅会话资料与引用")}</button>}{(["md","pdf","docx"] as const).map(format=><a key={format} href={`/api/v1/conversations/${id}/messages/${encodeURIComponent(message.id)}/export/${format}?checkpoint_id=${session!.checkpoint_id}`} download>{format==="docx"?"Word":format.toUpperCase()}</a>)}</nav>}</>;
    return <article data-quote-id={message.id} data-scroll={'message:'+(message.id||i)} className={`fs-assistant-message ${message.role}`} key={message.id || i}><small>{message.role==="user" ? uiText("你") : "FinSight"}</small>{message.role==='assistant'&&!message.final_answer&&<p className="stage-note">{uiText("阶段内容 · 尚未作为最终回答交付")}</p>}{message.role==='assistant'?<AnswerEvidence workbooks={message.workbooks} key={id+message.id} id={message.id} text={message.content} trail={trail} finished={!!message.final_answer}/>:<ResearchRequest text={message.content}/>}{message.judgments?.length&&projectId&&!syncLost?<JudgmentTrail rows={message.judgments} final={!!message.final_answer}
            follow={message.id===last?.id&&!active&&!sending&&!text&&!embedded?()=>{
              setText('/resume 请核对这次读过的不同版本。哪些分歧会改变你的判断？说明保留或修改的依据，以及还缺什么证据。');
              document.getElementById('assistant-message')?.focus();
            }:undefined}/>:null}{message.final_answer&&projectId&&message.id&&!syncLost&&<AnswerChanges project={projectId} thread={id} message={message.id} text={message.content} latest={newest?.answers.some(a=>a.id===message.id)??false}
            refresh={paperRefresh.message===message.id?paperRefresh.tick:0} open={v=>{paperOpener.current=document.activeElement as HTMLElement;setPaperReview(v)}}/>}{message.final_answer?<AnswerTail body={message.content} at={at}><details className="ans-support"><summary>{uiText("资料、引用与导出")}</summary>{supporting}</details></AnswerTail>:supporting}</article>;
  };
  const renderLoadedBlock=(b:ActivityBlock)=>{
    const now=!!b.run&&b.run===currentRun;
    return <div key={b.key} data-scroll={'block:'+b.key}>
      <RoundStream conversation inspect={indexed&&canInspect&&!needsEvidence?()=>inspect(id):undefined} project={projectId} trail={trail} run={b.run} detailedFailure={blockFailed(b)}
        events={b.events} actions={b.actions}
        live={now&&!!active} heading={unbound.some(x=>x.key===b.key)?b.run?.request_message||uiText("独立活动记录"):undefined}/>
      {!projectId&&(b.actions.some(a=>a.tool==='WriteWorkingNote'&&a.status==='completed')||b.events.some(e=>e.tool==='WriteWorkingNote'&&e.event==='tool_result'&&e.status==='completed'))&&<div className="ss-change">{uiText("本轮有底稿写入记录") + " "}<WorkingNotes sponsored={!!session?.sponsorship} endpoint={'/api/v1/conversations/'+id+'/working-notes'}/></div>}
      {projectId&&b.run?.run_id&&<Changes p={projectId} thread={id} run={b.run.run_id} actions={b.actions} recorded={b.events.some(e=>e.event==='archive'&&e.run_id===b.run?.run_id)}/>}
      {b.run&&!embedded&&!session?.exclude_research_history&&session?.harness!=='hermes'&&
        <details className="flow-more"><summary>{uiText("核对历史查阅记录")}</summary><HistoryActivity events={b.events} finished={!now||!active}/></details>}
      {now?<Fragment>
        {(active||incomplete||calls.length>0)&&<section data-current-trace className="chat-trace" aria-label={active?uiText("实时助理活动"):uiText("本轮操作记录")}>
        {active&&!failing&&<section className="gen-progress" aria-label={pending.length?uiText("尚未返回的操作"):uiText("本轮进度")}>
          <div><strong>{headline}</strong><small>{connected?uiText("实时连接"):uiText("定时同步进度")}</small></div>
          {progress.map(e=><div key={e.call_id}>{e.status==="writing"&&e.preview_text?uiText("已收到公开正文"):e.objective||stageLabel(e)}
            <SinceRequest at={pending.find(p=>p.first.call_id===e.call_id)?.first.recorded_at}/></div>)}
          {pending.filter(r=>!progress.some(e=>e.call_id===r.first.call_id)).map(({first},i)=>
            <div key={first.call_id+'-'+i}><span>{label(first)}<SinceRequest at={first.recorded_at}/></span></div>)}
          {!progress.length&&lastSnapshot?.status==="failed"&&<p>{lastSnapshot.objective}</p>}

        </section>}
        {!syncLost&&!delivered&&progress.map(e=><AnswerPreview key={e.call_id} text={e.preview_text}/>)}
        {!syncLost&&!failing&&Object.entries(draftMessages||{}).filter(([key])=>!session?.messages.some(m=>m.id===key)).map(([key,content])=><AnswerPreview key={key} text={content}/>)}
        {incomplete&&<RequestFailure events={currentEvents} sync={()=>poll.current()}
          unsettled={!!currentRun?.usage?.unknown_or_pending_requests||!!fixed.unsettled?.length}
          busy={!!text.trim()||sending||!!active||syncLost||awaitingApproval||!!files.length}
          prepare={newest?.blocks.some(x=>x.key===b.key)&&!partner&&session?.harness!=='hermes'?(original=>{
            if(text.trim()||active||sending||files.length)return
            setText(original?newest.question.content:(newest.question.content.startsWith('【仅用本对话和公开资料】')?'【仅用本对话和公开资料】':'')+'/resume 请接着上一轮的研究问题，核对已保存的回执和现有成果，只完成尚缺的步骤。不要重复创建副本或执行未确认的写入。资料不足时请说明缺口。')
            document.getElementById('assistant-message')?.focus()
          }):undefined}/>}
        {fixed.currency&&<Unsettled calls={fixed.unsettled} currency={fixed.currency} ids={new Set(currentEvents.map(e=>e.call_id||"").filter(Boolean))}/>}

        </section>}
      </Fragment>:<>
        {blockFailed(b)&&<RequestFailure events={b.events}/>}
        {fixed.currency&&<Unsettled calls={fixed.unsettled} currency={fixed.currency} ids={new Set(b.events.map(e=>e.call_id||'').filter(Boolean))}/>}
      </>}
    </div>;
  };
  const [openedRuns,openRun]=useState<Set<string>>(()=>new Set());
  useEffect(()=>openRun(new Set()),[id]);
  const renderBlock=(b:ActivityBlock)=>{
    const run=b.run?.run_id;
    if(!run||!index?.deferred_runs?.includes(run))return renderLoadedBlock(b);
    const open=openedRuns.has(run);
    return <section key={b.key} data-scroll={'deferred:'+run}>
      <button type="button" aria-expanded={open} onClick={()=>openRun(prev=>{
        const next=new Set(prev);if(open)next.delete(run);else next.add(run);return next;
      })}>{open?uiText("收起"):uiText("查看")}{uiText("运行记录 ·") + " "}{blockFailed(b)?uiText("未完成"):b.run?.status==='success'?uiText("已完成"):uiText("历史活动")} · {b.run?.request_message?.slice(0,80)||run.slice(0,8)}</button>
      {open&&<DeferredTurn key={index.snapshot+run} thread={id} snapshot={index.snapshot!} checkpoint={session?.checkpoint_id}
        run={run} expected={[]} refresh={()=>poll.current()}>{(_,events)=>renderLoadedBlock({...b,events})}</DeferredTurn>}
    </section>;
  };
  const [olderCount,showOlder]=useState(0)
  useEffect(()=>showOlder(0),[id])
  const targetTurn=turns.findIndex(t=>t.answers.some(m=>m.id&&m.id===params.get('answer')))
  const firstTurn=Math.max(0,turns.length-2-olderCount)
  const previousId=incomplete?turns.at(-2)?.answers.find(m=>m.final_answer)?.id:undefined
  return <div data-theme={localStorage.getItem('finsight.theme')||'system'} className={`rs-shell fs-workspace fs-assistant-shell ${project?'pl-chat':''} ${navOpen ? "nav-open" : ""}`}>{project&&<ProjectNavigation project={project} projects={projects.index.projects} view="research"/>}{!partner&&!project&&<aside className="fs-assistant-nav">{<><strong>{uiText("对话记录")}</strong><button className="fs-primary" disabled={sending} onClick={() => { choice.reset();setParams({}); setText(""); setFiles([]); setNavOpen(false); }}><Plus size={17}/>{uiText("新对话")}</button><nav aria-label={uiText("已保存对话")}>{threads.map(t => <button key={t.thread_id} aria-current={id===t.thread_id ? "page":undefined} disabled={sending} onClick={() => {setParams({thread:t.thread_id}); setNavOpen(false);}}><MessageSquare size={15}/><span>{t.title || uiText("未命名对话")}</span></button>)}{nextPage!==null&&<button disabled={loadingMore||sending} onClick={()=>void list(nextPage)}>{loadingMore?uiText("正在读取…"):uiText("更早的对话")}</button>}</nav></>}</aside>}
    <main className="fs-assistant-main">{!partner&&<header>{!project&&<button className="fs-assistant-menu" aria-expanded={navOpen} onClick={()=>setNavOpen(!navOpen)}>{project?uiText("项目历史"):uiText("对话列表")}</button>}<div><small>FINSIGHT · ASSISTANT</small><h1 title={session?.title}>{project&&<a href={"/workspace/projects?project="+encodeURIComponent(projectId)}>{project.name} / </a>}{taskTitle||session?.title || uiText("从一个问题开始")}</h1></div>{project&&id&&<ShelfButton open={shelfOpen} onClick={toggleShelf}/>}{canInspect&&<button className="trace-button" onClick={()=>setShowTrail(true)}>{uiText("查阅资料")}</button>}{project&&!project.archived?<a className="pl-new" href={deskUrl(projectId)}>{uiText("新建会话")}</a>:<a href={embedded?`/workspace/assistant?thread=${id}`:'/workspace'}>{embedded?uiText("完整对话"):uiText("返回研究")}</a>}</header>}
        {projectBar&&session&&<div className="wk wk-session wk-chat-project chat-context">
          <CurrentWorkProject key={id} thread={id} known={session.personal_project_id} exclude={session.exclude_research_history} locked={!!session.asset_context||!!active}/>
          {receipt}
          {!!session.messages.length&&<CaptureButton origin={{thread_id:id,kind:'conversation',part:'dialogue',title:session.title,checkpoint_id:session.checkpoint_id}}/>}
        </div>}
      {showTrail&&canInspect&&<EvidenceBrowser key={trail.key} trail={trail} close={()=>setShowTrail(false)}/>}
      {syncLost&&<div className="gen-failure" role="status">{uiText("暂时无法同步对话，正在重新读取。请勿重复发送。")}<button onClick={()=>poll.current()}>{uiText("立即同步")}</button></div>}
      {active&&<button type="button" className="chat-now" onClick={()=>reading.current?.querySelector('[data-current-trace]')?.scrollIntoView({block:'start'})}>
        <span aria-hidden="true"/> {headline}
        <small>{uiText("查看动态 ↓")}</small>
      </button>}
      <Transcript key={id} requested={params.get('answer')||undefined} view={reading} follow={followBottom} latest={newest?.key||''}
        answer={!active&&last?.role==='assistant'?last.id||newest!.key:''} onAbove={setAbove}>
        {readingTurn=><>{!partner&&!id && (harness==="native" ? <p>{uiText("写下公司、期间和想核对的问题。助手可以查阅原始资料和财务指标。")}<br/><a href="/workspace/session?view=all&from=组织研究">{uiText("打开我的组织对话，继续提问或新建研究 →")}</a></p> : <p>{uiText("当前是试用执行方式。查询个人历史研究请切换到当前 Agent。")}</p>)}
        {funding.panel}
        {choice.panel}
        {!partner&&workProject.control}
        {!id&&!embedded&&!excludeHistory&&workProject.id&&harness==='native'&&<label className="wb-grant"><input type="checkbox" checked={bookProject===workProject.id} disabled={sending} onChange={e=>permitBooks(e.target.checked?workProject.id||'':'')}/>{uiText("允许本会话检索项目工作簿、读取公式与假设并新建回测副本。相关内容会发给所选模型，原件保持不变。")}</label>}
        {!id&&!embedded&&harness==='native'&&<HistoryScope checked={excludeHistory} change={setExcludeHistory} disabled={sending||funding.loading} conflict={conflict}/>}
        <AssetContextBanner context={session?.asset_context}/>{session?.asset_input?.finsight_asset_memory && session.asset_input.finsight_asset_revision != null && <p className="aw-muted">{uiText("最近一轮固定资料 r")}{session.asset_input.finsight_asset_revision}{" " + uiText("· 个人记忆 v")}{session.asset_input.finsight_asset_memory.version}{uiText("。后续发送采用最新已保存记忆。")}</p>}{session?.handoff && <aside className="fs-assistant-handoff"><strong>{uiText("从已保存的对话接续")}</strong><p>{session.handoff.note}</p><a href={`/workspace/assistant?thread=${session.handoff.source_thread}`}>{uiText("查看原对话与依据 →")}</a><small>{uiText("按需回读交接时的固定版本；旧回答不自动作为已核实事实。")}</small></aside>}
        {canInspect&&(!!trail.error||!!trail.data?.items.length||!!trail.data?.citations.length||!!trail.data?.actions.length)&&<details className="flow-more"><summary>{uiText("全部资料与引用")}</summary><EvidencePanel key={trail.key} trail={trail} compact={!!active}/></details>}
        {!projectBar&&receipt}
        {indexed&&trail.loading&&!trail.data&&<small role="status">{uiText("正在核对资料与引用…")}</small>}
        {trail.more&&<button type="button" disabled={trail.loading} onClick={()=>trail.more?.()}>{uiText("继续载入较早的资料记录")}</button>}
        {!!older.length&&<details className="flow-more chat-archive" open={archive===id} onToggle={e=>setArchive(e.currentTarget.open?id:'')}>
          <summary>{uiText("未关联到具体提问的活动 ·") + " "}{older.length}{" " + uiText("组")}</summary>
          <p>{uiText("这些记录缺少可核对的提问编号，或仍有资料未载入。相同的提问也可能来自不同轮次。")}</p>
          {archive===id&&older.map(renderBlock)}
        </details>}
        {intro.map((m,i)=>renderMessage(m,i))}
        {separate&&<section className="chat-unlinked-note">{uiText("最近一次运行 · 尚未关联到具体提问")}{renderBlock(separate)}</section>}
        {!currentRun&&incomplete&&<RequestFailure events={currentEvents}/>}
        {session?.approvals?.map(item=><section className="fs-assistant-approval" key={item.id} aria-label={uiText("待批准的工具操作")}><h2>{uiText("执行前，先由你确认")}</h2><p>{uiText("本次批准仅适用于下面这些已保存的操作；不会开放宿主文件或服务器权限。保存资料意味着允许未来同用户对话复用原始来源，不代表已核验金融结论。")}</p>{item.value.action_requests.map((action,i)=><div key={i}><strong>{action.name==="run_isolated_python"?uiText("在隔离环境运行 Python"):action.name==="save_sources_to_knowledge"?uiText("保存到个人资料库"):action.name}</strong><p>{action.description}</p>{action.name==="save_sources_to_knowledge" && Array.isArray(action.args.source_ids) && action.args.source_ids.map((raw:unknown)=>{const sourceId=String(raw),source=session.approval_sources?.[sourceId];return <article key={sourceId}><strong>{source?.title || uiText("未找到已读来源，不能入库")}</strong><p>{source?.preview} {source?.unit}</p>{source?.period_end && <p>{source.period_start || uiText("截至")} — {source.period_end}</p>}{!!source?.accession_numbers?.length && <p>{uiText("申报编号：")}{source.accession_numbers.join("、")}</p>}<small>{source?.source_url || sourceId}</small></article>;})}{action.name==="save_sources_to_knowledge" ? <p>{uiText("保存用途：")}{String(action.args.purpose || "")}</p> : <pre>{typeof action.args.code==="string"?action.args.code:JSON.stringify(action.args,null,2)}</pre>}</div>)}<div>{(["reject","approve"] as const).map(decision=><button key={decision} className={decision==="approve"?"fs-primary":""} disabled={sending || !!active || (decision==="approve" && item.value.action_requests.some(a=>a.name==="save_sources_to_knowledge" && (!Array.isArray(a.args.source_ids) || a.args.source_ids.some((key:unknown)=>!session.approval_sources?.[String(key)]))))} onClick={async()=>{setSending(true);setError("");try{await request(`/${id}/approvals`,{checkpoint_id:session.checkpoint_id,interrupt_id:item.id,decisions:item.value.action_requests.map(()=>decision)});await refresh();}catch(e){setError((e as Error).message);}finally{setSending(false);}}}>{decision==="approve"?uiText("批准这些操作"):uiText("拒绝这些操作")}</button>)}</div></section>)}
        {firstTurn>0&&<button type="button" className="chat-older" onClick={()=>{
          followBottom.current=false;showOlder(n=>n+3)
        }}>{uiText("查看更早的对话 · 还有") + " "}{firstTurn}{" " + uiText("轮")}</button>}
        {turns.map((t,i)=>{
          if(i<firstTurn&&i!==targetTurn&&readingTurn!==t.key)return null
          const latest=t===newest;
          const renderTurn=(rows:Message[],events:Event[]=[])=>{
            const timeline=[...t.blocks.flatMap(b=>b.events),...events];
            const announcements=new Set(timeline.filter(e=>e.event==='progress'&&e.actor==='conversation').map(e=>e.objective).filter(Boolean));
            const recordedAt=timeline.filter(e=>e.recorded_at).at(-1)?.recorded_at;
            return <>{renderMessage(rows[0],i)}
            {latest&&previousId&&<button className="chat-older" type="button" onClick={()=>{
              const answer=reading.current?.querySelector<HTMLElement>('[data-quote-id="'+CSS.escape(previousId)+'"]')
              if(answer){followBottom.current=false;answer.scrollIntoView({block:'start'})}
            }}>{uiText("查看上一次已交付的回答 ↑")}</button>}
            {t.blocks.map(b=><Fragment key={b.key}>{renderBlock(events.length&&b.run?{...b,events:mergeEvents(b.events,events.filter(e=>e.run_id===b.run?.run_id))}:b)}
              {b.run&&<DirectionNotes rows={directions.items.filter(d=>d.run_id===b.run?.run_id)} active={b.run.run_id===active?.run_id}
                follow={note=>{setText(old=>old?old+'\n'+note:note);document.getElementById('assistant-message')?.focus()}}/>}
            </Fragment>)}
            {rows.slice(1).map((m,j)=>{
              const text=m.content.trim().replace(/\s+/g,' ');
              if(!m.final_answer&&announcements.has(text))return null;
              const answer=renderMessage(m,j,recordedAt);
              const superseded=!m.final_answer&&rows.slice(j+2).some(after=>after.final_answer);
              if(superseded&&text.startsWith('**阶段判断（尚待核对）**')){
                return <details className="cn-stage" key={m.id||j}><summary>{uiText("查看复核前的判断")}</summary>{answer}</details>;
              }
              const summary=!m.final_answer&&checkpointPreview(m.content);
              if(summary&&superseded&&announcements.size>=2){
                return <details className="cn-stage" key={m.id||j}><summary>{uiText("查看阶段底稿与依据")}</summary>{answer}</details>;
              }
              if(summary)return <section className="cn-checkpoint" key={m.id||j} aria-label={uiText("阶段进展")}>
                <p>{summary[0]}</p>
                <p><b>{uiText("仍待核对")}</b> {summary[1]}</p>
                <details className="cn-stage" open={!rows.some(row=>row.final_answer)&&!active||undefined}>
                  <summary>{uiText("查看阶段底稿与依据")}</summary>{answer}
                </details>
              </section>;
              if(!m.final_answer&&announcements.size&&text.length<=180&&/^(我先|我会|我将|接下来)/.test(text)){
                return <details className="cn-stage" key={m.id||j}><summary>{uiText("查看阶段说明")}</summary>{answer}</details>;
              }
              return answer;
            })}</>;
          };
          const rows=[t.question,...t.answers],n=t.question.turn_index;
          const deferred=indexed&&(index?.deferred_turns?.includes(n??-1)||rows.some(m=>m.deferred));
          const body=deferred&&n!=null?<DeferredTurn key={index!.snapshot+':'+n} thread={id} index={n}
            snapshot={index!.snapshot!} checkpoint={session?.checkpoint_id} expected={rows} refresh={()=>poll.current()}>{renderTurn}</DeferredTurn>:renderTurn(rows);
          return <section className="chat-turn" key={t.key} data-turn={t.key} data-latest={latest?'':undefined}
            aria-label={(uiText("第") + " ")+(i+1)+(" " + uiText("轮"))+(latest?(" " + uiText("· 最新")):'')}>
            {body}
          </section>;
        })}
        {!syncLost&&id&&(confirming||!session)&&<div className="chat-readback" role="status">
          {confirming&&<p>{submitted.question}</p>}
          <span>{confirming?uiText("问题已提交，正在同步研究进度。"):uiText("正在读取这次会话…")}</span>
          {confirming&&partner&&<small>{uiText("可以收起助手继续工作。")}</small>}
        </div>}
        </>}
      </Transcript>
      {above&&<button className="flow-jump" onClick={()=>{const v=reading.current;if(v)v.scrollTop=v.scrollHeight;followBottom.current=true;setAbove(false);}}>{uiText("回到最新 ↓")}</button>}
      <footer className="fs-assistant-compose" data-generating={!!active}>{awaitingApproval && <button className="fs-approval-jump" onClick={()=>reading.current?.querySelector(".fs-assistant-approval")?.scrollIntoView({block:"start",behavior:"smooth"})}>{uiText("有待批准操作 · 查看内容")}</button>}
        {embedded&&session&&<div className="aw-discussion-actions"><button disabled={sending||!!active||awaitingApproval||!session.checkpoint_id} onClick={async()=>{const question=text.trim()||[...session.messages].reverse().find(m=>m.role==='user')?.content||'';if(question.length<10){setError(uiText("请在输入框写下至少10字的研究问题，再交给研究团队。"));return;}setSending(true);try{await embedded.onResearch(session.checkpoint_id!,question);}catch(e){setError((e as Error).message);}finally{setSending(false);}}}>{uiText("交给研究团队")}</button><button onClick={()=>embedded.onRemember(text.trim())}>{uiText("维护我的记忆")}</button><small>{uiText("研究输入框或最近的提问，保留当前讨论与依据。")}</small></div>}
        {id&&!embedded&&<details className="chat-extras" open={extras} onToggle={e=>showExtras(e.currentTarget.open)}><summary>{uiText("工作底稿、记忆与对话设置")}</summary><div>
        <UserContextMenu key={`settings:${id}`} endpoint={`/api/v1/conversations/${id}/user-context`}>{session?.harness!=='hermes' && session?.runs[0] && <ContextUsage usage={session.runs[0].context_usage} nodeName={() => "当前助理"}/>}</UserContextMenu>
        {!embedded && id && <ConversationMemory key={id} thread={id} memory={(session as (Conversation & {context_memory?:ContextMemory})|null)?.context_memory}/>}{!embedded && id && <div className="fs-assistant-memory-actions"><button disabled={sending || !!active || !!session?.exclude_research_history} title={session?.exclude_research_history?uiText("本对话关闭了历史查阅，请新建空白对话。"):undefined} onClick={async()=>{try {const value=await request<HandoffPreview>(`/${id}/handoff-preview`);if(current.current!==id)return;setHandoff(value);setHandoffNote(value.latest_user_request);handoffDialog.current?.showModal();}catch(e){setError((e as Error).message);}}}><GitBranch size={15}/>{uiText("保留进度并开新对话")}</button><button onClick={async()=>{try{await navigator.clipboard.writeText(`${location.origin}/workspace/assistant?thread=${id}`);setCopied(true);window.setTimeout(()=>setCopied(false),2000);}catch{setError(uiText("无法访问剪贴板，请复制浏览器地址栏中的对话链接。"));}}}><Link size={15}/>{copied?uiText("链接已复制"):uiText("复制对话链接")}</button></div>}
        <WorkingNotes sponsored={session?.thread_id===id?!!session.sponsorship:undefined} key={`notes:${id}`} endpoint={`/api/v1/conversations/${id}/working-notes`}/>
        </div></details>}
        {incompatible&&<p role="alert">{uiText("当前会话归属或执行方式不匹配，请重新打开项目对话。")}</p>}
        {error && <p role="alert">{error}</p>}
        {!!session?.attachments?.length && <details><summary>{uiText("本对话资料 ·") + " "}{session.attachments.length}{" " + uiText("份")}</summary>{session.attachments.map(f=><p key={f.document_id}>{f.name}</p>)}</details>}
        {!!files.length && <div>{files.map((file,i)=><button key={i} disabled={sending} onClick={()=>setFiles(rows=>rows.filter(f=>f!==file))}>{file.name} <X size={12}/></button>)}</div>}
        <input ref={uploadInput} type="file" multiple hidden aria-label={uiText("添加对话资料")} disabled={sending || !!active} accept=".pdf,.docx,.md,.txt,.html,.htm,.png,.jpg,.jpeg,.webp" onChange={e=>{const added=Array.from(e.currentTarget.files||[]);e.currentTarget.value="";setFiles(rows=>[...rows,...added]);}}/>
        {embedded&&<button onClick={()=>uploadInput.current?.click()}>{uiText("添加资料")}</button>}
        {!partner&&!id&&!embedded&&harness==="native"&&<button disabled={!!round.block||sending||choice.draftBlocked||personal.invalid||workProject.blocked||funding.loading||!!(excludeHistory&&conflict)} onClick={createEmpty} title={uiText("只创建会话，不发送输入框中的内容，不调用模型")}>{uiText("创建空对话")}</button>}
        {!id&&proposal&&<p>{uiText("已保留原问题。")}<button onClick={()=>{setText(proposal);setProposal("");}}>{uiText("换成知识库问题")}</button><button onClick={()=>setProposal("")}>{uiText("保留原问题")}</button></p>}
        <label className="fs-sr-only" htmlFor="assistant-message">{uiText("发送消息")}</label><textarea id="assistant-message" value={text} onChange={e=>setText(e.target.value)} rows={3} maxLength={15500} placeholder={active&&directions.enabled?uiText("想调整方向？写下补充，下一步读取，不会中断正在执行的操作。"):active?uiText("可以先写下一条，等本轮结束后发送"):uiText("输入问题，也可以继续修改刚才的回答…")}/>
        {!embedded&&!excludeHistory&&(!id||session?.thread_id===id&&!session.exclude_research_history)&&
          (session?.harness||harness)==='native'&&<ResearchDiscovery key={bufferId} question={text} project={id?projectId:partner?.project||workProject.id||''}/>}
        {id&&session?.thread_id===id&&session.exclude_research_history&&<FixedHistoryScope/>}
        <details className="rt-settings" data-existing={!!id} open={(!id&&!partner)||fixed.needsAttention||!!fixed.unsettled?.length||!!sponsored?.preferred_execution_id}><summary><Settings2 size={15}/>{uiText("会话设置与费用")}{fixed.needsAttention&&<span className="chat-alert">{uiText("需核对")}</span>}<ChevronDown size={15}/></summary>{id&&sponsored&&<SponsoredRecord value={sponsored} model={fixed.info}/>}
        {id&&session?.thread_id===id&&!sponsored&&session.harness!=='hermes'&&session.reasoning_effort&&<small>{uiText("本会话思维强度 ·") + " "}{fixedEffort(session.reasoning_effort)}{uiText("（创建时固定）")}</small>}
        {personal.notice}
        {!id&&!sponsored&&harness==="native"&&budget.notice}
        {!sponsored&&keyStatus&&(keyStatus.personal_keys_enabled||keyStatus.personal_key_required)&&<details>
          <summary>{uiText("个人模型密钥")}</summary><PersonalResearchKey configuration={keyStatus} onChange={configured=>
            setKeyStatus(previous=>({...previous,personal_key_configured:configured}))}/></details>}
        {!partner&&!sponsored&&<label className="fs-harness-selector">{uiText("执行方式") + " "}<select aria-label={uiText("执行方式")} value={id?(session?.harness||'native'):harness} disabled={!!id||sending||excludeHistory} onChange={e=>{setHarness(e.target.value);if(e.target.value==='hermes')setFiles([]);}}><option value="native">{uiText("当前 Agent")}</option>{((session?.harness||harness)==='hermes' || (keyStatus && !keyStatus.personal_key_required && !keyStatus.personal_key_configured)) && <option value="hermes">{uiText("Hermes · 工作底稿试用")}</option>}</select></label>}{(session?.harness||harness)==='hermes'&&<small>{uiText("本试用支持普通问答和工作底稿读写检索；执行方式在本窗口固定，其他工具尚未接入。")}</small>}
        {!(id&&sponsored)&&<small>{sponsored?uiText("仅本人可见 · 由所选组织项目承担费用"):session?.permissions_notice}</small>}</details><div className="fs-assistant-controls">{!embedded&&<RoundTools round={round} upload={(session?.harness||harness)==='hermes'?undefined:()=>uploadInput.current?.click()} notes={id?()=>{showExtras(true);requestAnimationFrame(()=>reading.current?.parentElement?.querySelector('.chat-extras')?.scrollIntoView({block:'nearest'}));}:undefined} settings={()=>{const e=reading.current?.parentElement?.querySelector<HTMLDetailsElement>('.rt-settings');if(e){e.open=true;e.scrollIntoView({block:'nearest'});}}}/>} {sponsored?(id?<button type="button" className="sp-model" title={uiText("查看固定模型、思维强度和费用")} onClick={e=>{const el=e.currentTarget.closest('footer')?.querySelector<HTMLDetailsElement>('.rt-settings');if(el){el.open=!el.open;if(el.open)el.scrollIntoView({block:'nearest'});}}}>{fixed.label} · {fixed.checking?uiText("核对额度中"):uiText("组织资助")}</button>:choice.shortcut):<label>{uiText("模型") + " "}<select value={model} onChange={e=>{setModel(e.target.value);setEffort('default');}} disabled={sending || !!active || awaitingApproval}>{personal.options}</select></label>}{personal.picker}<label className="fs-permission-selector">{uiText("权限") + " "}<select value={permission} onChange={e=>setPermission(e.target.value)} disabled={sending || !!active || awaitingApproval}><option value="request_standard">{uiText("请求标准")}</option><option value="approve_for_me">{uiText("代我批准")}</option><option value="full_access">{uiText("完全访问权限")}</option></select></label>{active ? <button onClick={async()=>{try {await request(`/${id}/stop`,{}); await refresh();} catch(e){setError((e as Error).message);}}}><Square size={16}/>{uiText("停止")}</button> : <button className="fs-primary" disabled={!!round.block || blocked || !text.trim() || sending || awaitingApproval} onClick={send}><ArrowUp size={17}/>{sending ? uiText("发送中") : uiText("发送")}</button>}
        {active&&directions.enabled&&<SendDirection key={active.run_id} thread={id} run={active.run_id} text={text}
          blocked={!!files.length||sending||awaitingApproval||syncLost} error={msg=>{if(current.current===id)setError(msg)}}
          accepted={note=>{if(current.current===id){directions.remember([note]);setText(old=>old===text?'':old)}}}/>}
        </div>

      </footer>
    </main>
    {project&&id&&session?.checkpoint_id&&!syncLost&&<MarkMenu key={'marks'+projectId+id} p={projectId} thread={id} checkpoint={session.checkpoint_id} append={quote=>{if(sending){setError(uiText("正在提交，请稍后添加引用。"));return}if(text.length+quote.length+2>15500){setError(uiText("引用后超出输入长度，请缩短选文。"));return}setText(old=>old+(old?'\n\n':'')+quote);requestAnimationFrame(()=>document.getElementById('assistant-message')?.focus())}}/>}
    {activePaper&&<div className="ss-slot ans-slot"><AnswerPaperReview key={activePaper.thread+activePaper.message+activePaper.paper.pid}
      target={activePaper} close={closePaper} updated={()=>refreshPaper(v=>({message:activePaper.message,tick:v.tick+1}))}/></div>}
    {project&&id&&session&&!syncLost&&(shelfOpen||visited===shelfKey)&&<div className="ss-slot" hidden={!shelfOpen||!!activePaper}><SessionShelf answer={session.messages.slice().reverse().find(m=>m.final_answer)?.id} key={projectId+id} p={projectId} thread={id} trail={trail} refs={session.desk_refs} memory={(session as Conversation&{context_memory?:ContextMemory}).context_memory} sponsored={!!session.sponsorship} close={toggleShelf}/></div>}
    <dialog className="fs-handoff-dialog" ref={handoffDialog} aria-labelledby="handoff-title"><header><h2 id="handoff-title">{uiText("在新窗口继续，保留原始依据")}</h2><button aria-label={uiText("关闭交接")} onClick={()=>handoffDialog.current?.close()}><X size={18}/></button></header>{handoff && <><p>{handoff.title}</p><p>{uiText("固定版本包含") + " "}{handoff.message_count}{" " + uiText("条公开消息、")}{handoff.evidence_count}{" " + uiText("条已读取凭证。")}</p><label htmlFor="handoff-note">{uiText("接下来要做什么、必须保留哪些约束？")}</label><textarea id="handoff-note" rows={5} maxLength={2000} value={handoffNote} onChange={e=>setHandoffNote(e.target.value)}/><p>{handoff.notice}</p><small>{uiText("这一步不调用模型；原窗口和失败记录保留。链接只用于导航，不授予其他用户访问权限。")}</small><button className="fs-primary" disabled={sending || !handoffNote.trim()} onClick={async()=>{setSending(true);try{const result=await request<{thread_id:string}>(`/${handoff.source_thread}/handoff`,{checkpoint_id:handoff.checkpoint_id,note:handoffNote});handoffDialog.current?.close();setBuffers(old=>new Map(old).set('chat-text:'+result.thread_id,'请根据交接说明继续，先核对原始约束和所需依据。'));setParams({thread:result.thread_id});}catch(e){setError((e as Error).message);handoffDialog.current?.close();}finally{setSending(false);}}}>{uiText("创建接续窗口")}</button></>}</dialog></div>;
}
