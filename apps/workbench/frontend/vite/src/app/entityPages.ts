import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react'

import type {EntityProfile} from './IndustryNavigation'

export type CompanyChoice={entity_id:string;name:string;ticker:string;profile?:EntityProfile}
export async function companyChoices(signal:AbortSignal){
  let offset:number|null=0
  const items:CompanyChoice[]=[]
  while(offset!==null){
    const response=await fetch('/api/v1/data-library/companies?limit=200&offset='+offset+'&view=picker',{signal})
    if(!response.ok)throw Error(uiText("无法读取主体目录（")+response.status+'）')
    const page:{items:CompanyChoice[];next_offset:number|null}=await response.json()
    if(!Array.isArray(page.items)||page.next_offset!==null&&
      (!Number.isSafeInteger(page.next_offset)||page.next_offset<=offset))throw Error(uiText("主体目录分页异常。"))
    items.push(...page.items)
    offset=page.next_offset
  }
  return items
}

type Page={
  parsed?:number;available?:number;skipped?:number;release?:string|null
  items:Record<string,any>[];next_offset:number|null;total:number
}
type Input={
  project:string;channel:string;sheet:string;account?:string;query:string
  ids:string[];revision:number;more:number
}
type Memo={page:Page;when:number}
type Result={key:string;pages:Page[];waiting:boolean;error:string;more:number}

async function read(entity:string,input:Input,signal:AbortSignal,old?:Page):Promise<Page>{
  const offset=old?.next_offset??0
  const base='/api/v1/data-library/companies/'+encodeURIComponent(entity)
  const params=new URLSearchParams({kind:input.channel,limit:'100',offset:String(offset),query:input.query})
  if(input.channel==='financial'){
    params.set('account',input.account!)
    params.set('view','statement')
    params.set('limit','900')
  }
  const original=input.channel==='original'
  const response=await fetch(base+(original?'/cash-flows?offset='+offset:'/data?'+params),{signal})
  if(!response.ok)throw Object.assign(Error((original?uiText("现金流原表"):uiText("数据"))+uiText("读取失败（")+response.status+'）'),{status:response.status})
  const part:Page=await response.json()
  if(!Array.isArray(part.items)||!Number.isSafeInteger(part.total)||
    part.next_offset!==null&&(!Number.isSafeInteger(part.next_offset)||part.next_offset<=offset))
    throw Error(uiText("分页范围异常，请重新读取。"))
  if(old?.release&&old.release!==part.release&&part.items.length)throw Error(uiText("财报版本已更新，请重新读取。"))
  if(!old)return part
  const items=old.items.concat(part.items)
  if(!original)return {...part,items}
  return {...part,items,total:old.total+part.total,parsed:(old.parsed||0)+(part.parsed||0),
    available:(old.available||0)+(part.available||0),skipped:(old.skipped||0)+(part.skipped||0)}
}

// Only share completed public pages within this authenticated, mounted view.
// Adding a peer never downloads existing companies again. Cache keys do not
// include display filters, scale, sort, peer order or chart settings.
export function useEntityPages(input:Input){
  const {project,revision,ids,more}=input
  const [identity,reset]=useState(0)
  const [result,set]=useState<Result>()
  const scope=JSON.stringify([project,revision,identity,input.channel,input.sheet,input.account,input.query])
  const key=JSON.stringify([scope,ids])
  const cache=useRef(new Map<string,Memo>())
  useEffect(()=>{
    function clear(){cache.current.clear();reset(x=>x+1)}
    window.addEventListener('finsight-identity-restored',clear)
    return ()=>window.removeEventListener('finsight-identity-restored',clear)
  },[])
  useEffect(()=>{
    if(!ids.length)return
    const abort=new AbortController()
    const {signal}=abort
    const available=cache.current
    const extending=result?.key===key&&result.more!==more&&more>0
    const keys=ids.map(id=>scope+':'+id)
    const now=Date.now()
    const memo=keys.map(k=>available.get(k))
    const cached=memo.map((m,i)=>extending?result.pages[i]:m&&m.when>now-180000?m.page:undefined)
    const fetchAt=cached.map((item,i)=>!item||!!extending&&item.next_offset!=null)
    const cap=input.channel==='financial'?3:input.channel==='original'?10:1
    const hasAll=cached.every((p):p is Page=>!!p)
    const restore=hasAll?cached:[]
    function store(pages:Page[],waiting:boolean){
      if(signal.aborted)return
      if(new Set(pages.map(page=>page.release).filter(Boolean)).size>1)throw Error(uiText("同业财报版本不同，请重新读取。"))
      set({key,pages,waiting,error:'',more})
    }
    async function load(){
      if(!fetchAt.some(Boolean)){store(restore,false);return}
      store(restore,true)
      let batch:(Page|undefined)[]=cached
      for(let n=0;n<cap;n++){
        const pages=await Promise.all(ids.map((id,i)=>{
          const old=batch[i]
          return old&&(!fetchAt[i]||old.next_offset==null)?old:read(id,input,signal,old)
        }))
        if(signal.aborted)return
        batch=pages
        if(n===cap-1||pages.every((p,i)=>!fetchAt[i]||p.next_offset==null)){
          store(pages,false)
          keys.forEach((k,i)=>{
            available.delete(k)
            if(pages[i].items.length<=4000)available.set(k,{page:pages[i],when:fetchAt[i]?Date.now():memo[i]?.when??now})
          })
          while(available.size>8)available.delete(available.keys().next().value!)
          return
        }
        // Render a fast first screen. Further pages settle together, avoiding
        // repeated layout of thousands of numeric cells during the download.
        if(!n&&!extending)store(pages,true)
      }
    }
    void load().catch(err=>{
      if(signal.aborted)return
      const denied=[401,403,404,409,503].includes(err.status)
      if(denied)available.clear()
      set({key,pages:denied?[]:restore,waiting:false,more,error:err.message||'数据暂时无法核对。'})
    })
    return ()=>abort.abort()
  },[key,more])
  return result?.key===key?result:{key,pages:[],waiting:!!ids.length,error:'',more}
}
