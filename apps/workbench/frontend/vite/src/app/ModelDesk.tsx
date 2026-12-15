import { uiText } from '../i18n/locale';
import Connections from './Connections';
import {Held,Unsettled} from './ReservationDetails';
import {useEffect,useRef,useState} from 'react';
import {BookOpen,Boxes,RefreshCw,WalletCards} from 'lucide-react';
import {businessRequest} from '../api/businessResearch';
import {levelsFor} from './ReasoningEffort';
import {accountOf,accountsOf,choices,hasFunds,providerFor,amount,eligible,findGrant,providerName,providerState,purposes,reason,type Access,type Grant,type Provider} from '../api/modelAccess';
import {effortName,fixedEffort,localTime,modelName,money} from '../api/modelDisplay';
import {RetryAccess,useAccessResource,useModelAccess,type DeskTarget} from './ModelAccessContext';
import {DefaultModel,Limits,useChanges} from './ModelLimits';

const tabs=[['connections',uiText("API 连接")],['models',uiText("模型目录")],['limits',uiText("额度分配")],['usage',uiText("用量记录")]] as const;
const flag=(v?:boolean|null)=>v===true?'是':v===false?'否':'未知';
const balanceText={ok:uiText("未返回金额"),unsupported:uiText("该通道不提供余额查询"),unavailable:uiText("暂时无法取得余额"),private:uiText("当前身份无权查看余额")};
function BudgetBar({cap,used,held}:{cap:number|null;used:number|null;held:number|null}){
  if(!cap||used==null||held==null)return null;
  const billed=Math.min(100,100*used/cap),reserved=Math.min(100-billed,100*held/cap);
  return <div className="cn-bar" role="meter" aria-label={uiText("预算已记账和占用比例")} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(billed+reserved)}>
    <i style={{width:billed+'%'}}/><i style={{width:reserved+'%'}}/>
  </div>;
}
function Balance({provider:p}:{provider:Provider}){
  return <div className="ma-balance">
    {p.balance_status==='ok'&&p.balance_checked_at&&<small>{uiText("余额更新于") + " "}{localTime(p.balance_checked_at)}</small>}
    {p.balance_status==='ok'&&p.balances.length>0?p.balances.map((b,i)=><div key={i}>
      <strong>{uiText("服务商余额") + " "}{amount(b.total,b.currency)}</strong>
      {(b.granted!=null||b.topped_up!=null)&&<small>{uiText("赠送") + " "}{amount(b.granted,b.currency)}{" " + uiText("· 充值") + " "}{amount(b.topped_up,b.currency)}</small>}
    </div>):<span>{uiText("服务商余额未知 ·") + " "}{balanceText[p.balance_status]||uiText("未提供余额信息")}</span>}
    {p.windows?.map((w,i)=><div key={i}><strong>{w.label} · {typeof w.remaining_percent==='number'?(uiText("剩余") + " ")+w.remaining_percent+'%':uiText("剩余比例未知")}</strong>
      <small>{uiText("重置时间") + " "}{localTime(w.resets_at)}</small></div>)}
  </div>;
}
function Directory({providers,personal=false,grant}:{providers:Provider[];personal?:boolean;grant?:Grant}){
  const [query,search]=useState(''),[filter,choose]=useState('all');
  const entries=grant?choices(grant):[];
  return <section className="ma-section"><h2><Boxes size={18}/>{personal?uiText("本人的服务商目录"):uiText("服务商与模型")}</h2>
    <p>{personal?uiText("这里显示个人密钥的目录、权限和余额。可在新对话或个人研究中选择已接入的模型。"):uiText("只列出 GPT 6 及以上和 DeepSeek 的主模型。服务商余额可能由多人共用，发送时会再核对工作台额度。")}</p>
    <div className="ma-channels" aria-label={uiText("快速查看服务商")}>
      {providers.map((p,i)=><button type="button" key={p.id} onClick={e=>{
        const el=e.currentTarget.closest('section')?.querySelectorAll<HTMLElement>('.ma-provider')[i];
        el?.scrollIntoView({block:'start'});el?.focus({preventScroll:true});
      }}><span className="ma-dot" data-ok={p.status==='ok'}/>{providerName(p.id)} · {p.status==='ok'?p.models.length+(" " + uiText("个模型")):providerState(p)}</button>)}
    </div>
    <div className="ma-controls">
      <input type="search" aria-label={uiText("搜索服务商或模型")} placeholder={uiText("按服务商或模型名称查找")} value={query} onChange={e=>search(e.target.value)}/>
      <select aria-label={uiText("筛选目录")} value={filter} onChange={e=>choose(e.target.value)}>
        <option value="all">{uiText("全部模型")}</option><option value="enabled">{uiText("当前可发起")}</option><option value="conversation">{uiText("可用于对话")}</option>
        <option value="research">{uiText("可用于研究")}</option><option value="other">{uiText("暂不可发起")}</option>
      </select>
    </div>
    {!providers.length&&<p>{uiText("该项目没有可显示的服务商信息。")}</p>}
    {providers.map(p=>{
      const ledger=grant?accountOf(grant,p.id):undefined;
      const currency=ledger?.currency,available=ledger?.available_micros;
      const entry=(id:string)=>entries.find(x=>x.provider.id===p.id&&x.model.id===id);
      const ready=(m:Provider['models'][number])=>grant?!!entry(m.id)?.ready:eligible(p,m);
      const visible=p.models.filter(m=>(p.id+' '+m.id+' '+modelName(m.id)).toLowerCase().includes(query.trim().toLowerCase())&&
        (filter==='all'||(filter==='other'?!ready(m):ready(m)&&(filter==='enabled'||m.purposes.some(v=>v===filter)))));
      return <article tabIndex={-1} className="ma-provider" key={p.id}>
        <div className="ma-line"><div><h3>{providerName(p.id)} <small>{p.auth==='subscription'?uiText("订阅账户"):p.auth==='api_key'?uiText("自建 API"):uiText("接入方式未提供")}</small></h3>
          <small>{uiText("核对时间") + " "}{localTime(p.checked_at)}</small></div><span className="ma-badge" data-ok={p.status==='ok'}>{providerState(p)}</span></div>
        {grant?.accounts&&ledger&&<p>{uiText("工作台 ·") + " "}{hasFunds(ledger)?(uiText("本人可用") + " ")+money(available,currency):currency+(" " + uiText("暂未开通"))}</p>}
        {p.reason&&<p>{p.reason}</p>}<Balance provider={p}/>
        {visible.length?<div className="ma-table-wrap"><table><thead><tr><th>{uiText("模型")}</th><th>{uiText("服务商列出")}</th><th>{uiText("已接入")}</th><th>{uiText("已授权")}</th><th>{uiText("满足最低预留")}</th><th>{uiText("当前状态")}</th></tr></thead>
          <tbody>{visible.map(m=><tr key={m.id}>
            <td><strong>{modelName(m.id)}</strong>{modelName(m.id)!==m.id&&<small>{m.id}</small>}
              <small>{m.purposes.map(k=>purposes[k]).filter(Boolean).join(' · ')}</small>
              {!!levelsFor(m).length&&<small>{uiText("思维强度 ·") + " "}{levelsFor(m).map(effortName).join(' / ')}</small>}</td>
            <td data-label={uiText("服务商列出")}>{flag(m.listed)}</td><td data-label={uiText("已接入")}>{flag(m.executable)}</td><td data-label={uiText("已授权")}>{flag(m.authorized)}</td>
            <td data-label={uiText("满足最低预留")}>{flag(available==null||m.reservation_micros==null?null:available>=m.reservation_micros)}</td>
            <td><span className="ma-badge" data-ok={ready(m)}>{entry(m.id)?.why??reason(p,m)}</span>{m.reservation_micros!=null&&!personal&&<small>{m.reservation_dynamic?uiText("最低预留"):uiText("单次预留")} {money(m.reservation_micros,currency)}</small>}{m.reason&&<small>{m.reason}</small>}</td>
          </tr>)}</tbody></table></div>:<small>{p.models.length?uiText("当前筛选没有匹配模型。"):p.status==='ok'?uiText("本次目录没有返回可列出的模型。"):uiText("未能读取模型目录，请核对该通道的授权状态。")}</small>}
      </article>;
    })}
  </section>;
}
function Usage({grant,data,thread}:{grant:Grant;data:Access;thread?:string}){
  const rows = data.usage.filter(r=>!!grant.pool_id&&r.pool_id===grant.pool_id&&r.currency===grant.currency);
  return <section className="ma-section"><h2><BookOpen size={18}/>{thread?uiText("本会话用量"):uiText("本人已归属用量")}</h2>
    <p>{uiText("下表按当前账本和模型列出工作台的用量核算。服务商最终扣款请以其账单为准。各币种分开显示。")}</p>
    {rows.length?<div className="ma-table-wrap"><table><thead><tr><th>{uiText("模型")}</th><th>{uiText("请求次数")}</th><th>{uiText("已记账")}</th><th>{uiText("占用")}</th></tr></thead>
      <tbody>{rows.map((r,i)=><tr key={i}><td>{modelName(r.model)}<small>{r.currency}</small></td>
        <td data-label={uiText("请求次数")}>{r.calls}</td><td data-label={uiText("已记账")}>{money(r.used_micros,r.currency)}</td>
        <td data-label={uiText("占用")}><Held row={r} currency={r.currency}/></td></tr>)}</tbody></table></div>:<p>{uiText("这个范围还没有可归属的用量记录。")}</p>}
    <small>{uiText("账本中未分摊的历史金额为") + " "}{money(grant.unattributed_micros,grant.currency)}{uiText("，仍计入原账本，不另计到本会话或个人。")}</small>
  </section>;
}
function useNames(items:Grant[]){
  const [names,set]=useState<Record<string,string>>({});
  const key=JSON.stringify(items.map(g=>[g.project_id,g.organization_id]));
  useEffect(()=>{
    let active=true;
    for(const row of items)void businessRequest<{organization_id:string;organization_name:string;name:string}>('workspaces/projects/'+encodeURIComponent(row.project_id))
      .then(p=>{if(active&&p.organization_id===row.organization_id&&p.name)set(old=>({...old,[row.project_id]:[p.organization_name,p.name].filter(Boolean).join(' / ')}));}).catch(()=>{});
    return ()=>{active=false;};
  },[key]);
  return names;
}
export default function ModelDesk({target,embedded=false}:{target?:DeskTarget;embedded?:boolean}){
  const params=new URLSearchParams(location.search);
  const thread=target?target.thread:params.get('thread_id')||undefined;
  const initialTab=target?target.tab:params.get('tab');
  const [tab,select]=useState(initialTab==='connections'||initialTab==='limits'||initialTab==='usage'?initialTab:'models');
  const [project,choose]=useState(target?target.project:params.get('project')||undefined);
  const {account,invalidate,revision}=useModelAccess();
  const scoped=useAccessResource(thread,!!thread,revision);
  const resource=thread?scoped:account;
  const change=useChanges(invalidate);
  const poll=resource.refresh;
  const watch=tab!=='connections'&&!!resource.data;
  useEffect(()=>{
    if(!watch)return;
    let next=(resource.checked||Date.now())+30000;
    const check=()=>{
      if(!document.hidden&&navigator.onLine&&Date.now()>=next){
        next=Date.now()+30000;
        poll(false,undefined,true);
      }
    };
    const timer=window.setInterval(check,5000);
    document.addEventListener('visibilitychange',check);
    window.addEventListener('online',check);
    check();
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',check);window.removeEventListener('online',check)};
  },[watch,poll,resource.checked]);
  const confirmation=useRef<HTMLParagraphElement>(null);
  useEffect(()=>{
    if(change.message&&!change.busy)confirmation.current?.scrollIntoView({block:'nearest'});
  },[change.message,change.busy]);
  const {busy,error,legacy,data,checked}=resource,items=data?.items||[];
  const names=useNames(items),id=project||items[0]?.project_id;
  const grant=findGrant(data,id),disabled=busy||change.busy||!!error;
  const [provider,switchProvider]=useState(target?.provider||params.get('provider')||'');
  const accounts=grant?accountsOf(grant):[];
  const preferred=grant?providerFor(grant,(thread?grant.selected_model:grant.default_model)||''):'';
  const activeId=thread?preferred||provider:provider||preferred;
  const fallback=!activeId||!grant?.accounts?accounts[0]:undefined;
  const ledger=grant?accountOf(grant,activeId)||fallback:undefined;
  const peers=ledger?items.filter(g=>accountsOf(g).some(a=>a.provider===ledger.provider&&a.pool_id===ledger.pool_id&&a.currency===ledger.currency)):[];
  const active=grant&&ledger?{...grant,...ledger}:undefined;
  const own=thread?active?.limits.find(l=>l.scope==='thread'&&l.target_id===thread):undefined;
  const providerData=grant?.providers.find(p=>p.id===active?.provider);
  const body=<div className="ma-body">
    <header className="ma-heading">
      <div><h1>{uiText("模型与额度")}</h1></div>
      {tab!=='connections'&&      <button type="button" disabled={disabled} onClick={()=>resource.refresh(true,invalidate)}><RefreshCw size={15}/>{busy?uiText("正在同步…"):uiText("同步模型与额度")}</button>}
    </header>
      <div className="ma-tabs" role="group" aria-label={uiText("模型和费用详情")}>{tabs.map(([k,name])=>
        <button key={k} type="button" aria-pressed={tab===k} onClick={()=>select(k)}>{name}</button>)}</div>
    {tab==='connections'?<Connections project={grant?.project_id}/>:<>
    {change.message&&<p ref={confirmation} className="ma-notice" role="status">{change.message}</p>}
    {data?.partial&&<p role="alert">{uiText("部分项目或个人通道未能核对。请稍后重新同步，当前只显示已取得的信息。")}</p>}
    {error&&<p><RetryAccess resource={resource}/></p>}
    {legacy&&<p>{uiText("当前部署没有统一目录，请在通用对话或个人研究中查看原有模型配置。")}</p>}
    {busy&&!data&&<p role="status">{uiText("正在向工作台核对授权。可以关闭此页继续编辑。")}</p>}
    {data&&!items.length&&<p>{uiText("当前范围没有可核实的组织资助。个人通道仍可在对话和个人研究中查看。没有返回的余额为未知。")}</p>}
    {!thread&&!!data?.personal_providers?.length&&<details className="ma-personal" open={!items.length||undefined}>
      <summary>{uiText("个人密钥 · 查看本人目录与余额")}</summary>
      <Directory providers={data.personal_providers} personal/>
    </details>}
    {!!items.length&&<div className="ma-line">
      <label>{uiText("资助项目") + " "}<select aria-label={uiText("查看资助项目")} value={id} disabled={disabled||!!thread} onChange={e=>{choose(e.target.value);switchProvider('');}}>
        {!grant&&<option disabled value={id}>{uiText("原项目暂不可查")}</option>}
        {items.map(g=><option key={g.project_id} value={g.project_id}>{names[g.project_id]||g.project_id}</option>)}
      </select></label>
      {checked&&<small>{uiText("页面可见时约每 30 秒同步 · 工作台更新于") + " "}{localTime(new Date(checked).toISOString())}</small>}
    </div>}
    {data&&grant&&<div className="ma-content" key={grant.project_id}>
      <section className="ma-overview">
        <div className="ma-line"><h2><WalletCards size={18}/>{own?uiText("本会话预算"):uiText("组织共用额度")}{active&&(thread||accounts.length===1)?' · '+active.currency:''}</h2>
          {!thread&&<small>{uiText("本项目共") + " "}{choices(grant).filter(x=>x.ready).length}{" " + uiText("个模型可发起")}</small>}</div>
        {!thread&&accounts.length>1&&<div className="ma-accounts" role="group" aria-label={uiText("选择额度账户")}>
          {accounts.map(a=><button key={a.provider} type="button" disabled={disabled} aria-pressed={active?.provider===a.provider}
            onClick={()=>switchProvider(a.provider)}>{providerName(a.provider)} · {a.currency}
            <strong>{hasFunds(a)?money(a.available_micros,a.currency):uiText("未开通")}</strong></button>)}
        </div>}
        {active&&hasFunds(active)?<>
          <dl className="ma-grid"><div><dt>{thread?uiText("本会话可用"):uiText("本人可用")}</dt><dd>{money(active.available_micros,active.currency)}</dd></div>
            <div><dt>{own?uiText("会话上限"):uiText("原授权上限")}</dt><dd>{own&&own.limit_micros==null?uiText("随项目"):money(own?own.limit_micros:active.authorized_micros,active.currency)}</dd></div>
            <div><dt>{own?uiText("已记账"):uiText("共用已记账")}</dt><dd>{money((own||active).used_micros,active.currency)}</dd></div>
            <div><dt>{own?uiText("占用"):uiText("共用占用")}</dt><dd><Held row={own||active} currency={active.currency}/></dd></div>
          </dl>
          <BudgetBar cap={own?own.limit_micros:active.authorized_micros} used={(own||active).used_micros} held={(own||active).held_micros}/>
          {own&&<small>{uiText("组织共用额度 · 授权") + " "}{money(active.authorized_micros,active.currency)}{" " + uiText("· 已记账") + " "}{money(active.used_micros,active.currency)}{" " + uiText("· 占用") + " "}{money(active.held_micros,active.currency)}</small>}
          {tab!=='models'&&providerData&&<Balance provider={providerData}/>}
          <small>{peers.length>1?(uiText("所列") + " ")+peers.length+(" " + uiText("个项目共用这一份余额，不重复计算。")):uiText("同一账本下的项目共用额度。")}{uiText("可用金额已扣除占用，受各级上限约束。")}</small>
          {thread&&<Unsettled calls={active.unsettled_calls} currency={active.currency}/>}
        </>:<p>{active?uiText("该账户尚未开通。可存稿的模型会在新建时标明，开通后再设置限额或默认模型。"):uiText("暂时无法核对这个账户。")}</p>}
        {thread?<p>{uiText("本会话固定模型 ·") + " "}{modelName(grant.selected_model)}{" " + uiText("· 思维强度") + " "}{fixedEffort(grant.selected_reasoning_effort,grant.selected_model)}</p>:
          <DefaultModel grant={grant} change={change} disabled={disabled} key={grant.default_revision}/>}
      </section>
      {tab==='models'?<Directory providers={grant.providers} grant={grant}/>:!active||!hasFunds(active)?
        <p>{uiText("当前账户没有可核实的额度或用量。")}</p>:tab==='limits'?
        <Limits key={active.provider+'/'+active.pool_id} grant={active} thread={thread} change={change} disabled={disabled}/>:<Usage grant={active} data={data} thread={thread}/>}
    </div>}
    </>}
  </div>;
  return embedded?body:<main className="ma-page" data-theme={localStorage.getItem('finsight.theme')||'system'}>{body}</main>;
}
