import { uiText } from '../i18n/locale';
import {diffLines} from 'diff'
import {useEffect,useState} from 'react'
import {FileText,LayoutGrid,List,Upload,ArrowLeft} from 'lucide-react'
import {assetRequest,type Asset} from '../api/assetWorkspace'
import PaperEditor from './PaperEditor'
import './paper-library.css'
import './research-files.css'
import {Folder,FolderPlus,Search} from 'lucide-react'
type Filing={folders:string[];revision:number;files:Record<string,{folder:string;role:string}>}
const roles:Record<string,string>={working:uiText("工作稿"),primary:uiText("专题主稿"),alternative:uiText("备选与异议"),scenario:uiText("情景试算"),history:uiText("历史参考"),test:uiText("验收记录")}
const all='*',unsorted=''

type Task={thread_id:string;title:string;surface:string;available:boolean}
type Paper={id:string;title:string;actor:string;version:number;editable?:boolean;updated_at?:string}
type Entry={paper:Paper;task?:Task;asset?:Asset}
function endpoint(t:Task){return t.surface+'/'+encodeURIComponent(t.thread_id)+'/working-notes'}
function key(e:Entry){return (e.task?.thread_id||'document')+'/'+e.paper.id}
async function collect<T>(load:(offset:number)=>Promise<{items:T[];next_offset:number|null;checkpoint_items?:T[]}>) {
 const rows:T[]=[];let offset:number|null=0
 while(offset!==null){const page=await load(offset);rows.push(...page.items,...(page.checkpoint_items||[]));offset=page.next_offset!=null&&page.next_offset>offset?page.next_offset:null}
 return rows
}
export function ProjectWorkpapers({project,ro=false}:{project:string;ro?:boolean}){
 const [entries,set]=useState<Entry[]>([]),[tasks,assign]=useState<Task[]>([]),[selected,select]=useState<Entry>(),[query,find]=useState(''),[thread,filter]=useState(''),[tiles,layout]=useState(false)
 const directory='asset-workspace/projects/'+project
 const [index,indexed]=useState<Filing>(),[folder,open]=useState(all),[checked,check]=useState<string[]>([]),[saving,lock]=useState(false)
 const [dest,move]=useState(''),[role,mark]=useState('')
 const group=(e:Entry)=>index?.files[key(e)]?.folder||''
 async function change(action:string,values:Record<string,unknown>){
  lock(true);fail('')
  try{const latest=await assetRequest<Filing>(directory+'/filing','PUT',{action,revision:index?.revision,...values})
   indexed(latest);check([]);move('');mark('')
   if(action!=='file')open(String(values.name||all))
   window.dispatchEvent(new Event('finsight-filing-change'))
  }catch(e){fail((e as Error).message)}finally{lock(false)}
 }
 function nameFolder(rename=false){
  const name=prompt(rename?uiText("修改文件夹名称"):uiText("新文件夹名称"),rename?folder:'')?.trim()
  if(name&&name!==folder)void change(rename?'rename':'create',{folder,name})
 }
 const [creating,create]=useState(false),[name,rename]=useState('')
 async function newPaper(){if(!name.trim())return;wait(true);try{const title=name.trim()+(/\.(md|txt)$/i.test(name.trim())?'':'.md');const result=await assetRequest<{document_id:string}>('asset-workspace/documents','POST',{project_id:project,title,text:'# '+name.trim()});const group=await assetRequest<{items:Asset[]}>('asset-workspace/projects/'+project);const asset=group.items.find(a=>a.current.ref.version_id===result.document_id);if(!asset)throw Error(uiText("文件已创建，请刷新目录。"));select({asset,paper:{id:asset.asset_id,title:asset.current.title,actor:'项目文件',version:asset.current.sequence}});create(false);rename('')}catch(e){fail((e as Error).message)}finally{wait(false)}}
 const [error,fail]=useState(''),[busy,wait]=useState(true),[tick,refresh]=useState(0)
 useEffect(()=>{let active=true;wait(true);fail('');check([])
 async function load(){
 const catalog=assetRequest<{items:Asset[]}>(directory)
 const groups=assetRequest<Filing>(directory+'/filing').then(result=>{if(active){indexed(result);open(f=>!f||result.folders.includes(f)?f:all)}}).catch(()=>{if(active)fail(uiText("文件夹暂不可用。"))})
 const tasks=collect<Task>(offset=>assetRequest(directory+'/tasks?offset='+offset))
 const rows:Entry[]=[];let missed=0
 const render=catalog.then(async assets=>{
 for(const asset of assets.items.filter(a=>a.kind==='document'&&!a.current.capture&&a.current.role==='document'&&a.current.access_status==='active'))rows.push({asset,paper:{id:asset.asset_id,title:asset.current.title,actor:'项目文件',version:asset.current.sequence,updated_at:asset.current.created_at}})
 await groups
 if(active)set([...rows])})
 const [,list]=await Promise.all([render,tasks]);if(!active)return
 assign(list);const available=list.filter(t=>t.available)
 async function worker(){while(active&&available.length){const task=available.shift()!;try{const papers=await collect<Paper>(offset=>assetRequest(endpoint(task)+'?offset='+offset));for(const paper of papers)rows.push({task,paper})}catch{missed++}}}
 await Promise.all([worker(),worker(),worker()]);if(active){set(rows);if(missed)fail(missed+(" " + uiText("个会话目录暂不可读，可刷新重试。")))}}
 load().catch(e=>active&&fail(e.message)).finally(()=>active&&wait(false));return()=>{active=false}
 },[project,tick])
 async function upload(file?:File){if(!file)return;try{if(file.size>100000)throw Error(uiText("请选择小于 100 KB 的文本底稿。"));await assetRequest('asset-workspace/documents','POST',{project_id:project,title:file.name,text:await file.text()});refresh(n=>n+1)}catch(e){fail((e as Error).message)}}
 if(selected)return <OpenPaper key={key(selected)} entry={selected} project={project} ro={ro} back={changed=>{select(undefined);if(changed||!entries.includes(selected))refresh(n=>n+1)}}/>
 const visible=entries.filter(e=>(folder===all||folder===group(e))&&(!thread||e.task?.thread_id===thread)&&e.paper.title.toLowerCase().includes(query.toLowerCase()))
 return <section className="paper-library rf">
 <header><h2>{uiText("工作底稿")}</h2><span>{visible.length}{" " + uiText("份文件")}</span>
 <button disabled={busy||saving} onClick={()=>refresh(n=>n+1)}>{uiText("刷新")}</button>
 {!ro&&<><button onClick={()=>create(!creating)}>{uiText("新建底稿")}</button><label><Upload size={16}/>{" " + uiText("导入底稿")}<input type="file" accept=".md,.txt,.csv" onChange={e=>{void upload(e.target.files?.[0]);e.target.value=''}} hidden/></label></>}
 </header>
 {creating&&<form className="archive-meta" onSubmit={e=>{e.preventDefault();void newPaper()}}><input aria-label={uiText("新底稿名称")} maxLength={110} value={name} onChange={e=>rename(e.target.value)} required/><button disabled={busy||!name.trim()}>{uiText("创建文件")}</button></form>}{error&&<p role="alert">{error}</p>}
 <div className="rf-layout"><aside><div><strong>{uiText("文件夹")}</strong>{!ro&&<button aria-label={uiText("新建文件夹")} disabled={!index||saving} onClick={()=>nameFolder()}><FolderPlus/></button>}</div>
 {[all,unsorted,...index?.folders||[]].map(f=><button key={f} aria-pressed={folder===f} onClick={()=>{open(f);check([]);filter('');find('')}}><Folder/><span>{f===all?uiText("全部底稿"):f||uiText("未归类")}</span><small>{entries.filter(e=>f===all||group(e)===f).length}</small></button>)}
 {!ro&&folder&&folder!==all&&<div><button disabled={saving} onClick={()=>nameFolder(true)}>{uiText("重命名")}</button><button disabled={saving} onClick={()=>{if(confirm(uiText("移除此文件夹？文件将保留在未归类中。")))void change('remove',{folder})}}>{uiText("移除目录")}</button></div>}
 </aside><div>
 <nav><Search size={16}/><input type="search" aria-label={uiText("搜索底稿")} placeholder={uiText("搜索文件名")} value={query} onChange={e=>{find(e.target.value);check([])}}/>
 <select aria-label={uiText("按会话筛选")} value={thread} onChange={e=>{filter(e.target.value);check([])}}><option value="">{uiText("全部会话")}</option>{tasks.map(t=><option key={t.thread_id} value={t.thread_id}>{t.title}</option>)}</select>
 <button aria-label={uiText("列表")} aria-pressed={!tiles} onClick={()=>layout(false)}><List/></button><button aria-label={uiText("大图")} aria-pressed={tiles} onClick={()=>layout(true)}><LayoutGrid/></button></nav>
 {checked.length>0&&<nav className="rf-controls">{uiText("已选") + " "}{checked.length}{" " + uiText("份")}<select aria-label={uiText("移动到")} value={dest} onChange={e=>move(e.target.value)}><option value="">{uiText("保留文件夹")}</option><option value="*">{uiText("未归类")}</option>{index?.folders.map(f=><option key={f}>{f}</option>)}</select>
 <select aria-label={uiText("研究用途")} value={role} onChange={e=>mark(e.target.value)}><option value="">{uiText("保留用途")}</option>{Object.entries(roles).map(([r,v])=><option key={r} value={r}>{v}</option>)}</select>
 <button disabled={saving||(!dest&&!role)} onClick={()=>change('file',{keys:checked,...(dest?{folder:dest===all?'':dest}:{}),role:role||null})}>{uiText("应用归类")}</button><button onClick={()=>check([])}>{uiText("取消")}</button>
 <small>{uiText("分类不改变授权。历史和验收文件的关联选段不参与默认项目资产搜索。")}</small></nav>}
 {busy&&<small role="status">{uiText("正在核对目录…")}</small>}
 <div className={tiles?'rf-grid':'rf-rows'}>{visible.map(e=>{const id=key(e),entry=index?.files[id]
 return <div key={id}>{!ro&&index&&<input type="checkbox" aria-label={(uiText("选择") + " ")+e.paper.title} checked={checked.includes(id)} onChange={v=>{check(v.target.checked?[...checked,id]:checked.filter(i=>i!==id))}}/>}
 <button onClick={()=>select(e)}><FileText/><span><b>{e.paper.title}</b><small>{group(e)||uiText("未归类")} · {e.task?uiText("Agent 创建"):uiText("项目文件")}</small></span>
 <small>{roles[entry?.role||'working']}</small><time>{e.paper.updated_at?.slice(0,10)}</time></button></div>})}
 {!busy&&!visible.length&&<p>{uiText("没有匹配的底稿。可在全部底稿勾选文件后移动到这里。")}</p>}</div></div></div></section>
}
function OpenPaper({entry,project,ro,back}:{entry:Entry;project:string;ro:boolean;back:(changed:boolean)=>void}){
 const {task,paper,asset}=entry
 const [draft,set]=useState(''),[original,base]=useState(''),[ver,version]=useState(paper.version),[ref,setRef]=useState(asset?.current.ref),[busy,wait]=useState(true),[error,fail]=useState(''),[editable,enable]=useState(false),[epoch,bump]=useState(0)
 useEffect(()=>{let live=true
 async function read(){const value=task?await assetRequest<{markdown:string}>(endpoint(task)+'?'+new URLSearchParams({note_id:paper.id,download:'true',version:String(paper.version)})):await assetRequest<{text:string;editable:boolean}>('asset-workspace/read','POST',asset!.current.ref)
 const text='markdown' in value?value.markdown:value.text;if(typeof text!=='string')throw Error(uiText("无法读取完整正文。"))
 if(live){set(text);base(text);enable(!ro&&('editable' in value?value.editable:paper.editable!==false))}}
 read().catch(e=>live&&fail(e.message)).finally(()=>live&&wait(false));return()=>{live=false}
 },[entry,ro])
 const [prior,setPrior]=useState<{label:string;text:string}>(),[checking,check]=useState(false)
 async function compare(n:number){check(true);fail('');setPrior(undefined);try{
 const old=asset?.versions.find(v=>v.sequence===n)
 const text=task?(await assetRequest<{markdown:string}>(endpoint(task)+'?'+new URLSearchParams({note_id:paper.id,version:String(n),download:'true'}))).markdown:old?(await assetRequest<{text:string}>('asset-workspace/read','POST',old.ref)).text:undefined
 if(typeof text!=='string')throw Error(uiText("该历史修订不可读。"))
 setPrior({label:old?.created_at?new Date(old.created_at).toLocaleString():(uiText("第") + " ")+n+(" " + uiText("次保存")),text})}catch(e){fail((e as Error).message)}finally{check(false)}}
 const dirty=draft!==original
 useEffect(()=>{if(!dirty)return
 const guard=(e:BeforeUnloadEvent)=>e.preventDefault()
 const leave=(e:MouseEvent)=>{const a=e.target instanceof Element?e.target.closest('a[href]'):null
 if(a instanceof HTMLAnchorElement&&!a.target&&!e.ctrlKey&&!e.metaKey&&a.href!==location.href&&!confirm(uiText("正文有未保存修改。放弃修改并离开？"))){e.preventDefault();e.stopPropagation()}}
 window.addEventListener('beforeunload',guard);document.addEventListener('click',leave,true)
 return()=>{window.removeEventListener('beforeunload',guard);document.removeEventListener('click',leave,true)}},[dirty])
 async function save(){wait(true);fail('');try{if(task){const value=await assetRequest<{version:number}>(endpoint(task),'PUT',{note_id:paper.id,version:ver,body:draft});version(value.version)}
 else{const value=await assetRequest<{document_id:string}>('asset-workspace/documents','POST',{project_id:project,title:paper.title,text:draft,base_ref:ref});const group=await assetRequest<{items:Asset[]}>('asset-workspace/projects/'+project);const saved=group.items.flatMap(a=>a.versions).find(v=>v.ref.version_id===value.document_id);if(!saved)throw Error(uiText("已提交，重新打开目录核对修订。"));setRef(saved.ref);version(saved.sequence)}
 window.dispatchEvent(new Event('finsight-project-change'));base(draft);setPrior(undefined);fail(uiText("已保存修改。"))}catch(e){fail((e as Error).message)}finally{wait(false)}}
 function download(){const url=URL.createObjectURL(new Blob([draft],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=/\.(md|txt|csv)$/i.test(paper.title)?paper.title:paper.title+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
 return <article className="paper-library"><header><button onClick={()=>{if(!dirty||confirm(uiText("放弃未保存的修改并返回目录？")))back(ver!==paper.version)}}><ArrowLeft/>{" " + uiText("文件目录")}</button><button disabled={!editable||!dirty||busy} onClick={save}>{uiText("保存修改")}</button><button disabled={busy} onClick={download}>{uiText("导出正文")}</button>{dirty&&<button onClick={()=>{set(original);bump(n=>n+1)}}>{uiText("撤销本次修改")}</button>}</header><h2>{paper.title}</h2>{ver>1&&<details><summary>{uiText("修改记录与差异")}</summary><select aria-label={uiText("选择历史修订")} defaultValue="" disabled={checking} onChange={e=>void compare(Number(e.target.value))}><option value="" disabled>{uiText("选择修订与生效稿比较")}</option>{Array.from({length:ver-1},(_,i)=>ver-i-1).map(n=><option key={n} value={n}>{asset?.versions.find(v=>v.sequence===n)?.created_at||(uiText("第") + " ")+n+(" " + uiText("次保存"))}</option>)}</select>{prior&&<div><b>{prior.label}{" " + uiText("→ 当前生效稿")}</b><pre>{diffLines(prior.text,original).map((c,i)=>c.added?<ins key={i}>{c.value}</ins>:c.removed?<del key={i}>{c.value}</del>:<span key={i}>{c.value}</span>)}</pre></div>}</details>}<small>{task?(uiText("Agent 创建 ·") + " ")+task.title:uiText("项目文件")} · {dirty?uiText("有未保存修改"):uiText("当前生效稿")}</small>{error&&<p role="status">{error}</p>}{busy?<p>{uiText("正在处理…")}</p>:editable?/\.(csv|txt)$/i.test(paper.title)?<textarea style={{width:"100%"}} aria-label={uiText("编辑底稿正文")} value={draft} onChange={e=>set(e.target.value)}/>:<PaperEditor key={epoch} value={draft} onChange={set}/>:<pre>{draft}</pre>}</article>
}
