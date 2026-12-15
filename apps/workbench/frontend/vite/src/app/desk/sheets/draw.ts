import { displayLocale } from '../../../i18n/locale';
import {
  BarController, BarElement, CategoryScale, Chart, Filler, Legend, LinearScale, LineController, LineElement,
  PointElement, ScatterController, Title, Tooltip, type ChartDataset, type Plugin,
} from "chart.js";
import DataLabels from "chartjs-plugin-datalabels";
import { categoryLabel, type PlotData } from "./charts";
import type { Plot } from "./types";

Chart.register(BarController, BarElement, CategoryScale, Filler, Legend, LinearScale, LineController, LineElement,
  PointElement, ScatterController, Title, Tooltip);
const background: Plugin = {
  id: "finsightSheetBackground",
  beforeDraw({ ctx, width, height }) {
    ctx.save();
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, width, height);
    ctx.restore();
  },
};
const font = "'Segoe UI', 'Microsoft YaHei UI', system-ui, sans-serif";

// The exported bitmap is typically scaled to 16 cm on paper. Size labels
// for that final width and keep a long title inside the image.
function titleRows(canvas: HTMLCanvasElement, title: string, width: number) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return title;
  ctx.save();
  ctx.font = "600 27px " + font;
  const lines: string[] = [];
  let line = "";
  for (const ch of title) {
    if (line && ctx.measureText(line + ch).width > width - 58) {
      lines.push(line.trim());
      line = "";
    }
    line += ch;
  }
  ctx.restore();
  return [...lines, line.trim()];
}

export function draw(canvas: HTMLCanvasElement, chart: Plot, data: PlotData, exporting = false) {
  const scatter = chart.type === "scatter", shown = data.series.filter(s => !s.hidden);
  const width = exporting ? canvas.width : canvas.parentElement?.clientWidth ?? 560;
  const narrow = width < 420;
  const dense = scatter || data.categories.length * shown.length > 20;
  const exportLabel = dense ? 16 : 20;
  const compact = !exporting && (canvas.parentElement?.clientHeight ?? 0) < 180;
  const series = shown.map((s, i): ChartDataset => ({
    type: s.type === "area" ? "line" : s.type,
    label: s.name, yAxisID: s.axis, xAxisID: "x", borderColor: s.color,
    backgroundColor: s.type === "area" ? s.color + "32" : s.color,
    fill: s.type === "area", borderWidth: s.type === "bar" ? 0 : exporting ? 3 : 2,
    borderRadius: s.type === "bar" ? 2 : 0,
    pointRadius: scatter ? 4 : data.categories.length <= 36 ? 2.8 : 0, pointHoverRadius: 4,
    pointBackgroundColor: s.color,
    order: s.type === "bar" ? shown.length + i : i,
    data: scatter ? s.values.map((value, j) => value === null ? null : { x: data.xValues[j]!, y: value }) : s.values,
  }));
  const axis = (side: "left" | "right") => {
    const items = shown.filter(s => s.axis === side);
    const units = new Set(items.flatMap(s => s.units));
    const percent = items.every(s => s.percent);
    const label = (side === "left" ? chart.leftTitle : chart.rightTitle) || (units.size === 1 ? [...units][0] : "");
    return {
      type: "linear" as const, display: items.length > 0, position: side,
      beginAtZero: items.some(s => s.type === "bar" || s.type === "area"),
      title: { display: !!label, text: label, color: "#536478", font: { family: font, size: exporting ? 18 : 11 } },
      grid: { drawOnChartArea: side === "left" || !shown.some(s => s.axis === "left"), color: "#e4eaf1", drawTicks: false },
      border: { display: false },
      ticks: {
        maxTicksLimit: exporting ? 8 : compact ? 4 : 6, padding: 6, color: "#536478", font: { family: font, size: exporting ? 17 : narrow ? 10 : 11 },
        callback: (value: string | number) => {
          const n = Number(value) * (percent ? 100 : 1);
          const compact = Math.abs(n) >= 100000 ? new Intl.NumberFormat("zh-CN", { notation: "compact", maximumSignificantDigits: 5 }).format(n)
            : n.toLocaleString(displayLocale, { maximumSignificantDigits: 7 });
          return compact + (percent ? "%" : "");
        },
      },
    };
  };
  return new Chart(canvas, {
    type: "bar", data: { labels: scatter ? undefined : data.categories, datasets: series },
    plugins: [background, DataLabels],
    options: {
      maintainAspectRatio: false, responsive: !exporting, animation: false, devicePixelRatio: exporting ? 1.5 : undefined,
      interaction: { mode: scatter ? "nearest" : "index", intersect: false },
      layout: { padding: { left: 8, right: 12, bottom: 3, top: chart.labels && !exporting ? 17 : 3 } },
      plugins: {
        title: {
          display: exporting && !!chart.title, text: exporting ? titleRows(canvas, chart.title, width) : chart.title,
          align: "start", color: "#20384d", font: { family: font, size: exporting ? 27 : 14, weight: 600 }, padding: { top: 4, bottom: chart.labels ? (exporting ? 34 : 20) : 11 },
        },
        legend: {
          display: exporting && chart.legend, position: "bottom", align: "start",
          labels: { usePointStyle: true, pointStyle: "circle", boxWidth: exporting ? 12 : 8, boxHeight: exporting ? 11 : 7, padding: exporting ? 21 : 13, color: "#415468", font: { family: font, size: exporting ? 19 : 11 },
            sort: (a, b) => (a.datasetIndex ?? 0) - (b.datasetIndex ?? 0) },
        },
        tooltip: {
          callbacks: {
            label(context) {
              const s = shown[context.datasetIndex];
              return s.name + "  " + s.labels[context.dataIndex];
            },
          },
        },
        datalabels: {
          display: chart.labels ? "auto" : false, anchor: "end", align: "end", offset: 3, clamp: true,
          color: "#263c54", backgroundColor: "#ffffffe8", borderRadius: 3, padding: 2,
          font: { family: font, size: exporting ? exportLabel : 10, weight: exporting ? 600 : 400 },
          formatter: (_, ctx) => shown[ctx.datasetIndex].labels[ctx.dataIndex],
        },
      },
      scales: {
        x: {
          type: scatter ? "linear" : "category",
          title: { display: !!chart.xTitle, text: chart.xTitle, color: "#536478", font: { family: font, size: exporting ? 18 : 11 } },
          grid: { display: false }, border: { color: "#d4dde8" },
          ticks: {
            autoSkip: true, maxRotation: 0, maxTicksLimit: narrow ? 5 : exporting ? 10 : 12, color: "#536478",
            font: { family: font, size: exporting ? 18 : 11 },
            callback: scatter ? undefined : function(value) { return categoryLabel(this.getLabelForValue(Number(value)), narrow); },
          },
        }, left: axis("left"), right: axis("right"),
      },
    },
  });
}

export function chartPNG(chart: Plot, data: PlotData) {
  const canvas = document.createElement("canvas");
  canvas.width = 1080;
  const legendRows = chart.legend ? data.series.filter(s => !s.hidden).length : 0;
  canvas.height = 620 + Math.max(0, legendRows - 6) * 32;
  const instance = draw(canvas, chart, data, true);
  try { return canvas.toDataURL("image/png"); } finally { instance.destroy(); }
}
