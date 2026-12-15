import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useState} from 'react'
import {Search,ChevronDown,ArrowUpRight} from 'lucide-react'
import {assetRequest} from '../../api/assetWorkspace'
import {dateLabel,editionUrl,keyOf,root,status,titleFor,today,type Index,type Material} from './records'
import {useOptionalDesk} from './workspace'
import {discoverLocal,type Match} from './discovery'
import './discovery.css'

const empty:Material[]=[]
export function ProjectLookup(){
  const [query,change]=useState('')
  const desk=useOptionalDesk()
  if(!desk)return null
  return <div className="asset-lookup">
    <label><Search size={18}/><input type="search" aria-label={uiText("按问题查找已有研究")} value={query} maxLength={600}
      onChange={e=>change(e.target.value)} placeholder={uiText("按问题查找已有研究，例如「明年扩建的钱够吗？之前为什么有分歧？」")}/>
      <span>{uiText("仅查本项目 · 不调用模型")}</span></label>
    <ResearchDiscovery project={desk.p} question={query} expanded/>
  </div>
}

export function ResearchDiscovery({question,project,cutoff='',expanded=false}:{question:string;project:string;cutoff?:string;expanded?:boolean}){
  const desk=useOptionalDesk()
  const local=desk?.p===project?desk:null
  const [fetched,set]=useState<{project:string;index?:Index}>()
  const [input,update]=useState('')
  const value=question.trim().slice(0,600)
  useEffect(()=>{
    if(!value){update('');return}
    const timer=setTimeout(()=>update(value),180)
    return ()=>clearTimeout(timer)
  },[value,project])
  // A standalone composer has no workspace provider. Fetch one directory per
  // mount, never a document, and never submit the text to a search service.
  const load=!!project&&!desk&&!!input&&!!value&&fetched?.project!==project
  useEffect(()=>{
    if(input&&value&&local&&!local.indexed&&!local.pending&&!local.locked&&!local.problem)local.warmLibrary()
  },[local,input,value])
  useEffect(()=>{
    if(!load)return
    let active=true
    assetRequest<Index>(root(project)).then(index=>{
      if(active)set({project,index:Array.isArray(index?.items)?index:undefined})
    },()=>{if(active)set({project})})
    return ()=>{active=false}
  },[load,project])
  const index=local?local.locked||!local.indexed?undefined:local.index:!desk&&fetched?.project===project?fetched.index:undefined
  const day=cutoff||today(),materials=local?.materials||empty
  const hits=useMemo(()=>{
    if(!index||!input)return
    const timely=(r:{updated_at:string})=>!cutoff||!!r.updated_at&&r.updated_at.slice(0,10)<=cutoff
    return discoverLocal(input,index.items.filter(timely),materials.filter(timely),day)
  },[index,input,materials,cutoff,day])
  if(!value||!project||!input)return null
  if(!hits||!index)return (local?.locked||(!desk&&fetched?.project===project))?<small>{uiText("项目目录暂不可用，无法核对已有研究。")}</small>:null
  const {shown,opposed,remaining,updates}=hits
  if(!shown.length)return expanded?<p className="asset-empty">{uiText("当前目录没有匹配的标题或标签。试试公司简称、年份或科目。")}</p>:null
  function result(hit:Match){
    const {row,source,reason,label,check,note}=hit
    const approved=row&&index?.shared?.[row.id]
    const permission=approved?.active?(approved.version===row?.revision?'已开放本版摘要':'仅开放 v'+approved.version+' 摘要'):'未开放摘要'
    const changed=updates.filter(u=>u.entry.id===row?.id)
    const title=titleFor(source)
    return <li key={keyOf(source)}>
      <span>{opposed.includes(hit)?uiText("相反判断"):label}</span>
      <div>
        {local?<button type="button" className="asset-open" onClick={()=>local.source(source)}>{title}</button>:
          row&&<a href={editionUrl(project,row.id,row.revision)} target="_blank" rel="noreferrer">{title}<ArrowUpRight size={14}/></a>}
        <small>{reason}{row?' · '+status[row.state]+(row.origin==='replay'?(" " + uiText("· 历史回放")):'')+' · '+dateLabel(row.updated_at):''}</small>
        {check&&<p><b>{uiText("下次核对")}</b> {check}</p>}
        {note&&<details><summary>{uiText("查看摘要")}</summary><p>{note}</p></details>}
        {changed.map(c=><button key={keyOf(c.source)} type="button" className="asset-change" disabled={!local}
          onClick={()=>local?.compare(c.entry,c.source)}>{uiText("引用有新版 ·") + " "}{c.current}</button>)}
      </div>
      {row&&local&&!local.ro?<button type="button" className="asset-scope" title={uiText("管理 AI 复用范围")} onClick={()=>local.modal({mode:'publish',row})}>{permission} ›</button>:<small>{row?permission:uiText("项目资料 · 按权限复核")}</small>}
    </li>
  }
  return <details className="research-discovery" open={expanded||undefined}>
    <summary><ChevronDown size={16}/>{uiText("相关研究 ·") + " "}{remaining.length?(uiText("优先查看") + " "):''}{shown.length}{" " + uiText("项")}{opposed.length>0&&<b>{uiText("有相反判断")}</b>}{updates.length>0&&<b>{updates.length}{" " + uiText("处引用有新版")}</b>}
      <span>{hits.years.join(' / ')} {expanded?'':uiText("展开核对")}</span></summary>
    <div className="asset-matches">
      <p>{local?uiText("项目资料与工作记录"):uiText("工作记录")}{uiText("按目录匹配，未附加到问题。AI 只能按权限读取项目资料及已开放的固定摘要，实际使用请看本轮读取记录。")}{cutoff?uiText("仅列截止日内的当前版本。"):''}</p>
      <ul>{shown.map(result)}</ul>
      {remaining.length>0&&<details><summary>{uiText("其他匹配 ·") + " "}{remaining.length}</summary><ul>{remaining.map(result)}</ul></details>}
    </div>
  </details>
}
