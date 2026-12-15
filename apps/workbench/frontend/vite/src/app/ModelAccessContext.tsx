import { uiText } from '../i18n/locale';
import {createContext,lazy,Suspense,useCallback,useContext,useEffect,useRef,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {X} from 'lucide-react';
import {AccessFailure,loadAccess,type AccessState} from '../api/modelAccess';
import {modelAccessUrl} from '../api/modelDisplay';
import './model-access.css';
import './connection-center.css';

export const ModelDesk=lazy(()=>import('./ModelDesk'));
export type DeskTarget={project?:string;provider?:string;thread?:string;tab?:'models'|'limits'|'usage'|'connections'};
type Resource=AccessState&{refresh:(force?:boolean,after?:()=>void,silent?:boolean)=>void};
type Store={account:Resource;open:(target?:DeskTarget)=>void;revision:number;invalidate:()=>void};
const Context=createContext<Store|null>(null);
export function useModelAccess(){
  const value=useContext(Context);
  if(!value)throw Error('Missing model access provider');
  return value;
}
const initial:AccessState={busy:true};
export function useAccessResource(thread:string|undefined,enabled:boolean,revision:number):Resource{
  const [state,set]=useState<{thread?:string;result:AccessState}>({thread,result:initial});
  const trigger=useRef<(force?:boolean,after?:()=>void,changed?:boolean,silent?:boolean)=>void>(()=>{});
  const refresh=useCallback((force=false,after?:()=>void,silent=false)=>trigger.current(force,after,false,silent),[]);
  useEffect(()=>{
    if(!enabled)return;
    let closed=false,queued=false,failures=0,next=0,transient=false;
    let timer:number|undefined,deadline:number|undefined,request:AbortController|undefined;
    const schedule=(delay:number)=>{
      window.clearTimeout(timer);
      next=Date.now()+delay;
      if(!document.hidden)timer=window.setTimeout(check,delay);
    };
    const read=(force=false,after?:()=>void,changed=false,silent=false)=>{
      if(closed)return;
      // One in-flight read per scope. A real change during a slow read needs
      // one fresh GET afterwards, never a replay of the original write.
      if(request){queued ||= changed;return;}
      window.clearTimeout(timer);
      const controller=new AbortController();
      request=controller;
      let timedOut=false;
      deadline=window.setTimeout(()=>{timedOut=true;controller.abort();},45000);
      if(!silent)set(old=>({thread,result:{...(old.thread===thread?old.result:initial),busy:true}}));
      void loadAccess(thread,force,controller.signal).then(result=>{
        if(closed||timedOut)return;
        failures=0;transient=false;
        set({thread,result});
        schedule(300000);
        after?.();
      }).catch(e=>{
        if(closed)return;
        const status=e instanceof AccessFailure?e.status:0;
        transient=!status||status===408||status===429||status>=500;
        const delay=transient?Math.min(60000,(status===429?30000:3000)*2**Math.min(failures++,5)):300000;
        const error=transient?(timedOut?uiText("核对模型和额度超时。"):uiText("暂时无法同步模型和额度。"))+uiText("页面可见时会自动重试。"):
          e instanceof AccessFailure?e.message:uiText("无法核对当前权限。");
        // Keep the editor and input mounted during a transient background outage.
        set(old=>silent&&transient&&old.thread===thread&&old.result.data?
          {thread,result:{...old.result,busy:false,error}}:{thread,result:{busy:false,error}});
        schedule(delay);
      }).finally(()=>{
        if(closed)return;
        window.clearTimeout(deadline);request=undefined;
        if(queued){queued=false;schedule(0);}
      });
    };
    function check(){
      if(document.hidden||closed||request)return;
      if(Date.now()>=next)read();
      else schedule(next-Date.now());
    }
    const wake=()=>{if(!document.hidden&&transient&&!request)read();else check();};
    const restored=()=>read(false,undefined,true);
    trigger.current=read;
    schedule(0);
    window.addEventListener('finsight-identity-restored',restored);
    window.addEventListener('online',wake);
    document.addEventListener('visibilitychange',wake);
    window.addEventListener('focus',wake);
    return ()=>{
      closed=true;trigger.current=()=>{};
      window.clearTimeout(timer);window.clearTimeout(deadline);request?.abort();
      window.removeEventListener('finsight-identity-restored',restored);
      window.removeEventListener('online',wake);
      document.removeEventListener('visibilitychange',wake);window.removeEventListener('focus',wake);
    };
  },[thread,enabled]);
  const previousRevision=useRef(revision);
  useEffect(()=>{
    if(previousRevision.current!==revision)trigger.current(false,undefined,true);
    previousRevision.current=revision;
  },[revision]);
  return {...(enabled&&state.thread===thread?state.result:initial),refresh};
}
export function RetryAccess({resource}:{resource:Resource}){
  const {account}=useModelAccess();
  const retry=()=>{
    resource.refresh();
    if(account.refresh!==resource.refresh&&account.error&&!account.busy)account.refresh();
  };
  return resource.error?<span className="ma-retry" role="status">{resource.error}{' '}
    <button type="button" disabled={resource.busy} onClick={retry}>
      {resource.busy?uiText("正在核对…"):uiText("重新核对额度")}
    </button>
  </span>:null;
}
export function ModelAccessProvider({children,offline=false}:{children:ReactNode;offline?:boolean}){
  const [target,show]=useState<DeskTarget>(),[revision,bump]=useState(0);
  const account=useAccessResource(undefined,true,revision);
  const invalidate=useCallback(()=>bump(v=>v+1),[]);
  return <Context.Provider value={{account,open:(t={})=>show(t),revision,invalidate}}>
    {children}
    {target&&!offline&&<DeskDialog target={target} close={()=>show(undefined)}/>}
  </Context.Provider>;
}
function DeskDialog({target,close}:{target:DeskTarget;close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const el=ref.current!,previous=document.activeElement;
    el.showModal();
    return ()=>{el.close();if(previous instanceof HTMLElement&&previous.isConnected)previous.focus({preventScroll:true});};
  },[]);
  return createPortal(<dialog ref={ref} className="ma-dialog" aria-label={uiText("模型与额度")} data-theme={localStorage.getItem('finsight.theme')||'system'}
    onCancel={e=>{e.preventDefault();close();}}>
    <button className="ma-close" type="button" onClick={close} aria-label={uiText("关闭模型与额度")}><X size={19}/></button>
    <Suspense fallback={<p role="status">{uiText("正在打开模型与额度…")}</p>}><ModelDesk target={target} embedded/></Suspense>
  </dialog>,document.body);
}
export function AccessLink({target,children='模型与额度'}:{target?:DeskTarget;children?:ReactNode}){
  const {open}=useModelAccess();
  const url=new URLSearchParams({view:'models',...(target?.project?{project:target.project}:{}),
    ...(target?.provider?{provider:target.provider}:{}),...(target?.thread?{thread_id:target.thread}:{}),...(target?.tab?{tab:target.tab}:{})});
  return <a className="ma-link" href={target?'/workspace/session?'+url:modelAccessUrl} onClick={e=>{
    if(e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    e.preventDefault();open(target);
  }}>{children}</a>;
}
