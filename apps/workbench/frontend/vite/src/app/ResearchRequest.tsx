import { uiText } from '../i18n/locale';
import {memo,useState} from 'react'
import {ChevronDown,FileText} from 'lucide-react'
import remarkGfm from 'remark-gfm'
import Markdown from './ResearchMarkdown'
import './conversation-detail.css'

export function handoff(text:string){
  const lines=text.replace(/\r\n/g,'\n').split('\n')
  const role=/^(独立审稿。|作为独立审稿人，)/.test(lines[0])?'独立审稿':lines[0].startsWith('担任主研。')?'主研':lines[0].startsWith('独立反方研究。')?'独立反证':''
  const start=lines.indexOf('研究问题'),end=lines.findIndex(v=>/^(所有稿件保留原文出处|仅生成待审草稿。)/.test(v))
  if(!role||start<1||end<=start+1)return
  const question=lines.slice(start+1,end).join('\n').trim()
  const drafts:[string,string][]=[]
  if(role==='独立审稿'){
    const i=lines.findIndex(l=>/^以下 JSON (为待核的两份原稿|中的两稿)/.test(l))
    if(i<=end)return
    try{
      const data=JSON.parse(lines.slice(i+1).join('\n'))
      if(!data||typeof data.主稿!=='string'||Object.keys(data).length!==2)return
      for(const [k,v] of Object.entries(data)){
        if(typeof v!=='string')return
        drafts.push([k,v])
      }
    }catch{return}
  }
  return {role,question,drafts}
}
function Body({text}:{text:string}){
  return <Markdown skipHtml remarkPlugins={[remarkGfm]} components={{img:({alt})=><span>{alt}</span>}}>{text}</Markdown>
}
function Attachment({label,text,raw=false}:{label:string;text:string;raw?:boolean}){
  const [open,toggle]=useState(false)
  return <details onToggle={e=>toggle(e.currentTarget.open)}><summary><FileText size={15}/>{label}<ChevronDown size={14}/></summary>
    {open&&(raw?<pre>{text}</pre>:<Body text={text}/>)}</details>
}
export const ResearchRequest=memo(function ResearchRequest({text}:{text:string}){
  const info=handoff(text)
  if(!info)return <Body text={text}/>
  return <div className="chat-brief"><b>{uiText("深度研究 ·") + " "}{info.role}</b><Body text={info.question}/>
    {info.drafts.map(([label,draft])=><Attachment key={label} label={label+(" " + uiText("· 待核原稿"))} text={draft}/>)}
    <Attachment label={uiText("完整任务原文")} text={text} raw/>
  </div>
})
