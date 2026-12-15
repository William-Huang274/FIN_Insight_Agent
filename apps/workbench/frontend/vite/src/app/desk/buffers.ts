import { uiText } from '../../i18n/locale';
import {useSyncExternalStore} from 'react'
import type {Content,Figure} from './EditorBridge'
import type {PublicationSheet} from './sheets/publication'
import {cardOf,readEntry,save,textOf,type Card,type Change,type Entry,type FileData} from './records'

type State={file?:FileData;loading:boolean;dirty:boolean;saving:boolean;error:string;conflict:boolean;appliedAI:boolean;serial:number}
type Options=Pick<Change,'reason'|'action'|'confirm'>
// A queue belongs to a single file, not to the active tab. A response only
// advances its own base version; keystrokes received in flight stay dirty.
export class Buffer {
  constructor(private pool:Buffers,readonly id:string){}
  private listeners=new Set<()=>void>()
  private timer?:number
  private epoch=0
  private pending?:Promise<FileData|undefined>
  private fetching?:Promise<FileData|undefined>
  private state:State={loading:false,dirty:false,saving:false,error:'',conflict:false,appliedAI:false,serial:0}
  get=()=>this.state
  subscribe=(fn:()=>void)=>{this.listeners.add(fn);return ()=>{this.listeners.delete(fn)}}
  private patch(changes:Partial<State>){
    this.state={...this.state,...changes}
    this.listeners.forEach(fn=>fn())
  }
  prime(file:FileData){
    window.clearTimeout(this.timer)
    this.epoch++
    this.patch({file,dirty:false,loading:false,saving:false,error:'',conflict:false,appliedAI:false,serial:this.state.serial+1})
  }
  // A successful metadata-only PUT keeps the same body. Replacing the editor
  // here would discard the current slide, selection and undo history.
  acceptMetadata(row:Entry){
    const {file,dirty,saving,loading,conflict}=this.state
    if(file&&!dirty&&!saving&&!loading&&!conflict&&file.kind===row.kind&&file.revision+1===row.revision){
      this.patch({file:{...row,data:file.data},error:''})
      return
    }
    void this.sync(row)
  }
  async load(reload=false):Promise<FileData|undefined>{
    if(this.pending&&reload)await this.pending
    if(!reload&&this.state.file)return this.state.file
    if(this.fetching&&!reload)return this.fetching
    const epoch=++this.epoch
    window.clearTimeout(this.timer)
    this.patch({loading:true,error:''})
    this.fetching=readEntry(this.pool.project,this.id).then(file=>{
      if(this.epoch!==epoch)return this.state.file
      this.prime(file)
      this.pool.saved(file)
      return file
    }).catch(e=>{
      if(this.epoch===epoch)this.patch({loading:false,error:textOf(e)})
      return undefined
    }).finally(()=>{this.fetching=undefined})
    return this.fetching
  }
  change=(data:Content,meta:Partial<Card>={})=>{
    const {file,loading,conflict}=this.state
    if(!file||loading||this.pool.readOnly||file.archived)return
    const updated={...file,...meta,data}
    this.patch({file:updated,dirty:true})
    if(!conflict&&!this.state.error)this.schedule()
  }
  stagedAI=()=>this.patch({appliedAI:true})
  private schedule(){
    window.clearTimeout(this.timer)
    if(this.state.file?.state==='adopted'||this.state.appliedAI)return
    this.timer=window.setTimeout(()=>{void this.flush().catch(()=>{})},1150)
  }
  async flush(options:Options={}):Promise<FileData|undefined>{
    window.clearTimeout(this.timer)
    while(this.pending)await this.pending
    const {file,dirty,conflict,appliedAI}=this.state
    if(!file||!dirty)return file
    if(conflict)throw Error(uiText("存在版本冲突。请先另存或重新读取。"))
    if(file.state==='adopted'&&!options.confirm)throw Error(uiText("正式模型的修改需明确确认。"))
    if(appliedAI&&!options.confirm)throw Error(uiText("请确认本次 AI 修改。"))
    const body:Change={id:this.id,base:file.revision,card:cardOf(file),data:file.data,action:appliedAI?'assistant':'edit',...options}
    this.patch({saving:true,error:''})
    this.pending=save(this.pool.project,body).then(latest=>{
      const now=this.state.file!
      const updated=now===file?{...latest,data:file.data}:{...now,revision:latest.revision,digest:latest.digest,updated_at:latest.updated_at}
      this.patch({file:updated,dirty:now!==file,saving:false,error:'',appliedAI:this.state.appliedAI&&!appliedAI})
      this.pool.saved(latest)
      if(now!==file)this.schedule()
      return updated
    }).catch(err=>{
      this.patch({saving:false,dirty:true,error:textOf(err),conflict:err?.status===409})
      throw err
    }).finally(()=>{this.pending=undefined})
    return this.pending
  }
  async sync(row:Entry){
    const {file,dirty,saving}=this.state
    if(!file||row.revision<=file.revision)return
    if(dirty||saving){
      this.patch({conflict:true,error:'文件在别处已有新版本，请保留副本后再合并。'})
      return
    }
    await this.load(true)
  }
  dispose(){window.clearTimeout(this.timer);this.epoch++;this.listeners.clear()}
}
export type Preview={img?:string;figure?:Figure;sheets?:PublicationSheet[]}
export class Buffers{
  // Bounded image and cell previews scoped to one workspace and an exact saved version.
  // A close/reopen in the office editor still performs the normal authorized read.
  private previews=new Map<string,Promise<Preview>>()
  clearPreviews(){this.previews.clear()}
  preview(row:Entry,make:(file:FileData)=>Promise<Preview>){
    const key=JSON.stringify([row.id,row.revision,row.digest,row.kind])
    const found=this.previews.get(key)
    if(found){this.previews.delete(key);this.previews.set(key,found);return found}
    const state=this.cached(row.id)
    const exact=(f:FileData)=>f.id===row.id&&f.revision===row.revision&&f.digest===row.digest&&f.kind===row.kind
    const item=state?.file&&!state.dirty&&!state.saving&&exact(state.file)?Promise.resolve(state.file):readEntry(this.project,row.id,row.revision)
    const job=item.then(file=>{
      if(!exact(file))throw Error(uiText("版本已变化，请刷新项目。"))
      return make(file)
    }).catch(e=>{if(this.previews.get(key)===job)this.previews.delete(key);throw e})
    if(this.previews.size>=12)this.previews.delete(this.previews.keys().next().value!)
    this.previews.set(key,job)
    return job
  }
  private buffers=new Map<string,Buffer>()
  constructor(readonly project:string,readonly readOnly:boolean,readonly saved:(entry:Entry)=>void){}
  at(id:string){
    if(!this.buffers.has(id))this.buffers.set(id,new Buffer(this,id))
    return this.buffers.get(id)!
  }
  cached(id:string){return this.buffers.get(id)?.get()}
  pending(){return [...this.buffers.values()].some(b=>b.get().dirty||b.get().saving)}
  async settle(){
    const jobs=[...this.buffers.values()].filter(b=>b.get().dirty||b.get().saving)
    for(const b of jobs){
      if(b.get().error)throw Error(b.get().error)
      await b.flush()
    }
    return !this.pending()
  }
  update(row:Entry,data?:Content){
    if(data!==undefined)this.at(row.id).prime({...row,data})
    else this.buffers.get(row.id)?.acceptMetadata(row)
    this.saved(row)
  }
  close(id:string){
    const buf=this.buffers.get(id)
    if(!buf||buf.get().dirty||buf.get().saving)return
    buf.dispose()
    this.buffers.delete(id)
  }
  dispose(){this.clearPreviews();this.buffers.forEach(b=>b.dispose());this.buffers.clear()}
}
export function useBufferState(buf:Buffer){return useSyncExternalStore(buf.subscribe,buf.get)}
