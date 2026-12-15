import { uiText } from '../i18n/locale';
import {RoundTools,useRound} from './RoundTools';
import {useEffect,useRef,useState} from 'react';
import {useNavigate} from 'react-router';
import {ArrowUp,BookOpen,MessageSquare,Save} from 'lucide-react';
import {defaultExecution,sessionsApi,sponsoredExecution,type ResearchConfiguration,type Session,type Sponsorship} from '../api/reportSessions';
import {failure} from '../api/projectWork';
import {providerFor,findGrant} from '../api/modelAccess';
import {money} from '../api/modelDisplay';
import {conversationRequest,uploadConversation} from '../api/conversationRequest';
import {useResearchDraft,useBuffer} from './ResearchDraft';
import {useModelAccess} from './ModelAccessContext';
import {useWorkspaceProjects} from './workspaceProjects';
import {useSponsorship} from './Sponsorship';
import {useSponsoredModel,type ModelDraft} from './SponsoredModels';
import {usePersonalModels} from './PersonalModels';
import {useNewSessionBudget} from './NewSessionBudget';
import {HistoryJump} from './ProjectThreads';
import {HistoryScope} from './HistoryScope';
import {dateCheck,emptyDate,ResearchDate,requestedDay} from './ResearchDate';
import {ExecutionPicker,executionReady} from './ExecutionPicker';
import {fromOriginal,LaunchMaterials,type Doc} from './LaunchMaterials';
import {ResearchDiscovery} from './desk/ResearchDiscovery';
import {expectedCheck,fileHash,markCheck,verifySaved,type CopyLimit} from './launchChecks';

type Props={project:string;config:ResearchConfiguration|null;source?:Session;limit?:CopyLimit;useHint?:boolean;cancel?:()=>void};
function initial({project,source:s,limit,useHint}:Props){
  const models:ModelDraft=new Map(),sponsor=s?.sponsorship;
  if(sponsor&&limit)models.set(sponsor.project_id,{model:limit.model,effort:limit.strength,caps:limit.limit===null?{}:{
    [limit.provider]:{currency:limit.currency,value:String(limit.limit/1e6)},
  }});
  return {research:!!s,question:s?.question||'',files:[] as File[],docs:s?fromOriginal(s,project).docs:[] as Doc[],
    execution:s?.execution||defaultExecution,effort:s?.reasoning_effort||'default',models,exclude:!!s?.exclude_research_history,
    date:{...emptyDate,day:(useHint&&requestedDay(s?.question||''))||s?.research_as_of?.slice(0,10)||''},
    funding:undefined as Sponsorship|undefined,omissions:false,converted:'',pending:'',error:'',busy:false};
}
export function ProjectComposer(props:Props){
  const {project,config,source,limit,cancel}=props;
  const navigate=useNavigate(),projects=useWorkspaceProjects();
  const {account}=useModelAccess(),{setBuffers}=useResearchDraft();
  const [v,set]=useBuffer('compose:'+project+':'+(source?.thread_id||''),()=>initial(props));
  const patch=(p:Partial<typeof v>)=>set(old=>({...old,...p}));
  const {question,files,docs,research,execution,exclude,busy}=v;
  const [bookProject,permitBooks]=useState('');
  const alive=useRef(true),guard=useRef(false);
  useEffect(()=>{
    if(!busy)return;
    const protect=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true;};
    window.addEventListener('beforeunload',protect);
    return ()=>window.removeEventListener('beforeunload',protect);
  },[busy]);
  useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if(props.useHint&&source){
      const day=requestedDay(source.question||'');
      if(day)set(old=>({...old,date:{day,ack:''}}));
    }
  },[props.useHint,source?.thread_id]);
  const purpose=research?'research':'conversation';
  const missingKey=!!config?.personal_key_required&&!config.personal_key_configured;
  const budget=useNewSessionBudget(config?.personal_budget?.[purpose],purpose);
  const funding=useSponsorship({enabled:!!config,preferOrganization:missingKey||budget.blocked,disabled:busy,
    remembered:v.funding,excludeHistory:exclude,fixed:source?(source.sponsorship||{project_id:'personal'}):undefined});
  const {sponsor}=funding;
  const choice=useSponsoredModel(sponsor,purpose,{disabled:busy,editing:!!(question||files.length||docs.length),
    memory:v.models,remember:models=>patch({models}),reservation:funding.reservation});
  const personal=usePersonalModels(!sponsor&&!!config?.personal_key_configured,purpose,execution.model,
    {value:v.effort,change:effort=>patch({effort}),disabled:busy});
  const grant=findGrant(account.data,sponsor?.project_id);
  const provider=grant&&providerFor(grant,choice.value?.model||'');
  const different=!!limit&&limit.limit!==null&&provider!==limit.provider;
  const changedCap=!!limit&&limit.limit!==null&&(different||choice.value?.session_limit_micros==null||choice.value.session_limit_micros>limit.limit);
  const capKey=[provider,choice.value?.session_limit_micros].join(':');
  const date=dateCheck(config,question,v.date);
  const original=source?fromOriginal(source,project):{docs:[],missing:[]};
  const unsupported=[...original.missing,...original.docs.filter(f=>!docs.some(d=>d.document_id===f.document_id)).map(f=>f.name)];
  function selectDocs(next:Doc[]){
    patch({docs:next.map(d=>original.docs.find(f=>f.document_id===d.document_id)||d),omissions:false});
  }
  const sec=source?.project_financial_data||undefined;
  const conflict=sponsor?.preferred_execution_id?'已关联原对话，不能同时禁用历史。':
    research&&!sponsor&&execution.mode!=='normal'?'仅普通研究可关闭历史。':undefined;
  const length=question.trim().length;
  const round=useRound({project,slot:'launch:'+project+':'+(source?.thread_id||''),initial:source?.desk_refs,acceptLink:!source,day:research&&date.enabled?date.day:'',disabled:busy,locked:exclude?'本次不查历史，不能带入工作台版本。':research&&!sponsor&&execution.mode!=='normal'?'工作台版本仅支持普通研究。':''});
  const box=useRef<HTMLFieldSetElement>(null);
  const reveal=(selector:string)=>{const el=box.current?.querySelector<HTMLElement>(selector);el?.scrollIntoView({block:'center'});el?.focus();};
  const invalid=round.block||(
    !research&&!sponsor&&!['deepseek-v4-pro','deepseek-v4-flash'].includes(execution.model)?'请为对话选择个人模型。':
    research&&sponsor&&execution.mode!=='normal'?'组织资助仅支持普通研究。请切回个人渠道核对原模式，或明确选择普通研究。':
    !config?'正在核对可用设置…':config.review_copy?'此副本不能发起研究。':
    research&&!config.fresh_research_enabled?'当前未开放新研究。':
    research&&date.blocked?'请先核对研究资料截止日。':
    source&&!date.enabled?'服务暂不支持固定新日期，原稿保留。':
    source&&source.sponsorship&&!limit?'请先核对原会话限额。':
    unsupported.length&&!v.omissions?'请重新添加缺少的附件，或明确确认不带入。':
    changedCap&&v.converted!==capKey?'请明确确认新的费用上限。':
    !research&&docs.length?'已选项目文件仅用于研究。请切回研究或先移除。':
    files.length+(research?docs.length:0)>12?'一次最多选择 12 份资料。':
    files.some(f=>f.size>20*1024*1024)?'每份附件上限为 20 MiB。':
    exclude&&conflict?conflict:funding.loading?'正在核对经费…':
    !sponsor&&research&&!executionReady(execution)?'请完成研究设置。':
    sponsor?choice.draftBlocked?'请核对模型、强度与上限。':'':personal.invalid?'请核对个人模型。':'');
  const unavailable=sponsor?funding.blocked||choice.sendBlocked?uiText("暂不能发送，请核对模型权限与可用额度。"):'':
    missingKey?uiText("个人密钥尚未配置。可选择组织资助或先保存研究草稿。"):
    budget.blocked||personal.blocked||['busy','unavailable'].includes(config?.personal_budget?.[purpose]?.status||'')?uiText("当前个人额度或模型不可用。"):'';
  const saveBlocked=busy||!length||!!invalid;
  const sendBlocked=saveBlocked||!!unavailable||research&&length<10;
  useEffect(()=>{
    if(!source&&funding.selection&&!funding.loading&&(v.funding?.project_id!==funding.selection.project_id||v.funding?.preferred_execution_id!==funding.selection.preferred_execution_id))
      patch({funding:funding.selection});
  },[source,funding.loading,funding.selection?.project_id,funding.selection?.preferred_execution_id]);
  async function submit(save:boolean){
    if(guard.current||v.pending||saveBlocked||!save&&(sendBlocked||source)||save&&!research)return;
    guard.current=true;patch({busy:true,error:''});
    let created='',destination='';
    const common={...round.wire,...(!source&&!research&&!exclude&&project&&bookProject===project?{workbook_access:true}:{}),...(project?{personal_project_id:project}:{}),...(exclude?{exclude_research_history:true}:{}),
      ...(choice.value?{sponsorship:choice.value}:personal.wireEffort?{reasoning_effort:personal.wireEffort}:{})};
    const title=Array.from(question.trim()).slice(0,90).join('');
    try{
      if(research){
        const run=choice.value?sponsoredExecution(choice.value):execution;
        const prepared=!!(source||files.length||docs.length||sec);
        const check=prepared?await expectedCheck({project,question,day:date.enabled?date.day:'',exclude,sponsor:choice.value,docs,sec,
          uploads:await Promise.all(files.map(fileHash)),mode:run.mode,personalModel:run.model,effort:choice.value?.reasoning_effort||personal.wireEffort||'default'}):null;
        const made=await sessionsApi.create({...common,mode:'research',question,title,execution:run,defer_start:save||prepared,
          ...(date.enabled?{research_as_of:date.day}:{}),
          ...(docs.length||sec?{project_materials:{project_id:project,document_ids:docs.map(d=>d.document_id),sec_version:sec?.project_origin.sec_version}}:{})});
        created=made.thread_id;
        destination='/workspace/session?thread='+encodeURIComponent(created)+'&view=graph';
        if(check){
          markCheck(created,check);
          for(const file of files)await sessionsApi.upload(created,file);
          const fresh=await sessionsApi.state(created);
          if(fresh.thread_id!==created)throw Error(uiText("新草稿编号不一致。"));
          await verifySaved(fresh,check);
          if(!save)await sessionsApi.start(created);
        }
        if(!save)destination=destination.replace('view=graph','view=conversation');
      }else{
        if(files.length){
          created=(await conversationRequest<{thread_id:string}>('/drafts',{...common,title,harness:'native'})).thread_id;
          destination='/workspace/assistant?thread='+encodeURIComponent(created);
          for(const file of files)await uploadConversation(created,file);
        }
        const model=sponsor?(choice.value?.model==='deepseek-v4-pro'?'deepseek-v4-pro':'deepseek-v4-flash'):execution.model;
        const result=await conversationRequest<{thread_id:string}>(created?'/'+created+'/messages':'',{...(!created?common:{}),model,harness:'native',permission_mode:'request_standard',
          message:question+(files.length?'\n\n本轮附带资料：'+files.map(f=>f.name).join('、')+'。请通过对话资料工具读取。':'')});
        created=result.thread_id;
        destination='/workspace/assistant?thread='+encodeURIComponent(created);
      }
      void projects.reload();
      round.change(undefined);set(initial(props));
      if(alive.current)navigate(destination);
    }catch(e){
      if(created){void projects.reload();if(!research)setBuffers(old=>new Map(old).set('chat-text:'+created,question));}
      patch({busy:false,pending:destination,error:failure(e)+(created?' 已创建记录。请先打开核对，原输入仍保留。':' 请先核对会话历史，避免重复提交。')});
    }finally{guard.current=false;}
  }

  return <section className="pl-compose" id="new-session" aria-label={source?uiText("按新设置另存"):uiText("新建会话")}>
    <header className="pl-heading"><h2>{source?uiText("调整设置，另存研究"):uiText("新建会话")}</h2>
      {project&&<HistoryJump/>}
      {cancel&&<button disabled={busy} onClick={cancel}>{uiText("返回原稿")}</button>}</header>
    {source?<p>{uiText("原记录保留。新稿沿用项目、费用来源和历史范围。请核对题目和资料，保存后再开始。")}</p>:
      <div className="pl-modes" role="group" aria-label={uiText("会话模式")}>
        <button disabled={busy} aria-pressed={!research} onClick={()=>patch({research:false})}><MessageSquare size={17}/>{uiText("通用对话")}</button>
        <button disabled={busy} aria-pressed={research} onClick={()=>patch({research:true})}><BookOpen size={17}/>{sponsor?uiText("普通研究"):uiText("撰写研究")}</button>
      </div>}
    {!source&&<p>{research?sponsor?uiText("生成报告并独立复核。组织资助仅开放普通研究，多人深研需要单独授权。"):uiText("生成研究报告。按个人权限选择研究模式。"):uiText("直接提问，之后可以在同一会话追问。需要固定资料截止日或出报告时，切到研究。")}</p>}
    <fieldset ref={box} disabled={busy||!!v.pending}>
      <div className="pl-paper rt-paper">
        <textarea aria-label={research?uiText("研究问题"):uiText("对话问题")} value={question} rows={source?5:4} maxLength={16000}
          placeholder={research?uiText("写下研究对象、时间范围和希望核实的判断…"):uiText("想在这个项目里了解什么？")}
          onChange={e=>patch({question:e.target.value})}
          onKeyDown={e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();void submit(!!source);}}}/>
        {!source&&!exclude&&project&&<ResearchDiscovery key={project} project={project} question={question} cutoff={research&&date.enabled?date.day:''}/>}
        <LaunchMaterials project={project} research={research} files={files} docs={docs} change={selectDocs} add={files=>patch({files,omissions:false})}/>
        {source&&<small>{uiText("保存后将核对") + " "}{docs.length}{" " + uiText("份项目文件")}{sec?uiText("及原财务快照"):''}。{source.exclude_research_history?uiText("本会话禁用历史。"):uiText("保留原历史查阅范围。")}</small>}
        {!!unsupported.length&&<div className="launch-warning">{uiText("以下资料未带入，可重新上传或重选") + " "}{unsupported.join('、')}
          <label><input type="checkbox" checked={v.omissions} onChange={e=>patch({omissions:e.target.checked})}/>{uiText("确认只用本页列出的资料另存")}</label></div>}
        {research&&<ResearchDate config={config} question={question} value={v.date} change={date=>patch({date})} disabled={busy}/>}
        {research&&sponsor&&execution.mode!=='normal'&&<button onClick={()=>patch({execution:defaultExecution})}>{uiText("改用普通研究")}</button>}
        {sponsor?choice.panel:<div className="pl-personal">
          {research?<ExecutionPicker modelOptions={personal.options} value={execution} disabled={busy} onChange={next=>patch({execution:next,effort:next.model===execution.model?v.effort:'default'})}/>:
            <label>{uiText("本次模型")}<select aria-label={uiText("本次模型")} value={execution.model} onChange={e=>patch({execution:{...execution,model:e.target.value as typeof execution.model},effort:'default'})}>{!['deepseek-v4-pro','deepseek-v4-flash'].includes(execution.model)&&<option disabled value={execution.model}>{uiText("选择对话模型")}</option>}{personal.options}</select></label>}
          {personal.picker}{personal.notice}{budget.notice}
        </div>}
        {limit?.limit!=null&&<small>{uiText("原会话剩余上限") + " "}{money(limit.limit,limit.currency)}{uiText("。新会话单独计费，两者仍受共用额度限制。")}</small>}
        {changedCap&&<div className="launch-warning">{different?uiText("币种变化，原上限不能换算。"):uiText("新上限超过原会话剩余上限。")}
          <label><input type="checkbox" checked={v.converted===capKey} onChange={e=>patch({converted:e.target.checked?capKey:''})}/>{uiText("确认新会话")}{choice.value?.session_limit_micros==null?uiText("不另设上限"):uiText("使用上面填写的上限")}</label></div>}
        <div className="pl-actions">
        <div className="rt-launch"><RoundTools round={round} upload={()=>box.current?.querySelector<HTMLInputElement>("input[type=file]")?.click()} materials={research&&project?()=>{const b=box.current?.querySelector<HTMLButtonElement>(".pl-materials button[aria-expanded]");if(b?.ariaExpanded!=="true")b?.click();requestAnimationFrame(()=>reveal(".pl-docs input"));}:undefined} date={research?()=>reveal(".launch-date input"):undefined} settings={()=>reveal('.rt-config select, .rt-config input')}/></div>

          <small role="status" className={!busy&&!invalid&&!unavailable&&(!research||length>=10)&&!source?'pl-key-hint':''}>{busy?uiText("正在提交，请勿重复操作…"):invalid||unavailable||(research&&length>0&&length<10?uiText("研究至少写 10 个字，短题可先存稿。"):source?uiText("仅保存，不启动模型。"):uiText("仅本人可见 · Ctrl / ⌘ + Enter"))}</small>
          {research&&<button className={source?'pl-primary':''} disabled={saveBlocked} onClick={()=>void submit(true)}><Save size={16}/>{source?uiText("另存并核对新草稿"):uiText("存草稿")}</button>}
          {!source&&<button className="pl-primary" disabled={sendBlocked} onClick={()=>void submit(false)}>{research?uiText("开始研究"):uiText("发送消息")}<ArrowUp size={17}/></button>}
        </div>
      </div>
      <div className="rt-config">{funding.panel}
      {!source&&!research&&!exclude&&project&&<label className="wb-grant"><input type="checkbox" disabled={busy} checked={bookProject===project} onChange={e=>permitBooks(e.target.checked?project:'')}/>{uiText("允许本会话检索项目工作簿、读取公式与假设并新建回测副本。相关内容会发给所选模型，原件保持不变。")}</label>}
      {!source&&<HistoryScope checked={exclude} change={exclude=>patch({exclude})} disabled={busy} conflict={conflict}/>}
      {!sponsor&&missingKey&&<a href="/workspace/assistant">{uiText("前往通用对话配置个人密钥")}</a>}
      </div>
    </fieldset>
    {v.error&&<p role="alert">{v.error}</p>}
    {v.pending&&<div className="pl-actions"><a href={v.pending}>{uiText("打开已创建的记录")}</a>
      <button onClick={()=>patch({pending:'',error:''})}>{uiText("保留记录，返回编辑")}</button></div>}
  </section>;
}
