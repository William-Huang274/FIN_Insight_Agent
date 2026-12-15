import { uiText } from '../../i18n/locale';
import React from 'react';
import type { EditorProps, Selection } from './EditorBridge';
import { checkSize, type Media } from './PublishingTools';
import type { Slide } from './PublishingContent';
import type { Deck, ThemeName } from './DeckLayout';
import { blankSlide, emptySlide, fromPattern, newId, paginate, tablePages, type patterns } from './DeckModel';
import type { SlideField } from './DeckCanvas';

type Snapshot = {deck: Deck; index: number};
type Cursor = {field: SlideField; start: number; end: number};
const fields = {title: uiText("标题"), body: uiText("正文"), notes: uiText("备注"), source: uiText("来源")};
const message = (e: unknown) => e instanceof Error ? e.message : uiText("无法完成本次操作。");

export function useDeck(initial: Deck, props: EditorProps) {
  const [view, render] = React.useState<Snapshot>({deck: initial, index: 0});
  const current = React.useRef(view);
  const latest = React.useRef(props);
  latest.current = props;
  const mounted = React.useRef(false);
  const past = React.useRef<Snapshot[]>([]);
  const future = React.useRef<Snapshot[]>([]);
  const cursor = React.useRef<Cursor | null>(null);
  const group = React.useRef({name: '', time: 0});
  const {deck, index} = view;
  const slide = deck.slides[index];

  function clearSelection() {
    if (cursor.current && cursor.current.end > cursor.current.start) latest.current.onSelection(null);
    cursor.current = null;
  }
  React.useEffect(() => {
    mounted.current = true;
    return () => {mounted.current = false; clearSelection();};
  }, []);

  function show(next: Snapshot, save: boolean) {
    if (next.index !== current.current.index || next.deck.slides[next.index].id !== current.current.deck.slides[current.current.index].id) {
      clearSelection();
    }
    current.current = next;
    render(next);
    if (save) latest.current.onChange(next.deck);
  }

  function go(index: number) {
    const {deck} = current.current;
    if (index < 0 || index >= deck.slides.length) return;
    group.current.name = '';
    show({deck, index}, false);
  }

  function commit(next: Deck, index: number, typing = '') {
    if (latest.current.readOnly || !mounted.current) return false;
    if (!typing) {
      try { checkSize(next); }
      catch (e) { latest.current.onNotify(message(e)); return false; }
    }
    const now = Date.now();
    if (!typing || typing !== group.current.name || now - group.current.time > 750) {
      past.current.push(current.current);
      if (past.current.length > 70) past.current.shift();
    }
    group.current = {name: typing, time: now};
    future.current = [];
    show({deck: next, index}, true);
    return true;
  }

  function undo(redo = false) {
    if (latest.current.readOnly) return;
    const target = (redo ? future : past).current.pop();
    if (!target) return;
    (redo ? past : future).current.push(current.current);
    clearSelection();
    group.current.name = '';
    show(target, true);
  }
  function patch(diff: Partial<Slide>, typing = '') {
    const {deck, index} = current.current;
    const slides = deck.slides.slice();
    slides[index] = {...slides[index], ...diff};
    return commit({...deck, slides}, index, typing);
  }
  function edit(field: SlideField, value: string) {
    const snapshot = current.current;
    patch({[field]: value}, snapshot.deck.slides[snapshot.index].id + ':' + field);
  }

  function describe(): Selection {
    const snapshot = current.current;
    const item = snapshot.deck.slides[snapshot.index];
    const selected = cursor.current;
    const field = selected?.field ?? 'body';
    const value = item[field] ?? '';
    const part = selected && selected.end > selected.start;
    const start = part ? selected.start : 0;
    const end = part ? selected.end : value.length;
    const result: Selection = {
      label: (uiText("第") + " ") + (snapshot.index + 1) + (" " + uiText("页 ·") + " ") + fields[field] + (part ? uiText("选区") : ''),
      text: value.slice(start, end),
    };
    if (!latest.current.readOnly) result.apply = replacement => {
      const next = cursor.current;
      if (!mounted.current || latest.current.readOnly || snapshot.deck !== current.current.deck || snapshot.index !== current.current.index ||
        (part && (!next || field !== next.field || start !== next.start || end !== next.end))) {
        latest.current.onNotify('页面或选区已变化，请重新选择后再应用。');
        return;
      }
      clearSelection();
      patch({[field]: value.slice(0, start) + replacement + value.slice(end)});
    };
    return result;
  }
  function select(field: SlideField, start: number, end: number) {
    const previous = cursor.current;
    cursor.current = {field, start, end};
    if (end > start) latest.current.onSelection(describe());
    else if (previous && previous.end > previous.start) latest.current.onSelection(null);
  }

  function insert(items: Slide[], replace = false, theme?: ThemeName) {
    const {deck, index} = current.current;
    const slides = deck.slides.slice();
    const position = replace ? index : index + 1;
    slides.splice(position, replace ? 1 : 0, ...items);
    return commit({slides, theme: theme ?? deck.theme}, position);
  }
  function duplicate() {insert([{...slide, id: newId()}]);}
  function remove() {
    const slides = deck.slides.filter((_, i) => i !== index);
    commit({...deck, slides: slides.length ? slides : [blankSlide()]}, Math.max(0, Math.min(slides.length - 1, index)));
  }
  function move(from: number, to: number) {
    const slides = deck.slides.slice();
    if (from === to || from < 0 || from >= slides.length || to < 0 || to >= slides.length) return;
    const [item] = slides.splice(from, 1);
    slides.splice(to, 0, item);
    commit({...deck, slides}, to);
  }
  function insertPattern(pattern: (typeof patterns)[number]) {
    const replace = deck.slides.length === 1 && emptySlide(slide);
    insert(fromPattern(pattern, props.title), replace, replace ? pattern.theme : deck.theme);
  }

  function addMedia(media: Media, update = false) {
    const add = !update && !!(slide.figure || slide.table);
    const original = add ? blankSlide({series: slide.series}) : slide;
    const title = original.title || ('table' in media ? media.table.title : media.figure.title);
    const base: Slide = {...original, title, table: undefined, figure: undefined};
    let pages: Slide[];
    if ('figure' in media) {
      const side = base.body && !['cover', 'section'].includes(base.layout);
      pages = [{...base, figure: media.figure, layout: update ? slide.layout : side ? 'analysis' : 'evidence'}];
    } else {
      pages = tablePages(media.table).map((part, i) => ({
        ...base, ...part, id: i ? newId() : base.id,
        layout: 'evidence', editedTable: update, tableSlice: part.tableSlice ?? base.tableSlice,
      }));
    }
    const result = insert(pages, !add);
    if (result && pages.length > 1) props.onNotify('已按原表拆成 ' + pages.length + ' 页，保留表头、首列和来源。');
  }
  function split() {
    const pages = paginate(slide);
    if (pages.length > 1) insert(pages, true);
  }
  return {
    deck, index, slide, go, undo, canUndo: !!past.current.length, canRedo: !!future.current.length,
    move, patch, addMedia, edit, select, remove, duplicate, split, insertPattern,
    setTheme: (theme: ThemeName) => commit({...deck, theme}, index),
    add: () => insert([blankSlide({series: slide.series})]),
    ask: () => latest.current.onAsk(describe()),
  };
}
