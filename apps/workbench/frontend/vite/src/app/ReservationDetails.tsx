import { uiText, displayLocale } from '../i18n/locale';
import type {Reservation,UnsettledCall} from '../api/modelAccess';
import {modelName,money} from '../api/modelDisplay';
import './generation.css';

export function Held({row,currency}:{row:Reservation;currency:string}){
  if(row.pending_micros==null||row.unknown_micros==null)return <>{money(row.held_micros,currency)}</>;
  if(!row.unknown_micros)return <>{uiText("在途") + " "}{money(row.pending_micros,currency)}</>;
  if(!row.pending_micros)return <>{uiText("待核账") + " "}{money(row.unknown_micros,currency)}</>;
  return <>{uiText("在途") + " "}{money(row.pending_micros,currency)}{" " + uiText("· 待核账") + " "}{money(row.unknown_micros,currency)}</>;
}
export function Unsettled({calls,currency,ids}:{calls?:UnsettledCall[];currency:string;ids?:Set<string>}){
  const rows=calls?.filter(c=>(!ids||c.status==='unknown')&&c.currency===currency&&['unknown','pending'].includes(c.status)&&(!ids||ids.has(c.call_id)));
  if(!rows?.length)return null;
  return <div className="gen-money">
    <strong>{ids?uiText("本轮费用占用"):uiText("本会话未结请求（最近 50 笔以内）")}</strong>
    <ul>{rows.map(c=><li key={c.call_id}>
      {c.status==='unknown'?uiText("待核账"):uiText("在途")} {money(c.held_micros,c.currency)} · {modelName(c.model)}
      {Number.isFinite(Date.parse(c.created_at))&&' · '+new Date(c.created_at).toLocaleString(displayLocale)}
      <details><summary>{uiText("调用编号")}</summary>{c.call_id}</details>
    </li>)}</ul>{uiText("占用已从可用金额扣除，实际费用待核实。其他请求可按剩余额度和模型权限发起。")}</div>;
}
