import { uiText, displayLocale } from '../i18n/locale';
import {useEffect,useMemo,useState} from 'react'
import {Link} from 'react-router'
import {assetRequest,type AssetVersion} from '../api/assetWorkspace'
import {workPath,type ProjectWork} from '../api/projectWork'
import {desk,link} from '../api/desk'
import {includes,sourceUrl} from './desk/records'
import {useOptionalDesk} from './desk/workspace'
import {deskEvents,excerptEvents,recentFirst,type EventRow} from './desk/timeline'

const groups=['对象与工作','判断与预测','模型与问题','文件','目标与摘录','取数与复用','归档']
const captions:Record<string,string>={read:uiText("工具读取"),memory:uiText("记忆检索"),selected:uiText("指定材料"),review:uiText("审阅")}
const limit=60
export function ActivityFiles({project}:{project:string}){
 const context=useOptionalDesk()
 const d=context?.p===project?context:null,shared=!!d
 const [filter,pick]=useState(''),[q,type]=useState(''),[top,show]=useState(limit)
 const [rows,set]=useState<EventRow[]>([]),[error,fail]=useState(''),[pending,wait]=useState(true),[tick,reload]=useState(0)
 const mixed=useMemo(()=>[
   ...(d?deskEvents(project,d.index.items,d.materials,d.workEvents||[]):[]),...rows
 ].sort(recentFirst),[rows,project,shared,d?.index,d?.materials,d?.workEvents])
 useEffect(()=>{
  let live=true
  wait(true);fail('');set([])
  const add=(batch:EventRow[])=>{if(live)set(old=>[...old,...batch])}
  const feeds=[
   assetRequest<{items:{key:string;at:string;title:string;purpose:string}[]}>(desk(project)+'/fields/archive-activity')
    .then(r=>add(r.items.map((e,i)=>({...e,key:'archive/'+e.key+i,group:'归档',caption:uiText("归档用途"),detail:e.purpose,url:link(project,'library',{record:e.key})})))),
   assetRequest<{rows:{mode:string;at:string;title:string;url:string}[]}>(desk(project)+'/continuity?view=uses')
    .then(log=>add(log.rows.map((r,i)=>({key:'read/'+i,at:r.at,title:r.title,group:'取数与复用',caption:captions[r.mode]||uiText("使用记录"),url:r.url||link(project,'memory')}))))
  ]
  // Only the stand-alone reader lacks a shared, authorized directory.
  if(!shared)feeds.push(
    assetRequest<{items:{current:AssetVersion}[]}>('asset-workspace/catalog?'+new URLSearchParams({project_id:project,limit:'30',kind:'document'}))
      .then(docs=>add(docs.items.map(({current:v})=>({key:v.ref.version_id,group:'文件',caption:v.sequence>1?uiText("文件修订"):uiText("文件入库"),at:v.created_at,
        title:v.title,url:link(project,'files',{asset:v.ref.version_id})})))),
    assetRequest<ProjectWork>(workPath(project)+'?view=items&limit=100').then(work=>add(excerptEvents(project,work.events))))
  Promise.allSettled(feeds).then(parts=>{
   if(!live)return
   if(parts.some(r=>r.status==='rejected'))fail(uiText("部分来源暂不可用，当前仅显示已核对的动态。"))
   wait(false)
  })
  return ()=>{live=false}
 },[project,tick,shared])
 const found=q.trim()?mixed.filter(r=>includes(q.trim(),r.title,r.detail,r.caption,r.group,uiText(r.group))):mixed
 const batch=filter||q.trim()?[]:found.filter(r=>r.group==='归档'&&r.detail?.startsWith('用途待确认'))
 const visible=filter?found.filter(r=>r.group===filter):batch.length<3?found:found.filter(r=>r===batch[0]||!batch.includes(r))
 const loading=pending||d?.pending
 const choose=(name:string)=>{pick(name);show(limit)}
 const body=(r:EventRow)=>{
   if(r===batch[0]&&batch.length>=3)return <button onClick={()=>choose('归档')}>{uiText("本页") + " "}{batch.length}{" " + uiText("条用途待确认 · 展开核对")}</button>
   const address=r.url||(r.material&&sourceUrl(project,r.material))||''
   const contents=<>{r.title}{r.detail&&<small>{r.detail}</small>}</>
   if(r.material&&d)return <button className="rf-open" onClick={()=>d.source(r.material!)}>{contents}</button>
   return shared&&address.startsWith('/workspace/')?<Link to={address}>{contents}</Link>:<a href={address}>{contents}</a>
 }
 return <section className="paper-library rf rf-activity">
   <header>
     <h2>{uiText("项目动态")}</h2>
     <input type="search" value={q} aria-label={uiText("查找项目动态")} placeholder={uiText("查找工作、判断、来源或版本")} onChange={e=>{type(e.target.value);show(limit)}}/>
     <button disabled={loading} onClick={()=>{d?.refresh(true);reload(tick+1)}}>{uiText("刷新动态")}</button>
   </header>
   <div className="rf-layout">
     <aside>{['',...groups].filter(f=>shared||!f||['文件','目标与摘录','取数与复用','归档'].includes(f)).map(f=><button key={f} aria-pressed={filter===f} onClick={()=>choose(f)}>
       <span>{f?uiText(f):uiText("全部")}</span><small>{found.filter(r=>!f||r.group===f).length}</small></button>)}
       {d?<button className="rf-memory-button" onClick={()=>d.go('memory')}>{uiText("查看记忆与使用记录 →")}</button>:<a href={link(project,'memory')}>{uiText("查看记忆与使用记录 →")}</a>}
     </aside>
     <div>
       <small>{loading?uiText("正在核对各来源…"):shared?uiText("工作台每项显示最近保存的版本。打开记录可查看版本历史。"):uiText("近期记录 · 各来源按时间合并")}</small>
       {error&&<p role="alert">{error}</p>}
       {visible.length?visible.slice(0,top).map(r=><div key={r.key} className="rf-event">
         <time dateTime={r.at}>{new Date(r.at).toLocaleString(displayLocale,{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}</time>
         <small>{r.caption}</small>{body(r)}
       </div>):!loading&&<p>{uiText("暂无相应动态。")}</p>}
       {visible.length>top&&<button onClick={()=>show(top+limit)}>{uiText("继续显示 · 剩余") + " "}{visible.length-top}{" " + uiText("条")}</button>}
     </div>
   </div>
 </section>
}
