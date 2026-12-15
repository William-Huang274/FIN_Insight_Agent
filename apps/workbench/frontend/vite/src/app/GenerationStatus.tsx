import { uiText, displayLocale } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {AlertCircle,Radio} from 'lucide-react';
import type {Event} from '../api/reportSessions';
import {failureInfo,generation,publicText,snapshots,stageLabel} from './researchActivity';
import './generation.css';
import ResearchMarkdown from './ResearchMarkdown';

// Retain the highest sequence when an older poll overtakes the stream. Clear
// on run changes, including terminal states. No preview goes to browser storage.
export function useSnapshots(run:string|undefined,events:Event[]){
  const [memory,set]=useState<Event[]>([]);
  const latest=run?snapshots([...memory,...events].filter(e=>e.run_id===run)):[];
  useEffect(()=>{
    set(old=>run?snapshots([...old,...events].filter(e=>e.run_id===run)):[]);
  },[run,events]);
  return latest;
}

export function AnswerPreview({text}:{text?:string|null}){
  if(!publicText(text))return null;
  return <section className="gen-preview" aria-label={uiText("回答预览")} aria-live="off">
    <header><Radio size={16}/>{uiText("回答预览") + " "}<small>{uiText("尚未完成，以最终保存的正文为准")}</small></header>
    <div className="reading-copy"><ResearchMarkdown skipHtml={false}>{text}</ResearchMarkdown></div>
  </section>;
}
export function RequestFailure({events,research=false,prepare,sync,busy,unsettled=false}:{
  events:Event[];research?:boolean;prepare?:(original:boolean)=>void;sync?:()=>void;busy?:boolean;unsettled?:boolean
}){
  const {message,phase,code,http,duration,at,estimated}=failureInfo(events)
  const evidence=[message,events.filter(e=>e.event==='failure').at(-1)?.objective].join(' ')
  const denied=/权限不足|无权|沙箱|需要批准|拒绝访问|安全策略|禁止执行|安全限制|隔离环境|访问被拒|授权失效/.test(evidence)||[401,403].includes(http||0)||['auth','forbidden','content_filter'].includes(code||'')
  const invalid=/工具请求格式有误|无法交付的工具指令/.test(evidence)
  const unsent=/生成请求未发出|未发送生成请求|已在发模型前停止|本次未进入生成/.test(evidence)
  const limited=/额度不足|限额|额度已|预算不足|限流/.test(evidence)||code==='rate_limit'||http===429
  const receive=['stream','first_event','provider','headers','read','decode'].includes(phase||'')
  const transport = code==='read_timeout' ? uiText("读取模型响应超时")
    : code==='stream_interrupted' ? uiText("响应在中途断开") : ''
  const title=denied?uiText("需要核对执行权限"):limited?uiText("请先检查可用额度或请求限制"):invalid?uiText("工具指令未通过校验"):unsent?uiText("本次生成请求未发出"):transport|| (receive?uiText("未收到完整回答"):research?uiText("本次研究未完成"):uiText("本轮未完成"))
  const reason=denied?uiText("已停止当前操作。请核对资料权限、操作授权或隔离环境限制。"):
    invalid?uiText("这次指令没有执行。可沿用本轮已保存的结果，继续完成剩余步骤。"):
    unsent?uiText("可以检查连接后再次尝试。此前已完成的调用仍按实际用量结算。"):
    receive||phase?uiText("请求可能已到达模型服务。请先同步运行状态，避免重复提交。"):uiText("请先核对本轮已完成的操作和保存的资料。")
  const time=at&&Number.isFinite(Date.parse(at))?new Date(at).toLocaleTimeString(displayLocale,{hour12:false}):''
  const phases:Record<string,string>={connect:uiText("建立连接"),tls:uiText("加密握手"),stream:uiText("接收响应"),read:uiText("读取响应"),count:uiText("核算输入"),request:uiText("发送请求"),decode:uiText("解析响应"),send_headers:uiText("发送请求头"),send_body:uiText("发送正文"),await_headers:uiText("等候回执"),first_event:uiText("等候首段正文")}
  const technical=[time&&(estimated?'约 ':'')+time,duration,code,phase&&(phases[phase]||phase),http&&'HTTP '+http].filter(Boolean)
  return <section className="gen-failure recovery" role="alert">
    <strong><AlertCircle size={17}/>{title}</strong><p>{reason}</p>
    {unsettled&&<small>{uiText("有调用尚未核账，请先查看会话用量。")}</small>}
    <div>{sync&&<button type="button" onClick={sync}>{uiText("同步运行状态")}</button>}
      {prepare&&!denied&&!limited&&!unsettled&&<button type="button" disabled={busy} onClick={()=>prepare(unsent)}>
        {unsent?uiText("带回原问题"):uiText("起草接续请求")}</button>}</div>
    <details><summary>{uiText("错误详情与费用")}</summary>{message!==title&&<p>{message||uiText("未记录更具体的原因。")}</p>}
      <small>{technical.join(' · ')}</small>
      <p>{uiText("同步只读取状态。系统不会自动重发。发送新问题会重新计费并检查权限。")}</p></details>
  </section>
}
export function LiveResearch({rows,connected}:{rows:Event[];connected:boolean}){
  return <>{rows.map(e=><section className="gen-research" key={e.call_id}>
    <strong>{stageLabel(e)}</strong><small> · {connected?uiText("实时连接"):uiText("定时同步进度")}</small>{e.objective&&<small> · {e.objective}</small>}
    <AnswerPreview text={e.preview_text}/>
  </section>)}</>;
}

// Refresh once per change in billing state, never once per text fragment.
export const billingRevision=(rows:Event[])=>rows.filter(e=>e.kind==='model'||generation(e)||e.event==='failure')
  .map(e=>[e.run_id,e.call_id,e.event,generation(e)&&!['completed','failed','withdrawn'].includes(e.status||'')?'active':e.status].join('/')).sort().join('|');
