import { uiText } from '../../../i18n/locale';
import type { Content, TableSeed, TableSource } from "../EditorBridge";
import {
  address, area, bounds, editReference, LIMIT, offsetReference, parseAddress, parseRange, points,
  rangeName, region, shiftIndex, valid, type Bounds, type DimensionEdit, type Point, type Region,
} from "./addresses";
import { calculate, isFormula, plain, summaryValue, type Calculation } from "./calculation";
import { rewriteFormula } from "./formulas";
import type { Cell, Format, Plot, Worksheet, Workbook } from "./types";

export const defaultWidth = 112, defaultHeight = 29;
export function uid(): string {
  return Array.from(crypto.getRandomValues(new Uint32Array(3)), n => n.toString(36)).join("-");
}

export function cleanName(raw: string): string {
  return raw.trim().replace(/[\u0000-\u001f\\/*?:\[\]]/g, " ").replace(/^'+|'+$/g, "").slice(0, 31).trim().replace(/'+$/, "");
}

export function uniqueName(sheets: Worksheet[], title: string): string {
  const name = cleanName(title) || uiText("工作表");
  const names = new Set(sheets.map(s => s.name.toUpperCase()));
  let n = 1, result = name;
  while (names.has(result.toUpperCase())) {
    const suffix = " (" + (++n) + ")";
    result = name.slice(0, 31 - suffix.length) + suffix;
  }
  return result;
}

export function newSheet(name: string, id = uid()): Worksheet {
  return { id, name, rows: 80, cols: 20, cells: {}, widths: {}, heights: {}, freezeRows: 0, freezeCols: 0, charts: [], scenarios: [] };
}

export function activeSheet(book: Workbook) {
  return book.sheets.find(s => s.id === book.active) ?? book.sheets[0];
}

export function withSheet(book: Workbook, sheet: Worksheet): Workbook {
  return { ...book, sheets: book.sheets.map(s => s.id === sheet.id ? sheet : s) };
}

export function appendSheets(book: Workbook, extra: Worksheet[]): Workbook {
  if (!extra.length) return book;
  if (extra.length + book.sheets.length > LIMIT.sheets) throw new Error((uiText("一个工作簿最多容纳") + " ") + LIMIT.sheets + (" " + uiText("张工作表")));
  return { ...book, sheets: [...book.sheets, ...extra], active: extra[0].id };
}

export function validateBook(book: Workbook) {
  const count = book.sheets.reduce((sum, sheet) => sum + Object.keys(sheet.cells).length, 0);
  if (count > LIMIT.cells) throw new Error(uiText("整个工作簿最多保存 60,000 个有内容或格式的单元格"));
  if (new TextEncoder().encode(JSON.stringify(book)).byteLength > LIMIT.bytes - 8192) {
    throw new Error(uiText("工作簿连同原件已超过 16 MiB，请精简内容或新建工作簿"));
  }
}

export function used(sheet: Worksheet): Bounds {
  const result = { top: 0, left: 0, bottom: 0, right: 0 };
  for (const [key, cell] of Object.entries(sheet.cells)) {
    const p = parseAddress(key);
    if (!p || (!cell.raw && !cell.source)) continue;
    result.bottom = Math.max(result.bottom, p.r);
    result.right = Math.max(result.right, p.c);
  }
  return result;
}

export function expand(sheet: Worksheet, r: number, c: number): Worksheet {
  if (!valid({ r, c })) throw new Error(uiText("工作表最多 5,000 行、256 列"));
  return { ...sheet, rows: Math.max(sheet.rows, r + 1), cols: Math.max(sheet.cols, c + 1) };
}

function seedValue(seed: TableSeed, key: string, value: string | number | null, format?: Format): Cell {
  const source = seed.sourceCells?.[key] ?? (seed.originId || (!seed.sourceCells && seed.sources?.length === 1) ? seed.sources?.[0] : undefined);
  const raw = String(value ?? "");
  if (raw.length > LIMIT.text) throw new Error(uiText("数据中存在超过 32,767 个字符的单元格"));
  return { raw, kind: "source", original: value, sourceAddress: key, source, format: inferFormat(raw, format) };
}

function upstream(seed: TableSeed): Worksheet["upstream"] {
  return seed.originId ? { id: seed.originId, revision: seed.originRevision, sheetId: seed.sheetId } : undefined;
}

/** Older saved project links carried an entry ID and digest only on their first source. */
export function refreshMatches(sheet: Worksheet, seed: TableSeed): boolean {
  if (!sheet.seedTitle) return false;
  const head = sheet.sources?.[0];
  const legacy = / · v\d+$/.test(head?.title ?? "") ? /^(.+) · [0-9a-f]{12}$/i.exec(head?.ref ?? "")?.[1] : undefined;
  const id = sheet.upstream?.id ?? legacy;
  if (id || seed.originId) {
    if (id !== seed.originId) return false;
    if (sheet.upstream?.sheetId) return sheet.upstream.sheetId === seed.sheetId;
  }
  return sheet.seedTitle === seed.title;
}

export function fromSeed(seed: TableSeed, name: string, id = uid()): Worksheet {
  const rows = seed.rows.length, cols = seed.rows.reduce((max, row) => Math.max(max, row.length), 0);
  if (rows > LIMIT.rows || cols > LIMIT.cols) throw new Error(uiText("来源表超过 5,000 行或 256 列，请先缩小范围"));
  const sheet = expand(newSheet(name, id), Math.max(0, rows - 1), Math.max(0, cols - 1));
  sheet.seedTitle = seed.title;
  sheet.upstream = upstream(seed);
  sheet.sources = seed.sources;
  sheet.freezeRows = rows > 1 ? 1 : 0;
  sheet.freezeCols = cols > 1 ? 1 : 0;
  sheet.widths[0] = 195;
  let count = 0;
  seed.rows.forEach((row, r) => row.forEach((value, c) => {
    const key = address({ r, c });
    if ((value === null || value === "") && !seed.sourceCells?.[key]) return;
    if (++count > LIMIT.cells) throw new Error(uiText("来源表超过 60,000 个单元格"));
    const format = r === 0 ? { bold: true, fill: "#e9f2f9", color: "#264c67" } : undefined;
    sheet.cells[key] = seedValue(seed, key, value, format);
    if (r === 0 && c > 0 && typeof value === "string" && value.length > 10) sheet.widths[c] = Math.min(240, 12 * value.length + 18);
  }));
  return sheet;
}

/** Seed addresses stay tied to the upstream revision, even after local insertions or deletions. */
export function refreshSeed(sheet: Worksheet, seed: TableSeed) {
  if (!refreshMatches(sheet, seed)) throw new Error(uiText("来源工作簿或工作表不匹配，请另建工作表核对"));
  if (seed.originRevision !== undefined && sheet.upstream?.revision !== undefined && seed.originRevision < sheet.upstream.revision) {
    throw new Error(uiText("选中的是较早版本，可导入新工作表进行对照"));
  }
  const cells = { ...sheet.cells };
  const originals = new Map(Object.values(cells).filter(c => c.sourceAddress).map(c => [c.sourceAddress, c.original]));
  let edited = 0, conflicts = 0;
  const changes: { key: string; before: string; after: string; source?: TableSource }[] = [];
  const incompatible = (a?: string, b?: string) => (a ?? "") !== (b ?? "");
  for (const [key, cell] of Object.entries(cells)) {
    if (!cell.sourceAddress) continue;
    if (cell.kind !== "source") { edited++; continue; }
    const p = parseAddress(cell.sourceAddress)!;
    const value = seed.rows[p.r]?.[p.c];
    const rowLabel = originals.get(address({ r: p.r, c: 0 }));
    const period = originals.get(address({ r: 0, c: p.c }));
    if (value === undefined || (typeof rowLabel === "string" && rowLabel !== seed.rows[p.r]?.[0]) ||
      (typeof period === "string" && period !== seed.rows[0]?.[p.c])) { conflicts++; continue; }
    const next = seedValue(seed, cell.sourceAddress, value, cell.format);
    if (incompatible(cell.source?.period, next.source?.period) || incompatible(cell.source?.unit, next.source?.unit) ||
        (!!cell.source && !next.source) || (cell.original !== null && value === null)) { conflicts++; continue; }
    if (cell.original !== value || JSON.stringify(next.source) !== JSON.stringify(cell.source)) {
      cells[key] = { ...next, note: cell.note };
      changes.push({ key, before: cell.raw, after: next.raw, source: next.source });
    }
  }
  const all = [...(seed.sources ?? []), ...(sheet.sources ?? [])];
  const nextSheet = { ...sheet, cells, sources: deduplicate(all), seedTitle: seed.title, upstream: upstream(seed) };
  return { sheet: nextSheet, changed: changes.length, changes, edited, conflicts };
}

export function loadBook(data: Content): Workbook {
  if (data.format === "finsight.sheet.v1" && Array.isArray(data.sheets) && data.sheets.length > 0) {
    const book = data as Workbook;
    if (book.sheets.length > LIMIT.sheets || book.sheets.some(s => !s?.name || !s.cells || !s.widths || !s.heights ||
      !Number.isInteger(s.rows) || !Number.isInteger(s.cols) || !valid({ r: s.rows - 1, c: s.cols - 1 }) ||
      !Array.isArray(s.charts) || !Array.isArray(s.scenarios))) throw new Error(uiText("工作簿结构不完整，请查看历史版本"));
    return book;
  }
  const seed = data.seed as TableSeed | undefined;
  if (Object.keys(data).length && !Array.isArray(seed?.rows)) throw new Error(uiText("此工作簿版本暂不支持编辑，请保留原件"));
  const sheet = seed ? fromSeed(seed, uniqueName([], seed.title), "s1") : newSheet("工作表 1", "s1");
  return { format: "finsight.sheet.v1", active: sheet.id, sheets: [sheet] };
}

function deduplicate(items: TableSource[]) {
  return [...new Map(items.map(item => [JSON.stringify(item), item])).values()];
}

function summarize(sheet: Worksheet, calc: Calculation): TableSeed {
  const { bottom, right } = used(sheet);
  const sourceCells: Record<string, TableSource> = {};
  const sources = new Set<TableSource>(sheet.sources);
  const rows: TableSeed["rows"] = [];
  for (let r = 0; r <= bottom; r++) {
    const row: TableSeed["rows"][number] = [];
    for (let c = 0; c <= right; c++) {
      const key = address({ r, c }), cell = sheet.cells[key];
      row.push(cell?.kind === "source" && cell.original !== undefined ? cell.original : cell ? summaryValue(calc.get(sheet, key)) : null);
      if (cell?.source && cell.kind === "source") {
        sourceCells[key] = cell.source;
        sources.add(cell.source);
      }
      if (isFormula(cell)) {
        for (const dep of calc.leaves(sheet, key)) {
          const input = dep.sheet.cells[dep.key];
          if (input?.source && input.kind === "source") sources.add(input.source);
        }
      }
    }
    rows.push(row);
  }
  return { title: sheet.name, sheetId: sheet.id, rows, sources: deduplicate([...sources]), sourceCells };
}

export function summarizeSheet(data: Content): TableSeed {
  const book = loadBook(data);
  return summarize(activeSheet(book), calculate(book));
}

export function summarizeSheets(data: Content): TableSeed[] {
  const book = loadBook(data), calc = calculate(book);
  return book.sheets.map(sheet => summarize(sheet, calc));
}

export function appendTable(data: Content, seed: TableSeed): Content {
  const book = loadBook(data);
  const next = appendSheets(book, [fromSeed(seed, uniqueName(book.sheets, seed.title))]);
  validateBook(next);
  return next;
}

function inferFormat(raw: string, format?: Format): Format | undefined {
  const percent = /^[+-]?[\d,]*(?:\.(\d+))?[%％]$/.exec(raw.trim());
  if (!percent || (format?.number && format.number !== "general")) return format;
  return { ...format, number: "percent", decimals: Math.max(1, Math.min(12, percent[1]?.length ?? 0)) };
}

export function editedCell(old: Cell | undefined, raw: string, kind: "input" | "ai" = "input"): Cell {
  if (raw.length > LIMIT.text) throw new Error(uiText("每个单元格最多输入 32,767 个字符"));
  if (old && old.raw === raw) return old;
  const format = inferFormat(raw, old?.format);
  const formula = raw.startsWith("=") && format?.number !== "text";
  return { ...old, raw, kind: formula && kind === "input" ? "formula" : kind, literal: undefined, format };
}

export function editRange(sheet: Worksheet, box: Bounds, update: (cell: Cell | undefined, p: Point) => Cell | undefined) {
  if (area(box) > LIMIT.cells) throw new Error(uiText("一次最多编辑 60,000 个单元格"));
  const cells = { ...sheet.cells };
  for (const p of points(box)) {
    const key = address(p), next = update(sheet.cells[key], p);
    if (!next || (!next.raw && !next.format && !next.source && !next.sourceAddress && !next.note)) delete cells[key];
    else cells[key] = next;
  }
  return { ...expand(sheet, box.bottom, box.right), cells };
}

export function shiftFormula(raw: string, p: Point, origin: Point) {
  return rewriteFormula(raw, ref => offsetReference(ref, { r: p.r - origin.r, c: p.c - origin.c }));
}

export function writeRange(sheet: Worksheet, selected: Region, raw: string, kind: "input" | "ai" = "input") {
  return editRange(sheet, bounds(selected), (old, p) => editedCell(old, raw.startsWith("=") ? shiftFormula(raw, p, selected.anchor) : raw, kind));
}

export function changeStyle(sheet: Worksheet, selected: Region, patch: Format) {
  return editRange(sheet, bounds(selected), cell => ({
    ...(cell ?? { raw: "", kind: "input" }), format: { ...cell?.format, ...patch },
  }));
}

export function copiedCell(source: Cell | undefined, target: Cell | undefined, from: Point, to: Point) {
  if (!source) return editedCell(target, "");
  const raw = isFormula(source) ? shiftFormula(source.raw, to, from) : source.raw;
  const next = editedCell(target, raw);
  // A pasted value is a local copy. It must not become a refresh target of the original sheet.
  return { ...next, format: source.format, literal: source.literal || (source.kind === "source" && raw.startsWith("=")) || undefined };
}

function updateReferences(sheet: Worksheet, rewrite: (raw: string) => string) {
  const cells = { ...sheet.cells };
  for (const [key, cell] of Object.entries(cells)) {
    if (isFormula(cell)) cells[key] = { ...cell, raw: rewrite(cell.raw) };
  }
  return { ...sheet, cells };
}

export function changeSheetName(book: Workbook, sheet: Worksheet, raw?: string): Workbook {
  const name = raw === undefined ? undefined : cleanName(raw);
  if (raw !== undefined && (!name || name !== raw.trim())) throw new Error(uiText("名称需为 1 至 31 个字符，不能含有 [ ] \\ / * ? : 等符号"));
  const other = book.sheets.filter(s => s.id !== sheet.id);
  if (name === undefined && !other.length) throw new Error(uiText("请至少保留一张工作表"));
  if (name && other.some(s => s.name.toUpperCase() === name.toUpperCase())) throw new Error(uiText("名称已存在，请换一个名称"));
  const sheets = (name ? book.sheets : other).map(s => {
    const changed = updateReferences(s, raw => rewriteFormula(raw, ref =>
      ref.sheet?.toUpperCase() !== sheet.name.toUpperCase() ? ref : name ? { ...ref, sheet: name } : undefined));
    return name && s.id === sheet.id ? { ...changed, name } : changed;
  });
  return { ...book, active: name ? book.active : other[0].id, sheets };
}

export function editStructure(book: Workbook, sheet: Worksheet, edit: DimensionEdit): Workbook {
  const { axis, count, remove, index } = edit;
  const total = axis === "r" ? sheet.rows : sheet.cols;
  const newSize = total + (remove ? -count : count);
  if (count <= 0 || index < 0 || index > total || (remove && index + count > total)) throw new Error(uiText("行列范围有误"));
  if (newSize < 1) throw new Error(uiText("请至少保留一行一列"));
  if (newSize > (axis === "r" ? LIMIT.rows : LIMIT.cols)) throw new Error(uiText("工作表最多 5,000 行、256 列"));
  const cells: Record<string, Cell> = {};
  for (const [key, cell] of Object.entries(sheet.cells)) {
    const p = parseAddress(key)!;
    const next = shiftIndex(p[axis], edit);
    if (next !== undefined) cells[address({ ...p, [axis]: next })] = cell;
  }
  const sizes: Record<number, number> = {};
  for (const [position, size] of Object.entries(axis === "r" ? sheet.heights : sheet.widths)) {
    const next = shiftIndex(Number(position), edit);
    if (next !== undefined) sizes[next] = size;
  }
  function shiftedRange(range: string) {
    const old = parseRange(range);
    const ref = old && editReference({ start: old.anchor, end: old.focus }, edit);
    return ref ? rangeName({ anchor: ref.start, focus: ref.end ?? ref.start }) : "#REF!";
  }
  const charts = sheet.charts.map(chart => {
    const series: Plot["series"] = {};
    for (const [i, style] of Object.entries(chart.series)) {
      const next = edit.axis === (chart.layout === "columns" ? "c" : "r") ? shiftIndex(Number(i), edit) : Number(i);
      if (next !== undefined) series[next] = style;
    }
    return { ...chart, range: shiftedRange(chart.range), series };
  });
  const scenarios = sheet.scenarios.map(s => ({
    ...s, inputs: s.inputs.map(a => ({ ...a, cell: shiftedRange(a.cell) })), outputs: s.outputs.map(shiftedRange),
  }));
  const dimension = axis === "r" ? { rows: newSize, heights: sizes, freezeRows: Math.min(sheet.freezeRows, newSize - 1) }
    : { cols: newSize, widths: sizes, freezeCols: Math.min(sheet.freezeCols, newSize - 1) };
  const updated = { ...sheet, ...dimension, cells, charts, scenarios };
  const sheets = book.sheets.map(s => updateReferences(s.id === sheet.id ? updated : s, raw => rewriteFormula(raw, ref => {
    const affected = ref.sheet ? ref.sheet.toUpperCase() === sheet.name.toUpperCase() : s.id === sheet.id;
    return affected ? editReference(ref, edit) : ref;
  })));
  return { ...book, sheets };
}

export function rangeText(sheet: Worksheet, selected: Region, calc: Calculation, formulas: boolean) {
  const box = bounds(selected);
  if (area(box) > LIMIT.cells) throw new Error(uiText("请缩小选区至 60,000 个单元格以内"));
  const lines: string[] = [];
  for (let r = box.top; r <= box.bottom; r++) {
    const row: string[] = [];
    for (let c = box.left; c <= box.right; c++) {
      const key = address({ r, c }), value = calc.get(sheet, key);
      const text = formulas ? sheet.cells[key]?.raw ?? "" : plain(value);
      const safe = !formulas && typeof value === "string" && /^\s*[=+\-@]/.test(text) ? "'" + text : text;
      row.push(/[\t\r\n"]/.test(safe) ? '"' + safe.replaceAll('"', '""') + '"' : safe);
    }
    lines.push(row.join("\t"));
  }
  return lines.join("\n");
}

export { parseClipboard } from "./clipboard";

export function paste(sheet: Worksheet, selected: Region, rows: string[][], kind: "input" | "ai" = "input",
  internal?: { sheet: Worksheet; box: Bounds }) {
  const target = bounds(selected);
  const height = internal ? internal.box.bottom - internal.box.top + 1 : rows.length;
  const width = internal ? internal.box.right - internal.box.left + 1 : rows.reduce((n, line) => Math.max(n, line.length), 0);
  if (!height || !width) throw new Error(uiText("没有可粘贴的内容"));
  if (kind === "ai" && (height !== target.bottom - target.top + 1 || rows.some(row => row.length !== target.right - target.left + 1))) {
    throw new Error(uiText("建议的行列数与原选区不同。请让助手按原尺寸返回制表符分隔的内容"));
  }
  const repeat = (target.bottom - target.top + 1) % height === 0 && (target.right - target.left + 1) % width === 0;
  const box = repeat ? target : { ...target, bottom: target.top + height - 1, right: target.left + width - 1 };
  const updated = editRange(sheet, box, (old, p) => {
    const r = (p.r - box.top) % height, c = (p.c - box.left) % width;
    if (!internal) return editedCell(old, rows[r][c] ?? "", kind);
    const from = { r: internal.box.top + r, c: internal.box.left + c };
    return copiedCell(internal.sheet.cells[address(from)], old, from, p);
  });
  return { sheet: updated, selected: region(box) };
}
