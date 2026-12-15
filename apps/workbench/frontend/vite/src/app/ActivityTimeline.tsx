import { uiText, displayLocale } from '../i18n/locale';
import {Bot,CheckCircle2,ChevronRight,CircleDashed,Clock3,LoaderCircle,TriangleAlert,Wrench} from 'lucide-react';
import type {Event} from '../api/reportSessions';
import {activityState,failed,type Activity} from './researchActivity';

import {useEffect,useState} from 'react';

export function SinceRequest({at}:{at?:string}){
  const start=Date.parse(at||'');
  const [now,setNow]=useState(Date.now);
  useEffect(()=>{
    if(!Number.isFinite(start))return;
    const timer=window.setInterval(()=>setNow(Date.now()),5000);
    return ()=>window.clearInterval(timer);
  },[start]);
  if(!Number.isFinite(start)||now<start)return null;
  const seconds=Math.floor((now-start)/1000);
  return <small aria-live="off">{" " + uiText("· 距发起") + " "}{seconds>=60?Math.floor(seconds/60)+(" " + uiText("分") + " "):''}{seconds%60}{" " + uiText("秒")}</small>;
}
type Labels={node:(name:string)=>string;tool:(name:string)=>string};
function name(row:Activity,{node,tool}:Labels){
  const e=row.last;
  if(e.kind==='tool')return tool(e.tool||row.first.tool||'');
  if(e.kind==='model')return e.model||row.first.model||uiText("调用研究模型");
  return node(e.actor);
}
function time(value?:string){
  return value&&Number.isFinite(Date.parse(value))?new Date(value).toLocaleTimeString(displayLocale,{hour12:false}):'';
}
export function CurrentActivity({rows,last,live,connected,labels,latest}:{rows:Activity[];last?:Event;live:boolean;connected:boolean;labels:Labels;latest?:string}){
  const pending=live?rows.filter(r=>r.pending&&r.first.call_id):[];
  const recent=last&&rows.find(r=>r.last===last);
  return <div className="pr-now" role="status">
    <div>{live?<LoaderCircle className="rs-spin" size={18}/>:<Clock3 size={18}/>}
      <strong>{pending.length?uiText("已发起，等待返回")+(pending.length>1?' · '+pending.length+(" " + uiText("项")):''):live?uiText("最近动态"):uiText("最后记录")}</strong>
      <small>{live?connected?uiText("实时接收中"):uiText("定时同步中，正在连接实时更新"):last?uiText("本次运行已结束"):uiText("暂无运行动态")}</small>
    </div>
    {pending.map((r,i)=><p key={i}><b>{labels.node(r.first.actor)}</b> · {name(r,labels)} <time>{time(r.first.recorded_at)}</time><SinceRequest at={r.first.recorded_at}/></p>)}
    {!pending.length&&<p>{recent?<>
      {name(recent,labels)} · {latest||(recent.last.kind==='stage'||recent.last.kind==='task'?recent.last.objective?.slice(0,100)||activityState(recent,live):activityState(recent,live))} <time>{time(last?.recorded_at)}</time>
    </>:live?uiText("等待第一条公开动作。你可以离开此页，稍后从“我的研究”回来。"):uiText("本次没有可显示的公开动作。")}</p>}
  </div>;
}
export function CallActivity({row,live,labels}:{row:Activity;live:boolean;labels:Labels}){
  const e=row.last,waiting=live&&row.pending&&!!e.call_id;
  const Icon=e.kind==='tool'?Wrench:Bot;
  const State=failed(e)?TriangleAlert:waiting?LoaderCircle:e.event==='outcome'&&e.status==='success'?CheckCircle2:CircleDashed;
  return <details className="pr-call" data-state={failed(e)?'failed':waiting?'active':'recorded'}>
    <summary><Icon size={16}/><strong>{name(row,labels)}</strong><span>{labels.node(e.actor)}</span>
      <time>{time(e.recorded_at)}</time><span><State className={waiting?'rs-spin':''} size={14}/>{activityState(row,live)}</span><ChevronRight size={14}/></summary>
    <dl>
      <dt>{uiText("执行者")}</dt><dd>{labels.node(e.actor)}</dd>
      {row.first.event==='started'&&<><dt>{uiText("发起时间")}</dt><dd>{time(row.first.recorded_at)||uiText("未记录")}</dd></>}
      {e.elapsed_ms!=null&&<><dt>{uiText("用时")}</dt><dd>{(e.elapsed_ms/1000).toFixed(2)}{" " + uiText("秒")}</dd></>}
      {e.total_tokens!=null&&<><dt>{uiText("模型用量")}</dt><dd>{e.total_tokens.toLocaleString()} tokens</dd></>}
      {e.status&&<><dt>{uiText("返回状态")}</dt><dd>{e.status}</dd></>}
      {e.error_type&&<><dt>{uiText("失败原因")}</dt><dd>{e.error_type}</dd></>}
      {e.objective&&<><dt>{uiText("公开说明")}</dt><dd>{e.objective}{e.summary_truncated&&uiText("（摘要已截短）")}</dd></>}
      {e.call_id&&<><dt>{uiText("调用编号")}</dt><dd>{e.call_id}</dd></>}
    </dl>
  </details>;
}
