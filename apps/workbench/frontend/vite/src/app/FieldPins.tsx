import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {assetRequest} from '../api/assetWorkspace'
import {desk} from '../api/desk'

export type Field={id:string;revision:number;title:string;value:string;period:string;unit:string;allowed:boolean;pending:boolean}
export function PickField({p,pick}:{p:string;pick:(x:Field)=>void}){
 const [rows,set]=useState<Field[]>(),[q,search]=useState(''),[error,fail]=useState(''),[limit,more]=useState(25)
 const [generation]=useState(()=>({value:0}))
 useEffect(()=>{
   const clear=()=>{generation.value++;set(undefined)}
   clear()
   document.addEventListener('visibilitychange',clear)
   return ()=>{generation.value++;document.removeEventListener('visibilitychange',clear)}
 },[p,generation])
 async function load(){
   const request=++generation.value
   fail('')
   try{
     const page=await assetRequest<{rows:Field[]}>(desk(p)+'/fields')
     if(request===generation.value)set(page.rows.filter(x=>x.allowed))
   }catch{if(request===generation.value)fail(uiText("无法读取可复用字段，请重试。"))}
 }
 const hits=rows?.filter(x=>[x.title,x.period,x.unit,x.value].join(' ').toLowerCase().includes(q.toLowerCase()))||[]
 return <div className="pin-picker"><button type="button" onClick={()=>rows?set(undefined):void load()}>{rows?uiText("收起字段"):uiText("绑定数据库字段或公式")}</button>{error&&<p role="alert">{error}</p>}
 {rows&&<><input type="search" placeholder={uiText("查科目、期间或金额")} value={q} onChange={e=>search(e.target.value)}/><small>{hits.length}{" " + uiText("个可复用字段")}</small>
 {hits.slice(0,limit).map(x=><button type="button" key={x.id} onClick={()=>{pick(x);set(undefined)}}>{x.title} · {x.period} · {x.value} {x.unit} · v{x.revision}{x.pending?(" " + uiText("· 待复核")):''}</button>)}
 {hits.length>limit&&<button type="button" onClick={()=>more(limit+25)}>{uiText("更多字段")}</button>}</>}</div>
}

type Pin=Field & {line:number;field:string;current:number;latest_value:string;latest_unit:string;url:string;unavailable?:boolean}
export function PaperPins({p,thread,note,version,body}:{p:string;thread:string;note:string;version:number;body:string}){
 const [line,set]=useState(1),[rows,put]=useState<Pin[]>([]),[error,fail]=useState(''),[tick,reload]=useState(0),[open,show]=useState(false)
 const url=desk(p)+'/pins',lines=body.split('\n')
 useEffect(()=>{
   if(!open)return
   let seq=0
   const read=()=>{const n=++seq;put([]);if(document.hidden)return
    assetRequest<{rows:Pin[]}>(url+'?'+new URLSearchParams({thread,note,version:String(version)})).then(x=>{if(n===seq){put(x.rows);fail('')}}).catch(()=>{if(n===seq)fail(uiText("暂时无法核对绑定。"))})}
   read();document.addEventListener('visibilitychange',read);window.addEventListener('focus',read)
   return ()=>{seq++;document.removeEventListener('visibilitychange',read);window.removeEventListener('focus',read)}
 },[url,thread,note,version,tick,open])
 async function save(field:string,revision:number,line:number,remove=false){
   try{await assetRequest(url,'POST',{thread,note,version,line,field,revision,remove});reload(v=>v+1)}
   catch(e){fail((e as Error).message)}
 }
 return <details onToggle={e=>show(e.currentTarget.open)}><summary>{uiText("本版正文的财务依据")}</summary>
 {error&&<p role="alert">{error}</p>}
 {rows.map((x,i)=>x.unavailable?<p key={i}>{uiText("第") + " "}{x.line}{" " + uiText("行的依据暂不可读")}</p>:<div key={i}><a href={x.url} target="_blank" rel="noopener">{uiText("第") + " "}{x.line}{" " + uiText("行 ·") + " "}{x.title} · {x.value} {x.unit} · v{x.revision} ↗</a>
 {x.current!==x.revision&&<p>{uiText("现为") + " "}{x.latest_value} {x.latest_unit} · v{x.current}{uiText("，原稿仍引用旧值。")}</p>}
 <button onClick={()=>void save(x.field,x.revision,x.line,true)}>{uiText("解除关联")}</button></div>)}
 <label>{uiText("选择已加载原文的行号")}<input type="number" min={1} max={lines.length} value={line} onChange={e=>set(Number(e.target.value))}/></label>
 <blockquote>{lines[line-1]||uiText("请选择有正文的一行")}</blockquote>
 {lines[line-1]?.trim()&&<PickField p={p} pick={x=>void save(x.id,x.revision,line)}/>}
 <small>{uiText("只关联本版原文。修改正文后请核对新版的位置。")}</small></details>
}
