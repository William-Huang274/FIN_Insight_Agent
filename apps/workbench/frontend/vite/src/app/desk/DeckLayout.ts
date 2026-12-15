import { uiText } from '../../i18n/locale';
import type { TableSeed } from './EditorBridge';
import { figureCaption, slideSources, tableSources, type Slide } from './PublishingContent';

export const themes = {
  navy: {name: '海军蓝', ink: '#102f4a', deep: '#102e48', accent: '#137775', light: '#56d2c1', tint: '#eaf4f5'},
  jade: {name: '松石绿', ink: '#153830', deep: '#0e3936', accent: '#127559', light: '#88dcb6', tint: '#e9f4ee'},
  blue: {name: '钴蓝', ink: '#182c55', deep: '#132750', accent: '#2553a5', light: '#8fc4ff', tint: '#edf2fb'},
  umber: {name: '墨金', ink: '#303139', deep: '#282b35', accent: '#896022', light: '#e8bf76', tint: '#f6f0e7'},
} as const;
export type ThemeName = keyof typeof themes;
export type Theme = (typeof themes)[ThemeName];
export type Deck = {theme: ThemeName; slides: Slide[]};
export type Box = {x: number; y: number; w: number; h: number};
export type TextBox = Box & {font: number; line: number; overflow: boolean};
export const W = 1280, H = 720;
export const box = (x: number, y: number, w: number, h: number): Box => ({x, y, w, h});
export const layouts = {cover: '封面', analysis: '分析页', evidence: '图表页', section: '章节页'} as const;

function unit(c: string) {
  if (/\s/.test(c)) return .36;
  if (/[.,:;!|il1]/.test(c)) return .47;
  if (/[MW@%&]/.test(c)) return 1;
  if (/[A-Z0-9]/.test(c)) return .74;
  return c.charCodeAt(0) < 128 ? .62 : 1.05;
}
function units(value: string) {
  let sum = 0;
  for (const c of value) sum += unit(c);
  return sum;
}

// A full-width separator in a long report title is an authored break hint.
// Format only the cover when creating a deck. The file name stays verbatim.
export function coverHeading(title: string) {
  if (title.includes('\n') || units(title) * 67 <= 1090 * .94) return title;
  const parts = title.split('｜').map(x => x.trim());
  if (parts.length !== 2 || parts.some(x => !x)) return title;
  const result = parts.join('\n');
  const boxSize = box(70, 161, 1090, 190);
  const plan = fit(result, boxSize, 67, 29, 1.32);
  return !plan.overflow && lineCount(result, boxSize.w * .94 / plan.font) === 2 ? result : title;
}

function lineCount(value: string, limit: number) {
  let rows = 1, position = 0;
  for (const c of value) {
    const width = unit(c);
    if (c === '\n') {rows++; position = 0;}
    else if (position + width > limit) {rows++; position = width;}
    else position += width;
  }
  return rows;
}

function fit(value: string, area: Box, max: number, min: number, line: number): TextBox {
  // A short final line is particularly distracting next to a chart. Fit each
  // authored line intact when that only costs a small reduction in type size.
  const longest = value.split('\n').reduce((n, row) => Math.max(n, units(row)), 0);
  const unwrapped = Math.floor(area.w * .94 / longest);
  if (unwrapped >= min && unwrapped >= max * .80) max = Math.min(max, unwrapped);
  for (let font = max; font >= min; font--) {
    if (lineCount(value, area.w * .94 / font) * font * line <= area.h - 1) {
      return {...area, font, line, overflow: false};
    }
  }
  return {...area, font: min, line, overflow: true};
}

// Screen, thumbnails and PowerPoint all use the same 1280 × 720 drawing space.
export function slidePlan(slide: Slide) {
  const cover = slide.layout === 'cover', section = slide.layout === 'section';
  const dark = cover || section;
  const hasMedia = !!(slide.figure || slide.table);
  const wide = slide.layout === 'evidence' || !!slide.table;
  const marker = box(66, 39, 900, 31);
  const counter = box(1070, 39, 142, 31);
  const title = dark ? fit(slide.title, box(70, cover ? 161 : 230, 1090, 190), cover ? 67 : 58, 29, 1.32)
    : fit(slide.title, box(66, 84, 1148, 105), 44, 24, 1.23);
  const area = dark ? box(73, cover ? 383 : 445, 1070, cover ? 193 : 143)
    : wide ? box(67, 211, 1146, 66)
    : hasMedia ? box(66, 226, 425, 383)
    : box(66, 227, 1148, 388);
  const max = dark ? 31 : wide ? 25 : hasMedia ? 28 : 34;
  const min = dark ? 18 : wide ? 16 : 17;
  const body = fit(slide.body, area, slide.size || max, min, wide ? 1.32 : 1.54);
  const media = wide ? box(66, 289, 1148, 300)
    : box(530, 219, 682, 370);
  const mediaTitle = slide.table?.title || slide.figure?.title;
  const label = [mediaTitle === slide.title ? '' : mediaTitle, slide.tableSlice, slide.editedTable ? uiText("数据已编辑") : ''].filter(Boolean).join(' · ');
  const caption = fit(label, box(media.x, 599, media.w, 46), 18, 13, 1.22);
  const footer = box(66, 659, 1148, 36);
  const sources = slideSources(slide);
  let source = '';
  if (sources.length) {
    const figure = slide.figure;
    const readable = [
      ...(slide.table ? tableSources(slide.table).map(s => s.label) : []),
      figure?.source,
      figure?.originRevision != null ? '版本 ' + figure.originRevision : '',
      slide.source,
    ].filter(Boolean);
    const compact = (readable.length ? readable : sources).join('　·　').replace(/\s*\r?\n\s*/g, ' · ');
    const first = slide.table?.sources?.[0] ?? Object.values(slide.table?.sourceCells ?? {})[0];
    const main = [first?.title, first?.period, first?.unit].filter(Boolean).join(' · ') || (figure && figureCaption(figure)) || sources[0];
    const summary = units(main) < 43 ? main : Array.from(main).slice(0, 32).join('') + '…';
    source = units(compact) <= 62 ? uiText("来源")+"　" + compact : uiText("来源")+"　" + summary + uiText("（完整出处见备注）");
  }
  return {dark, cover, marker, counter, title, body, media, label, caption, source, footer, sources};
}

export function slideNumber(index: number, count: number) {
  return String(index + 1).padStart(2, '0') + '  /  ' + String(count).padStart(2, '0');
}

export function gridPlan(table: TableSeed, area: Box) {
  const rows = table.rows.map(row => row.map(v => String(v ?? '')));
  const columns = rows.reduce((max, row) => Math.max(max, row.length), 1);
  const weights = Array.from({length: columns}, (_, c) => {
    const length = rows.reduce((max, row) => Math.max(max, units(row[c] ?? '')), 0);
    return Math.min(24, Math.max(c ? 6 : 9, length + 2));
  });
  const sum = weights.reduce((a, b) => a + b, 0);
  const widths = weights.map(weight => weight / sum * area.w);
  let font = 24, heights: number[] = [], overflow = false;
  const padding = 9;
  for (; font >= 13; font--) {
    heights = rows.map(row => {
      const lines = widths.reduce((n, width, i) => Math.max(n, lineCount(row[i] ?? '', (width - 2 * padding) / font)), 1);
      return Math.ceil(lines * font * 1.36 + 10);
    });
    const used = heights.reduce((a, b) => a + b, 0);
    if (used <= area.h) {
      const extra = Math.min(16, Math.floor((area.h - used) / heights.length));
      heights = heights.map(value => value + extra);
      break;
    }
    if (font === 13) {overflow = true; break;}
  }
  const numeric = widths.map((_, c) => rows.slice(1).some(row => /^[-+（(]?[\d,.]+%?[)）]?$/.test(row[c] ?? '')));
  return {rows, widths, heights, font, padding, numeric, overflow};
}

export function layoutProblem(slide: Slide) {
  const plan = slidePlan(slide);
  if (plan.title.overflow) return uiText("标题太长，请精简或移入正文。");
  if (plan.body.overflow) return uiText("正文超出可见区域，请拆分长文。");
  if (plan.caption.overflow) return uiText("图表标题太长，请精简图题。");
  if (slide.table && gridPlan(slide.table, plan.media).overflow) return uiText("单元格内容太长，请编辑表格，把长说明移到备注。");
  return '';
}

// Preserve text exactly between successive slices. Prefer sentence and paragraph boundaries.
export function splitLongBody(slide: Slide): string[] {
  const plan = slidePlan(slide);
  if (!plan.body.overflow) return [slide.body];
  const width = plan.body.w * .94 / plan.body.font;
  const maxRows = Math.max(1, Math.floor((plan.body.h - 1) / plan.body.line / plan.body.font));
  const result: string[] = [];
  let rest = slide.body;
  while (rest) {
    let rows = 1, used = 0, end = 0, boundary = 0;
    for (const char of rest) {
      const w = unit(char);
      if (char === '\n') {rows++; used = 0;}
      else if (used + w > width) {rows++; used = w;}
      else used += w;
      if (rows > maxRows) break;
      end += char.length;
      if (/[。！？；\n]/.test(char)) boundary = end;
    }
    const offset = end === rest.length || boundary < end * .55 ? end : boundary;
    if (!offset) return [slide.body];
    result.push(rest.slice(0, offset));
    rest = rest.slice(offset);
  }
  return result;
}
