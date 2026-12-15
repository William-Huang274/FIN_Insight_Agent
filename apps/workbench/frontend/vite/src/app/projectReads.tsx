import { uiText } from '../i18n/locale';
import {createContext,useContext,useEffect,useMemo,useRef,useState,useSyncExternalStore,type ReactNode} from 'react';
import {assetRequest} from '../api/assetWorkspace';
import {useLocation} from 'react-router';
import {desk,type Desk} from '../api/desk';
import {failure,workPath,type ProjectWork} from '../api/projectWork';

// Only the mounted, authenticated workspace shares directory reads. Source text,
// version resolution, permissions for actions and writes always use their own requests.
type Snapshot<T>={data?:T;error:string;loading:boolean};
function directory<T>(read:(force:boolean)=>Promise<T>,deny:(error:string)=>void,retain=false){
  let state:Snapshot<T>={loading:true,error:''};
  let generation=0,checked=0;
  const listeners=new Set<()=>void>();
  function publish(next:Snapshot<T>){state=next;listeners.forEach(fn=>fn());}
  function refresh(force=false,clear=false,batch?:()=>Promise<T>){
    if(!force&&state.loading&&generation)return;
    // Navigation and opening a second panel are not directory mutations.
    if(!force&&state.data&&(retain||Date.now()-checked<4000))return;
    const ticket=++generation;
    publish({data:clear?undefined:state.data,loading:true,error:''});
    void (batch?batch():read(force)).then(data=>{
      if(ticket!==generation)return;
      checked=Date.now();
      publish({data,loading:false,error:''});
    },e=>{
      if(ticket!==generation)return;
      if([401,403,404,503].includes(e?.status))deny(failure(e));
      else publish({loading:false,error:failure(e)});
    });
  }
  function clear(error=""){
    ++generation;
    publish({loading:false,error});
  }
  return {snapshot:()=>state,refresh,clear,active:()=>listeners.size>0,
    subscribe:(fn:()=>void)=>{listeners.add(fn);return ()=>{listeners.delete(fn);};}};
}
export type DirectoryPage=ProjectWork & {
  view?:string;snapshot?:string;total?:number;next_offset?:number|null;
  counts?:Record<string,number>;focus?:ProjectWork['items'];
};
export async function readPage(project:string,params:Record<string,string>){
    const value=await assetRequest<DirectoryPage>(workPath(project)+'?'+new URLSearchParams(params));
    return validatePage(project,params,value);
}
function validatePage(project:string,params:Record<string,string>,value:DirectoryPage){
    if(value.project?.id!==project||!Array.isArray(value.records)||!Array.isArray(value.items))
      throw Error(uiText("未能核对本项目的工作清单。"));
    if(value.view&&value.view!==params.view)throw Error(uiText("项目目录类型不一致。"));
    if(value.view&&['records','items'].includes(value.view)&&(!value.snapshot||!Number.isSafeInteger(value.total)||
        (params.snapshot&&params.snapshot!==value.snapshot)))throw Error(uiText("项目目录已更新，请重新读取。"));
    return value;
}
// The authorized session is more recent than the directory snapshot while a
// conversation runs. Update its badge only. A work-page replacement would
// invalidate every open search, excerpt and archive cursor.
function activityStore(){
  let statuses=new Map<string,boolean>();
  const listeners=new Set<()=>void>();
  function publish(next:Map<string,boolean>){
    statuses=next;
    listeners.forEach(fn=>fn());
  }
  return {
    snapshot:()=>statuses,
    subscribe:(fn:()=>void)=>{listeners.add(fn);return ()=>{listeners.delete(fn);};},
    set:(id:string,busy:boolean)=>{
      if(statuses.get(id)===busy)return;
      const next=new Map(statuses);
      if(!next.has(id)&&next.size>=80)next.delete(next.keys().next().value!);
      next.set(id,busy);
      publish(next);
    },
    clear:()=>{if(statuses.size)publish(new Map());},
  };
}
function projectReads(project:string){
  const activity=activityStore();
  function deny(error:string){activity.clear();for(const d of all)d.clear(error);}
  const readNodes=()=>readPage(project,{view:'nodes'});
  const nodes=directory(readNodes,deny);
  const work=directory(async force=>{
    const params={view:'records',offset:'0',limit:'30'};
    const location=new URL(window.location.href);
    // Only the full analyst workspace requests both directories on mount.
    // Scope an opt-in combined read to that one load, never to a later
    // mutation, permission recheck, stand-alone chat, search or pagination.
    if(force||location.pathname!=='/workspace/projects'||
      location.searchParams.get('view')!=='studio'||location.searchParams.get('project')!==project||
      location.searchParams.has('classic')||location.searchParams.has('scope'))
      return readPage(project,params);
    const opening=readPage(project,{...params,include_nodes:'true'}).then(value=>{
      const {nodes:part,...records}=value as DirectoryPage & {nodes?:DirectoryPage};
      if(part&&(part.view!=='nodes'||part.revision!==value.revision))
        throw Error(uiText("会话和摘录版本不一致，请重新读取。"));
      return {records,part:part&&validatePage(project,{view:'nodes'},part)};
    });
    // Each store has its own generation. Saving a new excerpt can supersede
    // the preview while the original conversation page is still in flight.
    nodes.refresh(false,false,async()=>{
      const {records,part}=await opening;
      if(part)return part;
      return records.view?readNodes():records; // older deployments
    });
    return (await opening).records;
  },deny,true);
  const detail=(models:boolean)=>directory(async()=>{
    const value=await assetRequest<Omit<Desk,'work'>&{view?:string}>(desk(project)+(models?'?view=models':''));
    if(!Array.isArray(value.questions)||!Array.isArray(value.models))throw Error(uiText("项目内容暂时无法核对。"));
    return value;
  },deny);
  const details=detail(false),models=detail(true);
  const all=[work,nodes,details,models];
  return {work,nodes,details,models,all,deny,activity};
}
type Registry=Map<string,ReturnType<typeof projectReads>>;
const Context=createContext<Registry|null>(null);
function entryFor(registry:Registry,project:string){
  let pair=registry.get(project);
  if(!pair){pair=projectReads(project);registry.set(project,pair);}
  return pair;
}
function release(registry:Registry,project:string,pair:ReturnType<typeof projectReads>){
  // Navigation can replace a panel and subscribe its successor in the same commit.
  queueMicrotask(()=>{
    if(registry.get(project)!==pair||pair.all.some(d=>d.active()))return;
    registry.delete(project);pair.all.forEach(d=>d.clear());
  });
}
export function ProjectReadsProvider({children}:{children:ReactNode}){
  const [registry]=useState<Registry>(()=>new Map());
  const {pathname,search}=useLocation();
  const params=new URLSearchParams(search);
  const project=pathname==='/workspace/projects'&&!params.has('scope')?params.get('project'):'';
  const needsDesk=!params.has('field')&&!params.has('register')&&!params.has('asset')&&!params.has('task')&&['overview','network','scenarios'].includes(params.get('view')||'overview');
  const models=params.get('view')==='scenarios';
  // After sign-in, start the requested project's authorized reads alongside
  // the project index and page chunk. Never prefetch other projects or sources.
  useEffect(()=>{
    if(!project||!needsDesk||!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(project))return;
    const pair=entryFor(registry,project);
    const retain=pair.work.subscribe(()=>{});
    (models?pair.models:pair.details).refresh();
    pair.work.refresh();
    return ()=>{retain();release(registry,project,pair);};
  },[registry,project,needsDesk,models]);
  useEffect(()=>{
    const check=()=>{
      if(document.hidden)return;
      for(const {all,activity} of registry.values()){
        activity.clear();
        for(const d of all)if(d.active())d.refresh(true,true);
      }
    };

    window.addEventListener('finsight-identity-restored',check);
    return ()=>{window.removeEventListener('finsight-identity-restored',check);};
  },[registry]);
  return <Context.Provider value={registry}>{children}</Context.Provider>;
}
function useDirectory(project:string){
  const registry=useContext(Context);
  if(!registry)throw Error('Missing project provider');
  const pair=useMemo(()=>entryFor(registry,project),[registry,project]);
  useEffect(()=>()=>release(registry,project,pair),[registry,project,pair]);
  return pair;
}
// Saving an excerpt from a chat may happen while the previous records
// page is retained in the rail. Only invalidate the views that include it.
export function useExcerptSaved(){
  const registry=useContext(Context);
  return (project:string,notify=true)=>{
    if(notify)window.dispatchEvent(new CustomEvent('finsight-excerpts-changed',{detail:{project}}));
    const pair=registry?.get(project);
    if(!pair)return;
    const legacy=pair.work.snapshot().data&&!pair.work.snapshot().data?.view;
    for(const view of legacy?[pair.work]:[pair.nodes]){
      if(view.active())view.refresh(true);
      else view.clear();
    }
  };
}
export function useDirectoryDenial(project:string){return useDirectory(project).deny;}
export function useConversationActivity(project:string,id:string,busy:boolean|undefined){
  const registry=useContext(Context);
  useEffect(()=>{
    if(id&&project&&busy!==undefined)registry?.get(project)?.activity.set(id,busy);
  },[registry,project,id,busy]);
}
export function useProjectDirectory(project:string,revision=''){
  const pair=useDirectory(project);
  const activity=useSyncExternalStore(pair.activity.subscribe,pair.activity.snapshot);
  return {...useWork(pair,revision),activity};
}
function useWork(pair:ReturnType<typeof projectReads>,revision=''){
  const work=useSyncExternalStore(pair.work.subscribe,pair.work.snapshot);
  const last=useRef({pair,revision});
  useEffect(()=>{
    const changed=last.current.pair===pair&&last.current.revision!==revision;
    const current=new Set(revision.split(','));
    // New membership is additive. A removal must immediately drop the old
    // authorized listing, even when the new read fails.
    const removed=changed&&last.current.revision.split(',').some(id=>!!id&&!current.has(id));
    if(removed)pair.activity.clear();
    last.current={pair,revision};
    pair.work.refresh(changed,removed);
  },[pair,revision]);
  return {...work,refresh:(clear=false)=>{
    pair.activity.clear();
    for(const d of pair.all)if(d.active())d.refresh(true,clear);else d.clear();
  }};
}
const inactive=()=>()=>{};
export function useDeskDirectory(project:string,modelsOnly:boolean,chooseSources:boolean,enabled=true){
  const pair=useDirectory(project);
  const work=useWork(pair);
  const legacy=!!work.data&&!work.data.view;
  const useFull=modelsOnly&&legacy&&!!(pair.details.snapshot().data||pair.details.snapshot().error);
  const source=modelsOnly&&!useFull?pair.models:pair.details;
  const detail=useSyncExternalStore(enabled?source.subscribe:inactive,source.snapshot);
  const needNodes=enabled&&!legacy&&(!modelsOnly||chooseSources);
  const nodes=useSyncExternalStore(needNodes?pair.nodes.subscribe:inactive,pair.nodes.snapshot);
  useEffect(()=>{if(enabled)source.refresh();},[source,enabled]);
  useEffect(()=>{if(needNodes)pair.nodes.refresh();},[pair,needNodes]);
  const selected=legacy?work.data:needNodes&&work.data?nodes.data:undefined;
  const data=useMemo(()=>selected&&detail.data?{...detail.data,work:selected}:undefined,[selected,detail.data]);
  return {data,summary:work.error?undefined:detail.data,work:selected,indexed:!!work.data?.view,
    error:work.error||(enabled?detail.error:'')||(needNodes?nodes.error:''),refresh:work.refresh};
}
