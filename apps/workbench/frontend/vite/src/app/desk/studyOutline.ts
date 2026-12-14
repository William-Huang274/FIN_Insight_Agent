import type {Content} from './EditorBridge'
import type {Block} from './organization'
import {keyOf, titleFor, types, type Entry, type Source} from './records'

export type StudyPage={id:string;title:string}
export type StudyGroup=StudyPage & {blocks:Block[]}
export const basePage={id:'',title:'研究框架'}

// One block store keeps older subjects and work notes usable without a migration.
// An unassigned block (or a reference to a removed page) stays visible on the first page.
export function groupNotes(data:Content):StudyGroup[]{
  const first={...basePage,blocks:[] as Block[]}
  const groups=new Map<string,StudyGroup>([['',first]])
  if(Array.isArray(data.studyPages))for(const page of data.studyPages){
    if(typeof page?.id==='string'&&page.id&&typeof page.title==='string'&&!groups.has(page.id))
      groups.set(page.id,{id:page.id,title:page.title,blocks:[]})
  }
  if(Array.isArray(data.blocks))for(const b of data.blocks){
    if(b&&typeof b.id==='string'&&typeof b.title==='string'&&typeof b.text==='string'){
      const group=groups.get(b.page)||first
      group.blocks.push({...b,links:Array.isArray(b.links)?b.links:[],page:group.id})
    }
  }
  return [...groups.values()]
}
export function arrange<T>(items:T[],from:number,delta:number):T[]{
  const to=from+delta
  if(from<0||from>=items.length||to<0||to>=items.length)return items
  const next=items.slice()
  next.splice(to,0,...next.splice(from,1))
  return next
}
export function orderedNotes(data:Content,groups:StudyGroup[],start=data.studyStart):Content{
  return {...data,
    studyPages:groups.slice(1).map(({id,title})=>({id,title})),
    studyStart:groups.some(g=>g.id===start)?start:'',
    blocks:groups.flatMap(g=>g.blocks.map(b=>({...b,page:g.id}))),
  }
}
export function notesForText(data:Content,entries:Entry[]=[],sources:Source[]=[]){
  const lookup=new Map(entries.map(e=>[e.id,e]))
  const refs=new Map(sources.map(s=>[keyOf(s),s]))
  return groupNotes(data).flatMap(page=>{
    const blocks=page.blocks.flatMap(b=>{
      const linked=b.links.map(id=>lookup.get(id)).filter((r):r is Entry=>!!r)
        .map(r=>{
          const table=b.tables?.[r.id]
          const location=table?' · '+table.name+'!'+table.range+(table.raw?' · 原始数值':'')+
            (table.revision!==r.revision?'（选区设于 v'+table.revision+'，待复核）':''):''
          return types[r.kind]+' · '+r.title+' · v'+r.revision+location
        })
      const fixed=(b.sources||[]).map(id=>refs.get(id)).filter((s):s is Source=>!!s).map(s=>'依据 · '+titleFor(s))
      const content=[b.text.trim(),...linked,...fixed].filter(Boolean).join('\n\n')
      return content?[(page.id?'### ':'## ')+(b.title||'未命名章节')+'\n\n'+content]:[]
    })
    return page.id&&blocks.length?['## '+page.title,...blocks]:blocks
  })
}
