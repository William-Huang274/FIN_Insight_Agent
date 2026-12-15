import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {assetRequest} from '../api/assetWorkspace';
import {sessionsApi} from '../api/reportSessions';
import {failure,kindName,type WorkOrigin,type WorkRecord} from '../api/projectWork';
import {useWorkspaceProjects} from './workspaceProjects';
import {WorkDialog} from './WorkDialog';
import {AssignWork} from './WorkProjectChoice';

export type ChatSummary={thread_id:string;title:string;status:string;harness?:string;personal_project_id?:string|null;asset_project_id?:string|null};
export async function listChats(active:()=>boolean,onPage:(items:ChatSummary[])=>void){
  const seen=new Set<string>();
  for(let offset=0;active();offset+=100){
    const page=await assetRequest<ChatSummary[]>('conversations?offset='+offset+'&limit=100');
    if(!active())return;
    const fresh=page.filter(r=>!seen.has(r.thread_id));
    for(const r of fresh)seen.add(r.thread_id);
    onPage(fresh);
    if(page.length<100)return;
    if(!fresh.length)throw Error(uiText("对话目录未继续翻页，早期对话可能尚未列出。"));
  }
}
type Row=WorkRecord&{personal_project_id?:string|null;asset_project_id?:string|null};
export function WorkPicker({project,assigned,close,select,assignedWork}:{
  project:string;assigned:WorkRecord[];close:()=>void;select:(r:WorkOrigin)=>void;assignedWork:()=>void;
}){
  const store=useWorkspaceProjects();
  const [chats,setChats]=useState<Row[]>([]),[studies,setStudies]=useState<Row[]>([]);
  const [query,find]=useState(''),[limit,more]=useState(30),[assign,setAssign]=useState('');
  const [pending,wait]=useState(true),[errors,warn]=useState<string[]>([]);
  useEffect(()=>{
    let active=true;
    const failed=(e:unknown)=>{if(active)warn(old=>[...old,failure(e)]);};
    void Promise.all([
      listChats(()=>active,items=>setChats(old=>[...old,...items.filter(r=>r.harness!=='hermes').map(r=>({...r,kind:'conversation' as const}))])).catch(failed),
      sessionsApi.list(rows=>{if(active)setStudies(rows.filter(r=>!r.business_task_id).map(r=>({...r,kind:'research' as const,has_report:!!r.has_report})));}).catch(failed),
    ]).finally(()=>{if(active)wait(false);});
    return ()=>{active=false;};
  },[]);
  const owner=(r:Row)=>store.index.assignments[r.thread_id]||r.personal_project_id||r.asset_project_id||'';
  const byId=new Map<string,Row>();
  const candidates:Row[]=[...chats,...studies,...assigned];
  for(const row of candidates){
    if([store.index.assignments[row.thread_id],row.personal_project_id,row.asset_project_id].some(p=>p&&p!==project))continue;
    byId.set(row.thread_id,row);
  }
  const rows=[...byId.values()].filter(r=>[kindName(r.kind),r.title,r.question,r.thread_id].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  if(assign)return <AssignWork thread={assign} lockedProject={project} close={()=>setAssign('')} done={assignedWork}/>;
  return <WorkDialog title={uiText("从已有会话整理")} caption={uiText("本人的对话和研究")} close={close}>
    <p>{uiText("可以保留一段判断、整份对话或报告的当前版本。未归属的会话也可以整体归入本项目。其他项目和团队共享记录不会在这里复制。")}</p>
    <input className="wk-input" type="search" aria-label={uiText("搜索已有会话")} placeholder={uiText("搜索标题、问题或编号")} value={query} onChange={e=>{find(e.target.value);more(30);}}/>
    {errors.map((e,i)=><p role="alert" key={i}>{uiText("部分目录未读完。")}{e}</p>)}
    <p role="status">{pending?uiText("正在读取会话…"):(uiText("找到") + " ")+rows.length+(" " + uiText("条会话"))}</p>
    {rows.slice(0,limit).map(r=><div className="wk-row" key={r.thread_id}>
      <small>{kindName(r.kind)} · {owner(r)||assigned.some(a=>a.thread_id===r.thread_id)?uiText("本项目"):uiText("未归属")} · {r.thread_id.slice(-8)}</small>
      <strong>{r.title||r.question||uiText("未命名工作")}</strong>
      <div className="wk-actions">
        <button onClick={()=>select({thread_id:r.thread_id,title:r.title,kind:r.kind,checkpoint_id:r.checkpoint_id,part:r.has_report?'report':'dialogue'})}>{uiText("整理整份或选段")}</button>
        {!owner(r)&&!assigned.some(a=>a.thread_id===r.thread_id)&&<button onClick={()=>setAssign(r.thread_id)}>{uiText("将整段归入本项目")}</button>}
      </div>
    </div>)}
    {limit<rows.length&&<button onClick={()=>more(n=>n+30)}>{uiText("查看更多会话")}</button>}
  </WorkDialog>;
}
