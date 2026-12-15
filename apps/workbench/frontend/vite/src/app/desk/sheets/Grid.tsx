import { uiText } from '../../../i18n/locale';
import React, { forwardRef, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from "react";
import Decimal from "decimal.js";
import { Check, FunctionSquare, X } from "lucide-react";
import {
  address, bounds, columnName, equal, LIMIT, parseRange, rangeName, region, single,
  type Bounds, type Point, type Region,
} from "./addresses";
import { display, isFormula, type Calculation } from "./calculation";
import { FormulaError } from "./formulas";
import { defaultHeight, defaultWidth, used } from "./workbook";
import type { Worksheet } from "./types";

type Mode = "inline" | "bar";
type Draft = { mode: Mode; text: string };
type Props = {
  sheet: Worksheet;
  calc: Calculation;
  selected: Region;
  readOnly: boolean;
  onSelect: (selection: Region) => void;
  onWrite: (selection: Region, raw: string) => void;
  onResize: (axis: "r" | "c", index: number, size: number) => void;
  onGrow: (r: number, c: number) => void;
  onCopy: (event: React.ClipboardEvent) => void;
  onPaste: (event: React.ClipboardEvent) => void;
  onFill: (target: Bounds) => void;
  onFunction: () => void;
  onMenu: (p: Point) => void;
  onUndo: (redo: boolean) => void;
  notify: (message: string) => void;
};
export type GridActions = { focus: () => void; edit: (text: string, caret?: number) => void };

const rowLabel = 46, colLabel = 27;
function offsets(n: number, sizes: Record<number, number>, standard: number) {
  const result = [0];
  for (let i = 0; i < n; i++) result.push(result[i] + (sizes[i] ?? standard));
  return result;
}

function locate(starts: number[], position: number) {
  let low = 0, high = starts.length - 2;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (starts[mid] > position) high = mid - 1; else low = mid;
  }
  return low;
}

type Track = { index: number; size: number; key: string };
/** Include the edited cell even when scrolling, so a virtual window cannot blur an in-progress entry. */
function tracks(starts: number[], frozen: number, active: number, offset: number, size: number) {
  const begin = Math.max(frozen, locate(starts, offset) - 2);
  const end = Math.min(starts.length - 2, locate(starts, offset + size) + 2);
  const list: Track[] = [];
  function add(i: number) { list.push({ index: i, size: starts[i + 1] - starts[i], key: String(i) }); }
  function gap(a: number, b: number) {
    if (a >= b) return;
    if (active >= a && active < b) {
      gap(a, active);
      add(active);
      gap(active + 1, b);
    } else list.push({ index: -1, size: starts[b] - starts[a], key: "gap" + a });
  }
  for (let i = 0; i < frozen; i++) add(i);
  gap(frozen, begin);
  for (let i = begin; i <= end; i++) add(i);
  gap(Math.max(end + 1, frozen), starts.length - 1);
  return list;
}

function contained(box: Bounds, r: number, c: number) {
  return r >= box.top && r <= box.bottom && c >= box.left && c <= box.right;
}

function frozenCount(wanted: number, starts: number[], available: number) {
  let n = Math.max(0, Math.min(wanted, starts.length - 2));
  while (n && starts[n] > available) n--;
  return n;
}

export const Grid = forwardRef<GridActions, Props>(function Grid({
  sheet, calc, selected, readOnly, onSelect, onWrite, onResize, onGrow, onCopy, onPaste,
  onFill, onFunction, onMenu, onUndo, notify,
}, ref) {
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null), bar = useRef<HTMLInputElement>(null);
  const pending = useRef<Draft | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [pointerBox, setPointerBox] = useState<Bounds>();
  const [sizing, setSizing] = useState<{ axis: "r" | "c"; index: number; size: number }>();
  const [view, setView] = useState({ x: 0, y: 0, w: 800, h: 420 });
  const dragCleanup = useRef<() => void>(() => {});
  const box = bounds(selected), active = selected.anchor, key = address(active);
  const current = sheet.cells[key], raw = current?.raw ?? "";
  const xs = useMemo(() => offsets(sheet.cols, sizing?.axis === "c" ? { ...sheet.widths, [sizing.index]: sizing.size } : sheet.widths, defaultWidth), [sheet.cols, sheet.widths, sizing]);
  const ys = useMemo(() => offsets(sheet.rows, sizing?.axis === "r" ? { ...sheet.heights, [sizing.index]: sizing.size } : sheet.heights, defaultHeight), [sheet.rows, sheet.heights, sizing]);
  const frozenX = frozenCount(sheet.freezeCols, xs, view.w - rowLabel - 92);
  const frozenY = frozenCount(sheet.freezeRows, ys, view.h - colLabel - 50);
  const rows = tracks(ys, frozenY, active.r, view.y, view.h);
  const cols = tracks(xs, frozenX, active.c, view.x, view.w);

  function measure() {
    const el = scroller.current;
    if (el) setView({ x: el.scrollLeft, y: el.scrollTop, w: el.clientWidth, h: el.clientHeight });
  }
  useLayoutEffect(() => {
    const observer = new ResizeObserver(measure);
    if (scroller.current) observer.observe(scroller.current);
    measure();
    return () => { observer.disconnect(); dragCleanup.current(); };
  }, []);
  useLayoutEffect(() => {
    const { r, c } = selected.focus, el = scroller.current;
    const rowSelection = box.left === 0 && box.right === sheet.cols - 1;
    const columnSelection = box.top === 0 && box.bottom === sheet.rows - 1;
    if (!el || r >= sheet.rows || c >= sheet.cols) return;
    if (c >= frozenX && !rowSelection) {
      if (xs[c] < el.scrollLeft + xs[frozenX]) el.scrollLeft = xs[c] - xs[frozenX];
      else if (xs[c + 1] + rowLabel > el.scrollLeft + el.clientWidth) {
        el.scrollLeft = Math.min(xs[c] - xs[frozenX], xs[c + 1] + rowLabel - el.clientWidth);
      }
    }
    if (r >= frozenY && !columnSelection) {
      if (ys[r] < el.scrollTop + ys[frozenY]) el.scrollTop = ys[r] - ys[frozenY];
      else if (ys[r + 1] + colLabel > el.scrollTop + el.clientHeight) {
        el.scrollTop = Math.min(ys[r] - ys[frozenY], ys[r + 1] + colLabel - el.clientHeight);
      }
    }
  }, [selected.focus.r, selected.focus.c, sheet.id, frozenX, frozenY, view.w, view.h]);

  function focus() { requestAnimationFrame(() => input.current?.focus({ preventScroll: true })); }
  function update(next: Draft | null) { pending.current = next; setDraft(next); }
  function edit(text: string, mode: Mode = "inline", caret = text.length) {
    if (readOnly) return;
    update({ mode, text });
    requestAnimationFrame(() => {
      const el = mode === "bar" ? bar.current : input.current;
      el?.focus({ preventScroll: true });
      el?.setSelectionRange(caret, caret);
    });
  }
  useImperativeHandle(ref, () => ({ focus, edit: (text, caret) => edit(text, "bar", caret) }));
  function finish(save = true, fill = false) {
    const value = pending.current;
    update(null);
    if (value && save && !readOnly && (fill || raw !== value.text)) onWrite(fill ? selected : single(active), value.text);
  }
  function select(selection: Region) { onSelect(selection); focus(); }
  function move(dr: number, dc: number, extend: boolean, jump: boolean) {
    const start = extend ? selected.focus : active;
    const p = { ...start };
    const canMove = () => p.r + dr >= 0 && p.c + dc >= 0 && p.r + dr < sheet.rows && p.c + dc < sheet.cols;
    if (canMove()) {
      p.r += dr; p.c += dc;
      if (jump) {
        const filled = !!sheet.cells[address(p)]?.raw;
        while (canMove()) {
          const next = { r: p.r + dr, c: p.c + dc };
          if (filled && !sheet.cells[address(next)]?.raw) break;
          p.r = next.r; p.c = next.c;
          if (!filled && sheet.cells[address(next)]?.raw) break;
        }
      }
    }
    select({ anchor: extend ? active : p, focus: p });
  }
  function keyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    const mod = event.ctrlKey || event.metaKey;
    const name = event.key;
    if (name === "Escape") {
      event.preventDefault(); event.stopPropagation(); finish(false); focus(); return;
    }
    if (name === "Enter" || name === "Tab") {
      event.preventDefault(); event.stopPropagation();
      finish(true, mod);
      if (mod) { focus(); return; }
      const delta = event.shiftKey ? -1 : 1;
      move(name === "Enter" ? delta : 0, name === "Tab" ? delta : 0, false, false);
      return;
    }
    if (pending.current) return;
    if (mod && ["z", "y"].includes(name.toLowerCase())) {
      event.preventDefault(); event.stopPropagation();
      if (!readOnly) onUndo(event.shiftKey || name.toLowerCase() === "y");
      focus(); return;
    }
    if (mod && name.toLowerCase() === "a") { event.preventDefault(); select(region(used(sheet))); return; }
    if (name === "F2") { event.preventDefault(); edit(raw); return; }
    if (name === "Delete" || name === "Backspace") {
      event.preventDefault();
      if (!readOnly) onWrite(selected, "");
      return;
    }
    const arrows: Record<string, [number, number]> = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (Object.hasOwn(arrows, name)) {
      event.preventDefault(); move(...arrows[name], event.shiftKey, mod); return;
    }
    if (name === "Home" || name === "End" || name === "PageUp" || name === "PageDown") {
      event.preventDefault();
      const page = Math.max(1, Math.floor((view.h - colLabel) / defaultHeight));
      const end = used(sheet);
      const p = { ...active };
      if (name === "Home") { p.c = 0; if (mod) p.r = 0; }
      else if (name === "End") { p.c = end.right; if (mod) p.r = end.bottom; }
      else p.r = Math.max(0, Math.min(sheet.rows - 1, p.r + (name === "PageDown" ? page : -page)));
      select({ anchor: event.shiftKey ? active : p, focus: p });
    }
  }

  function track(onMove: (e: PointerEvent) => void, end: (save: boolean) => void) {
    dragCleanup.current();
    const release = () => { cleanup(); end(true); };
    const cancel = () => { cleanup(); end(false); };
    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", cancel);
      window.removeEventListener("blur", cancel);
      dragCleanup.current = () => {};
    };
    dragCleanup.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("blur", cancel);
  }
  function resize(event: React.PointerEvent, axis: "r" | "c", index: number, start: number) {
    if (readOnly) return;
    event.preventDefault(); event.stopPropagation();
    const position = axis === "c" ? event.clientX : event.clientY;
    let size = start;
    track(e => {
      const next = start + (axis === "c" ? e.clientX : e.clientY) - position;
      size = Math.round(axis === "c" ? Math.max(48, Math.min(640, next)) : Math.max(22, Math.min(180, next)));
      setSizing({ axis, index, size });
    }, save => {
      setSizing(undefined);
      if (save && size !== start) onResize(axis, index, size);
    });
  }
  function fitColumn(c: number) {
    const ctx = document.createElement("canvas").getContext("2d");
    if (!ctx || readOnly) return;
    ctx.font = "500 13px system-ui, Microsoft YaHei, sans-serif";
    let width = 62;
    for (let r = 0; r < sheet.rows; r++) {
      const key = address({ r, c }), cell = sheet.cells[key];
      if (cell) width = Math.max(width, ctx.measureText(display(calc.get(sheet, key), cell.format)).width + 27);
    }
    onResize("c", c, Math.min(640, Math.ceil(width)));
  }
  function hit(event: PointerEvent): Point {
    const el = scroller.current!, rect = el.getBoundingClientRect();
    const x = event.clientX - rect.left - rowLabel, y = event.clientY - rect.top - colLabel;
    const c = locate(xs, x + (x < xs[frozenX] ? 0 : el.scrollLeft));
    const r = locate(ys, y + (y < ys[frozenY] ? 0 : el.scrollTop));
    return { r, c };
  }
  function start(event: React.PointerEvent, p: Point, fill = false) {
    if (event.button !== 0) return;
    event.preventDefault(); event.stopPropagation();
    const d = pending.current, editor = d?.mode === "bar" ? bar.current : input.current;
    const at = editor?.selectionStart ?? 0;
    const text = d?.text ?? "", before = text.slice(0, at), after = text.slice(editor?.selectionEnd ?? at);
    const picking = !!d && text.startsWith("=") && /[=+\-*/&^(,<>:]\s*$/.test(before);
    const anchor = event.shiftKey && !picking ? active : p;
    if (!picking) finish();
    let nextBox: Bounds | undefined;
    function updatePointer(point: Point) {
      if (picking && d) {
        const chosen = { anchor: p, focus: point };
        const name = rangeName(chosen);
        setPointerBox(bounds(chosen));
        edit(before + name + after, d.mode, at + name.length);
      } else if (fill) {
        const dr = Math.max(0, point.r - box.bottom), dc = Math.max(0, point.c - box.right);
        nextBox = dr >= dc ? { ...box, bottom: box.bottom + dr } : { ...box, right: box.right + dc };
        setPointerBox(nextBox);
      } else onSelect({ anchor, focus: point });
    }
    updatePointer(p);
    if (!picking) focus();
    if (event.pointerType === "touch" && !fill) { setPointerBox(undefined); return; }
    track(e => updatePointer(hit(e)), save => {
      setPointerBox(undefined);
      if (save && fill && nextBox && (nextBox.bottom !== box.bottom || nextBox.right !== box.right)) onFill(nextBox);
    });
  }

  return <>
    <div className="fsx-formula">
      <input key={rangeName(selected)} aria-label={uiText("名称框")} title={uiText("输入 A1 或 A1:C8 并按 Enter 定位")} className="fsx-address"
        defaultValue={rangeName(selected)} onFocus={e => e.target.select()}
        onBlur={e => { e.currentTarget.value = rangeName(selected); }}
        onKeyDown={e => {
          if (e.key === "Escape") { e.currentTarget.value = rangeName(selected); focus(); }
          if (e.key !== "Enter") return;
          e.preventDefault();
          const target = parseRange(e.currentTarget.value);
          if (!target) { notify(uiText("请输入有效地址，如 B2 或 A1:C8")); return; }
          const b = bounds(target);
          if (b.bottom >= sheet.rows || b.right >= sheet.cols) {
            if (readOnly) { notify(uiText("只读版本的选区超出当前工作表")); return; }
            onGrow(b.bottom, b.right);
          }
          select(target);
        }} />
      <button type="button" aria-label={uiText("公式与函数")} title={uiText("公式与函数")} onClick={onFunction}><FunctionSquare size={16} /></button>
      <input ref={bar} aria-label={uiText("公式栏")} className="fsx-formula-input" placeholder={readOnly ? uiText("只读") : uiText("输入数值、文字或 =SUM(B2:B8)")} readOnly={readOnly}
        value={draft?.text ?? raw} maxLength={LIMIT.text}
        onFocus={() => { if (!readOnly) update({ mode: "bar", text: pending.current?.text ?? raw }); }}
        onChange={e => update({ mode: "bar", text: e.target.value })} onKeyDown={keyDown}
        onBlur={() => { if (pending.current?.mode === "bar") finish(); }} />
      {draft && <>
        <button type="button" aria-label={uiText("取消编辑")} title={uiText("取消编辑 (Esc)")} onMouseDown={e => e.preventDefault()} onClick={() => { finish(false); focus(); }}><X size={15} /></button>
        <button type="button" aria-label={uiText("确认输入")} title={uiText("确认输入 (Enter)")} onMouseDown={e => e.preventDefault()} onClick={() => { finish(); focus(); }}><Check size={15} /></button>
      </>}
    </div>
    <div className="fsx-viewport" ref={scroller} onScroll={measure}>
      <table className="fsx-grid" role="grid" aria-label={sheet.name} aria-rowcount={sheet.rows} aria-colcount={sheet.cols}
        aria-readonly={readOnly} style={{ width: xs[sheet.cols] + rowLabel }}>
        <colgroup><col style={{ width: rowLabel }} />{cols.map(col => <col key={col.key} style={{ width: col.size }} />)}</colgroup>
        <thead><tr style={{ height: colLabel }}>
          <th className="fsx-corner" title={uiText("选中已用范围")} onClick={() => select(region(used(sheet)))}><span /></th>
          {cols.map(({ index: c, size, key }) => c < 0 ? <th key={key} aria-hidden /> :
            <th key={c} scope="col" data-col={columnName(c)} className={c >= box.left && c <= box.right ? "is-selected" : ""}
              style={c < frozenX ? { left: xs[c] + rowLabel, zIndex: 8 } : undefined}
              onClick={() => select({ anchor: { c, r: 0 }, focus: { c, r: sheet.rows - 1 } })}>
              {columnName(c)}
              {!readOnly && <span className="fsx-resize-col" title={uiText("拖动调宽，双击适应内容")} onPointerDown={e => resize(e, "c", c, size)}
                onClick={e => e.stopPropagation()} onDoubleClick={() => fitColumn(c)} />}
            </th>)}
        </tr></thead>
        <tbody>
          {rows.map(({ index: r, size: height, key: rowKey }) => r < 0 ?
            <tr key={rowKey} aria-hidden style={{ height }}><td colSpan={cols.length + 1} /></tr> :
            <tr key={r} aria-rowindex={r + 1} style={{ height }}>
              <th scope="row" data-row={r + 1} className={r >= box.top && r <= box.bottom ? "is-selected" : ""}
                style={r < frozenY ? { top: ys[r] + colLabel, zIndex: 7 } : undefined}
                onClick={() => select({ anchor: { r, c: 0 }, focus: { r, c: sheet.cols - 1 } })}>
                {r + 1}
                {!readOnly && <span className="fsx-resize-row" title={uiText("拖动调整行高")} onPointerDown={e => resize(e, "r", r, height)} onClick={e => e.stopPropagation()} />}
              </th>
              {cols.map(({ index: c, key: colKey }) => {
                if (c < 0) return <td key={colKey} aria-hidden />;
                const p = { r, c }, label = address(p), cell = sheet.cells[label], style = cell?.format;
                const value = calc.get(sheet, label), error = value instanceof FormulaError;
                const text = display(value, style), chosen = contained(box, r, c), cursor = equal(active, p);
                const editing = cursor && draft?.mode === "inline";
                const locked = c < frozenX || r < frozenY;
                const className = [
                  chosen && "is-picked", cursor && "is-cursor", locked && "is-frozen",
                  c === frozenX - 1 && "is-last-col", r === frozenY - 1 && "is-last-row",
                  pointerBox && contained(pointerBox, r, c) && "is-target",
                  isFormula(cell) && "is-calculated", cell?.kind === "source" && cell.source && "is-linked",
                  error && "is-error", editing && "is-typing",
                ].filter(Boolean).join(" ");
                return <td key={c} role="gridcell" aria-colindex={c + 1} aria-label={label} data-address={label}
                  aria-selected={chosen} className={className} title={error ? value.message : [text, cell?.note].filter(Boolean).join("\n")}
                  style={{
                    left: c < frozenX ? xs[c] + rowLabel : undefined, top: r < frozenY ? ys[r] + colLabel : undefined,
                    zIndex: editing ? 10 : r < frozenY && c < frozenX ? 4 : locked ? 3 : undefined,
                    backgroundColor: style?.fill, color: style?.color, fontWeight: style?.bold ? 650 : undefined,
                    fontStyle: style?.italic ? "italic" : undefined,
                    textAlign: style?.align ?? (Decimal.isDecimal(value) ? "right" : "left"),
                  }}
                  onPointerDown={e => start(e, p)} onDoubleClick={() => edit(cell?.raw ?? "")}
                  onContextMenu={e => {
                    e.preventDefault();
                    if (!chosen) onSelect(single(p));
                    onMenu(p);
                  }}>
                  <div className="fsx-cell" style={{ height: height - 1, lineHeight: (height - 1) + "px" }}>{text}</div>
                  {cursor && <input ref={input} className="fsx-direct" aria-label={(uiText("编辑") + " ") + label} readOnly={readOnly}
                    maxLength={LIMIT.text} value={editing ? draft.text : ""} autoComplete="off" spellCheck={false}
                    onBlur={() => { if (pending.current?.mode === "inline") finish(); }}
                    onChange={e => update({ mode: "inline", text: e.target.value })} onKeyDown={keyDown}
                    onPointerDown={e => { if (editing) e.stopPropagation(); }}
                    onCopy={e => { if (!pending.current) onCopy(e); }}
                    onPaste={e => { if (!pending.current && !readOnly) onPaste(e); }} />}
                  {!readOnly && !draft && r === box.bottom && c === box.right &&
                    <span className="fsx-fill" title={uiText("向右或向下拖动填充公式")} onPointerDown={e => start(e, p, true)} />}
                </td>;
              })}
            </tr>)}
        </tbody>
      </table>
    </div>
  </>;
});
