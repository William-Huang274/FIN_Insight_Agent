import {test, before, after} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright';
import {strFromU8, unzipSync, zipSync, strToU8} from 'fflate';
import {bundle, surface} from './publishing-browser.mjs';

let files, browser;
before(async () => {
  files = await bundle();
  browser = await chromium.launch({channel: process.env.FINSIGHT_TEST_BROWSER || undefined});
});

after(async () => {await browser?.close();});

const summary = '# 一季度观察\n\n现金**净流量**变动。\n\n## 主要数据\n\n' +
  '| 项目 | 2024 | 2025 |\n| --- | ---: | ---: |\n| 现金净流量 | -7.08 | 12.32 |\n\n' +
  '来源　[年报](https://example.org/annual.pdf)\n\n- 季节性影响\n- 账期变化';
const report = {
  title: '公开披露', period: '2025 年度', unit: '人民币百万元', ref: '第 23 页',
  url: 'https://example.org/report',
};
const table = {
  title: '年度跟踪表',
  rows: [['科目', '本期'], ['经营现金流', -2.23], ['期末现金', 0]],
  sourceCells: {B2: report, B3: report},
};
const picture = {
  title: '现金流图', source: '公开披露 · 百万元', originId: 'series-cash', originRevision: 4,
  png: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
};
async function setup(t, data, options = {}, width = 960) {
  const ui = await surface(browser, files, width);
  t.after(async () => {
    await ui.page.close();
    assert.deepEqual(ui.errors, []);
    assert.deepEqual(ui.requests, []);
  });
  await ui.open({data, figures: [picture], tables: [table], ...options});
  return ui;
}

async function download(page, action) {
  const [file] = await Promise.all([page.waitForEvent('download'), action()]);
  assert.equal(await file.failure(), null);
  return readFile(await file.path());
}

async function officePackage(page, bytes) {
  const files = unzipSync(bytes);
  assert.ok(files['[Content_Types].xml']);
  const xml = Object.fromEntries(Object.entries(files)
    .filter(([name]) => /\.(xml|rels)$/.test(name))
    .map(([name, bytes]) => [name, strFromU8(bytes)]));
  const invalid = await page.evaluate(parts => Object.keys(parts).filter(name =>
    new DOMParser().parseFromString(parts[name], 'application/xml').querySelector('parsererror')), xml);
  assert.deepEqual(invalid, []);
  return {files, xml};
}

async function selectLine(page, locator) {
  await locator.click();
  await page.keyboard.press('Home');
  await page.keyboard.press('Shift+End');
}

test('active Find match, including emphasis, becomes the assistant selection, not a prior paragraph', async t => {
  const {page, button, state} = await setup(t, {markdown: '不能动\n\n## 保留标题\n\n年度**增量**要核实。\n\n第二个增量'});
  const doc = page.locator('.fp-manuscript');
  await selectLine(page, doc.locator('p').first());
  await button('查找和替换').click();
  await page.getByLabel('查找内容').fill('年度增量要核实。');
  await button('向 AI 提问或编辑选区').click();
  assert.equal((await state()).asked, '年度增量要核实。');
  await page.getByLabel('查找内容').fill('增量');
  await button('下一个匹配').click();
  await button('关闭查找').click();
  await button('向 AI 提问或编辑选区').click();
  assert.equal((await state()).asked, '增量');
  await page.evaluate(() => window.publishing.asked.apply('改善'));
  assert.equal(await doc.locator('p').last().innerText(), '第二个改善');
  assert.equal(await doc.locator('strong').innerText(), '增量');
  assert.equal(await doc.locator('p').first().innerText(), '不能动');
  assert.equal(await doc.locator('h2').innerText(), '保留标题');
});

test('long figure provenance stays outside the manuscript, reopens, and exports as optional native comments', async t => {
  const source = ['现金!A1:D5', ...Array.from({length: 24}, (_, i) => '原表第 ' + i +
    ' 行 · FORM::' + 'a'.repeat(32) + ' · https://example.org/doc?row=' + i)].join('\n');
  const {page, button, state, open} = await setup(t, {markdown: '现金回顾'}, {figures: [{...picture, source}]});
  const doc = page.locator('.fp-manuscript');
  await doc.focus();
  await page.keyboard.press('Control+End');
  await page.keyboard.press('Enter');
  await button('插入图片或项目数据').click();
  await page.getByRole('dialog').getByRole('button', {name: /现金流图/}).click();
  await page.getByRole('dialog').waitFor({state: 'hidden'});
  const {data} = await state();
  assert.match(JSON.stringify(data.doc), /row=23/);
  await open({data, id: 'another-document', figures: [
    {...picture, originRevision: 9, galleryId: 'snapshot-123', galleryRevision: 2, source: '回测!B2:G9\n第二张表', title: '回测图'}
  ]});
  assert.match(await doc.innerText(), /现金!A1:D5/);
  assert.doesNotMatch(await doc.innerText(), /FORM::|row=23/);
  await page.getByRole('button', {name: /图表出处/}).click();
  assert.match(await page.getByRole('dialog').innerText(), /row=23/);
  await button('关闭对话框').click();
  const before = await doc.innerText();
  await doc.getByRole('img', {name: '现金流图'}).click();
  await page.getByLabel('图片宽度').selectOption('420');
  await button('替换图表与出处').click();
  const picker = page.getByRole('dialog');
  assert.equal(await picker.locator('input[type=file]').count(), 0);
  await picker.getByRole('button', {name: /回测图/}).click();
  await picker.waitFor({state: 'hidden'});
  const changed = (await state()).data.doc;
  assert.match(await doc.innerText(), /现金回顾[\s\S]*回测!B2:G9 · 工作簿版本 9 · 图版 2/);
  assert.match(JSON.stringify(changed), /snapshot-123/);
  assert.doesNotMatch(JSON.stringify(changed), /row=23/);
  assert.equal(changed.content.length, data.doc.content.length);
  assert.equal(await doc.getByRole('img', {name:'回测图'}).getAttribute('width'), '420');
  await button('撤销').click();
  assert.equal(await doc.innerText(), before);
  for (const detail of [true, false]) {
    await button('导出文稿').click();
    const modal = page.getByRole('dialog');
    await modal.getByLabel(/附图表/).setChecked(detail);
    await modal.getByLabel(/紧凑排版/).check();
    const bytes = await download(page, () => modal.getByRole('button', {name: /Word/}).click());
    const {xml} = await officePackage(page, bytes);
    assert.doesNotMatch(xml['word/document.xml'], /row=23/);
    assert.equal(xml['word/document.xml'].includes('w:commentRangeStart'), detail);
    assert.equal((xml['word/comments.xml'] || '').includes('row=23'), detail);
    assert.match(xml['word/document.xml'], /w:top="800"/);
  }
  await button('导出文稿').click();
  const md = await download(page, () => page.getByRole('dialog').getByRole('button', {name: /Markdown/}).click());
  assert.match(md.toString(), /## 图表出处[\s\S]+row=23/);
});

test('rich editing, literal matches across styles, table updates and undo at 600 px', async t => {
  const {page, button, state} = await setup(t, {markdown: summary}, {}, 600);
  const article = page.locator('.fp-manuscript');
  assert.equal(await article.locator('h1').textContent(), '一季度观察');
  assert.equal(await article.locator('td').count(), 3);
  await button('文稿大纲').click();
  await page.getByRole('navigation', {name: '章节导航'}).getByText('主要数据').click();
  await button('文稿大纲').click();
  await button('查找和替换').click();
  await page.getByLabel('查找内容').fill('现金净流量');
  await page.getByLabel('替换内容').fill('净额');
  await button('全部替换').click();
  assert.equal((await article.innerText()).split('净额').length, 3);
  await button('关闭查找').click();
  await button('撤销').click();
  assert.equal(await article.locator('strong').first().textContent(), '净流量');
  await button('重做').click();
  const pageTop = async () => (await page.locator('.fp-pages').boundingBox()).y;
  const start = await pageTop();
  await article.locator('td').first().click();
  await button('下方插入行').click();
  assert.equal(await article.locator('tr').count(), 3);
  await button('右侧插入列').click();
  assert.equal(await article.locator('td').count(), 8);
  await button('撤销').click();
  assert.equal(await article.locator('td').count(), 6);
  assert.equal(await pageTop(), start, 'context controls must not move text under the pointer');
  await selectLine(page, article.locator('h1'));
  await button('斜体').click();
  await page.getByLabel('字体', {exact: true}).selectOption('宋体');
  await page.getByLabel('字号').selectOption('18pt');
  await button('居中').click();
  assert.equal(await article.locator('h1 em').textContent(), '一季度观察');
  assert.match(JSON.stringify((await state()).data.doc), /18pt/);
  assert.equal(await article.locator('h1').evaluate(el => el.style.textAlign), 'center');
  assert.equal(await page.locator('.fp-editor').evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
});

test('AI changes apply to the captured selection only, read-only drafts reject manual edits', async t => {
  const {page, button, state, open} = await setup(t, {markdown: '原来的判断'});
  const p = page.locator('.fp-manuscript p').first();
  await selectLine(page, p);
  await button('向 AI 提问或编辑选区').click();
  assert.equal((await state()).asked, '原来的判断');
  await page.evaluate(() => window.publishing.asked.apply('新的判断'));
  assert.equal(await p.innerText(), '新的判断');
  await selectLine(page, p);
  await button('向 AI 提问或编辑选区').click();
  await page.keyboard.press('End');
  await page.keyboard.insertText('，待核对');
  await page.evaluate(() => window.publishing.asked.apply('禁止覆盖'));
  assert.equal(await p.innerText(), '新的判断，待核对');
  assert.match((await state()).notifications.at(-1), /选区已变化/);
  await open({data: (await state()).data, readOnly: true});
  assert.equal(await page.locator('.fp-manuscript').getAttribute('contenteditable'), 'false');
  assert.equal(await p.innerText(), '新的判断，待核对');
  assert.equal(await button('导入 Word、Markdown 或 TXT').count(), 0);
  assert.equal((await state()).changes, 0);
});

test('remote images, active content, unsafe links and persisted attributes stay inert', async t => {
  const {page, open} = await setup(t, {markdown: '![图注](https://example.org/tracker.gif)\n\n[无效链接](javascript:alert(1))'});
  const editor = page.locator('.fp-manuscript');
  await editor.focus();
  await page.keyboard.press('Control+End');
  await editor.evaluate(el => {
    const data = new DataTransfer();
    data.setData('text/html', '<p style="background:url(https://example.org/a)">保留<strong>粗体</strong>' +
      '<img src="https://example.org/b" onerror="alert(1)"><a href="javascript:alert(1)">链接</a>' +
      '<iframe src="https://example.org/c"></iframe><script>alert(1)</script></p>');
    el.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: data}));
  });
  assert.equal(await editor.locator('strong').innerText(), '粗体');
  assert.equal(await editor.locator('script,iframe,img[src],a[href^="javascript:"]').count(), 0);
  await open({data: {doc: {type: 'doc', content: [{type: 'paragraph', content: [
    {type: 'image', attrs: {src: 'https://example.org/t', alt: '未加载'}},
    {type: 'text', text: '原文', marks: [{type: 'link', attrs: {href: 'javascript:alert(1)'}}]},
  ]}]}}});
  assert.match(await editor.innerText(), /原文/);
  assert.equal(await editor.locator('img[src],a').count(), 0);
});

test('native Word and Markdown exports retain tables, images, signs, source references and links', async t => {
  const {page, button, state} = await setup(t, {markdown: summary});
  const editor = page.locator('.fp-manuscript');
  await editor.focus();
  await page.keyboard.press('Control+End');
  await page.keyboard.press('Enter');
  await page.keyboard.press('Enter');
  for (const title of ['现金流图', '年度跟踪表']) {
    await button('插入图片或项目数据').click();
    await page.getByRole('dialog').getByRole('button', {name: new RegExp(title)}).click();
    await page.getByRole('dialog').waitFor({state: 'hidden'});
  }
  assert.equal(await editor.locator('table').count(), 2);
  const extracted = await page.evaluate(() => window.publishing.extract());
  assert.match(extracted, /原表 B2、B3/);
  assert.match(extracted, /版本 4/);
  assert.doesNotMatch(extracted, /base64/);
  await button('导出文稿').click();
  const markdown = await download(page, () => page.getByRole('dialog').getByRole('button', {name: /Markdown/}).click());
  assert.match(markdown.toString(), /data:image\/png;base64/);
  await button('导出文稿').click();
  const docx = await download(page, () => page.getByRole('dialog').getByRole('button', {name: /Word/}).click());
  const {files, xml} = await officePackage(page, docx);
  const body = xml['word/document.xml'];
  assert.equal(body.match(/<w:tbl>/g).length, 2);
  assert.equal(body.match(/<w:tblHeader\b/g).length, 2);
  assert.match(body, /<w:pStyle w:val="Heading1"/);
  assert.match(body, /<w:numPr>/);
  assert.match(body, /-2\.23/);
  assert.match(body, /<w:hyperlink/);
  assert.match(body, /原表 B2、B3/);
  assert.match(xml['word/_rels/document.xml.rels'], /https:\/\/example.org\/report/);
  assert.ok(Object.keys(files).find(name => /^word\/media\/.+png$/.test(name)));
  await page.getByLabel('选择文稿文件').setInputFiles({name: '重新导入.docx', mimeType: 'application/octet-stream', buffer: docx});
  await button('替换整篇').click();
  assert.equal(await editor.locator('th').count(), 5);
  assert.equal(await editor.locator('td').count(), 7);
  assert.equal(await editor.locator('img[src]').count(), 1);
  assert.match(await editor.innerText(), /-7\.08/);
  assert.match(await editor.innerText(), /第 23 页/);
  assert.match((await state()).notifications.at(-1), /已导入/);
});

test('failed imports keep the current draft untouched', async t => {
  const {page, state} = await setup(t, {markdown: '保留这一段'});
  const bytes = zipSync({'word/vbaProject.bin': strToU8('dummy')});
  await page.getByLabel('选择文稿文件').setInputFiles({name: '不支持.docx', mimeType: 'application/octet-stream', buffer: Buffer.from(bytes)});
  await page.waitForFunction(() => window.publishing.notifications.length);
  assert.match((await state()).notifications[0], /含宏文件/);
  assert.equal((await state()).changes, 0);
  assert.equal(await page.locator('.fp-manuscript').innerText(), '保留这一段');
});

const twoPages = '# 第一张\n\n收入情况\n\n---\n\n# 第二张\n\n经营现金流变化';
const present = {deck: true};
test('slides from Markdown support notes, move, copy, delete, undo, keyboard presentation and read-only reopen', async t => {
  const {page, button, state, open} = await setup(t, {markdown: twoPages}, present, 600);
  const title = page.getByLabel('幻灯片标题');
  assert.equal(await title.inputValue(), '第一张');
  await button('选择第 2 页').click();
  assert.equal(await title.inputValue(), '第二张');
  await title.fill('经营活动现金流');
  await page.getByLabel('幻灯片正文').fill('回款节奏待核实');
  await page.getByLabel('本页演讲者备注').fill('进一步阅读原文');
  await button('上移一页').click();
  await button('复制当前页').click();
  assert.equal((await state()).data.slides.length, 3);
  await button('删除当前页').click();
  await button('撤销').click();
  assert.equal((await state()).data.slides.length, 3);
  await button('重做').click();
  assert.equal((await state()).data.slides.length, 2);
  await button('新增幻灯片').click();
  await title.fill('风险提示');
  await button('选择第 3 页').dragTo(button('选择第 1 页'));
  const {data} = await state();
  assert.deepEqual(data.slides.map(s => s.title), ['风险提示', '经营活动现金流', '第一张']);
  await button('从当前页放映').click();
  await page.keyboard.press('End');
  const show = page.getByRole('dialog', {name: '幻灯片放映'});
  assert.match(await show.innerText(), /第一张/);
  await page.keyboard.press('ArrowLeft');
  assert.match(await show.innerText(), /回款节奏待核实/);
  assert.doesNotMatch(await show.innerText(), /进一步阅读原文/);
  await page.keyboard.press('Escape');
  await show.waitFor({state: 'hidden'});
  assert.equal(await page.locator('.fp-editor').evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
  await open({data, deck: true, readOnly: true});
  assert.equal(await button('删除当前页').count(), 0);
  await button('选择第 2 页').click();
  assert.equal(await page.getByLabel('本页演讲者备注').inputValue(), '进一步阅读原文');
  assert.equal(await page.getByLabel('本页演讲者备注').isEditable(), false);
  assert.equal((await state()).changes, 0);
});

test('four finance templates have editable content and instructions and never overwrite existing slides', async t => {
  const {page, button, state, open} = await setup(t, {}, present);
  for (const [name, count] of [['研究简报', 4], ['财报点评', 5], ['行业周报', 5], ['内部投资建议', 6]]) {
    await open({data: {}, deck: true, title: '未命名演示'});
    await button('选择演示模板').click();
    await button('使用' + name + '模板').click();
    const {data} = await state();
    assert.equal(data.slides.length, count);
    assert.equal(data.slides[0].title, name);
    assert.ok(data.slides.every(slide => slide.notes));
    await page.getByLabel('幻灯片标题').fill('保留原稿');
    await button('选择演示模板').click();
    await button('使用研究简报模板').click();
    assert.equal((await state()).data.slides[0].title, '保留原稿');
    assert.equal((await state()).data.slides.length, count + 4);
  }
});

test('slide AI targets the selected phrase and rejects stale pages or values', async t => {
  const {page, button, state} = await setup(t, {markdown: twoPages}, present);
  const body = page.getByLabel('幻灯片正文');
  await body.focus();
  await page.keyboard.press('Home');
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Shift+ArrowRight');
  await button('向 AI 提问或编辑选区').click();
  assert.equal((await state()).asked, '收入');
  await page.evaluate(() => window.publishing.asked.apply('回款'));
  assert.equal(await body.inputValue(), '回款情况');
  await button('向 AI 提问或编辑选区').click();
  await button('选择第 2 页').click();
  await page.evaluate(() => window.publishing.asked.apply('不应应用'));
  assert.equal(await body.inputValue(), '经营现金流变化');
  assert.match((await state()).notifications.at(-1), /页面或选区已变化/);
  await button('向 AI 提问或编辑选区').click();
  await body.fill('手动修正');
  await page.evaluate(() => window.publishing.asked.apply('不应覆盖'));
  assert.equal(await body.inputValue(), '手动修正');
});

test('PowerPoint contains native text boxes, a native table, embedded image, notes and full source identity', async t => {
  const {page, button, state} = await setup(t, {markdown: twoPages}, present);
  await button('选择第 2 页').click();
  await page.getByLabel('本页演讲者备注').fill('复核盈利 & 现金流 <原件>');
  await page.getByLabel('整份主题').selectOption('jade');
  for (const title of ['现金流图', '年度跟踪表']) {
    await button('插入图片或项目数据').click();
    await page.getByRole('dialog').getByRole('button', {name: new RegExp(title)}).click();
    await page.getByRole('dialog').waitFor({state: 'hidden'});
  }
  await button('编辑幻灯片表格').click();
  await page.getByLabel('第 2 行第 2 列').fill('-3.55');
  await button('更新表格').click();
  const {data} = await state();
  assert.equal(data.slides.length, 3);
  assert.equal(data.slides[2].editedTable, true);
  assert.equal(data.slides[2].table.rows[1][1], '-3.55');
  assert.equal(data.slides[2].table.rows[2][1], 0);
  const summary = await page.evaluate(() => window.publishing.extract(true));
  assert.match(summary, /版本 4/);
  assert.match(summary, /原表 B2、B3/);
  assert.doesNotMatch(summary, /base64/);
  const bytes = await download(page, () => button('导出 PowerPoint').click());
  const {files, xml} = await officePackage(page, bytes);
  const pages = Object.keys(xml).filter(k => /^ppt\/slides\/slide\d+\.xml$/.test(k));
  assert.equal(pages.length, 3);
  assert.match(xml['ppt/slides/slide1.xml'], /<a:t>第一张<\/a:t>/);
  assert.match(xml['ppt/slides/slide2.xml'], /<p:pic>/);
  assert.match(xml['ppt/slides/slide3.xml'], /<a:tbl>/);
  assert.match(xml['ppt/slides/slide3.xml'], /<a:t>-3\.55<\/a:t>/);
  assert.match(xml['ppt/notesSlides/notesSlide2.xml'], /复核盈利 &amp; 现金流 &lt;原件&gt;/);
  assert.match(xml['ppt/notesSlides/notesSlide2.xml'], /series-cash · 版本 4/);
  assert.match(xml['ppt/notesSlides/notesSlide3.xml'], /公开披露 · 2025 年度 · 人民币百万元 · 第 23 页（原表 B2、B3）/);
  assert.ok(Object.keys(files).some(name => /^ppt\/media\/.+png$/.test(name)));
  const bounds = await page.evaluate(slides => slides.map(source => {
    const doc = new DOMParser().parseFromString(source, 'application/xml');
    return Array.from(doc.getElementsByTagNameNS('*', 'xfrm')).map(transform => {
      const start = transform.getElementsByTagNameNS('*', 'off')[0];
      const size = transform.getElementsByTagNameNS('*', 'ext')[0];
      return ['x', 'y', 'cx', 'cy'].map((key, i) => Number((i < 2 ? start : size).getAttribute(key)) / 9525);
    }).filter(([, , w, h]) => w > 0 && h > 0);
  }), pages.map(k => xml[k]));
  for (const shapes of bounds) for (const [i, shape] of shapes.entries()) {
    const [x, y, w, h] = shape;
    assert.ok(x >= 0 && y >= 0 && x + w <= 1280.01 && y + h <= 720.01);
    for (const [a, b, c, d] of shapes.slice(i + 1)) {
      assert.ok(x + w <= a + .01 || a + c <= x + .01 || y + h <= b + .01 || b + d <= y + .01);
    }
  }
});

test('oversized tables and long paragraphs split without dropping source cells or body text', async t => {
  const wide = {
    title: '一至八月',
    rows: Array.from({length: 13}, (_, i) => Array.from({length: 9}, (_, j) =>
      i === 0 ? (j ? j + ' 月' : '项目') : (j ? 100 * i + j : '科目 ' + i))),
    sourceCells: {B2: report, I13: {...report, ref: '第 31 页'}},
  };
  const {page, state, button, open} = await setup(t, {}, {deck: true, tables: [wide]});
  await button('插入图片或项目数据').click();
  await page.getByRole('dialog').getByRole('button', {name: /一至八月/}).click();
  const {data} = await state();
  assert.ok(data.slides.length >= 4);
  const values = data.slides.flatMap(s => s.table.rows.slice(1).flatMap(r => r.slice(1)));
  assert.deepEqual(values.sort(), wide.rows.slice(1).flatMap(r => r.slice(1)).sort());
  assert.equal(data.slides.at(-1).table.sourceCells.I13.ref, '第 31 页');
  assert.equal(data.slides[0].table.sourceCells.B2.url, report.url);
  await open({data: {}, deck: true});
  const body = '第一个条件仍需核实。第二个条件已经记录。'.repeat(55);
  await page.getByLabel('幻灯片正文').fill(body);
  await button('拆分长文').click();
  assert.equal((await state()).data.slides.map(s => s.body).join(''), body);
  assert.equal(await page.getByRole('alert').count(), 0);
});

test('long Chinese Markdown and GFM tables stay within the drawing space after inserting a chart and table', async t => {
  const passage = '比较两次披露时，应将期间、单位和口径放到一起核对。原文定位需要保留，判断仍需复核。';
  const markdown = '# 跟踪笔记\n\n' + Array.from({length: 7}, (_, i) =>
    '## 第 ' + (i + 1) + ' 组\n\n' + [passage.repeat(6), passage.repeat(8)].join('\n\n')).join('\n\n') +
    '\n\n## 可比口径\n\n| 指标 | FY25 |\n| --- | ---: |\n| 同比 | -8.7% |\n\n来源　末页说明';
  const {page, button, state} = await setup(t, {markdown}, present);
  await button('新增幻灯片').click();
  await page.getByLabel('页面版式').selectOption('evidence');
  await button('插入图表或项目数据').click();
  await page.getByRole('dialog').getByRole('button', {name: /现金流图/}).click();
  await page.getByRole('dialog').waitFor({state: 'hidden'});
  await button('插入图片或项目数据').click();
  await page.getByRole('dialog').getByRole('button', {name: /年度跟踪表/}).click();
  const {data} = await state();
  assert.equal(data.slides.filter(s => s.table).length, 2);
  assert.ok(data.slides.some(s => s.table?.rows[1][1] === '-8.7%' && s.source === '末页说明'));
  assert.equal(data.slides.map(s => s.body).join('').split(passage).length - 1, 7 * 14);
  for (const width of [600, 1000]) {
    await page.setViewportSize({width, height: 730});
    const overflow = await page.evaluate(async () => {
      const issues = [];
      for (const [i, page] of document.querySelectorAll('.fp-thumbs button').entries()) {
        page.click();
        await new Promise(resolve => requestAnimationFrame(resolve));
        const content = document.querySelectorAll('.fp-canvas .fp-slide-text, .fp-canvas .fp-slide-media');
        if (document.querySelector('.fp-warning') || [...content].some(el =>
          el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)) issues.push(i + 1);
      }
      return issues;
    });
    assert.deepEqual(overflow, []);
  }
});
