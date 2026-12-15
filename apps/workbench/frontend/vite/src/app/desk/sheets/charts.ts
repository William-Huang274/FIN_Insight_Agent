import { uiText } from '../../../i18n/locale';
import Decimal from "decimal.js";
import { address, bounds, columnName, equal, parseRange, rangeName, region, type Region } from "./addresses";
import { display, isFormula, plain, type Calculation } from "./calculation";
import { FormulaError } from "./formulas";
import { uid, used } from "./workbook";
import type { ChartKind, Plot, Worksheet } from "./types";
import type { TableSource } from "../EditorBridge";

export const palette = ["#286c9d", "#14937b", "#d68932", "#8a68b8", "#c7595b", "#408ca0", "#668044", "#986348"];
export const chartKinds = { bar: uiText("柱状图"), line: uiText("折线图"), area: uiText("面积图"), scatter: uiText("散点图"), mixed: uiText("组合图") };

/** A transposed disclosure may repeat a ticker across several dates. Never truncate the date. */
export function categoryLabel(raw: string, narrow: boolean): string | string[] {
  const parts = raw.split(/\s*·\s*/);
  const date = parts.find(p => /^(?:19|20)\d{2}[-/]\d\d[-/]\d\d$/.test(p));
  if (date) {
    const rest = parts.filter(p => p !== date).join(" · ");
    return rest ? [date, rest] : date;
  }
  const limit = narrow ? 10 : 16;
  if (raw.length <= limit) return raw;
  if (parts.length > 1) return [parts[0], parts.slice(1).join(" · ")];
  return raw.slice(0, limit - 5) + "…" + raw.slice(-4);
}
export type DrawSeries = {
  index: number; name: string; color: string; type: ChartKind; axis: "left" | "right"; hidden: boolean;
  values: (number | null)[]; labels: string[]; units: string[]; percent: boolean;
};
export type PlotData = {
  categories: string[]; xValues: (number | null)[]; series: DrawSeries[]; warnings: string[]; error?: string; sources: TableSource[];
  provenance: string;
};

export function plotDraft(sheet: Worksheet, selected: Region, calc: Calculation): Plot {
  const sel = equal(selected.anchor, selected.focus) ? region(used(sheet)) : selected;
  const { top, left, bottom, right } = bounds(sel);
  const read = (r: number, c: number) => calc.get(sheet, address({ r, c }));
  const first = read(top, left);
  const looksPeriod = (s: string) => /^(?:FY\s*)?(?:19|20)\d\d(?:[./年-]|Q[1-4]|$)|^(?:Q[1-4]|[上下]半年|预算期)/i.test(s);
  const horizontal = right > left && bottom > top && (looksPeriod(plain(read(top, left + 1))) || /^(项目|指标|科目)/.test(plain(first))) &&
    !looksPeriod(plain(read(top + 1, left)));
  const headers = horizontal ? typeof read(top + 1, left) === "string" : bottom > top && typeof read(top, right) === "string";
  const categories = horizontal ? right > left : right > left && (typeof first === "string" || looksPeriod(plain(read(bottom, left))));
  return {
    id: uid(), title: sheet.name, range: rangeName(sel), layout: horizontal ? "rows" : "columns",
    headers, categories, type: "bar", legend: true, labels: false, series: {},
  };
}

/** Shared by the canvas and Excel. The physical index is stable when a series is hidden. */
export function plotArea(chart: Plot, selection: Region) {
  const { top, left, bottom, right } = bounds(selection);
  const rows = chart.layout === "rows";
  const start = (rows ? left : top) + Number(chart.headers), end = rows ? right : bottom;
  const first = (rows ? top : left) + Number(chart.categories), last = rows ? bottom : right;
  const keyOf = (s: number, i: number) => address(rows ? { r: s, c: i } : { r: i, c: s });
  return { rows, start, end, first, last, keyOf };
}

export function plotData(sheet: Worksheet, chart: Plot, calc: Calculation, traceSources = true): PlotData {
  const output: PlotData = { categories: [], xValues: [], series: [], warnings: [], sources: [], provenance: "" };
  const range = parseRange(chart.range);
  if (!range) return { ...output, error: "请填写有效的数据区域，如 A1:D8" };
  const { bottom, right } = bounds(range);
  if (bottom >= sheet.rows || right >= sheet.cols) return { ...output, error: "数据区域超出当前工作表" };
  const { rows, start, end, first, last, keyOf } = plotArea(chart, range);
  if (first > last || end < start) return { ...output, error: "请扩大选区或调整标题和分类标签设置" };
  if (last - first >= 24 || end - start >= 2000) return { ...output, error: "每张图最多 24 个系列、每系列 2,000 个点。请缩小区域或切换行列" };
  const sources = new Map<string, TableSource>();
  const remember = (src: TableSource) => sources.set(JSON.stringify(src), src);
  const origins = { 来源值: 0, 公式: 0, 手工输入: 0, 导入值: 0, 助手建议: 0 };
  let omitted = 0, empty = 0, missingX = 0;
  for (let i = start; i <= end; i++) {
    const key = keyOf(first - 1, i);
    const value = chart.categories ? calc.get(sheet, key) : null;
    const x = chart.categories ? Decimal.isDecimal(value) ? value.toNumber() : null : i - start + 1;
    output.xValues.push(x);
    output.categories.push(chart.categories ? display(value, sheet.cells[key]?.format) : String(i - start + 1));
    if (chart.type === "scatter" && x === null) missingX++;
  }
  for (let s = first; s <= last; s++) {
    const style = chart.series[s] ?? {}, position = s - first;
    const name = chart.headers ? plain(calc.get(sheet, keyOf(s, start - 1))) : "";
    const type = chart.type === "mixed" ? (style.type ?? (s === first ? "bar" : "line")) : chart.type;
    const values: DrawSeries["values"] = [], labels: string[] = [];
    const units = new Set<string>();
    let percentage = 0, count = 0;
    for (let i = start; i <= end; i++) {
      const key = keyOf(s, i), cell = sheet.cells[key], value = calc.get(sheet, key);
      if (!Decimal.isDecimal(value) || (chart.type === "scatter" && output.xValues[i - start] === null)) {
        if (!style.hidden) {
          if (value instanceof FormulaError || (typeof value === "string" && value)) omitted++;
          else if (value === null || value === "") empty++;
        }
        values.push(null);
        labels.push("");
      } else {
        values.push(value.toNumber());
        labels.push(display(value, cell?.format));
        count++;
        if (cell?.format?.number === "percent" || /[%％]$/.test(cell?.raw) && cell?.kind !== "formula") percentage++;
        if (cell?.source?.unit && cell.kind === "source") units.add(cell.source.unit);
        if (traceSources && !style.hidden) {
          const origin = isFormula(cell) ? "公式" : cell.kind === "source" ? "来源值" :
            cell.kind === "import" ? "导入值" : cell.kind === "ai" ? "助手建议" : "手工输入";
          origins[origin]++;
          for (const d of calc.leaves(sheet, key)) {
            const base = d.sheet.cells[d.key];
            if (base?.kind === "source" && base.source) remember(base.source);
            if (base?.kind === "import" || (base?.kind === "source" && !base.source)) d.sheet.sources?.forEach(remember);
          }
        }
      }
    }
    output.series.push({
      index: s, type, name: style.name?.trim() || name || (rows ? "第 " + (s + 1) + " 行" : "列 " + columnName(s)),
      color: style.color ?? palette[position % palette.length], hidden: !!style.hidden, axis: style.axis ?? "left",
      values, labels, units: [...units], percent: !!count && percentage === count,
    });
  }
  if (output.series.some(s => !s.percent && s.values.some(v => v !== null))) {
    for (const series of output.series) if (series.percent && !chart.series[series.index]?.axis) series.axis = "right";
  }
  const shown = output.series.filter(s => !s.hidden);
  if (missingX) output.warnings.push(missingX + " 个横轴值不是数字，相关点已跳过");
  if (omitted) output.warnings.push(omitted + " 个文本或错误值已跳过");
  if (empty) output.warnings.push(empty + " 个空值留空");
  for (const axis of ["left", "right"] as const) {
    const series = shown.filter(s => s.axis === axis);
    const units = new Set(series.flatMap(s => s.percent ? ["%"] : s.units));
    if (units.size > 1 || new Set(series.map(s => s.percent)).size > 1) {
      output.warnings.push((axis === "left" ? "左轴" : "右轴") + "含不同单位，请检查系列分轴");
    }
  }
  if (!shown.some(s => s.values.some(v => v !== null))) {
    output.error = chart.type === "scatter" ? "散点图需要数值型横轴和纵轴，请检查数据范围" : "所选范围没有可绘制的数值，请核对行列方向和系列";
  }
  output.sources = [...sources.values()];
  output.provenance = Object.entries(origins).filter(([, n]) => n).map(([label, n]) => label + " " + n).join(" · ");
  return output;
}
