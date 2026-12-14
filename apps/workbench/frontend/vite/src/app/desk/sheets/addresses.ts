/** A1 is a wire address. Row/column indices are zero based inside the editor. */
export type Point = { r: number; c: number };
export type Region = { anchor: Point; focus: Point };
export type Bounds = { top: number; left: number; bottom: number; right: number };
export type Address = Point & { rowLock?: boolean; colLock?: boolean };
export type Reference = { sheet?: string; start: Address; end?: Address };
export type DimensionEdit = { axis: "r" | "c"; index: number; count: number; remove: boolean };

export const LIMIT = { rows: 5000, cols: 256, cells: 60000, sheets: 24, text: 32767, bytes: 16 * 1024 * 1024 };
export const first = { r: 0, c: 0 };

export function columnName(c: number): string {
  let result = "";
  for (let n = c + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    result = String.fromCharCode(65 + (n - 1) % 26) + result;
  }
  return result;
}

export function address({ r, c, rowLock, colLock }: Address): string {
  return (colLock ? "$" : "") + columnName(c) + (rowLock ? "$" : "") + (r + 1);
}

export function valid(p: Point): boolean {
  return p.r >= 0 && p.r < LIMIT.rows && p.c >= 0 && p.c < LIMIT.cols;
}

export function parseAddress(raw: string): Address | undefined {
  const m = /^(\$?)([A-Z]{1,3})(\$?)([1-9]\d{0,6})$/i.exec(raw.trim());
  if (!m) return;
  let c = 0;
  for (const char of m[2].toUpperCase()) c = c * 26 + char.charCodeAt(0) - 64;
  const p: Address = { r: Number(m[4]) - 1, c: c - 1 };
  if (m[1]) p.colLock = true;
  if (m[3]) p.rowLock = true;
  return valid(p) ? p : undefined;
}

export function single(p: Point = first): Region {
  return { anchor: p, focus: p };
}

export function bounds({ anchor: a, focus: b }: Region): Bounds {
  return {
    top: Math.min(a.r, b.r), left: Math.min(a.c, b.c),
    bottom: Math.max(a.r, b.r), right: Math.max(a.c, b.c),
  };
}

export function region({ top, left, bottom, right }: Bounds): Region {
  return { anchor: { r: top, c: left }, focus: { r: bottom, c: right } };
}

export function rangeName(selection: Region): string {
  const { anchor, focus } = region(bounds(selection));
  return equal(anchor, focus) ? address(anchor) : address(anchor) + ":" + address(focus);
}

export function parseRange(raw: string): Region | undefined {
  const parts = raw.toUpperCase().replace(/\$/g, "").split(":");
  if (parts.length > 2) return;
  const anchor = parseAddress(parts[0]), focus = parts.length === 1 ? anchor : parseAddress(parts[1]);
  return anchor && focus ? { anchor, focus } : undefined;
}

export function equal(a: Point, b: Point): boolean {
  return a.r === b.r && a.c === b.c;
}

export function area(box: Bounds): number {
  return (box.right - box.left + 1) * (box.bottom - box.top + 1);
}

export function* points(box: Bounds): Generator<Point> {
  for (let r = box.top; r <= box.bottom; r++) {
    for (let c = box.left; c <= box.right; c++) yield { r, c };
  }
}

export function quoteSheet(name: string): string {
  return "'" + name.replaceAll("'", "''") + "'!";
}

export function refName(ref: Reference): string {
  const head = ref.sheet !== undefined ? quoteSheet(ref.sheet) : "";
  return head + address(ref.start) + (ref.end ? ":" + address(ref.end) : "");
}

export function offsetReference(ref: Reference, delta: Point): Reference | undefined {
  const move = (p: Address) => ({
    ...p, r: p.r + (p.rowLock ? 0 : delta.r), c: p.c + (p.colLock ? 0 : delta.c),
  });
  const start = move(ref.start), end = ref.end && move(ref.end);
  if (!valid(start) || (end && !valid(end))) return;
  return { ...ref, start, end };
}

export function shiftIndex(value: number, edit: DimensionEdit): number | undefined {
  if (value < edit.index) return value;
  if (!edit.remove) return value + edit.count;
  if (value >= edit.index + edit.count) return value - edit.count;
}

/** Structural edits move absolute references too. Deleting part of a range shrinks it. */
export function editReference(ref: Reference, edit: DimensionEdit): Reference | undefined {
  const { axis, index, remove } = edit;
  const a = ref.start[axis], b = ref.end?.[axis] ?? a;
  let low = shiftIndex(Math.min(a, b), edit), high = shiftIndex(Math.max(a, b), edit);
  if (low === undefined && high === undefined) return;
  if (remove) {
    low ??= index;
    high ??= index - 1;
  }
  const start = { ...ref.start, [axis]: a <= b ? low : high };
  const end = ref.end && { ...ref.end, [axis]: a <= b ? high : low };
  if (!valid(start) || (end && !valid(end))) return;
  return { ...ref, start, end };
}
