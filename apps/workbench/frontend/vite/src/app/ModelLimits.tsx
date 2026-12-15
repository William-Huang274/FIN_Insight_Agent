import { uiText } from '../i18n/locale';
import {Held} from './ReservationDetails';
import {useRef,useState} from 'react';
import {Pencil,ShieldCheck} from 'lucide-react';
import {EffortPicker,initialEffort,levelsFor,staleEffort} from './ReasoningEffort';
import {AccessFailure,changeAccess,choices,scopes,type Grant,type Limit} from '../api/modelAccess';
import {inputAmount,modelName,money,parseMicros} from '../api/modelDisplay';

type Change={busy:boolean;message:string;save:(path:string,body:object,done:()=>void)=>Promise<void>};
export function useChanges(reload:()=>void):Change{
  const lock=useRef(false);
  const [busy,setBusy]=useState(false),[message,say]=useState('');
  async function save(path:string,body:object,done:()=>void){
    if(lock.current)return;
    lock.current=true;setBusy(true);say('');
    try{
      await changeAccess(path,body);
      say('已保存。当前数值请以重新读取的记录为准。');done();
    }catch(e){
      done();
      say((e instanceof AccessFailure?e.message:'未能确认保存结果。')+' 已请求最新记录，请核对后再操作。没有自动重试。');
    }finally{lock.current=false;setBusy(false);reload();}
  }
  return {busy,message,save};
}
export function DefaultModel({grant,change,disabled}:{grant:Grant;change:Change;disabled:boolean}){
  const [value,choose]=useState<{model:string;effort:string}>();
  const selected=value?.model??grant.default_model??'';
  const options=choices(grant).filter(x=>x.canDefault);
  const model=options.find(x=>x.model.id===selected)?.model;
  const effort=value?.effort??initialEffort(grant,selected);
  const missing=!!selected&&!model,invalid=!!selected&&staleEffort(model,effort);
  if(!Number.isSafeInteger(grant.default_revision))return <small>{uiText("项目默认模型 ·") + " "}{grant.default_model?modelName(grant.default_model):uiText("未提供")}</small>;
  return <div className="ma-default">
    <label>{uiText("我的默认模型")}<select value={selected} disabled={disabled} onChange={e=>choose({model:e.target.value,effort:initialEffort(grant,e.target.value)})}>
        <option value="">{uiText("恢复工作台默认设置")}</option>
        {missing&&<option disabled value={selected}>{modelName(selected)}{" " + uiText("· 暂不可选")}</option>}
        {options.map(({provider,model:m})=><option key={provider.id+'/'+m.id} value={m.id}>{modelName(m.id)}</option>)}
      </select>
    </label>
    {model&&<EffortPicker project model={model} value={effort} disabled={disabled} onChange={v=>choose({model:selected,effort:v})}/>}
    <button type="button" disabled={disabled||value===undefined||missing||invalid} onClick={()=>void change.save('default',{
      project_id:grant.project_id,model:selected||null,revision:grant.default_revision,
      ...(levelsFor(model).length?{reasoning_effort:effort}:{}),
    },()=>choose(undefined))}>{uiText("保存默认模型")}</button>
    <small>{uiText("默认设置仅用于本项目的新会话，新建时可另选。")}{(grant.accounts?.length??0)>1&&uiText("切换上方额度账户不会修改默认设置。")}</small>
  </div>;
}
const cap=(row:Limit,currency:string)=>row.limit_micros===null?'未另设上限':row.limit_micros===0?'已暂停':money(row.limit_micros,currency);
function EditLimit({row,grant,change,disabled,cancel}:{
  row:Limit;grant:Grant & {provider:string};change:Change;disabled:boolean;cancel:()=>void;
}){
  const [raw,input]=useState(inputAmount(row.limit_micros)),[clear,unset]=useState(false),[confirm,ask]=useState(false);
  const n=clear?null:parseMicros(raw);
  const tooHigh=n!==null&&grant.authorized_micros!=null&&n>grant.authorized_micros;
  const valid=clear||n!==null&&!tooHigh;
  const effect=clear?'移除这一级的额外上限，仍受原授权和其余各级限制':n===0?'暂停这一范围的新模型请求':'将累计上限设为 '+money(n,grant.currency);
  const unchanged=n===row.limit_micros;
  return <div className="ma-editor">
    <strong>{scopes[row.scope]} · {row.label||row.target_id}</strong>
    <small>{uiText("当前为")}{cap(row,grant.currency)}{uiText("。修改累计上限不会清零历史用量，不购买服务商额度，也不会扩大原授权。")}</small>
    {!confirm?<><label>{uiText("累计上限（")}{grant.currency}）
      <input inputMode="decimal" value={raw} disabled={disabled||clear} onChange={e=>input(e.target.value)} placeholder={uiText("输入金额，0 表示暂停")}/>
    </label>
    <label className="ma-check"><input type="checkbox" checked={clear} disabled={disabled} onChange={e=>unset(e.target.checked)}/>{uiText("取消这一层额外上限")}</label>
    {!valid&&<small role="alert">{tooHigh?(uiText("上限不能超过原授权") + " ")+money(grant.authorized_micros,grant.currency)+'。':uiText("请输入非负金额，最多六位小数。")}</small>}
    <div className="ma-actions">
      <button disabled={disabled||!valid||unchanged} onClick={()=>ask(true)}>{uiText("核对修改")}</button>
      <button disabled={disabled} onClick={cancel}>{uiText("取消")}</button>
    </div></>:<>
      <p role="status">{uiText("将对「")}{row.label||row.target_id}{uiText("」执行以下调整。")}{effect}。</p>
      <div className="ma-actions">
        <button className="ma-primary" disabled={disabled||!valid||unchanged} onClick={()=>void change.save('limit',{
          project_id:grant.project_id,...(grant.accounts?{provider:grant.provider}:{}),scope:row.scope,target_id:row.target_id,limit_micros:n,revision:row.revision,
        },cancel)}>{uiText("确认修改限额")}</button>
        <button disabled={disabled} onClick={()=>ask(false)}>{uiText("返回调整")}</button>
      </div>
    </>}
  </div>;
}
export function Limits({grant,thread,change,disabled}:{grant:Grant & {provider:string};thread?:string;change:Change;disabled:boolean}){
  const [editing,edit]=useState(''),[scope,select]=useState(thread?'thread':'all'),[query,search]=useState('');
  const rows=grant.limits.filter(r=>(scope==='all'||scope===r.scope)&&
    [r.label,r.target_id].join(' ').toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
    .sort((a,b)=>Number(b.target_id===thread)-Number(a.target_id===thread));
  return <section className="ma-section">
    <h2><ShieldCheck size={18}/>{uiText("授权与限额")}</h2>
    {!thread&&<p>{uiText("要调整单个会话，请打开该对话或个人研究，点击「本会话限额」。")}</p>}
    <p>{uiText("每次请求同时受原授权、组织共用上限、成员上限和会话上限约束。各层会重复反映同一笔费用，请勿相加。0 表示暂停。")}</p>
    <div className="ma-controls">
      <select aria-label={uiText("筛选限额范围")} value={scope} onChange={e=>select(e.target.value)}>
        <option value="all">{uiText("全部范围")}</option>{Object.entries(scopes).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
      <input type="search" aria-label={uiText("查找成员或会话")} placeholder={uiText("查找名称或编号")} value={query} onChange={e=>search(e.target.value)}/>
    </div>
    {!rows.length&&<p>{uiText("此范围没有可显示的限额记录。")}</p>}
    {rows.map(row=>{
      const key=row.scope+'/'+row.target_id;
      const editable=row.editable&&(row.scope==='thread'||grant.can_manage)&&Number.isSafeInteger(row.revision);
      return <article className="ma-limit" key={key}>
        <div className="ma-line"><div><small>{scopes[row.scope]}{row.scope==='member'&&row.applies_to_me?(" " + uiText("· 本人")):''}{row.target_id===thread?(" " + uiText("· 当前会话")):''}</small>
          <h3>{row.label||row.target_id}</h3>{row.label&&<small className="ma-id">{row.target_id}</small>}</div>
          {editable?<button disabled={disabled} onClick={()=>edit(key)}><Pencil size={14}/>{uiText("调整限额")}</button>:<small>{uiText("只读")}</small>}
        </div>
        <dl className="ma-grid"><div><dt>{uiText("本级累计上限")}</dt><dd>{cap(row,grant.currency)}</dd></div>
          <div><dt>{uiText("已记账")}</dt><dd>{money(row.used_micros,grant.currency)}</dd></div>
          <div><dt>{uiText("占用")}</dt><dd><Held row={row} currency={grant.currency}/></dd></div>
          <div><dt>{uiText("可用")}</dt><dd>{money(row.available_micros,grant.currency)}</dd></div>
        </dl>
        {editable&&editing===key&&<EditLimit key={row.revision} row={row} grant={grant} change={change} disabled={disabled} cancel={()=>edit('')}/>}
      </article>;
    })}
  </section>;
}
