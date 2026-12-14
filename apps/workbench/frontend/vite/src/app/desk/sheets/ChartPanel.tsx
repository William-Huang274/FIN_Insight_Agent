import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftRight, ChartArea, ChartColumn, ChartLine, ChartNoAxesCombined, ChartScatter, Download,
  ImagePlus, Maximize2, Minimize2, PencilLine, Plus, Trash2, X,
} from "lucide-react";
import { parseRange, rangeName, type Region } from "./addresses";
import { chartKinds, plotData, type PlotData } from "./charts";
import { Dialog } from "./Dialog";
import type { Calculation } from "./calculation";
import type { Plot, SeriesStyle, Worksheet } from "./types";
import type { Figure } from "../EditorBridge";
import { renderFigure } from "./figure";

type DataProps = {
  sheet: Worksheet; calc: Calculation; chart: Plot;
};
const icons = { bar: ChartColumn, line: ChartLine, area: ChartArea, scatter: ChartScatter, mixed: ChartNoAxesCombined };

function Preview({ chart, data }: { chart: Plot; data: PlotData }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let cancelled = false;
    let cleanup: () => void;
    setError("");
    if (!data.error) {
      import("./draw").then(({ draw }) => {
        if (!canvas.current || cancelled) return;
        const instance = draw(canvas.current, chart, data);
        cleanup = () => instance.destroy();
      }).catch(() => { if (!cancelled) setError("图表绘制未完成，请检查数据范围或重试"); });
    }
    return () => { cancelled = true; cleanup?.(); };
  }, [chart, data]);
  return <div className="fsx-preview">
    {chart.title && <strong className="fsx-plot-title" title={chart.title}>{chart.title}</strong>}
    <div className="fsx-canvas">
      {data.error || error ? <div className="fsx-empty" role="status"><ChartColumn size={25} />{data.error || error}</div> :
        <canvas ref={canvas} role="img" aria-label={chart.title + "，" + chartKinds[chart.type] + "，数据区域 " + chart.range} />}
    </div>
    {!data.error && chart.legend && <div className="fsx-legend" aria-label="系列图例" role="list">
      {data.series.filter(s => !s.hidden).map(s => <span role="listitem" key={s.index} title={s.name + " · " + (s.axis === "right" ? "右轴" : "左轴")}>
        <i style={{ background: s.color }} />{s.name}
      </span>)}
    </div>}
    {data.warnings.length > 0 && <div className="fsx-caution" title={data.warnings.join("；")}>{data.warnings.join(" · ")}</div>}
  </div>;
}

type ChartPanelProps = DataProps & {
  readOnly: boolean; pick: (id: string) => void; edit: () => void; create: () => void; remove: () => void;
  close: () => void; onFigure: (image: Figure) => void | Promise<void>; notify: (msg: string) => void;
};

export function ChartPanel({ sheet, calc, chart, readOnly, pick, edit, create, remove, close, onFigure, notify }: ChartPanelProps) {
  const data = useMemo(() => plotData(sheet, chart, calc), [chart, sheet, calc]);
  const [working, setWorking] = useState<"saving" | "exporting" | "">("");
  const [expanded, enlarge] = useState(false);
  async function image(toLibrary: boolean) {
    if (working || data.error) return;
    setWorking(toLibrary ? "saving" : "exporting");
    try {
      const figure = await renderFigure(sheet, chart, data);
      if (toLibrary) await onFigure(figure);
      else {
        const anchor = document.createElement("a");
        anchor.href = figure.png; anchor.download = figure.title.replace(/[<>:"/\\|?*]/g, "-") + ".png";
        anchor.click();
      }
    } catch { notify("图片导出未完成，请检查浏览器设置或缩小范围"); }
    finally { setWorking(""); }
  }
  return <section className={"fsx-chart" + (expanded ? " is-expanded" : "")} aria-label="图表预览"
    onKeyDown={e => { if (expanded && e.key === "Escape") { e.stopPropagation(); enlarge(false); } }}>
    <div className="fsx-chartbar">
      <select aria-label="选择图表" value={chart.id} onChange={e => pick(e.target.value)}>
        {sheet.charts.map((c, i) => <option key={c.id} value={c.id}>{c.title || "图表 " + (i + 1)}</option>)}
      </select>
      {!readOnly && <>
        <button type="button" onClick={create} aria-label="新增图表" title="从当前选区新增图表"><Plus size={15} /></button>
        <button type="button" onClick={edit} aria-label="编辑图表" title="编辑图表"><PencilLine size={14} /><span>编辑</span></button>
        <button type="button" onClick={() => image(true)} disabled={!!data.error || !!working} title="将当前图表的 PNG 快照加入项目图库" aria-label="加入图库"><ImagePlus size={15} /><span>{working === "saving" ? "入库中…" : "加入图库"}</span></button>
      </>}
      <button type="button" onClick={() => image(false)} disabled={!!data.error || !!working} title="下载高清 PNG" aria-label="下载图表 PNG"><Download size={15} /></button>
      <button type="button" onClick={() => enlarge(!expanded)} aria-label={expanded ? "还原分栏" : "放大图表"} title={expanded ? "还原分栏" : "放大图表"}>
        {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
      </button>
      {!readOnly && <button type="button" onClick={remove} aria-label="删除图表" title="删除图表"><Trash2 size={15} /></button>}
      <button type="button" onClick={close} aria-label="收起图表" title="收起图表"><X size={15} /></button>
    </div>
    <Preview chart={chart} data={data} />
  </section>;
}

export function ChartDesigner({ sheet, calc, chart, selected, save, close }: DataProps & {
  selected: Region; save: (chart: Plot) => void; close: () => void;
}) {
  const [draft, set] = useState(chart);
  const data = useMemo(() => plotData(sheet, draft, calc), [draft, sheet, calc]);
  const patch = (next: Partial<Plot>) => set({ ...draft, ...next });
  const style = (index: number, next: SeriesStyle) => patch({ series: { ...draft.series, [index]: { ...draft.series[index], ...next } } });
  const horizontal = draft.layout === "rows";
  const isNew = !sheet.charts.some(c => c.id === chart.id);
  return <Dialog title={isNew ? "创建图表" : "编辑图表"} className="fsx-chart-dialog" close={close}>
    <div className="fsx-designer">
      <div className="fsx-config">
        <label>图表标题<input value={draft.title} maxLength={100} placeholder="填写图表标题" onChange={e => patch({ title: e.target.value })} /></label>
        <div className="fsx-types" role="group" aria-label="图表类型">
          {(Object.keys(chartKinds) as Plot["type"][]).map(type => {
            const Icon = icons[type];
            return <button key={type} type="button" aria-pressed={draft.type === type} onClick={() => patch({
              type, categories: type === "scatter" ? true : draft.categories,
            })}><Icon size={20} />{chartKinds[type]}</button>;
          })}
        </div>
        <div className="fsx-line">
          <label>数据区域<input aria-label="图表数据区域" value={draft.range} onChange={e => patch({ range: e.target.value.toUpperCase() })} /></label>
          <button type="button" onClick={() => patch({ range: rangeName(selected) })} title={"当前选区 " + rangeName(selected)}>用选区</button>
          <button type="button" onClick={() => patch({ layout: horizontal ? "columns" : "rows", series: {} })} title="交换分类和系列，重置系列设置"><ArrowLeftRight size={14} />切换行列</button>
        </div>
        <div className="fsx-options">
          <label><input type="checkbox" checked={draft.headers} onChange={e => patch({ headers: e.target.checked })} />{horizontal ? "首列" : "首行"}为系列名</label>
          <label><input type="checkbox" checked={draft.categories} onChange={e => patch({ categories: e.target.checked })} />{horizontal ? "首行" : "首列"}为横轴</label>
        </div>
        <h4>系列与坐标轴</h4>
        {data.series.map((s, i) => <div key={s.index} className="fsx-series">
          <input type="checkbox" checked={!s.hidden} aria-label={"显示系列 " + (i + 1)} onChange={e => style(s.index, { hidden: !e.target.checked })} />
          <input type="color" value={s.color} aria-label={"系列颜色 " + (i + 1)} onChange={e => style(s.index, { color: e.target.value })} />
          <input aria-label={"系列名称 " + (i + 1)} value={draft.series[s.index]?.name ?? ""} maxLength={60} placeholder={s.name} title={s.name}
            onChange={e => style(s.index, { name: e.target.value })} />
          {draft.type === "mixed" && <select aria-label={"系列图形 " + (i + 1)} value={s.type} onChange={e => style(s.index, { type: e.target.value as SeriesStyle["type"] })}>
            <option value="bar">柱状</option><option value="line">折线</option><option value="area">面积</option>
          </select>}
          <select aria-label={"系列坐标轴 " + (i + 1)} value={s.axis} onChange={e => style(s.index, { axis: e.target.value as SeriesStyle["axis"] })}>
            <option value="left">左轴</option><option value="right">右轴</option>
          </select>
        </div>)}
        {!data.series.length && <small>选择包含数值的区域后，可以逐个设置系列。</small>}
        <h4>标注</h4>
        <div className="fsx-options">
          <label><input type="checkbox" checked={draft.legend} onChange={e => patch({ legend: e.target.checked })} />显示图例</label>
          <label><input type="checkbox" checked={draft.labels} onChange={e => patch({ labels: e.target.checked })} />数据标签</label>
        </div>
        <div className="fsx-line">
          <label>横轴<input maxLength={40} placeholder="期间" value={draft.xTitle ?? ""} onChange={e => patch({ xTitle: e.target.value })} /></label>
          <label>左轴<input maxLength={40} placeholder="金额单位" value={draft.leftTitle ?? ""} onChange={e => patch({ leftTitle: e.target.value })} /></label>
          <label>右轴<input maxLength={40} placeholder="比率" value={draft.rightTitle ?? ""} onChange={e => patch({ rightTitle: e.target.value })} /></label>
        </div>
      </div>
      <Preview chart={draft} data={data} />
    </div>
    <div className="fsx-actions">
      <small>图表随表格更新。图库保留加入时的快照。</small>
      <button type="button" onClick={close}>取消</button>
      <button type="button" className="fsx-primary" disabled={!!data.error} onClick={() => {
        const range = parseRange(draft.range);
        if (range) save({ ...draft, title: draft.title.trim(), range: rangeName(range) });
      }}>{isNew ? "插入图表" : "保存图表"}</button>
    </div>
  </Dialog>;
}
