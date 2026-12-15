import { uiText } from '../i18n/locale';
import {Held} from './ReservationDetails';
import {useEffect,useRef,useState} from 'react';
import type {Sponsorship} from '../api/reportSessions';
import {EffortPicker,initialEffort,levelsFor,staleEffort} from './ReasoningEffort';
import {accountOf,choices,findGrant,hasFunds,primaryAlias,providerFor,providerName,type Purpose} from '../api/modelAccess';
import {effortName,fixedEffort,modelName,money,parseMicros} from '../api/modelDisplay';
import {AccessLink,RetryAccess,useAccessResource,useModelAccess} from './ModelAccessContext';

type Choice={model:string;effort:string;caps:Record<string,{currency:string;value:string}>};
export type ModelDraft=Map<string,Choice>;
const legacyModel='deepseek-flash';

// Keep a deliberate selection (including a zero limit) through project switches.
// An unavailable choice must never silently fall back to a different paid model.
export function useSponsoredModel(sponsor:Sponsorship|undefined,purpose:Purpose,options:{
  disabled:boolean;editing:boolean;reservation?:number|null;
  memory?:ModelDraft;remember?:(value:ModelDraft)=>void;
}){
  const {account}=useModelAccess();
  const picker=useRef<HTMLSelectElement>(null);
  const [local,setLocal]=useState<ModelDraft>(()=>new Map());
  const memory=options.memory??local,remember=options.remember??setLocal;
  const project=sponsor?.project_id||'',grant=findGrant(account.data,project);
  const list=grant?choices(grant,purpose):[];
  const initial=grant?.default_model||'';
  const chosen=memory.get(project);
  const current=chosen??{model:initial,effort:initialEffort(grant,initial),caps:{}};
  const update=(delta:Partial<Choice>)=>remember(new Map(memory).set(project,{...current,...delta}));
  useEffect(()=>{
    if(project&&grant&&options.editing&&!chosen&&initial)update({});
  },[project,initial,options.editing,chosen,grant?.default_reasoning_effort]);
  const selected=list.find(x=>x.model.id===current.model);
  const provider=grant?providerFor(grant,current.model):'';
  const ledger=grant?accountOf(grant,provider):undefined;
  const funded=selected?selected.funded:hasFunds(ledger);
  const currency=ledger?.currency;
  const saved=current.caps[provider],cap=saved?.value??'';
  const raw=cap.trim(),n=raw?parseMicros(raw):null;
  const legacy=!!account.legacy&&!chosen;
  const label=legacy?modelName(legacyModel):current.model?modelName(current.model):uiText("待选择模型");
  const tooHigh=n!==null&&ledger?.authorized_micros!=null&&n>ledger.authorized_micros;
  const invalid=tooHigh||!!raw&&(n===null||!currency||saved?.currency!==currency||!funded);
  const stale=staleEffort(selected?.model,current.effort);
  // A saved default can outlive a transient failure to load its provider.
  const defaultOnly=!!grant&&!grant.accounts&&!!initial&&current.model===initial&&!selected&&primaryAlias(provider,initial);
  const missing=!!current.model&&!selected?.ok&&!defaultOnly;
  const exhausted=ledger?.available_micros!=null&&ledger.available_micros<=0;
  const reservation=selected?.model.reservation_micros??(grant?.accounts?null:options.reservation);
  const tooSmall=n!==null&&reservation!=null&&n<reservation;
  const example=purpose==='conversation'?selected?.model.conversation_reserve_example_micros:null;
  const short=example!=null&&((n!=null&&n<example)||(ledger?.available_micros!=null&&ledger.available_micros<example));
  const draftBlocked=!!sponsor&&!legacy&&(invalid||stale||!grant||(!defaultOnly&&!selected?.ok));
  const sendBlocked=!!sponsor&&!legacy&&(draftBlocked||!selected?.ready||account.busy||n===0||tooSmall||exhausted);
  const value=sponsor?{...sponsor,...(!legacy&&(selected?.ok||defaultOnly)?{model:current.model}:{}),
    ...(levelsFor(selected?.model).length?{reasoning_effort:current.effort}:{}),...(n===null||!funded?{}:{session_limit_micros:n})}:undefined;
  const disabled=options.disabled||account.busy;
  const note=stale?uiText("原思维强度已不可选，请重新选择。"):raw&&!funded?uiText("该账户暂未获资助，请清除已填上限后存稿。"):
    tooHigh?(uiText("上限不能超过原授权") + " ")+money(ledger?.authorized_micros,currency)+'。':invalid?uiText("请按当前币种重新填写非负金额，最多六位小数。"):
    missing?uiText("先前选择的模型无法确认或已不可用。请核对目录，重新选择。"):
    n===0?uiText("本会话暂停调用模型。可以保存草稿，之后在会话里调整上限。"):
    tooSmall?uiText("上限低于本次请求需要的预留金额。可以先保存草稿。"):
    selected?.ok&&!funded?uiText("这个模型尚无对应的组织额度。可以存稿，开通后再发送。"):
    exhausted?uiText("当前没有可用额度，可以先保存草稿。"):
    defaultOnly?uiText("目录暂未列出当前项目默认模型，只能按此设置存稿。"):
    !selected?.ok?uiText("还没有可用于此任务的已选模型。请核对目录和授权。"):
    !selected.ready?(selected.model.reason||uiText("当前模型暂时无法发送。可以先保存草稿。")):
    ledger?.available_micros==null?uiText("工作台可用额度未知，发送时再次核对。"):'';
  const panel=!sponsor?null:<section className="ma-choice" aria-label={uiText("本次模型与限额")}>
    <div className="ma-controls">
      {legacy?<strong>{uiText("原配置 ·") + " "}{label}</strong>:grant&&<>
        <label>{uiText("本次模型")}<select ref={picker} aria-label={uiText("本次模型")} value={current.model} disabled={disabled} onChange={e=>update({model:e.target.value,effort:initialEffort(grant,e.target.value)})}>
            <option disabled value="">{uiText("选择模型")}</option>
            {!grant.accounts&&primaryAlias(providerFor(grant,initial),initial)&&!list.some(x=>x.model.id===initial)&&<option value={initial}>{modelName(initial)}{" " + uiText("· 默认，仅可存稿")}</option>}
            {current.model&&!selected&&!defaultOnly&&<option disabled value={current.model}>{chosen?label:uiText("默认模型")}{" " + uiText("· 请重新选择")}</option>}
            {list.map(({provider,model,ok,ready,why})=><option key={provider.id+'/'+model.id} disabled={!ok} value={model.id}>
              {modelName(model.id)}{!modelName(model.id).toLowerCase().startsWith(provider.id.toLowerCase())&&' · '+providerName(provider.id)}{model.id===initial?(" " + uiText("· 默认")):''}{!ready&&' · '+why}
            </option>)}
          </select>
        </label>
        <EffortPicker model={selected?.model} value={current.effort} disabled={disabled} onChange={effort=>update({effort})}/>
        {(funded||!!raw)&&<label>{uiText("本会话上限（")}{currency}）
          <input aria-label={uiText("本会话上限")} inputMode="decimal" disabled={disabled} value={cap}
            placeholder={uiText("可选，填 0 暂停")} aria-invalid={invalid} onChange={e=>update({caps:{...current.caps,[provider]:{currency:currency||'',value:e.target.value}}})}/>
        </label>}
      </>}
      <AccessLink target={{project,provider}}>{uiText("全部模型与额度")}</AccessLink>
    </div>
    {account.error?<RetryAccess resource={account}/>:!legacy&&(!grant?<small role="status">{account.busy?uiText("正在核对模型和权限…"):account.error||uiText("暂时无法确认这个项目的模型权限。请同步并重新核对。")}</small>:<>
      <small className="ma-funding-summary" aria-live="polite">{grant.accounts&&ledger&&<strong>{providerName(provider)} · {funded?(uiText("可用") + " ")+money(ledger.available_micros,currency):currency+(" " + uiText("未开通"))}</strong>}
        {reservation!=null&&(selected?.model.reservation_dynamic?<span>{uiText("最低预留") + " "}{money(reservation,currency)}。{example!=null?<span title={provider==='deepseek'?uiText("按取材和成文各 131,072 输入、32,768 输出 token 估计。实际依本次工具和上下文而变。"):uiText("按两次请求、每次 80,000 输入及缓存写入、32,768 输出 token 估计，计入会话角色的预留下限。")}>{uiText("取材和成文两次预留参考") + " "}{money(example,currency)}。</span>:purpose==='conversation'?uiText("取材与成文需分别预留。"):uiText("长输入可能需要更高预留。")}{uiText("达到最低预留仍可能无法启动，发送前会按工具、上下文和成文需求核算，按实际用量结算。")}</span>:<span>{uiText("单次预留") + " "}{money(reservation,currency)}{uiText("，结算后释放余款。")}</span>)}
        <button type="button" className="cn-refresh" disabled={account.busy} onClick={()=>account.refresh()}>{uiText("刷新可用额")}</button>
        <span>{uiText("存稿后固定模型")}{levelsFor(selected?.model).length?uiText("和思维强度"):''}。</span></small>
      {!note&&short&&<small className="ma-warning" role="status">{uiText("当前可用金额低于长对话参考值。工具和历史也占用输入，发送前可能因预留不足停止。")}</small>}
      {note&&<small className="ma-warning" role="status">{note}</small>}
    </>)}
  </section>;
  const shortEffort=current.effort==='default'?(selected?.model.default_reasoning_effort||'default'):current.effort;
  const shortcut=grant?<button type="button" className="ma-shortcut" title={uiText("调整本次模型和思维强度")} disabled={disabled} onClick={()=>{
    picker.current?.closest('.ma-controls')?.scrollIntoView({block:'center'});picker.current?.focus({preventScroll:true});
  }}>{label} · {levelsFor(selected?.model).length?(shortEffort==='default'?uiText("按角色配置"):(uiText("思维强度") + " ")+effortName(shortEffort)):uiText("切换模型")}</button>:<span>{label}</span>;
  return {value,label,panel,shortcut,draftBlocked,sendBlocked,reset:()=>remember(new Map())};
}

export function useThreadModel(thread:string,sponsor:Sponsorship|undefined,active:boolean,purpose:Purpose,activity=""){
  const {account,revision,invalidate}=useModelAccess();
  const project=sponsor?.project_id;
  const enabled=!!project&&!!thread&&!account.legacy;
  const scoped=useAccessResource(thread,enabled,revision);
  // Mounting the account and thread already reads each grant once. Tool loops
  // change many call IDs, but only the running thread needs interim amounts.
  const previous=useRef({thread,project,active,activity,enabled});
  const interim=useRef(0);
  useEffect(()=>{
    const last=previous.current;
    previous.current={thread,project,active,activity,enabled};
    if(!enabled||!last.enabled||thread!==last.thread||project!==last.project){
      interim.current=Date.now();
      return;
    }
    if(last.active===active&&last.activity===activity)return;
    if(!active){
      // Always recheck both balances after settlement, including a run
      // which started and finished during the same poll.
      const timer=window.setTimeout(invalidate,250);
      return ()=>window.clearTimeout(timer);
    }
    const delay=last.active?Math.max(0,interim.current+10000-Date.now()):350;
    const timer=window.setTimeout(()=>{
      interim.current=Date.now();
      scoped.refresh();
    },delay);
    return ()=>window.clearTimeout(timer);
  },[thread,project,active,activity,enabled,invalidate,scoped.refresh]);
  const grant=findGrant(scoped.data,project);
  const fixed=sponsor?.model||grant?.selected_model||legacyModel;
  const provider=grant?providerFor(grant,fixed):'';
  const ledger=grant?accountOf(grant,provider):undefined;
  const pending=!!(ledger?.pending_micros??ledger?.held_micros);
  useEffect(()=>{
    if(!enabled||(!pending&&!active))return;
    const timer=window.setInterval(()=>{if(!document.hidden)invalidate();},20000);
    return ()=>window.clearInterval(timer);
  },[enabled,pending,active,invalidate]);
  const row=ledger?.limits.find(l=>l.scope==='thread'&&l.target_id===thread);
  const strength=sponsor?.reasoning_effort??grant?.selected_reasoning_effort;
  const label=modelName(fixed)+(strength||grant?.accounts?(" " + uiText("· 思维强度") + " ")+fixedEffort(strength,fixed):'');
  const conflict=!!(grant?.selected_model&&sponsor?.model&&grant.selected_model!==sponsor.model);
  const paused=row?.limit_micros===0||row?.available_micros===0||ledger?.available_micros===0;
  const entry=grant?choices(grant,purpose).find(x=>x.model.id===fixed):undefined;
  const unavailable=!!grant&&!entry?.ready;
  const blocked=enabled&&(!grant||paused||conflict||unavailable);
  // A first lookup gates sending, but is not a funding problem. Expanding
  // details over the editor here would also close a manually opened panel
  // when the response arrives.
  const checking=enabled&&scoped.busy&&!scoped.error&&!scoped.data;
  const needsAttention=blocked&&!checking;
  const notice=conflict?uiText("会话模型与授权记录不一致，请先核对。"):ledger&&!hasFunds(ledger)?uiText("该账户尚未开通资助，开通后可继续。"):paused?uiText("额度已用尽、预留中或已暂停。"):
    unavailable?(entry?.model.reason||uiText("本会话的固定模型暂时不可用，请核对目录和授权。")):
    !grant?(scoped.busy?uiText("正在核对本会话额度…"):scoped.error||uiText("当前无法核实本会话的资助。")):'';
  const cost=enabled&&<>
    {row&&<div className="cn-spend"><span className="sp-totals">{uiText("本会话已记账") + " "}{money(row.used_micros,ledger?.currency)}{" " + uiText("· 可用") + " "}{money(ledger?.available_micros,ledger?.currency)}{ledger&&!!row.held_micros&&<> · <Held row={row} currency={ledger.currency}/></>}{active&&(" " + uiText("· 按最近同步"))}</span>
      {row.limit_micros!=null&&<span>{uiText("会话上限") + " "}{money(row.limit_micros,ledger?.currency)}</span>}
      {row.limit_micros!=null&&row.limit_micros>0&&<progress aria-label={uiText("本会话预算使用进度")} max={row.limit_micros} value={(row.used_micros||0)+(row.held_micros||0)}/>}
    </div>}
    {ledger&&!!ledger.unknown_micros&&row?.unknown_micros!==ledger.unknown_micros&&<span className="sp-pending">{uiText("共用待核账") + " "}{money(ledger.unknown_micros,ledger.currency)}{uiText("，已计入占用")}</span>}
    <AccessLink target={{project,provider,thread,tab:'limits'}}>{uiText("本会话限额")}</AccessLink>
    <AccessLink target={{project,provider,thread,tab:'usage'}}>{uiText("查看用量")}</AccessLink>
    {scoped.error?<RetryAccess resource={scoped}/>:notice&&<span className="ma-warning" role="status">{notice}</span>}
  </>;
  const info=!enabled?label:<><strong>{label}</strong>{cost}</>;
  return {unsettled:ledger?.unsettled_calls,label,blocked,checking,needsAttention,info,cost,model:fixed,row,currency:ledger?.currency,provider,strength};
}
