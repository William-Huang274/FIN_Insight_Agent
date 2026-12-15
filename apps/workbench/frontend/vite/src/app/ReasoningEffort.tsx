import { uiText } from '../i18n/locale';
import type {Grant,ListedModel} from '../api/modelAccess';
import {effortName} from '../api/modelDisplay';

export function levelsFor(model?:ListedModel){
  return Array.isArray(model?.reasoning_efforts)?[...new Set(model.reasoning_efforts.filter(x=>typeof x==='string'&&x&&x!=='default'))]:[];
}
export function initialEffort(grant:Grant|undefined,id:string){
  return grant?.default_model===id&&grant.default_reasoning_effort||'default';
}
export const staleEffort=(model:ListedModel|undefined,value:string)=>value!=='default'&&!levelsFor(model).includes(value);
export function EffortPicker({model,value,onChange,disabled,project=false}:{
  model?:ListedModel;value:string;onChange:(v:string)=>void;disabled?:boolean;project?:boolean;
}){
  const levels=levelsFor(model),stale=staleEffort(model,value);
  if(!levels.length&&!stale)return null;
  const inherited=model?.default_reasoning_effort;
  const baseline=inherited&&inherited!=='default'?'默认 · '+effortName(inherited):
    model?.id.startsWith('gpt-')?'模型默认':'按角色配置';
  const label=project?uiText("默认思维强度"):uiText("思维强度");
  return <label className="ma-effort">{label}
    <select aria-label={label} value={value} disabled={disabled} aria-invalid={stale} onChange={e=>onChange(e.target.value)}>
      <option value="default">{baseline}</option>
      {stale&&<option value={value} disabled>{effortName(value)}{" " + uiText("· 请重新选择")}</option>}
      {levels.map(v=><option key={v} value={v}>{effortName(v)}{effortName(v)!==v?' · '+v:''}</option>)}
    </select>
  </label>;
}
