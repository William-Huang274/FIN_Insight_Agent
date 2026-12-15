import { uiText } from '../../../i18n/locale';
import Decimal from "decimal.js";
import type { CellObject, WorkSheet } from "@e965/xlsx";
import { address, columnName, parseAddress } from "./addresses";
import { applyScenario, scenarioValues } from "./budget";
import { calculate, isFormula, plain, type Value } from "./calculation";
import { FormulaError } from "./formulas";
import type { Scenario, Workbook, Worksheet } from "./types";
import { uniqueName, withSheet } from "./workbook";

export type ScenarioDelivery = {
  title: string;
  mode: "comparison" | "model";
  selected: { sheetId: string; scenarioId: string }[];
};

function resolveCases(book: Workbook, request: ScenarioDelivery) {
  const groups = new Map<Worksheet, Scenario[]>();
  if (!request.selected.length) throw new Error(uiText("请选择要交付的方案"));
  if (request.mode === "model" && request.selected.length !== 1) throw new Error(uiText("试算副本需且仅需选择一个方案"));
  for (const { sheetId, scenarioId } of request.selected) {
    const sheet = book.sheets.find(item => item.id === sheetId);
    const scenario = sheet?.scenarios.find(item => item.id === scenarioId);
    if (!sheet || !scenario) throw new Error(uiText("方案已变更，请重新选择"));
    const list = groups.get(sheet) ?? [];
    if (list.includes(scenario)) throw new Error(uiText("重复选择了同一个方案"));
    list.push(scenario);
    groups.set(sheet, list);
  }
  return groups;
}

function utc(raw?: string) {
  if (!raw) return "旧版未记录";
  if (!Number.isFinite(Date.parse(raw))) return "时间无效";
  return new Date(raw).toISOString().slice(0, 19).replace("T", " ");
}

/** Build the comparison separately from the editable model. Never substitute scenario inputs in the baseline. */
export function scenarioFile(book: Workbook, request: ScenarioDelivery, exportedAt = new Date().toISOString()) {
  const groups = resolveCases(book, request);
  const comparison: WorkSheet = {};
  const name = uniqueName(book.sheets, "方案对照");
  const rows: { hpt: number }[] = [];
  const headers: number[] = [];
  // Align paired result/difference columns across groups, even with different numbers of scenarios.
  const meta = 5 + 2 * Math.max(...Array.from(groups.values(), items => items.length));
  const widths = [14, 36, 12, 24, 22, ...Array.from({ length: meta - 5 }, (_, i) => i % 2 ? 20 : 24), 14, 28, 37, 40, 29];
  // These ranges are reserved for display notes. Keep values, addresses and formulas in ordinary editable cells.
  comparison["!merges"] = [1, 2].map(r => ({ s: { r, c: 1 }, e: { r, c: 4 } }));
  let r = 0, asText = 0, model = book;
  let applied: string | undefined;
  const base = calculate(book);
  function put(c: number, item: CellObject) {
    comparison[address({ r, c })] = item;
  }
  function text(c: number, value: string) {
    // All names, addresses and excerpts remain text even if they begin with '='.
    put(c, { t: "s", v: value });
  }
  function amount(c: number, value: Value, pct: boolean, computed: boolean, note?: string) {
    const comments = note ? [{ a: "FinSight", t: note }] : undefined;
    if (Decimal.isDecimal(value)) {
      if (!computed && value.sd() > 15) {
        asText++;
        put(c, { t: "s", v: value.toString(), c: comments });
        return false;
      }
      put(c, { t: "n", v: value.toNumber(), z: pct ? "0.00##%" : "#,##0.00######", c: comments });
      return true;
    }
    if (value instanceof FormulaError) asText++;
    put(c, { t: "s", v: plain(value), c: comments });
    return false;
  }
  function line(height = 20) { rows.push({ hpt: height }); r++; }
  text(0, "方案对照"); text(1, request.title || "工作簿");
  text(2, "导出时间"); text(3, utc(exportedAt)); text(4, "UTC");
  line(25);
  text(0, "交付口径");
  text(1, request.mode === "model"
    ? "原表副本已套入所选方案。下方基准仍取自套入前的工作簿，项目原表未改动。"
    : "基准取自导出时的工作表，各列按对应的已保存假设重算。未替换的输入沿用基准。");
  line();
  text(0, "重算说明");
  text(1, "本表保留导出时的数值快照，只有差额列会随数值重算。百分比差额按百分点列示。");
  line();

  for (const [sheet, scenarios] of groups) {
    const inputs = [...new Set(scenarios.flatMap(s => s.inputs.map(i => i.cell)))];
    const outputs = [...new Set(scenarios.flatMap(s => s.outputs))];
    const trials = scenarios.map(s => {
      try {
        const overrides = scenarioValues(book, sheet, s);
        const calc = calculate(book, overrides);
        // Keep just the requested values, rather than the full dependency caches of every trial.
        const values = new Map([...inputs, ...outputs].map(k => [k, calc.get(sheet, k)]));
        if (request.mode === "model") {
          model = withSheet(book, applyScenario(book, sheet, s, true));
          applied = s.name;
        }
        return { scenario: s, values };
      } catch (error) {
        throw new Error(uiText("请先修订「") + sheet.name + " / " + s.name + "」" + (error instanceof Error ? "，" + error.message : ""));
      }
    });
    line(8);
    text(0, "原工作表"); text(1, sheet.name); text(2, "方案数"); put(3, { t: "n", v: scenarios.length });
    text(4, "方案保存时间 UTC");
    scenarios.forEach((scenario, i) => {
      const c = 5 + i * 2;
      text(c, utc(scenario.savedAt));
      comparison["!merges"]!.push({ s: { r, c }, e: { r, c: c + 1 } });
    });
    line(24);
    headers.push(r);
    ["类型", "指标 / 期间", "单元格", "单位", "当前基准"].forEach((label, c) => text(c, label));
    scenarios.forEach((scenario, i) => {
      text(5 + i * 2, scenario.name);
      text(6 + i * 2, "较基准差额");
    });
    ["来源期间", "来源或输入方式", "版本 / 原值", "来源链接", "原表公式（文本）"].forEach((label, i) =>
      text(meta + i, label));
    line(23);
    function comparisonRow(key: string, driver: boolean) {
      const cell = sheet.cells[key], src = cell?.source;
      const pct = cell?.format?.number === "percent" ||
        (!cell?.raw && driver && scenarios.some(s => s.inputs.some(a => a.cell === key && /[%％]$/.test(a.value))));
      const value = base.get(sheet, key), p = parseAddress(key)!;
      const unit = sheet.budget && sheet.cells.B2?.raw !== "待填写" ? sheet.cells.B2?.raw : undefined;
      text(0, driver ? "假设输入" : "观察结果");
      const label = [p.c ? plain(base.get(sheet, "A" + (p.r + 1))) : "",
        p.r ? plain(base.get(sheet, columnName(p.c) + "1")) : ""].filter(Boolean).join(" · ");
      text(1, label && label.length <= 32767 ? label : key);
      text(2, key); text(3, pct ? "%" : src?.unit || unit || "");
      const numericBase = amount(4, value, pct, isFormula(cell));
      trials.forEach(({ scenario, values }, i) => {
        const v = values.get(key)!, c = 5 + i * 2;
        const input = scenario.inputs.find(a => a.cell === key);
        const note = driver ? input ? (uiText("方案输入") + " ") + input.value : uiText("沿用当前基准") :
          scenario.outputs.includes(key) ? uiText("方案观察指标") : uiText("为对照其他方案，按本方案假设补算");
        const numericTrial = amount(c, v, pct, !driver && isFormula(cell), note);
        if (numericBase && numericTrial && Decimal.isDecimal(value) && Decimal.isDecimal(v)) {
          const trial = columnName(c) + (r + 1), baseline = "$E" + (r + 1);
          const delta = "(" + trial + "-" + baseline + ")" + (pct ? "*100" : "");
          put(c + 1, {
            t: "n", v: v.minus(value).times(pct ? 100 : 1).toNumber(),
            f: "IF(COUNT(" + baseline + "," + trial + ")=2," + delta + ',"")',
            z: pct ? '0.00##" 个百分点"' : "#,##0.00######",
          });
        }
      });
      const origin = isFormula(cell) ? "原表公式" : cell?.kind === "ai" ? "助手建议" : cell?.kind === "source" ? "来源值" :
        cell?.kind === "import" ? "导入值" : cell?.raw ? "手工输入" : "空白";
      text(meta, src?.period ?? (sheet.budget ? sheet.cells[columnName(p.c) + "1"]?.raw ?? "" : ""));
      text(meta + 1, [origin, src?.title || sheet.seedTitle || (cell?.kind === "import" ? sheet.sources?.[0]?.title : "")].filter(Boolean).join(" · "));
      text(meta + 2, [src?.ref, cell?.original != null ? "原值 " + String(cell.original) : ""].filter(Boolean).join(" · "));
      text(meta + 3, src?.url ?? "");
      text(meta + 4, isFormula(cell) ? cell.raw : "");
      line();
    }
    inputs.forEach(key => comparisonRow(key, true));
    outputs.forEach(key => comparisonRow(key, false));
  }

  comparison["!cols"] = widths.map(width => ({ width }));
  comparison["!rows"] = rows;
  comparison["!ref"] = "A1:" + address({ r: r - 1, c: widths.length - 1 });
  return { model, comparison, name, applied, asText, layout: { headers, meta } };
}
