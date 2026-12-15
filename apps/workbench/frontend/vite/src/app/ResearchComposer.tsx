import { uiText, displayLocale } from '../i18n/locale';
import {RoundTools,useRound} from './RoundTools';
import {ResearchDate,dateCheck} from './ResearchDate';
import {usePersonalModels} from './PersonalModels';
import {useSponsoredModel} from './SponsoredModels';
import {useSponsorship} from './Sponsorship';
import {HistoryScope} from './HistoryScope';
import {useNewSessionBudget} from './NewSessionBudget';
import {useEffect,useRef,useState} from 'react';
import {ArrowRight,ArrowUp,BookOpen,ChartNoAxesCombined,ChevronDown,Clock3,FileText,FolderOpen,Paperclip,Settings2,Users,X} from 'lucide-react';
import {assetRequest,type AssetVersion} from '../api/assetWorkspace';
import type {ResearchConfiguration,Session,Sponsorship} from '../api/reportSessions';
import {ExecutionPicker,executionModeName,executionReady} from './ExecutionPicker';
import {ResearchConfigurationPicker} from './ResearchStudio';
import {PersonalResearchKey} from './PersonalResearchKey';
import {sessionStatus} from './WorkspaceNavigation';
import {useWorkspaceProjects} from './workspaceProjects';
import {useNewWorkProject} from './WorkProjectChoice';
import {useResearchDraft} from './ResearchDraft';
import {archiveTitle} from './archiveDisplay';
import './personal-research.css';

const prompts=[
  [ChartNoAxesCombined,'拆解财报','拆解这家公司最近一期的营收和利润变化，区分销量、价格和一次性因素。请列出原始数据和同比口径。\n研究对象和期间：'],
  [Users,'比较同行','比较这些公司近三年的毛利率、资本开支和自由现金流。统一财年和币种，解释差距最大的两项。\n对比公司：'],
  [BookOpen,'核实观点','用公告、财务数据和同行披露交叉核实以下观点。分别列出支持证据、反例和仍需验证的假设。\n待核实的观点：'],
] as const;
export function ResearchComposer({config,configError,onKey,sessions,submit,busy,loading}:{
  config:ResearchConfiguration|null;configError:string;onKey:(configured:boolean)=>void;
  sessions:Session[];submit:(draft:boolean,sponsorship?:Sponsorship,workProject?:string,effort?:string,refs?:import("../api/desk").Ref[])=>void;busy:boolean;loading:boolean;
}){
  const {date,setDate,effort,setEffort,modelDraft,setModelDraft,workProject,setWorkProject,question,setQuestion,files,setFiles,materials,setMaterials,assistant,setAssistant,execution,setExecution,fundingChoice,setFundingChoice,excludeHistory,setExcludeHistory,submitting}=useResearchDraft();
  const {index}=useWorkspaceProjects();
  const prompt=useRef<HTMLTextAreaElement>(null),upload=useRef<HTMLInputElement>(null);
  const [settings,configure]=useState(false),[picking,pick]=useState(false),[warning,warn]=useState('');
  const [archive,setArchive]=useState<{project_id:string;project_name:string;current:AssetVersion}[]>([]);
  const [archiveError,setArchiveError]=useState(false);
  useEffect(()=>{
    if(sessions.length>=5)return;
    let live=true;
    assetRequest<{items:typeof archive}>('asset-workspace/catalog?role=report&limit=5&query='+encodeURIComponent('【历史交付】'))
      .then(page=>{if(live){setArchive(page.items);setArchiveError(false);}})
      .catch(()=>{if(live)setArchiveError(true);});
    return ()=>{live=false;};
  },[sessions.length]);
  const cost=config?.cost_expectation_cny;
  const model=execution.model==='default'?'按角色选择模型':execution.model.endsWith('pro')?'DeepSeek V4 Pro':'DeepSeek V4 Flash';
  const missingKey=!!config?.personal_key_required&&!config.personal_key_configured;
  const length=question.trim().length,locked=busy||submitting;
  const available=!!config?.fresh_research_enabled&&!locked;
  const budget=useNewSessionBudget(config?.personal_budget?.research,'research');
  const funding=useSponsorship({enabled:true,preferOrganization:missingKey||budget.blocked,disabled:locked,remembered:fundingChoice,excludeHistory});
  const {sponsor}=funding;
  const conflict=sponsor?.preferred_execution_id?'如需关闭历史，请先取消关联原对话。':
    !sponsor&&(assistant||execution.mode!=='normal')?'如需关闭历史，请选择普通研究和默认研究配置。':undefined;
  const hasDraft=!!(length||files.length||materials||excludeHistory);
  const choice=useSponsoredModel(sponsor,'research',{disabled:locked,editing:hasDraft,reservation:funding.reservation,memory:modelDraft,remember:setModelDraft});
  const scope=useNewWorkProject({enabled:true,exclude:excludeHistory,disabled:locked,materials:materials?.project_id,
    remembered:hasDraft?workProject:undefined,onRemember:setWorkProject});
  useEffect(()=>{if(!hasDraft)setWorkProject(undefined);else if(!scope.blocked)setWorkProject(scope.id);},[hasDraft,scope.id,scope.blocked]);
  const round=useRound({project:scope.id||'',slot:'new-study',disabled:locked,day:date.day,locked:excludeHistory?'本次不查历史，不能带入工作台版本。':assistant||!sponsor&&execution.mode!=='normal'?'仅普通研究可带入项目版本。':''});
  const enabled=!round.block&&!dateCheck(assistant?null:config,question,date).blocked&&available&&!scope.blocked&&!(excludeHistory&&conflict);
  useEffect(()=>{
    setFundingChoice(hasDraft?funding.selection:undefined);
  },[hasDraft,funding.selection?.project_id,funding.selection?.preferred_execution_id]);
  const personal=usePersonalModels(!sponsor&&!!config?.personal_key_configured,'research',execution.model,{value:effort,change:setEffort,disabled:locked});
  const needKey=!sponsor&&missingKey;
  const ready=enabled&&!funding.loading&&length>=10&&(sponsor?!funding.blocked&&!choice.sendBlocked:!budget.blocked&&!personal.blocked&&!needKey&&executionReady(execution));
  const add=(next:File[])=>{
    warn('');
    if(files.length+next.length+(materials?.documents.length||0)>12)return warn(uiText("每次研究最多选择 12 份资料，请减少文件后重试。"));
    if(next.some(f=>f.size>20*1024*1024))return warn(uiText("本次选择中有文件超过 20 MiB，请缩小文件后重新选择。"));
    setFiles([...files,...next]);
  };
  return <div className="pr-scroll"><section className="pr-start">
    <header><span className="pr-label">PERSONAL RESEARCH</span><h1><label htmlFor="new-research-question">{uiText("你想研究什么？")}</label></h1></header>
    {!sponsor&&!excludeHistory&&<p className="pr-sources">{uiText("可以直接让助手查年报、财务指标，或回看你的历史研究。需要指定文件时再添加项目资料。")}</p>}
    <p className="pr-sources">{!sponsor?.preferred_execution_id&&<><a href="/workspace/session?view=all&from=组织研究">{uiText("从组织对话新建研究 →")}</a>　</>}<a href="/workspace/session?view=all&from=历史研究">{uiText("查看历史研究")}</a></p>
    {funding.panel}
    {choice.panel}
    {scope.control}
    <HistoryScope checked={excludeHistory} change={setExcludeHistory} disabled={locked||funding.loading} conflict={conflict}/>
    <ResearchDate config={assistant?null:config} question={question} value={date} change={setDate} disabled={locked}/>
    <div className="pr-compose" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(!locked)add(Array.from(e.dataTransfer.files));}}>
      <textarea id="new-research-question" ref={prompt} disabled={locked} value={question} maxLength={16000} rows={4}
        placeholder={uiText("例如，微软过去三个财年的云业务增长，有多少转化成了自由现金流？请结合年报和资本开支解释。")}
        onChange={e=>setQuestion(e.target.value)}/>
      <div className="pr-files">
        {materials&&<button disabled={locked} onClick={()=>setMaterials(null)} aria-label={uiText("移除项目资料")}><FolderOpen size={14}/>{materials.project_name} · {materials.documents.map(d=>d.name).join('、')}{materials.sec_version&&' · SEC '+materials.sec_version}<X size={14}/></button>}
        {files.map((file,i)=><button key={i} disabled={locked} aria-label={(uiText("移除") + " ")+file.name} onClick={()=>setFiles(files.filter((_,j)=>j!==i))}><FileText size={14}/>{file.name}<X size={14}/></button>)}
      </div>
      <div className="pr-tools">
        <input hidden ref={upload} aria-label={uiText("上传本次资料")} type="file" multiple accept=".pdf,.docx,.md,.txt,.csv,.html,.htm,.png,.jpg,.jpeg,.webp" onChange={e=>{add(Array.from(e.target.files||[]));e.target.value='';}}/>
        <RoundTools round={round} upload={()=>upload.current?.click()} materials={()=>{pick(true);configure(false);}} settings={()=>{configure(true);pick(false);}} date={()=>document.querySelector<HTMLInputElement>('.launch-date input')?.focus()}/>
        <button disabled={locked} aria-expanded={picking} onClick={()=>{pick(!picking);configure(false);}}><FolderOpen size={16}/>{uiText("项目资料")}</button>
        {sponsor?choice.shortcut:<button disabled={locked} aria-controls="pr-settings" aria-expanded={settings} onClick={()=>{configure(!settings);pick(false);}}><Settings2 size={16}/>{executionModeName[execution.mode]} · {model}<ChevronDown size={13}/></button>}
        <span className="pr-fill"/>
        <button disabled={!enabled||!length||funding.loading||choice.draftBlocked||personal.invalid} onClick={()=>submit(true,choice.value,scope.id,personal.wireEffort,round.wire.desk_refs)}>{uiText("存草稿")}</button>
        <button className="pr-send" disabled={!ready} onClick={()=>submit(false,choice.value,scope.id,personal.wireEffort,round.wire.desk_refs)}>{locked?uiText("提交中"):uiText("开始研究")}<ArrowUp size={17}/></button>
      </div>
    </div>
    {warning&&<p role="alert">{warning}</p>}
    {picking&&<div className="pr-options"><strong>{uiText("选择项目，再勾选本次要用的资料")}</strong><p>{uiText("问题会保留在此页面。研究开始时会保存所选资料的副本。")}</p>
      {index.projects.filter(p=>!p.archived).map(p=><a key={p.id} href={'/workspace/session?view=project&project='+encodeURIComponent(p.id)+funding.query}><FolderOpen size={15}/>{p.name}<ArrowRight size={14}/></a>)}
      <a href="/workspace/projects">{uiText("管理或新建项目 →")}</a></div>}
    <div className="pr-options" id="pr-settings" hidden={!settings||!!sponsor}>
      <strong>{uiText("本次研究设置")}</strong>
      <ResearchConfigurationPicker value={assistant} onChange={setAssistant}/>
      <ExecutionPicker modelOptions={personal.options} value={execution} onChange={next=>{if(next.model!==execution.model)setEffort('default');setExecution(next);}} disabled={locked} assistantId={assistant}/>
      {personal.picker}
      {config&&<PersonalResearchKey configuration={config} onChange={onKey}/>}
    </div>
    {personal.notice}
    {!sponsor&&budget.notice}
    <div className="pr-note" role="status">
      {configError||(!config?uiText("正在读取研究设置…"):!config.fresh_research_enabled?uiText("当前服务未启用新研究。可从下方打开已有记录。"):
        <>{uiText("存草稿不调用研究模型。开始研究按实际用量计费。")}{!sponsor&&typeof cost?.rough_low==='number'&&typeof cost.rough_high==='number'&&<>{uiText("完整研究预估 ¥")}{cost.rough_low}–{cost.rough_high}。</>}
          {needKey&&<button onClick={()=>{configure(true);pick(false);}}>{uiText("开始前请配置个人模型密钥")}</button>}
          {!sponsor&&!executionReady(execution)&&<button onClick={()=>configure(true)}>{uiText("请在设置中选择研究方向")}</button>}
          {!!length&&length<10&&<span>{uiText("再写") + " "}{10-length}{" " + uiText("个字即可开始。")}</span>}</>)}
    </div>
    {!question&&<div className="pr-examples">{prompts.map(([Icon,name,example])=><button key={name} disabled={locked} onClick={()=>{setQuestion(example);prompt.current?.focus();}}><Icon size={15}/>{name}</button>)}</div>}
    <section className="pr-recent"><header><h2>{uiText("最近研究")}</h2><a href="/workspace/session?view=all">{uiText("全部记录") + " "}<ArrowRight size={15}/></a></header>
      {sessions.slice(0,5).map(s=><a className="pr-row" key={s.thread_id} href={'/workspace/session?'+new URLSearchParams({thread:s.thread_id,view:s.status==='busy'?'activity':s.report_version?'report':'graph'})}>
        <Clock3 size={16}/><span><strong>{s.title||uiText("未命名研究")}</strong><small>{index.projects.find(p=>p.id===index.assignments[s.thread_id])?.name||uiText("个人研究")}{s.updated_at&&' · '+new Date(s.updated_at).toLocaleDateString(displayLocale)}</small></span><small>{sessionStatus(s)}</small><ArrowRight size={15}/></a>)}
      {archive.slice(0,Math.max(0,5-sessions.length)).map(({project_id,project_name,current:v})=>
        <a className="pr-row" key={v.ref.version_id} href={'/workspace/assets?'+new URLSearchParams({view:'files',project:project_id,asset:v.ref.version_id})}>
          <FileText size={16}/><span><strong>{archiveTitle(v.title)}</strong><small>{project_name}</small></span><small>{uiText("历史交付")}</small><ArrowRight size={15}/></a>)}
      {archiveError&&<p>{uiText("暂时无法读取历史交付，请从资料库重试。")}</p>}
      {!sessions.length&&!archive.length&&<p>{loading?uiText("正在读取研究记录…"):uiText("这里会显示最近的个人任务和草稿。已归档的项目成果也可以从资料库打开。")}</p>}
      <footer><a href="/workspace/assets?view=reports"><FileText size={15}/>{uiText("研究报告")}</a><a href="/workspace/assets?view=library"><BookOpen size={15}/>{uiText("查阅原文")}</a><a href="/workspace/assets?view=financial-data"><ChartNoAxesCombined size={15}/>{uiText("查询财务数据")}</a></footer>
    </section>
  </section></div>;
}
