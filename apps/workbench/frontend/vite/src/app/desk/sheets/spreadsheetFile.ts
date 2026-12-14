import Decimal from "decimal.js";
import * as XLSX from "@e965/xlsx";
import { Unzip, UnzipInflate, zipSync } from "fflate";
import { address, LIMIT, parseAddress, valid } from "./addresses";
import { calculate, isFormula, plain } from "./calculation";
import { formatExcel } from "./excelArchive";
import { prepareDrawing } from "./excelDrawing";
import { prepareExcel } from "./excelLayout";
import { excelFormula, FormulaError, parseFormula, rewriteFormula } from "./formulas";
import { scenarioFile, type ScenarioDelivery } from "./scenarioFile";
import { appendSheets, expand, newSheet, uid, uniqueName, used, validateBook } from "./workbook";
import type { Cell, Format, Workbook, Worksheet } from "./types";

const MiB = 1024 * 1024;
const unsupported = (text: string) => new Error(text + "，请先在 Excel 另存普通可见的 .xlsx 副本");
export const fileSize = 5 * MiB;

function base64(data: Uint8Array) {
  const chunks: string[] = [];
  for (let start = 0; start < data.byteLength; start += 8192) {
    chunks.push(String.fromCharCode(...data.subarray(start, start + 8192)));
  }
  return btoa(chunks.join(""));
}

/** Bound actual inflated output, then give SheetJS a new archive built from the inspected entries. */
function inspect(data: Uint8Array, warnings: Set<string>) {
  if (data.byteLength > fileSize) throw new Error("原文件超过 5 MiB，请精简后重试");
  if (data[0] !== 80 || data[1] !== 75) throw unsupported("文件已加密或并非 XLSX");
  const files: Record<string, Uint8Array> = Object.create(null);
  const names = new Set<string>(), decoder = new TextDecoder("utf-8", { fatal: true });
  let total = 0, open = 0, cellCount = 0;
  const zip = new Unzip(entry => {
    const name = entry.name, lower = name.toLowerCase();
    if (names.has(lower) || name.includes("\\") || name.startsWith("/") || name.split("/").some(p => p === ".." || p === "__proto__")) {
      throw unsupported("压缩包路径异常");
    }
    names.add(lower);
    if (names.size > 512 || (entry.originalSize ?? 0) > 16 * MiB) throw unsupported("工作簿内部文件过多或过大");
    if (/\.(?:bin|exe|js|vbs|cmd)$|(?:^|\/)(?:activex|embeddings|externallinks|queries|querytables|macrosheets|oleobjects|connections\.xml)(?:\/|$)/i.test(lower)) {
      throw unsupported("工作簿含宏、外部数据或嵌入对象");
    }
    if (lower.startsWith("xl/charts/") || lower.startsWith("xl/drawings/drawing") || lower.startsWith("xl/media/")) {
      warnings.add("原有图表、图片与绘图对象只保留在原件中");
    }
    if (/^xl\/(?:pivot|slicer|tables\/|comments)/.test(lower)) warnings.add("数据透视表、批注和表对象仅导入已有值");
    let size = 0;
    const chunks: Uint8Array[] = [];
    open++;
    entry.ondata = (error, chunk, done) => {
      if (error) throw error;
      size += chunk.byteLength;
      total += chunk.byteLength;
      if (size > 16 * MiB || total > 32 * MiB) throw unsupported("解包后超过安全上限");
      if (chunk.length) chunks.push(chunk);
      if (!done) return;
      open--;
      if (!/\.(?:xml|rels)$/i.test(name)) return;
      const file = new Uint8Array(size);
      let offset = 0;
      for (const c of chunks) { file.set(c, offset); offset += c.length; }
      const text = decoder.decode(file);
      // Ordinary XLSX files can declare a default MIME type for .bin without including one.
      if (/<!DOCTYPE|<!ENTITY|\0|<(?:\w+:)?(?:Override|Relationship)\b[^>]*(?:macroEnabled|vbaProject)/i.test(text)) {
        throw unsupported("内部文件使用宏或不受支持的 XML");
      }
      if (lower.endsWith(".rels") && /TargetMode\s*=\s*['"]External['"]/i.test(text)) {
        throw unsupported("文件含外部链接或连接");
      }
      if (lower === "xl/workbook.xml" && /<(?:\w+:)?sheet\b[^>]*\bstate\s*=\s*['"](?:hidden|veryHidden)['"]/i.test(text)) {
        throw unsupported("文件含隐藏工作表");
      }
      if (lower.startsWith("xl/worksheets/")) {
        if (/<(?:\w+:)?(?:col|row)\b[^>]*\bhidden\s*=\s*['"](?:1|true)['"]/i.test(text)) throw unsupported("文件含隐藏行列");
        if (/<(?:\w+:)?(?:sheetProtection|protectedRanges)\b/i.test(text)) throw unsupported("文件含受保护的工作表");
        if (/<(?:\w+:)?(?:dataValidations|conditionalFormatting|autoFilter|mergeCells)\b/i.test(text)) {
          warnings.add("合并区域、筛选、条件格式和数据验证不会进入编辑副本");
        }
        for (const tag of text.matchAll(/<(?:\w+:)?c\b[^>]*>/gi)) {
          if (++cellCount > LIMIT.cells) throw unsupported("工作簿超过 60,000 个单元格");
          const key = /\br\s*=\s*['"]([^'"]+)['"]/.exec(tag[0])?.[1];
          if (key && !parseAddress(key)) throw unsupported("工作表超过 5,000 行或 256 列");
        }
        for (const col of text.matchAll(/<(?:\w+:)?col\b[^>]*\bmax\s*=\s*['"](\d+)['"]/gi)) {
          if (Number(col[1]) > 16384) throw unsupported("工作表列数异常");
        }
      }
      files[name] = file;
    };
    entry.start();
  });
  zip.register(UnzipInflate);
  for (let i = 0; i < data.length; i += 4096) {
    zip.push(data.subarray(i, i + 4096), i + 4096 >= data.length);
  }
  if (open || !files["[Content_Types].xml"] || !files["xl/workbook.xml"]) throw unsupported("工作簿结构不完整");
  return zipSync(files, { level: 0 });
}

function numberFormat(format?: string | number): Format | undefined {
  if (!format || typeof format !== "string" || format === "General") return;
  const first = format.split(";")[0];
  if (!/[#0]/.test(first)) return;
  const places = Math.min(12, first.match(/\.(0+|#+)/)?.[1].length ?? 0);
  return { number: first.includes("%") ? "percent" : format.includes("(") ? "accounting" : "number", decimals: places };
}

function readCell(cell: XLSX.CellObject, names: Map<string, string>, warnings: Set<string>): Cell {
  const format = numberFormat(cell.z);
  if (cell.f) {
    const raw = rewriteFormula("=" + cell.f, ref => {
      if (!ref.sheet) return ref;
      const target = names.get(ref.sheet.toUpperCase());
      return target ? { ...ref, sheet: target } : undefined;
    });
    if (cell.F || cell.D) {
      warnings.add("数组公式仅作为文本保留，需要回原件重算");
      return { kind: "import", raw, literal: true };
    }
    try { parseFormula(raw); } catch {
      warnings.add("存在未支持的公式。保留原式并标记计算错误，导出时会转成文本");
    }
    return { kind: "import", raw, format };
  }
  if (cell.t === "d" || (typeof cell.z === "string" && XLSX.SSF.is_date(cell.z))) {
    warnings.add("日期和时间保留为原显示文本");
    return { kind: "import", raw: cell.w ?? String(cell.v ?? ""), literal: true };
  }
  if (cell.t === "e") {
    warnings.add("原有错误值按原显示文本保留");
    return { kind: "import", raw: cell.w ?? "#VALUE!", literal: true };
  }
  if (cell.t === "b") return { kind: "import", raw: cell.v ? "TRUE" : "FALSE", literal: true };
  return { kind: "import", raw: String(cell.v ?? ""), literal: cell.t !== "n" || undefined, format };
}

export function importFile(book: Workbook, name: string, data: Uint8Array) {
  if (!/\.xlsx$/i.test(name)) throw unsupported("仅支持 .xlsx 文件");
  const warnings = new Set<string>(["导入数值、文字、常用公式和部分数值格式。版式和其他 Excel 功能保留在原件中"]);
  const safe = inspect(data, warnings);
  const original = XLSX.read(safe, {
    type: "array", cellFormula: true, cellNF: true, cellHTML: false, cellStyles: true, cellText: true, dense: false,
  });
  if (!original.SheetNames.length || original.SheetNames.length + book.sheets.length > LIMIT.sheets) {
    throw new Error("请选择有效工作簿。合计最多 24 张工作表");
  }
  const fileId = uid(), names = new Map<string, string>(), sheets: Worksheet[] = [];
  for (const [i, title] of original.SheetNames.entries()) {
    if (original.Workbook?.Sheets?.[i]?.Hidden) throw unsupported("工作簿含隐藏工作表");
    const unique = uniqueName([...book.sheets, ...sheets], title);
    names.set(title.toUpperCase(), unique);
    sheets.push(newSheet(unique));
  }
  for (const [i, title] of original.SheetNames.entries()) {
    const source = original.Sheets[title];
    if (!source) throw unsupported("存在无法识别的工作表");
    const end = XLSX.utils.decode_range(source["!ref"] || "A1").e;
    if (!valid(end)) throw unsupported("工作表超过 5,000 行或 256 列");
    const sheet = expand(sheets[i], end.r, end.c);
    sheet.fileId = fileId;
    sheet.sources = [{ title: name, ref: title }];
    (source["!cols"] ?? []).forEach((col, c) => {
      if (col?.hidden) throw unsupported("工作簿含隐藏列");
      if (col?.wpx && c < LIMIT.cols) sheet.widths[c] = Math.min(480, Math.max(52, Math.round(col.wpx)));
    });
    (source["!rows"] ?? []).forEach((row, r) => {
      if (row?.hidden) throw unsupported("工作簿含隐藏行");
      if (row?.hpx && r < LIMIT.rows) sheet.heights[r] = Math.min(150, Math.max(23, Math.round(row.hpx)));
    });
    for (const [key, raw] of Object.entries(source)) {
      if (key.startsWith("!") || raw.t === "z") continue;
      if (!parseAddress(key)) throw unsupported("工作表包含不支持的地址");
      const cell = readCell(raw, names, warnings);
      if (cell.raw.length > LIMIT.text) throw unsupported("单元格文字过长");
      sheet.cells[key] = cell;
    }
    sheets[i] = sheet;
  }
  const file = { id: fileId, name, base64: base64(data), warnings: [...warnings] };
  const next = { ...appendSheets(book, sheets), originals: [...(book.originals ?? []), file] };
  validateBook(next);
  return { book: next, warnings: file.warnings, names: sheets.map(s => s.name) };
}

function exportFormat(style?: Format) {
  if (!style?.number || style.number === "general") return;
  if (style.number === "text") return "@";
  const places = style.decimals ?? (style.number === "percent" ? 1 : 2);
  const fraction = places ? "." + "0".repeat(places) : "";
  if (style.number === "percent") return "0" + fraction + "%";
  const n = "#,##0" + fraction;
  return style.number === "accounting" ? n + ";(" + n + ');"-"' : n;
}

function groupedAmount(key: string, cell: Cell, value: number) {
  // A table-level currency can also be attached to a date or ID in the row/column labels.
  if (cell.format?.number || /^(?:A\d+|[A-Z]+1)$/.test(key) ||
      !/(?:USD|EUR|GBP|JPY|CNY|RMB|HKD|元|英镑|人民币)/i.test(cell.source?.unit ?? "")) return;
  if (Number.isInteger(value)) return "#,##0";
  const places = new Decimal(value).decimalPlaces();
  return places > 12 ? undefined : "#,##0." + "0".repeat(Math.max(places, 2));
}

export function exportFile(book: Workbook, request?: ScenarioDelivery) {
  const delivery = request && scenarioFile(book, request);
  const model = delivery?.model ?? book;
  const calc = calculate(model), workbook = XLSX.utils.book_new();
  let asText = delivery?.asText ?? 0;
  for (const sheet of model.sheets) {
    const ws: XLSX.WorkSheet = {};
    const extent = used(sheet);
    for (const [key, cell] of Object.entries(sheet.cells)) {
      if (!cell.raw) {
        if (!cell.note && !cell.source && !Object.keys(cell.format ?? {}).length) continue;
        const p = parseAddress(key)!;
        extent.bottom = Math.max(extent.bottom, p.r);
        extent.right = Math.max(extent.right, p.c);
      }
      const value = calc.get(sheet, key), formula = isFormula(cell);
      let item: XLSX.CellObject;
      if (!cell.raw) {
        // Keep formatted input areas empty. An empty string would change COUNTA and Excel editing.
        item = { t: "z", z: exportFormat(cell.format) ?? "General" };
      } else if (value instanceof FormulaError || (Decimal.isDecimal(value) && !formula && value.sd() > 15)) {
        item = { t: "s", v: cell.raw };
        asText++;
      } else {
        item = Decimal.isDecimal(value) ? { t: "n", v: value.toNumber() } :
          typeof value === "boolean" ? { t: "b", v: value } : { t: "s", v: plain(value) };
        if (formula) {
          const safe = excelFormula(parseFormula(cell.raw));
          if (safe.length <= 8192) item.f = safe;
          else { item = { t: "s", v: cell.raw }; asText++; }
        }
        item.z = exportFormat(cell.format) ?? (item.t === "n" && !formula ? groupedAmount(key, cell, item.v as number) : undefined);
      }
      const src = cell.source;
      const comment = [cell.note, src && [cell.kind === "source" ? "来源" : "原始来源，数值已改写", src.title, src.period, src.unit, src.ref, src.url].filter(Boolean).join(" · ")].filter(Boolean).join("\n");
      if (comment) item.c = [{ a: "FinSight", t: comment }];
      ws[key] = item;
    }
    ws["!ref"] = "A1:" + address({ r: extent.bottom, c: extent.right });
    XLSX.utils.book_append_sheet(workbook, ws, sheet.name);
  }
  if (delivery) XLSX.utils.book_append_sheet(workbook, delivery.comparison, delivery.name);
  const layouts = prepareExcel(workbook, model.sheets, delivery?.layout);
  const drawing = prepareDrawing(workbook, model.sheets, calc, layouts);
  const buffer = formatExcel(XLSX.write(workbook, { type: "array", bookType: "xlsx", compression: false }), layouts, drawing);
  return { buffer, asText, chartCount: drawing.charts.length, chartSheet: drawing.name, skipped: drawing.skipped,
    comparison: delivery?.name, applied: delivery?.applied };
}
