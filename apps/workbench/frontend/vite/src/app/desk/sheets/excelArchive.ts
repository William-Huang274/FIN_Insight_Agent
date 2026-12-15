import { uiText } from '../../../i18n/locale';
import { strFromU8, strToU8, unzipSync, zipSync } from "fflate";
import { address, LIMIT } from "./addresses";
import { writeDrawing, type ChartCopy } from "./excelDrawing";
import type { ExcelLayout } from "./excelLayout";
import type { Format } from "./types";

// SheetJS CE writes the workbook, numbers, formulas, notes and relationships. It does not
// serialize fonts/fills/alignment, panes or print setup. Extend ONLY the fresh writer output.
// Never pass imported archives or unescaped user strings through this step.
function collection(xml: string, tag: "fonts" | "fills" | "cellXfs") {
  const part = new RegExp("<" + tag + ' count="(\\d+)">([\\s\\S]*?)</' + tag + ">").exec(xml);
  if (!part) throw new Error(uiText("无法识别 Excel 样式表，请检查导出组件版本"));
  // Every cell receives a fresh style below. Retain the default xf only, so appending a
  // comparison sheet never shifts the model's style indices when it introduces new formats.
  const keep = tag === "cellXfs" ? part[2].match(/^<xf\b[^>]*\/>/)?.[0] : part[2];
  if (!keep) throw new Error(uiText("无法保留 Excel 默认样式，请检查导出组件版本"));
  const count = tag === "cellXfs" ? 1 : Number(part[1]), added = new Map<string, number>();
  return {
    original: part[2],
    index(entry: string) {
      if (!added.has(entry)) added.set(entry, count + added.size);
      return added.get(entry)!;
    },
    append(data: string) {
      const content = keep + Array.from(added.keys()).join("");
      return data.replace(part[0], () => "<" + tag + ' count="' + (count + added.size) + '">' + content + "</" + tag + ">");
    },
  };
}

function rgb(value?: string) {
  return value && /^#[a-f0-9]{6}$/i.test(value) ? "FF" + value.slice(1).toUpperCase() : undefined;
}

function styleCatalog(xml: string) {
  const fonts = collection(xml, "fonts"), fills = collection(xml, "fills"), xfs = collection(xml, "cellXfs");
  const numbers = Array.from(xfs.original.matchAll(/<xf\b[^>]*\bnumFmtId="(\d+)"/g), match => match[1]);
  function style(base: number, wrap: boolean, format: Format = {}) {
    const number = numbers[base];
    if (number === undefined) throw new Error(uiText("无法保留 Excel 数值格式，请检查导出组件版本"));
    const ink = rgb(format.color), bg = rgb(format.fill);
    const font = !ink && !format.bold && !format.italic ? 0 : fonts.index(
      "<font>" + (format.bold ? "<b/>" : "") + (format.italic ? "<i/>" : "") +
      '<sz val="11"/>' + (ink ? '<color rgb="' + ink + '"/>' : '<color theme="1"/>') +
      '<name val="Calibri"/><family val="2"/></font>');
    const fill = !bg ? 0 : fills.index('<fill><patternFill patternType="solid"><fgColor rgb="' + bg +
      '"/><bgColor indexed="64"/></patternFill></fill>');
    const numeric = format.number === "number" || format.number === "percent" || format.number === "accounting";
    const side = format.align === "left" || format.align === "center" || format.align === "right" ?
      format.align : wrap && !numeric ? "left" : "right";
    const align = ' horizontal="' + side + '"' + (side === "center" ? "" : ' indent="1"');
    return xfs.index('<xf numFmtId="' + number + '" fontId="' + font + '" fillId="' + fill +
      '" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyAlignment="1">' +
      '<alignment vertical="center"' + align + (wrap ? ' wrapText="1"' : "") + "/></xf>");
  }
  return { style, finish: () => xfs.append(fills.append(fonts.append(xml))).replace('<sz val="12"/>', '<sz val="11"/>') };
}

function pane(layout: ExcelLayout) {
  const split = (n: number, max: number) => Number.isInteger(n) && n > 0 && n < max ? n : 0;
  const r = split(layout.freezeRows, LIMIT.rows), c = split(layout.freezeCols, LIMIT.cols);
  if (!r && !c) return "";
  const target = address({ r, c }), side = r && c ? "bottomRight" : r ? "bottomLeft" : "topRight";
  return "<pane" + (c ? ' xSplit="' + c + '"' : "") + (r ? ' ySplit="' + r + '"' : "") +
    ' topLeftCell="' + target + '" activePane="' + side + '" state="frozen"/>' +
    (r && c ? '<selection pane="topRight"/><selection pane="bottomLeft"/>' : "") +
    '<selection pane="' + side + '" activeCell="' + target + '" sqref="' + target + '"/>';
}

function printSetup(plan: ExcelLayout["print"]) {
  const { paper, landscape, fitHeight, breaks } = plan;
  const scaling = breaks.length ? ' scale="76"' : ' fitToWidth="1" fitToHeight="' + fitHeight + '"';
  const pages = breaks.length ? '<colBreaks count="' + breaks.length + '" manualBreakCount="' + breaks.length + '">' +
    breaks.map(c => '<brk id="' + c + '" min="0" max="1048575" man="1"/>').join("") + "</colBreaks>" : "";
  return '<pageSetup paperSize="' + paper + '" orientation="' + (landscape ? "landscape" : "portrait") +
    '" pageOrder="overThenDown" cellComments="none"' + scaling + "/>" +
    "<headerFooter><oddFooter>&amp;L&amp;A&amp;R第 &amp;P / &amp;N 页</oddFooter></headerFooter>" + pages;
}

export function formatExcel(buffer: ArrayBuffer, layouts: ExcelLayout[], drawing: ChartCopy) {
  const zip = unzipSync(new Uint8Array(buffer)), catalog = styleCatalog(strFromU8(zip["xl/styles.xml"]));
  for (const [index, layout] of layouts.entries()) {
    const file = "xl/worksheets/sheet" + (index + 1) + ".xml";
    const xml = strFromU8(zip[file]);
    if (!xml.includes('<sheetView workbookViewId="0"/>') || !xml.includes("<pageMargins ") || /<sheetPr\b/.test(xml)) {
      throw new Error(uiText("无法识别 Excel 工作表结构，请检查导出组件版本"));
    }
    const fit = layout.print.breaks.length ? 0 : 1;
    const updated = xml
      .replace("<dimension ", '<sheetPr><pageSetUpPr fitToPage="' + fit + '"/></sheetPr><dimension ')
      .replace('<sheetView workbookViewId="0"/>', '<sheetView workbookViewId="0">' + pane(layout) + "</sheetView>")
      .replace(/<pageMargins [^>]*\/>/, m => m + printSetup(layout.print))
      .replace(/<c r="([A-Z]+\d+)"([^<>]*?)(\/?)>/g, (_, key: string, attrs: string, slash: string) => {
        const index = Number(/ s="(\d+)"/.exec(attrs)?.[1] ?? 0);
        const style = catalog.style(index, / t="(?:s|str)"/.test(attrs), layout.formats.get(key));
        return '<c r="' + key + '" s="' + style + '"' + attrs.replace(/ s="\d+"/, "") + slash + ">";
      });
    zip[file] = strToU8(updated);
  }
  zip["xl/styles.xml"] = strToU8(catalog.finish());
  writeDrawing(zip, drawing);
  return zipSync(zip, { level: 4 }).buffer as ArrayBuffer;
}
