import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react'
import {ArrowDown,ArrowUp,CheckCircle2,Download,FileArchive,FileText} from 'lucide-react'
import type {JSONContent} from '@tiptap/core'
import {asSource,fileKinds,inProject,origins,status,textOf,types,type Entry,type FileData} from './records'
import {changes,connected} from './organization'
import {kindIcon,Modal,useDesk,WithDirectory} from './workspace'
import './handoff.css'

type Anchor=Entry & Partial<Pick<FileData,'data'>>
type Receipt={doc:JSONContent;rows:Entry[]}
const priority=['document','deck','sheet','figure']
export function HandoffAction({anchor,disabled=false}:{anchor:Anchor;disabled?:boolean}){
  const [open,set]=useState(false)
  return <>
    <button className="adk-btn adk-border" disabled={disabled} onClick={()=>set(true)}><FileArchive/>{uiText("打包交付")}</button>
    {open&&<WithDirectory close={()=>set(false)}>
      <Handoff key={anchor.id} anchor={anchor} close={()=>set(false)}/>
    </WithDirectory>}
  </>
}

function Handoff({anchor,close}:{anchor:Anchor;close:()=>void}){
  const d=useDesk()
  const [more,expand]=useState(false)
  const related=(e:Entry)=>connected(e,anchor)
  const choices=d.entries.filter(e=>inProject(e)&&fileKinds.includes(e.kind)&&e.id!==anchor.id)
  const [picked,pick]=useState(()=>new Set(choices.filter(e=>related(e)&&e.origin!=='assistant'&&e.state!=='review'&&e.category!=='交接清单').map(e=>e.id)))
  const [order,reorder]=useState(()=>choices.sort((a,b)=>Number(picked.has(b.id))-Number(picked.has(a.id))||
    Number(related(b))-Number(related(a))||priority.indexOf(a.kind)-priority.indexOf(b.kind)).map(e=>e.id))
  const choicesById=new Map(choices.map(e=>[e.id,e]))
  const rows=order.flatMap(id=>choicesById.get(id)??[])
  const visible=rows.filter(e=>more||related(e)||picked.has(e.id))
  const selected=rows.filter(e=>picked.has(e.id))
  const numbering=new Map(selected.map((r,i)=>[r.id,i+1]))
  const updates=useMemo(()=>changes(d.entries,d.materials),[d.entries,d.materials])
  const [notes,include]=useState(anchor.kind==='work'&&!!anchor.data)
  const [comparisons,scenarios]=useState(false)
  const [error,fail]=useState(''),[progress,setProgress]=useState('')
  const [receipt,setReceipt]=useState<Receipt>()
  const task=useRef<AbortController|null>(null)
  const busy=!!progress
  const current=useRef(d)
  current.current=d
  const readOnly=!!(d.ro||anchor.archived)
  const steps=Array.isArray(anchor.data?.steps)?anchor.data.steps:[]
  const remaining=steps.filter(t=>!t?.done).length
  useEffect(()=>()=>task.current?.abort(),[])
  function move(id:string,n:number){
    const idx=selected.findIndex(e=>e.id===id),other=selected[idx+n]
    if(!other)return
    const next=order.slice(),a=next.indexOf(id),b=next.indexOf(other.id)
    next[a]=other.id;next[b]=id
    reorder(next)
  }
  function check(rows:Entry[]){
    for(const e of [anchor,...rows]){
      const desk=current.current
      const head=desk.entries.find(x=>x.id===e.id)
      const local=desk.pool.cached(e.id)
      if(desk.p!==d.p||!head||head.revision!==e.revision||head.digest!==e.digest||local?.dirty||local?.saving||local?.conflict)
        throw Error('《'+e.title+uiText("》还有更改或版本已更新。请核对保存状态并重新选择。"))
    }
  }
  async function build(){
    if(task.current||!selected.length)return
    const controller=new AbortController()
    task.current=controller
    fail('');setProgress(uiText("正在准备文件"))
    try{
      check(selected)
      const [{makeHandoff,safeName},{download}]=await Promise.all([import('./handoff'),import('./PublishingTools')])
      const {blob,doc}=await makeHandoff(anchor,d.p,selected,{notes,comparisons},controller.signal,setProgress)
      controller.signal.throwIfAborted()
      check(selected)
      download('FinSight '+safeName(anchor.title),'zip',blob)
      setReceipt({doc,rows:selected})
    }catch(e){if(!controller.signal.aborted)fail(textOf(e))}
    finally{
      if(task.current===controller){
        task.current=null
        if(!controller.signal.aborted)setProgress('')
      }
    }
  }
  function keep(r:Receipt){
    close()
    d.show({kind:'document',values:{category:'交接清单',title:('交接清单｜'+anchor.title).slice(0,170),
      origin:anchor.origin==='replay'?'replay':'manual',links:[anchor.id],
      sources:[anchor,...r.rows].map(asSource)},data:{doc:r.doc}})
  }
  return <Modal title={uiText("打包交付")} wide onClose={close}>
    <div className="adk-form adk-handoff">
      <div className="adk-form-body">
        <header className="adk-handoff-context"><FileArchive/><div><h2>{anchor.title}</h2>
          <small>{types[anchor.kind]} · v{anchor.revision}　{origins[anchor.origin]}　{steps.length>0&&(remaining?(uiText("清单还有") + " ")+remaining+(" " + uiText("项待办")):uiText("交付清单已完成"))}</small></div></header>
        {receipt?<div className="adk-stack" role="status">
          <h2><CheckCircle2/>{" " + uiText("已生成") + " "}{receipt.rows.length}{" " + uiText("份成果和一份交接清单")}</h2>
          <p>{uiText("解压 ZIP，从「00 交接清单.docx」查看文件顺序、状态和版本链接。versions.json 记录每份文件的校验值。")}</p>
          <p>{uiText("下载不会更改项目。")}{!readOnly&&uiText("也可以将交接清单作为文稿留存，便于下一次对照。")}</p>
        </div>:<>
          <div className="adk-row">
            <strong>{uiText("已选") + " "}{selected.length}{" " + uiText("份")}</strong><div className="adk-grow"/>
            <button className="adk-btn" disabled={busy} aria-pressed={more} onClick={()=>expand(!more)}>{more?uiText("只看关联和已选"):uiText("从其他成果补充")}</button>
            <button className="adk-btn" disabled={busy||!visible.length} onClick={()=>pick(new Set(visible.map(r=>r.id)))}>{uiText("全选")}</button>
            <button className="adk-btn" disabled={busy||!picked.size} onClick={()=>pick(new Set())}>{uiText("清空")}</button>
          </div>
          <div className="adk-handoff-rows">
            {!visible.length&&<p>{uiText("当前还没有直接关联的文件。可从项目的其他成果中选择。")}</p>}
            {visible.map(r=>{
              const Glyph=kindIcon[r.kind],checked=picked.has(r.id),number=numbering.get(r.id),update=updates.find(c=>c.entry.id===r.id)
              return <div className="adk-pick-row" key={r.id} data-selected={checked}>
                <label><input type="checkbox" aria-label={(uiText("打包") + " ")+r.title} checked={checked} disabled={busy} onChange={()=>{
                  const next=new Set(picked)
                  if(checked)next.delete(r.id);else next.add(r.id)
                  pick(next)
                }}/><span className="adk-pack-no" aria-hidden="true">{number?String(number).padStart(2,'0'):'–'}</span><Glyph className={'kind-'+r.kind}/><span><strong>{r.title}</strong>
                  <small>{types[r.kind]} · v{r.revision}　{origins[r.origin]} · {status[r.state]}{!related(r)&&(" " + uiText("其他成果"))}</small>
                  {update&&<small className="adk-handoff-notice">{uiText("保留已引用的版本。更新可查") + " "}{update.current}</small>}
                </span></label>
                <button className="adk-btn adk-icon" aria-label={(uiText("上移") + " ")+r.title} disabled={busy||!number||number===1} onClick={()=>move(r.id,-1)}><ArrowUp/></button>
                <button className="adk-btn adk-icon" aria-label={(uiText("下移") + " ")+r.title} disabled={busy||!number||number===selected.length} onClick={()=>move(r.id,1)}><ArrowDown/></button>
              </div>
            })}
          </div>
          <div className="adk-handoff-options">
            {['subject','work'].includes(anchor.kind)&&anchor.data&&<label><input type="checkbox" checked={notes} disabled={busy} onChange={e=>include(e.target.checked)}/>{anchor.kind==='work'?uiText("将交付要求、工作记录和未完成步骤写入 Word 清单"):uiText("将研究范围和各页笔记写入 Word 清单")}</label>}
            {selected.some(r=>r.kind==='sheet')&&<label><input type="checkbox" checked={comparisons} disabled={busy} onChange={e=>scenarios(e.target.checked)}/>{uiText("在 Excel 副本中附上已存试算的方案对照，保留基准输入")}</label>}
            <small>{uiText("按左侧编号打包，可用箭头调整顺序。保留可编辑文稿、演示备注、表格公式和来源批注。工作簿中的图表可在 Excel 内编辑，需要单独图片时另选图版。下载仅在本机生成，不外发，也不改变采用状态。")}</small>
          </div>
        </>}
      </div>
      <footer>
        {error&&<span role="alert">{error}</span>}
        {busy&&<span className="adk-ellipsis" role="status">{progress}</span>}
        <button className="adk-btn" onClick={close}>{busy?uiText("停止打包"):receipt?uiText("完成"):uiText("取消")}</button>
        {!receipt?<button className="adk-btn adk-primary" disabled={busy||!selected.length||picked.size!==selected.length} onClick={()=>void build()}><Download/>{uiText("下载 ZIP")}</button>:
          !readOnly&&<button className="adk-btn adk-primary" onClick={()=>keep(receipt)}><FileText/>{uiText("留存交接清单")}</button>}
      </footer>
    </div>
  </Modal>
}
