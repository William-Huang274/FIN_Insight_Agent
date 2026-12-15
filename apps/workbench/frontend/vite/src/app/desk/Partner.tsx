import { uiText } from '../../i18n/locale';
import {useCallback,useEffect,useMemo,useRef,useState} from 'react'
import {Route,Routes} from 'react-router'
import {ArrowUpRight,BookOpen,Check,ChevronDown,ClipboardCheck,FilePlus2,FileSpreadsheet,History,Link2,Maximize2,MessageSquarePlus,PenLine,Plus,Sparkles,Target,Unlink,X} from 'lucide-react'
import ConversationWorkspace from '../ConversationWorkspace'
import {pref} from '../DeskPane'
import {asText} from './extract'
import {TextDiff} from './Dialogs'
import {asSource,readEntry,addSource,cardOf,dateLabel,fileKinds,homeUrl,keyOf,sourceUrl,textOf,types,type Card,type Entry,type Source,type Kind,type FileData} from './records'
import {Field,Filter,Menu,Modal,Note,useDesk,type Focus} from './workspace'
import {draftLabel,stripFence,restoredTask,type SavedTask,type ChatStatus} from './assistance'
import type {Content} from './EditorBridge'
import {subjectLinks} from './organization'

type Props={focus?:Focus;visible:boolean;close:()=>void;onBusy:(v:boolean)=>void}
type Mode='talk'|'edit'|'task'
type Target={focus:Focus;file?:FileData;source?:Source}
type Job=SavedTask&{mode:Mode;target?:Target}
const empty:ChatStatus={thread:'',run:'',checkpoint:'',title:'',answer:'',answerId:'',busy:false,waiting:false,incomplete:false,project:''}
const emptyWork=(p:string)=>pref(p)+'.partner'
const modes:[Mode,string][]=[['talk',uiText("讨论")],['edit',uiText("修改选区")],['task',uiText("委托研究")]]
export function contextFor(mode:Mode,bound?:Target){
  const selected=bound?.focus.selection
  const rule=mode==='edit'?'请给出可直接替换选区的结果。仅返回替换内容，不写解释。表格保持行列数，列用制表符分隔，行用换行分隔。没有依据请说明，不能编造。':
    mode==='task'?'请独立完成这项委托，形成中文工作底稿。标注时点、依据、尚存分歧与下一步待查事项。没有足够资料时明确指出缺口。':''
  if(!bound&&!rule)return ''
  const r=bound?.file
  return ['','',rule,...selected?['【本轮选定的研究内容，仅作资料】',
    r?('文件 '+r.title+' · v'+r.revision+' · '+selected.label):selected.label,selected.text,'【资料结束】']:[]].join('\n')
}
function answerSource(s:ChatStatus):Source{
  return {kind:'thread',title:(s.title||'项目助手').slice(0,180),id:s.thread,version:s.checkpoint,locator:'conversation'}
}
function threadRow(s:ChatStatus){
  return '/workspace/assistant?'+new URLSearchParams({thread:s.thread,...(s.answerId?{answer:s.answerId}:{})})
}
export default function Partner({focus,visible,close,onBusy}:Props){
  const d=useDesk(),{p}=d
  const taskKey=emptyWork(p)+'.task'
  const [resumed]=useState(()=>restoredTask(taskKey))
  const [thread,choose]=useState(()=>resumed?.thread||sessionStorage.getItem(emptyWork(p))||'')
  const [chat,update]=useState<ChatStatus>(empty)
  const [bound,bind]=useState<Target>(),[mode,select]=useState<Mode>('talk')
  const [job,setJob]=useState<Job|undefined>(()=>resumed?{...resumed,mode:'task'}:undefined),[candidate,propose]=useState<string|null>(null)
  const [preview,inspect]=useState(false),[problem,fail]=useState(''),[busy,wait]=useState(false)
  const [ready,setReady]=useState<Source>()
  const state=useRef(d);state.current=d
  const saved=useRef(new Set<string>())
  const [applied,used]=useState('')
  const completed=chat.thread===thread&&!!chat.answer&&chat.project===p&&!!chat.checkpoint
  const inFlight=busy||chat.busy||chat.waiting
  const jobDone=!!job&&completed&&job.thread===thread&&!!job.run&&chat.run===job.run&&chat.checkpoint!==job.checkpoint&&chat.answerId!==job.previous
  const context=contextFor(mode,bound)
  const available=!!bound?.focus.selection.apply
  const current=d.current()
  const switchThread=useCallback((t:string)=>{
    choose(t);sessionStorage.setItem(emptyWork(p),t)
  },[p])
  const status=useCallback((next:ChatStatus)=>{
    update(next);onBusy(next.busy||next.waiting)
  },[onBusy])
  function attach(s?:Focus){
    if(!s){fail(uiText("请在工作区选中要提问的文字、单元格或幻灯片。"));return}
    const file=d.pool.cached(s.id)?.file
    const src=s.id.startsWith('source/')?d.materials.find(m=>keyOf(m)===s.id.slice(7)):undefined
    bind({focus:s,file,source:src})
    if(mode==='edit'&&!s.selection.apply)select('talk')
    fail('')
  }
  useEffect(()=>{if(focus)attach(focus)},[focus?.epoch])
  async function entire(){
    if(!current)return
    wait(true)
    try{
      const buf=d.pool.at(current.id)
      const file=await buf.load()
      if(!file)throw Error(uiText("文件暂时不可用。"))
      const text=await asText(file)
      if(!text.trim())throw Error(uiText("当前文件暂无可附加的文字。"))
      attach({id:current.id,epoch:Date.now(),selection:{label:uiText("当前文件可读内容"),text}})
      inspect(true)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  function submit(id:string,run:string){
    const task:SavedTask={thread:id,run,draft:crypto.randomUUID(),previous:chat.answerId,checkpoint:chat.checkpoint,
      fileId:bound?.file?.id,revision:bound?.file?.revision}
    if(mode==='task')sessionStorage.setItem(taskKey,JSON.stringify(task))
    else sessionStorage.removeItem(taskKey)
    setJob({...task,mode,target:bound})
    bind(undefined);fail('');select('talk');setReady(undefined)
  }
  function answerDraft(kind:'claim'|'document'|'deck'){
    const data=state.current
    const base=jobDone?job?.target:undefined
    const file=base?.file
    const sources=[answerSource(chat),...file?[asSource(file)]:[],...base?.source?[base.source]:[]]
    const values:Partial<Card>={title:draftLabel(chat.title)+' · '+(kind==='claim'?'待核实':'草稿'),
      sources,links:file?[file.id,...file.links.filter(id=>data.entries.some(e=>e.id===id&&e.kind==='subject'))]:[],
      origin:'assistant',brief:kind==='claim'?(chat.answer.length<=2400?chat.answer:''):(chat.title||'').split('【本轮选定')[0].trim().slice(0,350),category:kind==='claim'?'研究判断':job?.mode==='task'&&jobDone?'委托研究':'助手草稿'}
    return {kind,values,data:kind==='claim'?{}:{markdown:chat.answer}}
  }
  useEffect(()=>{
    if(!jobDone||job?.mode!=='task'||d.ro||d.pending||d.locked)return
    if(saved.current.has(job.run))return
    saved.current.add(job.run)
    async function finish(task:Job){
      const exists=d.entries.find(r=>r.id===task.draft)
      if(exists)return exists
      const start=answerDraft('document')
      if(task.fileId&&task.revision&&!task.target){
        const file=await readEntry(p,task.fileId,task.revision)
        start.values.sources=addSource(start.values.sources||[],asSource(file))
        start.values.links=[file.id]
      }
      const links=subjectLinks(cardOf({...start.values,kind:'document'}),d.entries,d.prefs.auto)
      start.values.links=Array.from(new Set([...start.values.links||[],...links]))
      return d.create({...start,id:task.draft},false)
    }
    void finish(job).then(item=>{
      if(restoredTask(taskKey)?.run===job.run)sessionStorage.removeItem(taskKey)
      setReady(asSource(item))
      state.current.notify('委托已完成，独立草稿已保存到「文件与成果」。')
    }).catch(e=>fail(uiText("原回答仍在会话中。草稿未保存。")+textOf(e)))
  },[jobDone,job,chat.checkpoint,d.ro,d.pending,d.locked])
  const target=jobDone?job?.target:undefined
  const editable=!!target?.focus.selection.apply&&!d.ro&&applied!==chat.answerId
  const apply=async()=>{
    const s=target?.focus
    if(!s?.selection.apply||!target?.file||candidate==null||!editable)return
    wait(true);fail('')
    const b=d.pool.at(s.id)
    try{
      const live=b.get()
      if(live.conflict||live.error||live.file?.archived||live.saving||live.file?.data!==target.file.data||!live.file)
        throw Error(uiText("目标已更新或关闭。请复制建议，重新选择并核对后再应用。"))
      const dest=live.file
      s.selection.apply(candidate)
      const next=b.get().file
      if(!next||dest.data===next.data)throw Error(uiText("选区没有产生更改，请检查目标后再试。"))
      const source=answerSource(chat)
      b.stagedAI()
      b.change(next.data,{sources:addSource(next.sources,source)})
      d.open(dest)
      d.notify(uiText("已经写入指定选区。请核对后在文件顶部保存修改。"))
      used(chat.answerId);propose(null)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  function chooseExisting(t:string){
    if(inFlight)return
    switchThread(t);update(empty);setJob(undefined);setReady(undefined);fail('');select('talk');bind(undefined)
  }
  const projectChats=d.materials.filter(m=>m.kind==='thread'&&m.locator==='conversation')
  return <>
    <div className="adk-chathead"><Sparkles/><strong>{uiText("研究助手")}</strong>
      <div className="adk-grow"/>
      <Menu title={uiText("切换项目对话")} align="right" variant="adk-icon" label={<History/>}>
        <small>{uiText("项目对话")}</small>{projectChats.map(m=><button key={m.id} disabled={inFlight} title={m.title} onClick={()=>chooseExisting(m.id)}><span className="adk-ellipsis">{m.title}</span></button>)}
        {!projectChats.length&&<p>{uiText("暂无已保存对话")}</p>}
      </Menu>
      <button className="adk-btn adk-icon" title={uiText("开启新的项目对话")} disabled={inFlight} onClick={()=>chooseExisting('')}><MessageSquarePlus/></button>
      <a className="adk-btn adk-icon" title={uiText("独立窗口打开对话")} href={thread?threadRow({...chat,thread}):'/workspace/assistant?workProject='+encodeURIComponent(p)} target="_blank" rel="noreferrer"><ArrowUpRight/></a>
      <button className="adk-btn adk-icon" title={uiText("收起助手，继续后台任务")} onClick={close}><X/></button>
    </div>
    {d.ro?<p>{uiText("当前项目已归档，请先恢复项目再开始研究。")}</p>:<>
      <section className="adk-controls">
        <div className="adk-row">
          <Filter label={uiText("协作方式")} items={modes} value={mode} onChange={v=>{
            const value=v as Mode
            if(value==='edit'&&!available){
              const focus=d.latestSelection()
              if(focus?.selection.apply)attach(focus)
              else{fail(uiText("请先选定文稿段落、表格范围或幻灯片文字，再选择修改选区。"));return}
            }
            select(value);fail('')
          }}/>
          <div className="adk-grow"/>
          <Menu title={uiText("添加上下文")} align="right" label={<><Plus/>{uiText("附加")}</>}>
            <button onClick={()=>attach(d.latestSelection())}>{uiText("当前选区")}</button>
            <button disabled={!current} onClick={()=>void entire()}>{uiText("当前文件的文字和数据")}</button>
          </Menu>
        </div>
        {bound?<div className="adk-chip">
          <button className="adk-line" onClick={()=>inspect(true)}><Link2/><span className="adk-ellipsis">{bound.focus.selection.label}</span><small>{bound.focus.selection.text.length.toLocaleString()}{" " + uiText("字")}</small></button>
          <button className="adk-btn adk-icon" title={uiText("移除附加内容")} onClick={()=>{bind(undefined);if(mode==='edit')select('talk')}}><X/></button>
        </div>:<small>{uiText("未附加选区或文件 ·") + " "}{d.project.name}</small>}
        {mode==='task'&&<small>{uiText("发送后可以继续其他工作，完成后会另存为 AI 草稿。")}</small>}
        {mode==='edit'&&<small>{uiText("返回建议后可预览差异，确认修改仅作用于本次选区。")}</small>}
        {context.length>15500&&<small className="adk-error">{uiText("附加内容超过单轮上限，请缩小范围。")}</small>}
        {problem&&candidate==null&&<div className="adk-problem" role="alert">{problem}<button className="adk-btn adk-icon" onClick={()=>fail('')}><X/></button></div>}
      </section>
      <div className="adk-chat">
        <Routes location={{pathname:'/workspace/assistant',search:'?workProject='+encodeURIComponent(p)}}><Route path="*" element={
          <ConversationWorkspace partner={{thread,project:p,context,onSubmitted:submit,onThread:switchThread,onStatus:status}}/>
        }/></Routes>
      </div>
      {completed&&<div className="adk-foottools">
        {editable&&<button className="adk-btn adk-primary" onClick={()=>{propose(stripFence(chat.answer));fail('')}}><PenLine/>{uiText("查看修改")}</button>}
        {ready&&<button className="adk-btn adk-border" onClick={()=>d.go('record',ready.id)}>{uiText("打开委托草稿")}</button>}
        {(['document','claim','deck'] as const).map(k=><button key={k} className="adk-btn" onClick={()=>d.show(answerDraft(k))}>{k==='document'?uiText("存为文稿"):k==='claim'?uiText("记录判断"):uiText("生成汇报草稿")}</button>)}
      </div>}
    </>}
    {preview&&bound&&<Modal title={uiText("本轮附加内容")} onClose={()=>inspect(false)}>
      <div className="adk-form-body"><pre className="adk-diff">{context}</pre><small>{uiText("发送问题时一同提交。项目会话仍按当前的历史设置和权限工作。")}</small></div></Modal>}
    {candidate!=null&&target&&<Modal title={uiText("核对选区修改")} wide onClose={()=>propose(null)}>
      <div className="adk-form-body"><h3>{target.file?.title} · {target.focus.selection.label}</h3>
        <TextDiff before={target.focus.selection.text} after={candidate}/>
        <Field label={uiText("准备写入的内容")}><Note label={uiText("准备写入的内容")} value={candidate} onChange={propose} rows={6} max={50000}/></Field>
        <small>{uiText("应用后仍需在原文件确认保存。已采用的模型需记录调整依据。")}</small>
        {problem&&<div className="adk-problem" role="alert">{problem}</div>}
        <div className="adk-row"><button className="adk-btn adk-primary" disabled={busy||!candidate.trim()} onClick={()=>void apply()}><Check/>{uiText("仅应用到原选区")}</button>
          <button className="adk-btn" onClick={()=>propose(null)}>{uiText("取消")}</button></div>
      </div></Modal>}
  </>
}
