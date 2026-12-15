import { uiText } from '../../../i18n/locale';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { EditorProps, Selection } from "../EditorBridge";
import { area, bounds, rangeName, single, type Region } from "./addresses";
import { calculate } from "./calculation";
import { errorText } from "./Dialog";
import { activeSheet, parseClipboard, paste, rangeText, validateBook, withSheet } from "./workbook";
import type { Workbook } from "./types";

type Snapshot = { book: Workbook; selected: Region };
const start = (book: Workbook): Snapshot => ({ book, selected: single() });

export function useEditorState(props: EditorProps, incoming: Workbook) {
  const actions = useRef(props);
  actions.current = props;
  const [state, render] = useState(() => start(incoming));
  const [reset, setReset] = useState(0);
  const alive = useRef(true), version = useRef(0);
  const past = useRef<Snapshot[]>([]), future = useRef<Snapshot[]>([]);
  const live = useRef(state);
  const { book, selected } = state;
  const sheet = activeSheet(book);
  const calc = useMemo(() => calculate(book), [book]);
  function set(next: Snapshot) { live.current = next; render(next); }
  useLayoutEffect(() => {
    if (incoming === live.current.book || JSON.stringify(incoming) === JSON.stringify(live.current.book)) return;
    // The parent restored another document revision. No stale editing session can apply to it.
    version.current++;
    set(start(incoming));
    past.current = []; future.current = [];
    setReset(n => n + 1);
  }, [incoming]);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; actions.current.onSelection(null); };
  }, []);
  function write(next: Workbook, selection?: Region, record = true) {
    if (!alive.current || live.current.book !== book) throw new Error(uiText("工作簿版本已改变，请基于当前版本重试"));
    if (actions.current.readOnly) throw new Error(uiText("当前版本只读"));
    if (next.sheets.length > 24) throw new Error(uiText("每个工作簿最多保存 24 张表"));
    validateBook(next);
    const value = { book: next, selected: selection ?? (next.active === book.active ? live.current.selected : single()) };
    if (record) {
      past.current = [...past.current.slice(-39), live.current];
      future.current = [];
    }
    version.current++;
    set(value);
    actions.current.onChange(next);
  }
  function commit(next: Workbook, selection?: Region, record = true) {
    try { write(next, selection, record); return true; }
    catch (error) { actions.current.onNotify(errorText(error)); return false; }
  }
  function select(selection: Region) { set({ ...live.current, selected: selection }); }
  function activate(id: string, selection = single()) {
    if (book.active === id) select(selection);
    else {
      // Navigation invalidates selection-bound suggestions without making
      // the workbook dirty. The next actual edit records the current tab.
      version.current++;
      set({ book: { ...book, active: id }, selected: selection });
    }
  }
  function undo(redo: boolean) {
    const from = redo ? future : past, to = redo ? past : future;
    const target = from.current.at(-1);
    if (!target || actions.current.readOnly) return;
    const previous = live.current;
    if (commit(target.book, target.selected, false)) {
      from.current.pop();
      to.current.push(previous);
    }
  }

  const selection = useMemo<Selection | null>(() => {
    if (area(bounds(selected)) > 400) return null;
    const text = rangeText(sheet, selected, calc, true);
    if (text.length > 18000) return null;
    const revision = version.current;
    const apply = props.readOnly ? undefined : (replacement: string) => {
      if (!alive.current || version.current !== revision || live.current.book !== book) {
        throw new Error(uiText("表格在建议生成后已变更，请重新选取需要修改的内容"));
      }
      const raw = replacement.replace(/^```(?:tsv|text)?\r?\n([\s\S]*?)\r?\n```\s*$/i, "$1");
      const target = bounds(selected);
      const result = paste(sheet, selected, parseClipboard(raw, target.bottom - target.top + 1), "ai");
      write(withSheet(book, result.sheet), selected);
    };
    return { label: sheet.name + "!" + rangeName(selected), text, apply };
  }, [sheet, book, selected, calc, props.readOnly]);
  useEffect(() => { actions.current.onSelection(selection); }, [selection]);
  return {
    book, sheet, selected, calc, selection, reset, select, activate, commit, undo,
    canUndo: past.current.length > 0, canRedo: future.current.length > 0,
  };
}
