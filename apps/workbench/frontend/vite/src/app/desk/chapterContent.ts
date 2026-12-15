import { uiText } from '../../i18n/locale';
import {addSource,asSource,editionUrl,keyOf,origins,sourceUrl,status,titleFor,types,formatNumber,
  type Entry,type FileData,type Source,type Card} from './records'
import type {Block} from './organization'
import type {Buffers} from './buffers'
import type {Figure,TableSeed} from './EditorBridge'
import {bounds,parseRange} from './sheets/addresses'
import {studyPreview} from './studyMedia'

export function referenceLink(ref:Source,project:string){
  const path=ref.kind==='entry'&&ref.version&&/^[1-9]\d*$/.test(ref.version)
    ?editionUrl(project,ref.id,Number(ref.version)):sourceUrl(project,ref)
  const href=path?(path.startsWith('/')?new URL(path,location.origin).href:path):''
  const caption=[titleFor(ref),ref.period,ref.unit,ref.kind==='web'&&ref.locator].filter(Boolean).join(' · ')
  return {caption,href}
}

const position={support:'支持',oppose:'反对',uncertain:'暂不确定','':''}

function opinion(item:Entry){
  const labels=[origins[item.origin],item.category||types[item.kind],position[item.position],status[item.state]]
  const text=[item.title,labels.filter(Boolean).join(' · '),item.brief,item.next_check&&(uiText("下次核实") + " ")+item.next_check]
  const data=item.forecast
  if(data){
    text.push([data.period,data.metric,data.unit].join(' · '),
      '截至 '+data.as_of+' 预计 '+formatNumber(data.expected)+'。'+data.basis)
    if(data.actual!=null)text.push('实绩 '+formatNumber(data.actual)+'（'+data.released_on+'）　'+data.finding)
    if(data.next_check&&data.next_check!==item.next_check)text.push('下次核实　'+data.next_check)
  }
  return text.filter(Boolean)
}

export type ChapterInput={pool:Buffers;file:FileData;title:string;blocks:Block[];entries:Entry[];includeMedia:boolean}

type Item =
  | {kind:'source';ref:Source}
  | {kind:'opinion';ref:Source;lines:string[];proof?:Source}
  | {kind:'table';ref:Source;table:TableSeed}
  | {kind:'figure';ref:Source;figure:Figure}
type Section={title:string;text:string;items:Item[]}

// Save the exact data chosen by the researcher. A missing or changed range must never be
// silently replaced with the active worksheet, another edition, or the upper-left preview.
export async function chapterContent({pool,file,title,blocks,entries,includeMedia}:ChapterInput){
  const lookup=new Map(entries.map(e=>[e.id,e]))
  const refs=new Map(file.sources.map(s=>[keyOf(s),s]))
  const sections:Section[]=[]
  let sources=[asSource(file)]
  const check=(entry:Entry)=>{
    if(pool.cached(entry.id)?.dirty||pool.cached(entry.id)?.saving)
      throw Error(uiText("请先保存「")+entry.title+uiText("」的修改。"))
  }
  let replay=file.origin==='replay',assistant=file.origin==='assistant'
  const linked=new Set<Entry>()
  for(const block of blocks){
    const items:Item[]=[]
    sections.push({title:block.title||'未命名章节',text:block.text.trim(),items})
    for(const link of block.links){
      const entry=lookup.get(link)
      if(!entry)throw Error('「'+block.title+uiText("」中有不可见的内容，请取消该节或重新选择资料。"))
      check(entry)
      linked.add(entry)
      replay ||= entry.origin==='replay'
      assistant ||= entry.origin==='assistant'
      const fixed=asSource(entry)
      sources=addSource(sources,fixed)
      const view=block.tables?.[link]
      if(includeMedia&&entry.kind==='sheet'&&view){
        const edition=await studyPreview(pool,entry)
        const sheet=edition.sheets?.find(s=>s.id===view.sheetId),area=parseRange(view.range)
        if(!area||!sheet||entry.revision!==view.revision)
          throw Error('「'+entry.title+uiText("」选区或版本已变，请先调整区域，或仅保留引用。"))
        items.push({kind:'table',ref:fixed,table:sheet.extract(bounds(area),view.raw,view.title)})
      }else if(includeMedia&&entry.kind==='figure'){
        const {figure}=await studyPreview(pool,entry)
        if(!figure)throw Error(uiText("请先核对图版「")+entry.title+'」。')
        items.push({kind:'figure',ref:fixed,figure})
      }else if(entry.kind==='claim'||entry.kind==='forecast'){
        const proof=entry.forecast?.proof||undefined
        if(proof)sources=addSource(sources,proof)
        items.push({kind:'opinion',ref:fixed,lines:opinion(entry),proof})
      }else items.push({kind:'source',ref:fixed})
    }
    for(const key of block.sources||[]){
      const source=refs.get(key)
      if(!source)throw Error('「'+block.title+uiText("」的原始依据已解除关联，请先核对。"))
      sources=addSource(sources,source)
      items.push({kind:'source',ref:source})
    }
  }
  if(!blocks.length)throw Error(uiText("请选择有内容的章节。"))
  if(sources.length>160)throw Error(uiText("超过 160 份固定引用，请分章节整理。"))
  // A large image or another workbook may have loaded while the first sheet was edited.
  for(const entry of linked)check(entry)
  const related=entries.filter(v=>v.kind==='subject'&&file.links.includes(v.id))
  const values:Partial<Card>={title,links:[file.id,...related.map(e=>e.id)].slice(0,160),
    state:'draft',origin:replay?'replay':assistant?'assistant':'manual',sources}
  return {values,replay,assistant,sections}
}
