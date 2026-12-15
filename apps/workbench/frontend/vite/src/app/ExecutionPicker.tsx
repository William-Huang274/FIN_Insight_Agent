import { uiText } from '../i18n/locale';
import {legacyPersonalOptions} from './PersonalModels';
import { useEffect, useState } from "react";
import { sessionsApi, type ExecutionOptions, type ResearchConfiguration } from "../api/reportSessions";

export const executionModeName = { normal: uiText("普通研究"), standard: uiText("深度研究"), auto: uiText("自由调度"), selected: uiText("指定专家"), single: uiText("单 Agent") };
export const executionReady = (v: ExecutionOptions) => v.mode === "single" ? v.branch_ids.length === 1 : v.mode !== "selected" || v.branch_ids.length > 0;
export function ExecutionPicker({ modelOptions=legacyPersonalOptions,value, onChange, disabled, assistantId, legacyOptions = false, action = "research" }: { modelOptions?:React.ReactNode;value: ExecutionOptions; onChange: (v: ExecutionOptions) => void; disabled?: boolean; assistantId?:string; legacyOptions?:boolean; action?: "research" | "ask" | "revise" }) {
  const [directions,setDirections]=useState<Record<string,{name:string;objective:string}>>({});
  useEffect(()=>{let live=true;setDirections({});if(assistantId)fetch(`/api/v1/research-studio/configurations/${assistantId}`).then(async r=>{if(!r.ok)throw Error(uiText("任务研究方向配置读取失败"));return r.json();}).then(v=>live&&setDirections(v.configuration.directions||{})).catch(e=>live&&setError(e.message));return()=>{live=false;};},[assistantId]);
  const [catalog, setCatalog] = useState<ResearchConfiguration | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { let live = true; sessionsApi.config().then(v => live && setCatalog(v)).catch(e => live && setError(e.message)); return () => { live = false; }; }, []);
  return <fieldset className="fs-execution-picker" disabled={disabled}><legend>{uiText("本次运行")}</legend><div>
    <label>{uiText("协作模式")}<select aria-label={uiText("协作模式")} value={value.mode} onChange={e => onChange({ ...value, mode: e.target.value as ExecutionOptions["mode"], require_all_branches: false, branch_ids: e.target.value === "single" ? (value.branch_ids.slice(0, 1).length ? value.branch_ids.slice(0, 1) : (catalog?.branch_topics || []).slice(0, 1).map(b => b.branch_id)) : [] })}>
      {!legacyOptions && <option value="normal">{uiText("普通研究 · 单 Agent + 独立复核")}</option>}
      <option value="standard">{uiText("深度研究 · 按需分工")}</option>
      {(legacyOptions || value.mode === "auto") && <option value="auto">{uiText("自由调度")}</option>}
      {(legacyOptions || value.mode === "selected") && <option value="selected">{uiText("指定专家")}</option>}
      {(legacyOptions || value.mode === "single") && <option value="single">{uiText("单 Agent（无独立复核）")}</option>}</select></label>
    <label>{uiText("研究模型")}<select aria-label={uiText("研究模型")} value={value.model} onChange={e => onChange({ ...value, model: e.target.value as ExecutionOptions["model"] })}><option value="default">{uiText("按角色配置")}</option>{modelOptions}</select></label>
  </div><p>{value.mode === "normal" ? uiText("由一位研究者取证并提交报告，再由独立复核者检查判断和来源。") : value.mode === "single" ? uiText("单一研究者执行，不启动独立审查。结果标记为未经独立复核。") : value.mode === "auto" ? uiText("由负责人按问题选择必要研究方向，动态分派；保留独立复核。") : value.mode === "selected" ? uiText("仅在所选方向内安排专家工作；不能处理的范围需要明确反馈。") : uiText("由负责人围绕问题组织研究与多方审查，可跨方向拆分任务，不要求遍历目录。")}</p>
    {action === "research" && value.mode === "standard" && <label><input type="checkbox" checked={!!value.require_all_branches} onChange={e => onChange({ ...value, require_all_branches: e.target.checked })}/>{uiText("逐项覆盖目录中的全部方向（可能增加研究时间与费用）")}</label>}
    {action !== "research" && <small>{uiText("后续操作复用当前报告和底稿。追问不自动重写报告；修订按实际责任处理。")}</small>}
    {(value.mode === "selected" || value.mode === "single") && <details className="fs-execution-scope" open><summary>{uiText("研究范围 · 已选") + " "}{value.branch_ids.length}{" " + uiText("项")}</summary>{catalog?.branch_topics?.map(b => <label key={b.branch_id}><input type={value.mode === "single" ? "radio" : "checkbox"} name="research-scope" checked={value.branch_ids.includes(b.branch_id)} onChange={e => onChange({ ...value, branch_ids: value.mode === "single" ? [b.branch_id] : e.target.checked ? [...value.branch_ids, b.branch_id] : value.branch_ids.filter(id => id !== b.branch_id) })}/><span>{directions[b.branch_id]?`${directions[b.branch_id].name}：${directions[b.branch_id].objective}`:b.objective}</span></label>)}{!catalog?.branch_topics?.length && <p>{uiText("研究范围尚未载入；暂不能提交此模式。")}</p>}</details>}
    {error && <p role="alert">{uiText("无法载入运行选项：")}{error}</p>}
  </fieldset>;
}
