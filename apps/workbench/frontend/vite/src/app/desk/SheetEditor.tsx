import { uiText } from '../../i18n/locale';
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import Decimal from "decimal.js";
import {
  Calculator, ChartColumn, ChartLine, ChevronDown, Database, FileSpreadsheet, GitCompareArrows, Info,
  Plus, Redo2, Sparkles, Undo2,
} from "lucide-react";
import type { EditorProps } from "./EditorBridge";
import {
  address, area, bounds, equal, parseAddress, points, region, single,
  type Bounds, type Region,
} from "./sheets/addresses";
import { ModelCheck } from "./sheets/ModelCheck";
import { BudgetDialog, ScenarioDialog } from "./sheets/AnalysisDialogs";
import { display } from "./sheets/calculation";
import { ChartDesigner, ChartPanel } from "./sheets/ChartPanel";
import { plotDraft } from "./sheets/charts";
import { FormatBar, SheetDialog, StructureDialog } from "./sheets/Controls";
import { CellDetails, FileDialog, FunctionDialog, origin, TableDialog } from "./sheets/DataDialogs";
import { Dialog, errorText } from "./sheets/Dialog";
import { useEditorState } from "./sheets/editorState";
import { FormulaError, Fx } from "./sheets/formulas";
import { Grid, type GridActions } from "./sheets/Grid";
import type { Plot, Workbook, Worksheet } from "./sheets/types";
import {
  appendSheets, changeStyle, copiedCell, editRange, expand, loadBook, newSheet, parseClipboard, paste,
  rangeText, uid, uniqueName, withSheet, writeRange,
} from "./sheets/workbook";
import "./sheets/sheets.css";

export { appendTable, summarizeSheet, summarizeSheets } from "./sheets/workbook";

type Modal = "check" | "files" | "sources" | "budget" | "scenario" | "structure" | "sheet" | "functions" | "details" | "deleteChart" | Plot;
type Clip = { sheet: Worksheet; box: Bounds; token: string };
const clipType = "application/x-finsight-grid";

export default function SheetEditor(props: EditorProps) {
  const result = useMemo(() => {
    try { return { book: loadBook(props.data) }; }
    catch (error) { return { error: errorText(error) }; }
  }, [props.data]);
  if (!result.book) return <div className="fsx-root"><p className="fsx-error" role="alert">{result.error}</p></div>;
  return <Editor {...props} key={props.project + "/" + props.id} initial={result.book} />;
}

function Editor(props: EditorProps & { initial: Workbook }) {
  const { readOnly = false, onNotify: notify } = props;
  const { book, sheet, selected, calc, selection, reset, select, activate, commit, undo, canUndo, canRedo } = useEditorState(props, props.initial);
  const [modal, show] = useState<Modal>();
  const [visibleChart, pick] = useState<string>();
  const [split, divide] = useState(50);
  const [side, orient] = useState(false);
  const layout = useRef<HTMLDivElement>(null), grid = useRef<GridActions>(null);
  const clipboard = useRef<Clip | null>(null);
  const tab = useRef<HTMLButtonElement>(null);
  const key = address(selected.anchor), cell = sheet.cells[key], current = calc.get(sheet, key);
  const chart = visibleChart === "" ? undefined : sheet.charts.find(c => c.id === visibleChart) ?? sheet.charts.at(-1);
  const close = () => show(undefined);
  const focus = () => grid.current?.focus();

  useEffect(() => { show(undefined); pick(undefined); clipboard.current = null; }, [reset]);
  useEffect(() => { if (readOnly) close(); }, [readOnly]);
  useLayoutEffect(() => {
    const el = layout.current!;
    const observer = new ResizeObserver(() => orient(el.clientWidth >= 940 || (el.clientWidth >= 730 && el.clientHeight < 370)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const currentTab = tab.current, strip = currentTab?.parentElement;
    if (!currentTab || !strip) return;
    if (currentTab.offsetLeft < strip.scrollLeft) strip.scrollLeft = currentTab.offsetLeft;
    else if (currentTab.offsetLeft + currentTab.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = currentTab.offsetLeft + currentTab.offsetWidth - strip.clientWidth;
    }
  }, [sheet.id]);

  function allowed(action: () => void) {
    try { action(); } catch (error) { notify(errorText(error)); }
  }
  function update(next: Worksheet, selection?: Region) { return commit(withSheet(book, next), selection); }
  function accept(next: Workbook, selection?: Region) {
    if (!commit(next, selection)) return false;
    close();
    if (next.active !== book.active) pick(undefined);
    return true;
  }
  function add(next: Worksheet) {
    try { return accept(appendSheets(book, [next]), next.budget ? single({ r: 3, c: 2 }) : single()); }
    catch (error) { notify(errorText(error)); return false; }
  }
  function activateSheet(id: string, target = single()) {
    if (sheet.id !== id) pick(undefined);
    close(); activate(id, target); focus();
  }
  function undoStep(redo: boolean) { undo(redo); pick(undefined); focus(); }
  function createChart() { show(plotDraft(sheet, selected, calc)); }
  function saveChart(next: Plot) {
    const editing = sheet.charts.some(c => c.id === next.id);
    const charts = editing ? sheet.charts.map(c => c.id === next.id ? next : c) : [...sheet.charts, next];
    if (update({ ...sheet, charts })) { pick(next.id); close(); }
  }
  function copy(event?: React.ClipboardEvent) {
    event?.preventDefault();
    allowed(() => {
      const text = rangeText(sheet, selected, calc, false), token = uid();
      clipboard.current = { sheet, box: bounds(selected), token };
      if (event) {
        event.clipboardData.setData("text/plain", text);
        event.clipboardData.setData(clipType, token);
      } else {
        if (!navigator.clipboard?.writeText) { notify(uiText("请在选区内按 Ctrl+C 复制")); focus(); return; }
        navigator.clipboard.writeText(text).then(() => notify(uiText("已复制选区数值")), () => notify(uiText("浏览器未允许复制，请按 Ctrl+C")));
        focus();
      }
    });
  }
  function pasteEvent(event: React.ClipboardEvent) {
    event.preventDefault();
    allowed(() => {
      const text = event.clipboardData.getData("text/plain");
      const clip = clipboard.current;
      const internal = clip && event.clipboardData.getData(clipType) === clip.token ? clip : undefined;
      if (!text && !internal) { notify(uiText("剪贴板中没有可粘贴的表格文本")); return; }
      const result = paste(sheet, selected, internal ? [] : parseClipboard(text), "input", internal);
      update(result.sheet, result.selected);
      focus();
    });
  }
  function fill(target: Bounds) {
    const box = bounds(selected);
    const next = editRange(sheet, target, (old, p) => {
      if (p.r <= box.bottom && p.c <= box.right) return old;
      const from = { r: box.top + (p.r - box.top) % (box.bottom - box.top + 1), c: box.left + (p.c - box.left) % (box.right - box.left + 1) };
      return copiedCell(sheet.cells[address(from)], old, from, p);
    });
    update(next, region(target));
  }
  function freeze(rows: number, cols: number) {
    const node = layout.current?.querySelector(".fsx-viewport");
    const size = (n: number, values: Record<number, number>, fallback: number) =>
      Array.from({ length: n }, (_, i) => values[i] ?? fallback).reduce((sum, value) => sum + value, 0);
    if (node && (size(rows, sheet.heights, 29) > node.clientHeight - 77 || size(cols, sheet.widths, 112) > node.clientWidth - 138)) {
      notify(uiText("冻结区域会遮住可编辑范围，请选择更靠左上的单元格")); return;
    }
    update({ ...sheet, freezeRows: rows, freezeCols: cols });
  }
  function dragDivider(e: React.PointerEvent<HTMLDivElement>) {
    if (!e.currentTarget.hasPointerCapture(e.pointerId) || !layout.current) return;
    const rect = layout.current.getBoundingClientRect();
    const ratio = side ? (e.clientX - rect.left) / rect.width : (e.clientY - rect.top) / rect.height;
    divide(Math.max(25, Math.min(72, Math.round(ratio * 100))));
  }
  const stats = useMemo(() => {
    const box = bounds(selected);
    if (area(box) < 2 || area(box) > 60000) return "";
    let total = new Fx(0), count = 0, errors = 0, percentages = 0;
    const units = new Set<string>();
    for (const p of points(box)) {
      const key = address(p), value = calc.get(sheet, key);
      if (value instanceof FormulaError) errors++;
      if (!Decimal.isDecimal(value)) continue;
      const cell = sheet.cells[key];
      if (cell?.format?.number === "percent") percentages++;
      else if (cell?.kind === "source" && cell.source?.unit) units.add(cell.source.unit);
      total = total.plus(value);
      count++;
    }
    const mixed = units.size > 1 || (percentages > 0 && percentages !== count);
    const summary = mixed ? uiText("单位混合") : count && percentages ? (uiText("平均") + " ") + display(total.div(count), { number: "percent" })
      : count ? (uiText("求和") + " ") + display(total) + (" " + uiText("平均") + " ") + display(total.div(count).toSignificantDigits(9)) : "";
    return uiText("数值 {0}",count) + (errors ? "　" + uiText("错误 {0}",errors) : "") + (summary ? "　" + summary : "");
  }, [sheet, calc, selected]);
  const context = current instanceof FormulaError ? current.message :
    cell?.note || (cell?.source ? [cell.source.title, cell.source.period, cell.source.unit, cell.source.ref].filter(Boolean).join(" · ") :
      !cell?.raw && equal(selected.anchor, selected.focus) ? uiText("直接输入或粘贴数据，双击编辑已有内容") : "");

  return <section className="fsx-root" aria-label={uiText("电子表格")}>
    <div className="fsx-toolbar" role="toolbar" aria-label={uiText("工作簿")}>
      {!readOnly && <>
        <button type="button" aria-label={uiText("撤销")} title={uiText("撤销 (Ctrl+Z)")} disabled={!canUndo} onClick={() => undoStep(false)}><Undo2 size={15} /></button>
        <button type="button" aria-label={uiText("重做")} title={uiText("重做 (Ctrl+Y)")} disabled={!canRedo} onClick={() => undoStep(true)}><Redo2 size={15} /></button>
        <span className="fsx-rule" />
        <button type="button" onClick={() => show("sources")} title={uiText("从项目表格导入或刷新")}><Database size={15} />{uiText("项目数据")}</button>
        <button type="button" onClick={() => show("budget")}><Calculator size={15} />{uiText("预算模板")}</button>
      </>}
      <button type="button" onClick={() => show("scenario")} title={uiText("调整假设，比较方案和敏感性")}><GitCompareArrows size={15} />{uiText("敏感性")}</button>
      <button type="button" onClick={() => show("check")}><ChartLine size={15}/>{uiText("模型检验")}</button>
      {!readOnly && <button type="button" onClick={createChart} title={uiText("基于当前选区建立图表")}><ChartColumn size={15} />{uiText("创建图表")}</button>}
      {!!sheet.charts.length && <button type="button" aria-pressed={!!chart} title={chart ? uiText("收起图表") : uiText("展开图表")}
        onClick={() => pick(chart ? "" : undefined)}><ChartLine size={15} />{uiText("图表") + " "}{sheet.charts.length}</button>}
      <span className="fsx-spacer" />
      <button type="button" className="fsx-ask" onClick={() => {
        if (!selection) notify(uiText("请缩小选区到 400 格、18,000 个字符以内再交给助手"));
        else props.onAsk(selection);
      }} title={uiText("将当前选区交给助手")}><Sparkles size={15} />{uiText("问助手")}</button>
      <button type="button" onClick={() => show("files")} title={uiText("导入、导出 XLSX 或下载原件")}><FileSpreadsheet size={15} />Excel</button>
    </div>
    {!readOnly && <FormatBar sheet={sheet} selected={selected} copy={() => copy()} more={() => show("structure")} freeze={freeze}
      apply={format => allowed(() => { update(changeStyle(sheet, selected, format)); focus(); })}
      clear={() => allowed(() => { update(editRange(sheet, bounds(selected), old => old && { ...old, format: undefined })); focus(); })} />}
    <div className={"fsx-layout" + (side ? " is-side" : "")} ref={layout}>
      <div className="fsx-sheet" style={{ flex: chart ? "0 0 " + split + "%" : "1 1 100%" }}>
        <Grid key={sheet.id + ":" + reset} ref={grid} sheet={sheet} selected={selected} readOnly={readOnly} calc={calc}
          onSelect={select} onWrite={(sel, raw) => allowed(() => update(writeRange(sheet, sel, raw)))}
          onGrow={(r, c) => update(expand(sheet, r, c))}
          onResize={(axis, index, size) => {
            const name = axis === "c" ? "widths" : "heights";
            update({ ...sheet, [name]: { ...sheet[name], [index]: size } });
          }}
          onMenu={() => show(readOnly ? "details" : "structure")} onFunction={() => show("functions")}
          onCopy={copy} onPaste={pasteEvent} onFill={target => allowed(() => fill(target))}
          onUndo={undoStep} notify={notify} />
      </div>
      {chart && <>
        <div className="fsx-divider" role="separator" tabIndex={0} aria-label={uiText("调整表格和图表比例")}
          aria-orientation={side ? "vertical" : "horizontal"} aria-valuenow={split} aria-valuemin={25} aria-valuemax={72}
          onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault(); }}
          onPointerMove={dragDivider} onDoubleClick={() => divide(50)}
          onKeyDown={e => {
            if (!["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
            e.preventDefault(); divide(Math.max(25, Math.min(72, split + (["ArrowUp", "ArrowLeft"].includes(e.key) ? -3 : 3))));
          }} />
        <ChartPanel sheet={sheet} calc={calc} chart={chart} readOnly={readOnly} pick={pick} create={createChart}
          edit={() => show(chart)} remove={() => show("deleteChart")} close={() => pick("")} onFigure={props.onFigure} notify={notify} />
      </>}
    </div>
    <div className="fsx-status">
      <button type="button" onClick={() => show("details")} title={uiText("查看来源、原值和公式引用")} aria-label={uiText("查看单元格详情")}>
        <Info size={13} />{key} · {origin(cell)}
      </button>
      <span className={current instanceof FormulaError ? "fsx-error" : ""} title={context}>{context}</span>
      {stats && <strong title={stats}>{stats}</strong>}
    </div>
    <div className="fsx-tabs">
      {!readOnly && <button type="button" aria-label={uiText("新增工作表")} title={uiText("新增工作表")} onClick={() => add(newSheet(uniqueName(book.sheets, "工作表 " + (book.sheets.length + 1))))}><Plus size={16} /></button>}
      <div role="tablist" aria-label={uiText("工作表")}>
        {book.sheets.map(item => <button type="button" role="tab" key={item.id} aria-selected={item.id === sheet.id}
          ref={item.id === sheet.id ? tab : undefined} title={item.name} onClick={() => activateSheet(item.id)}
          onDoubleClick={() => { if (!readOnly) show("sheet"); }}>{item.name}</button>)}
      </div>
      {!readOnly && <button type="button" aria-label={uiText("管理工作表")} title={uiText("重命名、排序、复制或删除工作表")} onClick={() => show("sheet")}><ChevronDown size={16} /></button>}
      <span className="fsx-spacer" />
      <small>{sheet.rows}{" " + uiText("行 ×") + " "}{sheet.cols}{" " + uiText("列")}</small>
    </div>
    {modal === "functions" && <FunctionDialog readOnly={readOnly} close={close} insert={text => { close(); grid.current?.edit(text, text.length - 1); }} />}
    {modal === "details" && <CellDetails sheet={sheet} current={key} calc={calc} readOnly={readOnly} close={close}
      jump={(target, key) => activateSheet(target.id, single(parseAddress(key)!))}
      restore={() => accept(withSheet(book, { ...sheet, cells: { ...sheet.cells, [key]: {
        ...cell, raw: String(cell.original ?? ""), kind: "source", literal: undefined,
      } } }))} />}
    {modal === "sources" && <TableDialog tables={props.tables} book={book} sheet={sheet} add={add}
      refresh={next => accept(withSheet(book, next))} close={close} />}
    {modal === "files" && <FileDialog book={book} title={props.title} readOnly={readOnly} close={close} adopt={accept} />}
    {modal === "structure" && <StructureDialog sheet={sheet} book={book} selected={selected} close={close} apply={next => {
      const updated = next.sheets.find(s => s.id === next.active)!;
      accept(next, single({ r: Math.min(updated.rows - 1, selected.anchor.r), c: Math.min(updated.cols - 1, selected.anchor.c) }));
    }} />}
    {modal === "sheet" && <SheetDialog sheet={sheet} book={book} close={close} apply={accept} />}
    {modal === "budget" && <BudgetDialog sheet={sheet} book={book} calc={calc} current={key} create={add} close={close} />}
    {modal === "check" && <ModelCheck sheet={sheet} book={book} calc={calc} readOnly={readOnly} add={add} ask={props.onAsk} close={close}/>}
    {modal === "scenario" && <ScenarioDialog sheet={sheet} book={book} calc={calc} readOnly={readOnly} current={key} update={update} close={close} />}
    {typeof modal === "object" && <ChartDesigner sheet={sheet} calc={calc} selected={selected} chart={modal} save={saveChart} close={close} />}
    {modal === "deleteChart" && chart && <Dialog title={uiText("删除图表")} close={close}>
      <div className="fsx-body"><p>{uiText("将删除「")}{chart.title || uiText("未命名图表")}{uiText("」。原始数据和已存入图库的快照会保留。")}</p></div>
      <div className="fsx-actions">
        <button type="button" onClick={close}>{uiText("取消")}</button>
        <button type="button" className="fsx-danger" onClick={() => {
          accept(withSheet(book, { ...sheet, charts: sheet.charts.filter(c => c.id !== chart.id) })); pick(undefined);
        }}>{uiText("确认删除")}</button>
      </div>
    </Dialog>}
  </section>;
}
