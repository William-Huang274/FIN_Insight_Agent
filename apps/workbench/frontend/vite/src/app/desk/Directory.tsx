import {categoryName} from './organization'
import { uiText } from '../../i18n/locale';
import {IntakeStatus} from '../IntakeStatus'
import {HandoffAction} from './HandoffDialog'
import {ReviewPanel} from './ReviewPanel'
import {lazy,Suspense,useMemo,useState,type ReactNode} from 'react'
import {ArrowRight,ArrowUpRight,Archive,BookOpen,CalendarCheck2,CheckCircle2,ChevronRight,ClipboardCheck,FilePlus2,FileSpreadsheet,Files,Folder,FolderOpen,FolderPlus,Inbox,Layers3,ListFilter,MessagesSquare,NotebookPen,PanelsTopLeft,Plus,Presentation,RefreshCw,Settings2,Star,Target,X} from 'lucide-react'
import {link} from '../../api/desk'
import {byDate,dateLabel,dueSoon,fileKinds,formatNumber,includes,inProject,keyOf,positions,refOf,roleNames,sourceNames,status,tagsOf,today,types,type Entry,type Kind,type Material} from './records'
import {changes,connected,dissent,hints,matches,subjectTypes,workTypes,type Hint} from './organization'
import {Empty,Filter,kindIcon,Menu,SearchBox,sourceIcon,useDesk,type Icon} from './workspace'
import {Day,EntryRow,SubjectIcon,SubjectMaterials,MaterialRow,Panel,RecordMenu,Status,Title} from './Overview'

function More({n,onClick}:{n:number;onClick:()=>void}){
  return n>0?<button className="adk-btn adk-more" onClick={onClick}>{uiText("继续显示 · 剩余") + " "}{n}{" " + uiText("条")}</button>:null
}
export function FilesPage({scope='',startFolder=''}:{scope?:string;startFolder?:string}){
  const d=useDesk()
  const [filter,choose]=useState(scope||'all'),[q,find]=useState(''),[folder,pick]=useState(startFolder)
  const [subject,select]=useState(''),[limit,more]=useState(40)
  const files=d.index.items.filter(r=>fileKinds.includes(r.kind)),active=files.filter(inProject)
  const dirs=d.entries.filter(r=>r.kind==='folder')
  const directory=d.entries.find(r=>r.id===folder&&r.kind==='folder')
  const chosen=d.entries.find(r=>r.id===subject)
  const archive=filter==='archive',old=filter==='old'
  const existing=d.materials.filter(m=>['document','model','sec'].includes(m.kind))
  const native=existing.filter(m=>includes(q,tagsOf(m),m.folder)&&(folder===''||folder==='old/'+m.folder))
  const rows=files.filter(r=>r.archived===archive&&(filter==='all'||archive||r.kind===filter)&&
    includes(q,tagsOf(r),r.category,types[r.kind])&&(!folder||connected(r,directory))&&(!subject||connected(r,chosen)))
    .sort((a,b)=>Number(b.starred)-Number(a.starred))
  function focus(f:string){pick(f);choose(f.startsWith('old/')?'old':'all');select('');more(40)}
  function create(kind:Kind){d.show({kind,values:{links:directory?[directory.id]:[]}})}
  const names=(key:string,name:string,count:number,Icon:Icon=Folder)=><button className="adk-line" key={key} aria-pressed={folder===key&&(!key?!old:true)} onClick={()=>focus(key)}>
    <Icon/><span className="adk-ellipsis">{name}</span><small>{count}</small></button>
  return <div className="adk-page">
    <Title title={uiText("文件与成果")}>{directory&&!archive&&<HandoffAction anchor={directory}/>}<button className="adk-btn adk-border" onClick={()=>d.go('templates')}><PanelsTopLeft/>{uiText("模板")}</button>
      {!d.ro&&<Menu title={uiText("新建文件")} align="right" label={<><Plus/>{uiText("新建文件")}</>} variant="adk-primary">
        {(['document','sheet','deck','folder'] as Kind[]).map(k=>{const Icon=kindIcon[k];return <button key={k} onClick={()=>create(k)}><Icon/>{types[k]}</button>})}
      </Menu>}
    </Title>
    <IntakeStatus key={d.project.id} project={d.project.id}/>
    <div className="adk-library">
      <aside className="adk-tree">
        {names('',uiText("全部成果"),active.length,Files)}
        <h3>{uiText("我的文件夹")}{!d.ro&&<button className="adk-btn adk-icon" aria-label={uiText("新建文件夹")} onClick={()=>d.show({kind:'folder'})}><FolderPlus/></button>}</h3>
        {dirs.map(r=>names(r.id,r.title,active.filter(x=>connected(x,r)).length))}
        {!dirs.length&&<small>{uiText("新建文件夹后，同一份文件可以归入多个位置。")}</small>}
        <h3>{uiText("项目原件")}<button className="adk-btn adk-icon" title={uiText("管理工作底稿与原件文件夹")} onClick={()=>d.go('papers')}><ArrowUpRight/></button></h3>
        {Array.from(new Set(existing.map(m=>m.folder))).sort().map(f=>names('old/'+f,f||uiText("未归类"),existing.filter(m=>m.folder===f).length,FolderOpen))}
        <button className="adk-line" aria-pressed={archive} onClick={()=>{pick('');choose('archive')}}><Archive/>{uiText("归档成果")}<small>{files.length-active.length}</small></button>
      </aside>
      <div className="adk-stack">
        <div className="adk-row">
          <h2>{directory?.title||(archive?uiText("归档成果"):old?(folder?folder.slice(4)||uiText("未归类"):uiText("已有项目资料")):uiText("我的成果"))}</h2>
          {directory&&<RecordMenu e={directory}/>}<div className="adk-grow"/>
          <SearchBox value={q} onChange={find} label={uiText("查找标题、标签与摘要")}/>
          {!old&&<select className="adk-input adk-select" value={subject} onChange={e=>select(e.target.value)} aria-label={uiText("按研究对象或工作筛选")}><option value="">{uiText("所有对象与工作")}</option>
            {d.entries.filter(r=>['subject','work'].includes(r.kind)).map(r=><option key={r.id} value={r.id}>{r.title}</option>)}</select>}
        </div>
        <div className="adk-row">
          <Filter value={filter} label={uiText("筛选文件类型")} onChange={k=>{if(old!== (k==='old'))pick('');choose(k);more(40)}} items={[['all',uiText("全部")],...fileKinds.map(k=>[k,types[k]] as [string,string]),['old',uiText("项目原件"),existing.length]]}/>
          <div className="adk-grow"/><small>{old?native.length:rows.length}{" " + uiText("份")}</small>
        </div>
        <section className="adk-panel adk-tight">
          {old?native.slice(0,limit).map(m=><MaterialRow key={keyOf(m)} m={m} detail/>):rows.slice(0,limit).map(r=><EntryRow key={r.id} e={r} menu tail={<><Status e={r}/><time>{dateLabel(r.updated_at,true)}</time></>}/>)}
          {!(old?native.length:rows.length)&&<Empty action={!d.ro&&!archive&&!old&&<button className="adk-btn adk-border" onClick={()=>create('document')}><FilePlus2/>{uiText("新建文稿")}</button>}>{q||subject?uiText("未找到匹配的文件"):uiText("此处还没有文件")}</Empty>}
          <More n={(old?native.length:rows.length)-limit} onClick={()=>more(n=>n+50)}/>
        </section>
        {!old&&!folder&&!archive&&filter==='all'&&!!existing.length&&<Panel title={uiText("最近项目原件")} count={existing.length} more={()=>{choose('old');pick('')}}>
          {native.slice(0,5).map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
        </Panel>}
      </div>
    </div>
  </div>
}
function HintRow({hint}:{hint:Hint}){
  const d=useDesk()
  return <div className="adk-suggest">
    <details><summary><ChevronRight/><strong>{hint.name}</strong><small>{categoryName(hint.category)} · {hint.materials.length}{" " + uiText("份相关资料")}</small></summary>
      {hint.materials.map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
    </details>
    {!d.ro&&<div className="adk-row">
      <button className="adk-btn adk-border" onClick={()=>d.show({kind:'subject',values:{title:hint.name,tags:hint.aliases,category:hint.category,origin:'catalog',sources:hint.materials.slice(0,8).map(refOf)}})}><Plus/>{uiText("建立覆盖")}</button>
      <button className="adk-btn adk-icon" title={(uiText("忽略") + " ")+hint.name} onClick={()=>void d.configure({hidden:[...d.prefs.hidden,hint.name]})}><X/></button>
    </div>}
  </div>
}
export function ResearchPage({inbox=false}:{inbox?:boolean}){
  const d=useDesk()
  const [filter,choose]=useState('all'),[q,find]=useState(''),[limit,more]=useState(24)
  const items=d.index.items.filter(e=>e.kind==='subject')
  const visible=items.filter(e=>e.archived===(filter==='archive')&&['archive','all',e.category].includes(filter)&&includes(q,tagsOf(e)))
    .sort((a,b)=>Number(b.starred)-Number(a.starred))
  const suggestions=useMemo(()=>hints(d.index.items,d.materials,d.prefs),[d.index.items,d.materials,d.prefs])
  const bySubject=useMemo(()=>new Map(items.map(s=>[s.id,matches(s,d.materials,d.prefs)])),[d.index.items,d.materials,d.prefs])
  const covered=new Set(Array.from(bySubject.values()).flat().map(keyOf))
  const remaining=d.materials.filter(m=>!covered.has(keyOf(m))&&m.role!=='test'&&m.recall!==false&&(!m.thread||d.prefs.conversations)&&includes(q,tagsOf(m)))
  const archive=items.filter(e=>e.archived)
  return <div className="adk-page">
    <Title title={inbox?uiText("待整理"):uiText("研究对象")}>
      <button className="adk-btn adk-border" onClick={()=>d.go(inbox?'research':'inbox')}>{inbox?<><Layers3/>{uiText("全部研究对象")}</>:<><Inbox/>{uiText("待整理") + " "}{suggestions.length}</>}</button>
      <button className="adk-btn adk-icon" title={uiText("自动整理设置")} onClick={()=>d.modal({mode:'preferences'})}><Settings2/></button>
      {!d.ro&&<button className="adk-btn adk-primary" onClick={()=>d.show({kind:'subject',values:{category:subjectTypes.includes(filter)?filter:'公司'}})}><Plus/>{uiText("新建研究对象")}</button>}
    </Title>
    <div className="adk-row adk-toolbar">
      {!inbox&&<Filter label={uiText("研究对象类型")} items={[['all',uiText("全部"),items.length-archive.length],...subjectTypes.map(k=>[k,categoryName(k)] as [string,string]),...archive.length?[['archive',uiText("已归档")] as [string,string]]:[]]} value={filter} onChange={choose}/>}
      <div className="adk-grow"/><SearchBox label={uiText("名称、代码、别名或标签")} value={q} onChange={find}/>
    </div>
    {!inbox?<><div className="adk-subject-grid">{visible.slice(0,limit).map(s=>{
      const source=bySubject.get(s.id)||[],linked=d.entries.filter(e=>connected(e,s))
      return <article key={s.id}>
        <header><SubjectIcon row={s}/><span className="adk-maintext"><button className="adk-label" onClick={()=>d.open(s)}>{s.title}</button><small>{categoryName(s.category)} · {s.tags.slice(0,3).join(' / ')||uiText("自定义覆盖")}{s.archived?(" " + uiText("· 已归档")):''}</small></span><RecordMenu e={s}/></header>
        <div className="adk-subject-body"><button className="adk-subject-brief" onClick={()=>d.open(s)}>{s.brief||s.next_check||linked[0]?.title||s.sources[0]?.title||source[0]?.title||uiText("尚未记录研究范围")}</button>
          <footer><SubjectMaterials row={s} rows={source}/><span>{linked.filter(e=>e.kind==='claim').length}{" " + uiText("判断")}</span><span>{linked.filter(e=>fileKinds.includes(e.kind)).length}{" " + uiText("成果")}</span><button className="adk-btn adk-icon" aria-label={(uiText("打开研究对象") + " ")+s.title} onClick={()=>d.open(s)}><ArrowRight/></button></footer>
        </div>
      </article>
    })}</div>
    <More n={visible.length-limit} onClick={()=>more(n=>n+24)}/>
    {!visible.length&&<Empty icon={Layers3}>{q?uiText("没有匹配的研究对象"):uiText("还没有这个分类的研究对象")}</Empty>}</>:null}
    {(inbox||!items.length)&&<div className="adk-stack">
      <Panel title={uiText("识别到的研究对象")} count={suggestions.length}>
        {suggestions.filter(s=>includes(q,s.aliases,s.name)).map(s=><HintRow key={s.category+s.name} hint={s}/>)}
        {!suggestions.length&&<Empty>{d.prefs.suggestions?uiText("暂无新的分类建议"):uiText("已关闭自动分类建议")}</Empty>}
      </Panel>
      <Panel title={uiText("未归入研究对象的资料")} count={remaining.length}>
        {remaining.slice(0,limit).map(m=><MaterialRow m={m} key={keyOf(m)} tail={!d.ro&&<button className="adk-btn adk-border" onClick={()=>d.show({kind:'claim',values:{sources:[refOf(m)],category:'待核实',title:m.title.slice(0,160)}})}>{uiText("整理为判断")}</button>}/>)}
        <More n={remaining.length-limit} onClick={()=>more(n=>n+24)}/>
      </Panel>
    </div>}
  </div>
}
export function Plan(){
  const d=useDesk()
  const [filter,select]=useState('active'),[q,search]=useState('')
  const works=d.index.items.filter(e=>e.kind==='work').sort(byDate)
  const showing=works.filter(e=>includes(q,tagsOf(e),e.owner_label||'本人',e.category)&&(filter==='archived'?e.archived:!e.archived&&(filter==='all'||e.state===filter)))
  const questions=d.materials.filter(m=>m.kind==='question')
  return <div className="adk-page">
    <Title title={uiText("工作计划")}>{!d.ro&&<button className="adk-btn adk-primary" onClick={()=>d.show({kind:'work'})}><Plus/>{uiText("新建工作")}</button>}</Title>
    <div className="adk-row adk-toolbar"><Filter label={uiText("工作状态")} value={filter} onChange={select} items={[['active',uiText("进行中")],['review',uiText("待核实")],['done',uiText("已完成")],['all',uiText("全部")],['archived',uiText("已归档")]]}/><div className="adk-grow"/><SearchBox value={q} onChange={search} label={uiText("查找工作或负责人")}/></div>
    <div className="adk-columns">
      <section className="adk-panel adk-tight">{showing.map(e=>{
        const outputs=d.entries.filter(v=>connected(v,e)&&fileKinds.includes(v.kind))
        return <EntryRow key={e.id} e={e} menu sub={[categoryName(e.category),e.owner_label||uiText("本人"),uiText("{0} 份成果",outputs.length)].filter(Boolean).join(' · ')} tail={<><Status e={e}/>{e.due&&<Day row={e}/>}</>}/>
      })}
      {!showing.length&&<Empty icon={ClipboardCheck}>{uiText("没有此状态的工作")}</Empty>}</section>
      <div className="adk-stack">
        {!d.ro&&<Panel title={uiText("按交付场景创建")}>{workTypes.map(c=><button className="adk-line" key={c} onClick={()=>d.show({kind:'work',values:{category:c}})}><Plus/>{categoryName(c)}<div className="adk-grow"/><ChevronRight/></button>)}</Panel>}
        <Panel title={uiText("已有研究问题")} count={questions.length} more={()=>d.go('network')}>
          {questions.slice(0,5).map(m=><MaterialRow m={m} key={keyOf(m)}/>)}
        </Panel>
      </div>
    </div>
  </div>
}
const CashOutlookPanel=lazy(()=>import('./CashOutlookPanel'))
const CashUpdatePanel=lazy(()=>import('./CashUpdatePanel'))
const HistoricalCashPanel=lazy(()=>import('./HistoricalCashPanel'))
const BudgetPanel=lazy(()=>import('./BudgetPanel'))
export function Tracking({drill=''}:{drill?:string}){
  const d=useDesk()
  const [state,select]=useState('all'),[q,search]=useState(''),[subject,choose]=useState('')
  const [shown,show]=useState(6),[versions,moreVersions]=useState(6)
  const opposition=useMemo(()=>dissent(d.entries),[d.entries])
  const updated=useMemo(()=>changes(d.entries,d.materials),[d.entries,d.materials])
  if(drill==='cash')return <Suspense fallback={<p>{uiText("正在打开现金预测…")}</p>}><CashOutlookPanel/></Suspense>
  if(drill==='update')return <Suspense fallback={<p>{uiText("正在打开新披露复核…")}</p>}><CashUpdatePanel/></Suspense>
  if(drill==='history-model'||drill.startsWith('history-model-'))return <Suspense fallback={<p>{uiText("正在打开历史回测…")}</p>}><HistoricalCashPanel id={drill.slice(14)}/></Suspense>
  if(drill==='budget')return <Suspense fallback={<p>{uiText("正在打开年度资金复核…")}</p>}><BudgetPanel/></Suspense>
  if(drill)return <ReviewPanel id={drill}/>
  const chosen=d.entries.find(e=>e.id===subject)
  const scope=(e:Entry)=>!chosen||connected(e,chosen)||chosen.id===e.id
  const searchRow=(e:Entry)=>includes(q,tagsOf(e),e.category,e.next_check,e.forecast?.period,e.forecast?.metric,
    e.forecast?.finding,e.forecast?.next_check,e.reason,e.position&&positions[e.position])
  const tracked=d.index.items.filter(e=>['forecast','claim'].includes(e.kind)&&scope(e)).sort(byDate)
  const visible=tracked.filter(e=>searchRow(e)&&(e.archived?state==='archive':state==='all'||state===e.kind||state===e.state))
  const changed=updated.filter(r=>scope(r.entry)&&(searchRow(r.entry)||includes(q,r.current)))
  const pairs=opposition.pairs.filter(({a,b})=>(scope(a)||scope(b))&&(searchRow(a)||searchRow(b)))
  const single=opposition.single.filter(e=>scope(e)&&searchRow(e)).sort(byDate)
  const matching=chosen?matches(chosen,d.materials,d.prefs):d.materials
  const alternatives=matching.filter(m=>m.role==='alternative'&&includes(q,tagsOf(m),m.folder))
  const discussions=pairs.length+single.length+alternatives.length
  return <div className="adk-page">
    <Title title={uiText("跟踪与复盘")}><button className="adk-btn adk-border" onClick={()=>d.go('track','cash')}>{uiText("扩建现金预测")}</button>
      <button className="adk-btn adk-border" onClick={()=>d.go('track','budget')}>{uiText("年度资金复核")}</button>
      <button className="adk-btn adk-primary" onClick={()=>d.go('track','update')}>{uiText("新披露复核")}</button>
      <button className="adk-btn adk-border" onClick={()=>d.go('track','history-model')}>{uiText("历史模型验证")}</button>
      {d.entries.some(e=>e.forecast)&&<button className="adk-btn adk-border" onClick={()=>d.go('track','periods')}><CalendarCheck2/>{uiText("跨期复盘")}</button>}<button className="adk-btn adk-border" onClick={()=>d.go('memory')}>{uiText("研究记忆")}</button>
      {!d.ro&&<><button className="adk-btn adk-border" onClick={()=>d.show({kind:'claim',values:{links:subject?[subject]:[]}})}><Plus/>{uiText("记录判断")}</button>
        <button className="adk-btn adk-primary" onClick={()=>d.show({kind:'forecast',values:{links:subject?[subject]:[]}})}><Plus/>{uiText("锁定预测")}</button></>}
    </Title>
    <div className="adk-row adk-toolbar">
      <Filter value={state} onChange={select} label={uiText("按跟踪状态筛选")} items={[['all',uiText("全部")],['claim',uiText("判断")],['review',uiText("待核实")],['adopted',uiText("已采用")],['forecast',uiText("预测")],['locked',uiText("待披露")],['checked',uiText("已复盘")],['archive',uiText("已归档")]]}/>
      <div className="adk-grow"/>
      <select className="adk-input adk-select" value={subject} aria-label={uiText("筛选对象")} onChange={e=>choose(e.target.value)}><option value="">{uiText("全部对象")}</option>{d.entries.filter(r=>r.kind==='subject').map(r=><option key={r.id} value={r.id}>{r.title}</option>)}</select>
      <SearchBox label={uiText("查找判断、期间或指标")} value={q} onChange={search}/>
    </div>
    <div className="adk-columns">
      <section className="adk-panel adk-tight">
        {visible.map(e=>{
          const f=e.forecast
          return <EntryRow key={e.id} e={e} menu sub={f?[f.period,f.metric,uiText("预测")+ " " +formatNumber(f.expected),f.actual!=null?uiText("实际")+ " " +formatNumber(f.actual):'',f.unit,e.variance?uiText("差额")+ " " +formatNumber(e.variance.delta):''].filter(Boolean).join(' · '):[categoryName(e.category),e.position&&positions[e.position],e.next_check||e.brief].filter(Boolean).join(' · ')}
            tail={<><Status e={e}/>{e.due&&<Day row={e}/>}</>}/>
        })}
        {!visible.length&&<Empty icon={Target} action={!d.ro&&<button className="adk-btn adk-border" onClick={()=>d.show({kind:'claim'})}>{uiText("记录第一条判断")}</button>}>{uiText("还没有匹配的判断或预测")}</Empty>}
      </section>
      <div className="adk-stack">
        <Panel title={uiText("分歧与异议")} count={discussions}>
          {pairs.slice(0,shown).map(({a,b})=><div className="adk-conflict" key={a.id+b.id}>
            {[a,b].map(e=><EntryRow key={e.id} e={e} sub={e.brief} tail={<span className="adk-tag">{positions[e.position]}</span>}/>)}</div>)}
          {single.slice(0,Math.max(0,shown-pairs.length)).map(e=><EntryRow key={e.id} e={e}
            sub={[e.position&&positions[e.position],e.next_check||e.brief].filter(Boolean).join(' · ')} tail={<Status e={e}/>}/>)}
          {alternatives.slice(0,Math.max(0,shown-pairs.length-single.length)).map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
          <More n={discussions-shown} onClick={()=>show(n=>n+10)}/>
          {!discussions&&<p className="adk-subtle">{uiText("单独提出的分歧和同一议题的相反立场会列在这里。")}</p>}
        </Panel>
        <Panel title={uiText("版本变化")} count={changed.length}>
          {changed.slice(0,versions).map(({entry,source,current})=><EntryRow key={entry.id+keyOf(source)} e={entry}
            sub={'来源更新 · '+current} tail={null} action={<button className="adk-btn adk-quiet" title={uiText("打开原先引用的「")+source.title+'」'} onClick={()=>d.source(source)}>{uiText("查原版")}</button>}/>)}
          <More n={changed.length-versions} onClick={()=>moreVersions(n=>n+10)}/>
          {!changed.length&&<p className="adk-subtle">{uiText("已关联的原始版本暂未发现变化。")}</p>}
        </Panel>
        <button className="adk-callout" onClick={()=>d.go('ongoing')}><CalendarCheck2/>{uiText("持续研究与验证表")}<ArrowRight/></button>
      </div>
    </div>
  </div>
}
