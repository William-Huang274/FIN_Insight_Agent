import { uiText } from '../../i18n/locale';
import type { JSONContent } from '@tiptap/core';
import type { Nodes } from 'mdast';
import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import cjk from 'remark-cjk-friendly';
import type { Figure, TableSeed } from './EditorBridge';
import { figureCaption, figureSource, imageData, safeLink, shortSource, tableSources, text } from './PublishingContent';

export type Marks = NonNullable<JSONContent['marks']>;
export const fonts = ['微软雅黑', '宋体', '仿宋', '黑体', '楷体', 'Arial', 'Calibri', 'Georgia', 'Times New Roman', 'Consolas'];
export const sizes = [8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 22, 24, 26, 28, 32, 36, 42, 48];
const paragraph = (content: JSONContent[] = []): JSONContent => ({type: 'paragraph', content});
export const literal = (value: string, marks: Marks = []): JSONContent[] =>
  value ? [{type: 'text', text: value, marks}] : [];

export function sourceText(label: string, url?: string): JSONContent[] {
  const href = safeLink(url);
  const style = {type: 'textStyle', attrs: {fontSize: '10pt', color: '#536782'}};
  return [
    ...literal('来源　', [style]),
    ...literal(label || href, href ? [style, {type: 'link', attrs: {href}}] : [style]),
  ];
}

function sourceNote(label: string, detail: string, url?: string): JSONContent {
  return {...paragraph(sourceText(label,url)), attrs: {finTrace: detail}};
}

function tableNotes(seed: TableSeed) {
  const sources = tableSources(seed);
  const detail = sources.map(s => [s.label, s.url].filter(Boolean).join(' · ')).join('\n');
  if (sources.length <= 2 && detail.length < 270 && !/[a-f0-9-]{28,}/i.test(detail))
    return sources.map(s => paragraph(sourceText(s.label, s.url)));
  const label = [shortSource(seed.title || sources[0].label), seed.originRevision != null && (uiText("工作簿版本") + " ") + seed.originRevision,
    sources.length + (" " + uiText("条出处"))].filter(Boolean).join(' · ');
  return [sourceNote(label, detail, seed.originId ? sources[0]?.url : undefined)];
}

export function figureBlocks(figure: Figure): JSONContent[] {
  const src = imageData(figure.png);
  if (!src) throw new Error(uiText("请使用本地 PNG 或 JPEG 图片。"));
  const source = figureSource(figure);
  return [
    {...paragraph([{type: 'image', attrs: {src, alt: figure.title}}]), attrs: {textAlign: 'center'}},
    ...(!figure.originId ? [paragraph(literal(figure.title, [{type: 'bold'}]))] : []),
    ...(source ? [sourceNote(figureCaption(figure) || '项目图表', source)] : []),
    paragraph()
  ];
}

export function tableBlocks(seed: TableSeed): JSONContent[] {
  const width = seed.rows.reduce((n, row) => Math.max(n, row.length), 0);
  if (!width) throw new Error(uiText("这张表没有可插入的单元格。"));
  const numeric = Array.from({length: width}, (_, c) => seed.rows.slice(1).some(row =>
    typeof row[c] === 'number' || /^[-+（(]?[\d,.]+%?[)）]?$/.test(String(row[c] ?? ''))));
  const table = {
    type: 'table',
    content: seed.rows.map((row, r) => ({
      type: 'tableRow',
      content: Array.from({length: width}, (_, c) => ({
        type: r === 0 ? 'tableHeader' : 'tableCell',
        content: [{...paragraph(literal(String(row[c] ?? ''))), attrs: {textAlign: numeric[c] ? 'right' : 'left'}}]
      }))
    }))
  };
  return [
    ...(seed.title ? [paragraph(literal(seed.title, [{type: 'bold'}]))] : []),
    table,
    ...tableNotes(seed),
    paragraph(),
  ];
}

// Convert typed remark nodes directly. Markdown and pasted HTML have separate trust boundaries.
const processor = unified().use(remarkParse).use(remarkGfm).use(cjk);

export function parseMarkdown(value: string): JSONContent {
  const root = processor.parse(value);
  const definitions = new Map<string, string>();
  for (const n of root.children) if (n.type === 'definition') definitions.set(n.identifier, n.url);

  function render(n: Nodes, marks: Marks = []): JSONContent[] {
    const children = (next: Marks = marks) => 'children' in n ? n.children.flatMap(child => render(child, next)) : [];
    const block = (name: string, content = children(), attrs?: JSONContent['attrs']) => [{type: name, content, attrs}];
    switch (n.type) {
      case 'text': return literal(n.value, marks);
      case 'strong': return children([...marks, {type: 'bold'}]);
      case 'emphasis': return children([...marks, {type: 'italic'}]);
      case 'delete': return children([...marks, {type: 'strike'}]);
      case 'break': return [{type: 'hardBreak'}];
      case 'thematicBreak': return [{type: 'horizontalRule'}];
      case 'inlineCode': return literal(n.value, [{type: 'code'}]);
      case 'code': return block('codeBlock', literal(n.value));
      case 'html': return /^<br\s*\/?>$/i.test(n.value) ? [{type: 'hardBreak'}] : literal(n.value, marks);
      case 'heading': return block('heading', children(), {level: n.depth});
      case 'paragraph': return [paragraph(children())];
      case 'blockquote': return block('blockquote', n.children.length ? children() : [paragraph()]);
      case 'list': return block(n.ordered ? 'orderedList' : 'bulletList', children(), n.ordered ? {start: n.start ?? 1} : undefined);
      case 'listItem': {
        const body = children();
        if (body[0]?.type !== 'paragraph') body.unshift(paragraph());
        if (n.checked != null) body[0].content?.unshift(...literal(n.checked ? '☑ ' : '☐ '));
        return block('listItem', body);
      }
      case 'definition': return [];
      case 'footnoteReference': return literal('[^' + n.identifier + ']', marks);
      case 'footnoteDefinition': {
        const body = children();
        if (body[0]?.type !== 'paragraph') body.unshift(paragraph());
        body[0].content?.unshift(...literal('[^' + n.identifier + '] '));
        return body;
      }
      case 'image':
      case 'imageReference': {
        const raw = n.type === 'image' ? n.url : definitions.get(n.identifier);
        const src = imageData(raw);
        const alt = n.alt || '图片';
        if (src) return [{type: 'image', attrs: {src, alt}}];
        const href = safeLink(raw);
        return literal('【图】' + alt, href ? [...marks, {type: 'link', attrs: {href}}] : marks);
      }
      case 'link':
      case 'linkReference': {
        const raw = n.type === 'link' ? n.url : definitions.get(n.identifier);
        const href = safeLink(raw);
        if (!href) return children();
        return children([...marks, {type: 'link', attrs: {href}}]);
      }
      case 'table': {
        const columns = n.children.reduce((max, row) => Math.max(max, row.children.length), 0);
        return block('table', n.children.map((row, r) => ({
          type: 'tableRow',
          content: Array.from({length: columns}, (_, c) => ({
            type: r === 0 ? 'tableHeader' : 'tableCell',
            content: [{...paragraph(row.children[c]?.children.flatMap(child => render(child)) ?? []), attrs: {textAlign: n.align?.[c]}}]
          }))
        })));
      }
      default: return children();
    }
  }
  const content = root.children.flatMap(n => {
    const blocks = render(n);
    if (n.type === 'html') return [paragraph(blocks)];
    return blocks;
  });
  return {type: 'doc', content: content.length ? content : [paragraph()]};
}

const alignment = (value: unknown) => ['left', 'center', 'right', 'justify'].includes(text(value)) ? text(value) : null;
const dimension = (value: unknown, max: number) => Number.isInteger(+String(value)) && Number(value) > 0 && Number(value) <= max ? Number(value) : null;
export function hexColor(value: unknown): string {
  const raw = text(value);
  if (/^#[0-9a-f]{6}$/i.test(raw)) return raw;
  const rgb = raw.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
  if (!rgb || rgb.slice(1).some(part => +part > 255)) return '';
  return '#' + rgb.slice(1).map(d => (+d).toString(16).padStart(2, '0')).join('');
}
function textStyle(attrs: Record<string, unknown>) {
  const fontFamily = text(attrs.fontFamily).replace(/['"]/g, '');
  const fontSize = text(attrs.fontSize);
  return {
    color: hexColor(attrs.color) || null,
    fontFamily: fonts.includes(fontFamily) ? fontFamily : null,
    fontSize: /^\d{1,2}(?:\.\d)?(?:pt|px)$/.test(fontSize) ? fontSize : null,
  };
}

export function cleanDocument(node: JSONContent): JSONContent {
  const {type, attrs = {}} = node;
  if (type === 'image') {
    const src = imageData(attrs.src);
    return src
      ? {type, attrs: {src, alt: text(attrs.alt), width: dimension(attrs.width, 5000), height: dimension(attrs.height, 5000)}}
      : {type: 'text', text: '【图片未加载】' + text(attrs.alt)};
  }
  if (type === 'text') {
    const marks: Marks = [];
    for (const mark of node.marks ?? []) {
      if (['bold', 'underline', 'strike', 'italic', 'highlight', 'code'].includes(mark.type)) marks.push({type: mark.type});
      if (mark.type === 'textStyle') marks.push({type: mark.type, attrs: textStyle(mark.attrs ?? {})});
      if (mark.type === 'link' && safeLink(mark.attrs?.href)) marks.push({type: 'link', attrs: {href: safeLink(mark.attrs?.href)}});
    }
    return {type, text: text(node.text), marks};
  }
  const clean: JSONContent = {type, content: node.content?.map(cleanDocument)};
  if (type === 'heading') clean.attrs = {level: dimension(attrs.level, 6) ?? 1, textAlign: alignment(attrs.textAlign)};
  if (type === 'paragraph') clean.attrs = {
    textAlign: alignment(attrs.textAlign), ...(text(attrs.finTrace) ? {finTrace: text(attrs.finTrace)} : {}),
  };
  if (type === 'orderedList') clean.attrs = {start: dimension(attrs.start, 999999999) ?? 1};
  if (type === 'tableHeader' || type === 'tableCell') {
    const colspan = dimension(attrs.colspan, 256) ?? 1;
    const colwidth = Array.isArray(attrs.colwidth) && attrs.colwidth.length === colspan
      ? attrs.colwidth.map(x => dimension(x, 5000) ?? 0) : null;
    clean.attrs = {colspan, colwidth, rowspan: dimension(attrs.rowspan, 4096) ?? 1, align: alignment(attrs.align)};
  }
  return clean;
}

// A detached <template> keeps even malformed <img>, <iframe> and stylesheet URLs inert.
// Rebuild allowed elements with fresh attributes before ProseMirror parses the fragment.
const tags = new Set('p div h1 h2 h3 h4 h5 h6 a img span b strong em i u strike s del mark ul ol li pre code table tbody thead tfoot th td tr hr br blockquote'.split(' '));
const drop = new Set('script style link meta embed object iframe video audio svg math template noscript head'.split(' '));
export function cleanHTML(html: string): string {
  const template = document.createElement('template');
  template.innerHTML = html;
  const result = document.createElement('div');

  function append(node: Node, parent: HTMLElement) {
    if (node.nodeType === Node.TEXT_NODE) { parent.append(node.textContent ?? ''); return; }
    if (!(node instanceof HTMLElement)) return;
    const name = node.tagName.toLowerCase();
    if (drop.has(name)) return;
    const href = name === 'a' ? safeLink(node.getAttribute('href')) : '';
    const next = tags.has(name) && (name !== 'a' || href) ? document.createElement(name) : parent;
    if (next !== parent) {
      if (name === 'img') {
        const src = imageData(node.getAttribute('src'));
        const alt = node.getAttribute('alt') ?? '';
        if (!src) { if (alt) parent.append('【图】' + alt); return; }
        next.setAttribute('src', src);
        next.setAttribute('alt', alt);
      }
      if (href) next.setAttribute('href', href);
      if (name === 'td' || name === 'th') {
        for (const attr of ['rowspan', 'colspan']) {
          const n = dimension(node.getAttribute(attr), 256);
          if (n) next.setAttribute(attr, String(n));
        }
      }
      if (name === 'ol' && dimension(node.getAttribute('start'), 999999999)) next.setAttribute('start', node.getAttribute('start')!);
      const style = node.style;
      const s = textStyle({fontFamily: style.fontFamily, fontSize: style.fontSize, color: style.color});
      if (s.color) next.style.color = s.color;
      if (s.fontSize) next.style.fontSize = s.fontSize;
      if (s.fontFamily) next.style.fontFamily = s.fontFamily;
      if (style.fontWeight === 'bold' || Number(style.fontWeight) >= 600) next.style.fontWeight = 'bold';
      if (style.fontStyle === 'italic') next.style.fontStyle = 'italic';
      if (style.textDecorationLine === 'underline') next.style.textDecorationLine = 'underline';
      if (alignment(style.textAlign)) next.style.textAlign = style.textAlign;
      parent.append(next);
    }
    for (const child of Array.from(node.childNodes)) append(child, next);
  }
  for (const n of Array.from(template.content.childNodes)) append(n, result);
  return result.innerHTML;
}
