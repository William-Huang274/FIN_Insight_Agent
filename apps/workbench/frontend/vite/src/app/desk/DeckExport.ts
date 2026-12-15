import {displayLocale, uiText} from '../../i18n/locale';
import PptxGenJS from 'pptxgenjs';
import { box, gridPlan, layoutProblem, slideNumber, slidePlan, themes, type Box, type Deck } from './DeckLayout';
import { imageSize } from './PublishingTools';
import { imageData, slideEditions } from './PublishingContent';

const inches = (n: number) => n / 96;
const area = (b: Box) => ({x: inches(b.x), y: inches(b.y), w: inches(b.w), h: inches(b.h)});
const rgb = (hex: string) => hex.replace('#', '');
const clean = (s: string) => s.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '');
const fontFace = 'Microsoft YaHei';

export async function presentationBlob(deck: Deck, title: string, project?: string) {
  const ppt = new PptxGenJS();
  ppt.layout = 'LAYOUT_WIDE';
  ppt.author = 'FinSight';
  ppt.title = clean(title);
  ppt.company = '';
  ppt.theme = {headFontFace: fontFace, bodyFontFace: fontFace};
  const colors = themes[deck.theme];
  for (const [index, item] of deck.slides.entries()) {
    const issue = layoutProblem(item);
    if (issue) throw new Error(uiText("第 ") + (index + 1) + uiText(" 页") + issue);
    const page = ppt.addSlide();
    const plan = slidePlan(item);
    const accent = plan.dark ? colors.light : colors.accent;
    const muted = plan.dark ? '#c1d2df' : '#53697b';
    page.background = {color: plan.dark ? rgb(colors.deep) : 'FFFFFF'};

    const rect = (b: Box, color: string) => page.addShape(ppt.ShapeType.rect, {
      ...area(b), line: {type: 'none'}, fill: {color: rgb(color)},
    });
    function write(name: string, value: string, b: Box, font: number, color: string, options: PptxGenJS.TextPropsOptions = {}) {
      if (!value) return;
      page.addText(clean(value), {
        ...area(b), fontFace, lang: displayLocale, color: rgb(color), fontSize: font * .75,
        margin: 0, align: 'left', valign: 'top', paraSpaceBefore: 0, paraSpaceAfter: 0,
        wrap: true, fit: 'shrink', objectName: name, isTextBox: true,
        ...options,
      });
    }

    rect(box(66, 44, 10, 20), accent);
    write(uiText("栏目"), item.series || uiText("研究简报"), {...plan.marker, x: 90}, 18, accent, {bold: true, valign: 'middle'});
    write(uiText("页码"), slideNumber(index, deck.slides.length), plan.counter, 18, muted, {align: 'right', valign: 'middle'});
    if (plan.dark) {
      rect(box(1244, 0, 36, 530), colors.accent);
      rect(box(1244, 530, 36, 190), colors.light);
      rect(box(70, plan.cover ? 132 : 202, 77, 6), colors.light);
    } else rect(box(66, 191, 1148, 3), colors.accent);

    write(uiText("标题"), item.title, plan.title, plan.title.font, plan.dark ? '#ffffff' : colors.ink, {
      bold: true, align: item.align, lineSpacing: plan.title.font * .75 * plan.title.line,
    });
    write(uiText("正文"), item.body, plan.body, plan.body.font, plan.dark ? '#e6edf3' : '#283f55', {
      align: item.align, bold: item.bold, italic: item.italic, lineSpacing: plan.body.font * .75 * plan.body.line,
    });

    if (item.figure) {
      const data = imageData(item.figure.png);
      const size = await imageSize(data);
      const ratio = Math.min(plan.media.w / size.width, plan.media.h / size.height);
      const width = size.width * ratio, height = size.height * ratio;
      const x = plan.media.x + (plan.media.w - width) / 2, y = plan.media.y + (plan.media.h - height) / 2;
      page.addImage({...area(box(x, y, width, height)), data, altText: clean(item.figure.title), objectName: uiText("项目图表")});
    }
    if (item.table) {
      const grid = gridPlan(item.table, plan.media);
      const rows: PptxGenJS.TableRow[] = grid.rows.map((row, r) => grid.widths.map((_, c) => ({
        text: clean(row[c] ?? ''),
        options: {
          bold: !r, align: grid.numeric[c] ? 'right' : 'left',
          color: r ? rgb(colors.ink) : 'FFFFFF',
          fill: {color: !r ? rgb(colors.deep) : r % 2 ? 'FFFFFF' : rgb(colors.tint)},
        },
      })));
      page.addTable(rows, {
        ...area({...plan.media, h: grid.heights.reduce((a, b) => a + b, 0)}),
        objectName: uiText("研究数据表"), fontFace, lang: displayLocale, fontSize: grid.font * .75,
        margin: [inches(3), inches(grid.padding), inches(3), inches(grid.padding)], valign: 'middle',
        border: {type: 'solid', color: 'D7E1EA', pt: .5},
        colW: grid.widths.map(inches), rowH: grid.heights.map(inches), autoPage: false,
      });
    }
    write(uiText("图表说明"), plan.label, plan.caption, plan.caption.font, muted);
    rect(box(66, 649, 1148, 1), plan.dark ? '#678092' : '#cfdae3');
    write(uiText("来源"), plan.source, plan.footer, 16, muted, {valign: 'middle'});
    const editions=slideEditions(item,project);
    const notes = [item.notes, ...editions.map(e=>e.label+uiText("（需项目权限）　")+new URL(e.url,location.origin).href),
      ...plan.sources.map((value, i) => {
        const found=editions.find(e=>value.endsWith(' '+e.url));
        return uiText("来源 ") + (i + 1) + '　' + (found?value.slice(0,-found.url.length-1):value);
      })].filter(Boolean);
    if (notes.length) page.addNotes(clean(notes.join('\n\n')));
  }
  const file = await ppt.write({outputType: 'blob', compression: true});
  if (!(file instanceof Blob)) throw new Error(uiText("浏览器未能生成 PowerPoint 文件。"));
  return file;
}
