import { uiText } from '../i18n/locale';
import {useState} from 'react';
import {projectUrl} from './ProjectNavigation';
import type {WorkspaceProject} from './workspaceProjects';
import './review-draft.css';

export default function ReviewDraft({question,onChange,projects,initialProject}:{
  question:string;onChange:(s:string)=>void;projects:WorkspaceProject[];initialProject:string;
}){
  const [project,setProject]=useState(initialProject),[busy,setBusy]=useState(false);
  const [saved,setSaved]=useState(''),[error,setError]=useState('');
  async function save(){
    if(!project||!question.trim()||busy)return;
    setBusy(true);setError('');setSaved('');
    const filename=(uiText("研究问题") + " ")+new Date().toISOString().replace(/[:.]/g,'-')+'.txt';
    try{
      const r=await fetch('/api/v1/projects/'+encodeURIComponent(project)+'/documents',{
        method:'POST',headers:{'X-Workbench-Request':'1','X-File-Name':encodeURIComponent(filename),
          'Content-Type':'text/plain;charset=utf-8'},body:question.trim()
      });
      if(!r.ok)throw new Error();
      setSaved(project);
    }catch{setError(uiText("未能确认保存结果，请先检查项目资料。"));}
    finally{setBusy(false);}
  }
  return <section className="fin-draft">
    <small>{uiText("RESEARCH　/　本地副本")}</small><h1>{uiText("准备研究问题")}</h1>
    <p>{uiText("在这里补充研究期间、核对口径和想追问的细节。保存后可在项目资料中继续查阅。")}</p>
    <label htmlFor="new-research-question">{uiText("研究问题与资料线索")}</label>
    <textarea id="new-research-question" rows={9} value={question} disabled={busy} maxLength={16000} onChange={e=>{onChange(e.target.value);setSaved('');}}/>
    <label htmlFor="draft-project">{uiText("保存到个人项目")}</label>
    <select id="draft-project" disabled={busy} value={project} onChange={e=>{setProject(e.target.value);setSaved('');}}>
      <option value="">{uiText("选择项目")}</option>{projects.filter(p=>!p.archived).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
    <div><button disabled={busy||!question.trim()||!project||!!saved} onClick={save}>{busy?uiText("保存中…"):uiText("保存为项目文件")}</button>
      <a href="/workspace/markets">{uiText("市场行情")}</a><a href="/workspace/assets?view=library">{uiText("查阅原文")}</a></div>
    {saved&&<p role="status">{uiText("已保存。")}<a href={projectUrl(saved,'files')}>{uiText("查看项目资料 →")}</a></p>}
    {error&&<p role="alert">{error}</p>}
    <p>{uiText("这里只保存问题文本和其中的来源编号。副本没有连接正式任务或模型，不会产生研究费用。")}</p>
  </section>;
}
