import { uiText } from '../../i18n/locale';
import {useEffect,useRef,useState} from 'react'
import {ArrowRight,FileText,BookOpen,ShieldCheck,ScrollText,RefreshCw} from 'lucide-react'
import {conversationRequest} from '../../api/conversationRequest'
import {assetRequest} from '../../api/assetWorkspace'
import {root} from './records'
import {accountOf,choices,findGrant} from '../../api/modelAccess'
import {money,modelName,parseMicros} from '../../api/modelDisplay'
import {useSponsorship} from '../Sponsorship'
import {useModelAccess} from '../ModelAccessContext'
import {asSource,cardOf,readEntry,textOf,type Entry,type FileData,type Source} from './records'
import {Modal,useDesk} from './workspace'
import {Title} from './Overview'
import {ResearchDiscovery} from './ResearchDiscovery'
import {roles,currentStep,changeStage,assess,budgetProblem,researchPrompt,type Cycle,type Reply,type Stage} from './cyclePlan'
import './cycle.css'
import DeliveryReview,{fixedDraft} from './DeliveryReview'

type Saved=FileData&{data:{researchCycle:Cycle}}
const category='深度研究'
const icons=[BookOpen,ShieldCheck,ScrollText]
const identifiers=/^[a-f0-9-]{36}$/i
const stageText={ready:uiText("待开始"),reserved:uiText("待核对提交"),running:uiText("已提交"),failed:uiText("需处理"),done:uiText("已归档")}
const newStages=()=>roles.map<Stage>(r=>({model:r.model,limit:Number(r.cap)*1000000,state:'ready'}))
const next=(ms:number)=>new Promise<void>(resolve=>window.setTimeout(resolve,ms))
function readCycle(file:FileData){
  const c=file.data.researchCycle as Cycle
  if(file.kind!=='work'||file.archived||!c?.question||c.stages?.length!==3||
    c.stages.some(s=>!roles.some(r=>r.model===s.model)||!Object.prototype.hasOwnProperty.call(stageText,s.state)||
      (!!s.thread&&!identifiers.test(s.thread))||!!s.document&&!identifiers.test(s.document)))
    throw Error(uiText("此工作没有可恢复的深度研究记录。"))
  return file as Saved
}
export default function ResearchCycle({id,visible}:{id:string;visible:boolean}){
  const d=useDesk(),p=d.p
  const [work,setWork]=useState<Saved>(),[question,setQuestion]=useState(''),[busy,setBusy]=useState(false)
  const [origin,setOrigin]=useState<Entry>()
  const [models,setModels]=useState<string[]>(roles.map(r=>r.model)),[caps,setCaps]=useState<string[]>(roles.map(r=>r.cap))
  const [note,setNote]=useState(''),[excerpts,setExcerpts]=useState<string[]>(),[watch,setWatch]=useState(false)
  const [confirm,review]=useState(false)
  const live=useRef(false),running=useRef(false),stop=useRef(false)
  const queue=work?.data.researchCycle
  const [books,permitBooks]=useState(false)
  const [background,setBackground]=useState(true),[catalog,setCatalog]=useState(false)
  const [job,setJob]=useState<{status:string;note:string;revision:number}>()
  const delegated=!!queue?.background
  const endpoint=root(p)+'/cycles/'
  useEffect(()=>{
    if(!delegated||!work||!visible)return
    let cancelled=false,timer:number
    const tick=async()=>{
      try{
        const info=await assetRequest<NonNullable<typeof job>>(endpoint+work.id)
        if(cancelled)return
        if(info.revision!==work.revision){
          const updated=readCycle(await readEntry(p,work.id))
          if(cancelled)return
          setWork(updated)
          if(info.status==='done')d.refresh()
        }
        setJob(info)
        setNote(v=>v.startsWith('进度暂不可用')?'':v)
        if(info.status!=='active')return
      }catch{if(!cancelled)setNote(uiText("进度暂不可用，后台任务不受影响。正在重查。"))}
      if(!cancelled)timer=window.setTimeout(tick,8000)
    }
    void tick()
    return ()=>{cancelled=true;window.clearTimeout(timer)}
  },[delegated,work?.id,work?.revision,visible,endpoint])
  const {account}=useModelAccess()
  const funding=useSponsorship({enabled:true,preferOrganization:true,disabled:busy||!!queue?.project,fixed:queue?.project?{project_id:queue.project}:undefined})
  const project=queue?.project||funding.sponsor?.project_id||''
  const grant=findGrant(account.data,project)
  const available=grant?accountOf(grant,'openai')?.available_micros:null
  const options=grant?choices(grant,'conversation'):[]
  const stages=queue?.stages||newStages().map((s,i)=>({...s,model:models[i],limit:parseMicros(caps[i])||0}))
  const index=queue?currentStep(queue):0
  const active=stages[index]
  const total=stages.reduce((v,s)=>v+s.limit,0)
  const records=d.entries.filter(e=>e.kind==='work'&&e.category===category)
  const resumeBackground=delegated&&job?.status==='blocked'&&active?.state==='failed'&&index>0
  const pending=stages.map((s,i):Stage=>resumeBackground&&i===index?{...s,state:'ready'}:s)
  const limitWarning=budgetProblem(pending,available)
  const warning=!project||funding.sponsor?.preferred_execution_id?uiText("请选择不关联原会话的项目资助。"):
    limitWarning|| (pending.some(s=>s.state==='ready'&&!options.some(o=>o.model.id===s.model&&o.ready))?uiText("请在模型与额度中核对所选模型的权限。"):'')
  useEffect(()=>{
    live.current=true;stop.current=false
    let active=true
    if(id.startsWith('verify-')&&identifiers.test(id.slice(7))){
      readEntry(p,id.slice(7),1).then(row=>{
        if(!active)return
        const data=row.data.budgetCase as {year?:string;name?:string}|undefined
        if(row.id!==id.slice(7)||row.revision!==1||row.kind!=='document'||row.archived||!data?.name||!/^20\d\d$/.test(data.year||''))throw Error(uiText("无法核对年度复核稿。"))
        setOrigin(row)
        setQuestion(data.name.slice(0,90)+' '+data.year+' 年的扩建靠经营现金能否覆盖？相对上年是改善还是恶化？请独立核实设备交付、现金购建、应付款、非现金租赁和客户承担部分，核对不同基期能否改变方向。明确区分预算、现金收付和承诺，不足以定量的项目留空。给出最能推翻当前判断的证据和下次核验门槛。')
      }).catch(e=>{if(active)setNote(textOf(e))})
    }else if(id)readEntry(p,id).then(readCycle).then(v=>{if(active)setWork(v)}).catch(e=>{if(active)setNote(textOf(e))})
    return ()=>{active=false;live.current=false;stop.current=true}
  },[p,id])
  useEffect(()=>{if(!visible)stop.current=true},[visible])
  const base=()=>({question:question.trim(),project,stages,workbook_access:books})
  async function savePlan(c:Cycle,old?:Saved,ref?:Source,parent?:Saved){
    const done=c.stages.every(s=>s.state==='done')
    const data={...old?.data,researchCycle:c,steps:c.stages.map((s,i)=>({id:String(i),label:roles[i].name,done:s.state==='done'}))}
    const card=cardOf(old||{kind:'work',title:c.question.slice(0,72),brief:c.question,category})
    card.state=done?'review':'active'
    if(!old&&!parent&&origin)card.links=[origin.id]
    if(ref)card.sources=[...card.sources,ref]
    if(parent){
      card.title='续研｜'+card.title
      card.links=[parent.id]
      card.sources=parent.sources.filter(r=>c.stages.some(s=>s.state==='done'&&
        (r.kind==='entry'&&r.id===s.document||r.kind==='thread'&&r.id===s.thread)))
    }
    const result=await d.write({id:old?.id||crypto.randomUUID(),base:old?.revision||0,card,data,reason:done?'三份草稿已留存，待研究员核实':'更新研究进度'})
    const saved={...result,data}
    if(live.current)setWork(saved)
    return saved
  }
  async function act(fn:()=>Promise<void>){
    if(running.current)return
    running.current=true;stop.current=false;setNote('');setBusy(true)
    try{await fn()}catch(e){if(live.current)setNote(textOf(e))}
    finally{running.current=false;if(live.current){setBusy(false);setWatch(false)}}
  }
  async function reviewInputs(c:Cycle,file:Saved){
    return Promise.all(c.stages.slice(0,2).map(async s=>{
      if(!s.document||!s.revision)throw Error(uiText("请先核对前两稿。"))
      return (await fixedDraft(p,file,s)).body
    }))
  }
  async function run(auto:boolean){
    if(resumeBackground&&work&&auto){
      const saved=await assetRequest<{id:string}>(endpoint+work.id+'/continue','POST',{revision:work.revision,confirm:true})
      d.go('cycle',saved.id)
      d.refresh()
      return
    }
    if(!work&&background&&auto){
      const key=crypto.randomUUID()
      const saved=await assetRequest<{id:string}>(endpoint+'start','POST',{
        id:key,project,question:question.trim(),origin:origin?.id,catalog,...(books?{workbook_access:true}:{}),confirm:true,
        stages:stages.map(({model,limit})=>({model,limit}))
      })
      setWork(readCycle(await readEntry(p,saved.id)))
      d.go('cycle',saved.id)
      d.refresh()
      return
    }
    let file=work||await savePlan(base())
    for(;;){
      let c=file.data.researchCycle
      const i=currentStep(c)
      if(i<0||stop.current||!live.current)return
      let s=c.stages[i]
      if(s.state==='ready'){
        if(warning||!project||project!==c.project)throw Error(warning||uiText("请重新核对资助。"))
        const originals=i===2?await reviewInputs(c,file):[]
        let message=''
        try{
          if(i===2&&excerpts&&excerpts.some((v,k)=>!v.trim()||!originals[k].includes(v)))throw Error(uiText("请从原稿中保留一段连续原文。"))
          message=researchPrompt(c.question,i,i===2&&excerpts?excerpts:originals)
        }catch(e){if(!excerpts&&i===2)setExcerpts(originals);throw e}
        if(stop.current||!live.current)return
        // The workspace accepts byte-identical saves as idempotent. Competing
        // tabs must have distinct reservations so only one can advance.
        c={...c,project}
        file=await savePlan(changeStage(c,i,{state:'reserved',intent:crypto.randomUUID()}),file)
        if(!live.current||stop.current){await savePlan(c,file);return}
        let result:{thread_id:string;run_id:string}
        try{result=await conversationRequest<typeof result>('',{
          message,personal_project_id:p,exclude_research_history:i>0,...(i===0&&c.workbook_access?{workbook_access:true}:{}),permission_mode:'request_standard',
          sponsorship:{project_id:project,model:s.model,session_limit_micros:s.limit,reasoning_effort:'high'}
        })}catch(e){
          if([400,401,403,422].includes((e as {status?:number}).status||0))await savePlan(c,file)
          throw e
        }
        if(!identifiers.test(result.thread_id)||!identifiers.test(result.run_id))throw Error(uiText("无法核对请求编号。请在会话列表确认，勿重复提交。"))
        c=changeStage(c,i,{state:'running',thread:result.thread_id,run:result.run_id})
        s=c.stages[i]
        try{file=await savePlan(c,file,{kind:'thread',id:result.thread_id,title:roles[i].name,locator:result.run_id})}
        catch{throw Error((uiText("会话已提交，未能写入工作计划。请在项目会话中核对") + " ")+result.thread_id+uiText("，不要再次发送。"))}
      }
      if(s.state!=='running'||!s.thread)throw Error(uiText("该步骤不能重复提交。"))
      setWatch(true)
      let attempt=0,snapshot='',conflicts=0
      for(;;){
        if(stop.current||!live.current)return
        if(document.hidden){await next(4000);continue}
        let reply:Reply&{snapshot?:string;view?:string}
        try{
          reply=await conversationRequest('/'+s.thread+'?view=latest'+(snapshot?'&snapshot='+encodeURIComponent(snapshot):''))
        }catch(e){
          // A run may complete between the backend's two authorization reads.
          // Recheck only the read, with a fresh snapshot, never a model POST.
          if((e as {status?:number}).status!==409||conflicts>=3)throw e
          snapshot=''
          setNote(uiText("会话正在更新，重新核对本次版本…"))
          await next(800*2**conflicts++)
          continue
        }
        conflicts=0
        if(!live.current||stop.current)return
        if(snapshot&&reply.view==='unchanged'&&reply.snapshot===snapshot&&reply.thread_id===s.thread){await next(15000);continue}
        snapshot=reply.snapshot||''
        const final=assess(reply,s,p)
        if(!final){setNote(roles[i].name+'进行中 · 已保存 '+reply.messages.filter(m=>m.role==='assistant').length+' 条回答');await next(Math.min(20000,6000+3000*attempt++));continue}
        let doc:Entry|undefined
        if(final.answer){
          const origin:Source={kind:'thread',id:s.thread,title:roles[i].name,version:final.checkpoint,locator:s.run}
          const title=(final.ok?'':(uiText("未定稿 ·") + " "))+roles[i].name+'｜'+c.question.slice(0,58)
          const card=cardOf({title,kind:'document',category,origin:'assistant',links:[file.id],sources:[origin,...(i===2?file.sources.filter(r=>r.kind==='entry'):[])],
            brief:final.ok?'模型草稿，待研究员复核。':'阶段记录，不能作为终稿。'})
          doc=await d.write({id:s.thread,base:0,card,action:'assistant',data:{markdown:final.answer},reason:'保留本次研究原稿'})
        }
        c=changeStage(c,i,{state:final.ok?'done':'failed',document:doc?.id,revision:doc?.revision,checkpoint:final.checkpoint,warning:final.warning})
        file=await savePlan(c,file,doc&&asSource(doc))
        setNote(final.warning||roles[i].name+'已保存')
        if(!final.ok||!auto||stop.current||!live.current||document.hidden)return
        break
      }
    }
  }
  const todo=pending.filter(s=>s.state==='ready')
  const cost=todo.reduce((n,s)=>n+s.limit,0)
  const block=d.ro||d.locked||!!(id&&!work&&!origin)||busy
  const draft=stages[2].document
  const openFile=(sid:string)=>d.go('record',sid)
  if(id&&!work&&!origin)return <div className="adk-page rc-page"><p role="status">{note||uiText("正在读取保存的研究计划…")}</p></div>
  return <div className="adk-page rc-page">
    {confirm&&visible&&<Modal title={uiText("核对研究委托")} onClose={()=>review(false)}>
      <section className="rc-box">
        <h2>{todo.length}{" " + uiText("个新会话 · 合计上限") + " "}{money(cost,'USD')}</h2>
        {pending.map((s,i)=>s.state==='ready'&&<p key={i}>{roles[i].name}　{modelName(s.model)}　{money(s.limit,'USD')}</p>)}
        {resumeBackground&&<p>{uiText("另建后台委托，沿用已完成的固定版本，从")}{roles[index].name}{uiText("开始。原会话和已结费用保留，关闭页面后仍会执行。")}</p>}
        <p>{uiText("使用当前项目资助。反方不接收主稿。审稿会接收两份固定稿或你选定的节选。失败将停止，已用额度按实际结算。")}</p>
        {(queue?.workbook_access??books)&&<p>{uiText("已授权主研查阅工作簿并创建待核副本，不替换原件。")}</p>}
        {!work&&background&&<p>{uiText("确认后由后台执行，关闭页面仍会按上限派发。")}{catalog?uiText("本次主研会话可自主检索本项目的锁定预测、分歧、AI 初稿及历史回放正文，不开放个人编辑稿。"):uiText("沿用已有授权摘要范围。")}</p>}
        <div className="rc-actions"><button data-focus className="adk-btn adk-border" onClick={()=>review(false)}>{uiText("返回修改")}</button>
          <button className="adk-btn adk-primary" disabled={block||!!warning||account.busy||funding.blocked||funding.loading} onClick={()=>{review(false);void act(()=>run(true))}}>{uiText("确认委托")}</button></div>
      </section>
    </Modal>}
    <Title title={uiText("深度研究")} crumb={uiText("研究首页 / 专题交付")}>
      <button className="adk-btn adk-border" disabled={busy} onClick={()=>d.go('home')}>{uiText("返回首页")}</button>
      {work&&<button className="adk-btn adk-border" disabled={busy} onClick={()=>d.open(work)}>{uiText("查看工作计划")}</button>}
      {work&&<button className="adk-btn adk-primary" disabled={busy} onClick={()=>{if(id)d.go('cycle');else{setQuestion('');setWork(undefined);setNote('');setExcerpts(undefined)}}}>{uiText("新建研究")}</button>}
    </Title>
    <div className="rc-grid"><div className="rc-main">
    <section className="rc-box">
      <h2>{queue?uiText("本次研究问题"):uiText("准备回答什么问题？")}</h2>
      {origin&&!queue&&<p>{uiText("来自「")}{origin.title}{uiText("」初版。只预填问题，不附金额或复核结论。主研可按需查找项目资料，反证步骤隔离项目历史。提交前可编辑。")}</p>}
      {queue?<p className="rc-question">{queue.question}</p>:<textarea maxLength={2200} disabled={block} aria-label={uiText("研究问题")} placeholder={uiText("至少 10 字。例如，云业务利润上升后，明年的扩建压力会减轻吗？请比较预算与原始披露。")} value={question} onChange={e=>setQuestion(e.target.value)}/>}
      {!queue&&<ResearchDiscovery project={p} question={question}/>}
      <div className="rc-stages">{stages.map((s,i)=>{
        const Icon=icons[i]
        return <section key={i} className={'rc-stage '+(index===i?'current ':'')+s.state}>
          <header><Icon size={20}/><span>0{i+1}　{roles[i].name}</span><small>{stageText[s.state]}</small></header>
          <p>{roles[i].hint}</p>
          {queue?<div>{modelName(s.model)} · {money(s.limit,'USD')}</div>:<>
          <select aria-label={roles[i].name+uiText("模型")} disabled={block} value={models[i]} onChange={e=>setModels(models.map((v,k)=>k===i?e.target.value:v))}>
            {['gpt-6.3-astra','gpt-6.2-sol'].map(m=><option key={m} value={m}>{modelName(m)}</option>)}
          </select>
          <label>{uiText("上限 USD") + " "}<input disabled={block} inputMode="decimal" aria-label={roles[i].name+uiText("美元上限")} value={caps[i]} onChange={e=>setCaps(caps.map((v,k)=>k===i?e.target.value:v))}/></label></>}
          {s.thread&&<a target="_blank" rel="noopener" href={'/workspace/assistant?thread='+s.thread}>{uiText("原会话 ↗")}</a>}
          {s.document&&<button className="adk-btn adk-border" disabled={busy} onClick={()=>openFile(s.document!)}><FileText/>{s.state==='failed'?uiText("阶段底稿"):uiText("打开文稿")}</button>}
        </section>
      })}</div>
      {index===2&&excerpts&&excerpts.map((v,k)=><label key={k}>{roles[k].name}{uiText("送审节选")}<textarea aria-label={uiText("送审")+k} value={v} onChange={e=>setExcerpts(excerpts.map((t,j)=>k===j?e.target.value:t))}/></label>)}
      {index===-1&&draft?<div className="rc-finish"><strong>{uiText("报告已生成 · 待你审阅")}</strong>
        <button className="adk-btn adk-primary" onClick={()=>openFile(draft)}>{uiText("编辑研究报告")}<ArrowRight/></button>
        <button className="adk-btn adk-border" onClick={()=>d.show({kind:'forecast',values:{links:[work!.id,draft],sources:work!.sources.filter(s=>s.id===draft)}})}>{uiText("锁定预测")}</button>
        <button className="adk-btn adk-border" onClick={()=>d.show({kind:'claim',values:{links:[work!.id,draft],sources:work!.sources.filter(s=>s.id===draft)}})}>{uiText("记录判断与分歧")}</button></div>:<>
      {funding.panel}
      {!work&&<div className="rc-delegate">
        <label><input type="checkbox" checked={background} disabled={busy} onChange={e=>setBackground(e.target.checked)}/>{uiText("后台执行三步，关闭页面后继续")}</label>
        <label><input type="checkbox" checked={books} disabled={busy} onChange={e=>permitBooks(e.target.checked)}/>{uiText("允许主研检索本项目工作簿、读取公式与假设并新建回测副本。相关内容会发给所选模型，反方不读取项目历史。")}</label>
        {background&&<label><input type="checkbox" checked={catalog} disabled={busy} onChange={e=>setCatalog(e.target.checked)}/>{uiText("允许主研会话检索本项目已锁定预测、分歧、AI 初稿及历史回放原文")}</label>}
      </div>}
      <p className="rc-balance">{uiText("三步累计上限") + " "}<b>{money(total,'USD')}</b>{" " + uiText("可用") + " "}{money(available,'USD')}{" " + uiText("高推理强度 · 按实际使用结算")}</p>
      {!busy&&active?.state==='ready'&&warning&&<p className="rc-notice">{warning}</p>}
      {active?.state==='reserved'&&<p className="rc-notice">{uiText("提交结果未确认。请核对项目会话和用量，未自动重发。")}</p>}
      {active?.warning&&<p className="rc-notice">{active.warning}</p>}
      <div className="rc-actions">
        {delegated&&job?.status!=='paused'&&job?.status!=='blocked'?<>
          <strong>{uiText("后台执行")}</strong>
          {job?.status==='active'&&<button className="adk-btn adk-border" disabled={block} onClick={()=>act(async()=>{
            setJob(await assetRequest<NonNullable<typeof job>>(endpoint+work!.id+'/pause','POST',{}))
          })}>{uiText("暂停后续派发")}</button>}
        </>:busy?<button className="adk-btn adk-border" onClick={()=>{stop.current=true;setNote(uiText("已停止后续步骤。已发出的任务继续在原会话中运行。"))}}>{uiText("暂停接力")}</button>:<>
        {!work&&<button className="adk-btn adk-border" disabled={block||question.trim().length<10||stages.some(s=>!s.limit)} onClick={()=>act(async()=>{const v=await savePlan(base());d.go('cycle',v.id)})}>{uiText("仅保存计划")}</button>}
        {active?.state==='running'&&<button className="adk-btn adk-border" disabled={block} onClick={()=>void act(()=>run(false))}><RefreshCw/>{uiText("只同步当前会话")}</button>}
        {resumeBackground?<><p>{uiText("核对中断会话及费用后，可另行委托剩余步骤。已完成的稿件不再生成。")}</p>
          {warning&&<p>{warning}</p>}
          <button className="adk-btn adk-primary" disabled={block||!!warning||account.busy||funding.blocked||funding.loading} onClick={()=>review(true)}>{uiText("从")}{roles[index].name}{uiText("继续后台研究")}</button>
        </>:active?.state==='failed'&&work&&queue&&<>
          <p>{uiText("先核对原会话与用量。续研沿用已完成稿件，另存计划后仍需单独确认付费委托。")}</p>
          <button className="adk-btn adk-border" disabled={block} onClick={()=>void act(async()=>{
            await Promise.all(stages.slice(0,index).map(s=>fixedDraft(p,work,s)))
            const fresh=stages.map<Stage>((s,i)=>i<index?s:{state:'ready',model:s.model,limit:s.limit})
            const result=await savePlan({...queue,background:false,stages:fresh},undefined,undefined,work)
            setExcerpts(undefined)
            d.go('cycle',result.id)
          })}>{uiText("从")}{roles[index].name}{uiText("另建续研计划")}</button></>}
        {!resumeBackground&&!!todo.length&&['ready','running'].includes(active?.state)&&<button className="adk-btn adk-primary" disabled={block||!!warning||(!queue&&question.trim().length<10)||funding.loading||funding.blocked||account.busy} onClick={()=>review(true)}>{queue?uiText("继续至审稿"):uiText("开始三步研究")}<ArrowRight/></button>}
        </>}
      </div></>}
      <p role="status" className="rc-message">{note||(busy?(watch?uiText("等待当前会话完成…"):uiText("正在保存并核对…")):delegated?job?.note||uiText("正在核对后台进度…"):'')}</p>
    </section>
    {work&&queue&&!busy&&stages.some(s=>s.document)&&<DeliveryReview key={work.id+'/'+work.revision} work={work} cycle={queue}/>}
    <section className="rc-box"><h2>{uiText("交付与复盘")}</h2><p>{delegated||(!work&&background)?uiText("直接开始三步研究后可关闭页面。返回研究记录查看原会话、阶段稿和费用。暂停只阻止后续派发。仅保存计划不启动后台。"):uiText("此计划由当前页面接力。离开后可只同步原会话，无需重新付费。")}</p><p>{uiText("每一步都保留原会话和文稿。已有稿件可在文件与成果中编辑、导出，在跟踪与复盘中对照实际披露。只有你能确认采纳。")}</p></section>
    </div><aside className="rc-box rc-list"><h2>{uiText("项目研究记录")}</h2>
      {!records.length&&<p>{uiText("保存计划即可在此继续。仅保存不调用模型。")}</p>}
      {records.map(e=><button key={e.id} disabled={busy||e.id===work?.id} onClick={()=>d.go('cycle',e.id)}><span>{e.title}</span><small>{e.sources.filter(r=>r.kind==='entry').length}{" " + uiText("份文稿 ·") + " "}{e.updated_at.slice(0,10)}</small></button>)}
    </aside></div>
  </div>
}
