import { uiText } from '../i18n/locale';
import {EffortPicker,levelsFor,staleEffort} from './ReasoningEffort';
import {eligible,reason,type Purpose} from '../api/modelAccess';
import {modelName} from '../api/modelDisplay';
import {AccessLink,RetryAccess,useModelAccess} from './ModelAccessContext';

// These are the personal API's accepted wire values. A provider listing alone
// cannot add a new adapter. The funded flow transmits the exact directory ID.
const wires=['deepseek-v4-flash','deepseek-v4-pro'] as const;
export const legacyPersonalOptions=wires.map(v=><option key={v} value={v}>{modelName(v)}</option>);

export function usePersonalModels(enabled:boolean,purpose:Purpose,selected:string,
  strength?:{value:string;change:(v:string)=>void;disabled?:boolean}){
  const {account}=useModelAccess();
  const provider=enabled?account.data?.personal_providers?.find(p=>p.id==='deepseek'):undefined;
  const effort=strength?.value||'default';
  if(!enabled||account.legacy)return {options:legacyPersonalOptions,blocked:false,notice:null,invalid:false,picker:null,wireEffort:undefined};
  const entries=wires.map(wire=>{
    const actual=provider?.models.find(m=>m.id===wire)||
      (wire==='deepseek-v4-flash'?provider?.models.find(m=>m.id==='deepseek-flash'):undefined);
    const ready=!!(provider&&actual&&eligible(provider,actual,purpose));
    const detail=!provider?uiText("个人目录未核实"):provider.status!=='ok'?(provider.reason||uiText("无法核对个人目录")):
      !actual?uiText("目录未列出"):ready?'':actual.reason||reason(provider,actual,purpose);
    return {wire,actual,ready,detail};
  });
  const current=entries.find(e=>e.wire===selected);
  const invalid=staleEffort(current?.actual,effort);
  const picker=strength?<EffortPicker model={current?.actual} value={effort} onChange={strength.change} disabled={strength.disabled}/>:null;
  const wireEffort=levelsFor(current?.actual).length?effort:undefined;
  const blocked=invalid||!!provider&&(current?!current.ready:!entries.some(e=>e.ready));
  const options=provider?entries.map(e=><option key={e.wire} value={e.wire} disabled={!e.ready}>
    {modelName(e.actual?.id||e.wire)}{e.ready?'':(" " + uiText("· 暂不可用"))}
  </option>):legacyPersonalOptions;
  const message=invalid?uiText("原思维强度已不可选，请在模型设置中重新选择。"):account.busy?uiText("正在核对个人模型…"):!provider?uiText("暂未取得个人目录，以下为工作台原有配置，发送时还需核对。"):
    current?.detail||(!current?uiText("按研究角色配置，实际使用时核对各模型。"):uiText("个人目录已列出当前模型。"));
  return {options,blocked,invalid,picker,wireEffort,notice:<small className="ma-personal-note">{account.error?<RetryAccess resource={account}/>:message} <AccessLink>{uiText("查看个人目录与余额")}</AccessLink></small>};
}
