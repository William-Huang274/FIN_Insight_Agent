import { uiText } from '../../i18n/locale';
import type { JSONContent } from '@tiptap/core';
import {
  AlignmentType, BorderStyle, CommentRangeEnd, CommentRangeStart, CommentReference, Document, ExternalHyperlink, Footer, HeadingLevel, HighlightColor,
  ImageRun, LevelFormat, Packer, PageNumber, Paragraph, Table, TableCell, TableLayoutType, TableRow,
  TextRun, UnderlineType, WidthType,
  type ICommentOptions, type IParagraphOptions, type IRunOptions, type NumberingDefinition, type ParagraphChild,
} from 'docx';
import { hexColor } from './DocumentModel';
import { imageData, safeLink, text, traceOf } from './PublishingContent';
import { imageSize } from './PublishingTools';

const headingLevels = [HeadingLevel.HEADING_1, HeadingLevel.HEADING_2, HeadingLevel.HEADING_3,
  HeadingLevel.HEADING_4, HeadingLevel.HEADING_5, HeadingLevel.HEADING_6];
const align = {left: AlignmentType.LEFT, center: AlignmentType.CENTER, right: AlignmentType.RIGHT, justify: AlignmentType.BOTH};
const border = {style: BorderStyle.SINGLE, size: 4, color: 'CFD9E3'};
const xml = (value: unknown) => text(value).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '');
const wordFont = (name?: string) => name
  ? {ascii: name, eastAsia: name, hAnsi: name}
  : {ascii: 'Calibri', eastAsia: '微软雅黑', hAnsi: 'Calibri'};

type Context = {
  compact?: boolean;
  heading?: number;
  quote?: boolean;
  code?: boolean;
  cell?: 'header' | 'body';
  maxWidth?: number;
  level?: number;
  list?: Pick<IParagraphOptions, 'numbering' | 'bullet'>;
};

async function inline(node: JSONContent, ctx: Context): Promise<ParagraphChild[]> {
  if (node.type === 'hardBreak') return [new TextRun({break: 1})];
  if (node.type === 'image') {
    const src = imageData(node.attrs?.src);
    const size = await imageSize(src);
    const alt = xml(node.attrs?.alt);
    const ratio = Math.min((ctx.maxWidth ?? 635) / size.width, (ctx.compact ? 360 : 820) / size.height,
      node.attrs?.width ? node.attrs.width / size.width : 1);
    return [new ImageRun({
      type: src.startsWith('data:image/jpeg') ? 'jpg' : 'png', data: src,
      transformation: {width: Math.round(size.width * ratio), height: Math.round(size.height * ratio)},
      altText: {name: alt, title: alt, description: alt},
    })];
  }
  const mark = (name: string) => node.marks?.find(m => m.type === name);
  const style = mark('textStyle')?.attrs;
  const link = safeLink(mark('link')?.attrs?.href);
  const size = text(style?.fontSize);
  const points = size ? parseFloat(size) * (size.endsWith('px') ? .75 : 1) : 0;
  const color = hexColor(style?.color).slice(1) || (link ? '026957' : ctx.heading || ctx.cell === 'header' ? '132F4D' : ctx.quote ? '516779' : '243447');
  const run: IRunOptions = {
    font: wordFont(ctx.code || mark('code') ? 'Consolas' : text(style?.fontFamily)),
    bold: !!(mark('bold') || ctx.heading || ctx.cell === 'header'),
    italics: !!mark('italic'),
    underline: mark('underline') || link ? {type: UnderlineType.SINGLE} : undefined,
    strike: !!mark('strike'),
    highlight: mark('highlight') ? HighlightColor.YELLOW : undefined,
    size: points ? Math.round(points * 2) : ctx.heading
      ? (ctx.compact ? [34, 28, 25, 23, 22, 21] : [42, 34, 29, 26, 24, 22])[ctx.heading - 1]
      : ctx.cell ? 19 : ctx.compact ? 21 : 22,
    color,
  };
  const lines = xml(node.text).split(/\r?\n/);
  const children = lines.map((line, i) => new TextRun({...run, text: line, break: i ? 1 : undefined}));
  return link ? [new ExternalHyperlink({link: new URL(link, location.origin).href, children})] : children;
}

export async function wordBlob(doc: JSONContent, title: string, {compact = false, includeNotes = true} = {}): Promise<Blob> {
  const comments: ICommentOptions[] = [];
  const fullWidth = compact ? 668 : 635;
  const config: NumberingDefinition[] = [];

  async function table(node: JSONContent, ctx: Context) {
    const rows: TableRow[] = [];
    const width = (node.content?.[0]?.content ?? []).reduce((n, cell) => n + (cell.attrs?.colspan ?? 1), 0);
    if (width > 63) throw new Error(uiText("Word 表格最多支持 63 列，请先拆分宽表后再导出。"));
    const columnWidths = Array.from({length: width}, () => Math.floor((ctx.maxWidth ?? fullWidth) * 15 / width));
    for (const row of node.content ?? []) {
      const cells: TableCell[] = [];
      let isHeader = true;
      for (const cell of row.content ?? []) {
        const header = cell.type === 'tableHeader';
        const span = cell.attrs?.colspan ?? 1;
        isHeader &&= header;
        cells.push(new TableCell({
          columnSpan: span, rowSpan: cell.attrs?.rowspan ?? 1,
          width: {size: columnWidths[0] * span, type: WidthType.DXA},
          shading: header ? {fill: 'E6F0F4'} : undefined,
          children: await blocks(cell.content ?? [], {compact, cell: header ? 'header' : 'body', maxWidth: Math.max(12, (ctx.maxWidth ?? fullWidth) * span / width - 12)}),
        }));
      }
      // Some readers interpret the mere presence of tblHeader as a header, even with val="off".
      rows.push(new TableRow({children: cells, tableHeader: isHeader || undefined, cantSplit: true}));
    }
    return new Table({
      rows, columnWidths, layout: TableLayoutType.FIXED,
      width: {size: 100, type: WidthType.PERCENTAGE},
      margins: {top: 80, bottom: 80, left: 90, right: 90},
      borders: {top: border, bottom: border, left: border, right: border, insideHorizontal: border, insideVertical: border},
    });
  }

  async function blocks(nodes: JSONContent[], ctx: Context = {compact, maxWidth: fullWidth}): Promise<(Paragraph | Table)[]> {
    const result: (Paragraph | Table)[] = [];
    for (const [i, node] of nodes.entries()) {
      if (node.type === 'table') {
        result.push(await table(node, ctx));
      } else if (node.type === 'blockquote') {
        result.push(...await blocks(node.content ?? [], {...ctx, quote: true}));
      } else if (node.type === 'bulletList' || node.type === 'orderedList') {
        const level = Math.min(8, ctx.level ?? 0);
        const reference = 'list-' + config.length;
        if (node.type === 'orderedList') config.push({
          reference,
          levels: Array.from({length: level + 1}, (_, n) => ({
            level: n, format: LevelFormat.DECIMAL, text: '%' + (n + 1) + '.', start: node.attrs?.start ?? 1,
            style: {paragraph: {indent: {left: 400 * (n + 1), hanging: 330}}}
          }))
        });
        const list = node.type === 'orderedList' ? {numbering: {reference, level}} : {bullet: {level}};
        for (const item of node.content ?? []) result.push(...await blocks(item.content ?? [], {...ctx, list, level: level + 1}));
      } else if (node.type === 'horizontalRule') {
        result.push(new Paragraph({thematicBreak: true, spacing: {before: 120, after: 120}}));
      } else {
        const heading = node.type === 'heading' ? Number(node.attrs?.level) : 0;
        const code = node.type === 'codeBlock';
        const children: ParagraphChild[] = [];
        for (const part of node.content ?? []) children.push(...await inline(part, {...ctx, heading, code}));
        const note = includeNotes && traceOf(node);
        const picture = node.content?.some(n => n.type === 'image');
        if (note) {
          const id = comments.length;
          comments.push({id, author: 'FinSight', initials: 'FS',
            children: xml(note).split(/\r?\n/).map(text => new Paragraph({children: [
              new TextRun({text, font: wordFont(), size: 18})
            ]})),
          });
          children.unshift(new CommentRangeStart(id));
          children.push(new CommentRangeEnd(id), new TextRun({children: [new CommentReference(id)]}));
        }
        result.push(new Paragraph({
          children,
          ...(i === 0 && ctx.list),
          heading: heading ? headingLevels[heading - 1] : undefined,
          alignment: align[node.attrs?.textAlign as keyof typeof align],
          keepNext: !!heading || !!(picture && traceOf(nodes[i + 1] || {})),
          spacing: compact
            ? {before: heading ? 120 : 0, after: ctx.cell ? 8 : 65, line: picture ? 240 : ctx.cell ? 255 : 290}
            : {before: heading ? 240 : 0, after: ctx.cell ? 10 : 125, line: picture ? 240 : ctx.cell ? 275 : 350},
          indent: ctx.quote ? {left: 220} : undefined,
          border: ctx.quote ? {left: {...border, color: '126D68', size: 14, space: 9}} : undefined,
          shading: code ? {fill: 'F2F5F7'} : undefined,
        }));
      }
    }
    return result;
  }

  const children = await blocks(doc.content ?? []);
  const page = new Paragraph({
    alignment: AlignmentType.RIGHT,
    children: [new TextRun({children: [PageNumber.CURRENT, ' / ', PageNumber.TOTAL_PAGES], size: 18, color: '607689'})]
  });
  const file = new Document({
    title: xml(title), creator: 'FinSight', numbering: {config},
    comments: comments.length ? {children: comments} : undefined,
    styles: {default: {document: {run: {font: wordFont(), size: 22}}}},
    sections: [{
      properties: {page: {size: {width: 11906, height: 16838}, margin: compact
        ? {top: 800, right: 900, bottom: 800, left: 900, footer: 410}
        : {top: 1248, right: 1152, bottom: 1248, left: 1152}}},
      footers: {default: new Footer({children: [page]})}, children,
    }]
  });
  return Packer.toBlob(file);
}
