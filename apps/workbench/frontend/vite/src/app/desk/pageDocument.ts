import type {JSONContent} from '@tiptap/core'
import {titleFor,type Source,type Start} from './records'
import {chapterContent,referenceLink,type ChapterInput} from './chapterContent'
import {figureBlocks,literal,sourceText,tableBlocks} from './DocumentModel'

function paragraph(value:string):JSONContent{
  return {type:'paragraph',content:literal(value)}
}

function heading(label:string,level:number):JSONContent{
  return {type:'heading',attrs:{level},content:literal(label)}
}

function citation(ref:Source,project:string):JSONContent{
  const {caption,href}=referenceLink(ref,project)
  return {type:'paragraph',content:sourceText(caption,href)}
}

export async function pageDocument(input:ChapterInput):Promise<Start>{
  const {values,replay,assistant,sections}=await chapterContent(input)
  const project=input.pool.project
  const content:JSONContent[]=[heading(input.title,1)]
  for(const section of sections){
    content.push(heading(section.title,2))
    if(section.text)content.push(...section.text.split(/\r?\n/).map(paragraph))
    for(const item of section.items){
      if(item.kind==='table'){
        // The table carries its precise sheet range and edition in the table source line.
        content.push(...tableBlocks(item.table))
      }else if(item.kind==='figure'){
        const blocks=figureBlocks(item.figure)
        const note=blocks.find(n=>n.attrs?.finTrace)
        if(note){
          // Keep Word comments and point the caption at the saved edition.
          const label=note.content?.slice(1).map(n=>n.text).join('')||titleFor(item.ref)
          note.content=sourceText(label,referenceLink(item.ref,project).href)
        }else blocks.push(citation(item.ref,project))
        content.push(...blocks)
      }else{
        if(item.kind==='opinion'){
          content.push(...item.lines.map(paragraph))
          if(item.proof)content.push(citation(item.proof,project))
        }
        content.push(citation(item.ref,project))
      }
    }
  }
  if(replay)content.splice(1,0,paragraph('历史回放 · 请按各期信息截止日核对'))
  if(assistant)content.splice(replay?2:1,0,paragraph('含助手起草的材料，请核对原始依据。'))
  return {kind:'document',values:{...values,category:'研究笔记'},data:{doc:{type:'doc',content}}}
}
