import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile, readdir} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {browserPage, id, origin} from './reader-fixture.mjs';

test('English catalog covers literal messages with the same placeholders', async () => {
  const root=fileURLToPath(new URL('../vite/src',import.meta.url));
  const messages=JSON.parse(await readFile(join(root,'i18n/en.json'),'utf8'));
  const args=text=>text.match(/\{\d+\}/g)?.sort()||[];
  for(const [source,target] of Object.entries(messages)){
    assert.ok(target.trim(),source);
    assert.deepEqual(args(target),args(source),source);
    assert.doesNotMatch(target,/[\u4e00-\u9fff]/,source);
  }
  for(const name of await readdir(root,{recursive:true})){
    if(!/\.tsx?$/.test(name))continue;
    const text=await readFile(join(root,name),'utf8');
    for(const match of text.matchAll(/\buiText\(\s*("(?:[^"\\]|\\.)*")/g)){
      const key=JSON.parse(match[1]);
      assert.ok(Object.hasOwn(messages,key),name+' · '+key);
    }
  }
});

test('browser language, explicit switch, durable preference and intact project data', async t => {
  const {page,browser,state,errors,writes}=await browserPage(1360,{locale:'en-US'});
  t.after(()=>browser.close());
  // This project name also occurs in the catalog. A DOM translator would corrupt it.
  state.extra=url=>url.pathname==='/api/v1/projects'
    ? {projects:[{id,name:'工作簿',description:'原始记录 · 2026Q3'}],assignments:{},pinned:[],revision:1}
    : undefined;
  const start=origin+'/workspace/projects?view=overview';
  const button=name=>page.getByRole('button',{name,exact:true});
  const catalogs=[];
  page.on('request',request=>{
    if(/\/assets\/en-[\w-]+\.js$/.test(new URL(request.url()).pathname))catalogs.push(request.url());
  });
  await page.goto(start);
  await button('New project').waitFor();
  assert.equal(catalogs.length,1);
  assert.equal(await page.locator('html').getAttribute('lang'),'en');
  assert.ok((await page.locator('body').innerText()).includes('原始记录 · 2026Q3'));
  await button('简体中文').click();
  await button('新建项目').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('view'),'overview');
  await page.goto(start);
  await button('新建项目').waitFor();
  assert.equal(await page.locator('html').getAttribute('lang'),'zh-CN');
  assert.equal(catalogs.length,1,'Chinese navigation should not fetch the English catalog');
  await button('English').click();
  await button('New project').waitFor();
  await page.getByText('工作簿',{exact:true}).first().waitFor();
  // A link may specify a language different from both the browser and saved preference.
  await page.goto(start+'&lang=zh-CN');
  await button('新建项目').waitFor();
  await page.goto(start+'&lang=en');
  await button('New project').waitFor();
  assert.deepEqual(errors,[]);
  assert.deepEqual(writes,[]);
});
