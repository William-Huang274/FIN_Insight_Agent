import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react'
import {assetRequest} from '../../api/assetWorkspace'
import {useDeskDirectory,useProjectDirectory} from '../projectReads'
import {Buffers} from './buffers'
import {asSource,cardOf,defaults,inProject,prefsOf,readEntry,root,save,sourceList,textOf,type Change,type Entry,type Index,type Library,type Option,type Start} from './records'
import type {Figure} from './EditorBridge'
import {figureCaption} from './PublishingContent'

const empty:Index={items:[],shared:{},bytes:0,capacity:0}
const denied=(e:unknown)=>[401,403,404].includes((e as {status?:number})?.status||0)

export function useLibrary(p:string,ro:boolean,notify:(s:string)=>void,open:(entry:Entry)=>void,enabled:boolean){
  const [index,set]=useState<Index>(empty)
  // Opening a deep link loads the record and directory in parallel. A record arriving
  // first (or a local write) does not tell us which *other* items can be linked.
  const [indexed,markIndexed]=useState(false)
  const [lib,catalog]=useState<Library>()
  const [prefs,configureLocal]=useState<Option>(defaults)
  const [problem,fail]=useState(''),[pending,wait]=useState(enabled),[locked,deny]=useState(false)
  const [catalogError,noCatalog]=useState('')
  const generation=useRef(0),updates=useRef(0),running=useRef(false)
  const desk=useDeskDirectory(p,false,true,enabled),work=useProjectDirectory(p)
  const pool=useMemo(()=>new Buffers(p,ro,entry=>{
    updates.current++
    const {data:_content,...meta}=entry as Entry&{data?:unknown}
    set(old=>{
      const last=old.items.find(row=>row.id===entry.id)
      if(last&&last.revision>=entry.revision)return old
      return {...old,items:[meta,...old.items.filter(row=>row.id!==entry.id)]}
    })
  }),[p,ro])

  const refresh=(full=false)=>{
    if(running.current)return
    pool.clearPreviews()
    running.current=true
    const ticket=++generation.current,prior=updates.current
    if(full)desk.refresh()
    wait(true)
    const unavailable=(e:unknown)=>{
      if(ticket!==generation.current)return
      if(denied(e)){
        deny(true);markIndexed(false);catalog(undefined);set(empty);pool.dispose()
      }
      fail(textOf(e))
    }
    void assetRequest<Index>(root(p)).then(async idx=>{
      if(ticket!==generation.current)return
      if(!Array.isArray(idx?.items))throw Error(uiText("未取得项目目录。"))
      set(old=>{
        if(prior===updates.current)return idx
        const latest=old.items.filter(row=>!idx.items.some(r=>r.id===row.id&&r.revision>=row.revision))
        return {...idx,shared:{...idx.shared,...old.shared},items:[...latest,...idx.items.filter(row=>!latest.some(r=>r.id===row.id))]}
      })
      markIndexed(true)
      for(const row of idx.items)if(pool.cached(row.id))void pool.at(row.id).sync(row)
      const pref=idx.items.find(r=>r.kind==='settings')
      if(pref){
        const file=await readEntry(p,pref.id)
        if(ticket===generation.current&&prior===updates.current)configureLocal(prefsOf(file))
      }
      if(ticket===generation.current){fail('');deny(false)}
    }).catch(unavailable).finally(()=>{
      if(ticket===generation.current){wait(false);running.current=false}
    })
    void assetRequest<Library>(root(p)+'/materials').then(v=>{
      if(ticket===generation.current){catalog(v);noCatalog('')}
    }).catch(e=>{if(denied(e))unavailable(e);else if(ticket===generation.current)noCatalog(textOf(e))})
  }
  useEffect(()=>{
    if(!enabled)return
    let live=true
    queueMicrotask(()=>{if(live)refresh()})
    const restore=()=>refresh()
    const before=(e:BeforeUnloadEvent)=>{if(pool.pending()){e.preventDefault();e.returnValue=true}}
    const leave=(e:CustomEvent<{url:URL;go:()=>void}>)=>{
      const {url,go}=e.detail
      if(!pool.pending()||url.pathname==='/workspace/projects'&&url.searchParams.get('project')===p
        &&!url.searchParams.has('scope')&&!url.searchParams.has('classic')&&url.searchParams.get('view')!=='highlights')return
      e.preventDefault()
      void pool.settle().then(ok=>{if(ok)go();else notify(uiText("还有改动未保存，请先完成保存。"))}).catch(e=>notify(textOf(e)))
    }
    window.addEventListener('beforeunload',before)
    window.addEventListener('finsight-identity-restored',restore)
    window.addEventListener('finsight-away',leave as EventListener)
    return ()=>{
      live=false;running.current=false;generation.current++
      window.removeEventListener('finsight-identity-restored',restore)
      window.removeEventListener('beforeunload',before)
      window.removeEventListener('finsight-away',leave as EventListener)
      if(pool.pending())void pool.settle().catch(()=>{})
      else pool.dispose()
    }
  },[pool,enabled])
  const entries=useMemo(()=>index.items.filter(inProject),[index.items])
  const materials=useMemo(()=>locked?[]:sourceList(lib,desk.summary,desk.work,work.data),[lib,desk.summary,desk.work,work.data,locked])
  async function write(body:Change){
    if(ro||locked)throw Error(uiText("当前项目不可编辑。"))
    const state=pool.cached(body.id)
    if(state?.dirty||state?.saving)throw Error(uiText("请先保存当前修改。"))
    const row=await save(p,body)
    // Do not replace an edit made during the round trip.
    const after=pool.cached(body.id)
    if(after?.dirty||after?.saving){void pool.at(row.id).sync(row);pool.saved(row)}
    else pool.update(row,body.data)
    return row
  }
  async function create(start:Start,activate=true){
    const {kind,values={},data={},id=crypto.randomUUID(),confirm,reason}=start
    const card=cardOf({...values,kind})
    const entry=await write({id,card,data,base:0,confirm,reason,action:card.origin==='assistant'&&card.state!=='adopted'?'assistant':'save'})
    if(activate)open(entry)
    return entry
  }
  async function configure(v:Partial<Option>){
    const row=index.items.find(r=>r.kind==='settings')
    const next={...prefs,...v}
    try{
      await write({id:row?.id||'00000000-0000-4000-8000-000000000001',base:row?.revision||0,action:'organize',
        card:cardOf({kind:'settings',title:'自动整理偏好'}),data:next})
      configureLocal(next)
      notify(uiText("整理偏好已保存"))
    }catch(e){notify(textOf(e));refresh()}
  }
  async function organize(e:Entry,update:Partial<Entry>,reason:string){
    try{
      if(e.state==='adopted'&&!window.confirm(reason+uiText("不会更改已采用的数值或判断。确认操作？")))return
      if(update.archived&&index.shared[e.id]?.active)throw Error(uiText("请先在「AI 复用」中停止复用，再归档。"))
      await write({id:e.id,base:e.revision,card:cardOf({...e,...update}),action:'organize',reason,confirm:true})
      notify(reason)
    }catch(e){notify(textOf(e))}
  }
  const pin=(e:Entry)=>organize(e,{starred:!e.starred},e.starred?'已取消置顶':'已置顶')
  const archive=(e:Entry,flag:boolean)=>organize(e,{archived:flag},flag?'移入归档，历史版本仍保留':'已恢复到工作区')
  const published=(id:string,s:Index['shared'][string])=>{
    updates.current++
    set(old=>({...old,shared:{...old.shared,[id]:s}}))
    desk.refresh()
  }
  async function figure(f:Figure,id:string){
    try{
      const row=await pool.at(id).flush()
      if(!row||pool.cached(id)?.dirty)throw Error(uiText("请保存工作簿后再存图。"))
      const data={figure:{...f,originId:id,originRevision:row.revision}}
      await create({kind:'figure',data,values:{title:f.title.slice(0,180)||'图表',links:[id,...row.links],
        sources:[asSource(row)],brief:figureCaption(data.figure),origin:row.origin==='replay'?'replay':'manual'}},false)
      notify(uiText("图表已保存到「文件与成果」，可以插入文稿或汇报。"))
    }catch(e){notify(textOf(e))}
  }
  // The catalog, settings and conversation indexes can finish independently.
  // Keep fixed citations usable while directory matches are still arriving.
  const sourcesReady=!!lib&&!!desk.data&&!!work.data&&!pending&&!locked
  return {p,ro,index,indexed,entries,materials,sourcesReady,workEvents:locked?undefined:desk.work?.events,prefs,pool,locked,problem:problem||catalogError||desk.error,pending,refresh,
    write,create,configure,pin,archive,published,figure}
}
