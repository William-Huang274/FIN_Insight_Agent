import { uiText } from '../../i18n/locale';
import {ExtraMedia} from './MediaContext'
import {lazy,Suspense,useEffect,useMemo,useRef,useState} from 'react'
import {ArrowRight,ChartColumn,Download,FileSpreadsheet,FolderOpen,RefreshCw} from 'lucide-react'
import type {EditorProps,TableSeed,Figure,Content} from './EditorBridge'
import {asSource,cardOf,editionUrl,keyOf,readEntry,textOf,type Entry,type FileData} from './records'
import type {Buffer} from './buffers'
import {Empty,useDesk} from './workspace'
import {figureCaption,figureSource,imageData,safeLink} from './PublishingContent'
import {publicationSheets,type PublicationSheet} from './sheets/publication'
import {summarizeSheets} from './sheets/workbook'

const Document=lazy(()=>import('./DocumentEditor'))
const Sheet=lazy(()=>import('./SheetEditor'))
const Slides=lazy(()=>import('./DeckEditor'))
type Picked={row:Entry;figures:Figure[];tables:TableSeed[];sheets?:PublicationSheet[]}


function enrich(file:FileData,p:string,publish:boolean):Picked{
  if(file.kind==='figure')return {row:file,figures:[{...(file.data.figure as Figure),title:file.title,galleryId:file.id,galleryRevision:file.revision}],tables:[]}
  const ref={title:file.title+' · v'+file.revision,ref:file.id+' · '+file.digest.slice(0,12),url:new URL(editionUrl(p,file.id,file.revision),window.location.origin).href}
  if(publish){
    const links=file.sources.filter(s=>s.kind==='web'&&safeLink(s.url)).map(({title,url,period,unit})=>({title,url,period,unit}))
    return {row:file,tables:[],figures:[],sheets:publicationSheets(file.data,file,ref,links)}
  }
  return {row:file,tables:summarizeSheets(file.data).map(t=>({...t,originId:file.id,originRevision:file.revision,title:file.title+' / '+t.title,sources:[ref,...t.sources||[]]})),figures:[]}
}
function Picture({file,ro}:{file:FileData;ro:boolean}){
  const d=useDesk(),image=file.data.figure as Figure,src=imageData(image?.png)
  const parent=d.entries.find(e=>e.id===image?.originId&&e.kind==='sheet')
  const [preview,show]=useState<{book:Entry;image:Figure}|null>(null)
  const [busy,setBusy]=useState(false)
  const editable=!!parent&&!parent.archived&&!ro&&!d.ro&&file.state!=='adopted'&&!file.archived
  async function compare(){
    if(!parent||!editable||busy)return
    setBusy(true)
    try{
      const local=d.pool.cached(parent.id)
      if(local?.dirty||local?.saving)throw Error(uiText("工作簿还有改动未保存，请先在表格中保存。"))
      // Read the latest saved edition once, only on request. The snapshot
      // is immutable until the user previews and records another revision.
      const [book,{redrawFigure}]=await Promise.all([readEntry(d.p,parent.id),import('./sheets/figure')])
      if(book.kind!=='sheet'||book.archived||book.id!==parent.id)throw Error(uiText("源工作簿已不可用。"))
      const rendered=await redrawFigure(book.data,image)
      show({book,image:{...rendered,originId:book.id,originRevision:book.revision}})
    }catch(e){d.notify(textOf(e))}finally{setBusy(false)}
  }
  async function update(){
    if(!editable||busy||!preview||!parent)return
    const {book,image:next}=preview
    setBusy(true)
    try{
      const local=d.pool.cached(book.id)
      if(local?.dirty||local?.saving||parent.revision>book.revision||book.id!==parent.id)
        throw Error(uiText("源工作簿有新改动，请保存后重新对照。"))
      const sources=[asSource(book),...file.sources.filter(s=>s.kind!=='entry'||s.id!==book.id)]
      const custom=file.brief&&file.brief!==figureCaption(image)&&file.brief!==(image.source||'').slice(0,2300)
      await d.write({id:file.id,base:file.revision,action:'save',
        reason:('按工作簿「'+book.title+'」v'+book.revision+' 重新制图，保留上一版快照。').slice(0,180),
        card:cardOf({...file,brief:custom?file.brief:figureCaption(next),sources}),
        data:{...file.data,figure:next}})
      d.notify(uiText("已保存新图版。已插入文稿和汇报的图片保持原样。"))
      show(null)
    }catch(e){d.notify(textOf(e))}finally{setBusy(false)}
  }
  return <div className="adk-page">{src?<div className="adk-stack">
    <div className="adk-row"><a download={file.title+'.png'} className="adk-btn adk-border" href={src}><Download/>{uiText("下载 PNG")}</a>
      {parent&&<button className="adk-btn adk-border" onClick={()=>d.open(parent)}><FileSpreadsheet/>{uiText("回到图表编辑器")}<ArrowRight/></button>}
      {editable&&!preview&&<button className="adk-btn adk-border" disabled={busy} onClick={compare}>
        <RefreshCw/>{busy?uiText("正在核对…"):uiText("对照源工作簿")}{parent.revision!==image.originRevision?(" " + uiText("· 有新版本")):''}
      </button>}
      {!d.ro&&!ro&&<button className="adk-btn adk-primary" onClick={()=>d.show({kind:'document',values:{title:file.title+' · 分析',links:[file.id,...file.links],sources:[asSource(file)]},data:{markdown:'# '+file.title+'\n\n![图表]('+src+')\n\n'+'来源　'+figureCaption(image)}})}>{uiText("起草图表说明")}</button>}
    </div>
    {preview&&<section className="adk-stack" aria-label={uiText("核对图表变更")}>
      <div className="adk-row">
        <strong>{uiText("保留已交付的原图，只更新图库。")}</strong>
        <button className="adk-btn adk-border" disabled={busy} onClick={()=>show(null)}>{uiText("取消对照")}</button>
        <button className="adk-btn adk-primary" disabled={busy||!editable||
          (preview.image.png===src&&preview.image.source===image.source&&preview.book.revision===image.originRevision)}
          onClick={update}>{busy?uiText("保存中…"):uiText("保存为新图版")}</button>
      </div>
      <div className="adk-compare-figures">
        {([image,preview.image] as Figure[]).map((item,i)=><div className="adk-picture" key={i}>
          <strong>{i?uiText("本次预览"):uiText("已存快照")} · {figureCaption(item)}</strong>
          <img src={item.png} alt={i?uiText("按源工作簿重绘"):uiText("当前图版")}/>
        </div>)}
      </div>
      {preview.image.png===src&&preview.book.revision===image.originRevision&&preview.image.source===image.source&&
        <p role="status">{uiText("与图库里保存的版本一致。")}</p>}
    </section>}
    {!preview&&<div className="adk-picture"><img src={src} alt={file.title}/>{figureSource(image)&&<details className="adk-picture-source"><summary>{figureCaption(image)}{" " + uiText("· 出处明细")}</summary>
      <p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{figureSource(image)}</p></details>}</div>}
  </div>:<Empty>{uiText("当前版本无法显示该图像。请从版本历史检查原文件。")}</Empty>}</div>
}
// An immutable edition never joins the active editor's save queue. It
// can be opened beside an unsaved draft, including in a writable project.
export function Edition({file}:{file:FileData}){
  const d=useDesk(),desk=useRef(d)
  desk.current=d
  const key='source/'+keyOf(asSource(file))
  const actions=useMemo(()=>{
    const selection=(s:Parameters<EditorProps['onAsk']>[0])=>({
      label:file.title+' · v'+file.revision+' · '+s.label,text:s.text
    })
    return {
      onChange:()=>{},onFigure:()=>{},
      onNotify:(t:string)=>desk.current.notify(t),
      onSelection:(s:Parameters<EditorProps['onSelection']>[0])=>desk.current.noteSelection(key,s?selection(s):null),
      onAsk:(s:Parameters<EditorProps['onAsk']>[0])=>desk.current.ask(undefined,selection(s)),
      figures:[],tables:[]
    }
  },[key,file.title])
  useEffect(()=>()=>desk.current.noteSelection(key,null),[key])
  if(file.kind==='figure')return <Picture file={file} ro/>
  const Editor=file.kind==='document'?Document:file.kind==='sheet'?Sheet:Slides
  return <div className={'adk-office adk-office-'+file.kind}>
    <Suspense fallback={<Empty>{uiText("正在还原文件版式…")}</Empty>}>
      <Editor {...actions} title={file.title+' · v'+file.revision} project={d.p} id={file.id} data={file.data} readOnly/>
    </Suspense>
  </div>
}
export default function Office({file,buffer,ro}:{file:FileData;buffer:Buffer;ro:boolean}){
  const d=useDesk(),desk=useRef(d)
  desk.current=d
  const consumer=file.kind!=='figure'
  const [picked,select]=useState<Picked[]>([])
  const existing=useMemo(()=>consumer?d.entries.filter(e=>e.id!==file.id&&(e.kind==='figure'&&file.kind!=='sheet'||e.kind==='sheet')):[],[consumer,d.entries,file.id,file.kind])
  const [ignore,setIgnore]=useState<string[]>([])
  const add=async(row:Entry)=>{
    const buf=d.pool.cached(row.id)
    if(buf?.dirty||buf?.saving)throw Error((uiText("请先保存") + " ")+row.title+(" " + uiText("的改动。")))
    const data=buf?.file?.revision===row.revision?buf.file:await readEntry(d.p,row.id)
    const item=enrich(data,d.p,file.kind!=='sheet')
    select(old=>[item,...old.filter(o=>o.row.id!==row.id)])
  }
  // Only already open, immutable editions are included automatically.
  // Large, closed workbooks are listed by title until explicitly selected.
  useEffect(()=>{
    if(!consumer)return
    const updates=existing.filter(row=>{
      const b=d.pool.cached(row.id)
      return b?.file?.revision===row.revision&&!b.dirty&&!b.saving&&!ignore.includes(row.id)&&!picked.some(x=>x.row.id===row.id&&x.row.revision===row.revision)
    })
    for(const row of updates)void add(row).catch(()=>setIgnore(current=>[...current,row.id]))
  },[existing])
  const active=useMemo(()=>picked.filter(o=>existing.some(e=>o.row.id===e.id&&o.row.revision===e.revision)),[picked,existing])
  const media=useMemo(()=>({figures:active.flatMap(k=>k.figures),tables:active.flatMap(k=>k.tables)}),[active])
  const remaining=existing.filter(e=>!active.some(s=>s.row.id===e.id))
  const actions=useMemo(()=>({
    onChange:buffer.change,
    onNotify:(message:string)=>desk.current.notify(message),
    onSelection:(s:Parameters<EditorProps['onSelection']>[0])=>desk.current.noteSelection(file.id,s),
    onAsk:(s:Parameters<EditorProps['onAsk']>[0])=>desk.current.ask(buffer.get().file,s),
    onFigure:(f:Figure)=>desk.current.figure(f,file.id),
  }),[buffer,file.id])
  const inserted=(item:TableSeed|Figure)=>{
    const picked=active.find(s=>s.figures.includes(item as Figure)||s.tables.includes(item as TableSeed)||
      ('rows' in item&&s.row.id===item.originId&&s.row.revision===item.originRevision))
    const r=buffer.get().file
    if(!r||!picked||r.sources.some(v=>v.kind==='entry'&&v.id===picked.row.id&&v.version===String(picked.row.revision)))return
    buffer.change(r.data,{sources:[...r.sources,asSource(picked.row)]})
  }
  if(file.kind==='figure')return <Picture key={file.id+':'+file.revision} file={file} ro={ro}/>
  const Component=file.kind==='document'?Document:file.kind==='sheet'?Sheet:Slides
  return <div className={'adk-office adk-office-'+file.kind}><Suspense fallback={<Empty>{uiText("正在打开编辑工具…")}</Empty>}>
    <ExtraMedia.Provider value={{entries:remaining,select:add,inserted,sheets:active.flatMap(k=>k.sheets??[])}}>
      <Component {...actions} {...media} title={file.title} project={d.p} id={file.id} data={file.data} readOnly={ro}/>
    </ExtraMedia.Provider>
  </Suspense></div>
}
