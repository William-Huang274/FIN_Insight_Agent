import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { strFromU8, unzipSync } from "fflate";
import { chromium } from "playwright";
import { startSheetServer } from "./analyst-sheet-fixture.mjs";

let browser, url, server;
before(async () => {
  ({ url, server } = await startSheetServer());
  browser = await chromium.launch({ channel: process.env.FINSIGHT_TEST_BROWSER || undefined });
});
after(async () => { await browser?.close(); await server?.close(); });

async function setup(t, query = "", width = 1180, height = 730) {
  const p = await browser.newPage({ viewport: { width, height }, acceptDownloads: true });
  p.setDefaultTimeout(15000);
  p.setDefaultNavigationTimeout(45000);
  const errors = [];
  p.on("pageerror", e => errors.push(e.message));
  p.on("request", req => {
    if (/^https?:/.test(req.url()) && !req.url().startsWith(url)) errors.push("unexpected request " + req.url());
  });
  t.after(async () => { await p.close(); assert.deepEqual(errors, []); });
  await p.goto(url + query, { waitUntil: "domcontentloaded" });
  const cell = key => p.locator('[data-address="' + key + '"]');
  const text = key => cell(key).locator(".fsx-cell").innerText();
  const button = name => p.getByRole("button", { name, exact: true });
  const click = name => button(name).click();
  const field = name => p.getByLabel(name, { exact: true });
  const key = k => p.keyboard.press(k);
  async function write(target, raw) {
    await cell(target).click();
    await field("编辑 " + target).waitFor({ state: "attached" });
    await p.waitForFunction(() => document.activeElement?.classList.contains("fsx-direct"));
    await p.keyboard.insertText(raw);
    await key("Enter");
  }
  async function jump(range) {
    await field("名称框").fill(range);
    await field("名称框").press("Enter");
    await p.waitForFunction(addr => window.sheetTrace.selection?.label.endsWith("!" + addr) || document.querySelector(".fsx-address").value === addr, range);
  }
  async function drag(a, b) {
    const from = await a.boundingBox(), to = await b.boundingBox();
    await p.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await p.mouse.down();
    await p.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 9 });
    await p.mouse.up();
  }
  async function download(name) {
    const [file] = await Promise.all([p.waitForEvent("download", { timeout: 20000 }), click(name)]);
    assert.equal(await file.failure(), null);
    return readFile(await file.path());
  }
  const tab = name => p.getByRole("tab", { name, exact: true }).click();
  const trace = () => p.evaluate(() => window.sheetTrace.data);
  await cell("A1").waitFor();
  return { p, cell, text, button, click, field, key, write, jump, drag, download, tab, trace };
}

test("keyboard, drag fill, clipboard, undo/redo, number format and formula picker", async t => {
  const { p, cell, write, text, click, key, jump, drag, field, trace } = await setup(t);
  assert.equal(await text("D4"), "50.0%");
  await write("E1", "毛利");
  await write("E2", "=B2-C2");
  assert.equal(await text("E2"), "72");
  await cell("E2").click();
  await drag(p.locator(".fsx-fill"), cell("E4"));
  assert.equal(await text("E4"), "120");
  await click("撤销");
  assert.equal(await text("E4"), "");
  await click("重做");
  assert.equal(await text("E4"), "120");
  await cell("E2").click();
  await key("Control+c");
  await cell("F2").click();
  await key("Control+v");
  await p.waitForFunction(() => window.sheetTrace.data.sheets[0].cells.F2);
  assert.equal((await trace()).sheets[0].cells.F2.raw, "=C2-D2");
  await cell("E5").click();
  await p.keyboard.type("=SUM(");
  await drag(cell("E2"), cell("E4"));
  await p.keyboard.type(")");
  await key("Enter");
  assert.equal(await text("E5"), "282");
  await jump("E2:E5");
  for (const name of ["加粗", "斜体", "居中", "右对齐", "左对齐"]) await click(name);
  await field("文字颜色").fill("#114477");
  await field("填充颜色").fill("#eeffee");
  await field("数值格式").selectOption("accounting");
  await click("增加小数位");
  assert.equal(await text("E5"), "282.000");
  await click("减少小数位");
  assert.equal((await trace()).sheets[0].cells.E2.format.fill, "#eeffee");
  await click("清除格式");
  assert.equal(await text("E5"), "282");
  await cell("E2").click(); await key("F2"); await key("Control+a");
  await p.keyboard.type("=1/0"); await key("Enter");
  assert.equal(await text("E5"), "#DIV/0!");
  await key("Control+z");
  assert.equal(await text("E5"), "282");
  await jump("A1:D4");
  assert.match(await p.locator(".fsx-status").innerText(), /单位混合/);
});

test("worksheet structure, frozen panes, virtual scrolling and cross-sheet references", async t => {
  const { p, cell, click, jump, write, text, field, tab, trace } = await setup(t);
  const resize = async (selector, dx, dy) => {
    const box = await p.locator(selector).boundingBox();
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    await p.mouse.move(x, y); await p.mouse.down();
    await p.mouse.move(x + dx, y + dy, { steps: 5 }); await p.mouse.up();
  };
  await resize('th[data-col="B"] .fsx-resize-col', 35, 0);
  await resize('th[data-row="2"] .fsx-resize-row', 0, 11);
  assert.equal((await trace()).sheets[0].widths[1], 147);
  assert.equal((await trace()).sheets[0].heights[1], 40);
  await field("冻结行列").selectOption("none");
  assert.equal((await trace()).sheets[0].freezeRows, 0);
  await field("冻结行列").selectOption("both");
  await p.locator('th[data-col="B"]').click();
  assert.equal(await p.locator(".fsx-viewport").evaluate(el => el.scrollTop), 0);
  await jump("AZ900");
  await write("AZ900", "1500");
  assert.equal(await text("AZ900"), "1500");
  assert.ok((await cell("A1").boundingBox()).x < 60);
  await jump("B2");
  await click("行列操作");
  await click("向上插入 1 行");
  assert.equal(await text("B3"), "180");
  await click("行列操作"); await click("删除 1 行"); await click("确认删除");
  assert.equal(await text("B2"), "180");
  await click("新增工作表");
  await write("A1", "='年度数据'!B4/2");
  assert.equal(await text("A1"), "120");
  await tab("年度数据");
  await click("管理工作表");
  await field("工作表名称").fill("历史期");
  await click("重命名");
  const writes = await p.evaluate(() => window.sheetTrace.writes);
  await tab("工作表 2");
  assert.equal(await p.evaluate(() => window.sheetTrace.writes), writes);
  assert.equal(await text("A1"), "120");
  await click("管理工作表"); await click("向左移动");
  assert.equal((await trace()).sheets[0].name, "工作表 2");
  await click("管理工作表"); await click("复制工作表");
  assert.equal((await trace()).sheets.length, 3);
  await click("管理工作表"); await click("删除"); await click("确认删除");
  assert.equal((await trace()).sheets.length, 2);
});

test("project table refresh and asynchronous suggestion preserve citation identity and reject stale edits", async t => {
  const { p, cell, click, write, text, trace } = await setup(t);
  await cell("B4").click(); await click("问助手");
  await write("B4", "245");
  const stale = await p.evaluate(() => {
    try { window.sheetTrace.asks.at(-1).apply("272"); } catch (e) { return e.message; }
  });
  assert.match(stale, /已变更/);
  await cell("B4").click(); await click("查看单元格详情");
  assert.match(await p.locator("dialog").innerText(), /原值 240/);
  await click("恢复来源值"); await click("项目数据"); await click("刷新当前表");
  assert.equal(await text("B4"), "260");
  await cell("B4").click(); await click("问助手");
  const dimensions = await p.evaluate(() => {
    try { window.sheetTrace.asks.at(-1).apply("2\t3"); } catch (e) { return e.message; }
  });
  assert.match(dimensions, /行列数/);
  await p.evaluate(() => window.sheetTrace.asks.at(-1).apply("270"));
  await p.waitForFunction(() => window.sheetTrace.data.sheets[0].cells.B4.kind === "ai");
  assert.equal((await trace()).sheets[0].cells.B4.source.ref, "测试版 2");
  assert.equal((await trace()).sheets[0].cells.B4.original, 260);
  await click("项目数据"); await click("导入新工作表");
  assert.equal((await trace()).sheets.length, 2);
});

test("linked operating budget, five-point sensitivity, multiple scenarios and explicit write-back", async t => {
  const { p, cell, click, button, write, text, field } = await setup(t);
  await cell("B4").click();
  await click("预算模板");
  await button("引用 B4").first().click();
  await field("营业成本").fill("C4");
  await field("期间费用").fill("50");
  await click("填入期间和单位"); await click("建立预算表");
  assert.equal(await text("B3"), "240.00");
  assert.equal(await text("C10"), "");
  await write("C4", "10%"); await write("C6", "50%"); await write("C9", "20%");
  assert.equal(await text("C10"), "79.20");
  await cell("C4").click(); await click("敏感性");
  assert.equal(await field("敏感性矩阵").locator("tbody tr").count(), 5);
  await field("试算值 1").fill("20%");
  assert.match(await field("试算结果").innerText(), /86.40/);
  await field("方案名称").fill("高增长"); await click("保存方案");
  await field("切换方案").selectOption(""); await field("试算值 1").fill("0%");
  await field("方案名称").fill("持平"); await click("保存方案");
  await click("查看其他方案 · 1");
  const comparison = await field("多方案对照").innerText();
  assert.match(comparison, /当前表[\s\S]*79.20[\s\S]*持平[\s\S]*72.00[\s\S]*高增长[\s\S]*86.40/);
  assert.equal(await text("C10"), "79.20");
  await click("写入原表"); await click("确认写入");
  assert.equal(await text("C10"), "72.00");
  await click("撤销");
  assert.equal(await text("C10"), "79.20");
  await cell("C4").click(); await click("敏感性");
  await field("切换方案").selectOption({ label: "高增长" });
  await click("删除方案"); await click("确认删除");
  assert.equal(await p.locator("dialog").count(), 0);
});

test("scenario defaults, renamed copies and four Excel downloads preserve source cells and the live model", async t => {
  const { p, cell, click, button, write, text, field, trace, download } = await setup(t, "", 910, 710);
  await write("E1", "增长率"); await write("F1", "预测收入");
  await write("E4", "10%"); await write("F4", "=B4*(1+E4)");
  await cell("A1").click(); await click("敏感性");
  assert.equal(await field("假设地址 1").inputValue(), "E4");
  assert.equal(await field("观察地址 1").inputValue(), "F4");
  await click("添加假设"); await field("假设地址 2").fill("B4");
  const samples = [["谨慎", "0%", "220"], ["中性", "10%", "240"], ["积极", "20%", "250"]];
  for (const [name, rate, revenue] of samples) {
    await field("方案名称").fill(name);
    await field("试算值 1").fill(rate); await field("试算值 2").fill(revenue);
    await click(name === "谨慎" ? "保存方案" : "另存方案");
  }
  const snapshot = await trace();
  assert.deepEqual(snapshot.sheets[0].scenarios.map(s => s.name), samples.map(a => a[0]));
  assert.ok(snapshot.sheets[0].scenarios.every(s => Number.isFinite(Date.parse(s.savedAt))));
  await click("关闭"); await click("Excel");
  assert.ok(await button("导出所选方案").isDisabled());
  assert.ok(await button("下载试算副本").isDisabled());
  const target = process.env.FINSIGHT_SHEET_TEST_ARTIFACTS;
  async function inspect(name, label) {
    const data = await download(label);
    if (target) await writeFile(join(target, name + ".xlsx"), data);
    // Inspect the actual OOXML without importing it through the writer's own decoder.
    const parts = unzipSync(data);
    const xml = id => parts["xl/worksheets/sheet" + id + ".xml"];
    return { model: strFromU8(xml(1)), report: xml(2) && strFromU8(xml(2)) };
  }
  const ordinary = await inspect("ordinary", "导出 XLSX");
  assert.equal(ordinary.report, undefined);
  const all = await inspect("all", "导出全部方案");
  assert.equal(all.model, ordinary.model);
  assert.match(all.report, /谨慎.*中性.*积极/s);
  assert.match(all.report, /<f>IF\(COUNT\(\$E9,F9\)=2,\(F9-\$E9\),/);
  assert.match(all.report, /FY2025.*测试版 1/s);
  await field("年度数据 · 谨慎").check(); await field("年度数据 · 积极").check();
  assert.ok(await button("下载试算副本").isDisabled());
  const selected = await inspect("selected", "导出所选方案");
  assert.equal(selected.model, ordinary.model);
  assert.match(selected.report, /谨慎.*积极/s);
  assert.doesNotMatch(selected.report, /中性/);
  await field("年度数据 · 谨慎").uncheck();
  const trial = await inspect("trial", "下载试算副本");
  const formula = ordinary.model.match(/<f>[^<]+<\/f><v>264<\/v>/)?.[0];
  assert.ok(formula && trial.model.includes(formula.replace(">264<", ">300<")));
  assert.match(trial.report, /积极/);
  assert.doesNotMatch(trial.report, /谨慎|中性/);
  if (target) await p.screenshot({ path: join(target, "delivery.png") });
  await click("关闭");
  assert.equal(await text("F4"), "264");
  assert.deepEqual(await trace(), snapshot);
});

test("chart designer, labels, dual axes, split resize, visible snapshots and PNG bytes", async t => {
  const { p, click, field, jump, download, trace } = await setup(t, "", 600, 570);
  await jump("A1:D4"); await click("创建图表");
  for (const type of ["折线图", "面积图", "柱状图", "散点图"]) await click(type);
  assert.match(await p.locator("dialog").innerText(), /散点图需要/);
  await field("图表数据区域").fill("B1:C4");
  await p.locator("dialog canvas").waitFor();
  await click("用选区"); await click("组合图");
  await field("图表标题").fill("营收与毛利率");
  await field("显示系列 2").uncheck();
  await field("系列颜色 1").fill("#167780");
  await field("系列名称 1").fill("收入");
  await field("系列坐标轴 3").selectOption("right");
  await field("数据标签").check();
  await field("显示图例").uncheck(); await field("显示图例").check();
  await click("插入图表");
  await p.locator(".fsx-chart canvas").waitFor();
  assert.deepEqual(await p.evaluate(() => [...document.querySelectorAll(".fsx-toolbar,.fsx-format,.fsx-chartbar")].map(el => el.scrollWidth <= el.clientWidth)), [true, true, true]);
  const divider = p.getByRole("separator", { name: "调整表格和图表比例" });
  await divider.press("ArrowUp");
  assert.equal(await divider.getAttribute("aria-valuenow"), "47");
  await p.setViewportSize({ width: 1220, height: 720 });
  await p.locator(".fsx-layout.is-side").waitFor();
  await divider.press("ArrowRight");
  assert.equal(await divider.getAttribute("aria-valuenow"), "50");
  await click("加入图库");
  await p.waitForFunction(() => window.sheetTrace.figures.length === 1);
  const image = await p.evaluate(() => window.sheetTrace.figures[0]);
  assert.match(image.source, /FY2025.*百万元.*测试版 1/);
  assert.match(image.png, /^data:image\/png;base64,iVBOR/);
  const png = await download("下载图表 PNG");
  assert.ok(png.readUInt32BE(16) >= 1080 && png.readUInt32BE(20) >= 620);
  await click("编辑图表"); await field("图表标题").fill("新标题"); await click("保存图表");
  assert.equal((await trace()).sheets[0].charts[0].title, "新标题");
  await click("Excel");
  const book = unzipSync(await download("导出 XLSX"));
  assert.match(strFromU8(book["xl/charts/chart1.xml"]), /新标题/);
  await p.getByText(/含 1 张可编辑图表/).waitFor();
  await click("关闭");
  await click("删除图表"); await click("确认删除");
  assert.equal((await trace()).sheets[0].charts.length, 0);
});

test("browser worker exports an XLSX, reimports a copy, returns original bytes, and warns on oversized files", async t => {
  const { p, click, field, write, text, download } = await setup(t);
  await write("E2", "=SUM(B2:B4)");
  await click("Excel");
  const bytes = await download("导出 XLSX");
  assert.equal(bytes.subarray(0, 2).toString(), "PK");
  const upload = buffer => field("导入 XLSX").setInputFiles({ name: "核对.xlsx", mimeType: "application/octet-stream", buffer });
  await upload(Buffer.alloc(5 * 1024 * 1024 + 1));
  await p.getByText(/文件超过 5 MiB/).waitFor();
  await upload(bytes);
  await click("确认导入");
  assert.equal(await text("E2"), "620");
  await click("Excel"); assert.deepEqual(await download("下载原件"), bytes);
});

test("read-only snapshots cannot write, including through keyboard and scenario dialogs", async t => {
  const { p, cell, click, button, field, key, text } = await setup(t, "?readOnly");
  await cell("B4").click(); await key("Delete"); await key("F2"); await p.keyboard.type("999"); await key("Enter");
  assert.equal(await text("B4"), "240");
  assert.equal(await button("新增工作表").count(), 0);
  await click("敏感性");
  assert.equal(await button("写入原表").count(), 0);
  await click("关闭"); await click("Excel");
  assert.equal(await field("导入 XLSX").count(), 0);
  assert.equal(await p.evaluate(() => window.sheetTrace.writes), 0);
});

test("project picker loads other workbooks lazily, keeps duplicate names distinct and reports the inserted version", async t => {
  const { p, field, click, text, trace, button } = await setup(t, "?project");
  await click("项目数据");
  assert.equal(await button("导入新工作表").count(), 0);
  await click("载入工作簿");
  await field("数据表").waitFor();
  await click("载入工作簿");
  const choices = field("数据表").locator("option");
  assert.deepEqual(await choices.allTextContents(), ["同名稿 / 历史 · v3 · 2 行 · a12345", "同名稿 / 历史 · v3 · 2 行 · b12345"]);
  await click("导入新工作表");
  assert.equal(await text("B2"), "66");
  assert.deepEqual((await trace()).sheets[1].upstream, { id: "entry-b12345", sheetId: "s1", revision: 3 });
  assert.deepEqual(await p.evaluate(() => window.sheetTrace.inserted), ["entry-b12345"]);
  await click("项目数据");
  await field("数据表").selectOption("0");
  assert.equal(await button("刷新当前表").count(), 0);
});

test("long financial labels leave a real chart area in a narrow split and retain all six legend entries", async t => {
  const { p, click } = await setup(t, "?empty", 600, 555);
  const labels = ["营业收入", "经营活动现金净流量", "购置固定资产和其他资产支出"]
    .flatMap(name => ["甲公司 · " + name + " · 百万美元", "乙公司 · " + name + " · 百万美元"]);
  const rows = [["期间", ...labels], ...Array.from({ length: 6 }, (_, i) =>
    ["202" + (i + 1) + "-06-30 · 单季", 20 + i * 5, 30 + i * 3, 10 + i * 4, 20 + i * 3, 5 + i, 6 + i])];
  await p.evaluate(rows => window.sheetTrace.restore({ seed: { title: "同业测试表", rows } }), rows);
  await p.getByRole("tab", { name: "同业测试表" }).waitFor();
  await click("创建图表"); await click("插入图表");
  const canvas = p.locator(".fsx-chart canvas");
  await p.waitForFunction(() => {
    const canvas = document.querySelector(".fsx-chart canvas");
    if (!canvas?.width || !canvas.height) return false;
    const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let count = 0;
    for (let i = 0; i < pixels.length; i += 4) if (pixels[i] === 40 && pixels[i + 1] === 108 && pixels[i + 2] === 157) count++;
    return count > 250;
  });
  assert.equal(await p.locator(".fsx-legend [role=listitem]").count(), 6);
  const original = (await canvas.boundingBox()).height;
  await click("放大图表");
  await p.waitForFunction(h => document.querySelector(".fsx-chart canvas").clientHeight > h, original);
  await click("还原分栏");
  await p.locator(".fsx-sheet").waitFor({ state: "visible" });
});
