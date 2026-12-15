import { uiText } from '../../i18n/locale';
import {asSource,type Source,type Start,titleFor} from './records'
import {chapterContent,referenceLink,type ChapterInput} from './chapterContent'
import {blankSlide,paginate,tablePages} from './DeckModel'
import {layoutProblem,coverHeading,type ThemeName} from './DeckLayout'
import type {Slide} from './PublishingContent'

export async function pageDeck(input:ChapterInput,theme:ThemeName):Promise<Start>{
  const {values,replay,assistant,sections}=await chapterContent(input)
  const origin=asSource(input.file)
  const cite=(ref:Source)=>referenceLink(ref,input.pool.project)
  const notes=(refs:Source[])=>refs.map(ref=>{
    const {caption,href}=cite(ref)
    return [caption,href].filter(Boolean).join('\n')
  }).join('\n\n')
  const series=[input.file.category||'专题研究',replay&&'历史回放',assistant&&'含 AI 起草'].filter(Boolean).join(' · ')
  const banner=series.length<=36?series:[replay&&'历史回放',assistant&&'含 AI 起草','研究简报'].filter(Boolean).join(' · ')
  const dates=(values.sources||[]).flatMap(s=>s.kind==='web'&&s.period&&/^\d{4}-\d{2}-\d{2}$/.test(s.period)?[s.period]:[]).sort()
  const period=dates.length?'所引网页发布日期　'+[...new Set([dates[0],dates[dates.length-1]])].join(' 至 '):''
  const subtitle=[input.title!==input.file.title&&input.file.title,period].filter(Boolean).join('\n')
  const slides=[blankSlide({layout:'cover',series:banner,title:coverHeading(input.title),body:subtitle,notes:notes([origin])})]
  for(const [index,section] of sections.entries()){
    const refs=section.items.flatMap(item=>item.kind==='source'?[item.ref]:[])
    const marker=String(index+1).padStart(2,'0')+'　'+banner
    const head={title:section.title,series:marker.length<=36?marker:banner}
    const citeSection=(other:Source[])=>{
      const related=[...other,...refs]
      const source=(related.length?related:[origin]).map(ref=>[titleFor(ref),ref.period,ref.unit].filter(Boolean).join(' · ')).join('　·　')
      return {source,notes:notes([origin,...related])}
    }
    // Restoring notes on continuations is specific to a generated section. In
    // the editor a researcher's own speaker notes may apply only to page one.
    const add=(fields:Partial<Slide>)=>{
      const slide=blankSlide({...head,...fields})
      for(const page of paginate(slide))slides.push({...page,notes:slide.notes})
    }
    const exhibits=section.items.filter(item=>item.kind!=='source')
    if(section.text||!exhibits.length){
      const body=section.text||refs.map(ref=>cite(ref).caption).join('\n')
      add({body,...citeSection([])})
    }
    for(const item of exhibits){
      if(item.kind==='opinion'){
        const [title,...body]=item.lines
        add({title,body:body.join('\n'),...citeSection(item.proof?[item.ref,item.proof]:[item.ref])})
      }else if(item.kind==='table'){
        for(const area of tablePages(item.table))
          add({layout:'evidence',...area,...citeSection([item.ref])})
      }else if(item.kind==='figure'){
        add({layout:'evidence',figure:item.figure,...citeSection([item.ref])})
      }
    }
  }
  for(const [i,slide] of slides.entries()){
    const problem=layoutProblem(slide)
    if(problem)throw Error((uiText("第") + " ")+(i+1)+(" " + uiText("页「"))+slide.title+'」'+problem)
  }
  return {kind:'deck',values:{...values,category:'研究简报'},data:{theme,slides}}
}
