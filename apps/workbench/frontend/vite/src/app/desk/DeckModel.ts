import { uiText } from '../../i18n/locale';
import { bounds, parseRange } from './sheets/addresses';
import type { JSONContent } from '@tiptap/core';
import type { Content, TableSeed } from './EditorBridge';
import { gridPlan, layouts, slidePlan, splitLongBody, themes, type Deck, type ThemeName } from './DeckLayout';
import { imageData, safeLink, slideSources, text, type Slide } from './PublishingContent';
import { parseMarkdown } from './DocumentModel';

// No forecasts, investment ratings or invented observations are seeded by templates.
type Pattern = {name: string; theme: ThemeName; pages: [string, string, string][]};
export const patterns: Pattern[] = [
  {name: uiText("研究简报"), theme: 'navy', pages: [
    [uiText("研究简报"), '', uiText("标明研究对象、问题及数据截止日。")],
    [uiText("本次判断"), uiText("最重要的变化是什么？\n这一变化会怎样影响原有判断？"), uiText("用一条有来源的事实支撑判断，并指出目前无法确认的事项。")],
    [uiText("关键证据"), uiText("选取同口径的历史数据，核对规模与变化率。"), uiText("从项目插入跟踪表或图表，核对来源、期间和单位。")],
    [uiText("下一步跟踪"), uiText("哪些信号会推翻当前判断？\n需要谁在何时核实？"), uiText("按重要性列出下一次披露前的跟踪任务。")],
  ]},
  {name: uiText("财报点评"), theme: 'jade', pages: [
    [uiText("财报点评"), '', uiText("填写公司名称、财报期间、发布日期和研究员。")],
    [uiText("本期业绩与预期差"), uiText("核对实际值、此前预期和上年同期的统计口径。"), uiText("如使用一致预期，请注明数据来源和取样时点。")],
    [uiText("增长与盈利驱动"), uiText("价格、销量和产品结构分别贡献了多少？\n毛利率与费用率变化能否持续？"), uiText("分清可持续经营变化和一次性损益。")],
    [uiText("现金流与资产质量"), uiText("经营现金流为何偏离利润？\n应收、存货与资本支出各有何变化？"), uiText("核对季节性、结算周期和减值。")],
    [uiText("预测调整与风险"), uiText("哪些假设需要修订？\n什么情况下结论会改变？"), uiText("分别记录原假设、新假设、变动原因与下次核查日期。")],
  ]},
  {name: uiText("行业周报"), theme: 'blue', pages: [
    [uiText("行业周报"), '', uiText("填写行业、覆盖区间和数据截止日。")],
    [uiText("本周核心变化"), uiText("哪些信息改变了原有预期？\n哪些仍需核实？"), uiText("按事件发生、公开披露和市场反应的先后顺序整理。")],
    [uiText("高频指标跟踪"), uiText("核对本周、上周与去年同期的可比区间。"), uiText("周频数据应标明节假日、样本和统计口径变化。")],
    [uiText("重点公司与催化剂"), uiText("哪些公司可能受到影响？\n影响通过价格、销量还是成本传导？"), uiText("区分已披露事实和待验证推断。")],
    [uiText("下周观察日历"), uiText("披露或会议安排\n需要跟踪的数据与负责人"), uiText("核实日期、时区和信息来源。")],
  ]},
  {name: uiText("内部投资建议"), theme: 'umber', pages: [
    [uiText("内部投资建议"), '', uiText("填写研究标的、会议日期、适用范围和提案人。")],
    [uiText("待决事项"), uiText("希望讨论什么决策？\n哪些条件需要在决策前满足？"), uiText("明确当前持仓、约束和本次讨论范围。")],
    [uiText("投资逻辑与分歧"), uiText("市场预期是什么？\n我们的判断与共识差在哪里？\n最有力的反证是什么？"), uiText("列出可回查的原始依据。")],
    [uiText("估值与情景比较"), uiText("展示关键假设、估值方法与敏感性。"), uiText("记录估值基准日以及基准、乐观、审慎三种情景的口径。")],
    [uiText("风险与退出条件"), uiText("什么信号会使核心逻辑失效？\n流动性和回撤约束是什么？"), uiText("请分别标明风险、触发条件和应对预案。")],
    [uiText("复核与分工"), uiText("待补材料、复核人和下一次讨论日期"), uiText("会议后补充实际决议及保留意见。")],
  ]},
];

let next = 0;
export const newId = () => 'p' + Date.now().toString(36) + '-' + (++next).toString(36);
export function blankSlide(patch: Partial<Slide> = {}): Slide {
  return {id: newId(), layout: 'analysis', title: '', body: '', notes: '', ...patch};
}
export function fromPattern(pattern: Pattern, title: string): Slide[] {
  return pattern.pages.map(([heading, body, notes], index) => blankSlide({
    layout: index === 0 ? 'cover' : 'analysis',
    title: index === 0 && title && !/^未命名|^新建演示/.test(title) ? title : heading,
    body, notes, series: pattern.name,
  }));
}
export const emptySlide = (slide: Slide) =>
  !slide.title && !slide.body && !slide.notes && !slide.source && !slide.figure && !slide.table;

function columnName(index: number): string {
  return (index >= 26 ? columnName(Math.floor(index / 26) - 1) : '') + String.fromCharCode(65 + index % 26);
}

export function tablePages(table: TableSeed): Pick<Slide, 'table' | 'tableSlice'>[] {
  const width = table.rows.reduce((max, row) => Math.max(max, row.length), 0);
  if (!width || !table.rows.length) throw new Error(uiText("这张表没有可插入的数据。"));
  const origin = table.sourceRange ? parseRange(table.sourceRange) : undefined;
  const {top, left} = origin ? bounds(origin) : {top: 0, left: 0};
  const columns = Array.from({length: width}, (_, i) => i);
  const areas: Pick<Slide, 'table' | 'tableSlice'>[] = [];
  const area = slidePlan(blankSlide({layout: 'evidence', table})).media;
  // Repeat the label column on wide tables. Keep source coordinates in the original grid.
  for (let offset = 1; offset < width || offset === 1; offset += 6) {
    const group = [0, ...columns.slice(offset, offset + 6)];
    const row = (index: number) => group.map(c => table.rows[index][c] ?? null);
    for (let start = 1; start < table.rows.length || start === 1;) {
      const rows = [row(0)];
      let end = start;
      while (end < table.rows.length && end < start + 8) {
        const proposed = [...rows, row(end)];
        if (rows.length > 1 && gridPlan({title: table.title, rows: proposed}, area).overflow) break;
        rows.push(proposed[proposed.length - 1]);
        end++;
      }
      if (rows.length === table.rows.length && group.length === width) return [{table}];
      const selected: NonNullable<TableSeed['sourceCells']> = {};
      for (const r of [0, ...Array.from({length: end - start}, (_, i) => start + i)]) {
        for (const c of group) {
          const address = columnName(left + c) + (top + r + 1);
          const source = table.sourceCells?.[address];
          if (source) selected[address] = source;
        }
      }
      const span = width > 7 ? columnName(left) + '、' + columnName(left + offset) + '–' + columnName(left + group[group.length - 1]) + ' 列' : '';
      const rowSpan = table.rows.length > rows.length ? '第 ' + (top + start + 1) + '–' + (top + end) + ' 行' : '';
      areas.push({
        table: {...table, rows, sourceCells: selected},
        tableSlice: '原表 ' + [span, rowSpan].filter(Boolean).join(' · '),
      });
      if (start === end) break;
      start = end;
    }
  }
  return areas;
}

export function paginate(slide: Slide): Slide[] {
  const sections = splitLongBody(slide);
  if (sections.length === 1) return [slide];
  const first = {...slide, body: sections[0]};
  const rest = blankSlide({
    title: slide.title, body: sections.slice(1).join(''), series: slide.series,
    source: slideSources(slide).join('\n'), align: slide.align, size: slide.size, bold: slide.bold, italic: slide.italic,
  });
  return [first, ...splitLongBody(rest).map(body => ({...rest, body, id: newId()}))];
}

function plain(node: JSONContent): string {
  const parts = (node.content ?? []).map(plain);
  switch (node.type) {
    case 'text': {
      const value = text(node.text);
      const href = safeLink(node.marks?.find(m => m.type === 'link')?.attrs?.href);
      return href && href !== value ? value + '（' + href + '）' : value;
    }
    case 'hardBreak': return '\n';
    case 'image': return '';
    case 'orderedList': return parts.map((item, i) => ((node.attrs?.start || 1) + i) + '. ' + item).join('\n');
    case 'bulletList': return parts.map(item => '• ' + item).join('\n');
    case 'blockquote':
    case 'listItem': return parts.join('\n');
    default: return parts.join('');
  }
}

function markdownSlides(value: string, title: string): Slide[] {
  const nodes = parseMarkdown(value).content ?? [];
  const out: Slide[] = [];
  let slide = blankSlide();
  function flush() {
    if (emptySlide(slide)) return;
    if (slide.table) {
      for (const [index, part] of tablePages(slide.table).entries()) out.push(...paginate({
        ...slide, ...part, id: index ? newId() : slide.id,
      }));
    } else out.push(...paginate(slide));
    slide = blankSlide();
  }
  for (const node of nodes) {
    if (node.type === 'horizontalRule') {flush(); continue;}
    if (node.type === 'heading' && (node.attrs?.level <= 3 || emptySlide(slide))) {
      flush();
      slide.title = plain(node);
      continue;
    }
    if (!slide.title) slide.title = title;
    if (node.type === 'table') {
      const heading = slide.title;
      if (slide.figure || slide.table) {flush(); slide.title = heading;}
      slide.table = {title: heading, rows: node.content!.map(row => row.content!.map(plain))};
      slide.layout = 'evidence';
      continue;
    }
    for (const image of (node.content ?? []).filter(n => n.type === 'image')) {
      const src = imageData(image.attrs?.src);
      if (!src) continue;
      if (slide.figure || slide.table) {
        const heading = slide.title;
        flush();
        slide.title = heading;
      }
      slide.figure = {title: text(image.attrs?.alt), png: src};
      slide.layout = 'evidence';
    }
    const part = plain(node);
    if (/^(?:来源|资料来源|数据来源)(?:[：:　]|\s)/.test(part)) {
      slide.source = [slide.source, part.replace(/^(?:来源|资料来源|数据来源)[：:　\s]+/, '')].filter(Boolean).join('\n');
    } else if (part && part !== slide.figure?.title) slide.body = [slide.body, part].filter(Boolean).join('\n');
  }
  flush();
  if (out.length > 1 && !out[0].figure && !out[0].table && out[0].body.length < 110) out[0].layout = 'cover';
  return out;
}

export function initialDeck(data: Content, title: string): Deck {
  const theme = Object.hasOwn(themes, text(data.theme)) ? data.theme as ThemeName : 'navy';
  if (!Array.isArray(data.slides)) {
    const markdown = text(data.markdown).trim();
    const slides = markdown ? markdownSlides(markdown, title) : [];
    return {theme, slides: slides.length ? slides : [blankSlide()]};
  }
  const ids = new Set<string>();
  const slides: Slide[] = data.slides.map((raw: Slide) => {
    const id = text(raw.id) && !ids.has(raw.id) ? raw.id : newId();
    ids.add(id);
    const layout = Object.hasOwn(layouts, raw.layout) ? raw.layout : 'analysis';
    const slide: Slide = {
      id, layout, title: text(raw.title), body: text(raw.body), notes: text(raw.notes),
      series: text(raw.series), source: text(raw.source), tableSlice: text(raw.tableSlice),
      editedTable: raw.editedTable === true,
      bold: raw.bold === true, italic: raw.italic === true,
      align: raw.align === 'center' || raw.align === 'right' ? raw.align : 'left',
      size: raw.size && raw.size >= 18 && raw.size <= 45 ? Number(raw.size) : undefined,
    };
    if (raw.figure) {
      const png = imageData(raw.figure.png);
      if (!png) throw new Error(uiText("图表数据无法读取。"));
      slide.figure = {...raw.figure, title: text(raw.figure.title), png};
    }
    if (raw.table) {
      if (!Array.isArray(raw.table.rows) || !raw.table.rows.length || !raw.table.rows.every(Array.isArray)) {
        throw new Error(uiText("表格数据无法读取。"));
      }
      slide.table = raw.table;
    }
    if (slide.table && slide.figure) throw new Error(uiText("该页有多份素材。"));
    if (slide.table || (slide.figure && ['cover', 'section'].includes(slide.layout))) slide.layout = 'evidence';
    return slide;
  });
  return {theme, slides: slides.length ? slides : [blankSlide()]};
}
