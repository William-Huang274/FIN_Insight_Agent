import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';

export type Scope={
  kind:'conversations'|'research-sessions';thread:string;run?:string;checkpoint?:string;
  version?:number;live?:boolean;revision?:string;enabled?:boolean;
};
export type TraceAction={
  parameters?:Record<string,string>;result_fields?:Record<string,string>;
  project_capture?:{added?:number;duplicate?:number;review?:number;blocked?:number;files?:number;failed?:number};
  project_reads?:{project:string;kind:string;title:string;revision:number;url:string}[];
  sent_passages?:number;
  reconciliation?:'matched'|'mismatch'|'incomplete'|'not_checked'|null;
  warnings?:string[];
  signals?:{label:string;signal:string;period:string;rows:string[]}[];
  request_message_id?:string|null;
  id:string;run_id:string|null;call_id?:string|null;tool:string;operation:string;status:string;
  recorded_at?:string|null;task_id?:string|null;message_id?:string|null;
};
export type EvidenceItem={
  sent_passage?:boolean;
  id:string;action_id?:string|null;kind:string;stage:string;title:string;version?:string|null;
  source_id?:string|null;document_id?:string|null;period_start?:string|null;period_end?:string|null;
  unit?:string|null;value?:string|number|null;publication_date?:string|null;page?:string|number|null;
  sha256?:string|null;source_offset?:number|null;read_url?:string|null;quotes?:string[];
  public_url?:string|null;record_id?:string|null;
  characters?:number;node_id?:string|null;partial?:boolean|null;history_kind?:string|null;
  original?:{document_id:string;title?:string;entity_id?:string|null;node_id?:string|null;passage_id?:string|null;
    passage_offset?:number|null;release_sha256?:string;document_sha256?:string;publication_date?:string;accession?:string;source_url?:string}|null;
};
export type Binding={
  citation_id:string;field:string;message_id?:string|null;start:number;end:number;marker:string;
  claim:string;sources:EvidenceItem[];
};
export type EvidencePage={
  checkpoint_id:string|null;report_version?:number|null;actions:TraceAction[];items:EvidenceItem[];
  citations:Binding[];next_offset:number|null;warnings:string[];
};
export type Selection={item:EvidenceItem;binding?:Binding};
export type EvidenceText={item:EvidenceItem;text:string;offset:number;next_offset:number|null};
const root=(s:Scope)=>'/api/v1/'+s.kind+'/'+encodeURIComponent(s.thread)+'/evidence';
const uuid=/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

// Only follow same-thread, server-issued readbacks. Never infer a path from a title or a model link.
export function readPath(scope:Scope,item:EvidenceItem){
  const value=item.read_url;
  if(!value||!value.startsWith(root(scope)+'/'))return;
  let u:URL;
  try{u=new URL(value,location.origin);}catch{return;}
  if(u.origin!==location.origin||u.hash||!u.pathname.startsWith(root(scope)+'/')||
    !/^[a-f0-9]{64}$/.test(u.pathname.slice(root(scope).length+1)))return;
  const params=[...u.searchParams];
  if(params.length!==1)return;
  const [k,v]=params[0];
  if(!uuid.test(v))return;
  if(k==='checkpoint_id'&&(!scope.checkpoint||v===scope.checkpoint))return value;
  if(k==='run_id'&&!scope.checkpoint&&(!scope.run||scope.run===v))return value;
}

class RequestError extends Error{constructor(public status:number,message:string){super(message);}}
async function get<T>(url:string,signal:AbortSignal):Promise<T>{
  const response=await fetch(url,{cache:'no-store',signal,redirect:'error',headers:{Accept:'application/json'}});
  if(!response.ok)throw new RequestError(response.status,({
    401:'本次读取未通过身份核对。请确认账户后重新读取。',403:'当前账号已无权查看这份资料。',
    404:'未找到这份记录，旧任务可能没有保存可回读的内容。',
    409:'资料或任务版本已变化，请刷新后重新选择。',410:'这份资料已不可用。'
  } as Record<number,string>)[response.status]||'读取暂时失败，请稍后重试。');
  if(!response.headers.get('content-type')?.includes('json'))throw Error(uiText("没有收到有效的资料记录。"));
  return response.json();
}
export async function readEvidence(s:Scope,item:EvidenceItem,offset:number,signal:AbortSignal){
  const path=readPath(s,item);
  if(!path)throw Error(uiText("这条记录没有可验证的原文入口。"));
  const page=await get<EvidenceText>(path+(offset?'&offset='+offset:''),signal);
  if(!page.item||page.item.id!==item.id||page.offset!==offset||typeof page.text!=='string'||
    (item.sha256&&item.sha256!==page.item.sha256)||(item.version&&item.version!==page.item.version)||
    (item.record_id&&item.record_id!==page.item.record_id)||(item.source_id&&item.source_id!==page.item.source_id)||
    (item.document_id&&item.document_id!==page.item.document_id)||
    (page.next_offset!=null&&(!Number.isSafeInteger(page.next_offset)||page.next_offset<=offset)))
    throw Error(uiText("返回的记录、版本或原文位置不一致，已停止显示。"));
  return page;
}
async function getPage(s:Scope,signal:AbortSignal,prev?:EvidencePage){
  const q=new URLSearchParams({limit:'50',offset:String(prev?.next_offset??0)});
  const checkpoint=s.checkpoint||prev?.checkpoint_id;
  if(checkpoint)q.set('checkpoint_id',checkpoint);
  if(s.checkpoint)q.set('include_live','false');
  else if(s.live)q.set('include_live','true');
  if(s.run)q.set('run_id',s.run);
  const page=await get<EvidencePage>(root(s)+'?'+q,signal);
  if(!Array.isArray(page.actions)||!Array.isArray(page.items)||!Array.isArray(page.citations))throw Error(uiText("此服务未提供可用的查阅明细。"));
  if((checkpoint&&page.checkpoint_id!==checkpoint)||(s.version!=null&&page.report_version!==s.version)||
    (prev&&page.checkpoint_id!==prev.checkpoint_id)||(page.next_offset!=null&&(!Number.isSafeInteger(page.next_offset)||page.next_offset<=(prev?.next_offset??0))))
    throw Error(uiText("记录版本或页码变化，请重新读取。"));
  if(!prev)return {...page,warnings:page.warnings||[]};
  const merge=<T extends {id:string}>(a:T[],b:T[])=>Array.from(new Map([...a,...b].map(t=>[t.id,t])).values());
  return {...page,actions:merge(prev.actions,page.actions),items:merge(prev.items,page.items),
    warnings:Array.from(new Set([...prev.warnings,...(page.warnings||[])]))};
}

type State={key:string;data?:EvidencePage;loading?:boolean;error?:string};
export function useEvidence(scope:Scope){
  const {kind,thread,run,checkpoint,version,live,enabled=true,revision}=scope;
  const key=JSON.stringify([kind,thread,run,checkpoint,version,enabled]);
  const [stored,set]=useState<State>({key});
  const state=stored.key===key?stored:{key};
  const current=useRef<AbortController|null>(null);
  const queued=useRef(false);
  const lastRead=useRef({key:'',live:undefined as boolean|undefined,at:0});
  const latest=useRef(scope);latest.current=scope;
  const depth=useRef({key,pages:1});
  if(depth.current.key!==key)depth.current={key,pages:1};
  async function load(prev?:EvidencePage){
    if(!enabled||!thread)return;
    if(current.current){queued.current=true;return;}
    const controller=new AbortController();current.current=controller;
    lastRead.current={key,live:latest.current.live,at:Date.now()};
    set(old=>({key,data:old.key===key?old.data:undefined,loading:true}));
    try{
      let data=await getPage(latest.current,controller.signal,prev);
      // Reauthorize every visible page on refresh. Publish the new snapshot together
      // so returning from another window never silently collapses older evidence.
      let pages=prev?depth.current.pages+1:1;
      while(!controller.signal.aborted&&!prev&&pages<depth.current.pages&&data.next_offset!=null){
        data=await getPage(latest.current,controller.signal,data);
        pages++;
      }
      if(!controller.signal.aborted){depth.current={key,pages};set({key,data});}
    }catch(e){
      if(controller.signal.aborted)return;
      if(prev&&e instanceof RequestError&&e.status===409)queued.current=true;
      set({key,error:(e as Error).message});
    }finally{
      if(current.current===controller){
        current.current=null;
        if(queued.current){queued.current=false;void load();}
      }
    }
  }
  useEffect(()=>()=>{current.current?.abort();current.current=null;queued.current=false;},[key]);
  useEffect(()=>{
    if(!enabled||!thread)return;
    // Burst completions still stream to the activity log immediately. Combine
    // their source-page reads, without postponing the first or settled snapshot.
    const last=lastRead.current;
    const delay=live&&last.live&&last.key===key?last.at+4000-Date.now():0;
    if(delay<=0){void load();return;}
    const timer=window.setTimeout(()=>void load(),delay);
    return ()=>window.clearTimeout(timer);
  },[key,live,revision]);
  useEffect(()=>{
    if(!state.error)return;
    const reconnect=()=>{void load();};
    window.addEventListener('finsight-identity-restored',reconnect);
    return ()=>window.removeEventListener('finsight-identity-restored',reconnect);
  },[key,live,revision,state.error]);
  return {...state,scope,refresh:()=>void load(),more:state.data?.next_offset!=null?()=>void load(state.data):undefined};
}
export type Trail=ReturnType<typeof useEvidence>;
export const operationName:Record<string,string>={
  outline:uiText("查看文档目录"),search:uiText("检索资料"),discover:uiText("查找相关研究"),read:uiText("读取原文"),catalog:uiText("查询目录"),data:uiText("提取数据"),
  calculate:uiText("计算"),metrics:uiText("核对指标"),browse_context:uiText("查阅上下文"),list:uiText("查看目录")
};
export const stageName:Record<string,string>={
  candidate:uiText("搜索候选"),read:uiText("已读原文"),data:uiText("取得数据"),calculated:uiText("计算结果"),cited:uiText("明确引用")
};
export const kindName:Record<string,string>={document:uiText("文献"),history:uiText("历史研究"),financial:uiText("财务数据"),calculation:uiText("计算"),other:uiText("资料")};
export function itemLabel(item:EvidenceItem){
  const name=item.kind==='financial'?item.title:item.original?.title||item.title;
  if(name&&!/^(?:DOC|SRC|CALC|PASSAGE|CHUNK|NUMFACT|WEB)::|^P\d+:S\d+$/i.test(name))return name;
  if(item.kind==='calculation')return uiText("指标计算")+(item.unit?' · '+item.unit:'');
  return ({document:uiText("披露原文"),history:uiText("历史研究"),financial:uiText("财务记录")}[item.kind]||uiText("资料记录"))+
    (item.publication_date?' · '+item.publication_date:'');
}
function shortNumber(value:string|number){
  const raw=String(value);
  if(!/^-?\d+(\.\d+)?$/.test(raw))return raw;
  const [whole,decimal]=raw.split('.');
  const grouped=whole.replace(/\B(?=(\d{3})+(?!\d))/g,',');
  return decimal?.length>6?grouped+'.'+decimal.slice(0,6)+'…':grouped+(decimal?'.'+decimal:'');
}
export function metadata(i:EvidenceItem){
  return [i.period_start&&i.period_end?i.period_start+' 至 '+i.period_end:i.period_end||i.period_start,
    i.value!=null?shortNumber(i.value)+(i.unit?' '+i.unit:''):i.unit,i.publication_date&&'披露 '+i.publication_date,
    i.page!=null?'第 '+i.page+' 页':''].filter(Boolean).join(' · ');
}
