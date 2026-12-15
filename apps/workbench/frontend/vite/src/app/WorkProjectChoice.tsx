import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';
import {useSearchParams} from 'react-router';
import {FolderOpen,ArrowRight} from 'lucide-react';
import {workUrl} from '../api/projectWork';
import {useWorkspaceProjects} from './workspaceProjects';
import {WorkDialog} from './WorkDialog';

export function useNewWorkProject({enabled,exclude,disabled,materials,remembered,onRemember}:{
  enabled:boolean;exclude:boolean;disabled:boolean;materials?:string;remembered?:string;onRemember?:(id:string)=>void;
}){
  const store=useWorkspaceProjects(),[params,setParams]=useSearchParams();
  const requested=params.get('workProject')||'',conflict=!!requested&&remembered!==undefined&&requested!==remembered;
  const selected=conflict?undefined:requested||remembered||materials||'';
  const available=store.index.projects.filter(p=>!p.archived);
  const missing=!!selected&&!available.some(p=>p.id===selected);
  const mismatch=!!materials&&!!selected&&materials!==selected;
  const blocked=enabled&&(conflict||mismatch||!!selected&&(!store.ready||missing||!!store.error));
  function choose(value:string){
    onRemember?.(value);
    setParams(p=>{const next=new URLSearchParams(p);if(value)next.set('workProject',value);else next.delete('workProject');return next;},{replace:true});
  }
  const control=enabled?<div className="wk wk-project-choice">
    <label><FolderOpen size={16}/>{uiText("个人项目")}<select aria-label={uiText("新会话归属的个人项目")} value={conflict?'?':selected} disabled={disabled||!store.ready} onChange={e=>choose(e.target.value)}>
        {conflict&&<option disabled value="?">{uiText("请选择本次归属")}</option>}
        {!materials&&<option value="">{uiText("暂不归入项目")}</option>}
        {missing&&<option disabled value={selected}>{uiText("原项目暂不可用")}</option>}
        {available.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </label>
    {conflict?<small role="alert">{uiText("这里还有另一份未提交的输入，请核对问题和附件，再明确选择本次项目。")}</small>:
      mismatch?<small role="alert">{uiText("所选资料属于其他项目。请改选资料所属项目，或先移除资料。")}</small>:
      missing&&store.ready?<small role="alert">{uiText("请重新选择可用项目。系统不会替你切换归属。")}</small>:
      selected?<small>{exclude?uiText("仅归入项目，本会话不查项目历史选段。"):uiText("存入本项目，助手可按相关性查找允许使用的项目内容。")}{uiText("个人项目与经费分别选择。")}</small>:
      <small>{uiText("临时对话或研究以后仍可归类，也可以只整理一段。")}</small>}
    {store.ready&&!available.length&&!store.error&&<a href="/workspace/projects">{uiText("创建或恢复个人项目")}</a>}
    {store.error&&<small role="alert">{store.error} <button type="button" onClick={()=>void store.reload()}>{uiText("重新读取")}</button></small>}
  </div>:null;
  return {control,blocked,id:enabled&&!blocked?selected||'':'',reload:store.reload};
}

export function AssignWork({thread,initial,close,done,lockedProject}:{
  thread:string;initial?:string;close:()=>void;done:()=>void;lockedProject?:string;
}){
  const store=useWorkspaceProjects(),prev=store.index.assignments[thread]||'';
  const [value,choose]=useState(lockedProject||initial||prev),[saving,setSaving]=useState(false);
  async function save(){
    if(saving||value===prev)return;
    const assignments={...store.index.assignments};
    if(value)assignments[thread]=value;else delete assignments[thread];
    setSaving(true);
    try{if(await store.update({...store.index,assignments}))done();}
    finally{setSaving(false);}
  }
  return <WorkDialog title={uiText("调整整段会话的归属")} caption={uiText("个人项目")} locked={saving} close={close}>
    <p>{uiText("归入项目后，整段会话会列在该项目的工作清单里。只想保留一部分时，请返回并使用「整理到项目」。")}</p>
    <label>{uiText("归入项目") + " "}<select aria-label={uiText("整段会话归入项目")} disabled={saving||!!lockedProject} value={value} onChange={e=>choose(e.target.value)}>
      <option value="">{uiText("暂不归入项目")}</option>
      {store.index.projects.filter(p=>!p.archived||p.id===prev).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
    </select></label>
    <p>{uiText("更换项目可能使原项目里的选段和按题收纳暂时不可见。后续检索按新的权限和范围执行。已读内容仍在原会话内，如需完全分开，请另开会话。")}</p>
    {store.error&&<p role="alert">{store.error} <button onClick={()=>void store.reload()}>{uiText("重新读取项目")}</button></p>}
    {!store.index.projects.length&&<a href="/workspace/projects">{uiText("先创建个人项目")}</a>}
    <div className="wk-actions"><button className="wk-primary" disabled={!store.ready||store.saving||saving||!!store.error||value===prev} onClick={()=>void save()}>{uiText("确认归属")}</button></div>
  </WorkDialog>;
}

export function CurrentWorkProject({thread,known,exclude,locked=false}:{
  thread:string;known?:string|null;exclude?:boolean;locked?:boolean;
}){
  const store=useWorkspaceProjects(),[open,setOpen]=useState(false);
  const checked=useRef('');
  const assigned=store.index.assignments[thread]||'';
  useEffect(()=>{
    if(!store.ready||known===undefined||assigned===(known||''))return;
    const key=JSON.stringify([thread,known,assigned]);
    if(key!==checked.current){checked.current=key;void store.reload();}
  },[thread,known,assigned,store.ready]);
  const project=store.index.projects.find(p=>p.id===assigned);
  return <div className="wk wk-current">
    {project&&<a href={workUrl(project.id)}><FolderOpen size={15}/>{project.name}{" " + uiText("· 项目脉络") + " "}<ArrowRight size={14}/></a>}
    {project?.archived&&<small>{uiText("该项目已归档，只能查阅")}</small>}
    {!locked&&!project?.archived&&<button type="button" disabled={!store.ready} onClick={()=>setOpen(true)}>{project?uiText("调整归属"):uiText("归入个人项目")}</button>}
    {project&&exclude&&<small>{uiText("本会话不查项目历史选段")}</small>}
    {open&&<AssignWork thread={thread} close={()=>setOpen(false)} done={()=>setOpen(false)}/>}
  </div>;
}
