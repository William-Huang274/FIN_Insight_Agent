import { uiText } from '../../i18n/locale';
import type { JSONContent } from '@tiptap/core'
import { strToU8, zipSync } from 'fflate'
import { dateLabel, editionUrl, origins, readEntry, status, textOf, types, type Entry, type FileData } from './records'
import { groupNotes } from './studyOutline'
import { imageData, text } from './PublishingContent'
import { wordBlob } from './WordExport'
import type { Figure } from './EditorBridge'

export type Options = { notes: boolean; comparisons: boolean }
type Result = { file: Blob; extension: string; detail?: string }
type Part = { entry: Entry; name: string; detail: string; hash: string }
export const safeName = (value: string) => Array.from(value.normalize('NFC')
  .replace(/[<>:"/\\|?*\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g,' ')
  .replace(/\s+/g,' ').trim()).slice(0,52).join('').replace(/[. ]+$/g,'') || uiText("研究成果")

async function render(file: FileData, p: string, options: Options, signal: AbortSignal): Promise<Result> {
  const { data, title } = file
  if (file.kind === 'sheet') {
    const [{ loadBook }, { runFileTask }] = await Promise.all([import('./sheets/workbook'),import('./sheets/fileTask')])
    const book = loadBook(data)
    const selected = book.sheets.flatMap(s => s.scenarios.map(x => ({sheetId:s.id,scenarioId:x.id})))
    const result = await runFileTask({
      book,
      delivery: selected.length && options.comparisons ? { mode:'comparison', title, selected } : undefined,
    }, signal)
    if (result.asText) throw Error((uiText("有") + " ")+result.asText+(" " + uiText("个计算异常或超精度单元格，请先在工作簿里核对或单独导出。")))
    if (result.skipped.length) throw Error((uiText("部分图表无法交付，请先核对") + " ")+result.skipped[0])
    const detail = [
      result.comparison ? '含 '+selected.length+' 个试算方案，保留基准输入' : selected.length ? '仅基准数据' : '',
      result.chartCount ? '「'+result.chartSheet+'」含 '+result.chartCount+' 张可编辑图表' : '',
    ].filter(Boolean).join(' · ')
    return { extension:'xlsx', file:new Blob([result.buffer]), detail }
  }
  if (file.kind === 'document') {
    const { savedDocument } = await import('./DocumentEditor')
    return { extension:'docx', file:await wordBlob(savedDocument(data),title,{compact:true}) }
  }
  if (file.kind === 'deck') {
    const [{ initialDeck }, { presentationBlob }] = await Promise.all([import('./DeckModel'),import('./DeckExport')])
    return { extension:'pptx', file:await presentationBlob(initialDeck(data,title),title,p) }
  }
  if (file.kind === 'figure') {
    const url = imageData((data.figure as Figure)?.png)
    if (!url) throw Error(uiText("未找到可导出的图版。"))
    const bytes = Uint8Array.from(atob(url.split(',')[1]), c=>c.charCodeAt(0))
    const extension = url.startsWith('data:image/jpeg') ? 'jpg' : 'png'
    return { extension, file:new Blob([bytes]) }
  }
  throw Error(uiText("只能打包文稿、演示文稿、工作簿和图版。"))
}

function cover(anchor:Entry & Partial<Pick<FileData,'data'>>, project:string, parts:Part[], notes:boolean, created:string): JSONContent {
  const run = (value:string, href=''):JSONContent=>({type:'text',text:value,...href?{marks:[{type:'link',attrs:{href}}]}:{}})
  const line = (value:string,level=0):JSONContent=>({
    type:level?'heading':'paragraph',...level?{attrs:{level}}:{},content:[run(value)],
  })
  const content:JSONContent[]=[
    line(anchor.title,1),
    {type:'paragraph',content:[run([anchor.category||types[anchor.kind],status[anchor.state],origins[anchor.origin]].join('   /   ')+'     '),
      run('原记录 v'+anchor.revision,editionUrl(project,anchor.id,anchor.revision)),run('     '+dateLabel(created))]},
  ]
  if(notes){
    if(anchor.brief)content.push(line(anchor.brief))
    const pending=Array.isArray(anchor.data?.steps)?anchor.data.steps
      .filter(step=>step?.done===false&&text(step?.label).trim()).map(step=>text(step.label).trim()):[]
    if(pending.length)content.push(line('尚待核实 · '+pending.length+' 项',2),...pending.map((label,i)=>line((i+1)+'　'+label)))
    for(const page of groupNotes(anchor.data||{}))for(const block of page.blocks){
      const body=text(block?.text).trim()
      if(!body)continue
      const title=[page.id?page.title:'',text(block.title)].filter(Boolean).join(' / ')
      if(title)content.push(line(title,2))
      content.push(...body.split(/\r?\n/).filter(t=>t.trim()).map(t=>line(t)))
    }
  }
  const cell=(nodes:JSONContent[],head=false)=>({type:head?'tableHeader':'tableCell',content:[{type:'paragraph',content:nodes}]})
  const rows=parts.map(({entry:e,name,detail})=>({
    type:'tableRow', content:[
      cell([run(name)]),
      cell([run(origins[e.origin]+' · '+status[e.state]+(detail?' · '+detail:''))]),
      cell([run('查看 v'+e.revision,editionUrl(project,e.id,e.revision)),run('   '+dateLabel(e.updated_at))]),
    ],
  }))
  content.push(line('文件与版本',2),{type:'table',content:[
    {type:'tableRow',content:['文件名','记录性质与状态','工作台原版'].map(label=>cell([run(label)],true))},...rows,
  ]},line('版本链接需要项目访问权限。交付时保留各文件的原有状态，草稿和历史回放不代表已采用的研究判断。'))
  return {type:'doc',content}
}

async function sha256(bytes:Uint8Array<ArrayBuffer>){
  const hash=await crypto.subtle.digest('SHA-256',bytes)
  return Array.from(new Uint8Array(hash)).map(b=>b.toString(16).padStart(2,'0')).join('')
}
function receipt(p:string,e:Entry){
  return {id:e.id,kind:e.kind,title:e.title,state:e.state,origin:e.origin,revision:e.revision,
    digest:e.digest,updated_at:e.updated_at,url:new URL(editionUrl(p,e.id,e.revision),location.origin).href}
}

export async function makeHandoff(anchor:Entry & Partial<Pick<FileData,'data'>>, project:string, rows:Entry[], options:Options,
  signal:AbortSignal, progress:(message:string)=>void) {
  const files:Record<string,Uint8Array>={}
  const parts:Part[]=[]
  const created=new Date().toISOString()
  // Do not mix a newer file or an unsaved local view with the revisions the
  // analyst selected. The server authorizes each read against the project.
  for (const [index,entry] of rows.entries()){
    signal.throwIfAborted()
    progress((index+1)+' / '+rows.length+'　'+entry.title)
    try{
      const pinned=await readEntry(project,entry.id,entry.revision)
      signal.throwIfAborted()
      if(pinned.id!==entry.id||pinned.kind!==entry.kind||pinned.revision!==entry.revision||
          pinned.digest!==entry.digest||pinned.archived)throw Error(uiText("所选版本已变化或无法核对，请重新选择。"))
      const result=await render(pinned,project,options,signal)
      signal.throwIfAborted()
      const name=String(index+1).padStart(2,'0')+' '+safeName(entry.title)+' v'+entry.revision+'.'+result.extension
      const bytes=new Uint8Array(await result.file.arrayBuffer())
      files[name]=bytes
      parts.push({entry,name,detail:result.detail||'',hash:await sha256(bytes)})
    }catch(e){
      signal.throwIfAborted()
      throw Error('《'+entry.title+'》'+textOf(e))
    }
  }
  progress('正在核对文件清单')
  const doc=cover(anchor,project,parts,options.notes,created)
  const coverName=uiText("00 交接清单.docx")
  const bytes=new Uint8Array(await (await wordBlob(doc,anchor.title,{compact:true})).arrayBuffer())
  files[coverName]=bytes
  const manifest={format:'finsight.delivery.v1',created,anchor:receipt(project,anchor),
    cover:{name:coverName,sha256:await sha256(bytes)},options,
    files:parts.map(({name,entry,detail,hash})=>({...receipt(project,entry),name,detail,sha256:hash}))}
  files['versions.json']=strToU8(JSON.stringify(manifest,null,2))
  signal.throwIfAborted()
  // Office formats and raster images are compressed already.
  const zipped=zipSync(files,{level:0})
  return {doc,blob:new Blob([zipped as Uint8Array<ArrayBuffer>],{type:'application/zip'})}
}
