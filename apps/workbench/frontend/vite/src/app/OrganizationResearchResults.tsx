import { uiText } from '../i18n/locale';
import {OrganizationResearchInputs} from './OrganizationResearchInputs';
import {OrganizationFunding} from './OrganizationFunding';
import {useEffect,useRef,useState,useMemo,useCallback} from 'react';
import {useSearchParams} from 'react-router';
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from 'remark-gfm';
import {assetRequest} from '../api/assetWorkspace';
import {RefreshCw,Plus,FileText} from 'lucide-react';
import {ResearchDeliveryLayout} from './ResearchDeliveryLayout';
import {OrganizationReportDownload} from './OrganizationReportDownload';
import {OrganizationResearchActions} from './OrganizationResearchActions';
import {OrganizationResearchEvents} from './OrganizationResearchEvents';
import {OrganizationSourceSearch} from './OrganizationSourceSearch';
import {SelectAnswerPassage,AnswerReviewResult,type SelectionTarget,type ReviewResult} from './AnswerChallenge';
import {BoundCitationMarkdown,sourceLabel} from './BoundCitationMarkdown';
import {ReportBody,type ReadableReport} from './ReportBody';
import {ResearchTopicList} from './ResearchTopicList';
import {ReportDiffView} from './ReportDiffView';
import {ReportVersions} from './ReportVersions';
import type {ReportSnapshot,ReportVersion,ReportDiff} from '../api/reportSessions';
import {sourceHost} from './sourceUrl';
import {CitationReader,useCitationFocus,type SelectedClaim} from './CitationReader';
import type {Citation, Source as CitationSource} from '../api/reportSessions';

import {followUrl,orgKey,statusLabel,type GroupFields} from './questionGroups';
type Row=GroupFields & {status?:string;phase?:string;topic_id?:string;revision_note?:string;created_at?:string;research_as_of?:string;execution_id:string;draft_id:string;title:string;run_id:string|null};
type Snapshot=GroupFields & {draft_id?:string;manifest_digest?:string;title:string;report_version?:number;runtime_contract?:string;task_outcome?:{execution_status:string;phase?:string;stop_reason?:string;artifact_kind?:string;review_status?:string};operations?:{action:string;status:string;review_scope?:string}[];checkpoint_id?:string|null;run_id?:string|null;status?:string;phase?:string;conversation?:{role:string;content:string;answer_version?:string;answer_review?:ReviewResult;citations?:Record<string,Citation>}[];research_stop_reason?:string;report?:{title:string;narrative_markdown:string;citations?:Record<string,Citation>};research_orientation?:{overview?:string;findings?:{finding_id:string;judgment:string;unresolved?:string}[]}};
type Workpaper={title:string;body:string;version:number;next_offset?:number|null};
const phases:Record<string,string>={research_orientation_submitted:uiText("预研究已提交"),research_needs_attention:uiText("研究待处理"),ready_for_human_review:uiText("报告待审阅"),single_agent_unreviewed:uiText("单 Agent 结果 · 未经独立复核"),needs_revision:uiText("报告待修订")};

import {PrivateResearchLinks} from './Sponsorship';

export function OrganizationResearchResults({project}:{project:{id:string;role:string;archived:boolean}}){
  const [newFrom,setNewFrom]=useState<string|null>(null);
  const [showNew,setShowNew]=useState(false);
  const [params,setParams]=useSearchParams(),id=params.get('execution')||'';
  const base=`organization-projects/${project.id}/research`;
  const [rows,setRows]=useState<Row[]>([]),[snapshot,setSnapshot]=useState<Snapshot|null>(null),[reading,setReading]=useState<SelectedClaim|null>(null);
  const [offset,setOffset]=useState(0),[next,setNext]=useState<number|null>(null),[revision,refresh]=useState(0);
  const [loading,setLoading]=useState(true),[error,setError]=useState('');const generation=useRef(0);
  const [selected,setSelected]=useState<SelectionTarget|null>(null);
  const [canChallenge,setCanChallenge]=useState(false);
  const [historyOpen,setHistoryOpen]=useState(false),[versionsOpen,setVersionsOpen]=useState(false);
  const [comparison,setComparison]=useState<ReportDiff|null>(null),[comparing,setComparing]=useState(false);
  const [historical,setHistorical]=useState<ReportSnapshot|null>(null);
  const selectVersion=useCallback((value:ReportSnapshot|null)=>{++generation.current;setHistorical(value);setReading(null);},[]);
  const versionApi=useMemo(()=>({
    versions:(_:string,before?:string)=>assetRequest<{versions:ReportVersion[];next_cursor:string|null}>(`${base}/${id}/report-versions${before?`?before=${encodeURIComponent(before)}`:''}`),
    version:(_:string,checkpoint:string)=>assetRequest<ReportSnapshot>(`${base}/${id}/report-versions/${checkpoint}`),
    diff:(_:string,before:string)=>assetRequest<ReportDiff>(`${base}/${id}/report-diff?before=${encodeURIComponent(before)}`),
  }),[base,id]);
  useEffect(()=>{setHistoryOpen(false);setVersionsOpen(false);setNewFrom(null);setShowNew(false);},[id]);
  useEffect(()=>{setHistorical(null);setComparison(null);},[id,revision]);
  const [paper,setPaper]=useState<Workpaper|null>(null);
  const citationFocus=useCitationFocus();
  function openCitation(key:string,citation:Citation,fromReport=false){
    citationFocus.remember();
    setReading({key,citation,scope:id,checkpoint:fromReport?displayedCheckpoint||undefined:snapshot?.checkpoint_id||undefined,
      version:fromReport?(historical?.report_version||snapshot?.report_version):undefined,
      index:fromReport?Object.keys(displayed?.citations||{}).indexOf(key)+1:undefined});
  }
  useEffect(()=>{let alive=true;const current=++generation.current;setLoading(true);setSelected(null);setCanChallenge(false);setRows([]);setSnapshot(null);setReading(null);setPaper(null);setError('');setNext(null);
    (async()=>{const list=await assetRequest<{items:Row[];next_offset:number|null}>(`${base}?offset=${offset}`);
      const item=id?await assetRequest<Snapshot>(`${base}/${id}`):null;
      if(alive&&generation.current===current){setRows(list.items);setNext(list.next_offset);setSnapshot(item);}
    })().catch(e=>alive&&setError(e.message)).finally(()=>alive&&setLoading(false));
    return()=>{alive=false;++generation.current;};
  },[base,id,offset,revision]);
  async function readPaper(start=0){const current=generation.current;setError('');
    try{const value=await assetRequest<Workpaper>(`${base}/${id}/workpaper?checkpoint_id=${encodeURIComponent(snapshot?.checkpoint_id||'')}&offset=${start}`);if(current===generation.current)setPaper(value);}
    catch(e){if(current===generation.current){setPaper(null);setSnapshot(null);setReading(null);setError((e as Error).message);}}
  }
  async function readSource(sourceId:string,start:number){
    const current=generation.current;
    if(!reading?.checkpoint)throw Error(uiText("尚未取得版本记录，请刷新后重试。"));
    try{return await assetRequest<CitationSource>(`${base}/${id}/source?source_id=${encodeURIComponent(sourceId)}&offset=${start}&checkpoint_id=${encodeURIComponent(reading.checkpoint)}`);}
    catch(e){
      if(current===generation.current){setRows([]);setSnapshot(null);setReading(null);setError((e as Error).message);}
      throw e;
    }
  }
  async function compareResearch(other:string){setComparison(null);if(!other)return;setComparing(true);const current=generation.current;try{const value=await assetRequest<ReportDiff>(`${base}/${id}/report-diff?before_execution=${encodeURIComponent(other)}`);if(current===generation.current)setComparison({...value,reason:`${rows.find(r=>r.execution_id===other)?.title} → ${snapshot?.title}。独立研究的当前保存稿对照，不表示共享原生历史。`});}catch(e){setError((e as Error).message);}finally{setComparing(false);}}
  const currentRow=rows.find(r=>r.execution_id===id);
  const currentTopic=currentRow?.topic_id;
  const related=rows.filter(r=>r.execution_id!==id&&currentTopic&&r.topic_id===currentTopic);
  const latestReview=snapshot?.conversation?.map((message,index)=>message.answer_review?index:-1).filter(index=>index>=0).pop();
  const displayed=(historical?.report||snapshot?.report) as ReadableReport|undefined;
  const displayedCheckpoint=historical?.checkpoint_id||snapshot?.checkpoint_id;
  const sources=Object.values(displayed?.citations||{}).flatMap(c=>c.sources||[]);
  const distinct=[...new Map(sources.map(s=>[s.source_id,s])).values()];
  return <section className="org-results" aria-label={uiText("组织研究成果")}><header className="pw-title"><div><h2>{uiText("研究记录与成果")}</h2><p>{uiText("按项目查看当前有权读取的研究。预研究、未完成结果与正式报告分别显示。")}</p></div><div className="pw-toolbar"><button onClick={()=>refresh(n=>n+1)}><RefreshCw size={15}/>{uiText("刷新研究记录")}</button><a className="pw-primary" href={`/workspace/projects?scope=organization&project=${project.id}&view=research`}><Plus size={15}/>{uiText("团队共享研究")}</a></div></header>
    {error&&<p role="alert">{error}</p>}{loading&&<p role="status">{uiText("正在读取研究记录…")}</p>}
    {currentRow&&<ExecutionSuggestions key={id} path={`asset-workspace/organization-projects/${project.id}/research-drafts/${currentRow.draft_id}/executions/${id}/suggestions`}/>}
    <div className="org-research-layout"><section className="pw-card org-records"><h3>{uiText("项目研究")}</h3><ResearchTopicList rows={rows.map(r=>({...r,id:r.execution_id}))} selected={id} onChoose={value=>setParams(p=>{p.set('execution',value);return p;})} subtitle={r=>`${r.research_as_of||''} · ${r.record_state||r.execution_closed?statusLabel(r,'已保存'):r.run_id?'已有运行记录':'待确认启动'}`}/>
      {!loading&&!error&&!rows.length&&<p>{uiText("本页没有当前有权读取的研究记录。")}</p>}<div className="pw-toolbar"><button disabled={loading||offset===0} onClick={()=>setOffset(Math.max(0,offset-30))}>{uiText("上一页研究")}</button><button disabled={loading||next===null} onClick={()=>next!==null&&setOffset(next)}>{uiText("下一页研究")}</button></div></section>
      <article className="pw-card org-document" aria-label={uiText("组织研究内容")}>{snapshot?<><span className="org-eyebrow">PROJECT RESEARCH</span><h3>{snapshot.title}</h3><p className="org-status">{statusLabel({...snapshot,...currentRow},phases[snapshot.phase||'']||'研究记录')}</p>
        {currentRow?.record_state!=='unknown'&&<p><a href={followUrl(orgKey(project.id,id))}>{uiText("追踪新一期")}</a></p>}
        {!project.archived&&['manager','researcher'].includes(project.role)&&<PrivateResearchLinks project={project.id} execution={id}/>}
        {snapshot.draft_id&&snapshot.manifest_digest&&!project.archived&&['manager','researcher'].includes(project.role)&&<>
          <div className="pw-toolbar"><button aria-expanded={showNew}
            onClick={()=>{setNewFrom(id);setShowNew(v=>!v);}}>{showNew?uiText("收起共享研究"):uiText("另建团队共享研究")}</button>
            <small>{uiText("团队共享需要核对固定资料与该题额度。有权限的项目成员可以查看。")}</small></div>
          {newFrom===id&&<div hidden={!showNew}><OrganizationResearchInputs key={id+snapshot.manifest_digest+(snapshot.checkpoint_id||'')}
            project={project} prior={{draft:snapshot.draft_id,digest:snapshot.manifest_digest,execution:id,
              checkpoint:snapshot.checkpoint_id,
              excerpts:[
                ...(snapshot.report?.narrative_markdown?[{version:'报告 v'+(snapshot.report_version??'未标明'),text:snapshot.report.narrative_markdown}]:[]),
                ...(snapshot.conversation||[]).flatMap((m,i)=>m.role==='assistant'&&m.content?
                  [{version:'回复 '+(i+1)+(m.answer_version?' · '+m.answer_version:''),text:m.content}]:[]).reverse()
              ]}}/></div>}
        </>}
        {snapshot.draft_id&&!snapshot.run_id&&<OrganizationFunding project={project.id} draft={snapshot.draft_id} execution={id}/>}
        <OrganizationResearchActions key={`${id}:${snapshot.checkpoint_id}`} selected={selected} clearSelection={()=>setSelected(null)} onPermission={setCanChallenge} base={`${base}/${id}`} phase={snapshot.phase} parentReady={snapshot.task_outcome?.phase==='parent_research_ready'} hasReport={!!snapshot.report} busyRun={snapshot.status==='busy'} citations={Object.keys(snapshot.report?.citations||{})} onChanged={()=>refresh(n=>n+1)}/><OrganizationResearchEvents key={`${id}:${snapshot.run_id}`} base={`${base}/${id}`} run={snapshot.run_id} busy={snapshot.status==='busy'} verifyAccess={async()=>{const current=generation.current;try{const latest=await assetRequest<Snapshot>(`${base}/${id}`);if(current!==generation.current)return false;if(latest.run_id!==snapshot.run_id){refresh(n=>n+1);return false;}if(snapshot?.status==='busy'&&latest.status!=='busy')refresh(n=>n+1);return true;}catch(e){if(current===generation.current){setSnapshot(null);setRows([]);setReading(null);setError((e as Error).message);}return false;}}}/>
        <>{snapshot.report&&<section aria-label={uiText("稿件版本与变化")}><button onClick={()=>setVersionsOpen(v=>!v)}>{versionsOpen?uiText("收起版本记录"):uiText("查看版本与本轮变化 · v{0}", snapshot.report_version||1)}</button>{versionsOpen&&<ReportVersions id={id} currentVersion={snapshot.report_version||1} api={versionApi} onSelect={selectVersion}/>}</section>}</>{related.length>0&&<section aria-label={uiText("同议题研究对照")}><label>{uiText("比较同议题研究")}<select aria-label={uiText("比较同议题研究")} defaultValue="" disabled={comparing} onChange={e=>void compareResearch(e.target.value)}><option value="">{uiText("选择另一项研究")}</option>{related.map(r=><option key={r.execution_id} value={r.execution_id}>{r.revision_note||r.title} · {r.research_as_of}</option>)}</select></label>{comparing&&<p role="status">{uiText("正在读取两份保存稿…")}</p>}{comparison&&<ReportDiffView value={comparison}/>}</section>}<ResearchDeliveryLayout hasReport={!!snapshot.report} historyOpen={historyOpen} onHistoryToggle={setHistoryOpen} report={displayed?<><h4>{displayed.title}</h4><ReportBody key={displayedCheckpoint} report={displayed} onCitation={(key,c)=>openCitation(key,c,true)} chartUrl={index=>`/api/v1/${base}/${id}/report/charts/${index}.png?checkpoint_id=${encodeURIComponent(displayedCheckpoint||'')}`}/><OrganizationReportDownload key={`${base}/${id}:${revision}:${snapshot.checkpoint_id}`} base={`${base}/${id}`} checkpointId={displayedCheckpoint} onDenied={message=>{++generation.current;setRows([]);setSnapshot(null);setReading(null);setError(message);}}/>
          {distinct.length>0&&<section aria-label={uiText("组织报告引用")}><h4>{uiText("参考资料与计算依据")}</h4><div className="fs-reference-list">{distinct.map((s,i)=><button className="fs-reference-card" key={s.source_id} title={sourceLabel(s)} onClick={()=>openCitation(s.source_id,{claim:{kind:'source',statement:'参考资料。正文中的引用编号可以查看对应判断。'},sources:[s]},true)}><span>{i+1}.</span><span><strong>{sourceLabel(s)}</strong><small>{s.calculation?uiText("来源绑定计算"):sourceHost(s.source_url||s.citation_urls?.[0])}{s.period_end?` · ${s.period_end}`:''}{s.unit?` · ${s.unit}`:''}</small></span></button>)}</div></section>}</>:snapshot.runtime_contract!=='on_demand.v1'&&<p>{uiText("这项研究尚无报告。已保存的预研究内容不作为报告导出。")}</p>} history={!!snapshot.conversation?.length&&<section aria-label={uiText("任务交流记录")}><h4>{uiText("问题与回复")}</h4>{snapshot.conversation.map((m,i)=><div className="org-finding" key={i}><strong>{m.role==='user'?uiText("你的问题与意见"):m.role==='assistant'?uiText("研究回复"):uiText("操作说明")}</strong><BoundCitationMarkdown text={m.content} citations={m.citations} onCitation={openCitation}/>{m.answer_review&&<div id={`answer-review-${i}`}><AnswerReviewResult result={m.answer_review} before={snapshot.conversation?.find(old=>old.answer_version===m.answer_review?.version)?.citations} after={m.citations} onCitation={openCitation}/></div>} {canChallenge&&m.answer_version&&<SelectAnswerPassage text={m.content} version={m.answer_version} onChoose={value=>{setSelected(value);document.getElementById('org-task-actions')?.scrollIntoView();}}/>}</div>)}</section>}/>
        {currentRow&&<OrganizationSourceSearch key={currentRow.execution_id} project={project.id} draft={currentRow.draft_id} execution={currentRow.execution_id}/>}
        {latestReview!==undefined&&<p><button onClick={()=>{setHistoryOpen(true);requestAnimationFrame(()=>document.getElementById(`answer-review-${latestReview}`)?.scrollIntoView());}}>{uiText("查看最近一次核查意见与逐处修改")}</button></p>}

        {snapshot.task_outcome&&<p>{uiText("本次任务：")}{snapshot.task_outcome.phase==='research_concluded'?uiText("研究已收束，报告尚未交付"):snapshot.task_outcome.execution_status==='submitted'?uiText("已提交成果"):uiText("尚未完成")}{uiText("。保存成功不表示结论已经独立复核。")}</p>}
        {snapshot.task_outcome?.artifact_kind==='workpaper'&&<section aria-label={uiText("已提交工作底稿")}><button onClick={()=>void readPaper()}>{uiText("读取已提交底稿")}</button>{paper&&<><h4>{paper.title} · v{paper.version}</h4><ReactMarkdown remarkPlugins={[remarkGfm]}>{paper.body}</ReactMarkdown>{paper.next_offset!=null&&<button onClick={()=>void readPaper(paper.next_offset!)}>{uiText("继续读取底稿")}</button>}</>}</section>}
        {!!snapshot.operations?.length&&<details><summary>{uiText("本次采用的研究操作")}</summary><ul>{snapshot.operations.map((op,i)=><li key={i}>{op.action} · {op.status} {op.review_scope==='whole'?uiText("（全稿范围）"):op.review_scope==='targeted'?uiText("（局部范围）"):''}</li>)}</ul></details>}
        {snapshot.research_orientation&&<section className="org-orientation"><h4>{uiText("预研究判断")}</h4><ReactMarkdown remarkPlugins={[remarkGfm]}>{snapshot.research_orientation.overview||''}</ReactMarkdown>{snapshot.research_orientation.findings?.map(f=><div className="org-finding" key={f.finding_id}><p>{f.judgment}</p>{f.unresolved&&<p>{uiText("待核查：")}{f.unresolved}</p>}</div>)}<p className="pw-muted">{uiText("预研究供确定方向，不表示正式研究完成或结论通过审批。")}</p></section>}

        {reading?.scope===id&&reading&&<CitationReader selection={reading} load={readSource} onClose={()=>{setReading(null);citationFocus.restore();}}/>}

      </>:!loading&&<div className="org-reading-empty"><FileText size={32}/><h3>{uiText("把研究放回项目中")}</h3><p>{uiText("选择一项研究，查看预研究、运行进展与报告。")}<br/>{uiText("新研究从问题和项目资料开始。")}</p></div>}</article></div>
  </section>;
}
function ExecutionSuggestions({path}:{path:string}){
  type Proposal={id:string;proposal:{base:number;changes:{key:string;why:string;entry:{text:string;value?:string;unit?:string;expression?:string}|null}[]}};
  const [rows,set]=useState<Proposal[]>([]),[state,status]=useState('');
  async function read(offset:number){
    status('读取中…');
    try{
      const page=await assetRequest<Proposal[]>(path+'?offset='+offset);
      set(offset?[...rows,...page]:page);status(page.length===20?'more':(!offset&&!page.length?'本次执行没有留下持续研究建议。':''));
    }catch(e){set([]);status((e as Error).message);}
  }
  return <details onToggle={e=>{if(e.currentTarget.open)void read(0);else set([]);}}>
    <summary>{uiText("本次执行的长期研究建议")}</summary>
    <p>{uiText("建议保留在组织任务中。项目采用版本保持原样。")}</p>
    {rows.map(r=><section key={r.id}><strong>{uiText("基于 v")}{r.proposal.base}</strong>{r.proposal.changes.map(c=>
      <p key={c.key}>{c.key}　{c.entry?[c.entry.text,c.entry.value,c.entry.expression,c.entry.unit].filter(Boolean).join(' · '):uiText("建议移除")}　{c.why}</p>)}
      <details><summary>{uiText("版本、依据与完整修改")}</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(r.proposal,null,2)}</pre></details></section>)}
    {state==='more'?<button onClick={()=>void read(rows.length)}>{uiText("查看更多")}</button>:<p role="status">{state}</p>}
  </details>;
}
