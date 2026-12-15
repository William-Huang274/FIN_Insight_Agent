import { uiText } from '../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react';
import {useSearchParams} from 'react-router';
import {Building2,LockKeyhole,RefreshCw} from 'lucide-react';
import {businessRequest} from '../api/businessResearch';
import type {Sponsorship} from '../api/reportSessions';
import {findGrant} from '../api/modelAccess';
import {money} from '../api/modelDisplay';
import {useModelAccess} from './ModelAccessContext';
import './sponsorship.css';

type Funding=Sponsorship & {
  organization_id:string; status:'available'|'unbound'|'insufficient'|'unavailable'|'busy';
  message:string;currency?:string|null;available_micros?:number|null;reservation_micros?:number|null;model?:string|null;
};
type Project={organization_id:string;organization_name:string;name:string};
const paramsFor=(project:string,execution?:string)=>new URLSearchParams({
  sponsor:project,...(execution?{sourceExecution:execution}:{}),
});
export const privateResearchUrl=(project:string,execution?:string)=>
  '/workspace/session?view=new&'+paramsFor(project,execution);
export const privateChatUrl=(project:string,execution?:string)=>
  '/workspace/assistant?'+paramsFor(project,execution);
const parentUrl=(s:Sponsorship)=>'/workspace/projects?'+new URLSearchParams({
  project:s.project_id,scope:'organization',view:s.preferred_execution_id?'results':'overview',
  ...(s.preferred_execution_id?{execution:s.preferred_execution_id}:{}),
});

export function SponsoredRecord({value,model}:{value:Sponsorship;model:React.ReactNode}){
  return <div className="sp-record"><span className="sp-private"><LockKeyhole size={14} aria-hidden="true"/>{uiText("仅本人可见 · 组织资助")}</span>{model}
    <a href={parentUrl(value)}>{value.preferred_execution_id?uiText("返回原组织对话"):uiText("查看资助项目")}</a>
  </div>;
}

export function PrivateResearchLinks({project,execution}:{project:string;execution?:string}){
  return <section className="sp-entry" aria-label={uiText("使用组织额度")}>
    <div><strong><LockKeyhole size={15} aria-hidden="true"/>{uiText("仅本人可见")}</strong>
      <p>{uiText("助手可查知识库、财务数据库、你的历史研究和本项目授权记录。")}{execution?uiText("会优先查找这次对话。"):''}{uiText("有组织额度时自动共用余额。")}</p>
    </div>
    <div><a className="pw-primary" href={privateResearchUrl(project,execution)}>{execution?uiText("从这次对话新建研究"):uiText("新建个人研究")}</a>
      <a href={privateChatUrl(project,execution)}>{uiText("发起对话")}</a></div>
  </section>;
}

// A project link is explicit. Never fall back to a personal charge if its grant
// disappears, the account changes, or a request to check the balance fails.
export function useSponsorship({enabled,preferOrganization,disabled=false,remembered,excludeHistory=false,fixed}:{
  enabled:boolean;preferOrganization:boolean;disabled?:boolean;remembered?:Sponsorship;fixed?:Sponsorship;excludeHistory?:boolean;
}){
  const {account,invalidate,revision:accessRevision}=useModelAccess();
  const [params,setParams]=useSearchParams();
  const requested=fixed?.project_id||params.get('sponsor')||remembered?.project_id||'';
  const original=fixed?(fixed.preferred_execution_id||''):(params.has('sponsor')?params.get('sourceExecution'):remembered?.preferred_execution_id)||'';
  const [legacyItems,setItems]=useState<Funding[]>([]);
  // personal-funding reports only the original CNY grant. The current
  // catalogue is authoritative for projects and provider-specific balances.
  const items=useMemo<Funding[]>(()=>{
    const rows=new Map(legacyItems.map(item=>[item.project_id,item]));
    for(const g of account.data?.items||[])if(g.accounts&&!rows.has(g.project_id))
      rows.set(g.project_id,{project_id:g.project_id,organization_id:g.organization_id,status:'unavailable',message:''});
    return Array.from(rows.values());
  },[legacyItems,account.data]);
  const [names,setNames]=useState<Record<string,string>>({});
  const [error,setError]=useState('');
  const [revision,reload]=useState(0);
  const [loading,setLoading]=useState(true);
  const [defaultProject,setDefaultProject]=useState('');
  useEffect(()=>{
    if(!enabled)return;
    let live=true;
    setLoading(true);setError('');
    void (async()=>{
      try{
        const response=await fetch('/api/v1/personal-funding',{cache:'no-store'});
        if(response.status===404){if(live)setItems([]);return;}
        if(!response.ok)throw Error();
        const value=await response.json() as {items:Funding[]};
        if(!Array.isArray(value.items))throw Error();
        if(!live)return;
        setItems(value.items);
      }catch{if(live)setError(uiText("暂时无法核对组织额度，请重新读取。"));}
      finally{if(live)setLoading(false);}
    })();
    return ()=>{live=false;};
  },[enabled,revision,accessRevision]);
  useEffect(()=>{
    if(!enabled)return;
    let live=true;
    for(const item of items){
      if(names[item.project_id])continue;
      void businessRequest<Project>('workspaces/projects/'+encodeURIComponent(item.project_id))
        .then(p=>{if(live&&p.organization_id===item.organization_id)setNames(old=>({...old,[item.project_id]:p.organization_name+' / '+p.name}));})
        .catch(()=>{}); // The ID remains visible even if the label cannot be fetched.
    }
    return ()=>{live=false;};
  },[enabled,items]);
  const suggested=preferOrganization?items[0]?.project_id||'':'';
  useEffect(()=>{if(enabled&&suggested&&!requested)setDefaultProject(prev=>prev||suggested);},[enabled,suggested,requested]);
  const choice=requested||defaultProject||suggested||'personal';
  const selected=items.find(item=>item.project_id===choice);
  const grant=findGrant(account.data,choice);
  const previousStatus=useRef(selected?.status);
  useEffect(()=>{
    // The funding response already confirmed settlement. Re-read just the
    // model reservations, without briefly blocking the same funding row again.
    if(previousStatus.current==='busy'&&selected?.status==='available'&&!account.legacy)account.refresh();
    previousStatus.current=selected?.status;
  },[selected?.status,account.legacy,account.refresh]);
  const sponsor:Sponsorship|undefined=enabled&&choice!=='personal'?{
    project_id:choice,...(original&&requested===choice?{preferred_execution_id:original}:{}),
  }:undefined;
  // A running request can temporarily hold the shared balance. Only refresh
  // its status. Submission always requires a separate action by the user.
  useEffect(()=>{
    if(!enabled||disabled||loading||error||selected?.status!=='busy')return;
    const refresh=()=>{if(!document.hidden)reload(n=>n+1);};
    const timer=window.setInterval(refresh,20000);
    document.addEventListener('visibilitychange',refresh);
    return ()=>{window.clearInterval(timer);document.removeEventListener('visibilitychange',refresh);};
  },[enabled,disabled,loading,error,selected?.status]);
  const held=grant?.accounts?.some(a=>!!(a.pending_micros??a.held_micros));
  useEffect(()=>{
    if(!held||disabled||!enabled)return;
    const timer=window.setInterval(()=>{if(!document.hidden)account.refresh();},20000);
    return ()=>window.clearInterval(timer);
  },[held,disabled,enabled,account.refresh]);
  const blocked=!!sponsor&&!grant?.accounts&&(loading||!!error||!selected||(selected.status!=='available'&&!(selected.status==='insufficient'&&account.data)));
  const change=(value:string)=>setParams(old=>{
    const next=new URLSearchParams(old);
    next.set('sponsor',value);
    if(value!==requested)next.delete('sourceExecution');
    return next;
  },{replace:true});
  const panel=enabled&&(items.length>0||sponsor||error)?<section className="sp-panel" aria-label={uiText("本次费用与资料范围")}>
    <div className="sp-line">
      <label><Building2 size={15} aria-hidden="true"/>{uiText("费用")}<select aria-label={uiText("费用来源")} value={choice} disabled={!!fixed||disabled||loading} onChange={e=>change(e.target.value)}>
          <option value="personal">{uiText("个人账户")}</option>
          {sponsor&&!selected&&<option value={choice}>{uiText("原组织项目")}</option>}
          {items.map(item=><option value={item.project_id} key={item.project_id}>{uiText("组织 ·") + " "}{names[item.project_id]||item.project_id}</option>)}
        </select>
      </label>
      {sponsor&&selected&&!grant?.accounts&&<strong>{uiText("可用") + " "}{grant?money(grant.available_micros,grant.currency):account.legacy?money(selected.available_micros,selected.currency):uiText("待核对")}</strong>}
      <button type="button" disabled={disabled||loading} aria-label={uiText("刷新组织额度")} title={uiText("刷新组织额度")} onClick={()=>account.legacy?reload(n=>n+1):invalidate()}><RefreshCw size={14}/></button>
    </div>
    {error&&!grant?.accounts&&<p role="alert">{error}</p>}
    {sponsor&&<>
      <p><LockKeyhole size={13} aria-hidden="true"/>{uiText("仅本人可见 · 新题共用项目额度")}{sponsor.preferred_execution_id&&<>{" " + uiText("· 优先查阅")}<a href={parentUrl(sponsor)}>{uiText("原组织对话")}</a></>}
      </p>
      {!excludeHistory&&<p>{uiText("助手可查个人和本项目的授权旧稿，并用公开原文和财务数据核对。")}</p>}
      {!fixed&&sponsor.preferred_execution_id&&<button type="button" className="sp-unlink" disabled={disabled} onClick={()=>setParams(old=>{
        const next=new URLSearchParams(old);next.set('sponsor',sponsor.project_id);next.delete('sourceExecution');return next;
      },{replace:true})}>{uiText("取消关联原对话，保留项目额度")}</button>}
      {!error&&(!account.data||blocked)&&<p className={blocked?'sp-warning':''} role="status">{loading?uiText("正在核对项目额度…"):selected?.message||uiText("当前账户在这个项目没有可用的组织资助。请核对登录账户和项目。")}
        {selected?.status==='busy'&&!loading&&(" " + uiText("本页会自动更新余额。"))}
        {!account.data&&typeof selected?.reservation_micros==='number'&&<>{" " + uiText("每次模型请求需先预留") + " "}{money(selected.reservation_micros,selected.currency)}{uiText("，结算后释放未使用部分。")}</>}
      </p>}
    </>}
  </section>:null;
  const selection=sponsor||(requested==='personal'?{project_id:'personal'}:undefined);
  return {sponsor,reservation:selected?.reservation_micros,blocked,panel,loading:enabled&&loading,selection,
    query:selection?'&'+paramsFor(selection.project_id,selection.preferred_execution_id):''};
}
