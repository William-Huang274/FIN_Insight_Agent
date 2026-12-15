import { uiText } from '../../../i18n/locale';
import * as XLSX from "@e965/xlsx";
import { strFromU8, strToU8 } from "fflate";
import { quoteSheet } from "./addresses";
import type { Calculation } from "./calculation";
import { nativeChart, xmlText, type NativeChart } from "./excelCharts";
import type { ExcelLayout } from "./excelLayout";
import type { Worksheet } from "./types";
import { uniqueName } from "./workbook";

const rows = 19, columns = 14;
const relationships = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const drawing = "http://schemas.openxmlformats.org/drawingml/2006/";
const xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
const link = (id: number, type: string, target: string) => '<Relationship Id="rId' + id + '" Type="' +
  relationships + "/" + type + '" Target="' + target + '"/>';
const rels = (entries: string) => strToU8(xml + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
  entries + "</Relationships>");
const override = (part: string, kind: string) => '<Override PartName="/xl/' + part +
  '" ContentType="application/vnd.openxmlformats-officedocument.drawing' + kind + '+xml"/>';
const marker = (row: number, column: number) => '<xdr:col>' + column + '</xdr:col><xdr:colOff>0</xdr:colOff>' +
  '<xdr:row>' + row + '</xdr:row><xdr:rowOff>0</xdr:rowOff>';

function anchor(chart: NativeChart, i: number) {
  return '<xdr:twoCellAnchor><xdr:from>' + marker(i * rows + 1, 0) + '</xdr:from><xdr:to>' +
    marker((i + 1) * rows - 1, columns) + '</xdr:to><xdr:graphicFrame macro=""><xdr:nvGraphicFramePr>' +
    '<xdr:cNvPr id="' + (i + 2) + '" name="图 ' + (i + 1) + '" descr="' + xmlText(chart.title + " · " + chart.source) +
    '"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>' +
    '<a:graphic><a:graphicData uri="' + drawing + 'chart"><c:chart xmlns:c="' + drawing + 'chart" r:id="rId' + (i + 1) +
    '"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>';
}

export type ChartCopy = { index: number; name: string; charts: NativeChart[]; skipped: string[] };

// Append a dedicated worksheet so no data, notes, scenario columns or print ranges are displaced.
export function prepareDrawing(book: XLSX.WorkBook, sheets: Worksheet[], calc: Calculation, layouts: ExcelLayout[]): ChartCopy {
  const index = book.SheetNames.length;
  const charts: NativeChart[] = [], skipped: string[] = [];
  for (const sheet of sheets) for (const plot of sheet.charts) {
    const item = nativeChart(sheet, plot, calc, book.Sheets[sheet.name]);
    if (typeof item === "string") skipped.push(sheet.name + " · " + plot.title + " (" + item + ")");
    else charts.push(item);
  }
  if (!charts.length) return { index, name: "", charts, skipped };
  const name = uniqueName(sheets, "研究图表");
  const page: XLSX.WorkSheet = {
    "!cols": Array.from({ length: columns }, () => ({ width: 10 })),
    "!rows": Array.from({ length: charts.length * rows }, () => ({ hpt: 24 })),
    "!merges": charts.map((_, i) => ({ s: { r: i * rows, c: 0 }, e: { r: i * rows, c: columns - 1 } })),
    "!ref": "A1:N" + charts.length * rows,
    "!margins": { left: 0.33, right: 0.33, top: 0.38, bottom: 0.55, header: 0.17, footer: 0.23 },
  };
  const formats: ExcelLayout["formats"] = new Map();
  const areas = charts.map((chart, i) => {
    const top = i * rows + 1, key = "A" + top;
    page[key] = { t: "s", v: "图 " + (i + 1) + "     数据区域    " + chart.source };
    formats.set(key, { bold: true, color: "#294b6e" });
    return quoteSheet(name) + "$A$" + top + ":$N$" + ((i + 1) * rows);
  });
  XLSX.utils.book_append_sheet(book, page, name);
  book.Workbook!.Names!.push({ Name: "_xlnm.Print_Area", Sheet: index, Ref: areas.join(",") });
  layouts.push({ freezeCols: 0, freezeRows: 0, formats, print: { paper: 9, landscape: true, fitHeight: 1, breaks: [] } });
  return { index, name, charts, skipped };
}

// Exclusively serializes the last worksheet just built above. Existing VML/comments stay in their own parts.
export function writeDrawing(zip: Record<string, Uint8Array>, copy: ChartCopy) {
  if (!copy.charts.length) return;
  const number = copy.index + 1, file = "xl/worksheets/sheet" + number + ".xml";
  const sheet = strFromU8(zip[file]), rel = "xl/worksheets/_rels/sheet" + number + ".xml.rels";
  const types = strFromU8(zip["[Content_Types].xml"]);
  if (zip[rel] || zip["xl/drawings/drawing1.xml"] || zip["xl/charts/chart1.xml"] ||
    !sheet.endsWith("</worksheet>") || !types.includes("</Types>")) throw new Error(uiText("无法识别图表导出结构，请检查工作簿"));
  zip[file] = strToU8(sheet.replace('sheetView workbookViewId="0"', 'sheetView workbookViewId="0" showGridLines="0"')
    .replace("</worksheet>", '<drawing xmlns:r="' + relationships + '" r:id="rId1"/></worksheet>'));
  zip[rel] = rels(link(1, "drawing", "../drawings/drawing1.xml"));
  let overrides = override("drawings/drawing1.xml", ""), links = "";
  copy.charts.forEach((chart, i) => {
    const path = "charts/chart" + (i + 1) + ".xml";
    zip["xl/" + path] = strToU8(xml + chart.xml);
    links += link(i + 1, "chart", "../" + path);
    overrides += override(path, "ml.chart");
  });
  zip["xl/drawings/drawing1.xml"] = strToU8(xml + '<xdr:wsDr xmlns:xdr="' + drawing + 'spreadsheetDrawing" xmlns:a="' +
    drawing + 'main" xmlns:r="' + relationships + '">' + copy.charts.map(anchor).join("") + "</xdr:wsDr>");
  zip["xl/drawings/_rels/drawing1.xml.rels"] = rels(links);
  zip["[Content_Types].xml"] = strToU8(types.replace("</Types>", overrides + "</Types>"));
}
