import { uiText } from '../../../i18n/locale';
import React, { useState } from "react";
import {
  AlignCenter, AlignLeft, AlignRight, Bold, ChevronDown, Columns3, Copy, Eraser, Italic, PaintBucket,
  PanelTop, Plus, Rows3, Trash2, Type,
} from "lucide-react";
import { address, bounds, rangeName, type DimensionEdit, type Region } from "./addresses";
import { changeSheetName, editStructure, uid, uniqueName } from "./workbook";
import { Dialog, errorText } from "./Dialog";
import type { Format, Workbook, Worksheet } from "./types";

type Operation = { sheet: Worksheet; selected: Region };
export function FormatBar({ sheet, selected, apply, freeze, more, clear, copy }: Operation & {
  apply: (format: Format) => void; freeze: (rows: number, cols: number) => void;
  more: () => void; clear: () => void; copy: () => void;
}) {
  const style = sheet.cells[address(selected.anchor)]?.format;
  const decimals = style?.decimals ?? (style?.number === "percent" ? 1 : 2);
  const frozen = !!(sheet.freezeRows || sheet.freezeCols);
  function color(title: string, field: "color" | "fill", swatch: string) {
    const value = style?.[field] ?? swatch;
    return <label className="fsx-color" title={title}>
      {field === "color" ? <Type size={14} /> : <PaintBucket size={14} />}
      <span style={{ background: value }} />
      <input type="color" aria-label={title} value={value} onChange={e => apply({ [field]: e.target.value })} />
    </label>;
  }
  return <div className="fsx-format" role="toolbar" aria-label={uiText("格式和行列")}>
    <button type="button" aria-label={uiText("复制选区")} title={uiText("复制选区 (Ctrl+C)")} onClick={copy}><Copy size={14} /></button>
    <span className="fsx-rule" />
    <button type="button" aria-pressed={!!style?.bold} aria-label={uiText("加粗")} title={uiText("加粗")} onClick={() => apply({ bold: !style?.bold })}><Bold size={15} /></button>
    <button type="button" aria-pressed={!!style?.italic} aria-label={uiText("斜体")} title={uiText("斜体")} onClick={() => apply({ italic: !style?.italic })}><Italic size={15} /></button>
    {color("文字颜色", "color", "#263e55")}
    {color("填充颜色", "fill", "#e1eefe")}
    <span className="fsx-rule" />
    {([["left", uiText("左对齐"), AlignLeft], ["center", uiText("居中"), AlignCenter], ["right", uiText("右对齐"), AlignRight]] as const)
      .map(([align, title, Icon]) => <button type="button" key={align} aria-label={title} title={title}
        aria-pressed={style?.align === align} onClick={() => apply({ align: style?.align === align ? undefined : align })}><Icon size={14} /></button>)}
    <span className="fsx-rule" />
    <select aria-label={uiText("数值格式")} value={style?.number ?? "general"} onChange={e => apply({ number: e.target.value as Format["number"], decimals: undefined })}>
      <option value="general">{uiText("常规")}</option><option value="number">{uiText("数值")}</option><option value="percent">{uiText("百分比")}</option>
      <option value="accounting">{uiText("会计")}</option><option value="text">{uiText("文本")}</option>
    </select>
    <button type="button" aria-label={uiText("减少小数位")} title={uiText("减少小数位")} disabled={decimals === 0 || style?.number === "text"} onClick={() => apply({ decimals: decimals - 1 })}>.0−</button>
    <button type="button" aria-label={uiText("增加小数位")} title={uiText("增加小数位")} disabled={decimals >= 12 || style?.number === "text"} onClick={() => apply({ decimals: decimals + 1 })}>.0+</button>
    <button type="button" aria-label={uiText("清除格式")} title={uiText("清除格式，保留内容")} onClick={clear}><Eraser size={14} /></button>
    <span className="fsx-rule" />
    <label className={"fsx-freeze" + (frozen ? " is-on" : "")} title={frozen ? (uiText("冻结") + " ") + sheet.freezeRows + (" " + uiText("行、")) + sheet.freezeCols + (" " + uiText("列")) : uiText("冻结行列")}>
      <PanelTop size={14} />{uiText("冻结")}<ChevronDown size={12} />
      <select aria-label={uiText("冻结行列")} value="" onChange={e => {
        const choice = e.target.value;
        if (choice === "active") freeze(selected.anchor.r, selected.anchor.c);
        else freeze(choice === "first" || choice === "both" ? 1 : 0, choice === "left" || choice === "both" ? 1 : 0);
      }}>
        <option value="" disabled>{uiText("冻结行列")}</option>
        <option value="first">{uiText("冻结首行")}</option><option value="left">{uiText("冻结首列")}</option><option value="both">{uiText("冻结首行和首列")}</option>
        <option value="active" disabled={!selected.anchor.r && !selected.anchor.c}>{uiText("冻结到") + " "}{address(selected.anchor)}{" " + uiText("的上方和左侧")}</option>
        <option value="none">{uiText("取消冻结")}</option>
      </select>
    </label>
    <button type="button" aria-label={uiText("行列操作")} title={uiText("插入或删除行列")} onClick={more}><Columns3 size={14} />{uiText("行列")}</button>
  </div>;
}

export function StructureDialog({ sheet, book, selected, close, apply }: Operation & {
  book: Workbook; close: () => void; apply: (next: Workbook) => void;
}) {
  const box = bounds(selected);
  const [error, setError] = useState("");
  const [remove, setRemove] = useState<DimensionEdit>();
  function change(edit: DimensionEdit) {
    if (edit.remove && !remove) { setRemove(edit); return; }
    try { apply(editStructure(book, sheet, edit)); } catch (e) { setError(errorText(e)); setRemove(undefined); }
  }
  return <Dialog title={(uiText("行列操作 ·") + " ") + rangeName(selected)} close={close}>
    <div className="fsx-body">
      {(["r", "c"] as const).map(axis => {
        const isRow = axis === "r", name = isRow ? uiText("行") : uiText("列");
        const start = isRow ? box.top : box.left, end = isRow ? box.bottom : box.right;
        const count = end - start + 1;
        return <div key={axis}>
          <h4>{isRow ? <Rows3 size={15} /> : <Columns3 size={15} />}{uiText("选中") + " "}{count} {name}</h4>
          <div className="fsx-options">
            <button type="button" onClick={() => change({ axis, index: start, count, remove: false })}><Plus size={14} />{uiText("向")}{isRow ? uiText("上") : uiText("左")}{uiText("插入") + " "}{count} {name}</button>
            <button type="button" onClick={() => change({ axis, index: end + 1, count, remove: false })}><Plus size={14} />{uiText("向")}{isRow ? uiText("下") : uiText("右")}{uiText("插入") + " "}{count} {name}</button>
            <button type="button" className="fsx-danger" onClick={() => { setRemove({ axis, index: start, count, remove: true }); setError(""); }}><Trash2 size={14} />{uiText("删除") + " "}{count} {name}</button>
          </div>
        </div>;
      })}
      <p>{uiText("拖动列标题右侧或行号下沿可调整大小。双击列边界适应内容。")}</p>
      {remove && <p className="fsx-caution">{uiText("将删除选区覆盖的整")}{remove.axis === "r" ? uiText("行") : uiText("列")}{uiText("。引用的单元格如被完全删除，会显示 #REF!。")}</p>}
      {error && <p className="fsx-error" role="alert">{error}</p>}
    </div>
    {remove && <div className="fsx-actions">
      <button type="button" onClick={() => setRemove(undefined)}>{uiText("取消")}</button>
      <button type="button" className="fsx-danger" onClick={() => change(remove)}>{uiText("确认删除")}</button>
    </div>}
  </Dialog>;
}

export function SheetDialog({ sheet, book, close, apply }: {
  sheet: Worksheet; book: Workbook; close: () => void; apply: (next: Workbook) => void;
}) {
  const [name, setName] = useState(sheet.name);
  const [error, setError] = useState(""), [remove, setRemove] = useState(false);
  const index = book.sheets.indexOf(sheet);
  function move(step: number) {
    const sheets = [...book.sheets];
    sheets.splice(index, 1); sheets.splice(index + step, 0, sheet);
    apply({ ...book, sheets });
  }
  function rename(raw?: string) {
    try { apply(changeSheetName(book, sheet, raw)); } catch (e) { setError(errorText(e)); }
  }
  function copy() {
    const duplicate = { ...sheet, id: uid(), name: uniqueName(book.sheets, sheet.name),
      charts: sheet.charts.map(c => ({ ...c, id: uid() })), scenarios: sheet.scenarios.map(s => ({ ...s, id: uid() })) };
    const sheets = [...book.sheets];
    sheets.splice(index + 1, 0, duplicate);
    apply({ ...book, active: duplicate.id, sheets });
  }
  return <Dialog title={uiText("管理工作表")} close={close}>
    <div className="fsx-body">
      <label>{uiText("工作表名称")}<input maxLength={31} autoFocus value={name} onFocus={e => e.target.select()}
        onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) rename(name); }} /></label>
      <div className="fsx-options">
        <button type="button" disabled={!index} onClick={() => move(-1)}>{uiText("向左移动")}</button>
        <button type="button" disabled={index === book.sheets.length - 1} onClick={() => move(1)}>{uiText("向右移动")}</button>
        <button type="button" disabled={book.sheets.length >= 24} onClick={copy}><Copy size={14} />{uiText("复制工作表")}</button>
        <button type="button" disabled={book.sheets.length === 1} className="fsx-danger" onClick={() => setRemove(true)}><Trash2 size={14} />{uiText("删除")}</button>
      </div>
      {remove && <p className="fsx-caution">{uiText("将删除「")}{sheet.name}{uiText("」以及其中的图表和方案。其他工作表对它的引用将显示 #REF!。")}</p>}
      {error && <p className="fsx-error" role="alert">{error}</p>}
    </div>
    <div className="fsx-actions">
      <button type="button" onClick={close}>{uiText("取消")}</button>
      {remove ? <button type="button" className="fsx-danger" onClick={() => rename()}>{uiText("确认删除")}</button> :
        <button type="button" className="fsx-primary" onClick={() => rename(name)}>{uiText("重命名")}</button>}
    </div>
  </Dialog>;
}
