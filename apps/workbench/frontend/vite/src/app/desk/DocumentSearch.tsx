import { uiText } from '../../i18n/locale';
import React from 'react';
import { Extension, type Editor } from '@tiptap/core';
import type { Node as PMNode } from '@tiptap/pm/model';
import { Plugin, PluginKey, TextSelection } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';
import { ChevronDown, ChevronUp, X } from 'lucide-react';
import { Tool } from './PublishingTools';

type Match = {from: number; to: number};
type Search = {query: string; active: number; matches: Match[]; highlights: DecorationSet};
const key = new PluginKey<Search>('fin-document-search');
const initial: Search = {query: '', active: 0, matches: [], highlights: DecorationSet.empty};

function find(doc: PMNode, query: string) {
  const matches: Match[] = [];
  if (!query) return matches;
  const pattern = new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
  doc.descendants((block, start) => {
    if (!block.isTextblock) return;
    // Literal search can cross inline formatting, never a cell or paragraph boundary.
    const body = block.textBetween(0, block.content.size, '', '\uFFFC');
    for (const result of body.matchAll(pattern)) {
      const from = start + 1 + result.index!;
      if (!result[0].includes('\uFFFC')) matches.push({from, to: from + result[0].length});
    }
    return false;
  });
  return matches;
}

export const DocumentSearch = Extension.create({
  name: 'finDocumentSearch',
  addProseMirrorPlugins() {
    return [new Plugin<Search>({
      key,
      state: {
        init: () => initial,
        apply(tr, previous) {
          const change = tr.getMeta(key);
          if (!change && (!tr.docChanged || !previous.query)) return previous;
          const query = change?.query ?? previous.query;
          if (!query) return initial;
          const matches: Match[] = !tr.docChanged && previous.query === query ? previous.matches : change?.matches ?? find(tr.doc, query);
          const active = Math.min(Math.max(0, matches.length - 1), change?.active ?? previous.active);
          const highlights = DecorationSet.create(tr.doc, matches.map(({from, to}, i) =>
            Decoration.inline(from, to, {class: i === active ? 'fp-found fp-found-current' : 'fp-found'})));
          return {query, active, matches, highlights};
        }
      },
      props: {decorations: state => key.getState(state)?.highlights}
    })];
  },
});

export function FindBar({editor, close, readOnly}: {editor: Editor; close: () => void; readOnly?: boolean}) {
  const [replacement, setReplacement] = React.useState('');
  const {query, matches, active} = key.getState(editor.state) ?? initial;
  const count = matches.length;
  const input = React.useRef<HTMLInputElement>(null);
  React.useEffect(() => {
    input.current?.focus();
    return () => {
      if (!editor.isDestroyed) editor.view.dispatch(editor.state.tr.setMeta(key, {query: ''}));
    };
  }, [editor]);

  function navigate(index: number, term = query) {
    const tr = editor.state.tr;
    const results = term === query ? matches : find(tr.doc, term);
    const next = results.length ? (index + results.length) % results.length : 0;
    const target = results[next];
    // Highlighting does not move ProseMirror's selection. Select the same
    // range so formatting and assistant edits cannot act on a stale passage.
    if (target) tr.setSelection(TextSelection.create(tr.doc, target.from, target.to));
    else if (query && !tr.selection.empty) tr.setSelection(TextSelection.create(tr.doc, tr.selection.from));
    editor.view.dispatch(tr.setMeta(key, {query: term, active: next, matches: results}));
    editor.view.dom.querySelector('.fp-found-current')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }
  function replace(all: boolean) {
    if (!count || !editor.isEditable) return;
    const tr = editor.state.tr;
    for (const {from, to} of all ? matches.slice().reverse() : [matches[active]]) tr.insertText(replacement, from, to);
    editor.view.dispatch(tr);
    editor.view.dom.querySelector('.fp-found-current')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }
  return <div className="fp-bar fp-find" onKeyDown={e => {
    if (e.key === 'Escape') close();
    if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.target instanceof HTMLInputElement) {
      e.preventDefault();
      if (e.target === input.current) navigate(active + (e.shiftKey ? -1 : 1));
      else replace(false);
    }
  }}>
    <input ref={input} aria-label={uiText("查找内容")} placeholder={uiText("查找")} value={query} onChange={e => navigate(0, e.target.value)}/>
    <span className="fp-help" aria-live="polite">{count ? active + 1 : 0} / {count}</span>
    <Tool label={uiText("上一个匹配")} icon={ChevronUp} action={() => navigate(active - 1)} disabled={!count}/>
    <Tool label={uiText("下一个匹配")} icon={ChevronDown} action={() => navigate(active + 1)} disabled={!count}/>
    {!readOnly && <>
      <input aria-label={uiText("替换内容")} placeholder={uiText("替换为")} value={replacement} onChange={e => setReplacement(e.target.value)}/>
      <button type="button" className="fp-button" disabled={!count} onClick={() => replace(false)}>{uiText("替换")}</button>
      <button type="button" className="fp-button" disabled={!count} onClick={() => replace(true)}>{uiText("全部替换")}</button>
    </>}
    <span className="fp-spacer"/>
    <Tool label={uiText("关闭查找")} icon={X} action={close}/>
  </div>;
}
