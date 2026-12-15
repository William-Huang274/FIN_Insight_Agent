import { uiText } from '../../i18n/locale';
import {useEffect,useState} from 'react'
import {ArrowUpRight} from 'lucide-react'
import {studyPreview} from './studyMedia'
import {EntryRow} from './Overview'
import {useDesk} from './workspace'
import {type Entry} from './records'
import type {Preview} from './buffers'
import type {StudyRange} from './organization'
import {StudyTable} from './StudyTable'
export default function StudyAssets({entry:r,view,change}:{entry:Entry;view?:StudyRange;change?:(next?:StudyRange)=>void}){
  const d=useDesk()
  const [item,show]=useState<Preview&{rev:number;id:string;digest:string;error?:boolean}>()
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    if(!['sheet','figure'].includes(r.kind))return
    let live=true
    queueMicrotask(()=>{
      if(!live)return
      void studyPreview(d.pool,r).then(preview=>{
        if(live)show({...preview,rev:r.revision,id:r.id,digest:r.digest})
      }).catch(()=>{if(live)show({id:r.id,rev:r.revision,digest:r.digest,error:true})})
    })
    return ()=>{live=false}
  },[d.pool,r.id,r.revision,r.digest,r.kind,attempt])
  if(!item||item.id!==r.id||item.rev!==r.revision||item.digest!==r.digest)return <EntryRow e={r}/>
  if(item.error)return <div className="adk-embed"><EntryRow e={r}/>
    <small>{uiText("暂时无法预览该版本。")}</small><button className="adk-btn adk-quiet" onClick={()=>{show(undefined);retry(n=>n+1)}}>{uiText("重新读取预览")}</button>
  </div>
  if(item.sheets)return <StudyTable entry={r} sheets={item.sheets} view={view} change={change}/>
  return <div className="adk-embed">
    <EntryRow e={r} tail={<ArrowUpRight/>}/>
    {item.img&&<button type="button" aria-label={(uiText("查看图表") + " ")+r.title} onClick={()=>d.open(r)}><img src={item.img} alt={r.title}/></button>}
  </div>
}
