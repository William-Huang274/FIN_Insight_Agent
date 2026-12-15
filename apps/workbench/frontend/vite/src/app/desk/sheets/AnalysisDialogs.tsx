import { uiText } from '../../../i18n/locale';
import React, { useId, useMemo, useRef, useState } from "react";
import Decimal from "decimal.js";
import { Plus, Trash2, X } from "lucide-react";
import { address, parseAddress } from "./addresses";
import {
  applyScenario, defaultStep, describeCell, driverNames, makeBudget, numericDriver, previewScenario, scenarioDraft, scenarioName, scenarioValues,
  sweepScenario, type BudgetDraft,
} from "./budget";
import { calculate, display, isFormula, plain, type Calculation, type Value } from "./calculation";
import { Dialog, errorText } from "./Dialog";
import { uid } from "./workbook";
import type { Scenario, Workbook, Worksheet } from "./types";

type Base = { sheet: Worksheet; book: Workbook; calc: Calculation; current: string; close: () => void };

export function BudgetDialog({ sheet, current, calc, book, create, close }: Base & { create: (sheet: Worksheet) => void }) {
  const candidates = useMemo(() => Object.keys(sheet.cells).filter(key => Decimal.isDecimal(calc.get(sheet, key))), [sheet, calc]);
  const currentIsNumber = candidates.includes(current);
  const [draft, set] = useState<BudgetDraft>({ period: "", unit: "", drivers: ["", "", ""] });
  const [error, setError] = useState("");
  const linked = draft.drivers.map(raw => sheet.cells[raw.trim().toUpperCase()]?.source);
  const periods = new Set(linked.map(s => s?.period).filter(Boolean)), units = new Set(linked.map(s => s?.unit).filter(Boolean));
  const patch = (change: Partial<BudgetDraft>) => { setError(""); set({ ...draft, ...change }); };
  const driver = (i: number, value: string) => patch({ drivers: draft.drivers.map((v, j) => j === i ? value : v) });
  return <Dialog title={uiText("新建经营预算")} close={close} className="fsx-budget">
    <div className="fsx-body">
      <p>{uiText("在新工作表中按收入增速、毛利率和期间费用率推算三期经营利润。原表会保留。")}</p>
      <div className="fsx-line">
        <label>{uiText("基期")}<input maxLength={48} placeholder={uiText("填写财年或报告期间")} value={draft.period} onChange={e => patch({ period: e.target.value })} /></label>
        <label>{uiText("金额单位")}<input maxLength={48} placeholder={uiText("填写币种和数量级")} value={draft.unit} onChange={e => patch({ unit: e.target.value })} /></label>
      </div>
      <h4>{uiText("基期金额")}</h4>
      <p>{uiText("可以留空、填写金额，或输入「")}{sheet.name}{uiText("」中的地址建立动态引用。成本与费用按正数填写。")}</p>
      <datalist id="fsx-budget-numbers">
        {candidates.slice(0, 300).map(key => <option key={key} value={key}>{describeCell(sheet, key, calc)} · {plain(calc.get(sheet, key))}</option>)}
      </datalist>
      {driverNames.map((label, i) => {
        const key = draft.drivers[i].trim().toUpperCase(), source = linked[i];
        return <div className="fsx-driver" key={label}>
          <label htmlFor={"fsx-driver" + i}>{label}</label>
          <input list="fsx-budget-numbers" value={draft.drivers[i]} placeholder={uiText("数值或地址")} id={"fsx-driver" + i} onChange={e => driver(i, e.target.value)} />
          {currentIsNumber && <button type="button" onClick={() => driver(i, current)}>{uiText("引用") + " "}{current}</button>}
          {parseAddress(key) && <small>{describeCell(sheet, key, calc)} · {plain(calc.get(sheet, key)) || uiText("无数值")} {source?.period} {source?.unit}</small>}
        </div>;
      })}
      {(periods.size > 0 || units.size > 0) && <div className="fsx-line">
        <small>{uiText("来源口径") + " "}{[...periods, ...units].join(" · ")}</small>
        {periods.size <= 1 && units.size <= 1 && <button type="button" onClick={() => patch({
          period: [...periods][0] || draft.period, unit: [...units][0] || draft.unit,
        })}>{uiText("填入期间和单位")}</button>}
      </div>}
      {(periods.size > 1 || units.size > 1) && <p className="fsx-caution">{uiText("所选来源的期间或单位不同，请先核对并在原表换算后引用。")}</p>}
      {error && <p role="alert" className="fsx-error">{error}</p>}
    </div>
    <div className="fsx-actions">
      <button type="button" onClick={close}>{uiText("取消")}</button>
      <button type="button" className="fsx-primary" onClick={() => {
        try { create(makeBudget(book, sheet, draft)); } catch (e) { setError(errorText(e)); }
      }}>{draft.drivers.some(Boolean) ? uiText("建立预算表") : uiText("创建空白预算表")}</button>
    </div>
  </Dialog>;
}

function asAddress(raw: string) { return raw.trim().toUpperCase().replaceAll("$", ""); }
function show(value: Value, sheet: Worksheet, key: string) {
  return display(value, sheet.cells[key]?.format) || "—";
}
function difference(value: Value, base: Value, sheet: Worksheet, key: string) {
  if (!Decimal.isDecimal(value) || !Decimal.isDecimal(base)) return "—";
  const result = value.minus(base);
  if (sheet.cells[key]?.format?.number === "percent") return result.times(100).toFixed(2) + " 个百分点";
  return (result.gt(0) ? "+" : "") + show(result, sheet, key);
}

export function ScenarioDialog({ sheet, current, book, calc, close, readOnly, update }: Base & {
  readOnly: boolean; update: (next: Worksheet) => boolean;
}) {
  const newScenario = () => scenarioDraft(sheet, current, calc, uiText("方案"));
  const [trial, set] = useState(newScenario);
  const [step, setStep] = useState(() => defaultStep(sheet, trial.inputs[0].cell, trial.inputs[0].value));
  const [notice, setNotice] = useState("");
  const comparison = useRef<HTMLDivElement>(null);
  const [confirm, ask] = useState<"apply" | "delete" | undefined>();
  const saved = sheet.scenarios.find(s => s.id === trial.id);
  const listId = useId();
  const choices = useMemo(() => {
    const inputs: string[] = [], outputs: string[] = [];
    for (const key of Object.keys(sheet.cells)) {
      if (inputs.length < 200 && numericDriver(sheet, key, calc)) inputs.push(key);
      if (outputs.length < 200 && isFormula(sheet.cells[key])) outputs.push(key);
      if (inputs.length === 200 && outputs.length === 200) break;
    }
    return { inputs, outputs };
  }, [sheet, calc]);
  const values = useMemo(() => {
    try {
      const base = trial.outputs.map(k => calc.get(sheet, k));
      const results = previewScenario(book, sheet, trial);
      const comparisons = sheet.scenarios.filter(s => s.id !== trial.id).map(s => {
        try {
          const c = calculate(book, scenarioValues(book, sheet, s));
          return { scenario: s, values: trial.outputs.map(k => c.get(sheet, k)) };
        } catch { return { scenario: s, values: trial.outputs.map(() => "需修订") }; }
      });
      return { base, results, comparisons };
    } catch (error) { return { error: errorText(error) }; }
  }, [book, sheet, trial, calc]);
  const sweep = useMemo(() => {
    try { return { results: sweepScenario(book, sheet, trial, step) }; }
    catch (error) { return { error: errorText(error) }; }
  }, [book, sheet, trial, step]);
  function patch(changes: Partial<Scenario>) {
    set({ ...trial, ...changes }); setNotice(""); ask(undefined);
  }
  function choose(next: Scenario) {
    patch(next); setStep(next.step ?? defaultStep(sheet, next.inputs[0].cell, next.inputs[0].value));
  }
  function save(copy = false) {
    let name: string;
    try { name = scenarioName(sheet, trial, copy); }
    catch (e) { setNotice(errorText(e)); return; }
    const next = { ...trial, step, id: copy ? uid() : trial.id, name, savedAt: new Date().toISOString() };
    const scenarios = saved && !copy ? sheet.scenarios.map(s => s.id === next.id ? next : s) : [...sheet.scenarios, next];
    if (scenarios.length > 12) { setNotice(uiText("每张表最多保存 12 个对照方案")); return; }
    if (!update({ ...sheet, scenarios })) return;
    patch(next); setNotice(uiText("已保存「") + name + uiText("」。可在「Excel」中导出方案对照。"));
  }
  function write() {
    if (update(applyScenario(book, sheet, trial))) close();
  }
  return <Dialog title={uiText("假设与敏感性分析")} close={close} className="fsx-scenario">
    <div className="fsx-analysis">
      <section className="fsx-config">
        <div className="fsx-line">
          <label>{uiText("方案")}<select value={saved?.id ?? ""} aria-label={uiText("切换方案")} onChange={e => choose(sheet.scenarios.find(s => s.id === e.target.value) ?? newScenario())}>
            <option value="">{uiText("新方案")}</option>
            {sheet.scenarios.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select></label>
          {saved && !readOnly && <button type="button" aria-label={uiText("删除方案")} title={uiText("删除方案")} onClick={() => ask("delete")}><Trash2 size={15} /></button>}
        </div>
        <label>{uiText("方案名称")}<input maxLength={60} value={trial.name} onChange={e => patch({ name: e.target.value })} /></label>
        <h4>{uiText("替换的假设")}</h4>
        <p>{uiText("左侧填可调整的数值地址，右侧填试算值。百分比请带 %。")}</p>
        <datalist id={listId + "-inputs"}>{choices.inputs.map(k => <option key={k} value={k}>{describeCell(sheet, k, calc)}</option>)}</datalist>
        <datalist id={listId + "-outputs"}>{choices.outputs.map(k => <option key={k} value={k}>{describeCell(sheet, k, calc)}</option>)}</datalist>
        {trial.inputs.map(({ cell, value }, i) => <div className="fsx-assumption" key={i}>
          <div className="fsx-line">
            <input value={cell} maxLength={8} list={listId + "-inputs"} placeholder={uiText("如 C4")} aria-label={(uiText("假设地址") + " ") + (i + 1)}
              onChange={e => {
                const next = asAddress(e.target.value), raw = sheet.cells[next]?.raw ?? "";
                const amount = isFormula(sheet.cells[next]) ? "" : raw;
                patch({ inputs: trial.inputs.map((a, j) => i === j ? { cell: next, value: amount } : a) });
                if (!i) setStep(defaultStep(sheet, next, amount));
              }} />
            <input value={value} maxLength={80} placeholder={uiText("替换值")} aria-label={(uiText("试算值") + " ") + (i + 1)}
              onChange={e => patch({ inputs: trial.inputs.map((a, j) => i === j ? { cell, value: e.target.value } : a) })} />
            <button type="button" disabled={trial.inputs.length === 1} aria-label={(uiText("移除假设") + " ") + (i + 1)}
              onClick={() => choose({ ...trial, inputs: trial.inputs.filter((_, j) => i !== j) })}><X size={14} /></button>
          </div>
          {parseAddress(cell) && <small>{describeCell(sheet, cell, calc)}{" " + uiText("当前") + " "}{show(calc.get(sheet, cell), sheet, cell)}</small>}
        </div>)}
        <button type="button" disabled={trial.inputs.length >= 8} onClick={() => patch({ inputs: [...trial.inputs, { cell: "", value: "" }] })}><Plus size={14} />{uiText("添加假设")}</button>
        <h4>{uiText("观察指标")}</h4>
        <p>{choices.outputs.length ? uiText("选择使用上述假设的公式地址，可直接修改推荐值。") : uiText("当前表没有公式。先回表输入公式，或填入要对照的数值地址。")}</p>
        {trial.outputs.map((key, i) => <div key={i} className="fsx-line fsx-output">
          <input value={key} maxLength={8} placeholder={uiText("如 C10")} list={listId + "-outputs"} aria-label={(uiText("观察地址") + " ") + (i + 1)}
            onChange={e => patch({ outputs: trial.outputs.map((item, j) => i === j ? asAddress(e.target.value) : item) })} />
          <small>{describeCell(sheet, key, calc)}</small>
          <button type="button" disabled={trial.outputs.length === 1} aria-label={(uiText("移除指标") + " ") + (i + 1)}
            onClick={() => patch({ outputs: trial.outputs.filter((_, j) => i !== j) })}><X size={14} /></button>
        </div>)}
        <button type="button" disabled={trial.outputs.length >= 8} onClick={() => patch({ outputs: [...trial.outputs, ""] })}><Plus size={14} />{uiText("添加指标")}</button>
      </section>
      <section className="fsx-comparison">
        <div className="fsx-line fsx-compare-top"><h4>{uiText("与当前表对照")}</h4>
          {!!values.comparisons?.length && <button type="button" onClick={() => comparison.current?.scrollIntoView({ block: "nearest" })}>{uiText("查看其他方案 ·") + " "}{values.comparisons.length}
          </button>}
        </div>
        <p>{uiText("在工作簿副本中实时重算。保存方案后可随时切换，基准始终使用当前表。")}</p>
        {values.error && <div role="status" className="fsx-caution">{values.error}</div>}
        {values.results && <div className="fsx-scroll">
          <table aria-label={uiText("试算结果")}><thead><tr><th>{uiText("指标")}</th><th>{uiText("当前表")}</th><th>{uiText("试算")}</th><th>{uiText("变化")}</th></tr></thead>
            <tbody>{trial.outputs.map((key, i) => <tr key={key}>
              <th>{describeCell(sheet, key, calc)}</th><td>{show(values.base[i], sheet, key)}</td>
              <td className="fsx-number">{show(values.results[i], sheet, key)}</td>
              <td>{difference(values.results[i], values.base[i], sheet, key)}</td>
            </tr>)}</tbody>
          </table>
        </div>}
        <h4>{uiText("敏感性分析")}</h4>
        <p>{uiText("以第一项假设") + " "}{trial.inputs[0].cell}{" " + uiText("的试算值为中心，分别上调和下调两档。其他假设保持不变。")}</p>
        <label className="fsx-step">{uiText("每档变动")}<input value={step} maxLength={80} aria-label={uiText("敏感性步长")} placeholder={uiText("输入正数或 1%")} onChange={e => setStep(e.target.value)} /></label>
        {values.results && sweep.error && <p className="fsx-caution">{sweep.error}</p>}
        {sweep.results && <div className="fsx-scroll"><table aria-label={uiText("敏感性矩阵")}>
          <thead><tr><th>{trial.inputs[0].cell}{" " + uiText("假设")}</th>{trial.outputs.map(k => <th key={k}>{describeCell(sheet, k, calc)}</th>)}</tr></thead>
          <tbody>{sweep.results.map(({ input, outputs }, i) => <tr key={i} className={i === 2 ? "is-current" : ""}>
            <th>{show(input, sheet, trial.inputs[0].cell)}</th>
            {outputs.map((v, j) => <td key={j}>{show(v, sheet, trial.outputs[j])}</td>)}
          </tr>)}</tbody></table></div>}
        {!!values.comparisons?.length && <>
          <h4>{uiText("多方案对照")}</h4>
          <div className="fsx-scroll" ref={comparison}><table aria-label={uiText("多方案对照")}>
            <thead><tr><th>{uiText("方案与假设")}</th>{trial.outputs.map(k => <th key={k}>{describeCell(sheet, k, calc)}</th>)}</tr></thead>
            <tbody>
              <tr><th>{uiText("当前表")}</th>{values.base.map((v, i) => <td key={i}>{show(v, sheet, trial.outputs[i])}</td>)}</tr>
              <tr className="is-current">
                <th>{trial.name || uiText("当前试算")}<small>{trial.inputs.map(a => a.cell + "=" + a.value).join("　")}</small></th>
                {values.results.map((v, i) => <td key={i}>{show(v, sheet, trial.outputs[i])}</td>)}
              </tr>
              {values.comparisons.map(({ scenario, values: comparison }) => <tr key={scenario.id}>
              <th>{scenario.name}<small>{scenario.inputs.map(a => a.cell + "=" + a.value).join("　")}</small></th>
              {comparison.map((v, i) => <td key={i}>{show(v, sheet, trial.outputs[i])}</td>)}
            </tr>)}</tbody>
          </table></div>
        </>}
      </section>
    </div>
    <div className="fsx-actions">
      {confirm ? <>
        <span>{confirm === "delete" ? uiText("确认移除这个对照方案？") : (uiText("将改写") + " ") + trial.inputs.map(a => a.cell).join("、") + (" " + uiText("的原值，来源数据将标为手工调整。"))}</span>
        <button type="button" onClick={() => ask(undefined)}>{uiText("取消")}</button>
        <button type="button" className="fsx-danger" onClick={() => {
          if (confirm === "apply") write();
          else { update({ ...sheet, scenarios: sheet.scenarios.filter(s => s.id !== trial.id) }); close(); }
        }}>{confirm === "apply" ? uiText("确认写入") : uiText("确认删除")}</button>
      </> : <>
        <small role="status">{notice || (readOnly ? uiText("只读版本可临时试算") : uiText("只有确认写入才会修改单元格"))}</small>
        {!readOnly && <>
          <button type="button" disabled={!values.results} onClick={() => ask("apply")}>{uiText("写入原表")}</button>
          {saved && <button type="button" disabled={!values.results} onClick={() => save(true)}>{uiText("另存方案")}</button>}
          <button type="button" className="fsx-primary" disabled={!values.results} onClick={() => save()}>{uiText("保存方案")}</button>
        </>}
      </>}
    </div>
  </Dialog>;
}
