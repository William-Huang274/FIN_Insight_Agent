import test from 'node:test';
import assert from 'node:assert/strict';
import { browserPage, origin, id, run, cp } from './reader-fixture.mjs';

const asset = 'UPLOAD::' + '1'.repeat(32);
const path = '/workspace/assets?view=files&project=' + run + '&asset=' + encodeURIComponent(asset);
const code = 'SRC::' + 'a'.repeat(32);
const text =
  '**实际收支：**上半年余 **42.61**。中文**判断。**继续核实[历史稿（第 1 版）](' +
  path +
  ')。\n\n[公司季报，2026-01-01，' +
  code +
  '](https://example.org/report?q=1#cash)\n\n' +
  '[脚本](javascript:alert(1)) [跳转](//example.org/a) [退出](/auth/logout) [重复](' +
  path +
  '&asset=another) [凭据](https://me:pw@example.org/) [伪造](http://localhost:5173/api/v1/private) ![远程图](https://example.org/img)\n\n' +
  '\x60**保留代码**\x60\n\n' +
  '正文。'.repeat(105);
const ref = { project_id: run, asset_id: 'doc', kind: 'document', version_id: asset, digest: 'b'.repeat(64) };
const old = {
  ref,
  title: '早期判断.md',
  sequence: 1,
  role: 'report',
  status: 'complete',
  access_status: 'active',
  created_at: '2025-01-01',
};
const other = { ...old, title: '新版本', sequence: 2, ref: { ...ref, version_id: 'different' } };
async function fixture(t) {
  const f = await browserPage(1280, { popups: true }),
    { browser, page, state, writes, errors } = f;
  t.after(async () => {
    await browser.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(writes, []);
  });
  const messages = ['a', 'b'].flatMap((k) => [
    { id: k, role: 'user', content: '核对' },
    { id: k + '1', role: 'assistant', content: text, final_answer: true },
  ]);
  state.chat = {
    thread_id: id,
    title: '核对',
    messages,
    events: [],
    status: 'idle',
    runs: [],
    checkpoint_id: cp,
  };
  state.evidence = {
    checkpoint_id: cp,
    actions: [],
    items: [],
    citations: [],
    warnings: [],
    next_offset: null,
  };
  const note = { id: 'n', title: '样例底稿', actor: 'writer', version: 1, preview: '已保存' };
  state.extra = (u) => {
    if (u.pathname.endsWith('/working-notes'))
      return u.searchParams.has('note_id')
        ? { ...note, found: true, body: text, next_offset: null, is_current: true }
        : { items: [note], next_offset: null };
    if (u.pathname.endsWith('/asset-workspace/projects/' + run))
      return { items: [{ ...ref, current: other, versions: [other, old] }] };
    if (u.pathname.endsWith('/asset-workspace/profile')) return { version: 0, body: '' };
    if (u.pathname.endsWith('/projects'))
      return { projects: [{ id: run, name: '档案' }], assignments: {}, revision: 0, pinned: [] };
  };
  return f;
}
test('old and latest answers, enlarged text and notes use safe links with readable labels and unchanged source IDs', async (t) => {
  const { page, state, requests } = await fixture(t);
  let called;
  state.archive = (r) => {
    called = r;
    return { version: old, editable: false, text: '## 已定位的第一版\n\n' + text, truncated: false };
  };
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  await page.locator('.chat-turn .fs-assistant-message.assistant').nth(1).waitFor();
  const answers = page.locator('.fs-assistant-message.assistant');
  await answers.first().getByRole('button', { name: '放大正文' }).click();
  for (const a of [answers.first(), answers.last()]) {
    const body = a.locator('.read-manuscript');
    await body.getByText('实际收支：', { exact: true }).waitFor();
    assert.deepEqual(await body.locator('strong').allTextContents(), ['实际收支：', '42.61', '判断。']);
    assert.equal(await body.locator('code').innerText(), '**保留代码**');
    assert.equal(await body.locator('img').count(), 0);
    const links = body.getByRole('link');
    assert.equal(await links.count(), 2);
    assert.deepEqual(await links.allTextContents(), ['历史稿（第 1 版）', '公司季报，2026-01-01']);
    for (const link of await links.all()) {
      assert.equal(await link.getAttribute('target'), '_blank');
      assert.equal(await link.getAttribute('rel'), 'noopener noreferrer');
    }
    assert.equal(await links.last().getAttribute('href'), 'https://example.org/report?q=1#cash');
    assert.equal(await links.last().getAttribute('title'), code);
    await body.getByRole('button', { name: '查看来源编号' }).click();
    await body.getByText(code, { exact: true }).waitFor();
  }
  const draft = page.getByLabel('发送消息');
  await draft.fill('未发送');
  await page
    .context()
    .route('https://example.org/**', (r) =>
      r.fulfill({ contentType: 'text/html', body: '<main id="cash">Publication</main>' }),
    );
  const [publisher] = await Promise.all([
    page.waitForEvent('popup'),
    answers
      .first()
      .getByRole('link', { name: /公司季报/ })
      .click(),
  ]);
  await publisher.getByText('Publication').waitFor();
  assert.equal(publisher.url(), 'https://example.org/report?q=1#cash');
  assert.equal(await publisher.evaluate(() => window.opener === null && document.referrer === ''), true);
  await publisher.close();
  const [tab] = await Promise.all([
    page.waitForEvent('popup'),
    answers
      .first()
      .getByRole('link', { name: /历史稿/ })
      .click(),
  ]);
  await tab.getByRole('heading', { name: '已定位的第一版' }).waitFor();
  assert.equal(tab.url(), origin + path);
  assert.deepEqual(called, ref);
  assert.equal(await tab.evaluate(() => window.opener === null && document.referrer === ''), true);
  await tab
    .getByLabel('资产正文')
    .getByRole('link', { name: /公司季报/ })
    .waitFor();
  await tab.close();
  assert.equal(await draft.inputValue(), '未发送');
  await page.getByRole('button', { name: '添加资料或复用研究' }).click();
  await page.getByRole('button', { name: '工作底稿与记忆' }).click();
  await page.getByRole('button', { name: '工作底稿', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '工作底稿' });
  await dialog.getByRole('button', { name: /样例底稿/ }).click();
  await dialog.getByRole('link', { name: /历史稿/ }).waitFor();
  assert.equal(
    requests.some((u) => u.pathname.includes('/messages/')),
    false,
  );
});

test('only bare filing URLs drop surrounding full-width punctuation and keep the explanation', async (t) => {
  const { page, state } = await fixture(t);
  const filing = 'https://example.org/report.htm';
  const named = 'https://example.org/中文（更新）';
  const authored = filing + '）：现金流量表';
  const escaped = filing + '%EF%BC%89%EF%BC%9A';
  state.chat.messages.at(-1).content = [
    '出处（本期，' + authored + ' 见第一栏。',
    filing + '；另见调节表。',
    named,
    '[' + authored + '](' + authored + ')',
    escaped,
  ].join('\n\n');
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  const body = page.locator('.fs-assistant-message.assistant').last();
  const anchors = body.locator('a.reading-link');
  await anchors.first().waitFor();
  assert.deepEqual(await anchors.evaluateAll((as) => as.map((a) => a.href)), [
    filing, filing, new URL(named).href, new URL(authored).href, escaped,
  ]);
  assert.ok((await body.innerText()).includes('（本期，' + authored + ' 见第一栏。'));
});

test('long receipt IDs collapse only in prose, not in code, identifiers or links, with intact Unicode citations', async (t) => {
  const { page, state, requests } = await fixture(t);
  const calc = 'CALC::2d574088f97328e44869c3b0';
  const passage = 'PASSAGE::CHUNK::' + '3'.repeat(32);
  const content = '📊 原表（' + passage + '）和复核 ' + calc + '。毛利变化 [1]。\n\n' +
    '`' + calc + '`\n\n[原表，' + code + '](https://example.org/' + code + ')\n\n' +
    'ABC' + calc + '  ' + calc + '_extended  ' + 'CALC::unknown';
  state.chat.messages.at(-1).content = content;
  const start = Array.from(content.slice(0, content.indexOf('[1]'))).length;
  state.evidence.citations = [
    { field: 'content', citation_id: 'ok', message_id: 'b1', claim: '核对', marker: '[1]', start, end: start + 3, sources: [{id:'a'}] },
  ];
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  const body = page.locator('.fs-assistant-message.assistant').last();
  const toggle = body.getByRole('button', { name: '展开计算编号 ' + calc, exact: true });
  await toggle.waitFor();
  await body.getByRole('button', { name: '依据 1', exact: true }).waitFor();
  assert.equal(await body.locator('.answer-receipt-code').count(), 2);
  assert.equal(await body.locator('code').innerText(), calc);
  assert.equal(await body.locator('a.reading-link').getAttribute('href'), 'https://example.org/' + code);
  assert.ok((await body.innerText()).includes(calc + '_extended'));
  const before = requests.length;
  await toggle.click();
  assert.equal(await body.locator('.reading-identity').innerText(), calc);
  await body.getByRole('button', { name: '收起计算编号 ' + calc }).click();
  await body.getByRole('button', { name: '展开段落编号 ' + passage }).click();
  assert.equal(await body.locator('.reading-identity').innerText(), passage);
  assert.equal(requests.length, before);
});
test('a missing historical version or a mismatched read does not substitute another document', async (t) => {
  const { page, state } = await fixture(t);
  state.archive = () => ({
    version: { ...old, ref: { ...ref, digest: 'wrong' } },
    text: '不可显示的另一份正文',
    truncated: false,
  });
  await page.goto(origin + path);
  await page.getByText(/返回的资料与所选版本不一致/).waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(), /不可显示的另一份正文/);
  await page.goto(origin + path + '00');
  await page.getByText(/所选版本不可用/).waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(), /不可显示的另一份正文/);
});

test('notes and project documents open the exact file, ongoing track and pinned work revision in new tabs', async (t) => {
  const { page, state, requests } = await fixture(t);
  const base = '/workspace/projects?project=' + run + '&view=';
  const file = base + 'overview&asset=' + encodeURIComponent(asset);
  const track = base + 'ongoing&track=' + id;
  const work = base + 'work&item=' + cp + '&revision=1';
  const bad = [
    'https://elsewhere.example' + file,
    'https://elsewhere.example' + track,
    file + '&asset=' + asset,
    file + '&scope=organization',
    file + 'f',
    file.replace('UPLOAD', 'WEB'),
    file.replace(run, 'unknown'),
    track + '&v=2',
    track + '#extra',
    track + '&track=' + id,
    track.replace(id, 'not-a-uuid'),
    track.replace('&track=', '&asset='),
    work.replace('revision=1', 'revision=0'),
  ];
  const links = (prefix) =>
    ['文件', '跟踪', '选段']
      .map((name, i) => '[' + name + '](' + prefix + [file, track, work][i] + ')')
      .concat(bad.map((x, i) => '[禁止' + i + '](' + x + ')'))
      .join('\n\n');
  const text = '第一版保留的选段';
  const item = {
    id: cp,
    thread_id: id,
    checkpoint_id: cp,
    sha256: ref.digest,
    start: 0,
    end: text.length,
    title: '旧版选段',
    revision: 1,
    tags: [],
    source_title: '原会话',
    kind: 'conversation',
    part: 'dialogue',
    created_at: old.created_at,
    updated_at: old.created_at,
  };
  const project = { id: run, name: '档案' };
  const root = '/api/v1/projects/' + run;
  const fallback = state.extra;
  let mismatch = false;
  state.extra = (u) => {
    const p = u.pathname;
    if (p.endsWith('/working-notes') && u.searchParams.has('note_id'))
      return { ...fallback(u), body: links('') };
    if (p === root + '/ongoing/' + id)
      return {
        ref,
        edition: {
          asset: mismatch ? cp : id,
          title: '指定跟踪项',
          version: 3,
          entries: {},
          results: {},
          reminders: [],
          reason: '已采用',
        },
      };
    if (p.startsWith(root + '/ongoing/')) return [];
    if (p === root + '/work')
      return {
        project,
        revision: 2,
        records: [],
        topics: [],
        goals: [],
        events: [],
        items: [{ ...item, revision: 2, title: '新版选段' }],
        unavailable: 0,
      };
    if (p === root + '/work/items/' + cp)
      return {
        item: mismatch ? { ...item, revision: 2 } : item,
        text,
        offset: 0,
        end_offset: text.length,
        characters: text.length,
      };
    return fallback(u);
  };
  state.archive = (r) => {
    assert.deepEqual(r, ref);
    return { version: old, editable: false, text: '## 指定文件正文\n\n' + links(origin), truncated: false };
  };
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  await page.getByRole('button', { name: '添加资料或复用研究' }).click();
  await page.getByRole('button', { name: '工作底稿与记忆' }).click();
  await page.getByRole('button', { name: '工作底稿', exact: true }).click();
  const note = page.getByRole('dialog', { name: '工作底稿' });
  await note.getByRole('button', { name: /样例底稿/ }).click();
  async function open(parent, body, name, url) {
    const link = body.getByRole('link', { name, exact: true });
    assert.equal(await link.getAttribute('href'), url);
    assert.equal(await link.getAttribute('rel'), 'noopener noreferrer');
    const [tab] = await Promise.all([parent.waitForEvent('popup'), link.click()]);
    tab.setDefaultTimeout(10000);
    assert.equal(tab.url(), origin + url);
    assert.equal(await tab.evaluate(() => window.opener === null && !document.referrer), true);
    return tab;
  }
  const doc = await open(page, note, '文件', file);
  const body = doc.getByLabel('资产正文');
  await body.getByText('指定文件正文').waitFor();
  for (const scope of [note, body]) {
    assert.equal(await scope.getByRole('link', { name: /^禁止/ }).count(), 0);
    for (const [name, url] of [
      ['文件', file],
      ['跟踪', track],
      ['选段', work],
    ])
      assert.equal(await scope.getByRole('link', { name, exact: true }).getAttribute('href'), url);
  }
  const current = await open(doc, body, '跟踪', track);
  await current.getByRole('heading', { name: '指定跟踪项 · v3' }).waitFor();
  const pinned = await open(doc, body, '选段', work);
  await pinned.getByRole('dialog').getByText(text, { exact: true }).waitFor();
  assert.ok(
    requests.some((u) => u.pathname === root + '/work/items/' + cp && u.searchParams.get('revision') === '1'),
  );
  mismatch = true;
  await current.reload();
  await current.getByText(/返回的跟踪记录或版本不一致/).waitFor();
  await pinned.reload();
  await pinned.getByText(/原片段版本不一致/).waitFor();
  assert.equal(await pinned.getByText(text, { exact: true }).count(), 0);
  assert.ok(await note.isVisible());
});

test('a hostless workbook edition link resolves locally without enabling other routes', async t => {
  const {page,state}=await fixture(t);
  const path='/workspace/projects?project='+run+'&view=studio&section=source&id=entry%2F'+cp+'%2F3';
  const text='[原件](https://'+path+') [修改](https://'+path.replace('section=source','section=record')+
    ') [重复参数](https://'+path+'&id='+id+') [错误路径](https:///workspace/assets?project='+run+
    ') [异站](https://example.org'+path+')';
  state.chat.messages=[{id:'m1',role:'user',content:'核对'},{id:'m2',role:'assistant',content:text,final_answer:true}];
  await page.goto(origin+'/workspace/assistant?thread='+id);
  const body=page.locator('.fs-assistant-message.assistant .read-manuscript');
  await body.getByText('原件',{exact:true}).waitFor({timeout:12000});
  assert.deepEqual(await body.getByRole('link').allTextContents(),['原件']);
  assert.equal(await body.getByRole('link').getAttribute('href'),path);
});
