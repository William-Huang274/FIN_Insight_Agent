import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {ChevronDown,RefreshCw} from 'lucide-react'
import './intake-status.css'

type RecordState={name:string;kind:string;at:string;sections?:number;needs_vision?:boolean;lexical?:boolean;vector:string;ready?:number;planned?:number;whole?:boolean}
type Receipt={jobs:{stage:string;age:number}[];documents:RecordState[];reports:RecordState[]}
const phases:Record<string,string>={recognition:uiText("校验格式"),parsing:uiText("识别正文和表格"),indexing:uiText("保存原件并建立本地索引")}
const vectors:Record<string,string>={changed:'版本变化，待重建',local_only:'仅本地检索',disabled:'未启用',missing:'缺少索引',unconfirmed:'待核对'}

function Row({r}:{r:RecordState}){
  const vector=r.vector==='ready'||r.vector==='partial'
  return <li className="fin-intake-row">
    <div><strong title={r.name}>{r.name}</strong><small>{r.kind==='report'?uiText("已归档原件"):uiText("项目文件")}{" " + uiText("· 已入库")}</small></div>
    <div><span>{r.needs_vision?uiText("有页面需要识别"):r.sections!==undefined?(uiText("已解析") + " ")+r.sections+(" " + uiText("个单元")):uiText("已有正文")}</span>
      <small>{r.needs_vision?uiText("核对图片或提供文字版"):r.lexical?uiText("本地文字索引可用"):uiText("文字索引待核对")}</small></div>
    <div><span>{vector?(uiText("已向量化") + " ")+r.ready+' / '+r.planned+(" " + uiText("个片段")):vectors[r.vector]||uiText("待核对")}</span>
      <small>{vector?(r.whole?uiText("全文范围"):uiText("仅获准片段")):r.vector==='local_only'?uiText("未调用外部向量服务"):uiText("保留已有读取方式")}</small></div>
  </li>
}

export function IntakeStatus({project,uploading=false,revision=0}:{project:string;uploading?:boolean;revision?:number}){
  const [open,show]=useState(false)
  const [request,refresh]=useState(0)
  const [data,set]=useState<Receipt>()
  const [error,warn]=useState(false)
  useEffect(()=>{set(undefined);warn(false)},[project])
  useEffect(()=>{
    if(!project||(!open&&!uploading))return
    let active=true,timer:number|undefined
    const ctrl=new AbortController()
    async function load(){
      try{
        const resp=await fetch('/api/v1/projects/'+encodeURIComponent(project)+'/intake',{cache:'no-store',signal:ctrl.signal})
        if(!resp.ok)throw Error()
        const next:Receipt=await resp.json()
        if(!active)return
        set(next);warn(false)
        if(uploading||next.jobs.some(x=>x.age<120&&x.stage in phases))timer=window.setTimeout(load,1800)
      }catch{if(active){warn(true);set(undefined)}}
    }
    void load()
    return ()=>{active=false;ctrl.abort();window.clearTimeout(timer)}
  },[open,project,uploading,revision,request])
  useEffect(()=>{if(uploading)show(true)},[uploading])
  if(!project)return null
  const rows=data?[...data.documents,...data.reports].sort((a,b)=>b.at.localeCompare(a.at)):[]
  return <section className="fin-intake" aria-label={uiText("资料入库与检索")}>
    <button type="button" aria-expanded={open} onClick={()=>show(!open)}><ChevronDown size={16}/>{uiText("资料处理进度")}<small>{uiText("入库、识别、文字索引与向量化")}</small></button>
    {open&&<div className="fin-intake-body">
      <div className="fin-intake-info"><span>{uiText("最近入库的项目文件和归档报告")}</span>
        <button type="button" onClick={()=>refresh(x=>x+1)}><RefreshCw size={14}/>{uiText("刷新")}</button></div>
      <div role="status">
      {error?uiText("暂时无法核对进度。请刷新确认，避免重复提交。"):!data?uiText("正在核对处理记录…"):null}
      {uploading&&data&&!data.jobs.some(j=>j.stage in phases)&&uiText("正在提交文件，等待入库回执…")}
      {data?.jobs.map((j,i)=><p key={i}>{j.stage.startsWith('failed_')?uiText("最近 24 小时有任务在「")+(phases[j.stage.slice(7)]||uiText("处理"))+uiText("」失败。请核对文件格式和大小，先确认原件是否已保存。"):
        j.age>120?uiText("处理回执长时间未更新，请刷新核对。"):uiText("正在")+(phases[j.stage]||uiText("处理资料"))+'…'}</p>)}
      </div>
      {rows.length>0?<ul>{rows.map((r,i)=><Row r={r} key={i}/>)}</ul>:data&&!uploading&&!data.jobs.length?<p>{uiText("当前没有可见的文件处理记录。")}</p>:null}
      <p>{uiText("向量化按项目授权范围执行。精排在检索时运行。扫描页需要核实文字后才能参与正文检索。")}</p>
    </div>}
  </section>
}
