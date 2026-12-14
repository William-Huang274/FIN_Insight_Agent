import test from 'node:test';
import assert from 'node:assert/strict';
import { conversationTurns } from '../vite/src/app/conversationTurns.ts';
import { browserPage, origin, id, cp } from './reader-fixture.mjs';

test('the latest answer precedes no old activity, even while paged receipts arrive', async (t) => {
  const { browser, page, state, writes, errors } = await browserPage(390);
  let release;
  const delayed = new Promise((resolve) => {
    release = resolve;
  });
  t.after(async () => {
    release();
    await browser.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(writes, []);
  });
  state.chat = {
    thread_id: id,
    title: '同题重问',
    status: 'idle',
    context_memory: {},
    checkpoint_id: cp,
    messages: [...messages, question('c'), answer('cc', '最新正文')],
    runs: [run('c'), { run_id: 'b', status: 'success' }, { run_id: 'a', status: 'error' }],
    events: [{ run_id: 'a', kind: 'stage', event: 'failure', objective: '较早的请求已停止' }],
  };
  state.evidence = async (url) => {
    if (Number(url.searchParams.get('offset')) === 0)
      return { ...data, actions: [receipt('first', 'b', 'b')], next_offset: 1 };
    await delayed;
    return { ...data, actions: [receipt('second', 'c', 'c')] };
  };
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  const area = page.locator('.chat-transcript');
  await area.getByText('最新正文', { exact: true }).waitFor();
  await area.locator('.chat-older').click();
  release();
  await area.locator('.chat-archive summary').filter({ hasText: '1 组' }).click();
  await area.locator('.chat-archive .gen-failure').waitFor();
  assert.equal(await area.locator('.chat-turn .gen-failure').count(), 0);
  assert.equal(await area.locator('.chat-turn').nth(1).locator('.round-flow').count(), 1);
  assert.equal(await area.locator('.chat-turn').count(), 3);
  assert.ok(await area.evaluate((el) => el.lastElementChild.innerText.includes('最新正文')));
  await page.getByRole('button', { name: '添加资料或复用研究' }).click();
  await page.getByRole('button', { name: '工作底稿与记忆' }).click();
  await page.locator('.chat-extras[open]').waitFor();
});

const question = (id) => ({ id, role: 'user', content: '再核对同一问题' });
const answer = (id, content) => ({ id, role: 'assistant', content, final_answer: true });
const run = (id, status = 'success') => ({ run_id: id, status, request_message_id: id });
const receipt = (id, run_id, request_message_id) => ({
  id,
  run_id,
  request_message_id,
  tool: 'read_company_library',
  status: 'completed',
});
const data = { checkpoint_id: cp, actions: [], items: [], citations: [], next_offset: null };
const messages = [question('a'), question('b'), answer('bb', '第二次回答')];
test('old runs require complete, unanimous receipt links, even with duplicate questions or truncated runs', () => {
  const old = [
    { run_id: 'failed', status: 'error' },
    { run_id: 'old', status: 'success' },
  ];
  const one = receipt('1', 'old', 'b'),
    two = receipt('2', 'old', 'a');
  const group = (actions, next_offset = null, runs = old) =>
    conversationTurns(messages, runs, [], { ...data, actions, next_offset });
  assert.equal(group([one], 50).unbound.length, 2);
  assert.equal(group([one, two]).unbound.length, 2);
  assert.equal(group([one]).turns[1].blocks[0].run.run_id, 'old');
  assert.equal(group([one]).unbound[0].run.run_id, 'failed');
  assert.equal(group([one], null, []).turns[1].blocks[0].actions[0].id, '1');
  const conflict = group([one, two], null, [{ ...run('old'), request_message_id: 'a' }]);
  assert.deepEqual(conflict.turns[0].blocks[0].actions, [two]);
  assert.deepEqual(conflict.unbound[0].actions, [one]);
  assert.equal(conversationTurns([question('a'), question('a')], [run('a')], [], data).unbound.length, 1);
});
test('focus and polling pick up another writer, retain draft, expanded history, reading anchor and newest answer at the end', async (t) => {
  const { browser, page, state, writes, errors } = await browserPage(1180);
  t.after(async () => {
    await browser.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(writes, []);
  });
  const long = Array.from({ length: 45 }, (_, i) => '核对段落 ' + i).join('\n\n');
  state.chat = {
    thread_id: id,
    status: 'idle',
    title: '问题',
    messages: [question('a'), answer('aa', long), ...messages.slice(1)],
    runs: [run('b'), run('a')],
    events: [],
    checkpoint_id: cp,
  };
  state.evidence = data;
  await page.goto(origin + '/workspace/assistant?thread=' + id);
  const area = page.locator('.chat-transcript');
  await area.getByText('核对段落 21',{exact:true}).waitFor();
  const draft = page.getByLabel('发送消息');
  await draft.fill('还没发出去');
  const paragraph = area.getByText('核对段落 21', { exact: true });
  await paragraph.evaluate((n) => n.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(200);
  const before = (await paragraph.boundingBox()).y;
  state.chat = {
    ...state.chat,
    messages: [...state.chat.messages, question('c'), answer('cc', '另一个窗口的最新回答')],
    runs: [run('c'), ...state.chat.runs],
  };
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await area.getByText('另一个窗口的最新回答', { exact: true }).waitFor();
  assert.ok(Math.abs((await paragraph.boundingBox()).y - before) < 3);
  assert.equal(await draft.inputValue(), '还没发出去');
  assert.equal(await area.locator('.chat-turn-toggle').count(),0);
  await page.getByRole('button', { name: /回到最新/ }).click();
  assert.ok(
    await area.evaluate(
      (n) =>
        n.lastElementChild.innerText.includes('另一个窗口的最新回答') &&
        n.scrollHeight - n.scrollTop - n.clientHeight < 5,
    ),
  );
  state.chat = {
    ...state.chat,
    messages: [...state.chat.messages, question('d'), answer('dd', '仅靠定时读取也能看到')],
    runs: [run('d'), ...state.chat.runs],
  };
  await area.getByText('仅靠定时读取也能看到', { exact: true }).waitFor({ timeout: 12000 });
  await area.locator('.chat-older').click();
  assert.equal(await area.locator('.chat-turn').count(),4);
  assert.equal(await draft.inputValue(), '还没发出去');
});
