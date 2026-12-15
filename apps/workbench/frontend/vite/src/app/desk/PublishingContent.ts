import { uiText } from '../../i18n/locale';
import type { JSONContent } from '@tiptap/core';
import type { Content, Figure, TableSeed, TableSource } from './EditorBridge';
import { readingHref } from '../readingLinks';
import { editionUrl } from './records';

// The workspace can read a saved draft without loading Tiptap or the Office libraries.
export type Slide = {
  id: string;
  layout: 'cover' | 'analysis' | 'evidence' | 'section';
  title: string;
  body: string;
  notes: string;
  series?: string;
  source?: string;
  table?: TableSeed;
  tableSlice?: string;
  editedTable?: boolean;
  figure?: Figure;
  size?: number;
  bold?: boolean;
  italic?: boolean;
  align?: 'left' | 'center' | 'right';
};

export const text = (value: unknown) => typeof value === 'string' ? value : '';

/** Never make persisted hrefs into executable URLs or accept credentials in links. */
export function safeLink(value: unknown): string {
  const origin = typeof location === 'undefined' ? 'https://finsight.invalid' : location.origin;
  return readingHref(text(value).trim(), origin) ?? '';
}

export function imageData(value: unknown): string {
  let url = text(value);
  if (url.startsWith('iVBORw0KGgo')) url = 'data:image/png;base64,' + url;
  if (url.startsWith('/9j/')) url = 'data:image/jpeg;base64,' + url;
  if (!url.startsWith('data:image/png;base64,iVBORw0KGgo') && !url.startsWith('data:image/jpeg;base64,/9j/')) return '';
  return /^[a-zA-Z0-9+/]+={0,2}$/.test(url.slice(url.indexOf(',') + 1)) ? url : '';
}

export function figureSource(figure: Figure): string {
  const id = [figure.originId, figure.originRevision != null && '版本 ' + figure.originRevision].filter(Boolean).join(' · ');
  const gallery = figure.galleryId && ['图库', figure.galleryId,
    figure.galleryRevision != null && '版本 ' + figure.galleryRevision].filter(Boolean).join(' · ');
  return [figure.source, id, gallery].filter(Boolean).join(' · ');
}

// Source bodies can contain dozens of quarterly fact IDs and locator URLs.
export function shortSource(value: string, limit = 64) {
  const plain = value.split(/\r?\n/)[0].replace(/(?:https?:\/\/|\b(?:[a-z_]+::)?[a-f0-9-]{24,})\S*/gi, '')
    .replace(/(?:\s*[·/|，,])?\s*$/, '');
  return plain.length > limit ? Array.from(plain).slice(0, limit - 1).join('') + '…' : plain;
}

export function figureCaption(figure: Figure) {
  return [shortSource(figure.source || ''), figure.originRevision != null && (uiText("工作簿版本") + " ") + figure.originRevision,
    figure.galleryRevision != null && (uiText("图版") + " ") + figure.galleryRevision]
    .filter(Boolean).join(' · ') || (figure.originId ? uiText("项目工作簿") : '');
}

export function sourceLabel(source: TableSource): string {
  return [source.title, source.period, source.unit, source.ref].filter(Boolean).join(' · ');
}

export function tableSources(table: TableSeed) {
  const entries = new Map<string, {label: string; url: string; cells: string[]}>();
  function append(source: TableSource, cell?: string) {
    const label = sourceLabel(source);
    const url = safeLink(source.url);
    if (!label && !url) return;
    const key = JSON.stringify([label, url]);
    const entry = entries.get(key) ?? { label: label || url, url, cells: [] };
    if (cell) entry.cells.push(cell);
    entries.set(key, entry);
  }
  table.sources?.forEach(s => append(s));
  for (const [cell, source] of Object.entries(table.sourceCells ?? {})) append(source, cell);
  return Array.from(entries.values(), ({label, url, cells}) => ({
    label: cells.length ? label + (uiText("（原表") + " ") + cells.join('、') + '）' : label, url
  }));
}

export function slideEditions(slide: Slide, project?: string) {
  const result: {label: string; url: string}[] = [];
  const add = (title: string,id?: string,rev?: number) => {
    if (!project || !id || !rev) return;
    const href = safeLink(editionUrl(project,id,rev));
    if (href) result.push({label: title+' v'+rev, url: href});
  };
  const media=slide.table||slide.figure;
  add('工作簿',media?.originId,media?.originRevision);
  add('图库',slide.figure?.galleryId,slide.figure?.galleryRevision);
  return result;
}
export function slideSources(slide: Slide): string[] {
  const sources = slide.table ? tableSources(slide.table).map(({label, url}) => [label, url].filter(Boolean).join(' ')) : [];
  if (slide.figure) sources.push(figureSource(slide.figure));
  if (slide.source) sources.push(slide.source);
  return sources.filter(Boolean);
}

function markdownTable(rows: string[][]) {
  const width = rows.reduce((n, row) => Math.max(n, row.length), 0);
  if (!width) return '';
  const lines = rows.map(row => '| ' + Array.from({length: width}, (_, i) =>
    (row[i] ?? '').replace(/\|/g, '\\|').replace(/\r?\n/g, '<br>')).join(' | ') + ' |');
  lines.splice(1, 0, '| ' + Array(width).fill('---').join(' | ') + ' |');
  return lines.join('\n');
}

function marked(node: JSONContent) {
  let value = text(node.text).replace(/([\\`*_\[\]<>~])/g, '\\$1');
  for (const mark of node.marks ?? []) {
    if (mark.type === 'bold') value = '**' + value + '**';
    if (mark.type === 'italic') value = '*' + value + '*';
    if (mark.type === 'strike') value = '~~' + value + '~~';
    if (mark.type === 'code') value = '`' + value + '`';
    if (mark.type === 'link') {
      const url = safeLink(mark.attrs?.href);
      if (url) value = '[' + value + '](<' + url + '>)';
    }
  }
  return value;
}

function markdown(node: JSONContent, embed: boolean): string {
  const attrs = node.attrs ?? {};
  const children = node.content ?? [];
  const parts = () => children.map(n => markdown(n, embed));
  switch (node.type) {
    case 'text': return marked(node);
    case 'hardBreak': return '  \n';
    case 'horizontalRule': return '---';
    case 'heading': return '#'.repeat(Math.min(6, Math.max(1, Number(attrs.level) || 1))) + ' ' + parts().join('');
    case 'paragraph': return parts().join('');
    case 'blockquote': return parts().join('\n\n').split('\n').map(line => '> ' + line).join('\n');
    case 'codeBlock': {
      const code = children.map(n => n.text).join('');
      const fence = '`'.repeat((code.match(/`+/g) ?? []).reduce((n, match) => Math.max(n, match.length + 1), 3));
      return fence + '\n' + code + '\n' + fence;
    }
    case 'bulletList':
    case 'orderedList':
      return parts().map((item, i) => {
        const prefix = node.type === 'orderedList' ? String((Number(attrs.start) || 1) + i) + '. ' : '- ';
        return prefix + item.replace(/\n/g, '\n' + ' '.repeat(prefix.length));
      }).join('\n');
    case 'image': {
      const label = text(attrs.alt).replace(/[\[\]\n]/g, ' ') || uiText("图片");
      const src = embed && imageData(attrs.src);
      return src ? '![' + label + '](' + src + ')' : '【图】' + label;
    }
    case 'table': return markdownTable(children.map(row => (row.content ?? []).map(cell => markdown(cell, embed))));
    default: return parts().join('\n\n');
  }
}

export function traceOf(node: JSONContent) {
  return node.type === 'paragraph' && node.content?.some(child => text(child.text).trim())
    ? text(node.attrs?.finTrace) : '';
}

export function extractDocument(data: Content, embedImages = false, includeTraces = embedImages): string {
  const doc = data.doc as JSONContent | undefined;
  if (doc?.type !== 'doc') return text(data.markdown);
  const body = markdown(doc, embedImages).trim();
  if (!includeTraces) return body;
  const notes: string[] = [];
  function collect(node: JSONContent) {
    const detail = traceOf(node);
    if (detail) notes.push(markdown(node, false) + '\n\n' + markdown({type: 'codeBlock', content: [{text: detail}]}, false));
    node.content?.forEach(collect);
  }
  collect(doc);
  return notes.length ? body + '\n\n## 图表出处\n\n' + notes.join('\n\n') : body;
}

export function extractDeck(data: Content): string {
  if (!Array.isArray(data.slides)) return text(data.markdown);
  return (data.slides as Slide[]).map((slide, i) => {
    const table = slide.table;
    return [
      '## ' + (slide.title || '第 ' + (i + 1) + ' 页'),
      slide.body,
      slide.figure && '【图】' + slide.figure.title,
      table && '【表】' + [table.title, slide.tableSlice].filter(Boolean).join(' · ') + (slide.editedTable ? '（已编辑）' : ''),
      table && markdownTable(table.rows.map(row => row.map(v => String(v ?? '')))),
      ...slideSources(slide).map(line => '来源　' + line),
      slide.notes && '演讲者备注　' + slide.notes
    ].filter(Boolean).join('\n\n');
  }).join('\n\n---\n\n');
}
