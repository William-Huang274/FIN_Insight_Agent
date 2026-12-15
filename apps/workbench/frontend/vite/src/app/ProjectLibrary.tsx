import { uiText } from '../i18n/locale';
import {IntakeStatus} from './IntakeStatus'
import { useEffect, useState } from 'react';
import { ReadableCopy } from './ResearchMarkdown';
import type { Session } from '../api/reportSessions';
import './project-library.css';
import {ProjectSecSource} from './ProjectSecSource';
import {ProjectAssetHistory} from './ProjectAssetHistory';
import {ProjectStorageUsage} from './ProjectStorageUsage';

type Document = {access_status:string;document_id:string;name:string;bytes:number;text_status:string;excerpt:string;sections:number;created_at:string;version_info:{sequence:number;family:string};project_origin?:{research_origin?:{thread_id:string;report_version:number;phase:string;reason:string}}};
type Detail = {name:string;sections:{heading:string;text:string;page:number|null;needs_vision:boolean}[]};
async function readJson(response:Response) {
  const body=await response.json();
  if(!response.ok) throw new Error(typeof body.detail==='string'?body.detail:uiText("资料操作失败"));
  return body;
}

export function ProjectLibrary({project, sessions, navigate, onResearch}:{project:{id:string;name:string};sessions:Session[];navigate:(view:string,id?:string)=>void;onResearch:(documents:{document_id:string;name:string}[],secVersion?:string)=>void}) {
  const base=`/api/v1/projects/${project.id}/documents`;
  const [uploading,setUploading]=useState(false);
  const [query,setQuery]=useState(''); const [items,setItems]=useState<Document[]>([]);
  const [detail,setDetail]=useState<Detail|null>(null); const [error,setError]=useState('');
  const [busy,setBusy]=useState(true); const [notice,setNotice]=useState('');
  const [selected,setSelected]=useState<Document[]>([]);
  const [history,setHistory]=useState('');
  const [offset,setOffset]=useState(0),[next,setNext]=useState<number|null>(null),[total,setTotal]=useState(0),[storageRevision,setStorageRevision]=useState(0);
  const load=async(page=offset)=>{const result=await readJson(await fetch(`${base}?query=${encodeURIComponent(query)}&offset=${page}&limit=30`));setOffset(page);setNext(result.next_offset);setTotal(result.total);setStorageRevision(v=>v+1);setItems(result.items);setSelected(old=>old.filter(d=>!result.items.some((r:Document)=>r.document_id===d.document_id&&r.access_status!=='active')));setDetail(null);};
  useEffect(()=>{void load().catch(e=>setError(e.message)).finally(()=>setBusy(false));},[base]);
  const changeAccess=async(item:Document)=>{setBusy(true);setError('');setDetail(null);setHistory('');
    try{await readJson(await fetch(`/api/v1/projects/${project.id}/assets/document/${encodeURIComponent(item.document_id)}/access`,{method:'PUT',headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify({revoked:item.access_status==='active'})}));await load();setNotice(item.access_status==='active'?uiText("已撤销使用。新读取和依赖此资料的模型请求将被阻止；原件与历史报告保留。"):uiText("已恢复使用；不会自动重启任务。"));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  const search=async()=>{setBusy(true);setError('');try{await load(0);}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  return <section className="fs-page fs-project-library"><span className="fs-kicker">{uiText("项目资料")}</span><h1>{project.name}</h1>
    <p>{uiText("项目和资料保存在当前工作台服务。可按文件名或已解析正文查找；上传内容及研究成果仍需核验。历史报告版本分别保留，请明确选择本次需要的版本。")}</p>
    <div className="fs-project-upload"><label>{uiText("添加项目资料")}<input aria-label={uiText("添加项目资料")} type="file" disabled={busy} accept=".pdf,.docx,.txt,.md,.csv,.html,.htm,.png,.jpg,.jpeg,.webp" onChange={async e=>{
      const file=e.target.files?.[0]; e.target.value=''; if(!file)return;setUploading(true);setBusy(true);setError('');setNotice('');
      try{await readJson(await fetch(base,{method:'POST',headers:{'X-Workbench-Request':'1','X-File-Name':encodeURIComponent(file.name)},body:file}));
        setQuery('');const result=await readJson(await fetch(`${base}?limit=30`));setOffset(0);setNext(result.next_offset);setTotal(result.total);setStorageRevision(v=>v+1);setItems(result.items);setNotice(uiText("{0} 已保存到项目。", file.name));
      }catch(err){setError((err as Error).message+(" " + uiText("未自动重试，请先重新载入资料列表确认。")));}finally{setUploading(false);setBusy(false);}
    }}/></label><small>{uiText("单个文件最多20 MiB。项目容量与单次研究选择分开管理；图片与扫描页暂不提供正文查找。")}</small></div>
    <IntakeStatus key={project.id} project={project.id} uploading={uploading} revision={storageRevision}/>
    <ProjectStorageUsage project={project.id} revision={storageRevision}/><form className="fs-search" onSubmit={e=>{e.preventDefault();void search();}}><input aria-label={uiText("查找项目资料")} placeholder={uiText("输入文件名或正文关键词…")} value={query} maxLength={200} onChange={e=>setQuery(e.target.value)}/><button disabled={busy}>{uiText("查找")}</button></form>
    <button disabled={busy} onClick={()=>void search()}>{uiText("重新载入资料")}</button>
    {notice&&<p role="status">{notice}</p>}{busy&&<p role="status">{uiText("正在处理资料…")}</p>}{error&&<p role="alert">{error}</p>}
    <p>{uiText("已选") + " "}{selected.length}{" " + uiText("份资料。开始研究时保存独立副本，后续项目修改不会自动改变该次研究输入；撤销使用仍会限制任务副本。")}</p>
    {!!selected.length&&<ul>{selected.map(d=><li key={d.document_id}>{d.name} · v{d.version_info?.sequence||1} · {d.document_id}</li>)}</ul>}
    <button disabled={busy||!selected.length} onClick={()=>onResearch(selected)}>{uiText("用所选资料准备研究")}</button>
    {!!selected.length&&<button disabled={busy} onClick={()=>setSelected([])}>{uiText("清空资料选择")}</button>}
    <nav className="project-pages" aria-label={uiText("项目资料分页")}><button disabled={busy||offset===0} onClick={()=>{setBusy(true);void load(Math.max(0,offset-30)).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>{uiText("上一页")}</button><span>{uiText("共") + " "}{total}{" " + uiText("个版本 · 第") + " "}{Math.floor(offset/30)+1}{" " + uiText("页")}</span><button disabled={busy||next===null} onClick={()=>{setBusy(true);void load(next!).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>{uiText("下一页")}</button></nav><div className="fs-project-documents">{items.map(item=><article key={item.document_id}><label><input type="checkbox" aria-label={uiText("选择资料 {0}", item.name)} disabled={busy||item.access_status!=='active'} checked={selected.some(d=>d.document_id===item.document_id)} onChange={e=>setSelected(old=>e.target.checked?[...old,item]:old.filter(d=>d.document_id!==item.document_id))}/>{uiText("用于研究")}</label><h2>{item.name}</h2><small>{item.access_status==='dependency_unavailable'?uiText("原始依据使用受限"):item.access_status!=='active'?uiText("已撤销使用"):item.text_status==='searchable'?uiText("正文可查找"):uiText("含需识别的图片或扫描页")} · {item.project_origin?.research_origin?uiText("研究成果，须核对原始依据"):uiText("用户提供，待核验")}</small><p>{item.excerpt}</p>
      {item.project_origin?.research_origin?.thread_id.startsWith('archive:')?<p>{uiText("历史研究副本 ·") + " "}{item.project_origin.research_origin.reason}</p>:
        <>{item.project_origin?.research_origin&&<div><p>{uiText("研究成果 v")}{item.project_origin.research_origin.report_version} · {['human_completed','human_reviewed_not_released'].includes(item.project_origin.research_origin.phase)?uiText("用户已确认，仍须核对原始依据"):uiText("研究草稿，待审阅")}；{item.project_origin.research_origin.reason}</p><button disabled={busy} onClick={()=>navigate('report',item.project_origin!.research_origin!.thread_id)}>{uiText("打开原研究与修改记录")}</button></div>}</>}
      <button disabled={busy||item.access_status!=='active'} onClick={async()=>{setBusy(true);setError('');try{setDetail(await readJson(await fetch(`${base}/${encodeURIComponent(item.document_id)}`)));}catch(e){setError((e as Error).message);}finally{setBusy(false);}}}>{uiText("阅读已保存正文")}</button>{' '}
      {item.access_status==='active'&&<a href={`${base}/${encodeURIComponent(item.document_id)}/download`}>{uiText("下载原文件")}</a>}
      <p>{uiText("资料 v")}{item.version_info?.sequence||1}{" " + uiText("· 保存于") + " "}{new Date(item.created_at).toLocaleString()}</p>
      <button disabled={busy} onClick={()=>setHistory(item.document_id)}>{uiText("版本、差异与关联成果")}</button>
      <button disabled={busy||item.access_status==='dependency_unavailable'} onClick={()=>void changeAccess(item)}>{item.access_status==='active'?uiText("撤销使用"):uiText("恢复使用")}</button>
    </article>)}</div>{!busy&&!items.length&&<p>{uiText("暂无符合条件的资料。可上传文件或更换关键词。")}</p>}
    {detail&&<section className="fs-project-document-reader" aria-label={uiText("项目资料正文")}><button onClick={()=>setDetail(null)}>{uiText("收起正文")}</button><h2>{detail.name}</h2>{detail.sections.map((s,i)=><section key={i}><h3>{s.heading}</h3><ReadableCopy text={s.text||uiText("此页需要图像识别，尚无可查找正文。")}/></section>)}</section>}
    {history&&<ProjectAssetHistory key={history} projectId={project.id} kind="document" asset={history} onClose={()=>setHistory('')} onChanged={()=>load()} navigate={navigate} onSelect={async id=>{
      setBusy(true);setError('');try{const result=await readJson(await fetch(`/api/v1/projects/${project.id}/assets/document/${encodeURIComponent(id)}/history`));const chosen=result.items.find((d:Document)=>d.document_id===id&&d.access_status==='active');if(!chosen)throw new Error(uiText("该版本当前不可用，请重新载入。"));setSelected(old=>[...old.filter(d=>d.version_info.family!==chosen.version_info.family),chosen]);}finally{setBusy(false);}
    }}/>}
    <ProjectSecSource key={project.id} projectId={project.id} navigate={navigate} onResearch={version=>onResearch([],version)}/>
    <h2>{uiText("项目内的研究与成果")}</h2><p>{uiText("所选资料会进入新研究的资料工具，Agent 按需读取；来源绑定不代表内容已核验。已有研究及报告保持原有权限和版本。")}</p>
    <div className="fs-research-list">{sessions.map(s=><button key={s.thread_id} onClick={()=>navigate('graph',s.thread_id)}>{s.title||uiText("未命名研究")}</button>)}</div>{!sessions.length&&<p>{uiText("可在“管理项目”中归入已有研究。")}</p>}
  </section>;
}
