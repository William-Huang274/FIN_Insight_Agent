import * as XLSX from "@e965/xlsx";
import { columnName, parseAddress, quoteSheet } from "./addresses";
import type { Format, Worksheet } from "./types";
import { used } from "./workbook";

type Comparison = { headers: number[]; meta: number };
export type ExcelLayout = {
  freezeRows: number;
  freezeCols: number;
  formats: Map<string, Format>;
  print: { paper: 8 | 9; landscape: boolean; fitHeight: number; breaks: number[] };
};

const heading: Format = { bold: true, fill: "#23465f", color: "#ffffff", align: "center" };
const subhead: Format = { bold: true, fill: "#deebf4", color: "#24435e", align: "center" };
const note = { fill: "#f3f7fb", color: "#465f76" };
const baseline = { bold: true, fill: "#e8eff6", color: "#203d59" };
const assumption = { fill: "#edf5ff", color: "#135897" };
const outcome = { fill: "#e8f6ef", color: "#135b49" };

function comparisonFormat(layout: Comparison, r: number, c: number, input: boolean): Format {
  if (!r || layout.headers.includes(r)) return heading;
  if (layout.headers.includes(r + 1)) return subhead;
  if (r < 3 || c >= layout.meta) return note;
  if (c === 4) return baseline;
  if (!c || (c >= 5 && c % 2)) return input ? assumption : outcome;
  return r % 2 ? note : {};
}

// Excel widths are measured in digits of the default font. Leave room for CJK fallback fonts,
// negative signs and thousands separators. Count explicit line breaks before estimating wrapping.
function textWidths(text: string, bold = false) {
  return text.split(/\r\n?|\n/).map(line => {
    let width = 0;
    for (const char of line) {
      const code = char.codePointAt(0)!;
      width += code >= 0x2000 ? 2.12 :
        char === "\t" ? 4 : "MW@#%".includes(char) ? 1.45 : " ,.:;!|il".includes(char) ? 0.65 : 1.05;
    }
    return Math.ceil(width * (bold ? 1.09 : 1));
  });
}

function numberWidth(item: XLSX.CellObject) {
  // SSF cannot format every valid Excel pattern (notably optional trailing decimals).
  // Measure the visible digits, separators, sign/parentheses and any literal suffix directly.
  const pattern = String(item.z ?? "").split(";")[0], pct = pattern.includes("%");
  const n = Math.abs(item.v as number), integer = Math.max(1, Math.floor(Math.log10(n || 1)) + 1 + (pct ? 2 : 0));
  const group = pattern.includes(",") ? Math.floor((integer - 1) / 3) : 0;
  const decimals = pattern.match(/\.(0+)(#*)/);
  const required = decimals?.[1].length ?? 0, optional = decimals?.[2].length ?? 0;
  const actual = optional ? n.toFixed(required + optional + (pct ? 2 : 0)).split(".")[1]?.replace(/0+$/, "").length ?? 0 : 0;
  const places = decimals ? 1 + Math.max(required, actual - (pct ? 2 : 0)) : 0;
  const suffix = textWidths(pattern.match(/"([^"]+)"/)?.[1] ?? "")[0];
  return Math.min(255, Math.max(19, integer + group + places + suffix + (pct ? 2 : 0) + 5));
}

// For wide exhibits, repeat identifying columns on each printed page. Keep a scenario and its
// difference together, and begin the long source fields on their own page.
function printPlan(widths: number[], height: number, repeatCols: number, comparison?: Comparison): ExcelLayout["print"] {
  const width = widths.reduce((n, w) => n + w, 0);
  const landscape = width > 100;
  const paper = width > 182 ? 8 : 9; // A3 / A4
  const fitHeight = height <= (paper === 8 || !landscape ? 920 : 650) ? 1 : 0;
  const breaks: number[] = [];
  if (width > 265) {
    const repeated = widths.slice(0, repeatCols).reduce((n, w) => n + w, 0);
    let current = repeated;
    for (let c = repeatCols; c < widths.length;) {
      const pair = comparison && c >= 5 && c < comparison.meta;
      const block = widths[c] + (pair ? widths[c + 1] : 0);
      if (current > repeated && (current + block > 265 || c === comparison?.meta)) {
        breaks.push(c);
        current = repeated;
      }
      current += block;
      c += pair ? 2 : 1;
    }
  }
  return { paper, landscape, fitHeight, breaks };
}

/** Only mutate the throwaway SheetJS workbook. Print ranges exclude trailing, format-only cells. */
export function prepareExcel(workbook: XLSX.WorkBook, sheets: Worksheet[], report?: Comparison): ExcelLayout[] {
  const names: XLSX.DefinedName[] = [];
  workbook.Workbook = { ...workbook.Workbook, Names: names };
  return workbook.SheetNames.map((name, index) => {
    const ws = workbook.Sheets[name], source = sheets[index], comparison = source ? undefined : report;
    const end = XLSX.utils.decode_range(ws["!ref"]!).e;
    const { bottom, right } = source ? used(source) : { bottom: end.r, right: end.c };
    const freezeRows = source?.freezeRows ?? (comparison?.headers.length === 1 ? comparison.headers[0] + 1 : 1);
    const freezeCols = source?.freezeCols ?? 2;
    const widths = Array.from({ length: end.c + 1 }, (_, c) =>
      ws["!cols"]?.[c]?.width ?? Math.max(11, Math.ceil((source?.widths[c] ?? 112) / 6.5) + 1));
    const heights = Array.from({ length: end.r + 1 }, (_, r) =>
      ws["!rows"]?.[r]?.hpt ?? Math.max(r ? 22 : 28, Math.ceil((source?.heights[r] ?? 0) * 0.8)));
    const formats = new Map<string, Format>();
    const wrapping: { r: number; c: number; lines: number[] }[] = [];
    for (const key of Object.keys(ws)) {
      if (key.startsWith("!")) continue;
      const p = parseAddress(key);
      if (!p) continue;
      const { r, c } = p, item = ws[key] as XLSX.CellObject;
      if (item.c) item.c.hidden = true;
      const format = comparison ? comparisonFormat(comparison, r, c, ws["A" + (r + 1)]?.v === "假设输入") :
        source?.cells[key]?.format;
      if (format) formats.set(key, format);
      if (item.t === "n" || (item.f && item.v === "" && format?.number && format.number !== "text")) {
        widths[c] = Math.max(widths[c], numberWidth(item));
      } else if (item.t === "s" && item.v) {
        const lines = textWidths(String(item.v), format?.bold);
        if (!comparison) {
          const limit = c === 0 ? 48 : r === 0 ? 38 : 54;
          widths[c] = Math.max(widths[c], Math.min(limit, Math.max(...lines) + 4));
        }
        wrapping.push({ r, c, lines });
      }
    }
    const merged = new Map(ws["!merges"]?.map(({ s, e }) =>
      [s.r + ":" + s.c, widths.slice(s.c, e.c + 1).reduce((n, w) => n + w, 0)]));
    for (const { r, c, lines } of wrapping) {
      const capacity = Math.max(4, ((merged.get(r + ":" + c) ?? widths[c]) - 4) * 0.92);
      const count = lines.reduce((n, w) => n + Math.max(1, Math.ceil(w / capacity)), 0);
      heights[r] = Math.max(heights[r], Math.min(409, count * 17 + 6));
    }
    ws["!cols"] = widths.map(width => ({ width }));
    ws["!rows"] = heights.map(hpt => ({ hpt }));
    ws["!margins"] = { left: 0.3, right: 0.3, top: 0.38, bottom: 0.5, header: 0.17, footer: 0.23 };

    const scope = quoteSheet(name);
    names.push({ Name: "_xlnm.Print_Area", Sheet: index, Ref: scope + "$A$1:$" + columnName(right) + "$" + (bottom + 1) });
    let repeatRows = Math.min(freezeRows, bottom, comparison ? 6 : 3);
    while (repeatRows && heights.slice(0, repeatRows).reduce((n, h) => n + h, 0) > 310) repeatRows--;
    let repeatCols = comparison ? 5 : Math.min(freezeCols, right, 3);
    while (!comparison && repeatCols && widths.slice(0, repeatCols).reduce((n, w) => n + w, 0) > 90) repeatCols--;
    const titles: string[] = [];
    if (repeatCols) titles.push(scope + "$A:$" + columnName(repeatCols - 1));
    if (repeatRows) titles.push(scope + "$1:$" + repeatRows);
    if (titles.length) names.push({ Name: "_xlnm.Print_Titles", Sheet: index, Ref: titles.join(",") });
    const height = heights.slice(0, bottom + 1).reduce((n, h) => n + h, 0);
    return { freezeRows, freezeCols, formats, print: printPlan(widths.slice(0, right + 1), height, repeatCols, comparison) };
  });
}
