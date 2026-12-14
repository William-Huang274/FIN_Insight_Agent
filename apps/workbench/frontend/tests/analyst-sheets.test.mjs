import { test, after } from "node:test";
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { createServer } from "vite";
import { zipSync, unzipSync, strToU8, strFromU8 } from "fflate";
import * as xlsx from "@e965/xlsx";

const server = await createServer({ cacheDir: "node_modules/.vite-analyst-calculation-tests", server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => server.close());
const load = module => server.ssrLoadModule("/src/app/desk/sheets/" + module + ".ts");
const addr = await load("addresses"), wb = await load("workbook"), fx = await load("calculation");
const cases = await load("budget"), files = await load("spreadsheetFile");
const plots = await load("charts");
const {locatePlot} = await load("figure");
test("annual payment bridge agrees with spreadsheet, rejects overlap and preserves pending items in Excel", async () => {
  const old = globalThis.location, oldWindow = globalThis.window;
  try {
    globalThis.location = {origin:"https://example.com"};
    globalThis.window={location:globalThis.location};
    const {budgetWorkbook}=await server.ssrLoadModule("/src/app/desk/budgetWorkbook.ts");
    const {compare,stress,empty}=await server.ssrLoadModule("/src/app/desk/budgetBridge.ts");
    const plan={...empty(),year:"2027",name:"示例",subject:"company",prior:"15",second:"5",
      versions:[{title:"初稿",cap:"200",oc:"180"},{title:"修订",cap:"210",oc:"200"}],
      values:["10000","10","2","2","1","3","1","5","1"]};
    const baseline=compare(plan);
    const bridge=stress(plan,baseline).result;
    const result=budgetWorkbook("company",plan,{id:"doc",revision:1,digest:"1".repeat(64),title:"复核"});
    const book=wb.loadBook(result.data), sh=wb.activeSheet(book);
    const value=key=>fx.plain(fx.calculate(book).get(sh,key));
    assert.equal(value("D4"),"-10");
    assert.equal(value("B29"),"13");
    assert.equal(value("B29"),bridge.gap.toFixed());
    assert.equal(value("B31"),bridge.required.toFixed());
    assert.equal(value("B30"),"3");
    sh.cells.B18.raw="12";
    assert.equal(value("B29"),"核对输入");
    sh.cells.B18.raw="";
    assert.equal(value("B29"),"待核");
    const file=files.exportFile(book);
    const sheet=xlsx.read(file.buffer,{type:"array",cellFormula:true}).Sheets[sh.name];
    assert.match(sheet.B29.f,/COUNT\(B14:B22\)/);
    assert.match(sheet.B29.f,/B27-B28/);
    assert.equal(sheet.B29.v,"待核");
  } finally {
    if(old===undefined)delete globalThis.location;
    else globalThis.location=old;
    if(oldWindow===undefined)delete globalThis.window;
    else globalThis.window=oldWindow;
  }
});
test("Refreshing a saved figure requires a stable identity or an unambiguous legacy match", () => {
  const chart = {id:"q", range:"A1:E6", title:"产能比较"};
  const sheet = {id:"c", name:"投资", charts:[chart]};
  const source = {source:"投资!A1:E6\n年报口径", title:chart.title};
  assert.equal(locatePlot([sheet], source).chart, chart);
  const copy = {...chart, id:"clone"};
  sheet.charts.push(copy);
  assert.throws(() => locatePlot([sheet], source), /无法唯一定位/);
  assert.throws(() => locatePlot([sheet], {...source, sheetId:"c", plotId:"deleted"}), /无法唯一定位/);
  sheet.name = "支出";
  chart.range = "A1:E7";
  assert.equal(locatePlot([sheet], {...source, sheetId:"c", plotId:"q"}).chart, chart);
});

test("Excel charts retain formula ranges, gaps, row orientation, dual axes, notes and safe text", async () => {
  const book = grid({ A1:"财年", B1:"云 & 广告", C1:"增速", D1:"不展示", E1:"其他",
    A2:"2023", B2:"3210", C2:"10%", D2:"1", E2:"520",
    A3:"2024", B3:"=B2*1.5", C3:"20%", D3:"2", E3:"1200",
    A4:"2025", B4:"4521", C4:"15%", D4:"0",
    A5:"2026E", B5:"-193", C5:"-4%", D5:"5", E5:"1950" });
  const sheet = book.sheets[0];
  sheet.name = "A&B's 公司";
  sheet.cells.B2.note = "保持原表批注";
  const common = { range: "A1:E5", layout:"columns", headers:true, categories:true, legend:true, labels:true };
  sheet.charts = [
    { ...common, id:"one", title:"收入 <对照> & 增速", type:"mixed", leftTitle:"百万元", rightTitle:"增速", xTitle:"期间",
      series:{1:{color:"#3850ad"}, 3:{hidden:true}, 4:{type:"line", name:"其他业务"}} },
    { ...common, id:"two", title:"趋势", range:"A1:C5", layout:"rows", type:"area", labels:false, series:{} },
    { ...common, id:"three", title:"量价", range:"B1:C5", type:"scatter", series:{} },
    { ...common, id:"four", title:"变化", range:"A1:B5", type:"line", categories:false, labels:false, legend:false, series:{0:{hidden:true}} },
    { ...common, id:"five", title:"回款", range:"A1:B5", type:"bar", series:{} }
  ];
  const before = JSON.stringify(book);
  const result = files.exportFile(book);
  assert.equal(JSON.stringify(book), before);
  assert.equal(result.chartCount,5);
  assert.deepEqual(result.skipped,[]);
  const bytes = new Uint8Array(result.buffer), entries = unzipSync(bytes);
  const part = name => strFromU8(entries[name]);
  assert.match(part("xl/worksheets/sheet1.xml"), /<legacyDrawing /);
  assert.match(part("xl/worksheets/sheet2.xml"), /<drawing .*r:id="rId1"/);
  assert.match(part("xl/drawings/_rels/drawing1.xml.rels"), /charts\/chart5.xml/);
  assert.match(part("[Content_Types].xml"),/drawingml.chart\+xml/);
  const first = part("xl/charts/chart1.xml");
  assert.ok(first.includes("'A&amp;B''s 公司'!$B$2:$B$5"));
  assert.ok(first.includes("'A&amp;B''s 公司'!$C$2:$C$5"));
  assert.ok(!first.includes("$D$2:$D$5"));
  assert.match(first,/收入 &lt;对照&gt; &amp; 增速/);
  assert.match(first,/<c:axPos val="r"\/>/);
  assert.match(first,/formatCode="0.0%"/);
  assert.match(first,/3850AD/);
  assert.match(first,/<c:v>4815<\/c:v>/);
  const sparse = first.split("!$E$2:$E$5")[1].split("</c:numCache>")[0];
  assert.ok(sparse.includes('idx="3"') && !sparse.includes('idx="2"'));
  assert.ok(part("xl/charts/chart2.xml").includes("$B$2:$C$2"));
  assert.ok(part("xl/charts/chart3.xml").includes("<c:xVal><c:numRef>"));
  assert.match(part("xl/charts/chart4.xml"), /<c:cat><c:strLit>/);
  assert.ok(!part("xl/charts/chart4.xml").includes("<c:legend>"));
  assert.match(part("xl/charts/chart5.xml"), /<c:barChart>/);
  assert.match(xlsx.read(bytes).Sheets[sheet.name].B2.c[0].t,/保持原表批注/);
  const incoming = files.importFile(wb.loadBook({}), "图表.xlsx", bytes);
  assert.match(incoming.warnings.join(), /原有图表/);
  assert.deepEqual(Buffer.from(incoming.book.originals[0].base64,"base64"), Buffer.from(bytes));
  if (process.env.FINSIGHT_EXCEL_ARTIFACTS) await writeFile(join(process.env.FINSIGHT_EXCEL_ARTIFACTS, "native.xlsx"),bytes);
});

test("invalid and empty saved plots are reported, and a real sheet named 研究图表 is never overwritten", () => {
  const book = grid({ A1:"项目", B1:"2024", C1:"2025", A2:"收入", B2:"0", C2:"10" });
  const sheet = book.sheets[0];
  sheet.name = "研究图表";
  const plot = { id:"a", title:"有效序列", type:"line", range:"A1:C2", layout:"rows", categories:true, headers:true, series:{} };
  sheet.charts = [{ ...plot, title:"超限", range:"A1:QQ99999" }, { ...plot, title:"空值", range:"A3:C4" }];
  const empty = files.exportFile(book);
  assert.equal(empty.chartCount,0);
  assert.equal(empty.skipped.length,2);
  assert.deepEqual(xlsx.read(empty.buffer).SheetNames, ["研究图表"]);
  sheet.charts.push(plot);
  const result = files.exportFile(book);
  assert.equal(result.chartSheet,"研究图表 (2)");
  assert.equal(result.chartCount,1);
  assert.equal(xlsx.read(result.buffer).Sheets["研究图表"].C2.v,10);
});
const range = raw => addr.parseRange(raw);
function enter(book, values) {
  const sheet = wb.activeSheet(book);
  for (const [key, raw] of Object.entries(values)) sheet.cells[key] = wb.editedCell(sheet.cells[key], String(raw));
  return sheet;
}
function grid(values) {
  const book = wb.loadBook({});
  enter(book, values);
  return book;
}
function read(book, ...keys) {
  const calc = fx.calculate(book), sheet = wb.activeSheet(book);
  return keys.map(key => fx.plain(calc.get(sheet, key)));
}

test("A1 addresses, reversed ranges, absolute and relative copies", () => {
  for (let c = 0; c < addr.LIMIT.cols; c++) {
    const p = { r: c * 4, c };
    assert.deepEqual(addr.parseAddress(addr.address(p)), p);
  }
  assert.equal(addr.rangeName(range("C7:A1")), "A1:C7");
  assert.equal(range("A0:B2"), undefined);
  assert.equal(range("A1:ZZ99999"), undefined);
  assert.equal(wb.shiftFormula('=A1+$B2+C$3+$D$4&"A2"', { r: 3, c: 1 }, { r: 2, c: 0 }), '=B2+$B3+D$3+$D$4&"A2"');
  assert.equal(wb.shiftFormula('=A1', { r: 0, c: 0 }, { r: 1, c: 0 }), '=#REF!');
});

test("decimal formulas, errors, inactive branches and explicit grammar", () => {
  const book = grid({
    A1: "0.1", A2: "0.2", A3: "25%", A4: "文字", A5: "=SUM(A1:A2)", A6: "=AVG(A1:A4)",
    B1: "=A1+A2", B2: "=A1/(1-1)", B3: '=IF(A3>20%,ROUND(4*2^2+2,0),1/0)', B4: "=IFERROR(B2,0)",
    B5: "=SUMPRODUCT(A1:A2,A2:A3)", B6: "=NPV(10%,110,121)", B7: "=A1+A4",
    C1: "=C2", C2: "=C1", C3: "=SUM(C1:C2)", C4: "=ABC999999", C5: "=1+", C6: "=0/0",
    D1: '=WEBSERVICE("https://example.invalid")', D2: "=globalThis.alert(123)", D3: "=4;4", D4: '=A1&"A1"',
    D5: "=SUM(A1:IV5000)", D6: "=1e9999", D7: "=1+1%", D8: "0012",
  });
  assert.deepEqual(read(book, "A5", "A6", "B1", "B2", "B3", "B4", "B5", "B6", "B7"),
    ["0.3", "0.1833333333333333333333333333", "0.3", "#DIV/0!", "18", "0", "0.07", "200", "#VALUE!"]);
  assert.deepEqual(read(book, "C1", "C2", "C3", "C4", "C5", "C6"), ["#CYCLE!", "#CYCLE!", "#CYCLE!", "#REF!", "#ERROR!", "#DIV/0!"]);
  assert.deepEqual(read(book, "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"),
    ["#NAME?", "#NAME?", "#ERROR!", "0.1A1", "#LIMIT!", "#NUM!", "1.01", "0012"]);
  const calc = fx.calculate(book);
  assert.deepEqual(calc.inputs(wb.activeSheet(book), "A5").map(d => d.key), ["A1", "A2"]);
  assert.equal(fx.display(calc.get(wb.activeSheet(book), "A3"), { number: "percent" }), "25.0%");
});

test("cross-sheet dependencies move with insertions, deletions and renames", () => {
  let book = grid({ A1: "12", A2: 10, A3: 18, B1: "=SUM($A$1:$A$3)" });
  book = wb.changeSheetName(book, book.sheets[0], "甲'公司");
  book = wb.appendSheets(book, [wb.newSheet("汇总")]);
  enter(book, { A1: "='甲''公司'!B1+1", A2: "='甲''公司'!A2" });
  assert.deepEqual(read(book, "A1", "A2"), ["41", "10"]);
  book = wb.editStructure(book, book.sheets[0], { axis: "r", index: 1, count: 1, remove: false });
  assert.equal(book.sheets[0].cells.B1.raw, "=SUM($A$1:$A$4)");
  assert.equal(book.sheets[1].cells.A2.raw, "='甲''公司'!A3");
  book = wb.editStructure(book, book.sheets[0], { axis: "r", index: 2, count: 1, remove: true });
  assert.deepEqual(read(book, "A1", "A2"), ["31", "#REF!"]);
  book = wb.changeSheetName(book, book.sheets[0], "数据");
  assert.equal(book.sheets[1].cells.A1.raw, "='数据'!B1+1");
  book = wb.changeSheetName(book, book.sheets[0]);
  assert.deepEqual(read(book, "A1"), ["#REF!"]);
  assert.throws(() => wb.changeSheetName(book, book.sheets[0]), /保留/);
});

const original = { title: "原披露", period: "FY2024", unit: "USD", ref: "rev1", url: "https://example.invalid/revision" };
const seed = { title: "损益", rows: [["项目", "FY2024"], ["收入", 100], ["成本", 60], ["费用", 17], ["文字", "=2+2"]],
  sourceCells: { B2: original, B3: original, B4: original }, sources: [original] };

test("refresh preserves original A1 references, period and unit, leaving user edits and reordered periods untouched", () => {
  let book = wb.loadBook({ seed });
  assert.deepEqual(read(book, "B5"), ["=2+2"]);
  const summary = wb.summarizeSheet(book);
  assert.deepEqual(summary.rows, seed.rows);
  assert.deepEqual(summary.sourceCells.B2, original);
  book = wb.editStructure(book, book.sheets[0], { axis: "r", index: 1, count: 1, remove: false });
  const sheet = wb.writeRange(book.sheets[0], range("B4"), "45");
  const next = structuredClone(seed);
  next.rows[1][1] = 130;
  next.rows[2][1] = 63;
  next.rows[3][1] = 33;
  next.sourceCells.B2 = { ...original, ref: "rev2" };
  next.sourceCells.B4 = { ...original, unit: "CNY" };
  const refresh = wb.refreshSeed(sheet, next);
  assert.equal(refresh.changed, 1);
  assert.equal(refresh.edited, 1);
  assert.equal(refresh.conflicts, 1);
  assert.equal(refresh.sheet.cells.B3.source.ref, "rev2");
  assert.equal(refresh.sheet.cells.B4.raw, "45");
  assert.equal(refresh.sheet.cells.B5.raw, "17");
  assert.equal(wb.summarizeSheet(wb.withSheet(book, refresh.sheet)).sourceCells.B4, undefined);
  next.rows[0][1] = "FY2025";
  assert.equal(wb.refreshSeed(sheet, next).changed, 0);
});

test("TSV clipboard supports Excel quoting, structured repeats, AI dimension guards and shifted formulas", () => {
  const rows = wb.parseClipboard('甲\t"乙\n行"\r\n"""文本"""\t0\r\n');
  assert.deepEqual(rows, [["甲", "乙\n行"], ['"文本"', "0"]]);
  const book = grid({ A1: 2, B1: "=A1*2", A2: 4 });
  const sheet = wb.activeSheet(book);
  const pasted = wb.paste(sheet, range("B2:B3"), [["4"]], "input", { sheet, box: addr.bounds(range("B1")) });
  assert.equal(pasted.sheet.cells.B2.raw, "=A2*2");
  assert.equal(pasted.sheet.cells.B3.raw, "=A3*2");
  assert.throws(() => wb.paste(sheet, range("A1:A2"), [["4"]], "ai"), /行列数/);
  const lastEmpty = wb.paste(sheet, range("C1"), [], "input", { sheet, box: addr.bounds(range("B1:B2")) });
  assert.equal(addr.rangeName(lastEmpty.selected), "C1:C2");
  assert.deepEqual(wb.parseClipboard("12\n", 2), [["12"], [""]]);
  assert.throws(() => wb.paste(sheet, range("A5000"), rows), /5,000/);
});

test("budget leaves missing data blank, links real drivers and keeps scenario calculations out of baseline", () => {
  let book = wb.loadBook({ seed });
  const budget = cases.makeBudget(book, book.sheets[0], { period: "FY2024", unit: "USD", drivers: ["B2", "B3", "B4"] });
  book = wb.appendSheets(book, [budget]);
  assert.deepEqual(read(book, "B3", "B6", "B10", "C3", "C10"), ["100", "0.4", "23", "", ""]);
  enter(book, { C4: "10%", C6: "45%", C9: "15%" });
  assert.deepEqual(read(book, "C3", "C10", "C11"), ["110", "33", "0.3"]);
  const trial = { id: "a", name: "测试", inputs: [{ cell: "C4", value: "20%" }], outputs: ["C3", "C10"] };
  assert.deepEqual(cases.previewScenario(book, budget, trial).map(fx.plain), ["120", "36"]);
  assert.deepEqual(cases.sweepScenario(book, budget, trial, "5%").map(p => fx.plain(p.outputs[1])), ["33", "34.5", "36", "37.5", "39"]);
  assert.deepEqual(read(book, "C4", "C10"), ["0.1", "33"]);
  assert.throws(() => cases.previewScenario(book, budget, { ...trial, inputs: [{ cell: "C3", value: "10" }] }), /公式/);
  const empty = cases.makeBudget(book, book.sheets[0], { period: "", unit: "", drivers: ["", "", ""] });
  const blank = wb.appendSheets(book, [empty]);
  assert.deepEqual(read(blank, "B6", "B10", "C3", "C10"), ["", "", "", ""]);
});

test("XLSX exports typed safe formulas, treats untrusted syntax as text and retains the exact original on import", () => {
  const book = grid({ A1: "3", B1: "9", C1: "=AVG(A1:B1)", A2: "=WEBSERVICE(A1)", B2: "'=SUM(2,2)", C2: "12.5%" });
  const file = files.exportFile(book);
  const data = new Uint8Array(file.buffer);
  const sheet = xlsx.read(data).Sheets["工作表 1"];
  assert.equal(sheet.C1.f, "AVERAGE(A1:B1)");
  assert.equal(sheet.A2.f, undefined);
  assert.equal(sheet.B2.f, undefined);
  assert.equal(file.asText, 1);
  const result = files.importFile(wb.loadBook({}), "跟踪.xlsx", data);
  assert.equal(result.names[0], "工作表 1 (2)");
  assert.deepEqual(read(result.book, "C1", "A2", "B2", "C2"), ["6", "=WEBSERVICE(A1)", "=SUM(2,2)", "0.125"]);
  assert.deepEqual(Buffer.from(result.book.originals[0].base64, "base64"), Buffer.from(data));
});

test("XLSX rejects hidden data, active content, oversize files and missing workbook structures", () => {
  const book = grid({ A1: 22 });
  const xml = unzipSync(new Uint8Array(files.exportFile(book).buffer));
  const check = entries => files.importFile(book, "bad.xlsx", zipSync(entries));
  assert.throws(() => check({ ...xml, "xl/vbaProject.bin": new Uint8Array(2) }), /宏/);
  const path = "xl/worksheets/sheet1.xml";
  const hidden = strFromU8(xml[path]).replace("<row ", '<row hidden="1" ');
  assert.throws(() => check({ ...xml, [path]: strToU8(hidden) }), /隐藏/);
  assert.throws(() => check({ "fake.xml": strToU8("<x/>") }), /结构/);
  assert.throws(() => files.importFile(book, "big.xlsx", new Uint8Array(5 * 1024 * 1024 + 1)), /5 MiB/);
});

test("series and transposed SEC exports preserve per-cell references and choose the period axis", () => {
  assert.deepEqual(plots.categoryLabel("AAA · 2025-09-30 · 单季", true), ["2025-09-30", "AAA · 单季"]);
  assert.deepEqual(plots.categoryLabel("2025-09-30 · 单季", false), ["2025-09-30", "单季"]);
  const metric = "经营活动现金净流量 · 百万美元";
  const source = { title: "AAA · 10-Q · 2025-11-01", period: "2025-09-30", unit: "百万美元",
    url: "https://example.invalid/doc", ref: "accession · concept · 单季 · 原值 2300000 USD" };
  const series = { title: "AAA、BBB 现金流量表", rows: [
    ["期间", "AAA · " + metric, "BBB · " + metric],
    ["2025-06-30 · 单季", 2, 4], ["2025-09-30 · 单季", 2.3, 5]], sourceCells: { B3: source } };
  const transpose = { title: series.title, rows: [
    ["科目 / 单位", "AAA · 2025-09-30 · 单季", "BBB · 2025-09-30 · 单季"],
    [metric, 2.3, 5], ["资本开支 · 百万美元", 1.4, 2.1]], sourceCells: { B2: source } };
  const book = wb.appendTable({ seed: series }, transpose);
  assert.equal(book.sheets.length, 2);
  assert.equal(wb.activeSheet(book).name, series.title + " (2)");
  const all = wb.summarizeSheets(book);
  assert.deepEqual(all[0].sourceCells.B3, source);
  assert.deepEqual(all[1].sourceCells.B2, source);
  for (const [i, sheet] of book.sheets.entries()) {
    const calc = fx.calculate(book), chart = plots.plotDraft(sheet, addr.single(), calc);
    assert.equal(chart.layout, i ? "rows" : "columns");
    const rendered = plots.plotData(sheet, chart, calc);
    assert.equal(rendered.series.length, 2);
    assert.deepEqual(rendered.series[0].values, i ? [2.3, 5] : [2, 2.3]);
    assert.match(rendered.categories[1], /2025-09-30 · 单季/);
    assert.deepEqual(rendered.sources, [source]);
  }
});

test("unsupported external references remain inert even inside an unselected formula branch", () => {
  const book = grid({ A1: "=IF(FALSE,'[other.xlsx]Sheet'!A1,22)" });
  const exported = xlsx.read(files.exportFile(book).buffer);
  assert.equal(exported.Sheets["工作表 1"].A1.f, undefined);
});

test("linked workbooks refresh by document and sheet IDs across renames, never a duplicate title or an older revision", () => {
  const original = { ...seed, title: "同名项目 / 底稿", originId: "alpha", originRevision: 4, sheetId: "s1" };
  const sheet = wb.fromSeed(original, "已关联");
  const updated = { ...original, title: "改名 / 新表名", originRevision: 5, rows: structuredClone(seed.rows) };
  updated.rows[1][1] = 133;
  const next = wb.refreshSeed(sheet, updated);
  assert.equal(next.changes[0].before, "100");
  assert.equal(next.changes[0].after, "133");
  assert.equal(next.sheet.upstream.revision, 5);
  assert.throws(() => wb.refreshSeed(next.sheet, original), /较早版本/);
  assert.throws(() => wb.refreshSeed(sheet, { ...original, originId: "beta" }), /不匹配/);
  assert.throws(() => wb.refreshSeed(sheet, { ...original, sheetId: "s2" }), /不匹配/);
});

test("charts distinguish source values and overrides and flag nonnumeric data", () => {
  const book = wb.loadBook({ seed });
  const sheet = wb.activeSheet(book);
  const chart = plots.plotDraft(sheet, range("A1:B5"), fx.calculate(book));
  const data = plots.plotData(sheet, { ...chart, layout: "columns", headers: true, categories: true }, fx.calculate(book));
  assert.equal(data.provenance, "来源值 3");
  assert.match(data.warnings[0], /文本或错误/);
  enter(book, { B2: "104", B3: "50", B4: "=B2-B3" });
  const manual = plots.plotData(sheet, { ...chart, layout: "columns", headers: true, categories: true }, fx.calculate(book));
  assert.equal(manual.provenance, "公式 1 · 手工输入 2");
  assert.deepEqual(manual.sources, []);
});

test("XLSX handoff keeps formatting, frozen panes, print titles, hidden notes and true blank inputs", async () => {
  const source = {
    title: "预算说明与假设范围 · 历史版本和追溯口径", unit: "百万元", period: "2027E",
    ref: "第二节 · 从历史数据到预算 · " + "0123456789abcdef".repeat(6),
    url: "https://example.invalid/source/" + "0123456789abcdef".repeat(10),
  };
  const book = wb.loadBook({ seed: { title: "预算'&核对", rows: [
    ["项目 · 金额单位为百万元", "基期金额", "调整后的增长率或占用金额", "预算金额", "复核提示"],
    ["经营活动产生的现金流量净额（扣除经营性资产和负债变动前）", 1234567890.25, "20%", null, "小计 ×（1 + 增速）+ 经营资产负债变动。"],
    ["购建固定资产、无形资产和其他长期资产支付的现金", 23500, "18%", null, "预计购建支出为正数，科目名称与上年同期一致。"],
    ["营运资金变动", -1234567890.75, -238.5, null, "负数代表资金占用。"],
    ["预留手工假设", null, null, null, "请输入比例。若尚未填写，请继续保持空白。"],
    ["差额", null, null, null, "第一行是可以换行的长说明，第二行保留出处。\n核对期间、单位和版本后再引用。"],
    ["覆盖率", null, null, null, "基准和试算假设均可查看批注。"],
  ], sourceCells: { B2: source, B3: source, C2: source, C3: source, C4: source }, sources: [source] } });
  const sheet = enter(book, { D2: "=B2*(1+C2)", D3: "=B3*(1+C3)", D4: "=C4", D5: "=COUNTA(B5:C5)", D6: "=D2-D3+D4", D7: "=D2/D3" });
  sheet.widths = { 0: 95, 1: 60, 2: 92, 3: 84, 4: 273 };
  sheet.heights[1] = 54;
  sheet.cells.B4.format = { number: "accounting", decimals: 2, bold: true, italic: true, color: "#7a2030", fill: "#ffeddd", align: "right" };
  for (const k of ["C2", "C3"]) sheet.cells[k].format = { number: "percent", decimals: 2, fill: "#e5f1ff", color: "#15579e" };
  sheet.cells.C5 = { raw: "", kind: "input", note: "请输入增速", format: { number: "percent", decimals: 2, fill: "#e5f1ff", color: "#15579e" } };
  sheet.cells.C4.format = { number: "number", decimals: 2, fill: "#e5f1ff" };
  sheet.cells.D7.format = { number: "percent", decimals: 2 };
  for (const k of ["D2", "D3", "D4", "D6"]) sheet.cells[k].format = { number: "number", decimals: 2 };
  sheet.cells.D6.format = { ...sheet.cells.D6.format, bold: true, fill: "#e3f3ec", color: "#125943" };
  sheet.cells.A1.format.align = "center";
  sheet.scenarios = ["经营现金增速降至 10%", "经营现金增速提高至 30%", "购建支出增长率上调至 30%", "营运资金额外占用 100 百万元", "经营现金增速 15% · 会前复核"].map((name, i) => ({
    id: "stress" + i, name, inputs: [{ cell: ["C2", "C2", "C3", "C4", "C2"][i], value: ["10%", "30%", "30%", "-338.5", "15%"][i] }],
    outputs: ["D2", "D3", "D6", "D7"], savedAt: i < 4 ? undefined : "2026-12-01T09:25:30.000Z",
  }));
  const selected = sheet.scenarios.map(s => ({ sheetId: sheet.id, scenarioId: s.id }));
  const title = "年度预算 · 敏感性分析和假设复核";
  const original = JSON.stringify(book);
  const data = new Uint8Array(files.exportFile(book, { mode: "comparison", title, selected }).buffer);
  assert.equal(JSON.stringify(book), original);
  const parts = unzipSync(data), part = name => strFromU8(parts["xl/" + name]);
  const xml = part("worksheets/sheet1.xml"), report = part("worksheets/sheet2.xml"), styles = part("styles.xml");
  assert.match(xml, /<pane xSplit="1" ySplit="1" topLeftCell="B2"[^>]*state="frozen"/);
  assert.match(xml, /<pageSetup [^>]+orientation="landscape"[^>]*fitToWidth="1"/);
  assert.match(report, /<pane xSplit="2" ySplit="6" topLeftCell="C7"/);
  assert.match(report, /<colBreaks count="\d+"/);
  assert.match(report, /<brk id="15"/);
  assert.match(part("workbook.xml"), /_xlnm.Print_Titles/);
  assert.match(part("workbook.xml"), /_xlnm.Print_Area/);
  assert.match(styles, /<b\/><i\/>.*rgb="FF7A2030"/s);
  assert.match(styles, /<fgColor rgb="FFFFEDDD"/);
  assert.match(styles, /<alignment vertical="center" horizontal="center" wrapText="1"/);
  for (const drawing of ["drawings/vmlDrawing1.vml", "drawings/vmlDrawing2.vml"]) {
    assert.doesNotMatch(part(drawing), /x:Visible/);
    assert.match(part(drawing), /visibility:hidden/);
  }
  const model = xlsx.read(data, { cellNF: true, cellStyles: true, sheetStubs: true }).Sheets[sheet.name];
  assert.equal(model.B2.z, "#,##0.00");
  assert.equal(model.B4.z, '#,##0.00;(#,##0.00);"-"');
  assert.equal(model.C5.v, undefined);
  assert.equal(model.C5.z, "0.00%");
  assert.equal(model.D5.v, 0);
  assert.match(model.C2.c[0].t, /2027E.*百万元.*0123456789abcdef/);
  assert.ok(model["!cols"][0].width >= 40 && model["!cols"][1].width >= 19);
  assert.ok(model["!rows"][1].hpt > 40 && model["!rows"][5].hpt > 40);
  const copy = files.importFile(wb.loadBook({}), "副本.xlsx", data);
  assert.equal(fx.calculate(copy.book).get(copy.book.sheets[1], "D5").toNumber(), 0);
  assert.equal(fx.calculate(copy.book).get(copy.book.sheets[1], "D6").toNumber(), model.D6.v);
  if (process.env.FINSIGHT_EXCEL_ARTIFACTS) {
    const save = (file, bytes) => writeFile(join(process.env.FINSIGHT_EXCEL_ARTIFACTS, file + ".xlsx"), new Uint8Array(bytes));
    await save("comparison", data);
    await save("trial", files.exportFile(book, { mode: "model", title, selected: selected.slice(-1) }).buffer);
    const budget = cases.makeBudget(book, sheet, { period: "2026 年度", unit: "百万元", drivers: ["B2", "B3", "450"] });
    await save("budget", files.exportFile(wb.appendSheets(book, [budget])).buffer);
  }
});

test("XLSX single-axis freezes, custom labels and literal markup leave the worksheet XML intact", () => {
  const raw = '<c r="A3" s="8"/><sheetView workbookViewId="0"/>';
  const book = grid({ A1: raw, B1: "批注", A2: "2026", B2: "100" });
  const sheet = wb.activeSheet(book);
  sheet.cells.A2.source = { title: "年度报告", unit: "USD" };
  sheet.cells.A1.format = { fill: '#000000"/><invalid/>', color: "#234567", align: 'left" bad="1' };
  sheet.cells.B2.format = { number: "number", decimals: 3, align: "right" };
  sheet.cells.C4 = { raw: "", kind: "input", format: { fill: "#feeabc" } };
  for (const [rows, cols, target] of [[1, 0, "A2"], [0, 1, "B1"], [0, 0, ""]]) {
    sheet.freezeRows = rows; sheet.freezeCols = cols;
    const data = new Uint8Array(files.exportFile(book).buffer), zip = unzipSync(data);
    const xml = strFromU8(zip["xl/worksheets/sheet1.xml"]), styles = strFromU8(zip["xl/styles.xml"]);
    assert.equal(xml.includes("<pane "), !!target);
    if (target) assert.ok(xml.includes('topLeftCell="' + target + '"'));
    assert.equal(xml.includes("xSplit="), !!cols);
    assert.equal(xml.includes("ySplit="), !!rows);
    assert.doesNotMatch(styles, /invalid|bad=/);
    assert.match(styles, /FFFEEABC/);
    assert.match(strFromU8(zip["xl/workbook.xml"]), /\$A\$1:\$B\$2/);
    const saved = xlsx.read(data, { cellNF: true }).Sheets[sheet.name];
    assert.equal(saved.A1.v, raw);
    assert.equal(saved.A2.z, "General");
    assert.equal(saved.B2.z, "#,##0.000");
  }
});

test("scenario suggestions avoid headers, respect intentional selections and do not rename an edited copy", () => {
  const book = grid({ A1: "项目", B1: "预测", A2: "收入", B2: "240", A3: "增长率", B3: "10%",
    A4: "预测收入", B4: "=B2*(1+B3)", A5: "收入增量", B5: "=B4-B2" });
  const sheet = wb.activeSheet(book), calc = fx.calculate(book);
  const suggested = cases.scenarioDraft(sheet, "A1", calc);
  assert.deepEqual(suggested.inputs, [{ cell: "B3", value: "10%" }]);
  assert.deepEqual(suggested.outputs, ["B4", "B5"]);
  assert.deepEqual(cases.scenarioDraft(sheet, "B2", calc).inputs, [{ cell: "B2", value: "240" }]);
  assert.deepEqual(cases.scenarioDraft(sheet, "B5", calc).outputs, ["B5"]);
  const existing = { ...suggested, name: "温和", inputs: [{ cell: "B2", value: "280" }], outputs: ["B4"] };
  sheet.scenarios = [existing];
  const next = cases.scenarioDraft(sheet, "A1", calc);
  assert.deepEqual(next.inputs, [{ cell: "B2", value: "240" }]);
  assert.deepEqual(next.outputs, ["B4"]);
  existing.inputs.push({ cell: "B3", value: "25%" });
  assert.deepEqual(cases.scenarioDraft(sheet, "A1", calc).inputs, [{ cell: "B2", value: "240" }, { cell: "B3", value: "10%" }]);
  assert.equal(cases.scenarioName(sheet, { ...existing, name: "乐观" }, true), "乐观");
  assert.equal(cases.scenarioName(sheet, existing, true), "温和 副本");
  sheet.scenarios.push({ ...existing, id: "extra", name: "温和 副本" });
  assert.equal(cases.scenarioName(sheet, existing, true), "温和 副本 2");
  assert.throws(() => cases.scenarioName(sheet, { ...existing, name: "温和 副本" }, true), /重复/);
  const budget = cases.makeBudget(book, sheet, { period: "", unit: "", drivers: ["", "", ""] });
  const budgetDraft = cases.scenarioDraft(budget, "A1", fx.calculate(wb.appendSheets(book, [budget])));
  assert.equal(budgetDraft.inputs[0].cell, "C4");
  assert.deepEqual(budgetDraft.outputs, ["C3", "C10"]);
});

test("saved scenarios export selected or all snapshots and a separate recalc-ready model without altering originals", () => {
  const book = wb.loadBook({ seed }), sheet = wb.activeSheet(book);
  enter(book, { C1: "结果", C2: "=B2-B3" });
  sheet.scenarios = ["保守", "温和", "乐观"].map((name, i) => ({
    id: "case-" + i, name, inputs: [{ cell: "B2", value: ["80", "110", "120"][i] }], outputs: ["C2"],
    savedAt: i ? "2025-04-30T08:10:55.000Z" : undefined,
  }));
  const snapshot = JSON.stringify(book);
  const selected = sheet.scenarios.map(s => ({ sheetId: sheet.id, scenarioId: s.id }));
  const request = { title: "研究模型", selected, mode: "comparison" };
  const read = args => xlsx.read(files.exportFile(book, args).buffer, { cellNF: true });
  const base = read();
  assert.deepEqual(base.SheetNames, ["损益"]);
  const all = read(request);
  assert.deepEqual(all.SheetNames, ["损益", "方案对照"]);
  assert.equal(all.Sheets["损益"].C2.f, base.Sheets["损益"].C2.f);
  const report = all.Sheets["方案对照"];
  assert.equal(report.B1.v, "研究模型");
  assert.match(report.D1.v, /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/);
  assert.equal(report.F5.v, "旧版未记录");
  assert.equal(report.H5.v, "2025-04-30 08:10:55");
  assert.deepEqual(["F6", "H6", "J6"].map(k => report[k].v), ["保守", "温和", "乐观"]);
  assert.deepEqual(["E7", "F7", "G7", "H7", "I7", "J7", "K7"].map(k => report[k].v), [100, 80, -20, 110, 10, 120, 20]);
  assert.deepEqual(["E8", "F8", "G8", "H8", "I8", "J8", "K8"].map(k => report[k].v), [40, 20, -20, 50, 10, 60, 20]);
  assert.match(report.G8.f, /F8-\$E8/);
  assert.equal(report.D7.v, "USD");
  assert.equal(report.L7.v, "FY2024");
  assert.match(report.N7.v, /rev1/);
  assert.equal(report.O7.v, original.url);
  assert.equal(report.P8.v, "=B2-B3");
  assert.equal(report.P8.f, undefined);
  const some = read({ ...request, selected: [selected[0], selected[2]] }).Sheets["方案对照"];
  assert.deepEqual([some.F6.v, some.H6.v, some.F8.v, some.H8.v], ["保守", "乐观", 20, 60]);
  const trial = read({ ...request, mode: "model", selected: [selected[2]] });
  assert.equal(trial.Sheets["损益"].B2.v, 120);
  assert.equal(trial.Sheets["损益"].C2.v, 60);
  assert.equal(trial.Sheets["损益"].C2.f, base.Sheets["损益"].C2.f);
  assert.match(trial.Sheets["损益"].B2.c[0].t, /试算副本.*乐观[\s\S]*原表基准 100[\s\S]*rev1/);
  assert.equal(trial.Sheets["方案对照"].E7.v, 100);
  assert.throws(() => read({ ...request, mode: "model" }), /一个方案/);
  assert.throws(() => read({ ...request, selected: [] }), /请选择/);
  assert.equal(JSON.stringify(book), snapshot);
  const latest = read();
  assert.equal(latest.Sheets["损益"].B2.v, 100);
  assert.equal(latest.Sheets["损益"].C2.v, 40);
});

test("scenario comparison aligns distinct inputs and results with the latest baseline and documents inherited values", () => {
  const book = grid({ A1: "120", A2: "15%", A3: "=A1*(1+A2)", A4: "=A3-A1" });
  const sheet = wb.activeSheet(book);
  sheet.scenarios = [
    { id: "revenue", name: "调整收入", inputs: [{ cell: "A1", value: "200" }], outputs: ["A3"] },
    { id: "rate", name: "调整增速", inputs: [{ cell: "A2", value: "30%" }], outputs: ["A4"] },
  ];
  enter(book, { A1: "100" });
  const selected = sheet.scenarios.map(s => ({ sheetId: sheet.id, scenarioId: s.id }));
  const file = files.exportFile(book, { title: "交付", mode: "comparison", selected });
  const report = xlsx.read(file.buffer).Sheets["方案对照"];
  assert.deepEqual(["E7", "F7", "H7"].map(k => report[k].v), [100, 200, 100]);
  assert.deepEqual(["E8", "F8", "H8"].map(k => report[k].v), [0.15, 0.15, 0.3]);
  assert.deepEqual(["E9", "F9", "H9"].map(k => report[k].v), [115, 230, 130]);
  assert.deepEqual(["E10", "F10", "H10"].map(k => report[k].v), [15, 30, 30]);
  assert.match(report.H7.c[0].t, /沿用/);
  assert.match(report.H9.c[0].t, /补算/);
  assert.equal(report.I8.v, 15);
});

test("same-name scenarios stay scoped to their original worksheet and broken references cannot silently disappear", () => {
  let book = grid({ A1: "20%", A2: "=A1*10" });
  book = wb.appendSheets(book, [wb.newSheet("方案对照")]);
  enter(book, { A1: "10%", A2: "=A1*100" });
  for (const sheet of book.sheets) {
    sheet.scenarios.push({ id: "same", name: "=文本名称", inputs: [{ cell: "A1", value: "30%" }], outputs: ["A2"] });
  }
  const request = { title: "单位", mode: "comparison", selected: book.sheets.map(s => ({ sheetId: s.id, scenarioId: "same" })) };
  const duplicate = xlsx.read(files.exportFile(book, request).buffer).Sheets["方案对照 (2)"];
  assert.equal(duplicate.F6.f, undefined);
  assert.equal(duplicate.F6.v, "=文本名称");
  assert.equal(duplicate.G7.v, 10);
  assert.equal(duplicate.F8.v, 3);
  assert.equal(duplicate.G12.v, 20);
  assert.equal(duplicate.F13.v, 30);
  book.sheets[1].scenarios[0].inputs[0].cell = "#REF!";
  assert.throws(() => files.exportFile(book, request), /请先修订/);
});

test("all seven editable rules match rolling estimates across different fiscal year ends", async () => {
  const old=globalThis.window
  try {
    globalThis.window={location:{origin:"https://example.com"}}
    const {runHistory}=await server.ssrLoadModule('/src/app/desk/historicalCash.ts')
    const {replay}=await server.ssrLoadModule('/src/app/desk/modelBooks.ts')
    const series=[1,7].map(fy=>{
      let ytd
      const rows=[]
      for(let year=2019;year<=2025;year++)for(let q=1;q<=4;q++){
        const n=rows.length
        const actual=[130+q*4+n,15+n*2,3-q+n%2,500+q*5+n]
        const form=q===(fy===1?4:2)?'10-K':'10-Q'
        if(!n||rows.at(-1).form==='10-K')ytd=[0,0,0,0]
        ytd=actual.map((v,j)=>ytd[j]+v)
        rows.push({period:year+'Q'+q,start:(year-Number(q*3<fy))+'-'+fy+'-01',actual,ytd,form,tags:['oc','pp','ap','rev'],filed:'example',acc:'source-'+n})
      }
      return {name:'Company '+fy,fy,rows}
    })
    const data={cashHistory:{version:1,series}}
    const {data:book}=replay({title:'Original',id:'id',revision:1,digest:'v1',data})
    const calc=fx.calculate(book)
    for(const [i,sheet] of book.sheets.entries()){
      const r=runHistory(series[i],'2025Q4')
      for(const point of [...r.validation,...r.test]){
        const col=addr.columnName(series[i].rows.findIndex(q=>q.period===point.period)+1)
        point.paths.forEach((value,k)=>{
          assert.ok(Math.abs(+calc.get(sheet,col+(12+k))-value.net)<1e-6,point.period+' row '+(12+k))
        })
      }
    }
  }finally{globalThis.window=old}
})
