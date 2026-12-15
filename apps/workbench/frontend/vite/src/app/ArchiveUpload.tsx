import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {assetRequest} from '../api/assetWorkspace'
import {desk} from '../api/desk'
type Task={thread_id:string;title:string;available:boolean}
export function ArchiveUpload({project,done}:{project:string;done:(key:string)=>void}){
 const [open,toggle]=useState(false),[tasks,list]=useState<Task[]>([]),[thread,choose]=useState(''),[file,select]=useState<File>(),[purpose,describe]=useState(''),[tags,tag]=useState(''),[error,fail]=useState(''),[busy,wait]=useState(false)
 useEffect(()=>{if(!open)return;let live=true
 async function load(){let offset:number|null=0;const rows:Task[]=[]
 while(offset!=null&&live){const r:{items:Task[];next_offset:number|null}=await assetRequest('asset-workspace/projects/'+project+'/tasks?offset='+offset);rows.push(...r.items.filter(t=>t.available));offset=r.next_offset}
 if(live){list(rows);choose(rows[0]?.thread_id||'')}}
 load().catch(e=>live&&fail(e.message));return()=>{live=false}},[project,open])
 async function save(){if(!file||!thread||!purpose.trim())return;wait(true);fail('')
 try{if(file.size>6*1024*1024)throw Error(uiText("单份 PDF 上限为 6 MiB。"))
 const content=await new Promise<string>((yes,no)=>{const reader=new FileReader();reader.onload=()=>yes(String(reader.result).split(',')[1]);reader.onerror=no;reader.readAsDataURL(file)})
 const r=await assetRequest<{key:string}>(desk(project)+'/fields/archive/upload','POST',{thread,title:file.name.slice(0,160),content,purpose,tags:tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean)});done(r.key);toggle(false);select(undefined);describe('');tag('')}catch(e){fail((e as Error).message)}finally{wait(false)}}
 return <div><button onClick={()=>toggle(!open)} aria-expanded={open}>{uiText("归档 PDF")}</button>{open&&<form className="archive-meta" onSubmit={e=>{e.preventDefault();void save()}}><input aria-label={uiText("选择 PDF")} type="file" accept=".pdf" required onChange={e=>select(e.target.files?.[0])}/><select aria-label={uiText("来源会话")} value={thread} onChange={e=>choose(e.target.value)}>{tasks.map(t=><option key={t.thread_id} value={t.thread_id}>{t.title}</option>)}</select><input required aria-label={uiText("入库用途")} placeholder={uiText("本次研究用它核对什么？")} maxLength={1200} value={purpose} onChange={e=>describe(e.target.value)}/><input aria-label={uiText("归档标签")} placeholder={uiText("标签，用逗号分隔")} value={tags} onChange={e=>tag(e.target.value)}/><button disabled={busy||!thread}>{uiText("保存到研究归档")}</button>{error&&<p role="alert">{error}</p>}</form>}</div>
}
