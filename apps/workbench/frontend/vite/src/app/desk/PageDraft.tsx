import { uiText } from '../../i18n/locale';
import {useState,type FormEvent} from 'react'
import {FileText,Presentation} from 'lucide-react'
import {type FileData,textOf} from './records'
import type {StudyGroup} from './studyOutline'
import type {Buffer} from './buffers'
import type {ThemeName} from './DeckLayout'
import {Field,Modal,useDesk} from './workspace'

export function PageDraft({file,page,buffer,close}:{
  file:FileData;page:StudyGroup;buffer:Buffer;close:()=>void
}){
  const d=useDesk()
  const usable=page.blocks.filter(b=>b.text.trim()||b.links.length||b.sources?.length)
  const [picked,pick]=useState(usable.map(b=>b.id))
  const [talk,setTalk]=useState(false)
  const [theme,setTheme]=useState<ThemeName>('navy')
  const [custom,rename]=useState<string|null>(null)
  const name=custom??(file.title+' · '+(page.id?page.title:talk?'研究简报':'研究笔记')).slice(0,180)
  const [includeMedia,include]=useState(true)
  const [busy,working]=useState(false),[error,fail]=useState('')
  const selected=usable.filter(b=>picked.includes(b.id))
  const links=new Map(d.entries.map(e=>[e.id,e]))
  const media=selected.flatMap(b=>b.links.filter(id=>links.get(id)?.kind==='figure'||b.tables?.[id]))
  const title=name.trim()
  async function create(event:FormEvent){
    event.preventDefault()
    if(!title||!selected.length||busy)return
    working(true)
    fail('')
    try{
      const [saved,writer]=await Promise.all([buffer.flush(),talk?import('./pageDeck'):import('./pageDocument')])
      const stale=()=>buffer.get().dirty||buffer.get().saving
      if(!saved||stale()||saved.data!==file.data)throw Error(uiText("研究页有更新，请关闭后重新选择。"))
      const input={pool:d.pool,file:saved,title,blocks:selected,entries:d.entries,includeMedia}
      const draft='pageDeck' in writer?await writer.pageDeck(input,theme):await writer.pageDocument(input)
      if(stale())throw Error(uiText("研究页有更新，请关闭后重新选择。"))
      await d.create(draft)
      close()
    }catch(e){fail(textOf(e))}
    finally{working(false)}
  }
  return <Modal title={uiText("用所选章节创建文稿")} onClose={close} block={busy}>
    <form className="adk-form" onSubmit={create}>
      <div className="adk-form-body">
        <div className="adk-row">
          <div className="adk-filter" role="group" aria-label={uiText("交付格式")}>
            <button type="button" className="adk-btn" aria-pressed={!talk} disabled={busy} onClick={()=>{setTalk(false);fail('')}}><FileText/>{uiText("文稿")}</button>
            <button type="button" className="adk-btn" aria-pressed={talk} disabled={busy} onClick={()=>{setTalk(true);fail('')}}><Presentation/>{uiText("演示文稿")}</button>
          </div>
          {talk&&<select className="adk-input" style={{width:'auto'}} aria-label={uiText("演示主题")} value={theme} disabled={busy}
            onChange={e=>setTheme(e.target.value as ThemeName)}>
            <option value="navy">{uiText("海军蓝")}</option><option value="jade">{uiText("松石绿")}</option>
            <option value="blue">{uiText("钴蓝")}</option><option value="umber">{uiText("墨金")}</option>
          </select>}
        </div>
        <Field label={uiText("文稿标题")}><input className="adk-input" data-focus value={name} required maxLength={180}
          disabled={busy} onChange={e=>rename(e.target.value)}/></Field>
        <div className="adk-row"><strong>{file.kind==='work'?uiText("工作记录"):page.title}</strong><div className="adk-grow"/>
          <button className="adk-btn adk-quiet" type="button" disabled={busy}
            onClick={()=>pick(selected.length===usable.length?[]:usable.map(b=>b.id))}>{selected.length===usable.length?uiText("取消全选"):uiText("全选")}</button>
        </div>
        <div className="adk-draft-picks">{usable.map(block=>{
          const entries=block.links.map(id=>links.get(id))
          const summary=[block.text.trim()?'笔记':'',...entries.map((r,i)=>r?
            (block.tables?.[r.id]?.range||r.title)+' · v'+r.revision:(uiText("第") + " ")+(i+1)+(" " + uiText("项不可用"))),
            block.sources?.length?block.sources.length+' 份原始资料':''].filter(Boolean)
          return <label key={block.id}>
            <input type="checkbox" disabled={busy} checked={picked.includes(block.id)} aria-label={block.title}
              onChange={e=>pick(e.target.checked?[...picked,block.id]:picked.filter(id=>id!==block.id))}/>
            <span>{block.title||uiText("未命名章节")}<small>{summary.join('、')}</small></span>
          </label>
        })}</div>
        {!!media.length&&<label className="adk-row"><input type="checkbox" checked={includeMedia} disabled={busy}
          onChange={e=>include(e.target.checked)}/>{uiText("插入所选表格区域和图表（")}{media.length}{" " + uiText("处）")}</label>}
        <small>{talk?uiText("按章节分页，图表与判断单列，原文链接保留在演讲者备注。"):uiText("按本页顺序生成独立草稿，保留版本出处和判断状态。")}{uiText("未选区的表格仅附引用。不会更新原件或调用模型。")}</small>
        {error&&<p role="alert" className="adk-error">{error}</p>}
      </div>
      <footer><span>{uiText("已选") + " "}{selected.length} / {usable.length}{" " + uiText("节")}</span><div className="adk-grow"/>
        <button className="adk-btn adk-border" type="button" onClick={close} disabled={busy}>{uiText("取消")}</button>
        <button className="adk-btn adk-primary" disabled={busy||!selected.length||!title}>{talk?<Presentation/>:<FileText/>}{busy?uiText("正在整理…"):talk?uiText("创建演示文稿"):uiText("创建文稿")}</button>
      </footer>
    </form>
  </Modal>
}
