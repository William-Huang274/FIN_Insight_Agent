import { uiText, displayLocale } from '../i18n/locale';
import {useEffect, useRef, useState} from 'react';
import {CornerDownLeft} from 'lucide-react';
import {conversationRequest as request} from '../api/conversationRequest';
import './run-directions.css';

export type Direction = {run_id:string; id:string; text:string; created_at:string; received_at:string|null};

function merge(stored:Direction[], recent:Direction[]) {
  const all = new Map(stored.map(d=>[d.id,d]));
  for(const d of recent) if(!all.get(d.id)?.received_at) all.set(d.id,d);
  return Array.from(all.values()).sort((a,b)=>a.created_at.localeCompare(b.created_at));
}

export function useRunDirections(thread:string, run:string|undefined, saved:Direction[]|undefined|null) {
  const [local,update] = useState<{thread:string; items:Direction[]}>({thread:'',items:[]});
  const items=merge(saved||[],local.thread===thread?local.items:[]);
  const pending=items.some(d=>d.run_id===run&&!d.received_at);
  const remember=(rows:Direction[])=>update(old=>({thread,items:merge(old.thread===thread?old.items:[],rows)}));
  useEffect(()=>{
    if(!thread||!run||!pending)return;
    let disposed=false;
    let timer:number;
    async function check(){
      if(disposed)return;
      if(!document.hidden){
        try{
          const rows=await request<Direction[]>('/'+thread+'/runs/'+run+'/directions');
          if(!disposed)remember(rows);
        }catch{/* Keep the unconfirmed receipt until an authoritative read. */}
      }
      if(!disposed)timer=window.setTimeout(check,4000);
    }
    timer=window.setTimeout(check,2000);
    return ()=>{disposed=true;window.clearTimeout(timer)};
  },[thread,run,pending]);
  return {items,remember,enabled:Array.isArray(saved)};
}

export function SendDirection({thread,run,text,accepted,error,blocked}:{
  thread:string;run:string;text:string;accepted:(d:Direction)=>void;error:(message:string)=>void;blocked:boolean;
}) {
  const [busy,setBusy]=useState(false);
  const intent=useRef<{text:string;id:string}|null>(null);
  async function submit(){
    if(busy||blocked||!text.trim())return;
    if(text.trim().length>1000){error(uiText("中途补充最多 1000 字，请精简后再发。"));return;}
    if(intent.current?.text!==text.trim())intent.current={text:text.trim(),id:crypto.randomUUID()};
    setBusy(true);
    error('');
    try{
      const d=await request<Direction>('/'+thread+'/runs/'+run+'/directions',intent.current);
      intent.current=null;
      accepted(d);
    }catch(e){error((e as Error).message||uiText("尚未确认收到，请核对本轮记录。"));}
    finally{setBusy(false);}
  }
  return <button className="fs-primary send-direction" type="button" onClick={submit}
    disabled={busy||blocked||!text.trim()} title={uiText("仅发送文字，下一步读取。已发出的请求和工具不会中断。")}>
    <CornerDownLeft size={15}/>{busy?uiText("提交中"):uiText("补充指令")}
  </button>
}

export function DirectionNotes({rows,active,follow}:{rows:Direction[];active:boolean;follow:(note:string)=>void}){
  if(!rows.length)return null;
  return <aside className="direction-notes" aria-label={uiText("本轮补充")} aria-live="polite">
    {rows.map(row=><div key={row.id}>
      <small>{uiText("我补充了 ·") + " "}<time dateTime={row.created_at}>{new Date(row.created_at).toLocaleTimeString(displayLocale,{hour:'2-digit',minute:'2-digit'})}</time></small>
      <p>{row.text}</p>
      <small>{row.received_at?uiText("模型已带着这条补充返回响应"):active?uiText("已保存，等待模型下一步读取"):uiText("本轮结束，未确认模型读到这条补充")}</small>
      {!active&&!row.received_at&&<button type="button" onClick={()=>follow(row.text)}>{uiText("带到下一轮")}</button>}
    </div>)}
  </aside>
}
