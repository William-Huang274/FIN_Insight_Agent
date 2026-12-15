import { uiText } from '../../i18n/locale';
import {lazy,Suspense,useEffect,useRef,useState} from 'react'
import {ArrowDown,ArrowLeft,ArrowRight,ArrowUp,BookmarkPlus,Check,ChevronDown,ChevronRight,CornerUpRight,FileText,House,Link2,MoreHorizontal,Pencil,Plus,Trash2} from 'lucide-react'
import type {Block} from './organization'
import type {Buffer} from './buffers'
import {addSource,asSource,keyOf,textOf,type Entry,type FileData} from './records'
import {Empty,Field,Menu,Modal,SourceButton,useDesk,WithDirectory} from './workspace'
import {EntryRow} from './Overview'
import {arrange,groupNotes,orderedNotes,type StudyGroup} from './studyOutline'
import {PageDraft} from './PageDraft'
import {StudyLinks} from './StudyLinks'
import './study-notes.css'

const OverviewData=lazy(()=>import('./StudyAssets'))

type Action='new'|'rename'|'remove'
function PageDialog({mode,groups,active,commit,close}:{
  mode:Action;groups:StudyGroup[];active:StudyGroup;commit:(title:string)=>void;close:()=>void
}){
  const [name,setName]=useState(mode==='new'?'':active.title)
  const removing=mode==='remove'
  const title=name.trim()
  const duplicate=!!title&&groups.some(g=>(mode==='new'||g!==active)&&g.title.trim().toLocaleLowerCase()===title.toLocaleLowerCase())
  const label={new:uiText("新建研究页面"),rename:uiText("重命名页面"),remove:uiText("移除页面")}[mode]
  return <Modal title={label} onClose={close}>
    <form className="adk-form" onSubmit={e=>{
      e.preventDefault()
      if(removing||title&&!duplicate)commit(title)
    }}>
      <div className="adk-form-body">
        {removing?<p>{uiText("移除「")}{active.title}」？{active.blocks.length?(uiText("其中的") + " ")+active.blocks.length+(" " + uiText("个章节将移到「研究框架」末尾，文字和展示内容全部保留。")):uiText("原有研究关联和历史版本都会保留。")}</p>:<>
          <Field label={uiText("页面名称")}><input className="adk-input" data-focus autoComplete="off" maxLength={64} value={name}
            placeholder={uiText("例如，云业务、获客成本、资本开支")} onChange={e=>setName(e.target.value)}/></Field>
          {mode==='new'&&<small>{uiText("在这里单独跟踪一项业务或问题，可放入笔记、图表、数据和原始依据。")}</small>}
        </>}
      </div>
      <footer>{!removing&&duplicate&&<span role="alert">{uiText("本研究已有同名页面。")}</span>}
        <button type="button" className="adk-btn" onClick={close}>{uiText("取消")}</button>
        <button className="adk-btn adk-primary" disabled={!removing&&(!title||duplicate)}>{mode==='new'?uiText("创建页面"):removing?uiText("保留章节并移除页面"):uiText("保存名称")}</button>
      </footer>
    </form>
  </Modal>
}

export function Notes({file,buffer,ro}:{file:FileData;buffer:Buffer;ro:boolean}){
  const d=useDesk(),[pin,setPin]=useState(''),[editing,edit]=useState(''),[collapsed,fold]=useState<string[]>([])
  const groups=groupNotes(file.data)
  const subject=file.kind==='subject'
  const start=groups.find(g=>g.id===file.data.studyStart)||groups[0]
  const [writing,compose]=useState(false)
  const [current,select]=useState(start.id),[mode,dialog]=useState<Action>()
  const selected=groups.find(g=>g.id===current)||groups[0]
  const index=groups.indexOf(selected),blocks=selected.blocks
  const nav=useRef<HTMLDivElement>(null)
  const holder=useRef<HTMLDivElement>(null)
  function enter(id:string){
    edit('');setPin('');dialog(undefined);select(id);d.noteSelection(file.id,null)
  }
  useEffect(()=>{
    const el=nav.current,active=el?.querySelector<HTMLElement>('[aria-pressed=true]')
    if(!el||!active)return
    const bar=el.getBoundingClientRect(),button=active.getBoundingClientRect()
    if(button.right>bar.right)el.scrollLeft+=button.right-bar.right+8
    else if(button.left<bar.left)el.scrollLeft+=button.left-bar.left-8
  },[index,selected.id,selected.title])
  const put=(next:StudyGroup[],home=start.id)=>buffer.change(orderedNotes(file.data,next,home))
  const sections=(next:Block[])=>groups.map(g=>g===selected?{...g,blocks:next}:g)
  const store=(next:Block[])=>put(sections(next))
  const patch=(id:string,partial:Partial<Block>)=>store(blocks.map(b=>b.id===id?{...b,...partial}:b))
  function commit(title:string){
    if(mode==='new'){
      const id=crypto.randomUUID()
      put([...groups,{id,title,blocks:[]}])
      enter(id)
    }else if(index>0&&mode==='rename'){
      put(groups.map(g=>g===selected?{...g,title}:g))
      dialog(undefined)
    }else if(index>0&&mode==='remove'){
      put(groups.filter(g=>g!==selected).map(g=>g.id?g:{...g,blocks:[...g.blocks,...blocks]}))
      enter('')
    }
  }
  const add=()=>{
    const id=crypto.randomUUID()
    store([...blocks,{id,title:'新章节',text:'',links:[]}])
    edit(id)
    requestAnimationFrame(()=>holder.current?.querySelector<HTMLInputElement>('.adk-note:last-of-type input')?.select())
  }
  const transfer=(b:Block,page:string)=>{
    put(groups.map(g=>g===selected?{...g,blocks:blocks.filter(x=>x!==b)}:g.id===page?{...g,blocks:[...g.blocks,b]}:g))
    enter(page)
    requestAnimationFrame(()=>holder.current?.querySelector('.adk-note:last-of-type')?.scrollIntoView({block:'nearest'}))
  }
  const [recording,setRecording]=useState('')
  async function record(block:Block,section:HTMLElement|null){
    if(recording||!section)return
    // A selection must belong to this specific note. Text in a neighbouring
    // panel or an embedded chart must not silently become the analyst's claim.
    const area=section.querySelector<HTMLTextAreaElement>(':scope > textarea')
    const selection=window.getSelection()
    const paragraph=section.querySelector(':scope > .adk-bodytext')
    const fragment=area?area.value.slice(area.selectionStart,area.selectionEnd):
      selection&&paragraph?.contains(selection.anchorNode)&&paragraph.contains(selection.focusNode)?selection.toString():''
    const copy=(fragment.trim()||block.text.trim())
    setRecording(block.id)
    try{
      const saved=await buffer.flush()
      if(!holder.current||!section.isConnected||section.closest('[hidden]'))return
      if(!saved||saved.data!==file.data||buffer.get().dirty||buffer.get().saving)throw Error(uiText("本节仍在编辑，请稍后重试。"))
      const locator=[subject?selected.title:'工作记录',block.title].filter(Boolean).join(' / ')
      const sources=[{...asSource(saved),locator}]
      const refs=new Map(saved.sources.map(s=>[keyOf(s),s]))
      for(const key of block.sources||[]){
        const source=refs.get(key)
        if(!source)throw Error(uiText("这节的依据已解除关联，请先在「管理内容」中核对。"))
        sources.push({...source,locator:source.locator||''})
      }
      if(sources.length>160)throw Error(uiText("本节依据超过 159 份，请从页首记录判断并选择相关依据。"))
      const subjects=d.entries.filter(e=>e.kind==='subject'&&saved.links.includes(e.id))
      d.show({kind:'claim',values:{
        title:block.title,brief:copy.length<=2400?copy:'',category:'研究判断',state:'review',
        origin:saved.origin==='replay'?'replay':saved.origin==='assistant'?'assistant':'manual',
        links:[saved.id,...subjects.map(e=>e.id)].slice(0,160),sources,
      }})
    }catch(e){d.notify(textOf(e))}finally{setRecording('')}
  }
  const chosen=blocks.find(b=>b.id===pin)
  return <div className="adk-stack adk-sections" ref={holder}>
    {subject&&<div className="adk-page-selector">
      <div className="adk-page-links" role="group" aria-label={uiText("研究页面")} ref={nav}>
        {groups.map(g=><button key={g.id} className="adk-btn" title={g.title} aria-pressed={selected===g}
          onClick={()=>{if(g!==selected)enter(g.id)}}>{g===start&&<House aria-label={uiText("首页")}/>}
          <span className="adk-ellipsis">{g.title}</span><small>{g.blocks.length}</small></button>)}
      </div>
      {!ro&&<button className="adk-btn adk-quiet" onClick={()=>dialog('new')}><Plus/>{uiText("新建页面")}</button>}
    </div>}
    <div className="adk-row adk-notehead"><h2>{!subject?uiText("工作记录"):selected.title}</h2><div className="adk-grow"/>
      {!ro&&<>
        {blocks.some(b=>b.text.trim()||b.links.length||b.sources?.length)&&
          <button className="adk-btn adk-quiet" title={uiText("选择章节和图表，整理为文稿或演示文稿")} onClick={()=>compose(true)}><FileText/>{uiText("选章成稿")}</button>}
        <button className="adk-btn adk-border" onClick={add}><Plus/>{uiText("添加章节")}</button>
        {subject&&groups.length>1&&<Menu title={uiText("页面设置")} variant="adk-icon" label={<MoreHorizontal/>} align="right">
          <button onClick={()=>put(groups,selected.id)} disabled={start===selected}><House/>{start===selected?uiText("当前首页"):uiText("设为首页")}</button>
          {index>0&&<>
            <button onClick={()=>dialog('rename')}><Pencil/>{uiText("重命名页面")}</button>
            <button disabled={index===1} onClick={()=>put(arrange(groups,index,-1))}><ArrowLeft/>{uiText("页面左移")}</button>
            <button disabled={index===groups.length-1} onClick={()=>put(arrange(groups,index,1))}><ArrowRight/>{uiText("页面右移")}</button>
            <button onClick={()=>dialog('remove')}><Trash2/>{uiText("移除页面")}</button>
          </>}
        </Menu>}
      </>}
    </div>
    {blocks.map((b,i)=>{
      const entries=b.links.map(k=>d.entries.find(r=>r.id===k)).filter((r):r is Entry=>!!r)
      const attached=(b.sources||[]).map(k=>file.sources.find(s=>keyOf(s)===k))
      const expandable=collapsed.includes(b.id),active=editing===b.id
      return <section className="adk-panel adk-note" key={b.id}>
        <header><button className="adk-btn adk-icon" title={expandable?uiText("展开"):uiText("折叠")} onClick={()=>fold(expandable?collapsed.filter(k=>k!==b.id):[...collapsed,b.id])}>{expandable?<ChevronRight/>:<ChevronDown/>}</button>
          {!ro&&active?<input className="adk-plain" aria-label={uiText("章节标题")} maxLength={140} value={b.title} onChange={e=>patch(b.id,{title:e.target.value})}/>:<h2>{b.title||uiText("未命名章节")}</h2>}
          <div className="adk-grow"/>
          {!ro&&<><button title={uiText("添加图表、表格或判断")} aria-label={(uiText("展示内容") + " ")+b.title} className="adk-btn adk-quiet adk-add-content" onClick={()=>setPin(b.id)}><Link2/><span>{b.links.length||attached.length?uiText("管理内容"):uiText("添加内容")}</span></button>
            {(b.text.trim()||attached.length>0)&&<button type="button" className="adk-btn adk-quiet adk-add-content"
              title={uiText("将选中文字或本节笔记与原始依据带入待核实判断")} aria-label={(uiText("记录本节判断") + " ")+b.title}
              disabled={!!recording||!d.indexed} onMouseDown={event=>event.preventDefault()}
              onClick={event=>void record(b,event.currentTarget.closest('section'))}>
              <BookmarkPlus/><span>{recording===b.id?uiText("保存中…"):uiText("记判断")}</span>
            </button>}
            <button className="adk-btn adk-quiet" onClick={()=>{edit(active?'':b.id);fold(collapsed.filter(k=>k!==b.id))}}>{active?<><Check/>{uiText("完成")}</>:<><Pencil/>{uiText("编辑")}</>}</button>
            <Menu title={(uiText("调整章节") + " ")+b.title} variant="adk-icon" label={<MoreHorizontal/>} align="right">
              <button disabled={i===0} onClick={()=>store(arrange(blocks,i,-1))}><ArrowUp/>{uiText("上移")}</button>
              <button disabled={i===blocks.length-1} onClick={()=>store(arrange(blocks,i,1))}><ArrowDown/>{uiText("下移")}</button>
              {subject&&groups.length>1&&groups.filter(g=>g!==selected).map(g=><button key={g.id} title={g.title} onClick={()=>transfer(b,g.id)}><CornerUpRight/><span className="adk-ellipsis">{uiText("移至「")}{g.title}」</span></button>)}
              <button onClick={()=>{if(!b.text&&!b.links.length&&!attached.length||confirm(uiText("从本版移除此章节？之前已保存的版本仍会保留。")))store(blocks.filter(x=>x!==b))}}><Trash2/>{uiText("移除章节")}</button>
            </Menu></>}
        </header>
        {!expandable&&<>
          {active&&!ro?<textarea className="adk-input" value={b.text} rows={Math.max(5,Math.min(16,b.text.split('\n').length+2))} aria-label={b.title+uiText("内容")} autoFocus placeholder={uiText("记录证据、自己的理解、还要验证的假设…")} onChange={e=>patch(b.id,{text:e.target.value})}
            onSelect={e=>{
              const t=e.currentTarget,a=t.selectionStart,z=t.selectionEnd,was=b.text
              if(z>a)d.noteSelection(file.id,{label:selected.id?selected.title+' / '+b.title:b.title,text:was.slice(a,z),apply(replacement){
                const current=buffer.get().file!,list=current.data.blocks as Block[]
                if(list.find(s=>s.id===b.id)?.text!==was)throw Error(uiText("这段文字已修改，请重新选择。"))
                buffer.change({...current.data,blocks:list.map(s=>s.id===b.id?{...s,text:was.slice(0,a)+replacement+was.slice(z)}:s)})
              }})
            }}/>:b.text?<p className="adk-bodytext" onDoubleClick={()=>!ro&&edit(b.id)}>{b.text}</p>:!b.links.length&&!attached.length&&<button className="adk-blank-note" disabled={ro} onClick={()=>edit(b.id)}>{ro?uiText("未记录"):uiText("写下你的理解，或关联已有图表和数据…")}</button>}
          {entries.map(e=><Suspense fallback={<EntryRow e={e}/>} key={e.id}><OverviewData entry={e}
            view={b.tables?.[e.id]} change={ro?undefined:next=>{
              const tables={...b.tables}
              if(next)tables[e.id]=next
              else delete tables[e.id]
              patch(b.id,{tables})
            }}/></Suspense>)}
          {entries.length!==b.links.length&&<small>{d.indexed?uiText("部分展示内容已归档或不再可见。"):d.pending?uiText("正在核对关联内容…"):uiText("关联内容尚未取得。")}</small>}
          {attached.map((s,i)=>s?<div key={keyOf(s)}><SourceButton s={s}/>{s.kind==='web'&&s.locator&&<div className="adk-webref-note">{s.locator}</div>}</div>:<small key={i}>{uiText("固定依据已解除关联，请重新选择。")}</small>)}
        </>}
      </section>
    })}
    {!blocks.length&&<Empty action={!ro&&<button className="adk-btn adk-border" onClick={add}>{uiText("写第一节")}</button>}>
      {ro?uiText("暂无研究记录"):uiText("从一节笔记开始，放入资料、工作簿或图表。")}
    </Empty>}
    {writing&&!ro&&<WithDirectory close={()=>compose(false)}>
      <PageDraft buffer={buffer} file={file} page={selected} close={()=>compose(false)}/>
    </WithDirectory>}
    {mode&&!ro&&<PageDialog mode={mode} groups={groups} active={selected} commit={commit} close={()=>dialog(undefined)}/>}
    {chosen&&!ro&&<WithDirectory close={()=>setPin('')}><StudyLinks item={file} block={chosen} close={()=>setPin('')} save={(links,keys,refs)=>{
      const tables=Object.fromEntries(Object.entries(chosen.tables||{}).filter(([id])=>links.includes(id)))
      const groupsNext=sections(blocks.map(b=>b.id===pin?{...b,links,sources:keys,tables}:b))
      const related=links.filter(id=>d.entries.some(e=>e.id===id&&!e.links.includes(file.id)))
      buffer.change(orderedNotes(file.data,groupsNext,start.id),{
        links:[...new Set([...file.links,...related])],
        sources:refs.reduce((list,s)=>addSource(list,s),file.sources),
      })
      fold(collapsed.filter(id=>id!==pin))
    }}/></WithDirectory>}
  </div>
}
