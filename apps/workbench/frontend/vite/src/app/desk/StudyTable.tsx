import { uiText } from '../../i18n/locale';
import {memo,useMemo,useState} from 'react'
import {ArrowUpRight,TableProperties} from 'lucide-react'
import type {Entry} from './records'
import type {StudyRange} from './organization'
import type {PublicationSheet} from './sheets/publication'
import {bounds,area,parseRange,rangeName,region} from './sheets/addresses'
import {EntryRow} from './Overview'
import {TableRange} from './TableRange'
import {Modal} from './workspace'
import './publishing.css'

type Change=(next?:StudyRange)=>void
type Options={entry:Entry;sheets:PublicationSheet[];view?:StudyRange;change?:Change}

function RangeDialog({sheets,view,change,close}:{sheets:PublicationSheet[];view?:StudyRange;change:Change;close:()=>void}){
  const [id,pick]=useState(view?.sheetId)
  const sheet=sheets.find(s=>s.id===id)||sheets.find(s=>s.active)||sheets[0]
  const saved=sheet.id===view?.sheetId?view:undefined
  return <Modal title={uiText("选择研究页的表格区域")} onClose={close} wide>
    <div className="fp-editor adk-study-range">
      <div className="fp-range-row">
        <label>{uiText("工作表") + " "}<select value={sheet.id} aria-label={uiText("预览工作表")} onChange={e=>pick(e.target.value)}>
          {sheets.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
        </select></label>
        <span className="fp-help">{uiText("按坐标显示已保存的数据，修改原表结构后请重新核对。")}</span>
        {view&&<button type="button" className="fp-button" onClick={()=>{change();close()}}>{uiText("恢复自动预览")}</button>}
      </div>
      <TableRange key={sheet.key} sheet={sheet} back={close} busy={false}
        study={{...saved,save:(range,raw,title)=>{
          change({sheetId:sheet.id,name:sheet.name,range,title,raw,revision:sheet.revision})
          close()
        }}}/>
    </div>
  </Modal>
}

function selectValues(sheets:PublicationSheet[],view?:StudyRange){
  const sheet=view?sheets.find(s=>s.id===view.sheetId):sheets.find(s=>s.active)||sheets[0]
  if(!sheet)return null
  const selection=view&&parseRange(view.range)
  const {right,bottom}=sheet.extent
  const box=view?selection&&bounds(selection):{top:0,left:0,right:Math.min(11,right),bottom:Math.min(7,bottom)}
  if(!box||area(box)>3000||box.right>right||box.bottom>bottom)return null
  const rows=Array.from({length:box.bottom-box.top+1},(_,i)=>Array.from({length:box.right-box.left+1},
    (_,j)=>sheet.value({r:box.top+i,c:box.left+j},!!view?.raw)))
  return {rows,sheet,location:rangeName(region(box)),more:!view&&(box.right<right||box.bottom<bottom)}
}

const Grid=memo(function Grid({rows,name}:{rows:string[][];name:string}){
  return <div className="adk-minitable" tabIndex={0}><table aria-label={name}><tbody>
    {rows.map((row,i)=>row.some(Boolean)?<tr key={i}>
      {row.map((x,k)=><td key={k} className={!x?'adk-missing':undefined}>{x||'—'}</td>)}
    </tr>:<tr key={i} className="adk-study-space"><td colSpan={row.length}/></tr>)}
  </tbody></table></div>
})

export function StudyTable({entry,sheets,view,change}:Options){
  const [editing,edit]=useState(false)
  const selected=useMemo(()=>selectValues(sheets,view),[sheets,view])
  const name=view?.title||entry.title
  const updated=view&&view.revision!==entry.revision
  return <div className="adk-embed adk-study-grid">
    <div className="adk-study-source">
      <EntryRow e={entry} tail={<ArrowUpRight/>}/>
      {change&&<button type="button" className="adk-btn adk-border" aria-label={(uiText("选择区域") + " ")+entry.title} onClick={()=>edit(true)}>
        <TableProperties/>{view?uiText("调整区域"):uiText("选择区域")}
      </button>}
    </div>
    {selected?<><div className="adk-study-caption">
      {view?.title&&view.title!==selected.sheet.name&&<strong>{view.title}</strong>}
      <small>{uiText("工作表预览 ·") + " "}{selected.sheet.name} · {selected.location} · v{entry.revision}{view?.raw?(" " + uiText("· 原始数值")):''}
        {selected.more?(" " + uiText("· 仅显示左上部分")):''}</small>
      {updated&&<small className="adk-study-changed">{uiText("原表有新版本，选区设于 v")}{view.revision}{uiText("，请核对行列。")}</small>}
    </div><Grid rows={selected.rows} name={name}/></>:<small className="adk-study-changed">{uiText("原工作表或区域") + " "}{view?.name} {view?.range}{" " + uiText("已变化。请打开原表重新选择。")}</small>}
    {editing&&change&&<RangeDialog sheets={sheets} view={view} change={change} close={()=>edit(false)}/>}
  </div>
}
