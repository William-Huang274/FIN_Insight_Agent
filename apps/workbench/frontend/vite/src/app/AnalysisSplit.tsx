import { uiText } from '../i18n/locale';
import React,{useLayoutEffect,useRef,useState} from 'react'

export function AnalysisSplit({table,charts}:{table:React.ReactNode;charts?:React.ReactNode}){
 const root=useRef<HTMLDivElement>(null)
 const [ratio,setRatio]=useState(()=>Number(localStorage.getItem('fin.preview.split'))||50)
 const [height,setHeight]=useState(450)
 useLayoutEffect(()=>{
   const node=root.current!,page=node.closest('.studio-page') as HTMLElement
   const resize=()=>{if(node.offsetWidth)setHeight(Math.max(315,Math.floor(Math.min(window.innerHeight,page.getBoundingClientRect().bottom)-node.getBoundingClientRect().top-15)))}
   resize()
   const ro=new ResizeObserver(resize)
   ro.observe(page);ro.observe(node.parentElement!)
   for(const sibling of Array.from(node.parentElement!.children)){if(sibling!==node)ro.observe(sibling)}
   window.addEventListener('resize',resize)
   return ()=>{ro.disconnect();window.removeEventListener('resize',resize)}
 },[!!charts])
 function adjust(value:number){const next=Math.max(22,Math.min(78,Math.round(value)));setRatio(next);localStorage.setItem('fin.preview.split',String(next))}
 return <div className={'analysis-split'+(charts?' has-charts':'')} ref={root} style={{height,gridTemplateRows:charts?`minmax(0,${ratio}fr) 14px minmax(0,${100-ratio}fr)`:'minmax(0,1fr)'}}>
 <div className="analysis-upper">{table}</div>
 {charts&&<><div className="analysis-divider" role="separator" aria-label={uiText("调整表格与图表高度")} aria-orientation="horizontal" tabIndex={0} aria-valuenow={ratio} aria-valuemin={22} aria-valuemax={78}
 onDoubleClick={()=>adjust(50)} onKeyDown={e=>{if(['ArrowUp','ArrowDown','Home','End'].includes(e.key)){e.preventDefault();adjust(e.key==='Home'?22:e.key==='End'?78:ratio+(e.key==='ArrowUp'?-3:3))}}}
 onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId)}}
 onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))adjust((e.clientY-root.current!.getBoundingClientRect().top-7)/(height-14)*100)}}
 onPointerUp={e=>e.currentTarget.releasePointerCapture(e.pointerId)}><i/></div><div className="analysis-lower">{charts}</div></>}
 </div>
}

export function PeerPicker({names,primary,chosen,change}:{names:string[];primary:string;chosen:string[];change:(v:string[])=>void}){
 const [draft,setDraft]=useState<string[]>([]),[query,search]=useState('')
 const dialog=useRef<HTMLDialogElement>(null)
 const choices=names.filter(n=>n!==primary&&n.toLowerCase().includes(query.trim().toLowerCase()))
 const remove=(n:string)=>setDraft(draft.filter(v=>v!==n))
 return <div className="peer-picker">
   <button aria-haspopup="dialog" onClick={()=>{setDraft(chosen);search('');dialog.current?.showModal()}}>{uiText("同业对比")}{chosen.length?' · '+chosen.length:' ＋'}
   </button>
   {chosen.map(n=><button className="peer-chip" title={n} aria-label={(uiText("移除") + " ")+n} key={n}
     onClick={()=>change(chosen.filter(v=>v!==n))}>{n} ×</button>)}
   <dialog ref={dialog} className="analysis-dialog peer-dialog" aria-label={uiText("选择对比对象")}
     onClick={e=>{if(e.target===dialog.current)dialog.current.close()}}>
     <section>
       <header><strong>{uiText("同业对比")}</strong><button aria-label={uiText("关闭")} onClick={()=>dialog.current?.close()}>×</button></header>
       <p>{uiText("以") + " "}<b>{primary}</b>{" " + uiText("为基准，可再选两家有这类数据的主体。")}</p>
       <input autoFocus type="search" aria-label={uiText("搜索同业")} placeholder={uiText("搜索名称或代码")} value={query}
         onChange={e=>search(e.target.value)}/>
       <div className="peer-tray">{draft.map(n=><button type="button" key={n} onClick={()=>remove(n)}>{n} ×</button>)}
         {!draft.length&&<span>{uiText("选择后可在这里移除")}</span>}</div>
       <div className="peer-results" key={query}>
        {choices.map(n=><label key={n} data-active={draft.includes(n)}>
          <input type="checkbox" checked={draft.includes(n)} disabled={!draft.includes(n)&&draft.length>=2}
            onChange={e=>e.target.checked?setDraft([...draft,n]):remove(n)}/>{n}
        </label>)}
        {!choices.length&&<p>{uiText("没有匹配的同业，请尝试其他名称或代码。")}</p>}
       </div>
       <footer><button disabled={!draft.length} onClick={()=>setDraft([])}>{uiText("清空")}</button><span/>
         <button onClick={()=>dialog.current?.close()}>{uiText("取消")}</button>
         <button className="primary-action" onClick={()=>{change(draft);dialog.current?.close()}}>
           {draft.length?(uiText("对比") + " ")+(draft.length+1)+(" " + uiText("家")):uiText("仅看基准")}
         </button>
       </footer>
     </section>
   </dialog>
 </div>
}
