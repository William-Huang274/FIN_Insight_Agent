import { uiText } from '../../../i18n/locale';
import Decimal from "decimal.js";
import { address, parseAddress, quoteSheet } from "./addresses";
import { calculate, isFormula, parseNumber, plain, scalar, type Calculation } from "./calculation";
import { Fx } from "./formulas";
import { editedCell, expand, newSheet, uid, uniqueName } from "./workbook";
import type { Cell, Format, Scenario, Workbook, Worksheet } from "./types";

export const driverNames = [uiText("营业收入"), uiText("营业成本"), uiText("期间费用")] as const;
export type BudgetDraft = {
  period: string;
  unit: string;
  // Each driver accepts either a local A1 address (linked) or a literal amount.
  drivers: string[];
};

function driverReference(sheet: Worksheet, key: string) {
  const ref = quoteSheet(sheet.name) + key;
  return "=IF(COUNT(" + ref + ")=1," + ref + ',"")';
}

export function makeBudget(book: Workbook, source: Worksheet, draft: BudgetDraft): Worksheet {
  const budget = newSheet(uniqueName(book.sheets, "经营预算"));
  budget.budget = true;
  budget.freezeRows = 1;
  budget.freezeCols = 1;
  budget.widths = { 0: 166, 1: 125, 2: 120, 3: 120, 4: 120, 5: 404 };
  budget.heights = { 0: 36, 1: 32 };
  const calc = calculate(book);
  const put = (key: string, raw: string, format: Format, note?: string, expression = false) => {
    const cell: Cell = { raw, kind: expression ? "formula" : "input", format, note };
    if (!expression && raw.startsWith("=")) cell.literal = true;
    budget.cells[key] = cell;
  };
  const header = { fill: "#1c4056", color: "#ffffff", bold: true };
  const note = { color: "#506579", fill: "#f5f8fb" };
  const amount: Format = { number: "accounting", decimals: 2 };
  const ratio: Format = { number: "percent", decimals: 1 };
  const input = { fill: "#e5f1ff", color: "#15579e" };
  const total = { fill: "#e3f3ec", color: "#125943", bold: true };
  ["经营预算", draft.period.trim() || "基期", "预算期 1", "预算期 2", "预算期 3", "口径与填写说明"].forEach((t, i) => {
    put(address({ r: 0, c: i }), t, header);
  });
  put("A2", "金额单位", { bold: true });
  put("B2", draft.unit.trim() || "待填写", input);
  put("F2", "蓝底为输入，绿色为小计。先填基期，再填各期假设。", note);
  const labels = [uiText("营业收入"), uiText("收入增速"), uiText("营业成本"), uiText("毛利率"), uiText("毛利"), uiText("期间费用"), uiText("期间费用率"), uiText("经营利润（简化）"), uiText("经营利润率")];
  const hints = [
    uiText("基期填金额，预算期由上期收入和当期增速推算。"),
    uiText("输入百分比，如 5% 表示较上期增长 5%。"),
    uiText("成本按正数录入。预算成本为收入乘以（1－毛利率）。"),
    uiText("基期按收入和成本计算。预算期请填写毛利率。"),
    uiText("毛利等于营业收入减去营业成本。"),
    uiText("费用按正数录入。预算费用为收入乘以期间费用率。"),
    uiText("基期按收入和费用计算。预算期请填写期间费用率。"),
    uiText("毛利减期间费用。未计入税金及附加、减值和其他损益。"),
    uiText("简化经营利润除以营业收入。收入为零时留空。"),
  ];
  labels.forEach((label, i) => {
    put("A" + (i + 3), label, [4, 7].includes(i) ? total : { bold: [0, 2, 5].includes(i) });
    put("F" + (i + 3), hints[i], note);
  });
  draft.drivers.forEach((raw, i) => {
    const value = raw.trim(), key = ["B3", "B5", "B8"][i];
    if (value && parseAddress(value)) {
      const ref = value.toUpperCase().replaceAll("$", "");
      if (!Decimal.isDecimal(calc.get(source, ref))) throw new Error(driverNames[i] + (" " + uiText("的来源必须是有数值的单元格")));
      put(key, driverReference(source, ref), { ...amount, color: "#047452" }, "链接至 " + source.name + "!" + ref, true);
    } else {
      if (value && !parseNumber(value)) throw new Error(driverNames[i] + (" " + uiText("需要金额或当前表单元格地址")));
      put(key, value, { ...amount, ...input }, "输入基期" + driverNames[i] + "金额");
    }
  });
  for (const [i, col] of ["B", "C", "D", "E"].entries()) {
    const prior = "ABCD"[i];
    function formula(row: number, operands: string[], expression: string, style: Format = amount) {
      const safe = expression.includes("/") ? 'IF(' + col + '3=0,"",' + expression + ")" : expression;
      put(col + row, "=IF(COUNT(" + operands.join(",") + ")=" + operands.length + "," + safe + ',"")', style, hints[row - 3], true);
    }
    if (i === 0) {
      formula(6, ["B3", "B5"], "1-B5/B3", ratio);
      formula(9, ["B3", "B8"], "B8/B3", ratio);
    } else {
      for (const row of [4, 6, 9]) put(col + row, "", { ...ratio, ...input }, hints[row - 3]);
      formula(3, [prior + "3", col + "4"], prior + "3*(1+" + col + "4)");
      formula(5, [col + "3", col + "6"], col + "3*(1-" + col + "6)");
      formula(8, [col + "3", col + "9"], col + "3*" + col + "9");
    }
    formula(7, [col + "3", col + "5"], col + "3-" + col + "5", { ...amount, ...total });
    formula(10, [col + "7", col + "8"], col + "7-" + col + "8", { ...amount, ...total });
    formula(11, [col + "10", col + "3"], col + "10/" + col + "3", ratio);
  }
  put("A13", "试算提示", { bold: true, color: "#15579e" });
  put("B13", "选中 C4", note);
  put("C13", "打开「敏感性」", note);
  put("F13", "先填 C4、C6、C9，再查看增速变动对利润的影响。", note);
  return budget;
}

export function describeCell(sheet: Worksheet, key: string, calc: Calculation): string {
  const p = parseAddress(key);
  if (!p) return key;
  const row = p.c === 0 ? "" : plain(calc.get(sheet, address({ ...p, c: 0 })));
  const col = p.r === 0 ? "" : plain(calc.get(sheet, address({ ...p, r: 0 })));
  return [key, row.slice(0, 32), col.slice(0, 24)].filter(Boolean).join(" · ");
}

export function scenarioName(sheet: Worksheet, trial: Scenario, copy: boolean) {
  const name = trial.name.trim();
  if (!name) throw new Error(uiText("请填写方案名称"));
  const current = sheet.scenarios.find(s => s.id === trial.id);
  if (copy && current?.name === name) {
    for (let i = 1; ; i++) {
      const suffix = i === 1 ? " 副本" : " 副本 " + i;
      const proposed = name.slice(0, 60 - suffix.length) + suffix;
      if (!sheet.scenarios.some(s => s.name === proposed)) return proposed;
    }
  }
  if (sheet.scenarios.some(s => (copy || s.id !== trial.id) && s.name === name)) {
    throw new Error(uiText("方案名称重复，请更名后保存"));
  }
  return name;
}

export function numericDriver(sheet: Worksheet, key: string, calc: Calculation): boolean {
  const cell = sheet.cells[key];
  return !!cell && !isFormula(cell) && (Decimal.isDecimal(calc.get(sheet, key)) ||
    (!cell.raw && !!cell.format?.number && cell.format.number !== "text"));
}

/** Prefer a deliberate selection, then a saved relationship or a numeric input actually used by a formula. */
export function scenarioDraft(sheet: Worksheet, key: string, calc: Calculation, prefix = "方案"): Scenario {
  const selectedOutput = isFormula(sheet.cells[key]);
  let input = numericDriver(sheet, key, calc) ? key : "";
  let otherInputs: string[] = [];
  let outputs: string[] = [];
  const template = sheet.budget && numericDriver(sheet, "C4", calc) && isFormula(sheet.cells.C3) && isFormula(sheet.cells.C10);
  if (template && (!input && !selectedOutput || input === "C4")) {
    input = "C4";
    outputs = ["C3", "C10"];
  }
  if (!input && !selectedOutput) {
    const previous = sheet.scenarios.find(s => s.inputs.length && s.inputs.every(a => numericDriver(sheet, a.cell, calc))
      && s.outputs.every(k => !!sheet.cells[k]));
    if (previous) {
      input = previous.inputs[0].cell;
      otherInputs = previous.inputs.slice(1).map(a => a.cell);
      outputs = previous.outputs;
    }
  }
  if (!outputs.length) {
    const formulas = selectedOutput ? [key] : Object.keys(sheet.cells).filter(k => isFormula(sheet.cells[k]));
    const byInput = new Map<string, string[]>();
    // Suggestions run on the UI thread. Bound the search even for long chains and overlapping ranges.
    let remaining = 10000;
    for (const formula of formulas) {
      if (remaining <= 0 || byInput.get(input)?.length === 3) break;
      const queue = [{ sheet, key: formula }], seen = new Set<string>();
      for (let i = 0; i < queue.length && remaining > 0; i++) {
        remaining--;
        const dep = queue[i], id = dep.sheet.id + "!" + dep.key;
        if (seen.has(id)) continue;
        seen.add(id);
        if (isFormula(dep.sheet.cells[dep.key])) {
          for (const link of calc.inputs(dep.sheet, dep.key)) {
            if (queue.length - i - 1 >= remaining) break;
            queue.push(link);
          }
          continue;
        }
        if (dep.sheet.id !== sheet.id || (input && dep.key !== input) || !numericDriver(sheet, dep.key, calc)) continue;
        const linked = byInput.get(dep.key) ?? [];
        if (linked.length < 3) linked.push(formula);
        byInput.set(dep.key, linked);
      }
    }
    if (!input) {
      let best = -1;
      for (const [driver, linked] of byInput) {
        const cell = sheet.cells[driver];
        const score = linked.length + (cell.kind === "source" ? 0 : 4) +
          (cell.format?.number === "percent" ? 8 : 0) + (/假设|增速|增长率|毛利率|费用率|单价/.test(describeCell(sheet, driver, calc)) ? 12 : 0);
        if (score > best) { best = score; input = driver; }
      }
    }
    outputs = selectedOutput ? [key] : byInput.get(input) ?? [];
  }
  let n = sheet.scenarios.length + 1;
  const name = (number: number) => prefix + " " + number;
  while (sheet.scenarios.some(s => s.name === name(n))) n++;
  return {
    id: uid(), name: name(n),
    inputs: [input, ...otherInputs].map(cell => ({ cell, value: sheet.cells[cell]?.raw ?? "" })),
    outputs: outputs.length ? outputs : [""],
  };
}

export function scenarioValues(book: Workbook, sheet: Worksheet, scenario: Scenario) {
  const overrides = new Map<string, Decimal>();
  if (!scenario.inputs.length || !scenario.outputs.length) throw new Error(uiText("请至少选择一个假设和一项观察指标"));
  for (const { cell, value } of scenario.inputs) {
    const id = sheet.id + "!" + cell;
    if (!parseAddress(cell) || cell.includes("$")) throw new Error(uiText("假设单元格应为当前表地址，如 B2"));
    if (isFormula(sheet.cells[cell])) throw new Error(cell + (" " + uiText("是公式，请改选一个手工输入或来源数值")));
    if (sheet.cells[cell]?.format?.number === "text" || (sheet.cells[cell]?.raw && !Decimal.isDecimal(scalar(sheet.cells[cell])))) {
      throw new Error(cell + (" " + uiText("是文本，请改选可替换的数值")));
    }
    if (overrides.has(id)) throw new Error((uiText("重复的假设单元格") + " ") + cell);
    const n = parseNumber(value);
    if (!n || /^0\d+$/.test(value)) throw new Error((uiText("请为") + " ") + cell + (" " + uiText("填写试算数值，百分比需带 %")));
    overrides.set(id, n);
  }
  for (const key of scenario.outputs) {
    if (!parseAddress(key) || key.includes("$")) throw new Error(uiText("请填写要观察的单元格地址，如 C10"));
  }
  if (new Set(scenario.outputs).size !== scenario.outputs.length) throw new Error(uiText("观察指标重复"));
  return overrides;
}

export function previewScenario(book: Workbook, sheet: Worksheet, scenario: Scenario) {
  const calc = calculate(book, scenarioValues(book, sheet, scenario));
  return scenario.outputs.map(key => calc.get(sheet, key));
}

/** The caller decides whether to commit this copy or use it only for a download. */
export function applyScenario(book: Workbook, sheet: Worksheet, scenario: Scenario, annotate = false) {
  scenarioValues(book, sheet, scenario);
  const cells = { ...sheet.cells };
  let result = { ...sheet, cells };
  for (const { cell, value } of scenario.inputs) {
    const p = parseAddress(cell)!;
    result = expand(result, p.r, p.c);
    const original = sheet.cells[cell];
    const next = editedCell(original, value);
    cells[cell] = annotate ? {
      ...next,
      note: ["试算副本 · " + scenario.name, "原表基准 " + (original?.raw || "空白"), "方案输入 " + value, original?.note].filter(Boolean).join("\n"),
    } : next;
  }
  return result;
}

/** Only the first assumption changes in a sweep. Other draft assumptions remain fixed. */
export function sweepScenario(book: Workbook, sheet: Worksheet, scenario: Scenario, rawStep: string) {
  const overrides = scenarioValues(book, sheet, scenario);
  const driver = sheet.id + "!" + scenario.inputs[0].cell, center = overrides.get(driver)!;
  const step = parseNumber(rawStep);
  if (!step || !step.isPositive() || step.isZero()) throw new Error(uiText("请填写大于零的步长"));
  return [-2, -1, 0, 1, 2].map(i => {
    const input = center.plus(step.times(i));
    const calc = calculate(book, new Map(overrides).set(driver, input));
    return { input, outputs: scenario.outputs.map(key => calc.get(sheet, key)) };
  });
}

export function defaultStep(sheet: Worksheet, input: string, value: string) {
  if (sheet.cells[input]?.format?.number === "percent" || /[%％]/.test(value)) return "1%";
  try {
    const n = parseNumber(value);
    return n && !n.isZero() ? n.abs().times(new Fx("0.1")).toString() : "";
  } catch { return ""; }
}
