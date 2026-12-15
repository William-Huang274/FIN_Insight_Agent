import { uiText } from '../../../i18n/locale';
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDownToLine, ArrowUpFromLine, ExternalLink, FileSpreadsheet, RefreshCw } from "lucide-react";
import type { TableSeed, TableSource } from "../EditorBridge";
import { ExtraMedia } from "../MediaContext";
import { display, isFormula, type Calculation } from "./calculation";
import { FormulaError, FUNCTIONS } from "./formulas";
import { Dialog, download, errorText } from "./Dialog";
import { fromSeed, refreshMatches, refreshSeed, uniqueName } from "./workbook";
import type { FileRequest, ImportResult } from "./fileWorker";
import { runFileTask } from "./fileTask";
import type { ScenarioDelivery } from "./scenarioFile";
import type { Cell, Workbook, Worksheet } from "./types";

export function origin(cell?: Cell) {
  if (!cell || !cell.raw) return uiText("空白");
  if (isFormula(cell)) return cell.kind === "ai" ? uiText("助手公式") : cell.kind === "import" ? uiText("导入公式") : uiText("公式");
  if (cell.kind === "source") return uiText("来源数据");
  if (cell.kind === "import") return uiText("导入值");
  if (cell.kind === "ai") return uiText("助手建议");
  return cell.sourceAddress ? uiText("手工调整") : uiText("手工输入");
}

function Source({ source }: { source: TableSource }) {
  const safe = /^(?:https?:\/\/|\/(?![\/\\]))/i.test(source.url ?? "");
  return <div className="fsx-source">
    {safe ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}<ExternalLink size={13} /></a> : <b>{source.title}</b>}
    <small>{[source.period, source.unit, source.ref].filter(Boolean).join(" · ")}</small>
    {source.url && <small>{source.url}</small>}
  </div>;
}

export function CellDetails({ sheet, current, calc, jump, close, restore, readOnly }: {
  sheet: Worksheet; current: string; calc: Calculation; close: () => void; readOnly: boolean;
  jump: (target: Worksheet, key: string) => void; restore: () => void;
}) {
  const cell = sheet.cells[current], value = calc.get(sheet, current);
  const links = calc.inputs(sheet, current), leaves = calc.leaves(sheet, current);
  const [all, setAll] = useState(false);
  const dependencies = all ? leaves : links;
  const [limit, setLimit] = useState(80);
  return <Dialog title={sheet.name + "!" + current + " · " + origin(cell)} close={close}>
    <div className="fsx-body">
      <div className="fsx-raw">{cell?.raw || uiText("空白")}</div>
      {isFormula(cell) && <p>{uiText("计算值") + " "}{display(value, cell?.format) || uiText("空白")}</p>}
      {value instanceof FormulaError && <p className="fsx-error">{value.message}</p>}
      {cell?.note && <p>{cell.note}</p>}
      {cell?.sourceAddress && <div className="fsx-line">
        <span>{sheet.seedTitle}{" " + uiText("· 原地址") + " "}{cell.sourceAddress}{" " + uiText("· 原值") + " "}{String(cell.original ?? "空白")}</span>
        {cell.kind !== "source" && !readOnly && <button type="button" onClick={restore}>{uiText("恢复来源值")}</button>}
      </div>}
      {cell?.source && <Source source={cell.source} />}
      {!!links.length && <>
        <h4>{uiText("公式引用")}</h4>
        <div className="fsx-options">
          <button type="button" aria-pressed={!all} onClick={() => setAll(false)}>{uiText("直接引用 ·") + " "}{links.length}</button>
          <button type="button" aria-pressed={all} onClick={() => setAll(true)}>{uiText("追溯输入 ·") + " "}{leaves.length}</button>
        </div>
        {dependencies.slice(0, limit).map(({ sheet: target, key }, i) => {
          const dep = target.cells[key];
          return <div className="fsx-dependency" key={i}>
            <button type="button" title={uiText("定位单元格")} onClick={() => jump(target, key)}>{target.name}!{key}</button>
            <span>{display(calc.get(target, key), dep?.format) || uiText("空白")}</span>
            <small>{origin(dep)}</small>
            {dep?.source && <Source source={dep.source} />}
          </div>;
        })}
        {dependencies.length > limit && <button type="button" onClick={() => setLimit(limit + 80)}>{uiText("继续显示")}</button>}
      </>}
      {!cell?.source && !!sheet.sources?.length && <>
        <h4>{uiText("所在工作表的资料")}</h4>
        {sheet.sources.slice(0, limit).map((source, i) => <Source key={i} source={source} />)}
        {sheet.sources.length > limit && <button type="button" onClick={() => setLimit(limit + 80)}>{uiText("更多来源")}</button>}
      </>}
    </div>
  </Dialog>;
}

export function FunctionDialog({ close, insert, readOnly }: { close: () => void; readOnly: boolean; insert: (raw: string) => void }) {
  return <Dialog title={uiText("公式与函数")} close={close}>
    <div className="fsx-body">
      <p>{uiText("输入等号开始计算。选择函数后，可以在表格中单击或拖选引用范围。用英文逗号分隔参数。")}</p>
      <div className="fsx-raw">=SUM(B2:B8)　=IF(C2=0,"",D2/C2)　='收入'!B2*$B$1</div>
      <p>{uiText("支持加减乘除、乘方、百分号、比较和文本连接。$ 可锁定复制时的行或列。")}</p>
      <div className="fsx-funcs">
        {Object.entries(FUNCTIONS).map(([key, label]) => <button type="button" key={key} disabled={readOnly}
          onClick={() => insert("=" + key + "()")}><b>{key}</b><small>{label}</small></button>)}
      </div>
      <p>{uiText("NPV 按每期期末现金流折现，初始投入需单独加减。请核对期间、币种和计量口径。")}</p>
    </div>
  </Dialog>;
}

export function TableDialog({ tables, book, sheet, add, refresh, close }: {
  tables: TableSeed[]; book: Workbook; sheet: Worksheet; add: (next: Worksheet) => boolean; refresh: (next: Worksheet) => boolean; close: () => void;
}) {
  const media = useContext(ExtraMedia);
  const available = (media?.entries ?? []).filter(e => e.kind === "sheet");
  const [target, setTarget] = useState(""), [loading, setLoading] = useState(false);
  const pending = available.find(e => e.id === target) ?? available[0];
  const [picked, choose] = useState<{ id?: string; sheetId?: string; index?: number }>();
  const [error, setError] = useState(""), [limit, more] = useState(8);
  const match = (t: TableSeed) => refreshMatches(sheet, t);
  const preferred = tables.findIndex(match);
  const found = picked?.id ? tables.findIndex(t => t.originId === picked.id && (!picked.sheetId || t.sheetId === picked.sheetId)) : picked?.index;
  const index = found !== undefined && found >= 0 && tables[found] ? found : Math.max(0, preferred);
  const table = tables[index];
  async function load() {
    if (!media || !pending || loading) return;
    setLoading(true); setError("");
    try {
      await media.select(pending);
      choose({ id: pending.id, sheetId: sheet.upstream?.id === pending.id ? sheet.upstream.sheetId : undefined });
      setTarget(""); more(8);
    } catch (e) { setError(errorText(e)); }
    finally { setLoading(false); }
  }
  const result = useMemo(() => {
    if (!table || !refreshMatches(sheet, table)) return;
    if (tables.filter(t => refreshMatches(sheet, t)).length > 1) {
      return { error: "存在多张同名来源表，无法确认原始身份。请先导入新工作表核对。" };
    }
    try { return { preview: refreshSeed(sheet, table) }; } catch (e) { return { error: errorText(e) }; }
  }, [table, tables, sheet]);
  const preview = result?.preview;
  return <Dialog title={uiText("从项目表格取数")} close={close} className="fsx-tables">
    <div className="fsx-body">
      {pending && <div className="fsx-line">
        <label>{uiText("其他项目工作簿")}<select aria-label={uiText("其他项目工作簿")} value={pending.id} disabled={loading} onChange={e => setTarget(e.target.value)}>
          {available.map(entry => <option key={entry.id} value={entry.id}>{entry.title} · v{entry.revision} · {entry.id.slice(-6)}</option>)}
        </select></label>
        <button type="button" onClick={load} disabled={loading}>{loading ? uiText("载入中…") : uiText("载入工作簿")}</button>
      </div>}
      {!table ? <p>{pending ? uiText("先载入一份工作簿，再选择其中的工作表。请先保存来源表的修改。") : uiText("当前项目暂无其他可用表格。可导入 XLSX 文件，或在表格中直接粘贴数据。")}</p> : <>
        <label>{uiText("数据表")}<select aria-label={uiText("数据表")} value={index} disabled={loading} onChange={e => {
          const next = Number(e.target.value);
          choose({ index: next, id: tables[next].originId, sheetId: tables[next].sheetId });
          more(8); setError("");
        }}>
          {tables.map((t, i) => <option key={i} value={i}>{t.title}{t.originRevision ? " · v" + t.originRevision : ""} · {t.rows.length}{" " + uiText("行")}{tables.some((other, j) => i !== j && other.title === t.title) ? " · " + (t.originId?.slice(-6) || i + 1) : ""}</option>)}
        </select></label>
        <div className="fsx-scroll">
          <table aria-label={uiText("来源表预览")}><tbody>
            {table.rows.slice(0, 7).map((row, r) => <tr key={r}>{row.slice(0, 8).map((value, c) => <td key={c}>{value ?? ""}</td>)}</tr>)}
          </tbody></table>
        </div>
        <small>{uiText("预览前 7 行、8 列。新建工作表将保留完整数据和可用的来源标注。")}</small>
        {table.sources?.slice(0, 3).map((source, i) => <Source key={i} source={source} />)}
        {preview && <div className="fsx-highlight">
          <strong>{uiText("可刷新") + " "}{preview.changed}{" " + uiText("格")}</strong>
          <p>{uiText("跳过") + " "}{preview.edited}{" " + uiText("个手工改动和") + " "}{preview.conflicts}{" " + uiText("个口径或位置冲突。只更新已关联的单元格，新增期间请另建工作表。")}</p>
          {!!preview.changed && <div className="fsx-scroll"><table aria-label={uiText("刷新差异")}>
            <thead><tr><th>{uiText("位置")}</th><th>{uiText("原值")}</th><th>{uiText("新值")}</th><th>{uiText("期间与单位")}</th></tr></thead>
            <tbody>{preview.changes.slice(0, limit).map(c => <tr key={c.key}>
              <th>{c.key}</th><td>{c.before}</td><td>{c.before !== c.after ? c.after : uiText("仅来源更新")}</td>
              <td>{[c.source?.period, c.source?.unit].filter(Boolean).join(" · ")}</td>
            </tr>)}</tbody>
          </table></div>}
          {preview.changed > limit && <button type="button" onClick={() => more(limit + 40)}>{uiText("显示更多差异")}</button>}
        </div>}
      </>}
      {(error || result?.error) && <p className="fsx-error" role="alert">{error || result?.error}</p>}
    </div>
    {table && <div className="fsx-actions">
      {preview && <button type="button" disabled={loading || !preview.changed} onClick={() => {
        if (refresh(preview.sheet)) media?.inserted(table);
      }}><RefreshCw size={14} />{uiText("刷新当前表")}</button>}
      <button type="button" className="fsx-primary" disabled={loading} onClick={() => {
        try { if (add(fromSeed(table, uniqueName(book.sheets, table.title)))) media?.inserted(table); } catch (e) { setError(errorText(e)); }
      }}>{uiText("导入新工作表")}</button>
    </div>}
  </Dialog>;
}

const mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
export function FileDialog({ book, title, readOnly, close, adopt }: {
  book: Workbook; title: string; readOnly: boolean; close: () => void; adopt: (next: Workbook) => void;
}) {
  const [preview, show] = useState<ImportResult>();
  const [message, notify] = useState(""), [busy, loading] = useState(false);
  const [picked, choose] = useState<string[]>([]);
  const saved = book.sheets.flatMap(sheet => sheet.scenarios.map(s => ({
    id: JSON.stringify([sheet.id, s.id]), sheet: sheet.name, scenario: s, ref: { sheetId: sheet.id, scenarioId: s.id },
  })));
  const selected = saved.filter(s => picked.includes(s.id));
  function deliver(mode: ScenarioDelivery["mode"], all = false) {
    void run(undefined, { mode, title, selected: (all ? saved : selected).map(s => s.ref) });
  }
  const input = useRef<HTMLInputElement>(null);
  const worker = useRef<AbortController | null>(null);
  useEffect(() => () => { worker.current?.abort(); }, []);
  async function run(file?: File, delivery?: ScenarioDelivery) {
    if (busy) return;
    show(undefined); notify(""); loading(true);
    try {
      if (file && file.size > 5 * 1024 * 1024) throw new Error(uiText("文件超过 5 MiB，请先另存精简副本"));
      const task = new AbortController();
      worker.current = task;
      const request: FileRequest = { book, delivery };
      if (file) request.file = { name: file.name, data: new Uint8Array(await file.arrayBuffer()) };
      const result = await runFileTask(request, task.signal);
      if (worker.current !== task) return;
      if ("book" in result) show(result);
      else {
        const suffix = result.applied ? " - " + result.applied + " - 试算副本" : result.comparison ? " - 方案对照" : "";
        download((title || "工作簿").replace(/\.xlsx$/i, "") + suffix + ".xlsx", new Blob([result.buffer], { type: mime }));
        const label = result.applied ? uiText("已生成「") + result.applied + uiText("」试算副本，项目原表未变。") :
          result.comparison ? (uiText("已将") + " ") + delivery?.selected.length + (" " + uiText("个方案写入「")) + result.comparison + "」。" : uiText("已生成 XLSX 副本，请用 Excel 打开核对。");
        const native = result.chartCount ? "「" + result.chartSheet + "」含 " + result.chartCount + " 张可编辑图表。" : "";
        const skipped = result.skipped.length ? result.skipped.length + " 张图表未导出，请核对。" + result.skipped.join("、") : "";
        notify(label + native + skipped + (result.asText ? (uiText("含计算错误或超过 15 位有效数字的") + " ") + result.asText + (" " + uiText("个单元格已按文本保留，请复核。")) : ""));
      }
    } catch (e) { if (!worker.current?.signal.aborted) notify(errorText(e)); }
    finally { worker.current = null; loading(false); }
  }
  return <Dialog title={uiText("Excel 文件")} close={close} className="fsx-files">
    <div className="fsx-body">
      {!readOnly && <>
        <h4>{uiText("导入 .xlsx")}</h4>
        <p>{uiText("选择普通可见工作表，文件上限 5 MiB。含宏、隐藏数据、外部连接或保护的文件请先另存精简副本。")}</p>
        <p>{uiText("确认后，工作表会追加到当前工作簿，原文件也会随版本保存。请确保文件内容可在当前项目中使用。")}</p>
        <input type="file" hidden ref={input} accept=".xlsx" aria-label={uiText("导入 XLSX")} onChange={e => {
          const file = e.target.files?.[0]; if (file) void run(file);
          e.target.value = "";
        }} />
        <button type="button" disabled={busy} onClick={() => input.current?.click()}><ArrowUpFromLine size={15} />{uiText("选择文件")}</button>
        {preview && <div className="fsx-highlight">
          <strong>{uiText("将新增") + " "}{preview.names.length}{" " + uiText("张表")}</strong>
          <p>{preview.names.join("、")}</p>
          {preview.warnings.map(text => <p key={text}>{text}</p>)}
          <button type="button" className="fsx-primary" onClick={() => adopt(preview.book)}>{uiText("确认导入")}</button>
        </div>}
      </>}
      <h4>{uiText("导出编辑副本")}</h4>
      <p>{uiText("保留支持的公式、格式、冻结行列和来源批注。普通副本不含方案对照及导入原件的完整排版。")}</p>
      {book.sheets.some(s => s.charts.length > 0) && <p>{uiText("已保存的图表会放在独立工作表，可在 Excel 里编辑并随源表更新。重新导入时，图表只在原件里保留。")}</p>}
      <button type="button" disabled={busy} onClick={() => run()}><ArrowDownToLine size={15} />{uiText("导出 XLSX")}</button>
      {saved.length > 0 && <>
        <h4>{uiText("导出方案对照")}</h4>
        <p>{uiText("在工作簿副本中附加对照表，保留导出时的基准、假设和重算结果。对照表仅差额列联动，原表公式保留。")}</p>
        <div className="fsx-cases" role="group" aria-label={uiText("选择交付方案")}>
          {saved.map(({ id, sheet, scenario }) => <label key={id}>
            <input type="checkbox" disabled={busy} aria-label={sheet + " · " + scenario.name}
              checked={picked.includes(id)} onChange={e => choose(e.target.checked ? [...picked, id] : picked.filter(k => k !== id))} />
            <span><b>{scenario.name}</b><small>{sheet} · {scenario.inputs.map(a => a.cell + "=" + a.value).join("，")}</small></span>
          </label>)}
        </div>
        <div className="fsx-options">
          <button type="button" disabled={busy} className="fsx-primary" onClick={() => deliver("comparison", true)}><ArrowDownToLine size={15} />{uiText("导出全部方案")}</button>
          <button type="button" disabled={busy || !selected.length} onClick={() => deliver("comparison")}>{uiText("导出所选方案")}</button>
          <small>{uiText("已选") + " "}{selected.length} / {saved.length}</small>
        </div>
        <div className="fsx-highlight">
          <strong>{uiText("用一个方案继续建模")}</strong>
          <p>{uiText("只勾选一个方案，下载已替换假设的 Excel 副本。可在 Excel 中改输入并重算公式，项目原表和对照基准保持不变。")}</p>
          <button type="button" disabled={busy || selected.length !== 1} onClick={() => deliver("model")}>{uiText("下载试算副本")}</button>
        </div>
      </>}
      {busy && <p role="status">{uiText("正在本地处理工作簿…")}</p>}
      {message && <p className="fsx-caution" role="status">{message}</p>}
      {!!book.originals?.length && <>
        <h4>{uiText("导入时的原件")}</h4>
        {book.originals.map(file => <div className="fsx-original" key={file.id}>
          <FileSpreadsheet size={16} /><span>{file.name}</span>
          <button type="button" onClick={() => {
            const data = Uint8Array.from(atob(file.base64), c => c.charCodeAt(0));
            download(file.name, new Blob([data], { type: mime }));
          }}>{uiText("下载原件")}</button>
        </div>)}
      </>}
    </div>
  </Dialog>;
}
