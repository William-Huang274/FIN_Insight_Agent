import { uiText } from '../i18n/locale';
export type Purpose='conversation'|'research';
export type LimitScope='pool'|'member'|'thread';
type Amount=number|null;
export type ListedModel={
  id:string;listed:boolean;enabled:boolean;purposes:Purpose[];reason?:string|null;
  primary?:boolean;provider?:string;currency?:string;funded?:boolean;can_draft?:boolean;
  reasoning_efforts?:string[];default_reasoning_effort?:string|null;
  conversation_reserve_example_micros?:Amount;reservation_dynamic?:boolean;reservation_micros?:Amount;executable?:boolean|null;authorized?:boolean|null;
};
export type Provider={
  id:string;auth:string;status:'ok'|'unavailable'|'denied'|'missing';checked_at?:string|null;reason?:string|null;
  balance_checked_at?:string;balance_status:'ok'|'unsupported'|'unavailable'|'private';
  balances:{currency:string;total:string|null;granted?:string|null;topped_up?:string|null}[];
  windows?:{label:string;remaining_percent:number|null;resets_at?:string|null}[];
  models:ListedModel[];
};
export type Reservation={
  held_micros:Amount;unknown_micros?:Amount;pending_micros?:Amount;
};
export type UnsettledCall={
  call_id:string;created_at:string;model:string;currency:string;held_micros:Amount;status:'unknown'|'pending';
};
export type Limit=Reservation & {
  applies_to_me?:boolean;scope:LimitScope;target_id:string;label:string;limit_micros:Amount;used_micros:Amount;
  available_micros:Amount;revision:number;editable:boolean;
};
type Ledger=Reservation & {
  unsettled_calls?:UnsettledCall[];
  pool_id:string;currency:string;can_manage:boolean;limits:Limit[];
  authorized_micros:Amount;used_micros:Amount;available_micros:Amount;unattributed_micros:Amount;
};
export type Account=Ledger & {provider:string;funded:boolean};
export type Grant=Ledger & {
  organization_id:string;project_id:string;providers:Provider[];accounts?:Account[];
  default_revision?:number;default_model?:string|null;selected_model?:string|null;
  default_reasoning_effort?:string|null;selected_reasoning_effort?:string|null;
};
export type Access={
  partial?:boolean;items:Grant[];personal_providers?:Provider[];usage:(Reservation & {pool_id:string;model:string;calls:number;used_micros:Amount;currency:string})[];
};
export const purposes={conversation:uiText("通用对话"),research:uiText("个人研究")};
export const scopes={pool:uiText("组织共用"),member:uiText("成员"),thread:uiText("会话")};
export const providerName=(id:string)=>id==='openai'?'OpenAI':id==='deepseek'?'DeepSeek':id;
export const providerState=(p:Provider)=>({ok:uiText("目录已同步"),unavailable:uiText("暂时无法同步"),denied:uiText("鉴权未通过"),missing:uiText("未配置")}[p.status]||uiText("状态未知"));
export function amount(value:string|null|undefined,currency:string){
  if(typeof value!=='string'||!/^[-]?\d+(?:\.\d+)?$/.test(value)||!currency)return uiText("未知");
  return currency+' '+value;
}
// Modern catalogues designate the stable primary aliases. Only use the narrow
// legacy allowlist when an older deployment has no primary flag at all.
export function primaryAlias(provider:string,id:string,primary?:boolean){
  if(primary===false)return false;
  if(provider==='deepseek')return /^deepseek-(?:flash|v4-(?:flash|pro))$/.test(id);
  const gpt=/^gpt-(\d+)(?:\.\d+)?(?:-([a-z]+))?$/.exec(id);
  return provider==='openai'&&!!gpt&&Number(gpt[1])>=6&&
    (primary===true||!gpt[2]||['astra','sol','terra','luna'].includes(gpt[2]));
}
function mainProviders(providers:Provider[],requireFlag=false){
  return providers.map(p=>{
    const marked=requireFlag||p.models.some(m=>typeof m.primary==='boolean');
    const models=p.models.filter(m=>(!marked||m.primary===true)&&primaryAlias(p.id,m.id,m.primary));
    return {...p,models:models.filter(m=>m.id!=='deepseek-v4-flash'||!models.some(n=>n.id==='deepseek-flash'))};
  });
}
export const modelsOf=(grant:Grant)=>grant.providers.flatMap(provider=>provider.models.map(model=>({provider,model})));
// Flattened fields can describe a different currency on thread responses.
export function accountsOf(g:Grant):Account[]{
  if(g.accounts)return g.accounts.filter(a=>
    (a.provider==='openai'&&a.currency==='USD'||a.provider==='deepseek'&&a.currency==='CNY')&&
    g.accounts!.filter(other=>other.provider===a.provider).length===1);
  const {pool_id,currency,can_manage,limits,authorized_micros,used_micros,held_micros,available_micros,unattributed_micros}=g;
  return [{provider:'deepseek',funded:true,pool_id,currency,can_manage,limits,authorized_micros,used_micros,held_micros,available_micros,unattributed_micros}];
}
export function accountOf(g:Grant,provider:string){
  return accountsOf(g).find(a=>a.provider===provider);
}
export function providerFor(g:Grant,id:string){
  return modelsOf(g).find(x=>x.model.id===id)?.provider.id||(id.startsWith('gpt-')?'openai':id.startsWith('deepseek-')?'deepseek':'');
}
export const hasFunds=(a?:Account)=>!!(a?.funded&&a.pool_id);
export const supported=(m:ListedModel,purpose?:Purpose)=>purpose?m.purposes.includes(purpose):m.purposes.some(v=>v==='conversation'||v==='research');
export function selectable(m:ListedModel,purpose?:Purpose){
  return m.authorized===true&&m.executable===true&&
    supported(m,purpose);
}
export function eligible(provider:Provider,m:ListedModel,purpose?:Purpose){
  return provider.status==='ok'&&m.listed===true&&m.enabled===true&&selectable(m,purpose);
}
// The wire contract selects by ID only. Ambiguous IDs must never select a provider by order.
export function choices(grant:Grant,purpose?:Purpose){
  const entries=modelsOf(grant);
  const seen=new Set<string>(),duplicates=new Set<string>();
  for(const {model} of entries){if(seen.has(model.id))duplicates.add(model.id);seen.add(model.id);}
  return entries.map(({provider,model})=>{
    const account=accountOf(grant,provider.id),duplicate=duplicates.has(model.id);
    const matches=!!account&&(!model.currency||model.currency===account.currency)&&(!model.provider||model.provider===provider.id);
    const funded=matches&&hasFunds(account)&&model.funded!==false;
    const ok=!duplicate&&matches&&model.executable===true&&supported(model,purpose)&&(model.can_draft??selectable(model,purpose));
    const canDefault=ok&&funded&&selectable(model,purpose);
    const available=account?.available_micros;
    const enough=available==null||available>0&&available>=(model.reservation_micros??0);
    const ready=canDefault&&eligible(provider,model,purpose)&&enough;
    const why=duplicate?uiText("标识重复，无法唯一选择"):!matches?uiText("无法核对对应账户"):
      ok&&!ready?uiText("仅可存稿"):!ok&&eligible(provider,model,purpose)?uiText("暂不可选"):reason(provider,model,purpose);
    return {provider,model,account,funded,ok,canDefault,ready,why};
  });
}
export function reason(provider:Provider,m:ListedModel,purpose?:Purpose){
  if(selectable(m,purpose)&&!eligible(provider,m,purpose))return uiText("仅可存稿");
  if(provider.status!=='ok')return providerState(provider);
  if(!m.listed)return uiText("本次目录未列出");
  if(m.executable===false)return uiText("工作台暂未接入");
  if(m.authorized===false)return uiText("尚未授权");
  if(m.authorized!==true||m.executable!==true)return uiText("权限或接入状态未知");
  if(purpose&&!m.purposes.includes(purpose))return uiText("不支持")+purposes[purpose];
  if(!eligible(provider,m,purpose))return uiText("当前不可选");
  return uiText("可发起");
}
export function findGrant(access:Access|undefined,project?:string){
  const matches=access?.items.filter(g=>g.project_id===project)||[];
  return matches.length===1?matches[0]:undefined;
}
export type AccessState={data?:Access;busy:boolean;error?:string;legacy?:boolean;checked?:number};
const api='/api/v1/model-access';
export class AccessFailure extends Error{
  status:number;
  constructor(status:number,message:string){super(message);this.status=status;}
}
export async function loadAccess(thread?:string,refresh=false,signal?:AbortSignal):Promise<AccessState>{
  const query=thread?'?'+new URLSearchParams({thread_id:thread}):'';
  const response=await fetch(api+(refresh?'/refresh':'')+query,{
    method:refresh?'POST':'GET',cache:'no-store',signal,headers:refresh?{'X-Workbench-Request':'1'}:{},
  });
  if(response.status===404&&!thread&&!refresh)return {busy:false,legacy:true};
  if(!response.ok)throw new AccessFailure(response.status,response.status===401||response.status===403?uiText("当前登录身份无权查看此范围。"):uiText("暂时无法同步模型和额度，请稍后重新核对。"));
  const raw=await response.json();
  const validProviders=(ps:Provider[])=>Array.isArray(ps)&&ps.every(p=>p?.id&&Array.isArray(p.models)&&
    Array.isArray(p.balances)&&(!p.windows||Array.isArray(p.windows))&&p.models.every(m=>m?.id&&Array.isArray(m.purposes)));
  if(!Array.isArray(raw?.items)||raw.items.some((g:Grant)=>!g?.project_id||(!g.pool_id&&!g.accounts)||!Array.isArray(g.limits)||
    (g.accounts!==undefined&&(!Array.isArray(g.accounts)||g.accounts.some(a=>!a?.provider||!a.currency||!Array.isArray(a.limits))))||
    !validProviders(g.providers))||!validProviders(raw.personal_providers??[]))throw Error(uiText("模型目录格式不完整。"));
  return {busy:false,data:{items:raw.items.map((g:Grant)=>({...g,providers:mainProviders(g.providers,!!g.accounts)})),partial:raw.partial===true,personal_providers:mainProviders(raw.personal_providers??[]),usage:Array.isArray(raw.usage)?raw.usage:[]},checked:Date.now()};
}
export async function changeAccess(path:string,body:object){
  const response=await fetch(api+'/'+path,{method:'PUT',cache:'no-store',
    headers:{'Content-Type':'application/json','X-Workbench-Request':'1'},body:JSON.stringify(body)});
  if(!response.ok)throw new AccessFailure(response.status,response.status===409?uiText("设置冲突或超出授权，请核对最新记录。"):
    response.status===403?uiText("当前身份没有修改权限。"):uiText("设置未能确认，请核对目标、金额和权限。"));
  if((await response.json())?.ok!==true)throw Error(uiText("无法核对修改结果。"));
}
