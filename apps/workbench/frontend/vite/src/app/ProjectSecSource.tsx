import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {ProjectAssetHistory} from './ProjectAssetHistory';

type Version={access_status:string;version:string;ticker:string;cik:string;status:string;company_name?:string;requested_at:string;captured_at?:string;failure_code?:string};
type Concept={taxonomy:string;tag:string;label:string};
type Observation={val:string;unit:string;start?:string;end:string;filed:string;accn:string;form:string;locator:{observation_index:number}};
type Rows={items:Observation[];total:number;next_offset:number|null;notice?:string};
async function json(response:Response){const body=await response.json();if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:uiText("数据操作失败"));return body;}

export function ProjectSecSource({projectId,onResearch,navigate}:{projectId:string;onResearch:(version:string)=>void;navigate?:(view:string,id?:string)=>void}){
  const base=`/api/v1/projects/${projectId}/sec`;
  const [ticker,setTicker]=useState('');const [cik,setCik]=useState('');
  const [versions,setVersions]=useState<Version[]>([]);const [version,setVersion]=useState('');
  const [concepts,setConcepts]=useState<Concept[]>([]);const [concept,setConcept]=useState('');
  const [asOf,setAsOf]=useState('');const [rows,setRows]=useState<Rows|null>(null);
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [notice,setNotice]=useState('');
  const [history,setHistory]=useState('');
  const load=async()=>{setVersions((await json(await fetch(base))).items);setVersion('');setConcepts([]);setRows(null);};
  useEffect(()=>{let active=true;void fetch(base).then(json).then(r=>{if(active)setVersions(r.items);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[base]);
  const readVersion=async(id:string,propagate=false)=>{setBusy(true);setError('');setVersion(id);setConcept('');setRows(null);setConcepts([]);
    try{const data=await json(await fetch(`${base}/${id}`));setConcepts(data.concepts);}catch(e){setVersion('');setError((e as Error).message);if(propagate)throw e;}finally{setBusy(false);}};
  const query=async(offset=0)=>{if(!concept)return;setBusy(true);setError('');
    const [taxonomy,tag]=JSON.parse(concept);const params=new URLSearchParams({taxonomy,tag,offset:String(offset)});if(asOf)params.set('as_of',asOf);
    try{setRows(await json(await fetch(`${base}/${version}?${params}`)));}catch(e){setRows(null);setError((e as Error).message);}finally{setBusy(false);}};
  return <section className="fs-project-sec" aria-label={uiText("SEC结构化数据")}><h2>{uiText("SEC 结构化披露")}</h2>
    <p>{uiText("连接公司公开披露，手动同步为项目内独立版本。可浏览原始指标、期间和单位；选定版本可用于新研究，目前映射收入、营业利润及营业利润率，限定支持的美元口径。")}</p>
    <form className="fs-sec-fields" onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');setNotice('');
      try{const saved=await json(await fetch(base,{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify({version:crypto.randomUUID(),ticker:ticker.trim().toUpperCase(),cik:cik.trim().padStart(10,'0')})}));
        setNotice(saved.status==='complete'?uiText("已保存新的数据版本。请选择版本和指标查看。"):uiText("同步未完成：{0}。已有版本保留。", saved.failure_code||saved.status));await load();
      }catch(err){setError((err as Error).message+(" " + uiText("未自动重试，请先重新载入版本确认。")));}finally{setBusy(false);}
    }}><label>{uiText("股票代码")}<input aria-label={uiText("SEC股票代码")} required maxLength={10} value={ticker} placeholder={uiText("例如 MSFT")} onChange={e=>setTicker(e.target.value)}/></label>
      <label>SEC CIK<input aria-label="SEC CIK" required pattern="[0-9]{1,10}" maxLength={10} value={cik} placeholder={uiText("例如 789019")} onChange={e=>setCik(e.target.value)}/></label>
      <button disabled={busy}>{uiText("连接并保存新版本")}</button></form>
    <button disabled={busy} onClick={()=>{setBusy(true);setError('');void load().catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>{uiText("重新载入数据版本")}</button>
    {busy&&<p role="status">{uiText("正在处理数据…")}</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
    <ul>{versions.map(v=><li key={v.version}><strong>{v.ticker} · {v.company_name||v.cik}</strong>{' '}
      {v.access_status==='revoked'?uiText("已撤销使用"):v.status==='complete'?uiText("已保存"):v.status==='failed'?uiText("同步失败（{0}）", v.failure_code):uiText("处理中或已中断，请重新载入确认")} · {new Date(v.captured_at||v.requested_at).toLocaleString()}{' '}
      {v.status==='complete'&&v.access_status==='active'&&<button disabled={busy} onClick={()=>void readVersion(v.version)}>{uiText("查看数据版本")}</button>}
      <button disabled={busy} onClick={()=>setHistory(v.version)}>{uiText("数据版本差异与关联成果")}</button>
      <button disabled={busy} onClick={async()=>{setBusy(true);setError('');setVersion('');setConcepts([]);setRows(null);setHistory('');
        try{await json(await fetch(`/api/v1/projects/${projectId}/assets/sec/${v.version}/access`,{method:'PUT',headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify({revoked:v.access_status==='active'})}));await load();setNotice(v.access_status==='active'?uiText("已撤销此版本使用，任务财务副本也将拒绝新读取。原件与历史报告保留。"):uiText("已恢复此版本使用，不会自动重启任务。"));}catch(e){setError((e as Error).message);}finally{setBusy(false);}
      }}>{v.access_status==='active'?uiText("撤销数据版本使用"):uiText("恢复数据版本使用")}</button></li>)}</ul>
    {!versions.length&&<p>{uiText("暂无已连接数据。")}</p>}
    {history&&<ProjectAssetHistory key={history} projectId={projectId} kind="sec" asset={history} onClose={()=>setHistory('')} onChanged={load} navigate={navigate} onSelect={id=>readVersion(id,true)}/>}
    {version&&!!concepts.length&&<><p>{uiText("当前版本：")}{version}</p><div className="fs-sec-fields">
      <label>{uiText("原始指标")}<select aria-label={uiText("SEC原始指标")} disabled={busy} value={concept} onChange={e=>{setConcept(e.target.value);setRows(null);}}><option value="">{uiText("请选择指标")}</option>{concepts.map(c=><option key={`${c.taxonomy}:${c.tag}`} value={JSON.stringify([c.taxonomy,c.tag])}>{c.label} · {c.taxonomy}:{c.tag}</option>)}</select></label>
      <label>{uiText("披露日期不晚于")}<input aria-label={uiText("SEC披露截止日期")} type="date" value={asOf} onChange={e=>{setAsOf(e.target.value);setRows(null);}}/></label>
      <button disabled={busy||!concept} onClick={()=>void query()}>{uiText("查询已保存指标")}</button></div>
      <p><a href={`${base}/${version}/download/sec_companyfacts`}>{uiText("下载指标原件")}</a>{' · '}<a href={`${base}/${version}/download/sec_submissions`}>{uiText("下载披露记录原件")}</a></p><button disabled={busy} onClick={()=>onResearch(version)}>{uiText("用此数据版本准备研究")}</button><p>{uiText("新研究保存独立原件和指标副本。未映射标签、缺失申报身份和冲突会保留原因，不代表公司未披露。")}</p></>}
    {rows&&<><p>{rows.notice}</p><p>{uiText("共") + " "}{rows.total}{" " + uiText("条原始观测，当前显示") + " "}{rows.items.length}{" " + uiText("条。多个披露版本分别保留。")}</p><div className="fs-sec-table"><table><thead><tr><th>{uiText("期间")}</th><th>{uiText("原值")}</th><th>{uiText("单位")}</th><th>{uiText("披露日期")}</th><th>{uiText("表单 / 申报号")}</th></tr></thead><tbody>{rows.items.map((r,i)=><tr key={i}><td>{r.start?(uiText("{0} 至", r.start) + " "):(uiText("时点") + " ")}{r.end}</td><td>{r.val}</td><td>{r.unit}</td><td>{r.filed}</td><td>{r.form}<br/>{r.accn}</td></tr>)}</tbody></table></div>
      {rows.next_offset!==null&&<button disabled={busy} onClick={()=>void query(rows.next_offset!)}>{uiText("查看下一页")}</button>}</>}
  </section>;
}
