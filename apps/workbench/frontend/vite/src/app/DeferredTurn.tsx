import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState,type ReactNode} from 'react';
import {conversationRequest} from '../api/conversationRequest';
import type {Event} from '../api/reportSessions';
import type {Message} from './conversationTurns';

export type ConversationIndex={view?:string;snapshot?:string;deferred_turns?:number[];deferred_runs?:string[]};
type Slice=ConversationIndex & {thread_id:string;checkpoint_id?:string;messages:Message[];events:Event[]};

// The parent keys this component by snapshot and turn. Never carry a slice
// across checkpoints, even when both questions have identical wording.
export function DeferredTurn({thread,snapshot,checkpoint,index,run,expected,refresh,children}:{
  thread:string;snapshot:string;checkpoint?:string;index?:number;run?:string;expected:Message[];refresh:()=>void;
  children:(messages:Message[],events:Event[])=>ReactNode;
}){
  const [page,set]=useState<Slice>(),[error,fail]=useState(''),[attempt,retry]=useState(0);
  const latest=useRef({expected,refresh});latest.current={expected,refresh};
  useEffect(()=>{
    let current=true;
    const query=new URLSearchParams(run?{view:'run',run_id:run,snapshot}:{view:'turn',turn_index:String(index),snapshot});
    void conversationRequest<Slice>('/'+encodeURIComponent(thread)+'?'+query).then(value=>{
      if(!current)return;
      const rows=latest.current.expected;
      if(value.thread_id!==thread||value.snapshot!==snapshot||value.view!==(run?'run':'turn')||
        value.checkpoint_id!==checkpoint||!Array.isArray(value.events)||!Array.isArray(value.messages)||
        (run&&value.events.some(e=>e.run_id!==run))||value.messages.length!==rows.length||value.messages.some((m,i)=>m.turn_index!==index||m.deferred||
          m.id!==rows[i].id||m.role!==rows[i].role||!!m.final_answer!==!!rows[i].final_answer||
          typeof m.content!=='string'||(m.role==='user'&&m.content!==rows[i].content)))
        throw Error(uiText("无法核对这一轮的版本，请重新读取。"));
      set(value);
    }).catch(e=>{
      if(!current)return;
      if([401,403,404,409,503].includes(e.status))latest.current.refresh();
      fail(e.status===409?uiText("会话已更新，正在核对最新版本。"):e.message||uiText("本轮暂时无法读取。"));
    });
    return ()=>{current=false;};
  },[thread,snapshot,checkpoint,index,run,attempt]);
  if(page)return <>{children(page.messages,page.events)}</>;
  if(error)return <p role="alert">{error} <button onClick={()=>{fail('');latest.current.refresh();retry(a=>a+1);}}>{uiText("重新读取")}</button></p>;
  return <p role="status">{run?uiText("正在读取这次活动…"):(uiText("正在读取第") + " ")+index+(" " + uiText("轮正文与活动…"))}</p>;
}
