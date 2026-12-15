import { uiText } from '../i18n/locale';
import {useExcerptSaved} from './projectReads';
import ResearchMarkdown,{hasFormatting} from './ResearchMarkdown';
import {carry,link} from '../api/desk';
import {useEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowRight,Check,FolderPlus,Highlighter} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {checkSource,matchHint,failure,fieldsOf,kindName,partName,shortVersion,sourceRange,workPath,workUrl,
  type WorkFields,type WorkItem,type WorkOrigin,type WorkPart,type WorkSource} from '../api/projectWork';
import {WorkDialog,WorkFieldsForm} from './WorkDialog';
import {useWorkspaceProjects} from './workspaceProjects';

type Props={
  origin:WorkOrigin;project?:string;hint?:string;topics?:string[];close:()=>void;onSaved?:(item:WorkItem)=>void;onCommitted?:()=>void;onInvalid?:()=>void;
};
export function CaptureButton({origin,hint,label=uiText("整理到项目"),className='wk-entry'}:{
  origin:WorkOrigin;hint?:string;label?:string;className?:string;
}){
  const [open,setOpen]=useState<{origin:WorkOrigin;hint?:string}>();
  return <><button type="button" className={className} onClick={e=>{
    const selection=window.getSelection();
    const container=e.currentTarget.closest('article,.rs-message,.rs-document,.rs-heading');
    const selected=selection&&!selection.isCollapsed&&container?.contains(selection.anchorNode)&&container.contains(selection.focusNode)?selection.toString():'';
    setOpen({origin,hint:selected||hint});
  }}><FolderPlus size={15}/>{label}</button>
    {open&&open.origin.thread_id===origin.thread_id&&<WorkCapture {...open} close={()=>setOpen(undefined)}/>}</>;
}

export function WorkCapture({origin,project,hint,close,onSaved,onCommitted,topics,onInvalid}:Props){
  const projects=useWorkspaceProjects(),assigned=projects.index.assignments[origin.thread_id];
  const [destination,choose]=useState(project||''),[part,setPart]=useState<WorkPart>(origin.part);
  const [busy,setBusy]=useState(false),[saved,setSaved]=useState<WorkItem>();
  const changed=useExcerptSaved();
  const id=project||assigned||destination;
  const target=projects.index.projects.find(p=>p.id===id);
  const conflict=!!assigned&&assigned!==id;
  function finish(){close();if(saved)onSaved?.(saved);}
  return <WorkDialog title={saved?uiText("已整理到项目"):uiText("整理到项目")} caption={kindName(origin.kind)+' · '+origin.title} close={finish} locked={busy}>
    {saved?<div className="wk-success">
      <Check size={20}/><strong>{saved.title}</strong>
      <p>{uiText("已按当前版本保存在「")}{target?.name}{uiText("」。后续消息和新报告不会改写这条记录。")}</p>
      <a href={workUrl(id,saved.id)+'&revision='+saved.revision+'&review=1'} target="_blank" rel="noopener noreferrer">{uiText("对这段原判断记录主管纠偏 ↗")}</a>
      <div className="wk-actions"><a href={link(id,"network",{attach:saved.id,iv:String(saved.revision)})} onClick={close}>{uiText("关联到判断")}</a><a href={carry(id,{...saved,kind:"item"})} onClick={close}>{uiText("带入会话")}</a><a className="wk-link" href={workUrl(id,saved.id)} onClick={close}>{uiText("查看项目中的原文") + " "}<ArrowRight size={15}/></a>
        <button onClick={finish}>{uiText("完成")}</button></div>
    </div>:<>
      <div className="wk-line">
        {assigned||project?<strong>{uiText("个人项目 ·") + " "}{target?.name||uiText("正在核对归属")}</strong>:
          <label>{uiText("保存到") + " "}<select aria-label={uiText("选择保存项目")} value={destination} disabled={busy} onChange={e=>choose(e.target.value)}>
            <option value="">{uiText("选择个人项目")}</option>
            {projects.index.projects.filter(p=>!p.archived).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
          </select></label>}
        {!assigned&&<small>{uiText("只保存本次选择，整段会话的归属保持不变。")}</small>}
        {!projects.index.projects.some(p=>!p.archived)&&projects.ready&&<a href="/workspace/projects">{uiText("前往创建或恢复个人项目")}</a>}
      </div>
      {projects.error&&<p role="alert">{projects.error} <button onClick={()=>void projects.reload()}>{uiText("重新读取项目")}</button></p>}
      {projects.ready&&id&&!target&&<p role="alert">{uiText("该项目已不可用，请重新核对会话归属。") + " "}<button onClick={()=>void projects.reload()}>{uiText("刷新项目")}</button></p>}
      {(conflict||target?.archived)&&<p role="alert">{conflict?uiText("会话已归入其他项目，请重新核对归属。"):uiText("该项目已归档，只能阅读。")}</p>}
      {target&&!conflict&&!target.archived&&projects.ready&&!projects.error&&<>
        {origin.kind==='research'&&!origin.turn&&<div className="wk-switch" role="group" aria-label={uiText("选择整理内容")}>
          {(['report','dialogue'] as const).map(p=><button key={p} aria-pressed={part===p} disabled={busy} onClick={()=>setPart(p)}>{p==='report'?uiText("报告正文"):uiText("本版对话")}</button>)}
        </div>}
        <CaptureSource key={JSON.stringify([id,origin.thread_id,origin.checkpoint_id,part])} project={id} origin={{...origin,part}}
          hint={part===origin.part?hint:undefined} busy={busy} setBusy={setBusy} saved={item=>{setSaved(item);if(onCommitted)onCommitted();else changed(id);}} topics={topics} onInvalid={onInvalid}/>
      </>}
    </>}
  </WorkDialog>;
}
type Range={start:number;end:number};
function CaptureSource({project,origin,hint,busy,setBusy,saved,topics,onInvalid}:{
  project:string;origin:WorkOrigin;hint?:string;busy:boolean;setBusy:(value:boolean)=>void;saved:(item:WorkItem)=>void;topics?:string[];onInvalid?:()=>void;
}){
  const [source,setSource]=useState<WorkSource>(),[error,setError]=useState(''),[loading,setLoading]=useState(false);
  const [range,select]=useState<Range>(),[fixed,fix]=useState<Range>();
  const [revision,retry]=useState(0),[uncertain,setUncertain]=useState(false);
  const [query,find]=useState(hint||''),[position,setPosition]=useState(0);
  const area=useRef<HTMLTextAreaElement>(null),alive=useRef(0),writing=useRef(false);
  const touched=useRef(false);
  const turn=origin.turn;
  const begin=turn?.start??0;
  const base=workPath(project);
  async function read(previous?:WorkSource){
    const current=++alive.current,offset=previous?.end_offset??begin;
    const params=new URLSearchParams({part:origin.part,offset:String(offset),limit:String(turn?Math.min(8000,turn.end-offset):8000)});
    const checkpoint=previous?.checkpoint_id||origin.checkpoint_id;
    if(checkpoint)params.set('checkpoint_id',checkpoint);
    setLoading(true);setError('');
    try{
      if(turn&&(!checkpoint||![begin,turn.end].every(Number.isSafeInteger)||begin<0||turn.end<=begin))
        throw Error(uiText("无法确认本轮原文范围，请重新打开工作清单。"));
      const next=await assetRequest<WorkSource>(base+'/source/'+encodeURIComponent(origin.thread_id)+'?'+params);
      if(current!==alive.current)return;
      checkSource(next,origin,offset,previous);
      if(turn&&(turn.end>next.characters||next.end_offset>turn.end))throw Error(uiText("原文范围已变化，请重新核对。"));
      const all={...next,offset:begin,text:(previous?.text||'')+next.text,
        ranges:[...(previous?.ranges||[]).filter(r=>r.end<=offset),...(next.ranges||[])]};
      setSource(all);
      if(hint&&!touched.current){
        const match=matchHint(all,hint,origin.messageId);
        if(match){select(match);fix(match);}
        else setError(next.end_offset<next.characters?uiText("还没有定位到所选内容，可继续载入，或在下方原文中手动选择。"):uiText("请在原文中核对位置并手动选取。相同文字或排版差异可能影响定位。"));
      }
    }catch(e){if(current===alive.current){setSource(undefined);select(undefined);fix(undefined);setError(failure(e));onInvalid?.();}}
    finally{if(current===alive.current)setLoading(false);}
  }
  useEffect(()=>{void read();return ()=>{++alive.current;};},[revision]);
  function mark(){
    const el=area.current;
    if(!el||!source)return;
    touched.current=true;
    const r=sourceRange(source.text,el.selectionStart,el.selectionEnd);
    select(r?{start:begin+r.start,end:begin+r.end}:undefined);
  }
  // Listen to native selections too, including those made with touch handles.
  useEffect(()=>{
    const el=area.current;
    if(!el)return;
    el.addEventListener('select',mark);
    return ()=>el.removeEventListener('select',mark);
  },[source,fixed]);
  function locate(){
    const el=area.current;
    if(!el||!query)return;
    const needle=query.replace(/\r\n?/g,'\n');
    let at=el.value.indexOf(needle,position);
    if(at<0)at=el.value.indexOf(needle);
    if(at<0){select(undefined);setError(uiText("已载入的原文中没有逐字匹配。可继续载入、缩短查找词，或直接在原文中选择。"));return;}
    setError('');el.focus();el.setSelectionRange(at,at+needle.length);setPosition(at+needle.length);mark();
  }
  async function save(fields:WorkFields){
    if(!source?.checkpoint_id||!fixed||writing.current||uncertain)return;
    writing.current=true;setBusy(true);setError('');
    try{
      const item=await assetRequest<WorkItem>(base+'/items','POST',{...fieldsOf(fields),thread_id:origin.thread_id,
        checkpoint_id:source.checkpoint_id,part:source.part,sha256:source.sha256,...fixed});
      if(!item.id||item.thread_id!==source.thread_id||item.checkpoint_id!==source.checkpoint_id||item.sha256!==source.sha256||
        item.part!==source.part||item.start!==fixed.start||item.end!==fixed.end)throw Error(uiText("保存回执与所选版本不一致。"));
      saved(item);
    }catch(e){onInvalid?.();setUncertain(true);setSource(undefined);fix(undefined);select(undefined);setError(failure(e)+(" " + uiText("请在项目中核对保存结果，未自动重试。")));}
    finally{writing.current=false;setBusy(false);}
  }
  if(uncertain)return <p role="alert">{error} <a href={workUrl(project)}>{uiText("返回项目脉络核对")}</a></p>;
  if(!source)return loading?<p role="status">{uiText("正在核对权限和原文版本…")}</p>:<p role="alert">{error} <button onClick={()=>retry(n=>n+1)}>{uiText("重新读取")}</button></p>;
  if(!source.checkpoint_id||!source.sha256||!source.characters)return <p role="status">{uiText("这个版本暂时没有可固定的")}{partName(origin.part)}{uiText("正文。请核对原会话是否已保存。")}</p>;
  const end=turn?.end??source.characters;
  const picked=range&&Array.from(source.text).slice(range.start-begin,range.end-begin).join('');
  const whole=fixed?.start===begin&&fixed.end===end;
  const unit=turn?uiText("本轮问答"):uiText("整份")+partName(origin.part);
  return <div className="wk-capture">
    <div className="wk-line"><strong>{partName(origin.part)}{origin.part==='report'&&source.report_version?' v'+source.report_version:''}{" " + uiText("· 版本") + " "}<span title={source.checkpoint_id}>{shortVersion(source.checkpoint_id)}</span></strong>
      <small>{turn?(uiText("本轮 ·") + " "):''}{uiText("已载入") + " "}{(source.end_offset-begin).toLocaleString()} / {(end-begin).toLocaleString()}{" " + uiText("字符")}</small></div>
    {error&&<p role="alert">{error}</p>}
    {fixed?<><div className="wk-selection">
      <strong>{whole?uiText("固定")+unit:uiText("固定选段")} · {(fixed.end-fixed.start).toLocaleString()}{" " + uiText("字符")}</strong>
      <pre>{Array.from(source.text).slice(fixed.start-begin,Math.min(fixed.end,fixed.start+650)-begin).join('')}{fixed.end-fixed.start>650||source.end_offset<fixed.end?'…':''}</pre>
      <small>{whole&&source.end_offset<end?uiText("包括")+unit+uiText("中尚未展开的内容。"):(uiText("选段位置") + " ")+(fixed.start+1)+'–'+fixed.end}</small>
      <button disabled={busy} onClick={()=>{touched.current=true;fix(undefined);select(undefined);}}><ArrowLeft size={14}/>{uiText("重新选择")}</button>
    </div>
    <WorkFieldsForm initial={{title:Array.from((turn?.question||source.title||origin.title||partName(origin.part)).trim()).slice(0,120).join(''),tags:[],
      important:false,tracking:false,adopted:false,note:'',recall:true}} topics={topics} disabled={busy} label={uiText("保存到项目")} save={f=>void save(f)}/></>:<>
      <p>{uiText("可以保留")}{unit}{uiText("，也可以在下方原文中拖选一段。内容固定到当前版本。在原文中查找时，按回车定位，按 Shift + 回车换行。")}</p>
      <div className="wk-find"><textarea rows={2} value={query} aria-label={uiText("在已载入原文中查找")} placeholder={uiText("在已载入原文中查找")}
        onChange={e=>{touched.current=true;find(e.target.value);setPosition(0);select(undefined);setError('');}} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();locate();}}}/>
        <button disabled={!query} onClick={locate}>{uiText("定位下一处")}</button></div>
      {hasFormatting(source.text)&&<details><summary>{uiText("排版阅读与链接（选段仍以逐字原文为准）")}</summary>
        <div className="reading-copy"><ResearchMarkdown>{source.text}</ResearchMarkdown></div></details>}
      <textarea ref={area} className="wk-source" aria-label={uiText("可选取的版本原文")} readOnly value={source.text} onSelect={mark}/>
      {source.end_offset<end&&<button disabled={loading} onClick={()=>void read(source)}>{loading?uiText("读取中…"):uiText("继续载入原文")}</button>}
      {range&&<small role="status">{uiText("已选") + " "}{range.end-range.start}{" " + uiText("字符 ·") + " "}{Array.from(picked||'').slice(0,80).join('')}</small>}
      <div className="wk-actions">
        <button className="wk-primary" disabled={loading||!picked?.trim()} onClick={()=>fix(range)}><Highlighter size={15}/>{uiText("整理所选片段")}</button>
        <button disabled={loading} onClick={()=>fix({start:begin,end})}>{uiText("整理")}{unit}</button>
      </div>
    </>}
  </div>;
}
