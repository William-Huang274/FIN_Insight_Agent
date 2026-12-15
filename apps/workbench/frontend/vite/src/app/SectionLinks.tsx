import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react'
import {assetRequest} from '../api/assetWorkspace'
import {desk} from '../api/desk'

export function SectionLinks({refs,p,thread,short}:{refs:string[];p?:string;thread:string;short?:boolean}){
 const [hits,setHits]=useState<Record<string,{title:string;url:string}>>({})
 const [failed,fail]=useState(false)
 const [open,expand]=useState(false)
 const ids=refs.filter(x=>/^[A-Z]+::/.test(x)&&x.length<=180).join('|')
 useEffect(()=>{
  setHits({});fail(false)
  if(!open||!p||!ids)return
  let live=true
  const keys=ids.split('|')
  async function load(){
   for(let i=0;i<keys.length&&live;i+=24){
    const qs=new URLSearchParams()
    keys.slice(i,i+24).forEach(k=>qs.append('key',k))
    const rows=await assetRequest<Record<string,{title:string;url:string}>>(desk(p!)+'/citations/'+encodeURIComponent(thread)+'?'+qs)
    if(live)setHits(old=>({...old,...rows}))
   }
  }
  load().catch(()=>{if(live)fail(true)})
  const reset=()=>{if(document.visibilityState==='hidden'){setHits({});expand(false)}}
  document.addEventListener('visibilitychange',reset)
  return ()=>{live=false;document.removeEventListener('visibilitychange',reset)}
 },[open,p,thread,ids])
 return <>{p&&ids&&<details open={open} onToggle={e=>expand(e.currentTarget.open)}><summary>{uiText("核对本段归档与历史计算")}</summary>
 {failed&&<p>{uiText("暂时无法核对，请重新展开。")}</p>}
 {Object.entries(hits).map(([k,h])=><div key={k}><a href={h.url} target="_blank" rel="noopener">{h.title}{short?" · "+k.slice(-5):""} ↗</a></div>)}
 <small>{uiText("按编号核对本次归档和实际查阅的历史原算式。无法唯一定位的请核对原文。")}</small></details>}
 </>
}
