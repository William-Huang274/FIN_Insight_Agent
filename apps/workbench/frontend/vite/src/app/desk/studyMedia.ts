import { uiText } from '../../i18n/locale';
import type {Buffers} from './buffers'
import {imageData} from './PublishingContent'
import type {Figure} from './EditorBridge'
import {editionUrl,type Entry} from './records'

// Reuse the same authorized saved edition for display and document creation.
// Never publish the entire top-left preview as if it had been selected.
export function studyPreview(pool:Buffers,row:Entry){
  return pool.preview(row,async file=>{
    const {id,title,revision,digest}=file
    if(row.kind==='figure'){
      const original=file.data.figure as Figure
      const img=imageData(original?.png)
      if(!img)throw Error(uiText("图表预览不可用，请检查图版。"))
      return {img,figure:{...original,png:img,title,galleryId:id,galleryRevision:revision}}
    }
    if(row.kind!=='sheet')throw Error(uiText("请选择工作簿或图表。"))
    const ref={title,ref:id+' · '+digest.slice(0,12),url:new URL(editionUrl(pool.project,id,revision),location.origin).href}
    return {sheets:(await import('./sheets/publication')).publicationSheets(file.data,{id,title,revision},ref)}
  })
}
