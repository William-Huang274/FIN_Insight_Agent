import { uiText } from '../../i18n/locale';
import {categoryName} from './organization'
import type {WorkEvent} from '../../api/projectWork'
import {workUrl} from '../../api/projectWork'
import {homeUrl,keyOf,sourceNames,status,types,type Entry,type Material} from './records'

export type EventRow={
  key:string;at:string;caption:string;title:string;group:string;detail?:string;url?:string
  entry?:Entry;material?:Material
}
export const recentFirst=(a:EventRow,b:EventRow)=>Date.parse(b.at)-Date.parse(a.at)
const actions={create:uiText("会话摘录"),update:uiText("记忆调整"),goal:uiText("项目目标"),remove:uiText("移除摘录")}
export function excerptEvents(p:string,events:WorkEvent[]):EventRow[]{
  return events.map((r,i)=>({key:'item/'+r.id+':'+i,at:r.at,title:r.title,group:'目标与摘录',caption:actions[r.action],
    url:workUrl(p,['remove','goal'].includes(r.action)?undefined:r.id)}))
}

const edits:Record<string,string>={edit:uiText("修订"),save:uiText("创建"),organize:uiText("整理"),review:uiText("复核"),restore:uiText("恢复"),assistant:uiText("AI 修订")}
// The directory contains the latest authorized version per entry. It is
// neither a log of individual keystrokes nor evidence of the user's adoption.
export function changeLabel(e:Entry){
  const state=e.archived?uiText("已归档"):status[e.state]
  const label=e.kind==='claim'&&e.category?categoryName(e.category):types[e.kind]
  return [label,state,'v'+e.revision].join(' · ')
}

export function deskEvents(project:string,items:Entry[],materials:Material[],events:WorkEvent[]):EventRow[]{
  const rows=excerptEvents(project,events)
  for(const e of items){
    if(e.kind==='settings')continue
    const group=e.kind==='claim'||e.kind==='forecast'?'判断与预测':
      e.kind==='subject'||e.kind==='work'?'对象与工作':'文件'
    const detail=[changeLabel(e),edits[e.action],e.reason].filter(Boolean).join(' · ')
    rows.push({key:'entry/'+e.id,group,caption:e.kind==='claim'&&e.category==='分歧'?uiText("研究分歧"):types[e.kind],entry:e,
      at:e.updated_at,title:e.title,detail,url:homeUrl(project,e.kind==='folder'?'files':'record',e.id)})
  }
  for(const m of materials){
    if(m.kind==='document'||m.kind==='sec'){
      rows.push({key:keyOf(m),group:'文件',caption:m.kind==='sec'?uiText("财务快照"):(m.sequence||0)>1?uiText("文件修订"):uiText("文件入库"),
        at:m.updated_at,title:m.title,material:m,detail:[m.folder,m.sequence&&'v'+m.sequence].filter(Boolean).join(' · ')})
    }else if(m.kind==='model'||m.kind==='question'){
      rows.push({key:keyOf(m),group:'模型与问题',caption:sourceNames[m.kind],at:m.updated_at,title:m.title,
        material:m,detail:[m.period,m.unit,m.version&&'v'+m.version].filter(Boolean).join(' · ')})
    }
  }
  return rows
}
