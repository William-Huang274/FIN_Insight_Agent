import { uiText } from '../../i18n/locale';
import {extractDocument,extractDeck,figureSource} from './PublishingContent'
import type {Figure,TableSeed} from './EditorBridge'
import type {FileData} from './records'
import {notesForText} from './studyOutline'

export async function asText(r:FileData):Promise<string>{
  const {data,forecast:f}=r
  if(r.kind==='document')return extractDocument(data)
  if(r.kind==='deck')return extractDeck(data)
  if(r.kind==='figure')return [r.title,figureSource(data.figure as Figure)].join('\n')
  if(r.kind==='sheet'){
    const {summarizeSheets}=await import('./sheets/workbook')
    return summarizeSheets(data).map(tableText).join('\n\n')
  }
  const facts=f&&[f.metric,f.period,f.unit,f.as_of+' 预测 '+f.expected,f.basis,
    f.actual!=null&&[f.released_on+' 披露 '+f.actual,'差额 '+r.variance?.delta,f.finding,f.next_check].join('\n')].filter(Boolean).join('\n')
  const blocks=notesForText(data,[],r.sources)
  const steps=Array.isArray(data.steps)?data.steps.map(b=>(b.done?'[x] ':'[ ] ')+b.label):[]
  return [r.brief,facts,...blocks,...steps,r.next_check].filter(Boolean).join('\n\n')
}
export function tableText(t:TableSeed){
  return [t.title,...t.rows.map(r=>r.map(v=>v??'').join('\t'))].join('\n')
}
export function readCsv(text:string):TableSeed['rows']{
  const rows:TableSeed['rows']=[]
  let quoted=false,line:string[]=[],value=''
  const buf=text.replace(/^\uFEFF/,'').replace(/\r\n?/g,'\n')
  for(let i=0;i<buf.length;i++){
    const c=buf[i]
    if(quoted){
      if(c==='"'&&buf[i+1]==='"'){value+=c;i++}
      else if(c==='"')quoted=false
      else value+=c
    }else if(c==='"'&&value==='')quoted=true
    else if(c===','){line.push(value);value=''}
    else if(c==='\n'){line.push(value);rows.push(line);line=[];value=''}
    else value+=c
  }
  if(quoted)throw Error(uiText("原始记录含未闭合引号，请打开原件检查。"))
  if(value||line.length){line.push(value);rows.push(line)}
  return rows.map(row=>row.map(cell=>{
    if(!cell)return null
    const raw=String(cell)
    if(/^-?(0|[1-9]\d*)(\.\d+)?$/.test(raw)&&raw.replace(/\D/g,'').length<=15)return Number(raw)
    // Untrusted text in a disclosure must never become a spreadsheet formula.
    return /^\s*[=+@-]/.test(raw)?"'"+raw:raw
  }))
}
