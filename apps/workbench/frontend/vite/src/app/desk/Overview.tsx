import {categoryName} from './organization'
import { uiText, displayLocale } from '../../i18n/locale';
import {useMemo,useState,type ReactNode} from 'react'
import {ProjectLookup} from './ResearchDiscovery'
import {ArrowRight,ArrowUpRight,BarChart3,BookmarkCheck,Building,Building2,Boxes,BookOpen,Cpu,Landmark,Layers3,CalendarClock,ChevronRight,CircleDashed,Clock3,FilePlus2,FileSpreadsheet,Folder,Globe2,Inbox,ListChecks,MoreHorizontal,PanelBottomOpen,Plus,RefreshCw,Search,Settings2,Sparkles,Star,Target} from 'lucide-react'
import {changeLabel} from './timeline'
import {link} from '../../api/desk'
import {asSource,byDate,dateLabel,dueSoon,fileKinds,formatNumber,inProject,keyOf,origins,roleNames,sourceNames,status,today,types,type Entry,type Material} from './records'
import {changes,connected,dissent,hints,matches,subjectEvidence,templateMenu,markdownFor} from './organization'
import {Empty,kindIcon,Menu,sourceIcon,useDesk,type Icon} from './workspace'

const subjectIcons:Record<string,Icon>={公司:Building2,非上市公司:Building,机构:Landmark,行业:Layers3,产品:Boxes,技术:Cpu,专题:BookOpen}
export function SubjectIcon({row}:{row:Entry}){
  const Glyph=subjectIcons[row.category]||Target
  return <span className="adk-avatar" title={categoryName(row.category)}><Glyph aria-hidden="true"/></span>
}

export function SubjectMaterials({row,rows}:{row:Entry;rows:Material[]}){
  const d=useDesk(),{fixed,related,total}=subjectEvidence(row,rows)
  const count=!total&&!d.sourcesReady?(d.problem?'不完整':'…'):String(total)
  return <button type="button" className="adk-btn adk-evidence" aria-label={(uiText("查看") + " ")+row.title+(" " + uiText("的资料（"))+count+'）'}
    title={(uiText("固定依据") + " ")+fixed.length+(" " + uiText("· 相关项目资料") + " ")+related.length+(!d.sourcesReady?(" " + uiText("· 目录尚未读全")):'')}
    onClick={()=>d.modal({mode:'subjectSources',row})}>{count==='不完整'?uiText("资料不完整"):count+(" " + uiText("份资料"))}<ChevronRight/></button>
}

function SubjectLine({row}:{row:Entry}){
  const d=useDesk()
  const linked=d.entries.filter(e=>connected(e,row))
  const scope=row.brief||row.next_check||linked[0]?.title||uiText("尚未记录研究范围")
  return <div className="adk-listline adk-coverage">
    <button type="button" className="adk-line" onClick={()=>d.open(row)} title={scope}>
      <SubjectIcon row={row}/>
      <span className="adk-maintext">
        <span className="adk-subject-name"><span className="adk-label">{row.title}</span><small>{categoryName(row.category)}</small></span>
        <small>{scope}</small>
      </span>
      <small className="adk-subject-work">{linked.filter(x=>x.kind==='claim').length}{" " + uiText("判断 ·") + " "}{linked.filter(x=>fileKinds.includes(x.kind)).length}{" " + uiText("成果")}</small>
    </button>
    <SubjectMaterials row={row} rows={matches(row,d.materials,d.prefs)}/>
  </div>
}
export function Title({title,children,crumb}:{title:string;children?:ReactNode;crumb?:ReactNode}){
  return <header className="adk-title"><div>{crumb&&<div className="adk-breadcrumb">{crumb}</div>}<h1>{title}</h1></div><div className="adk-row">{children}</div></header>
}
export function Panel({title,icon:Glyph,children,more,count,action}:{title:string;icon?:Icon;children:ReactNode;more?:()=>void;count?:number;action?:ReactNode}){
  return <section className="adk-panel"><header>{Glyph&&<Glyph/>}<h2>{title}</h2>{count!==undefined&&<small className="adk-count">{count}</small>}
    <div className="adk-grow"/>{action}{more&&<button type="button" className="adk-btn adk-quiet" onClick={more}>{uiText("查看全部")}<ChevronRight/></button>}</header>{children}</section>
}
export function Status({e}:{e:Entry}){return <span className={'adk-status st-'+(e.archived?'archived':e.state)}>{e.archived?uiText("已归档"):status[e.state]}</span>}
export function RecordMenu({e}:{e:Entry}){
  const d=useDesk()
  return <Menu label={<MoreHorizontal/>} title={(uiText("更多操作") + " ")+e.title} align="right" variant="adk-icon">
    <button onClick={()=>d.open(e)}>{uiText("打开")}</button>
    {fileKinds.includes(e.kind)&&<button onClick={()=>d.modal({mode:'about',row:e})}>{uiText("来源与关联")}</button>}
    {!d.ro&&!e.archived&&<><button onClick={()=>d.modal({mode:'edit',row:e})}>{uiText("编辑信息与分类")}</button>
      <button onClick={()=>void d.pin(e)}>{e.starred?uiText("取消置顶"):uiText("置顶")}</button></>}
    {fileKinds.includes(e.kind)&&<button onClick={()=>d.source(asSource(e))}>{uiText("查阅已保存的 v")}{e.revision}</button>}
    <button onClick={()=>d.modal({mode:'versions',row:e})}>{uiText("版本历史")}</button>
    {!d.ro&&e.kind!=='folder'&&<button onClick={()=>d.modal({mode:'publish',row:e})}>{uiText("管理 AI 复用")}</button>}
    {!d.ro&&<button onClick={()=>void d.archive(e,!e.archived)}>{e.archived?uiText("移回工作区"):uiText("归档")}</button>}
  </Menu>
}
export function EntryRow({e,sub,tail,menu=false,action}:{e:Entry;sub?:ReactNode;tail?:ReactNode;menu?:boolean;action?:ReactNode}){
  const d=useDesk(),Glyph=kindIcon[e.kind]
  return <div className="adk-listline"><button type="button" className="adk-line" onClick={()=>d.open(e)} title={e.title}>
    <span className={'adk-file-icon kind-'+e.kind}><Glyph/></span>
    <span className="adk-maintext"><span className="adk-label">{e.starred&&<Star size={13} fill="currentColor"/>}{e.title}</span>
      {sub!==false&&<small>{sub||[e.origin==='manual'?'':origins[e.origin],categoryName(e.category)||types[e.kind],'v'+e.revision].filter(Boolean).join(' · ')}</small>}
    </span>
    {tail!==undefined?tail:<time>{dateLabel(e.updated_at)}</time>}
  </button>{action}{menu&&<RecordMenu e={e}/>}</div>
}
export function MaterialRow({m,hint,tail,detail=false}:{m:Material;hint?:string;tail?:ReactNode;detail?:boolean}){
  const d=useDesk(),Glyph=sourceIcon[m.kind]
  return <div className="adk-listline"><button type="button" className="adk-line" onClick={()=>d.source(m)} title={m.title}>
    <span className={'adk-file-icon kind-'+m.kind}><Glyph/></span>
    <span className="adk-maintext"><span className="adk-label">{m.title}</span>
      <small>{hint||[sourceNames[m.kind],roleNames[m.role],m.folder,m.recall===false?'不主动复用':''].filter(Boolean).join(' · ')}</small>
      {detail&&m.preview&&<span className="adk-snippet">{m.preview}</span>}
    </span>
    <time>{dateLabel(m.updated_at)}</time>
  </button>{tail}</div>
}
export function Starter({kind,title,subtitle}:{kind:'document'|'deck'|'sheet'|'subject'|'work'|'forecast'|'claim';title:string;subtitle:string}){
  const d=useDesk(),Glyph=kindIcon[kind]
  return <button type="button" className={'adk-start kind-'+kind} onClick={()=>d.show({kind})}>
    <Glyph size={21}/><span><strong>{title}</strong><small>{subtitle}</small></span><Plus size={15}/>
  </button>
}
export function Day({row}:{row:Entry}){
  return row.due?<time className={row.due<today()&&dueSoon(row)?'adk-overdue':''}>{row.due===today()?uiText("今天"):row.due}</time>:<Status e={row}/>
}
export function Home(){
  const d=useDesk(),{entries,materials,go}=d
  const tasks=entries.filter(r=>r.kind==='work'&&r.state!=='done').sort(byDate)
  const questions=materials.filter(s=>s.kind==='question'&&s.role!=='history')
  const follow=entries.filter(r=>['claim','forecast'].includes(r.kind)&&!['checked','done','rejected'].includes(r.state)).sort(byDate)
  const latest=entries.filter(e=>fileKinds.includes(e.kind))
  const important=materials.filter(m=>m.role==='primary'||m.kind==='model'||m.role==='alternative')
  const changesList=changes(entries,materials),{pairs:disputes,single}=dissent(entries)
  const pendingOpinions=single.filter(e=>e.state==='review'||e.state==='active')
  const subjects=entries.filter(r=>r.kind==='subject').sort((a,b)=>Number(b.starred)-Number(a.starred))
  const suggestions=useMemo(()=>hints(d.index.items,materials,d.prefs),[d.index.items,materials,d.prefs])
  const due=[...tasks,...follow].filter(dueSoon).sort(byDate)
  const edit=(kind:'work'|'subject'|'forecast')=>d.show({kind})
  const line=subjects[0]
  const current=tasks[0]||follow[0]||line
  const reviews=entries.filter(r=>r.forecast?.actual!=null)
  const openItems=follow.filter(e=>e.state==='locked'||e.state==='review')
  const recent=[
    ...entries.filter(e=>['work','subject','forecast','claim'].includes(e.kind)),
    ...materials.filter(r=>r.role!=='test'&&r.kind!=='thread'&&r.role!=='history')
  ].sort((a,b)=>Date.parse(b.updated_at)-Date.parse(a.updated_at))
  return <div className="adk-page adk-home">
    <Title title={uiText("研究首页")} crumb={new Date().toLocaleDateString(displayLocale,{month:'long',day:'numeric',weekday:'long'})}>
      <button className="adk-btn adk-border" onClick={()=>d.modal({mode:'find'})}><Search/>{uiText("查找项目内容")}<kbd>Ctrl K</kbd></button>
      <button className="adk-btn adk-icon" title={uiText("刷新项目目录")} disabled={d.pending} onClick={()=>d.refresh(true)}><RefreshCw/></button>
      <button className="adk-btn adk-border" onClick={()=>go('cycle')}><BookOpen/>{uiText("深度研究")}</button>
      {!d.ro&&<button className="adk-btn adk-primary" onClick={()=>edit('work')}><Plus/>{uiText("新建工作")}</button>}
    </Title>
    <ProjectLookup/>
    <div className="adk-dashboard">
      <div className="adk-stack">
        <section className="adk-focus">
          <div className="adk-focus-top"><span><Target/>{tasks.length?uiText("当前工作"):current?uiText("继续研究"):uiText("研究目标")}</span>{current&&<Status e={current}/>}</div>
          <h2>{current?.title||d.project.name}</h2>
          {(current?.brief||d.project.description)&&<p>{current?.brief||d.project.description}</p>}
          <div className="adk-row">
            {current?<button className="adk-btn adk-primary" onClick={()=>d.open(current)}>{uiText("继续{0}",types[current.kind])}<ArrowRight/></button>:!d.ro?<button className="adk-btn adk-primary" onClick={()=>edit('subject')}><Plus/>{uiText("建立研究对象")}</button>:null}
            <button className="adk-btn adk-border" onClick={()=>go('plan')}><ListChecks/>{uiText("查看工作计划")}</button>
            <div className="adk-grow"/>
            {current?.due&&<span><CalendarClock/>{current.due}{" " + uiText("到期")}</span>}
          </div>
        </section>
        {!d.ro&&<div className="adk-starts"><Starter kind="document" title={uiText("写文稿")} subtitle={uiText("笔记与报告")}/><Starter kind="sheet" title={uiText("建表格")} subtitle={uiText("模型与图表")}/><Starter kind="deck" title={uiText("做汇报")} subtitle={uiText("演示文稿")}/></div>}
        <Panel title={latest.length||!important.length?uiText("最近成果"):uiText("已有主稿与模型")} count={latest.length||important.length} more={()=>go(latest.length||!important.length?'files':'research')}>
          {latest.slice(0,5).map(e=><EntryRow key={e.id} e={e} menu/>)}
          {!latest.length&&important.slice(0,4).map(m=><MaterialRow key={keyOf(m)} m={m}/>)}
          {!latest.length&&!important.length&&<Empty action={<button className="adk-btn adk-border" onClick={()=>go('templates')}>{uiText("从模板起稿")}</button>}>{uiText("还没有工作成果")}</Empty>}
        </Panel>
        <Panel title={uiText("研究对象")} count={subjects.length} more={()=>go('research')} action={!d.ro&&<button className="adk-btn adk-icon" title={uiText("添加研究对象")} onClick={()=>edit('subject')}><Plus/></button>}>
          <div className="adk-subject-lines">{subjects.slice(0,6).map(e=><SubjectLine key={e.id} row={e}/>)}</div>
          {!subjects.length&&<Empty action={<button className="adk-btn adk-border" onClick={()=>go('inbox')}>{uiText("从项目资料整理")}</button>}>{uiText("选择一家公司、行业或技术开始覆盖")}</Empty>}
        </Panel>
      </div>
      <div className="adk-stack">
        <Panel title={uiText("跟踪日程")} icon={CalendarClock} more={()=>go('track')}>
          <div className="adk-stats">
            {([['待交付',tasks.length,'plan'],['待验证',openItems.length,'track'],['待整理',suggestions.length,'inbox']] as const).map(([label,n,view])=><button key={label} onClick={()=>go(view)}><strong>{n}</strong><span>{uiText(label)}</span></button>)}
          </div>
          {(due.length?due:openItems).slice(0,4).map(e=><EntryRow e={e} key={e.id} sub={e.next_check||e.forecast?.metric||categoryName(e.category)} tail={<Day row={e}/>}/>)}
          <button className="adk-callout" onClick={()=>d.go('track','cash')}><FileSpreadsheet/>{uiText("扩建现金预测")}<span className="adk-grow"/><span>{uiText("回测与情景")}</span><ArrowRight/></button>
          <button className="adk-callout" onClick={()=>d.go('track','budget')}><BarChart3/>{uiText("年度资金复核")}<span className="adk-grow"/><span>{uiText("预算差异与反证")}</span><ArrowRight/></button>
          <button className="adk-callout" onClick={()=>d.go('track','update')}><RefreshCw/>{uiText("新披露复核")}<span className="adk-grow"/><span>{uiText("模型偏差与改判")}</span><ArrowRight/></button>
          <button className="adk-callout" onClick={()=>d.go('track','history-model')}><BarChart3/>{uiText("历史模型验证")}<span className="adk-grow"/><span>{uiText("多公司滚动检验")}</span><ArrowRight/></button>
          {!!reviews.length&&<button className="adk-callout" onClick={()=>d.go('track','periods')}><CalendarClock/>{uiText("跨期复盘")}<span className="adk-grow"/><span>{uiText("已核对") + " "}{reviews.length}{" " + uiText("条预测")}</span><ArrowRight/></button>}
          {!due.length&&!openItems.length&&!d.ro&&<button className="adk-btn adk-quiet" onClick={()=>edit('forecast')}><Plus/>{uiText("设立一项待验证的预测")}</button>}
        </Panel>
        <Panel title={uiText("值得复核")} icon={CircleDashed} more={()=>go('track')}>
          {changesList.slice(0,2).map(({entry,source,current})=><EntryRow key={entry.id+keyOf(source)} e={entry} sub={'来源已有新版 · '+current} tail={null} action={<button className="adk-btn adk-quiet" onClick={()=>d.source(source)}>{uiText("查原版")}</button>}/>)}
          {disputes.slice(0,2).map(({a,b})=><EntryRow key={a.id+b.id} e={a} sub={'立场不同 · '+b.title} tail={<ChevronRight/>}/>)}
          {pendingOpinions.slice(0,2).map(e=><EntryRow key={e.id} e={e} sub={e.next_check||e.brief} tail={<Status e={e}/>}/>)}
          {questions.slice(0,3).map(m=><MaterialRow m={m} key={keyOf(m)} hint={uiText("已有研究问题")}/>)}
          {!questions.length&&!changesList.length&&!disputes.length&&!pendingOpinions.length&&<p className="adk-subtle">{uiText("已关联的来源更新或同一问题出现相反立场时，会列在这里。")}</p>}
        </Panel>
        <Panel title={uiText("项目动态")} more={()=>d.go('events')} icon={Clock3}>
          {recent.slice(0,4).map(m=>'action' in m?<EntryRow key={m.id} e={m} sub={changeLabel(m)}/>:<MaterialRow key={keyOf(m)} m={m}/>)}
          {!recent.length&&<p className="adk-subtle">{d.pending?uiText("正在核对已有资料…"):uiText("还没有项目资料。")}</p>}
        </Panel>
        {!!suggestions.length&&<button className="adk-callout" onClick={()=>go('inbox')}><Inbox/><span>{uiText("从项目中发现") + " "}{suggestions.length}{" " + uiText("个待整理对象")}</span><ArrowRight/></button>}
      </div>
    </div>
  </div>
}
export function Templates(){
  const d=useDesk()
  return <div className="adk-page"><Title title={uiText("成果模板")}><button className="adk-btn adk-border" onClick={()=>d.go('files')}>{uiText("文件与成果")}<ChevronRight/></button></Title>
    <div className="adk-templates">{templateMenu.map(t=><article key={t.title}>
      <div className="adk-preview"><strong>{t.title}</strong>{t.sections.slice(0,4).map(s=><span key={s}>{s}</span>)}</div>
      <footer><strong>{t.title}</strong><div className="adk-row">
        <button disabled={d.ro} className="adk-btn adk-border" onClick={()=>d.show({kind:'document',values:{title:t.title,category:t.title},data:{markdown:markdownFor(t.title,t.sections)}})}>{uiText("写文稿")}</button>
        <button disabled={d.ro} className="adk-btn adk-border" onClick={()=>d.show({kind:'deck',values:{title:t.title,category:t.title},data:{markdown:t.sections.map(s=>'# '+s).join('\n\n---\n\n')}})}>{uiText("做汇报")}</button>
      </div></footer>
    </article>)}</div>
  </div>
}
