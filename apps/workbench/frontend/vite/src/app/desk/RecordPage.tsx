import { uiText } from '../../i18n/locale';
import {HandoffAction} from './HandoffDialog'
import {assessment,continuation,isPoint} from './forecastReview'
import {lazy,Suspense,useCallback,useEffect,useMemo,useRef,useState,type ReactNode} from 'react'
import {ArrowDown,ArrowLeft,ArrowRight,ArrowUp,BookOpen,ChartNoAxesCombined,Check,CheckCircle2,ChevronDown,ChevronRight,CircleHelp,ClipboardList,Clock3,Database,Download,ExternalLink,Eye,FileChartColumn,FilePlus2,FileSpreadsheet,FileText,FolderPlus,History,Layers3,Link2,LockKeyhole,MessageSquareText,MoreHorizontal,Pencil,Plus,Presentation,Save,Settings2,Sparkles,Star,Trash2,X} from 'lucide-react'
import {link} from '../../api/desk'
import {addSource,asSource,cardOf,dateLabel,fileKinds,formatNumber,includes,keyOf,origins,positions,readEntry,refOf,roleNames,sourceNames,stableKey,status,textOf,titleFor,today,types,type Card,type Entry,type FileData,type Kind,type Material,type Source} from './records'
import {categoryName,checkWork,connected,matches,subjectEvidence,markdownFor,templateMenu} from './organization'
import {Notes} from './StudyNotes'
import {notesForText} from './studyOutline'
import {useBufferState,type Buffer} from './buffers'
import {Empty,Filter,kindIcon,Menu,Modal,PickButton,SearchBox,SourceButton,useDesk} from './workspace'
import {Day,EntryRow,MaterialRow,Panel,RecordMenu,Status} from './Overview'
import type {Content,TableSeed,Figure} from './EditorBridge'

const Editors=lazy(()=>import('./Office'))
type Step={id:string;label:string;done:boolean}

export function Summary({r}:{r:Entry}){
  return <div className="adk-overview">
    <div className="adk-row"><span className="adk-tag">{categoryName(r.category)||types[r.kind]}</span>{r.origin!=='manual'&&r.origin!=='replay'&&r.category!==origins[r.origin]&&<span className="adk-tag">{origins[r.origin]}</span>}
      {r.tags.filter(t=>t!==origins[r.origin]&&t!==r.category).map(v=><span key={v} className="adk-keyword">{v}</span>)}<div className="adk-grow"/>
      {r.owner_label&&<small>{uiText("负责人") + " "}{r.owner_label}</small>}{r.due&&<small>{r.kind==='work'?uiText("交付日期"):r.kind==='forecast'?uiText("预计披露日"):uiText("核实日期")} {r.due}</small>}</div>
    {r.brief&&<p>{r.brief}</p>}
    {!!r.next_check&&r.forecast?.actual==null&&<p><b>{uiText("下次核实")}</b>　{r.next_check}</p>}
  </div>
}
function ForecastPane({row:r}:{row:Entry}){
  const d=useDesk(),f=r.forecast!,v=r.variance
  return <>
    <Panel title={f.metric} icon={LockKeyhole} action={<small>{f.period} · {f.unit}</small>}>
      <div className="adk-outcome">
        <span>{uiText("锁定预测")}<strong>{formatNumber(f.expected)}</strong><small>{uiText("信息截至") + " "}{f.as_of}</small></span>
        <span>{uiText("实际值")}<strong>{f.actual!=null?formatNumber(f.actual):'—'}</strong><small>{f.released_on?(uiText("披露于") + " ")+f.released_on:uiText("尚未回填")}</small></span>
        <span>{uiText("差额")}<strong>{v?formatNumber(v.delta):'—'}</strong><small>{v?v.pct===null?uiText("预测为 0，不计算比例"):v.pct+uiText("% · 以预测绝对值为基数"):uiText("实际值减去预测值")}</small></span>
      </div>
      <div className="adk-prose"><h3>{uiText("当时的口径与假设")}</h3><p>{f.basis}</p>
        {f.proof&&<><h3>{uiText("实际值依据")}</h3><SourceButton s={f.proof}/><p>{f.proof.locator}</p></>}
        {f.finding&&<><h3>{uiText("预期差与判断变化")}</h3><p>{f.finding}</p></>}
        {f.next_check&&<><h3>{uiText("下一步验证")}</h3><p>{f.next_check}</p></>}
      </div>
      {isPoint(r)&&<div className="adk-row">
        <button className="adk-btn adk-border" onClick={()=>d.go('track',r.id)}><ChartNoAxesCombined/>{uiText("跨期复盘")}</button>
        {!d.ro&&<>
          <button className={'adk-btn '+(v?'adk-border':'adk-primary')} onClick={()=>d.modal({mode:'review',row:r})}>{v?uiText("更正复盘"):uiText("录入实绩并复盘")}</button>
          <button className="adk-btn adk-border" disabled={!d.indexed} onClick={()=>d.show(continuation(r,d.entries))}><Plus/>{uiText("下一版预测")}</button>
          {v&&<button className="adk-btn adk-primary" disabled={!d.indexed} onClick={()=>d.show(assessment(r,d.entries))}>{uiText("从复盘记录判断")}<ArrowRight/></button>}
        </>}
      </div>}
    </Panel>
  </>
}
function Steps({file,buffer,ro}:{file:FileData;buffer:Buffer;ro:boolean}){
  const data=file.data,steps=(data.steps||[]) as Step[],[label,set]=useState('')
  const change=(list:Step[])=>buffer.change({...data,steps:list})
  return <Panel title={uiText("交付清单")} icon={ClipboardList} action={<small>{steps.filter(s=>s.done).length} / {steps.length}</small>}>
    <div className="adk-steps">{steps.map((s,i)=><div key={s.id} className="adk-row">
      <input type="checkbox" aria-label={(uiText("完成") + " ")+s.label} checked={s.done} disabled={ro} onChange={e=>change(steps.map((x,n)=>n===i?{...s,done:e.target.checked}:x))}/>
      <input className="adk-plain" value={s.label} aria-label={(uiText("步骤") + " ")+(i+1)} disabled={ro} data-done={s.done} onChange={e=>change(steps.map((x,n)=>n===i?{...s,label:e.target.value}:x))}/>
      {!ro&&<button className="adk-btn adk-icon" title={uiText("从清单移除")} onClick={()=>change(steps.filter(x=>x!==s))}><X/></button>}
    </div>)}</div>
    {!ro&&<form className="adk-row" onSubmit={e=>{e.preventDefault();if(label.trim()){change([...steps,{id:crypto.randomUUID(),label:label.trim(),done:false}]);set('')}}}>
      <input value={label} className="adk-input" placeholder={uiText("添加要完成的步骤")} onChange={e=>set(e.target.value)} aria-label={uiText("新增步骤")}/>
      <button className="adk-btn adk-border" disabled={!label.trim()}><Plus/>{uiText("添加")}</button></form>}
  </Panel>
}
export function Related({item}:{item:Entry}){
  const d=useDesk(),[scope,choose]=useState('all'),[query,search]=useState(''),[limit,more]=useState(8)
  const rows=matches(item,d.materials,d.prefs)
  const {related}=subjectEvidence(item,rows)
  const pool=related.filter(m=>includes(query,m.title,m.tags,m.folder))
  const visible=pool.filter(m=>scope==='all'||scope===m.kind||scope===m.role)
  const extra=Array.from(new Set(pool.map(m=>m.kind)))
  async function attach(m:Material){
    try{
      const buf=d.pool.at(item.id)
      const r=await buf.flush()||item
      await d.write({id:r.id,base:r.revision,card:cardOf({...r,sources:addSource(r.sources,m)}),action:'organize'})
      d.notify(uiText("已关联这个固定版本"))
    }catch(e){d.notify(textOf(e))}
  }
  return <div className="adk-stack">
    {!!item.sources.length&&<Panel title={uiText("固定依据")} count={item.sources.length}>
      {item.sources.map(s=><SourceButton key={keyOf(s)} s={s}/>)}
    </Panel>}
    {item.kind==='subject'&&<Panel title={uiText("相关项目资料")} count={pool.length} action={<button className="adk-btn adk-icon" title={uiText("自动整理设置")} onClick={()=>d.modal({mode:'preferences'})}><Settings2/></button>}>
      {related.length>0&&<SearchBox label={uiText("筛选相关资料")} value={query} onChange={search}/>}
      {extra.length>1&&<Filter label={uiText("来源类型")} value={scope} onChange={choose} items={[['all',uiText("全部")],...extra.map(k=>[k,sourceNames[k]] as [string,string])]}/>}
      {visible.slice(0,limit).map(m=><MaterialRow key={keyOf(m)} m={m} tail={!d.ro&&!item.archived&&<Menu label={<MoreHorizontal/>} title={(uiText("管理匹配") + " ")+m.title} align="right" variant="adk-icon">
        <button onClick={()=>void attach(m)}>{uiText("固定为依据")}</button>
        <button onClick={()=>void d.configure({excluded:[...d.prefs.excluded,item.id+'|'+stableKey(m)]})}>{uiText("与这个对象无关")}</button>
      </Menu>}/>)}
      {visible.length>limit&&<button className="adk-btn adk-more" onClick={()=>more(n=>n+15)}>{uiText("查看更多（剩") + " "}{visible.length-limit}）</button>}
      {!visible.length&&<small>{d.prefs.auto?uiText("没有其他名称或别名匹配。"):uiText("自动匹配已关闭。")}</small>}
    </Panel>}
  </div>
}
function RelatedWork({file}:{file:FileData}){
  const d=useDesk(),items=d.entries.filter(r=>connected(r,file))
  const [filter,setFilter]=useState('all'),[all,expand]=useState(false)
  const kinds=[...new Set(items.map(r=>r.kind))]
  const active=kinds.some(k=>k===filter)&&items.length>6?filter:'all'
  const filtered=items.filter(r=>active==='all'||r.kind===active)
  const choices:Kind[]=['document','sheet','deck','forecast','claim','work']
  if(!d.indexed)return <Panel title={uiText("相关工作与成果")}><small>{d.pending?uiText("正在核对关联内容…"):uiText("关联内容尚未取得。")}</small></Panel>
  return <Panel title={uiText("相关工作与成果")} count={items.length}>
    {items.length>6&&kinds.length>1&&<Filter label={uiText("关联内容类型")} value={active} items={[['all',uiText("全部")],...kinds.map(k=>[k,types[k],items.filter(r=>r.kind===k).length] as [string,string,number])]}
      onChange={k=>{setFilter(k);expand(false)}}/>}
    {(all?filtered:filtered.slice(0,6)).map(r=><EntryRow key={r.id} e={r} tail={r.due?<Day row={r}/>:<Status e={r}/>}/>)}
    {filtered.length>6&&<button className="adk-btn adk-more" onClick={()=>expand(!all)}>{all?uiText("收起关联"):(uiText("展开其余") + " ")+(filtered.length-6)+(" " + uiText("项"))}</button>}
    {!items.length&&<small>{uiText("还没有关联的工作或成果。")}</small>}
    {!d.ro&&!file.archived&&<div className="adk-tags">{choices.filter(k=>k!==file.kind).map(k=><button key={k} className="adk-btn adk-border" onClick={()=>d.show({kind:k,values:{links:[file.id,...file.links.filter(id=>d.entries.some(r=>r.id===id&&r.kind==='subject'))],origin:file.origin==='replay'?'replay':'manual'}})}><Plus/>{types[k]}</button>)}</div>}
  </Panel>
}
function Topic({file,buffer,ro}:{file:FileData;buffer:Buffer;ro:boolean}){
  const d=useDesk()
  const isSubject=file.kind==='subject',work=file.kind==='work'
  const ticker=file.tags.find(t=>/^[A-Z0-9.]{1,10}$/.test(t))||file.title
  const topicViews=matches(file,d.materials,d.prefs)
  const deskNodes=d.entries.filter(r=>connected(r,file))
  const relatedTopics=d.entries.filter(r=>r.kind==='subject'&&file.links.includes(r.id))
  const checkable=file.kind==='claim'||file.kind==='forecast'&&!!file.variance
  const pendingCheck=checkable&&deskNodes.find(e=>e.kind==='work'&&e.category==='日常跟踪'&&e.state!=='done'
    &&e.sources.some(s=>s.kind==='entry'&&s.id===file.id&&s.version===String(file.revision)))
  const step=async()=>{
    try{
      const r=await buffer.flush()||file
      await d.write({id:r.id,base:r.revision,card:cardOf({...r,state:r.state==='done'?'active':'done'}),action:'review'})
      d.notify(r.state==='done'?'已重新打开工作':'工作已完成，成果继续保留')
    }catch(e){d.notify(textOf(e))}
  }
  const [building,prepare]=useState(false)
  async function draft(){
    if(building)return
    prepare(true)
    try{
      const r=await buffer.flush()||file
      if(buffer.get().dirty||buffer.get().saving)throw Error(uiText("记录仍在编辑，请保存后再生成。"))
      const blocks=Array.isArray(r.data.blocks)?r.data.blocks:[]
      const featured=new Set(blocks.flatMap(b=>b.links||[]))
      const fixed=new Set(blocks.flatMap(b=>b.sources||[]))
      const sections=notesForText(r.data,d.entries,r.sources)
      const facts=deskNodes.filter(v=>v.kind==='claim')
      const components=d.entries.filter(v=>featured.has(v.id))
      const pinned=r.sources.filter(s=>fixed.has(keyOf(s)))
      const sources=[...facts,...components].reduce((refs,v)=>addSource(refs,asSource(v)),[asSource(r),...pinned])
      if(sources.length>160)throw Error(uiText("这项研究引用超过 160 个版本。请先选择需要展示的内容。"))
      const data=[r.brief,...sections,...facts.map(v=>'### '+v.title+' · '+status[v.state]+'\n\n'+v.brief)].filter(Boolean)
      const title=r.title+(" " + uiText("· 研究笔记"))
      d.show({kind:'document',values:{title:title.slice(0,170),links:[r.id,...relatedTopics.map(v=>v.id)].slice(0,160),sources,origin:r.origin==='replay'?'replay':'manual'},
        data:{markdown:data.length?'# '+title+'\n\n'+data.join('\n\n'):markdownFor(title,templateMenu[0].sections)}})
    }catch(e){d.notify(textOf(e))}finally{prepare(false)}
  }
  return <div className="adk-page adk-topic">
    <Summary r={file}/>
    <div className="adk-row adk-toolbar">
      {pendingCheck?<button className="adk-btn adk-primary" title={pendingCheck.title} onClick={()=>d.open(pendingCheck)}>{uiText("继续核查")}<ArrowRight/></button>:
        !ro&&checkable&&<button className="adk-btn adk-primary" disabled={!d.indexed} onClick={()=>d.show(checkWork(file,d.entries))}><ClipboardList/>{uiText("安排下一轮核查")}</button>}
      {!ro&&<>{!file.variance&&<button className={'adk-btn '+(checkable?'adk-border':'adk-primary')} disabled={!d.indexed} onClick={()=>d.show({kind:'claim',values:{title:file.kind==='claim'?file.title:'',category:'研究判断',links:[file.id,...relatedTopics.map(r=>r.id)],origin:file.origin==='replay'?'replay':'manual'}})}><Plus/>{file.kind==='claim'?uiText("补充独立观点"):uiText("记录判断")}</button>}
        <button className="adk-btn adk-border" disabled={building||!d.indexed} title={uiText("汇总全部笔记和已关联的判断。只需部分章节和表图时，请使用选章成稿。")} onClick={()=>void draft()}><FileText/>{uiText("生成笔记初稿")}</button></>}
      {isSubject&&['公司','机构'].includes(file.category)&&<a className="adk-btn adk-border" href={link(d.p,'database',{ticker})}><Database/>{uiText("实体数据")}</a>}
      <button className="adk-btn adk-border" disabled={!d.indexed} onClick={()=>d.ask(file,{label:file.title,text:[file.title,file.brief,...notesForText(file.data,d.entries,file.sources),file.next_check].join('\n')})}><Sparkles/>{uiText("围绕这项研究提问")}</button>
      {(work||isSubject)&&!file.archived&&<HandoffAction anchor={file}/>}
      {work&&!ro&&<button className="adk-btn adk-border" onClick={()=>void step()}><CheckCircle2/>{file.state==='done'?uiText("重新打开"):uiText("完成工作")}</button>}
    </div>
    <div className="adk-columns adk-topic-columns">
      <div className="adk-stack">
        {file.forecast&&<ForecastPane row={file}/>}
        {work&&!!file.data.researchCycle&&<button className="adk-btn adk-primary" onClick={()=>d.go('cycle',file.id)}>{uiText("查看深度研究进度与稿件")}</button>}
        {work&&<Steps file={file} buffer={buffer} ro={ro||!!file.data.researchCycle}/>}
        {(work||isSubject)&&<Notes file={file} buffer={buffer} ro={ro}/>}
        {isSubject&&!!topicViews.length&&<Panel title={uiText("已有研究")} count={topicViews.length} icon={BookOpen}>
          {topicViews.filter(m=>['model','question'].includes(m.kind)||['primary','alternative','scenario'].includes(m.role)).slice(0,6).map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
          {!topicViews.some(m=>['model','question'].includes(m.kind)||['primary','alternative','scenario'].includes(m.role))&&topicViews.slice(0,3).map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
        </Panel>}
        {file.kind==='claim'&&<Panel title={uiText("意见与复核")} icon={ClipboardList}>
          <div className="adk-prose"><p>{positions[file.position]} · {origins[file.origin]} · {status[file.state]}</p>{file.reason&&<p>{file.reason}</p>}</div>
          {!ro&&<button className="adk-btn adk-border" onClick={()=>d.modal({mode:'edit',row:file})}><Pencil/>{uiText("复核、修改或采用")}</button>}
        </Panel>}
      </div>
      <div className="adk-stack"><RelatedWork file={file}/><Related item={file}/></div>
    </div>
  </div>
}
export function RecordPage({id}:{id:string}){
  const d=useDesk(),buffer=d.pool.at(id),state=useBufferState(buffer)
  const {file,error,saving,loading,dirty,conflict,appliedAI}=state
  useEffect(()=>{void buffer.load()},[buffer])
  const [confirm,setConfirm]=useState(false),[reason,explain]=useState(''),[busy,wait]=useState(false)
  const save=useCallback(async(approved=false)=>{
    if(!file||busy||!dirty)return
    if((file.state==='adopted'||appliedAI)&&!approved){setConfirm(true);return}
    wait(true)
    try{
      await buffer.flush({confirm:approved,reason:reason.trim(),action:approved?'review':'edit'})
      setConfirm(false);explain('');d.notify(uiText("已保存"))
    }catch(e){d.notify(textOf(e))}finally{wait(false)}
  },[file,dirty,busy,appliedAI,reason])
  useEffect(()=>{
    if(!d.visible.includes(id))return
    const handler=(e:KeyboardEvent)=>{
      if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='s'&&d.current()?.id===id){e.preventDefault();void save()}
    }
    window.addEventListener('keydown',handler)
    return ()=>window.removeEventListener('keydown',handler)
  },[d.visible,d.current,id,save])
  const incoming=useMemo(()=>d.index.items.filter(r=>r.links.includes(id)||r.sources.some(s=>s.kind==='entry'&&s.id===id)).length,[d.index,id])
  if(!file)return <Empty>{error||uiText("正在读取已保存的版本…")}{error&&<button className="adk-btn adk-border" onClick={()=>void buffer.load(true)}>{uiText("重新读取")}</button>}</Empty>
  const Glyph=kindIcon[file.kind],ro=!!(d.ro||file.archived||loading)
  const editor=fileKinds.includes(file.kind)
  return <div className={'adk-open '+(editor?'adk-editor':'adk-object')}>
    <header className="adk-filebar">
      <Glyph className={'kind-'+file.kind}/>
      <h1 title={file.title}>{file.title}</h1>
      {file.kind==='sheet'&&<button className="adk-btn" onClick={()=>d.go('models')}>{uiText("模型库")}</button>}
        {file.category==='年度资金复核'&&file.kind==='document'&&<button className="adk-btn adk-border" onClick={()=>d.go('track','budget')}>{uiText("年度资金复核")}</button>}
        {file.category==='跨公司模型回测'&&file.kind==='document'&&<button className="adk-btn adk-border" onClick={()=>d.go('track','history-model-'+file.id)}>{uiText("回看初版模型")}</button>}
      {file.origin==='replay'&&<span className="adk-tag">{uiText("历史回放")}</span>}
      {(file.state!=='draft'||ro)&&<Status e={file}/>}
      <span className={'adk-save-state'+(error?' adk-error':'')} aria-live="polite">{error?uiText("未保存"):saving?uiText("保存中"):dirty?file.state==='adopted'||appliedAI?uiText("待确认"):uiText("有改动"):ro?uiText("只读"):uiText("已保存")}</span>
      <div className="adk-grow"/>
      {!ro&&dirty&&<button className="adk-btn adk-border" disabled={busy||saving||conflict} onClick={()=>void save()}><Save/>{uiText("保存")}</button>}
      {!ro&&<button title={uiText("编辑标题与关联")} className="adk-btn adk-icon" disabled={dirty||saving} onClick={()=>d.modal({mode:'edit',row:file})}><Pencil/></button>}
      <button title={uiText("查看来源与关联")} className="adk-btn" onClick={()=>d.modal({mode:'about',row:file})}><Link2/><span>{uiText("关联") + " "}{file.sources.length+file.links.length||0}{incoming>0?(" " + uiText("· 被关联") + " ")+incoming:''}</span></button>
      <button title={uiText("版本历史")} className="adk-btn" onClick={()=>d.modal({mode:'versions',row:file})}><History/>v{file.revision}</button>
      {!d.ro&&<button title={uiText("管理项目会话中的复用")} className="adk-btn" disabled={dirty||saving} onClick={()=>d.modal({mode:'publish',row:file})}><Sparkles/>{d.index.shared[id]?.active?uiText("已开启复用"):uiText("AI 复用")}</button>}
      <RecordMenu e={file}/>
    </header>
    {error&&<div className="adk-problem" role="alert">{error}
      <button className="adk-btn adk-border" onClick={()=>d.show({kind:file.kind,values:{...cardOf(file),title:file.title.slice(0,155)+uiText(" · 副本"),state:'draft',archived:false,starred:false},data:file.data})}>{uiText("另存副本")}</button>
      <button className="adk-btn adk-border" onClick={()=>{if(window.confirm(uiText("载入服务端最新版并放弃本地未保存的更改？")))void buffer.load(true)}}>{uiText("载入新版")}</button>
    </div>}
    {editor?<Suspense fallback={<Empty>{uiText("正在打开编辑器…")}</Empty>}><Editors key={id+':'+state.serial} buffer={buffer} file={file} ro={ro}/></Suspense>:<Topic file={file} buffer={buffer} ro={ro}/>}
    {confirm&&<Modal title={uiText("确认保存更改")} onClose={()=>setConfirm(false)}>
      <form className="adk-form" onSubmit={e=>{e.preventDefault();void save(true)}}>
        <div className="adk-form-body"><p>{uiText("当前为")}{file.state==='adopted'?uiText("已采用的模型"):uiText("有 AI 协助的修订")}{uiText("。将保留 v")}{file.revision}{" " + uiText("并记录此次更改。")}</p>
          <textarea className="adk-input" data-focus required aria-label={uiText("保存理由")} placeholder={uiText("这版修改了什么，为什么？")} maxLength={900} value={reason} onChange={e=>explain(e.target.value)}/></div>
        <footer><button type="button" className="adk-btn" onClick={()=>setConfirm(false)}>{uiText("继续编辑")}</button>
          <button disabled={busy||!reason.trim()} className="adk-btn adk-primary">{uiText("确认保存并记录")}</button></footer>
      </form>
    </Modal>}
  </div>
}
