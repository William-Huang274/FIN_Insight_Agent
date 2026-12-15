import { uiText } from '../../../i18n/locale';
import type { Content, Figure } from "../EditorBridge";
import { calculate } from "./calculation";
import { chartKinds, plotData, type PlotData } from "./charts";
import type { Plot, Worksheet } from "./types";
import { loadBook } from "./workbook";

export async function renderFigure(sheet: Worksheet, chart: Plot, data: PlotData): Promise<Figure> {
  if (data.error) throw new Error(data.error);
  const { chartPNG } = await import("./draw");
  const sources = data.sources.map(s => [s.title, s.period, s.unit, s.ref, s.url].filter(Boolean).join(" · "));
  return {
    sheetId: sheet.id, plotId: chart.id,
    title: chart.title || sheet.name + " " + chartKinds[chart.type],
    source: [sheet.name + "!" + chart.range, data.provenance, ...data.warnings, ...new Set(sources)].filter(Boolean).join("\n"),
    png: chartPNG(chart, data),
  };
}

export function locatePlot(sheets: Worksheet[], previous: Figure) {
  const legacy = !previous.sheetId && !previous.plotId;
  const address = previous.source?.split(/\r?\n/)[0];
  // Never substitute an unrelated chart when a referenced chart was removed.
  // Older snapshots can be matched only by an unambiguous title and range.
  const matches = sheets.flatMap(sheet => sheet.charts.filter(chart => legacy
    ? sheet.name + "!" + chart.range === address &&
      (chart.title || sheet.name + " " + chartKinds[chart.type]) === previous.title
    : sheet.id === previous.sheetId && chart.id === previous.plotId
  ).map(chart => ({sheet, chart})));
  if (matches.length !== 1) throw new Error(uiText("无法唯一定位原图。请回到工作簿选图，另存到图库。"));
  return matches[0];
}

export async function redrawFigure(data: Content, previous: Figure) {
  const book = loadBook(data);
  const {sheet, chart} = locatePlot(book.sheets, previous);
  return renderFigure(sheet, chart, plotData(sheet, chart, calculate(book)));
}
