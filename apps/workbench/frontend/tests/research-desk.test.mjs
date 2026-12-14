import test from 'node:test';
import assert from 'node:assert/strict';
import { browserPage, origin, id, cp, run } from './reader-fixture.mjs';

const home = origin + '/workspace/projects?project=' + run + '&view=';
const chat = origin + '/workspace/assistant?thread=' + id;

test('financial fields retain pinned history and long directories have distinct clickable rows', async t => {
  const {page,state}=await setup(t,1440);
  const before=state.extra;
  const row={...stamp,id,kind:'assumption',title:'年度回款',unit:'亿元',period:'2027E',
    value:'200',reason:'情景',flags:['assumption'],allowed:true,revision:2};
  const history=[row,{...row,value:'320',revision:1}];
  const rows=[row,...Array.from({length:60},(_,i)=>({...row,id:'other'+i,title:'其他假设 '+i}))];
  state.extra=u=>u.pathname.includes('/desk/fields')
    ? {rows:u.pathname.endsWith('/fields')?rows:history,notes:[],reads:[],sources:[],unavailable:0}
    : before(u);
  await page.goto(home+'scenarios&field='+id+'&revision=1');
  await page.getByText('记录值 320 亿元').waitFor();
  assert.equal(await page.locator('.ff-grid aside button').evaluateAll(bs =>
    bs.every(b=>b.scrollHeight<=b.clientHeight+1)),true);
  await page.getByLabel('查看历史版本').selectOption('2');
  await page.getByText('记录值 200 亿元').waitFor();
  await page.getByText('按此版本提问').click();
  await page.getByText('从研究工作台带入',{exact:true}).first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get('bring'),'field:'+id+':2');
});
const question = '经营现金流是否还能覆盖扩建？';
const project = { id: run, name: '扩建跟踪' };
const stamp = { revision: 1, updated_at: '2026-01-01T00:00:00Z' };
const q = {
  ...stamp,
  id: cp,
  kind: 'question',
  title: question,
  hypothesis: '持续覆盖',
  conditions: ['同口径'],
  status: 'watching',
  reason: '',
  review_on: null,
};
const item = { ...stamp, id, title: '付款进度', preview: '分期付款会改变单季比率' };
const model = {
  ...stamp,
  id: run,
  kind: 'model',
  title: '扩建测算',
  question_id: cp,
  question_revision: 1,
  unit: '美元',
  period: 'FY27',
  reason: '',
  review_hints: ['需要复核来源'],
  parameters: ['ocf', 'capex', 'ocf_growth', 'capex_growth'].map((key, i) => ({
    key,
    value: ['100', '50', '5', '20'][i],
    period: i < 2 ? 'FY26' : 'FY27',
    unit: i < 2 ? '美元' : '%',
    source: '测试材料',
    condition: '',
    reason: '',
  })),
  results: { ocf: '105', capex: '60', coverage: '1.7500000000', gap: '45' },
};
const edge = {
  id: null,
  revision: 0,
  question_id: cp,
  question_revision: 1,
  item_id: id,
  item_revision: 1,
  relation: 'verify',
  status: 'suggested',
  reason: '共同提到付款',
};
const button = (p, name) => p.getByRole('button', { name, exact: true });
async function setup(t, width) {
  const { browser, page, state, writes, errors } = await browserPage(width);
  const log = [],
    desk = {
      questions: [q],
      models: [model],
      suggestions: [edge],
      relations: [],
      documents: [],
      archived: false,
      unavailable: 0,
    };
  const work = {
    project,
    records: [{ thread_id: id, kind: 'conversation', title: question, status: 'idle' }],
    items: [item],
    topics: [],
    events: [],
    goals: [],
  };
  state.extra = (u) =>
    u.pathname.endsWith('/projects')
      ? { projects: [project], assignments: { [id]: run }, pinned: [], revision: 1 }
      : u.pathname.endsWith('/work')
        ? work
        : u.pathname.endsWith('/desk')
          ? desk
          : undefined;
  state.chat = {
    thread_id: id,
    title: question,
    harness: 'native',
    status: 'idle',
    personal_project_id: run,
    checkpoint_id: cp,
    messages: ['a', 'b'].flatMap((k) => [
      { id: k, role: 'user', content: question },
      { id: k + '1', role: 'assistant', content: '回答 ' + k },
    ]),
    runs: ['b', 'a'].map((k) => ({
      run_id: k,
      request_message_id: k,
      status: 'success',
      request_message: question,
    })),
    events: ['a', 'b'].flatMap((k) => [
      { run_id: k, kind: 'stage', event: 'progress', actor: 'history', objective: '核对 ' + k },
      {
        run_id: k,
        kind: 'tool',
        event: 'outcome',
        call_id: 'same',
        tool: 'read_company_library',
        status: k === 'a' ? 'failed' : 'success',
      },
    ]),
  };
  state.evidence = {
    checkpoint_id: cp,
    actions: [],
    items: [],
    citations: [],
    warnings: [],
    next_offset: null,
  };
  await page.route('**/api/v1/**', async (route) => {
    const req = route.request(),
      u = new URL(req.url()),
      path = u.pathname.split('/').pop();
    if (req.method() === 'GET') return route.fallback();
    assert.equal(req.headers()['x-workbench-request'], '1');
    const body = req.postDataJSON();
    log.push({ path, body });
    const ok = (json) => route.fulfill({ json });
    if (path === 'resolve') {
      if (state.deny) return route.fulfill({ status: 403, json: { detail: '该版本已不可读' } });
      return ok({
        items: body.desk_refs.map((r) => ({
          ...r,
          title: r.kind === 'model' ? model.title : item.title,
          text:
            r.kind === 'model'
              ? JSON.stringify(desk.models.find((m) => m.revision === r.revision))
              : item.preview,
          url: '/workspace/projects?project=' + run,
        })),
      });
    }
    if (path === 'relations') {
      const x = { ...stamp, ...body, id, revision: body.revision + 1 };
      desk.relations = [x];
      desk.suggestions = [];
      return ok(x);
    }
    if (path === 'questions' || path === 'models' || path === 'preview') {
      if (['kind', 'updated_at', 'results', 'review_hints'].some((k) => k in body))
        return route.fulfill({ status: 422, json: {} });
      const result = {
        ...stamp,
        ...body,
        revision: body.revision + 1,
        results: { ...model.results, gap: '-15', coverage: '0.8750000000' },
      };
      if (path !== 'preview') desk[path].push(result);
      return ok(result);
    }
    if (path === 'documents') return ok({ ...stamp, ...body, id });
    if (path === 'messages') return ok({ thread_id: id });
    return route.fallback();
  });
  t.after(async () => {
    await browser.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(writes, []);
  });
  return { page, state, log, desk };
}

test('models open before the shared directory, retain edits and keep sidebar search across tabs',async t=>{
  const {page,state}=await setup(t);
  const original=state.extra;
  let release,reads=0;
  const gate=new Promise(resolve=>{release=resolve;});
  t.after(()=>release());
  state.extra=async u=>{
    if(u.pathname.endsWith('/work')){reads++;await gate;}
    if(u.pathname.endsWith('/canvas'))return {nodes:[],edges:[],pool:[],sources:{},revision:0};
    return original(u);
  };
  await page.goto(home+'scenarios');
  const title=page.getByLabel('模型名称',{exact:true});
  await title.fill('尚未保存的测算');
  assert.equal(await page.getByText('正在读取会话…').count(),1);
  release();
  const search=page.getByLabel('搜索项目会话');
  await search.fill('经营');
  assert.equal(await title.inputValue(),'尚未保存的测算');
  assert.equal(reads,1);
  await page.getByTitle('数据与资料',{exact:true}).click();
  await page.locator('.adk-header details[open]').getByRole('button',{name:'关系网',exact:true}).click();
  await page.getByRole('link',{name:'跟踪问题与证据',exact:true}).click();
  await page.getByText('问题与依据',{exact:true}).waitFor();
  assert.equal(await search.inputValue(),'经营');
  assert.equal(await page.getByText('正在读取会话…').count(),0);
});

test('switching panels can use the open project while a recheck is pending, then drops denied data',async t=>{
  const {page}=await setup(t);
  await page.goto(home+'network&section=evidence');
  await page.getByText('问题与依据',{exact:true}).waitFor();
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  t.after(()=>release());
  await page.route('**/work/desk',async route=>{
    await gate;
    await route.fulfill({status:403,json:{detail:'当前项目权限已改变'}});
  });
  await page.getByLabel('刷新项目会话').click();
  await page.locator('.adk-headlinks').getByRole('button',{name:'模型',exact:true}).click();
  await page.locator('.ms-grid').getByRole('button',{name:'假设与试算',exact:true}).click();
  await page.getByText('现金流覆盖测算',{exact:true}).waitFor();
  release();
  await page.getByText(/当前项目权限已改变/).first().waitFor();
  assert.equal(await page.getByText('现金流覆盖测算',{exact:true}).count(),0);
});

test('supervisor review pins the original and evidence, revises and withdraws without adopting', async (t) => {
  const { page, desk, log } = await setup(t, 390);
  desk.documents = [{ ...item, id: cp, title: '核对附证' }];
  const history = [];
  await page.route('**/work/desk/history/*', (r) => r.fulfill({ json: { items: history } }));
  await page.route('**/work/desk/corrections', (r) => {
    const req = r.request(),
      body = req.postDataJSON();
    assert.equal(req.headers()['x-workbench-request'], '1');
    assert.equal(body.item_id, id);
    assert.equal(body.item_revision, 1);
    assert.equal(body.revision, history.length);
    assert.deepEqual(body.evidence, [{ kind: 'item', id: cp, revision: 1 }]);
    const row = {
      ...body,
      id: run,
      revision: history.length + 1,
      updated_at: stamp.updated_at,
      original_title: item.title,
      original_url: home.slice(origin.length) + 'work&item=' + id + '&revision=1',
      evidence: [
        { ...body.evidence[0], title: '核对附证', url: home.slice(origin.length) + 'network&document=' + cp },
      ],
    };
    history.unshift(row);
    desk.corrections = [row];
    return r.fulfill({ json: row });
  });
  await page.goto(home + 'overview');
  const panel = page.getByRole('region', { name: '研究主管纠偏' });
  await panel.getByText('＋ 记录纠偏').click();
  await panel.getByRole('combobox', { name: '原判断' }).selectOption(id + ':1');
  await panel.getByLabel('主管意见', { exact: true }).fill('比较累计值');
  assert.ok(await button(panel, '保存纠偏').isDisabled());
  await panel.getByLabel('理由', { exact: true }).fill('单季有波动');
  await panel.getByText(/附上证据/).click();
  await panel.getByRole('checkbox').check();
  await button(panel, '保存纠偏').click();
  await button(panel, '修订意见').click();
  await panel.getByRole('textbox', { name: '主管意见' }).fill('同时比较半年和季度');
  await panel.getByLabel('修订理由').fill('复查时间窗口');
  await button(panel, '保存修订').click();
  await button(panel, '撤销意见').click();
  await panel.getByLabel('撤销理由').fill('范围变化');
  await button(panel, '确认撤销').click();
  await panel.getByText(/已撤销，原判断/).waitFor();
  await button(panel, '查看历版').click();
  await panel.getByText('比较累计值', { exact: true }).waitFor();
  assert.deepEqual(
    history.map((x) => x.status),
    ['withdrawn', 'active', 'active'],
  );
  assert.equal(await button(panel, '修订意见').count(), 0);
  assert.equal(log.length, 0);
});

test('identical questions keep their own actions, failures survive collapse and the menu preserves typing', async (t) => {
  const { page, log } = await setup(t, 390);
  await page.goto(chat);
  assert.equal(await page.locator('.chat-turn-toggle').count(),0);
  const rows = page.locator('.chat-turn .round-flow');
  await rows.nth(1).waitFor();
  assert.equal(await rows.count(), 2);
  assert.match(await rows.first().innerText(), /核对 a[\s\S]*未通过/);
  assert.doesNotMatch(await rows.first().innerText(), /核对 b/);
  assert.match(await rows.nth(1).innerText(), /核对 b/);
  await rows.nth(1).getByText('展开全部动作').click();
  await rows
    .nth(1)
     .locator('.human-call summary').filter({hasText:/查询公司.*已完成/})
    .waitFor();
  await page.getByLabel('发送消息').fill('继续核对');
  await button(page, '添加资料或复用研究').click();
  await page.getByRole('dialog').getByText('研究模型与假设').waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await page.getByLabel('发送消息').inputValue(), '继续核对');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(log, []);
});

test('a suggestion is reviewed, changed, removed and the question can be revised without mutating v1', async (t) => {
  const { page, log, desk } = await setup(t);
  await page.goto(home + 'network&section=evidence');
  await page.locator('.rd-edge[data-suggest=true]').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('它与假设的关系').selectOption('qualify');
  await dialog.getByLabel('依据与适用条件').fill('仅适用于该季度');
  await button(dialog, '确认关系').click();
  await page.locator('.rd-edge[data-suggest=false]').click();
  await button(dialog, '解除关系').click();
  await button(page, '修订判断').click();
  await dialog.getByLabel('当前假设').fill('等待下季现金流');
  await button(dialog, '保存问题').click();
  await page.getByText('等待下季现金流', { exact: true }).waitFor();
  assert.equal(desk.questions[0].hypothesis, '持续覆盖');
  assert.deepEqual(
    log.map((x) => [x.path, x.body.revision]),
    [
      ['relations', 0],
      ['relations', 1],
      ['questions', 1],
    ],
  );
  assert.equal(log[0].body.relation, 'qualify');
  assert.equal(log[1].body.status, 'removed');
});

test('scenario preview is distinct from a pinned revision and carrying it requires explicit confirmation', async (t) => {
  const { page, log } = await setup(t);
  await page.goto(home + 'scenarios');
  await page.getByText(/需要复核来源/).waitFor();
  await page.getByLabel('购建支出增速值').fill('140');
  await page.getByText('来源与改判条件',{exact:true}).last().click();
  await page.getByLabel('取值或改动理由').last().fill('测试压力情景');
  await page.getByLabel('本版说明', { exact: false }).fill('提高压力');
  await page.getByText('0.875', { exact: true }).waitFor();
  await button(page, '保存新版本').click();
  await page.getByText(/带入已保存的 v2/).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: /查看内容/ })
    .click();
  await button(page, '确认带入本轮').click();
  await button(page, '查看带入原文').waitFor();
  assert.deepEqual(log.find((x) => x.path === 'resolve').body.desk_refs, [
    { kind: 'model', id: run, revision: 2 },
  ]);
  assert.ok(log.every((x) => ['models', 'preview', 'resolve'].includes(x.path)));
});

test('a revoked selection cannot be sent and confirmed versions are sent only on the chosen turn', async (t) => {
  const { page, state, log } = await setup(t);
  await page.goto(chat);
  await page.getByLabel('发送消息').fill('核对付款安排');
  await button(page, '添加资料或复用研究').click();
  await page.getByRole('dialog').getByText('会话与原件片段').click();
  state.deny = true;
  await page.getByRole('button', { name: /付款进度.*查看内容/ }).click();
  await page.getByText('该版本已不可读').waitFor();
  assert.equal(await button(page, '确认带入本轮').count(), 0);
  state.deny = false;
  await page.getByRole('button', { name: /付款进度.*查看内容/ }).click();
  await button(page, '确认带入本轮').click();
  await button(page, '查看带入原文').waitFor();
  await button(page, '发送').click();
  await page.waitForFunction(() => document.querySelector('#assistant-message')?.value === '');
  assert.deepEqual(
    log.filter((x) => x.path === 'messages').map((x) => x.body.desk_refs),
    [[{ kind: 'item', id, revision: 1 }]],
  );
  assert.equal(await button(page, '查看带入原文').count(), 0);
});

test('file excerpts use original Unicode positions and both version digests', async (t) => {
  const { page, state, log } = await setup(t, 390);
  const other = state.extra,
    raw = '首\r\n📌原文结尾';
  state.extra = (u) =>
    u.pathname.endsWith('/documents')
      ? { items: [{ document_id: cp, name: '项目现金表', access_status: 'active' }], next_offset: null }
      : u.pathname.endsWith('/desk/document')
        ? {
            document_id: cp,
            title: '项目现金表',
            digest: 'file',
            sha256: 'body',
            offset: 0,
            end_offset: Array.from(raw).length,
            characters: Array.from(raw).length,
            next_offset: null,
            text: raw,
          }
        : other(u);
  await page.goto(home + 'network&section=evidence');
  await button(page, '从文件摘录').click();
  await button(page, '打开 项目现金表').click();
  const source = page.getByLabel('文件原文');
  await source.focus();
  await source.evaluate((el) => {
    el.setSelectionRange(2, 6);
    el.dispatchEvent(new Event('select', { bubbles: true }));
  });
  await page.getByLabel('摘录标题').fill('原文片段');
  await button(page, '保存选段（3 字）').click();
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  assert.deepEqual(
    log.map((x) => x.body),
    [{ document_id: cp, digest: 'file', sha256: 'body', start: 3, end: 6, title: '原文片段' }],
  );
});
test('research follows exact question IDs and leaves an unassigned receipt outside both turns', async (t) => {
  const { page, state } = await setup(t);
  state.study = {
    thread_id: id,
    personal_project_id: run,
    question,
    title: question,
    status: 'idle',
    phase: 'human_review',
    can_respond: true,
    checkpoint_id: cp,
    conversation: [
      { role: 'user', content: question, request_message_id: 'second' },
      { role: 'assistant', content: '本次回答' },
    ],
    runs: [
      {
        run_id: 'b',
        request_message_id: 'second',
        request_turn: 2,
        request_message: question,
        status: 'success',
      },
      { run_id: 'a', request_turn: 1, request_message: question, status: 'success' },
    ],
    activity_events: ['a', 'b'].map((k, i) => ({
      kind: 'stage',
      event: 'progress',
      run_id: k,
      objective: '核对第' + (i + 1) + '轮',
    })),
    model_events: [],
  };
  state.evidence = {
    ...state.evidence,
    actions: [
      { id: 'loose', run_id: null, operation: 'read', tool: 'read_source_document', status: 'completed' },
    ],
  };
  await page.goto(origin + '/workspace/session?view=conversation&thread=' + id);
  const pane = page.locator('.rs-conversation');
  await pane.getByText('未绑定到具体轮次的记录').waitFor();
  const rows = await pane.locator('.round-flow').allTextContents();
  assert.equal(rows.length, 3);
  assert.match(rows[0], /核对第1轮/);
  assert.doesNotMatch(rows[0], /核对第2轮/);
  assert.match(rows[1], /核对第2轮/);
  assert.match(rows[2], /未绑定/);
});

test('database detail opens before the directory, then selecting fields preserves filters and skips full reloads',async t=>{
  const {page,state}=await setup(t,1440);
  const before=state.extra;
  const rows=[id,cp].map((id,i)=>({...stamp,id,current:true,kind:'assumption',title:'年度假设 '+i,unit:'亿元',period:'2027E',value:String(200+i),flags:['assumption'],allowed:true}));
  let release,lists=0,details=0;
  const hold=new Promise(resolve=>{release=resolve});
  t.after(()=>release());
  state.extra=async u=>{
    if(!u.pathname.includes('/desk/fields'))return before(u);
    if(u.pathname.endsWith('/options'))return {};
    const list=u.pathname.endsWith('/fields');
    if(list){lists++;await hold}else details++;
    return {rows:list?rows:rows.filter(x=>u.pathname.endsWith('/'+x.id)),notes:[],reads:[],sources:[],unavailable:0};
  };
  await page.goto(home+'scenarios&field='+id);
  await page.getByText('记录值 200 亿元').waitFor();
  assert.equal(await page.getByText('该版本暂不可读').count(),0);
  assert.equal(await page.locator('.ff-watch').isVisible(),false);
  assert.equal(await page.locator('.adk-tabstrip [aria-selected=true]').innerText(),'字段与公式');
  assert.equal(await page.locator('.studio-sections [aria-current]').innerText(),'财务字段与公式');
  release();
  await page.getByText('项目复用权限',{exact:true}).click();
  await page.getByLabel('允许按项目字段复用').check();
  await page.locator('.dc-menu[open]').getByText('完成',{exact:true}).click();
  await page.locator('.ff-grid aside button').filter({hasText:'年度假设 1'}).click();
  await page.getByText('记录值 201 亿元').waitFor();
  assert.match(await page.locator('.dc-chips').innerText(),/允许按项目字段复用/);
  assert.equal(lists,1);assert.equal(details,2);
  await page.getByRole('button',{name:'全屏工作台',exact:true}).click();
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:'全屏工作台',exact:true}).waitFor();
  await page.getByTitle('分屏布局').click();
  assert.match(await page.getByRole('link',{name:'在独立窗口打开当前工作'}).getAttribute('href'),new RegExp(cp));
});

test('database hides revoked values, distinguishes pending from missing, and reads excerpt options on demand',async t=>{
  const {page,state}=await setup(t,390);
  const before=state.extra;
  let revoked=false,docs=0,release;
  const hold=new Promise(resolve=>{release=resolve});
  t.after(()=>release());
  const row={...stamp,id,current:true,kind:'assumption',title:'可撤回',unit:'亿元',period:'2027E',value:'725',flags:[],allowed:true};
  state.extra=async u=>{
    if(u.pathname.endsWith('/desk'))docs++;
    if(!u.pathname.includes('/desk/fields'))return before(u);
    if(!u.pathname.endsWith('/fields'))await hold;
    return {rows:revoked?[]:[row],notes:[],reads:[],sources:[],unavailable:Number(revoked)};
  };
  await page.goto(home+'database&field='+id);
  await page.getByText('正在读取所选字段与历史版本…').waitFor();
  assert.equal(await page.getByText('该版本暂不可读').count(),0);
  release();
  await page.getByText('记录值 725 亿元').waitFor();
  revoked=true;
  await page.getByRole('button',{name:'刷新',exact:true}).last().click();
  await page.getByText('该版本暂不可读').waitFor();
  assert.equal(await page.getByText('记录值 725 亿元').count(),0);
  assert.equal(docs,0);
  await page.getByRole('button',{name:'第三方记录'}).click();
  await page.getByText('暂无可用摘录。').waitFor();
  assert.equal(docs,1);
});

test('returning focus keeps the selected disclosure and draft, with no version picker for unchanged SEC values',async t=>{
 const {page,state}=await setup(t,1440),before=state.extra;
 const row={...stamp,id,current:true,revision:2,kind:'sec',title:'营业利润',unit:'亿美元',period:'2023-09-30',value:'405.76',flags:[],allowed:true,source:{fy:'2024',filed:'2023-10-20',form:'10-Q',url:'https://www.sec.gov/',locator:'internal-only'}};
 let release,checks=0;const wait=new Promise(r=>release=r);t.after(()=>release());
 state.extra=async u=>{
   if(!u.pathname.includes('/desk/fields'))return before(u);
   if(u.pathname.endsWith('/options'))return {};
   if(u.searchParams.get('known')==='stable'){checks++;await wait;return {unchanged:true,stamp:'stable'}}
   return {rows:u.pathname.endsWith('/fields')?[row]:[row,{...row,revision:1,current:false,value:'405.7600'}],stamp:'stable',notes:[],reads:[],sources:[],unavailable:0}
 };
 await page.goto(home+'database&field='+id);
 await page.locator('.dc-meta').waitFor();
 assert.doesNotMatch(await page.locator('.ff-grid section').innerText(),/internal-only|披露数值变化|v2/);
 await page.getByLabel('搜索全库').fill('营业');
 const el=await page.locator('.dc-meta').elementHandle();
 await page.evaluate(()=>{for(let i=0;i<4;i++)window.dispatchEvent(new Event('focus'))});
 await page.waitForTimeout(420);assert.equal(checks,1);assert.ok(await el.isVisible());
 release();await page.waitForTimeout(200);assert.ok(await el.isVisible());assert.equal(await page.getByLabel('搜索全库').inputValue(),'营业');
});

test('public search combines fiscal years, pins the matched disclosure and keeps project records separate',async t=>{
 const {page,state}=await setup(t,1440),before=state.extra;
 const row={key:'a'.repeat(64),edition:'b'.repeat(64),kind:'sec',issuer:'Microsoft',title:'营业利润',value:'10',unit:'USD',fy:'2024',end:'2023-09-30',day:'2023-10-20',form:'10-Q'};
 let query;
 state.catalog=(_,b,headers)=>{assert.equal(headers['idempotency-key'],undefined);assert.equal(headers['x-workbench-request'],'1');query=b;return {total:1,rows:[row]}};
 state.extra=u=>{
   if(!u.pathname.includes('/desk/fields'))return before(u);
   if(u.pathname.endsWith('/options'))return {counts:{sec:1},fy:['2023','2024']};
   if(u.pathname.includes('/entry/'))return {versions:[{...row,day:'2024-02-01',value:'11'},row],selected:u.searchParams.get('edition')===row.edition?1:0,summary:row};
   return {rows:[],notes:[],reads:[],sources:[],unavailable:0}
 };
 await page.goto(home+'database&section=fields');
 await page.locator('.ff-grid aside button').filter({hasText:'Microsoft'}).waitFor();
 await page.getByText('归属财年',{exact:true}).click();
 for(const y of ['2023','2024'])await page.getByLabel(y,{exact:true}).check();
 await page.locator('.dc-menu[open]').getByText('完成').click();
 await page.getByText('收起筛选').click();
 await page.locator('.ff-grid aside button').filter({hasText:'Microsoft'}).click();
 assert.deepEqual(query.filters.fy,['2023','2024']);
 await page.locator('.dc-meta').getByText('2023-10-20').waitFor();
 await page.locator('.ff-grid section select').selectOption('0');
 await page.locator('.dc-meta').getByText('2024-02-01').waitFor();
});

test('personal canvas is empty until chosen, persists nodes, wires and source pool independently',async t=>{
 const {page,state}=await setup(t,1440)
 let saved={revision:0,pool:[],nodes:[],edges:[]}
 const before=state.extra
 state.extra=u=>u.pathname.endsWith('/canvas')?{...saved,sources:{}}:before(u)
 await page.route('**/desk/canvas',async route=>{
  if(route.request().method()==='GET')return route.fulfill({json:{...saved,sources:{}}})
  const next=route.request().postDataJSON()
  assert.equal(next.revision,saved.revision)
  saved={...next,revision:next.revision+1}
  await route.fulfill({json:{revision:saved.revision}})
 })
 await page.goto(home+'network')
 const box=page.locator('.pc')
 await box.getByText('挑选回答片段与研究资产').click()
 await box.getByText(/^入池 ·/).first().click()
 assert.equal(await box.locator('.react-flow__node').count(),0)
 const stage=box.getByLabel('个人关系网画布')
 await stage.press('n')
 await box.locator('.react-flow__node').first().waitFor()
 await stage.press('Delete')
 assert.equal(await box.locator('.react-flow__node').count(),0)
 await box.getByRole('button',{name:'公司',exact:true}).click()
 await box.getByLabel('节点名称').fill('Alphabet')
 await box.getByRole('button',{name:'业务',exact:true}).click()
 await box.getByText('从这里连线').click()
 await box.locator('.react-flow__node').filter({hasText:'Alphabet'}).click()
 await box.getByLabel('关系说明').fill('属于')
 await box.getByText('保存关系网',{exact:true}).click()
 await box.getByText('已保存',{exact:true}).waitFor()
 assert.equal(saved.pool.length,1);assert.equal(saved.edges[0].label,'属于')
 await page.reload()
 await box.locator('.react-flow__node').filter({hasText:'Alphabet'}).waitFor()
 assert.equal(await box.locator('.react-flow__node').count(),2)
})
