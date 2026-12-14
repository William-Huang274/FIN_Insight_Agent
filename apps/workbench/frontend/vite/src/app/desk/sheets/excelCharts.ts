import type * as XLSX from "@e965/xlsx";
import { parseRange, quoteSheet } from "./addresses";
import type { Calculation } from "./calculation";
import { palette, plotArea, plotData, type DrawSeries } from "./charts";
import type { ChartKind, Plot, Worksheet } from "./types";

const ns = "http://schemas.openxmlformats.org/drawingml/2006/";
type ChartArea = ReturnType<typeof plotArea>;
type Series = DrawSeries & { order: number };
export type NativeChart = { xml: string; source: string; title: string };

export function xmlText(value: string) {
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
}

function title(label: string, size: number) {
  return !label ? "" : '<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" sz="' +
    size + '" b="' + (size > 1200 ? 1 : 0) + '"><a:solidFill><a:srgbClr val="1D3551"/></a:solidFill></a:rPr><a:t>' +
    xmlText(label) + '</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>';
}

function rangeRef(sheet: Worksheet, area: ChartArea, index: number, header = false) {
  const ref = (i: number) => area.keyOf(index, i).replace(/^([A-Z]+)(\d+)$/, "$$$1$$$2");
  return "<c:f>" + xmlText(quoteSheet(sheet.name) + (header ? ref(area.start - 1) : ref(area.start) + ":" + ref(area.end))) + "</c:f>";
}

// Keep the live formula and the cached display together. Missing points must not turn into zeroes.
function points(values: (number | string | null)[], ref: string, numeric: boolean) {
  const kind = numeric ? "num" : "str";
  const inner = (numeric ? "<c:formatCode>General</c:formatCode>" : "") + '<c:ptCount val="' + values.length + '"/>' +
    values.map((value, i) => value === null ? "" : '<c:pt idx="' + i + '"><c:v>' + xmlText(String(value)) + "</c:v></c:pt>").join("");
  return ref ? "<c:" + kind + "Ref>" + ref + "<c:" + kind + "Cache>" + inner + "</c:" + kind + "Cache></c:" + kind + "Ref>" :
    "<c:" + kind + "Lit>" + inner + "</c:" + kind + "Lit>";
}

function style(s: Series) {
  const color = (/^#[a-f\d]{6}$/i.test(s.color) ? s.color : palette[s.order % palette.length]).slice(1).toUpperCase();
  const paint = '<a:solidFill><a:srgbClr val="' + color + '"/></a:solidFill>';
  const line = '<a:ln w="28575">' + paint + '</a:ln>';
  const marker = '<c:marker><c:symbol val="circle"/><c:size val="5"/><c:spPr>' + paint +
    '<a:ln><a:noFill/></a:ln></c:spPr></c:marker>';
  if (s.type === "scatter") return '<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>' + marker;
  if (s.type === "line") return "<c:spPr>" + line + "</c:spPr>" + marker;
  if (s.type === "area") return '<c:spPr><a:solidFill><a:srgbClr val="' + color +
    '"><a:alpha val="35000"/></a:srgbClr></a:solidFill>' + line + '</c:spPr>';
  return "<c:spPr>" + paint + "<a:ln><a:noFill/></a:ln></c:spPr>";
}

function numberCode(series: Series[]) {
  const percent = series.every(s => s.percent);
  let places = percent ? 1 : 0;
  for (const item of series) for (const value of item.values) {
    if (value === null || value === 0) continue;
    const n = Math.abs(value) * (percent ? 100 : 1);
    if (!Number.isInteger(n) && !percent) places = Math.max(places, 2);
    if (n < 1) places = Math.max(places, Math.ceil(-Math.log10(n)) + 1);
  }
  const fmt = places > 6 ? "0.00E+00" : "#,##0" + (places ? "." + "0".repeat(places) : "");
  return percent ? fmt.replace("#,##", "") + "%" : fmt;
}

function axes(chart: Plot, series: Series[], xId: number, first: boolean) {
  const xAxis = chart.type === "scatter" ? "valAx" : "catAx";
  const right = series[0].axis === "right";
  const units = new Set(series.flatMap(s => s.units));
  const yTitle = (right ? chart.rightTitle : chart.leftTitle) || (units.size === 1 ? [...units][0] : "");
  const format = numberCode(series);
  const scale = '<c:scaling><c:orientation val="minMax"/></c:scaling>';
  const ticks = '<c:majorTickMark val="none"/><c:minorTickMark val="none"/>';
  const grid = '<c:majorGridlines><c:spPr><a:ln w="8890"><a:solidFill><a:srgbClr val="DFE7F1"/></a:solidFill></a:ln></c:spPr></c:majorGridlines>';
  const x = '<c:' + xAxis + '><c:axId val="' + xId + '"/>' + scale + '<c:delete val="' + (first ? 0 : 1) +
    '"/><c:axPos val="' + (first ? "b" : "t") + '"/>' + (first ? title(chart.xTitle || "", 1050) : "") +
    ticks + '<c:tickLblPos val="' + (first ? "low" : "none") + '"/><c:crossAx val="' + (xId + 1) +
    '"/><c:crosses val="autoZero"/>' + (xAxis === "catAx" ? '<c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/>' : "") + "</c:" + xAxis + ">";
  return x + '<c:valAx><c:axId val="' + (xId + 1) + '"/>' + scale + '<c:delete val="0"/><c:axPos val="' +
    (right ? "r" : "l") + '"/>' + (first ? grid : "") + title(yTitle, 1050) +
    '<c:numFmt formatCode="' + format + '" sourceLinked="0"/>' + ticks + '<c:tickLblPos val="nextTo"/><c:crossAx val="' +
    xId + '"/><c:crosses val="' + (right ? "max" : "min") + '"/><c:crossBetween val="between"/></c:valAx>';
}

const groups: Record<ChartKind, string> = {
  bar: '<c:barDir val="col"/><c:grouping val="clustered"/>',
  area: '<c:grouping val="standard"/>',
  line: '<c:grouping val="standard"/>',
  scatter: '<c:scatterStyle val="marker"/>',
};

function seriesGroups(chart: Plot, series: Series[], xId: number, render: (s: Series) => string) {
  return (["bar", "area", "line", "scatter"] as const).map(type => {
    const group = series.filter(s => s.type === type);
    if (!group.length) return "";
    const position = type === "bar" ? "outEnd" : type === "area" ? "" : group[0].axis === "right" ? "b" : "r";
    const labels = chart.labels ? '<c:dLbls><c:numFmt formatCode="' + numberCode(group) + '" sourceLinked="0"/>' +
      '<c:spPr><a:solidFill><a:srgbClr val="FFFFFF"><a:alpha val="89000"/></a:srgbClr></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr>' +
      (position ? '<c:dLblPos val="' + position + '"/>' : "") + '<c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/><c:showSerName val="0"/></c:dLbls>' : "";
    return "<c:" + type + "Chart>" + groups[type] + '<c:varyColors val="0"/>' + group.map(render).join("") + labels +
      (type === "bar" ? '<c:gapWidth val="80"/>' : "") + '<c:axId val="' + xId + '"/><c:axId val="' + (xId + 1) + '"/></c:' + type + 'Chart>';
  }).join("");
}

export function nativeChart(sheet: Worksheet, chart: Plot, calc: Calculation, exported: XLSX.WorkSheet): NativeChart | string {
  const data = plotData(sheet, chart, calc, false);
  if (data.error) return data.error;
  const area = plotArea(chart, parseRange(chart.range)!);
  const series = data.series.filter(s => !s.hidden).map((s, order) => ({ ...s, order }));
  const scatter = chart.type === "scatter";
  const changed = (values: (number | null)[], index: number) => values.some((v, i) => v !== null &&
    (!Number.isFinite(v) || exported[area.keyOf(index, area.start + i)]?.t !== "n"));
  if (series.some(s => changed(s.values, s.index)) || (scatter && chart.categories && changed(data.xValues, area.first - 1))) {
    return "有数值在 Excel 中只能保存为文本，请先核对精度";
  }
  if (series.some(s => !Object.hasOwn(groups, s.type) || (s.type === "scatter") !== scatter)) return "图表类型不兼容";
  const x = points(scatter ? data.xValues : data.categories, chart.categories ? rangeRef(sheet, area, area.first - 1) : "", scatter);
  const render = (s: Series) => {
    const hasName = chart.headers && !chart.series[s.index]?.name?.trim() && sheet.cells[area.keyOf(s.index, area.start - 1)]?.raw;
    const name = hasName ? points([s.name], rangeRef(sheet, area, s.index, true), false) : "<c:v>" + xmlText(s.name) + "</c:v>";
    const y = points(s.values, rangeRef(sheet, area, s.index), true);
    const values = scatter ? "<c:xVal>" + x + "</c:xVal><c:yVal>" + y + "</c:yVal>" : "<c:cat>" + x + "</c:cat><c:val>" + y + "</c:val>";
    return '<c:ser><c:idx val="' + s.order + '"/><c:order val="' + s.order + '"/><c:tx>' + name + "</c:tx>" +
      style(s) + values + (s.type === "line" || scatter ? '<c:smooth val="0"/>' : "") + "</c:ser>";
  };
  let plots = "", scales = "";
  for (const side of ["left", "right"]) {
    const onSide = series.filter(s => s.axis === side);
    if (!onSide.length) continue;
    const id = side === "right" ? 103 : 101;
    plots += seriesGroups(chart, onSide, id, render);
    scales += axes(chart, onSide, id, !scales);
  }
  const legend = chart.legend ? '<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend>' : "";
  const xml = '<c:chartSpace xmlns:c="' + ns + 'chart" xmlns:a="' + ns + 'main"><c:lang val="zh-CN"/><c:chart>' +
    title(chart.title, 1550) + '<c:autoTitleDeleted val="' + (chart.title ? 0 : 1) + '"/><c:plotArea><c:layout/>' +
    plots + scales + '</c:plotArea>' + legend + '<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart></c:chartSpace>';
  return { xml, source: sheet.name + " · " + chart.range, title: chart.title || sheet.name };
}
