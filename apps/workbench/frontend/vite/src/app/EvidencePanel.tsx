import { displayLocale, uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';
import {BookOpen,Calculator,ChevronRight,Database,FileText,History,RefreshCw,Search} from 'lucide-react';
import {ReadingDialog} from './ReadingDialog';
import {Passage} from './Passage';
import {OriginalLinks,StructuredRecord} from './OriginalLinks';
import {itemLabel,kindName,metadata,operationName,readEvidence,readPath,stageName,type EvidenceItem,type EvidenceText,type Selection,type Trail,type TraceAction} from './evidence';
import {sourceLabel} from './researchActivity';
import './trail.css';
import {CheckSummary,checkLabel} from './CheckSummary';

const icon=(kind:string)=>({financial:Database,history:History,calculation:Calculator,document:FileText}[kind]||BookOpen);
function when(value?:string|null){
  return value&&Number.isFinite(Date.parse(value))?new Date(value).toLocaleString(displayLocale,{hour12:false}):'';
}
function webAction(a:TraceAction,items:EvidenceItem[]){
  return a.tool==='read_public_source'||(a.tool==='read_source_document'&&items.some(i=>i.action_id===a.id&&
    (i.public_url||i.document_id?.startsWith('WEB::')||i.source_id?.startsWith('WEB::'))));
}
function ProjectReads({actions}:{actions:TraceAction[]}){
  const rows=new Map(actions.flatMap(a=>(a.project_reads||[]).filter(x=>x.url.startsWith('/workspace/projects?')).map(x=>[x.url,x] as const)));
  if(!rows.size)return null;
  return <details className="project-reads"><summary>{uiText("已读取的项目版本 ·") + " "}{rows.size}</summary>
    {Array.from(rows.values(),x=><p key={x.url}><a target="_blank" rel="noopener" href={x.url}>{x.title} · v{x.revision} ↗</a></p>)}
  </details>;
}
export function actionSummary(a:TraceAction,items:EvidenceItem[]){
  if(a.tool==='search_project_assets')return uiText("检索项目资产");
  if(a.tool==='read_project_asset')return uiText("按版本读取项目资产");
  const action=operationName[a.operation]||sourceLabel(a.tool)||uiText("查询资料");
  const records=items.filter(i=>i.action_id===a.id);
  const count=(stage:string)=>records.filter(i=>i.stage===stage).length;
  const sent=count('read') && a.sent_passages!=null
    ? (a.sent_passages ? uiText("已核实 {0} 段正文发给模型（不代表引用）",a.sent_passages) : uiText("尚无正文发送凭证")) : '';
  if(webAction(a,records)){
    const title=a.operation==='search'?uiText("搜索公开网页"):a.operation==='read'?uiText("读取网页原文"):uiText("查阅公开网页");
    const chars=records.reduce((n,i)=>n+(i.stage==='read'&&i.characters&&i.characters>0?i.characters:0),0);
    return [title,a.status==='failed'?uiText("失败"):a.status==='completed'?'':uiText("状态待核实"),
      count('candidate')?count('candidate')+' '+uiText("项候选"):'',chars?uiText("读回 {0} 个字符",chars):uiText("未核实正文"),sent].filter(Boolean).join(' · ');
  }
  const summary=[['candidate',uiText("项候选")],['read',uiText("段原文")],['data',uiText("条数据")],['calculated',uiText("项计算结果")]]
    .filter(([stage])=>count(stage)).map(([stage,label])=>count(stage)+' '+label).join('、');
  const history=records.some(i=>i.kind==='history');
  const status=a.status==='failed'?uiText("失败"):a.status==='completed'?'':uiText("状态待核实");
  return [history?uiText("查找历史研究"):action,status,summary,checkLabel(a),sent].filter(Boolean).join(' · ');
}
function actionLabel(a?:TraceAction){
  return a?[sourceLabel(a.tool)||a.tool,operationName[a.operation]||a.operation,when(a.recorded_at)].filter(Boolean).join(' · '):'';
}
export function Original({trail,item,links=true}:{trail:Trail;item:EvidenceItem;links?:boolean}){
  const [record,set]=useState<EvidenceText>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const controller=useRef<AbortController|null>(null);
  const allowed=readPath(trail.scope,item);
  const [operand,setOperand]=useState<EvidenceItem>();
  const locate=(id:string,quote?:string)=>{
    const rows=(trail.data?.items||[]).filter(i=>['read','data','calculated'].includes(i.stage)&&readPath(trail.scope,i)&&
      (i.kind==='financial'&&i.record_id ? i.record_id===id :
        i.source_id===id||i.original?.passage_id===id||!!i.node_id&&id==='PASSAGE::'+i.node_id));
    const first=rows[0];
    if(trail.more&&(!first||first.kind!=='calculation'||!id.startsWith('CALC::')))
      return <button disabled={trail.loading} onClick={trail.more}>{uiText("继续查找输入出处")}</button>;
    if(!first||rows.some(i=>i.id!==first.id&&(i.kind!==first.kind||i.version!==first.version||
      i.document_id!==first.document_id||i.record_id!==first.record_id||i.sha256!==first.sha256||
      (!first.sha256&&!(first.kind==='calculation'&&id.startsWith('CALC::'))&&
        !(first.record_id&&first.version&&i.value===first.value&&i.unit===first.unit&&i.period_end===first.period_end)))))
      return <small>{uiText("没有唯一可定位的输入原文。")}</small>;
    return <button onClick={()=>setOperand({...first,quotes:quote?[quote]:[]})}>{first.kind==='calculation'?uiText("展开上一步计算"):first.kind==='financial'?uiText("查看输入财务行"):uiText("对照输入原文")}</button>;
  };
  async function read(offset=0){
    controller.current?.abort();
    const c=new AbortController();controller.current=c;setBusy(true);setError('');
    try{
      const result=await readEvidence(trail.scope,item,offset,c.signal);
      const text=(offset?record?.text||'':'')+result.text;
      if(item.kind==='calculation'&&item.source_id?.startsWith('CALC::')&&result.next_offset==null){
        let saved;
        try{saved=JSON.parse(text);}catch{throw Error(uiText("无法核验这条计算记录。"));}
        if(saved?.calculation_id!==item.source_id)throw Error(uiText("计算编号不一致，已停止显示。"));
      }
      if(!c.signal.aborted)set({...result,text});
    }catch(e){
      if(!c.signal.aborted){set(undefined);setError((e as Error).message);}
    }finally{if(!c.signal.aborted)setBusy(false);}
  }
  useEffect(()=>{if(allowed)void read();return ()=>controller.current?.abort();},[allowed]);
  return <>
    <small className="read-kicker">{kindName[item.kind]||uiText("资料")} · {stageName[item.stage]||uiText("已记录")}</small>
    <h3>{itemLabel(item)}</h3>
    {links&&<OriginalLinks item={item}/>}
    {item.partial&&<p className="read-warning">{uiText("这项记录只保留了部分原文。请结合原件核对。")}</p>}
    {metadata(item)&&<p className="read-meta">{metadata(item)}</p>}
    {item.sent_passage && <p className="read-meta">{uiText("这段已保存的正文曾完整随本轮请求发出，模型已有返回。是否在结论中引用，请核对答文。")}</p>}
    {item.stage==='candidate'&&<p className="read-note">{uiText("这是搜索返回的候选。你在这里查看内容不会改变 Agent 的查阅记录。")}</p>}
    {item.kind==='history'&&<p className="read-note">{item.history_kind==='project'?uiText("来自当前组织项目。"):item.history_kind==='reports'?uiText("来自个人历史。"):''}{uiText("历史材料保留了当时的判断。请结合当期披露核实。")}</p>}
    <details><summary>{uiText("版本与定位信息")}</summary>
      <dl>{[['版本',item.version],['原件字符偏移',item.source_offset==null?'':String(item.source_offset)],['原件编号',item.original?.document_id],['资料库版本',item.original?.release_sha256],['文档',item.document_id],['来源',item.source_id],['内容摘要 SHA-256',item.sha256]].map(([k,v])=>v?<div key={k}><dt>{k}</dt><dd><code>{v}</code></dd></div>:null)}</dl>
      {item.record_id&&<p>{uiText("财务行编号") + " "}<code>{item.record_id}</code></p>}
      {!item.version&&!item.document_id&&!item.source_id&&!item.sha256&&!item.record_id&&uiText("没有保存更多定位信息。")}
    </details>
    {!allowed?<p className="read-warning">{uiText("这条记录没有可打开的原文。")}{item.stage==='candidate'?uiText("只确认出现在候选中。"):uiText("保留已知的来源信息。")}</p>:
      error?<div className="read-warning" role="alert">{error} <button onClick={()=>void read()}>{uiText("重新读取")}</button></div>:
      !record?<p role="status">{uiText("正在核对权限和原版本…")}</p>:
      <>{!record.text&&!record.next_offset&&<p>{uiText("这条记录没有可显示的正文。")}</p>}
        {['financial','calculation'].includes(item.kind)&&record.next_offset==null?<><StructuredRecord kind={item.kind} text={record.text} locate={locate}/>
          <details><summary>{uiText("查看原始返回记录")}</summary><pre>{record.text}</pre></details></>:
          <Passage text={record.text} quotes={item.quotes||[]} loading={busy} more={record.next_offset==null?undefined:()=>void read(record.next_offset!)}/>}
        {operand&&<ReadingDialog title={uiText("计算输入的出处")} caption={itemLabel(operand)} onClose={()=>setOperand(undefined)}>
          <section className="read-right"><Original trail={trail} item={operand}/></section>
        </ReadingDialog>}
      </>}
  </>;
}

function ItemButton({item,trail,choose,active,action}:{item:EvidenceItem;trail:Trail;choose:()=>void;active?:boolean;action?:TraceAction}){
  const Icon=icon(item.kind);
  return <button className="read-choice trail-item" onClick={choose} aria-pressed={active}>
    <Icon size={16}/><span><small>{stageName[item.stage]||uiText("已记录")} · {kindName[item.kind]||uiText("资料")}</small>
      <strong>{itemLabel(item)}</strong>{metadata(item)&&<small>{metadata(item)}</small>}
      {action&&<small>{actionLabel(action)}</small>}
      <small className="trail-link">{readPath(trail.scope,item)?(item.kind==='calculation'?uiText("查看公式和输入"):item.kind==='financial'?uiText("查看原值与出处"):uiText("查看原文")):uiText("查看记录 · 无原文入口")}</small></span><ChevronRight size={15}/>
  </button>;
}

export function EvidenceBrowser({trail,initial,startFilter,action,close}:{
  trail:Trail;initial?:Selection;startFilter?:string;action?:TraceAction;close:()=>void;
}){
  const [choice,setChoice]=useState(initial);
  const [filter,setFilter]=useState(startFilter||'');
  const [query,setQuery]=useState('');
  const [operation,setOperation]=useState('');
  const right=useRef<HTMLElement>(null);
  const {data}=trail;
  const actions=new Map(data?.actions.map(a=>[a.id,a]));
  const selectedOperation=action?.id||operation;
  const items=(data?.items||[]).filter(i=>!selectedOperation||i.action_id===selectedOperation);
  const bindings=selectedOperation?[]:data?.citations||[];
  const list:Selection[]=initial?.binding?initial.binding.sources.map(item=>({item,binding:initial.binding})):
    [...[...items].sort((a,b)=>Number(a.stage==='candidate')-Number(b.stage==='candidate')).map(item=>({item})),...bindings.flatMap(binding=>binding.sources.map(item=>({item,binding})))];
  const shown=list.filter(({item,binding})=>(!filter||(binding?'cited':item.stage)===filter)&&
    [itemLabel(item),kindName[item.kind],metadata(item),item.version,binding?.claim].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const equal=(a:Selection,b?:Selection)=>a.item.id===b?.item.id&&a.binding?.citation_id===b.binding?.citation_id&&a.binding?.start===b.binding?.start;
  const selected=shown.find(s=>equal(s,choice))||shown.find(s=>s.item.stage!=='candidate')||shown[0];
  const selectedAction=selected&&actions.get(selected.item.action_id||'');
  useEffect(()=>{
    right.current?.scrollTo(0,0);
    const list=right.current?.parentElement?.querySelector('.read-left');
    const picked=list?.querySelector<HTMLElement>('.trail-item[aria-pressed="true"]');
    if(list&&picked){
      const box=list.getBoundingClientRect(),row=picked.getBoundingClientRect();
      if(row.top<box.top||row.bottom>box.bottom)list.scrollTop+=row.top-box.top-12;
    }
  },[selected?.item.id,selected?.binding?.citation_id]);
  return <ReadingDialog title={initial?.binding?uiText("这条结论的依据"):action?uiText("这次操作返回的资料"):uiText("查阅与引用")}
    caption={action?actionLabel(action):trail.scope.run?uiText("所选运行 · 已保存记录"):data?.report_version?uiText("报告 v")+data.report_version+(" " + uiText("· 可核对的记录")):uiText("当前会话 · 已保存记录")} onClose={close}>
    <div className="read-split">
      <aside className="read-left trail-directory">
        {!initial?.binding&&!action&&!!data?.actions.length&&<label className="trail-by-action">{uiText("按操作查找")}<select aria-label={uiText("按操作查找")} value={operation} onChange={e=>{setOperation(e.target.value);setFilter('');setQuery('');setChoice(undefined);}}>
            <option value="">{uiText("全部已载入操作 ·") + " "}{data.actions.length}</option>
            {data.actions.map((a,i)=><option key={a.id} value={a.id}>{i+1}　{actionSummary(a,data.items)}　{when(a.recorded_at)}</option>)}
          </select>
        </label>}
        {!initial?.binding&&<><div className="read-search"><Search size={16}/><input type="search" aria-label={uiText("筛选查阅记录")} placeholder={uiText("搜标题、期间、判断")} value={query} onChange={e=>setQuery(e.target.value)}/></div>
          <nav aria-label={uiText("资料状态筛选")}>{['',...Object.keys(stageName).filter(f=>!selectedOperation||f!=='cited')].map(f=>
            <button key={f} aria-pressed={filter===f} onClick={()=>setFilter(f)}>{stageName[f]||uiText("全部")}</button>)}</nav></>}
        <p className="read-note">{uiText("已载入范围内符合") + " "}{shown.length}{" " + uiText("项。一次读取可能只返回片段。")}</p>
        {shown.map((s,i)=><ItemButton key={i} item={s.item} trail={trail} active={equal(s,selected)} choose={()=>setChoice(s)}/>)}
        {trail.more&&!initial?.binding&&!action&&<button disabled={trail.loading} onClick={trail.more}>{uiText("载入更多记录")}</button>}
      </aside>
      <section className="read-right" ref={right} aria-label={uiText("查阅原文")}>
        {trail.error?<p role="alert">{trail.error}</p>:selected?<>

          {selected.binding&&<div className="trail-claim"><small>{uiText("正文明确引用")}</small><p>{selected.binding.claim||selected.binding.marker}</p></div>}
          {selectedAction&&<p className="read-note">{actionLabel(selectedAction)}</p>}
          {selectedAction&&<CheckSummary action={selectedAction} items={items} choose={item=>{setFilter('');setQuery('');setChoice({item})}}/>}
          <Original key={selected.item.id+'|'+(selected.binding?.citation_id||'')+'|'+selected.item.read_url} trail={trail} item={selected.item}/>
        </>:<p>{selectedOperation&&!items.length?uiText("这次操作没有可回读的材料。仍可核对操作记录。"):uiText("当前条件下没有可列出的资料。可以换一个筛选或选择其他操作。")}</p>}
        {data?.warnings.map((w,i)=><p key={i} className="read-warning">{w}</p>)}
      </section>
    </div>
  </ReadingDialog>;
}

export function ActionSources({trail,call,run}:{trail:Trail;call?:string;run?:string}){
  const [open,set]=useState('');
  if(!call||!run)return null;
  return <>{trail.data?.actions.filter(a=>a.call_id===call&&a.run_id===run).map(a=>{
    const items=trail.data!.items.filter(i=>i.action_id===a.id).sort((a,b)=>Number(a.stage==='candidate')-Number(b.stage==='candidate'));
    const web=webAction(a,items)?actionSummary(a,items):'';
    if(a.project_reads?.length)return <ProjectReads key={a.id} actions={[a]}/>;
    if(!items.length)return <small key={a.id}>{web||uiText("这次操作没有可定位的资料记录。")}</small>;
    return <div className="trail-action" key={a.id}><button className="trace-button" onClick={()=>set(a.id)}>
      <BookOpen size={14}/>{web||stageName[items[0].stage]||operationName[a.operation]||uiText("查阅记录")} · {itemLabel(items[0])}{items[0].value!=null?' · '+metadata(items[0]):''}{items.length>1?(" " + uiText("等") + " ")+items.length+(" " + uiText("项")):''}<ChevronRight size={14}/></button>
      {open===a.id&&<EvidenceBrowser trail={trail} action={a} close={()=>set('')}/>}</div>;
  })}</>;
}

export function EvidencePanel({trail,compact=false}:{trail:Trail;compact?:boolean}){
  const [open,set]=useState<Selection|true>();
  const terms=['candidate','read','data','calculated'];
  const [stage,setStage]=useState('');
  const {data,error,loading}=trail;
  const items=data?.items||[];
  const entries=items.filter(i=>['read','data','calculated'].includes(i.stage));
  const counts=[['candidate',uiText("候选")],['read',uiText("已读")],['data',uiText("数据")],['calculated',uiText("计算")]].map(([stage,label])=>[label,items.filter(i=>i.stage===stage).length] as const);
  const claims=new Set(data?.citations.map(c=>c.citation_id)).size;
  return <section className={'trail'+(compact?' trail-compact':'')} aria-label={uiText("资料查阅明细")}>
    <header><div><BookOpen size={17}/><strong>{trail.scope.run?uiText("本轮资料"):uiText("会话资料与引用")}</strong></div>
      <button aria-label={uiText("刷新查阅记录")} disabled={loading} onClick={trail.refresh}><RefreshCw size={14}/></button></header>
    {error?<p className="read-warning" role="status">{error}</p>:!data?<p>{uiText("正在核对查阅记录…")}</p>:<>
      <div className="trail-counts">{counts.map(([label,n],i)=><button key={label} disabled={!n} onClick={()=>{setStage(terms[i]);set(true);}}>{label} <b>{n}</b></button>)}
        {!trail.scope.run&&<button disabled={!claims} onClick={()=>{setStage('cited');set(true);}}>{uiText("引用") + " "}<b>{claims}</b></button>}</div>
      {trail.more&&<small>{uiText("以上仅统计已载入记录，可以继续翻页。")}</small>}
      {data.actions.filter(a=>a.status==='failed'&&webAction(a,items)).slice(-1).map(a=>
        <small className="read-warning" key={a.id}>{uiText("最近一次网页操作失败记录 ·") + " "}{actionSummary(a,items)}{uiText("。可在查阅明细核对其他操作。")}</small>)}
      <ProjectReads actions={data.actions}/>
      {(!items.length&&!claims&&!data.actions.some(a=>a.project_reads?.length))&&<p>{uiText("暂无可定位的资料记录。旧任务可能只保存了动作或报告中的引用。")}</p>}
      {!compact&&(entries.length?entries:items).slice(-3).reverse().map(i=>
        <ItemButton key={i.id} item={i} trail={trail} action={data.actions.find(a=>a.id===i.action_id)} choose={()=>set({item:i})}/>)}
      {(!!data.actions.length||!!items.length||!!claims||!!trail.more)&&<button className="trail-open" onClick={()=>set(true)}>{uiText("查看查阅明细与原文") + " "}<ChevronRight size={15}/></button>}
      {data.warnings.map((w,i)=><small key={i}>{w}</small>)}
      {!compact&&!!items.length&&<small>{uiText("候选只表示找到过。读回按返回记录计，是否引用要核对正文。")}</small>}
    </>}
    {open&&<EvidenceBrowser startFilter={open===true?stage:''} trail={trail} initial={open===true?undefined:open} close={()=>{set(undefined);setStage('');}}/>}
  </section>;
}
