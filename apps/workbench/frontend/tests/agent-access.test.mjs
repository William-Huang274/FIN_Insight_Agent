import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import {chromium} from 'playwright';

const dist=process.env.FINSIGHT_TEST_DIST||fileURLToPath(new URL('../dist',import.meta.url));
const origin='http://localhost:5173';
const project={id:'group',organization_id:'org',organization_name:'示例组织',name:'示例项目',role:'researcher',archived:false};
const draft={id:'old',title:'老问题',question:'已经讨论过的问题',manifest_digest:'bound',
  manifest:{research_as_of:'2025-06-01',inputs:[{resource_id:'filing',title:'原年报',ref:{version_id:'v1',digest:'abc'}},{resource_id:'appendix',title:'附录',ref:{version_id:'v2',digest:'def'}}],
    input_selection:{selected_resource_ids:['filing'],retrieval_resource_ids:['filing','appendix']}}};
const budget={status:'unbound',message:'本次测试没有绑定额度'};
const company={entity_id:'COMPANY::demo',name:'示例公司',ticker:'DEMO',source_count:1,
  sources:[{id:'SRC::original',title:'示例年报',published_at:'2025-05-30',category:'filing',metadata:{}}]};

async function fixture(t){
  const browser=await chromium.launch({channel:process.env.FINSIGHT_TEST_BROWSER||undefined});
  t.after(()=>browser.close());
  const context=await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:900}});
  const page=await context.newPage();
  page.setDefaultTimeout(6500);
  const writes=[],errors=[];
  const state={role:'researcher',digest:'bound',budget,funding:[],identity:{authenticated:true,mode:'local'},projects:true,archive:false};
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname;
    const ok=json=>route.fulfill({json});
    if(url.origin!==origin)return route.abort();
    if(req.method()!=='GET'){
      writes.push([path,req.postDataJSON()]);
      if(path.endsWith('/conversations/drafts'))return ok({thread_id:'empty'});
      if(path.endsWith('/conversations'))return ok({thread_id:'empty'});
      if(path.endsWith('/research-sessions'))return ok({thread_id:'saved'});
      if(path.endsWith('/group/research-drafts'))return ok({...draft,id:writes.at(-1)[1].id});
      return route.abort();
    }
    if(req.resourceType()==='document')return route.fulfill({contentType:'text/html',body:await readFile(join(dist,'index.html'))});
    if(/^\/assets\/[\w.-]+$/.test(path))return route.fulfill({path:join(dist,path)});
    if(path==='/api/v1/model-access')return route.fulfill({status:404,json:{}});
    if(path==='/auth/status'){
      state.checks=(state.checks||0)+1;
      const atStart=state.identity;
      if(state.holdIdentity)await state.holdIdentity;
      if(state.temporary)return route.fulfill({status:503,headers:{'X-Workbench-Identity':'unavailable'},json:{}});
      return state.offline?route.abort():ok(atStart);
    }
    if(path.endsWith('/personal-funding'))return ok({items:state.funding});
    if(path.endsWith('/asset-workspace/catalog')&&state.archive){
      const title=url.searchParams.get('role')==='report'?'【历史稿】旧报告.md':'【历史题目】旧问题';
      return ok({items:[{project_id:'personal',project_name:'历史研究',current:{title,ref:{version_id:title},access_status:'active'}}],next_offset:null});
    }
    if(path.endsWith('/business/config'))return ok({organization_projects:true});
    if(path.endsWith('/business/workspaces'))return ok({organizations:[]});
    if(path.endsWith('/business/workspaces/projects'))return ok({items:!state.projects||url.searchParams.get('archived')==='true'?[]:[project],next_offset:null});
    if(path.endsWith('/projects/group'))return ok({...project,role:state.role});
    if(path.endsWith('/members')||path.endsWith('/executions'))return ok([]);
    if(path.endsWith('/projects'))return ok({projects:[],assignments:{},pinned:[],revision:0});
    if(path.endsWith('/group/research')&&state.holdOrganization){await state.holdOrganization;return route.fulfill({status:503,json:{detail:'项目目录暂不可用'}});}
    if(path.endsWith('/group/research'))return ok({items:[{execution_id:'original',title:draft.title,draft_id:'old',has_report:false}],next_offset:null});
    if(path.endsWith('/group/research/original'))return ok({title:draft.title,draft_id:'old',manifest_digest:'bound',status:'idle',checkpoint_id:'original-version',conversation:[{role:'assistant',content:'原先判断需要复核。',answer_version:'r1'}]});
    if(path.endsWith('/funding'))return ok(budget);
    if(path.endsWith('/resources'))return ok({items:[{id:'filing',title:'原年报',space_name:'项目空间'}],next_offset:null});
    if(/\/research-drafts\/[^/]+$/.test(path))return ok({...draft,id:path.split('/').at(-1),manifest_digest:state.digest});
    if(path.endsWith('/research-session-config'))return ok({fresh_research_enabled:true,personal_key_required:state.needKey,personal_budget:{research:budget}});
    if(path.endsWith('/personal-research-key'))return ok({personal_budget:{conversation:state.budget,research:state.budget}});
    if(path.endsWith('/conversations')||path.endsWith('/research-sessions'))return ok([]);
    if(state.activity&&path.endsWith('/conversations/live'))return ok(state.activity);
    if(state.activity&&path.endsWith('/stream'))return route.fulfill({contentType:'text/event-stream',
      body:state.stream.map((e,i)=>'id: '+(i+1)+'\nevent: custom\ndata: '+JSON.stringify(e)+'\n\n').join('')});
    if(path.endsWith('/conversations/empty'))return ok({sponsorship:writes[0]?.[1].sponsorship,
      exclude_research_history:writes[0]?.[1].exclude_research_history,thread_id:'empty',title:'新对话',messages:[],events:[],runs:[]});
    if(path.endsWith('/research-sessions/saved'))return ok({thread_id:'saved',title:'已保存',status:'idle',
      is_draft:!!writes.at(-1)?.[1].defer_start,question:writes.at(-1)?.[1].question,
      sponsorship:writes.at(-1)?.[1].sponsorship,exclude_research_history:writes.at(-1)?.[1].exclude_research_history,
      runs:[],activity_events:[],model_events:[]});
    if(path.endsWith('/companies'))return ok({items:[company],total:1,next_offset:null,sectors:[]});
    if(path.includes('/companies/'))return ok(company);
    return ok({items:[],next_offset:null,versions:[],projects:[],sources:[],sections:[],passages:[]});
  });
  return {page,writes,errors,state};
}

test('a knowledge source pre-fills chat without dispatch and can open an empty conversation',async t=>{
  const {page,writes,errors,state}=await fixture(t);
  await page.goto(origin+'/workspace/assets?view=library&company=COMPANY%3A%3Ademo&doc=SRC%3A%3Aoriginal');
  await page.getByRole('link',{name:'在通用对话中提问'}).click();
  const input=page.getByLabel('发送消息');
  await page.getByText(/本次测试没有绑定额度/).waitFor();
  assert.match(await input.inputValue(),/COMPANY::demo.*SRC::original/);
  const send=page.getByRole('button',{name:'发送',exact:true});
  assert.ok(await send.isDisabled());
  state.budget={status:'available',message:'已有测试额度'};
  await page.getByRole('button',{name:'重新核对额度'}).click();
  await page.getByText(/已有测试额度/).waitFor();
  assert.ok(await send.isEnabled());
  assert.deepEqual(writes,[]);
  await page.getByLabel('添加对话资料',{exact:true}).setInputFiles({
    name:'待核对.txt',mimeType:'text/plain',buffer:Buffer.from('仅保留在本机'),
  });
  await page.getByRole('button',{name:'创建空对话'}).click();
  await page.waitForURL(/thread=empty/);
  assert.match(await input.inputValue(),/SRC::original/);
  await page.getByRole('heading',{name:'新对话',exact:true}).waitFor();
  assert.match(await input.inputValue(),/SRC::original/);
  await page.getByRole('button',{name:'待核对.txt',exact:true}).waitFor();
  assert.deepEqual(writes,[['/api/v1/conversations/drafts',{title:'新对话',harness:'native'}]]);
  assert.deepEqual(errors,[]);
});

test('a missing new-session budget protects the start button but still permits drafts and access to organization work',async t=>{
  const {page,writes}=await fixture(t);
  await page.goto(origin+'/workspace/session?view=new');
  await page.getByText(/本次测试没有绑定额度/).waitFor();
  await page.locator('#new-research-question').fill('用原始文件核对这次变化的原因和期间');
  assert.ok(await page.getByRole('button',{name:'开始研究',exact:true}).isDisabled());
  assert.ok(await page.getByRole('button',{name:'存草稿',exact:true}).isEnabled());
  await page.getByRole('link',{name:/从组织对话新建研究/}).click();
  await page.getByText('老问题',{exact:true}).first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get('from'),'组织研究');
  assert.deepEqual(writes,[]);
});

const old=origin+'/workspace/projects?scope=organization&project=group&view=research&execution=original';
test('a new question from an organization conversation keeps its project, selection and parent, without starting a model',async t=>{
  const {page,writes,errors}=await fixture(t);
  await page.goto(old);
  await page.getByText(/本次测试没有绑定额度/).waitFor();
  await page.getByRole('button',{name:'另建团队共享研究'}).click();
  await page.getByLabel('议题名称').fill('重新核对');
  await page.getByLabel('研究问题',{exact:true}).fill('请用原件独立核对本期收入和同比变化');
  await page.getByLabel(/沿用原对话的检索范围/).uncheck();
  await page.getByRole('button',{name:'选取要带入新研究的原文'}).click();
  await page.getByLabel('选择待核查原文').press('ControlOrMeta+a');
  await page.getByRole('button',{name:'使用选中原文'}).click();
  await page.getByRole('button',{name:'移除选段'}).waitFor();
  assert.equal(await page.getByLabel('研究截止日期').inputValue(),'2025-06-01');
  assert.deepEqual(writes,[]);
  await page.getByRole('button',{name:'保存新研究，选择运行方式'}).click();
  await page.waitForURL(/draft=/);
  assert.equal(writes.length,1);
  const [path,body]=writes[0];
  assert.match(path,/business\/workspaces\/projects\/group\/research-drafts$/);
  assert.equal(body.parent_draft_id,'old');
  assert.deepEqual(body.resource_ids,['filing']);
  assert.deepEqual(new Set(body.retrieval_resource_ids),new Set(['filing','appendix']));
  assert.match(body.question,/原先判断需要复核/);
  assert.match(body.question,/original-version/);
  assert.match(body.revision_note,/original/);
  assert.ok(!page.url().includes('execution=original'));
  assert.deepEqual(errors,[]);
});

test('organization inputs fail closed on mismatched versions and read-only membership',async t=>{
  const {page,writes,state}=await fixture(t);
  state.digest='different';
  await page.goto(old);
  const button=page.getByRole('button',{name:'另建团队共享研究'});
  await button.click();
  await page.getByText(/原对话的资料版本已变化/).waitFor();
  assert.equal(await page.getByLabel('议题名称').count(),0);
  state.role='viewer';
  await page.reload();
  await page.getByText(/本次测试没有绑定额度/).waitFor();
  assert.equal(await button.count(),0);
  assert.deepEqual(writes,[]);
});

const funded={project_id:'group',organization_id:'org',status:'available',currency:'CNY',available_micros:18306449,
  reservation_micros:5250000,message:'新题自动使用项目额度',model:'deepseek-flash'};
const choice={project_id:'group',preferred_execution_id:'original'};
const question='请查阅历史研究、年报和财务数据库，核实收入变化。';
test('a plain question needs no previous execution, source hint or attachment in either entry',async t=>{
  const {page,state,writes}=await fixture(t);
  const plain='示例公司收入在增长，经营现金流为什么却在下降？';
  state.funding=[funded];
  await page.goto(origin+'/workspace/assistant');
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.getByLabel('发送消息').fill(plain);
  await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.waitForURL(/thread=empty/);
  await page.goto(origin+'/workspace/session?view=new');
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.locator('#new-research-question').fill(plain);
  await page.getByRole('button',{name:'开始研究',exact:true}).click();
  await page.waitForURL(/thread=saved/);
  assert.equal(writes.length,2);
  assert.equal(writes[0][1].message,plain);
  assert.equal(writes[1][1].question,plain);
  for(const [,body] of writes){
    assert.deepEqual(body.sponsorship,{project_id:'group'});
    assert.equal(body.project_materials,undefined);
    assert.equal(body.exclude_research_history,undefined);
  }
});

for(const study of [false,true])for(const draftOnly of [false,true]){
  test(`new ${study?'study':'chat'} keeps history off after ${draftOnly?'saving':'sending'} and reload`,async t=>{
    const {page,state,writes,errors}=await fixture(t);
    state.funding=[funded];
    await page.goto(old);
    await page.getByRole('link',{name:study?'从这次对话新建研究':'发起对话',exact:true}).click();
    const choice=page.getByRole('checkbox',{name:/本会话不查历史研究/});
    await choice.waitFor();
    assert.equal(await choice.isChecked(),false);
    assert.equal(await choice.isEnabled(),false);
    await page.getByRole('button',{name:/取消关联原对话/}).click();
    await choice.check();
    assert.ok(!new URL(page.url()).searchParams.has('sourceExecution'));
    if(study&&draftOnly){
      const rail=page.getByRole('navigation',{name:'工作空间导航'});
      await rail.getByRole('link',{name:'我的研究',exact:true}).click();
      await page.locator('.fin-rail summary').filter({hasText:'资料与研究'}).click();
    await page.locator('.fin-rail').getByRole('link',{name:'新建个人研究',exact:true}).click();
      assert.equal(await choice.isChecked(),true);
    }
    if(draftOnly)await page.setViewportSize({width:390,height:844});
    if(study)await page.locator('#new-research-question').fill(question);
    else if(!draftOnly)await page.getByLabel('发送消息').fill(question);
    const name=study?(draftOnly?'存草稿':'开始研究'):(draftOnly?'创建空对话':'发送');
    await page.getByRole('button',{name,exact:true}).click();
    await page.waitForURL(study?/thread=saved/:/thread=empty/);
    assert.equal(writes.length,1);
    assert.deepEqual(writes[0][1].sponsorship,{project_id:'group'});
    assert.equal(writes[0][1].exclude_research_history,true);
    assert.equal(study?writes[0][1].defer_start:writes[0][0].endsWith('/drafts'),draftOnly);
    await page.reload();
    const fixed=page.locator('.history-scope.fixed summary');
    await fixed.waitFor({state:'attached'});
    if(!await fixed.isVisible() && await page.locator('.rs-flow-settings:not([open])').count())await page.locator('.rs-flow-settings>summary').click();
    await fixed.click();
    assert.match(await fixed.locator('..').innerText(),/普通资料.*本会话内容.*个人偏好/);
    assert.equal(await choice.count(),0);
    assert.deepEqual(errors,[]);
  });
}

test('private research from an organization answer needs only a question and uses the original scope',async t=>{
  const {page,state,writes}=await fixture(t);
  state.funding=[{...funded,project_id:'other'},funded];state.needKey=true;
  await page.goto(old);
  await page.getByRole('link',{name:'从这次对话新建研究'}).click();
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.getByText(/优先查阅/).waitFor();
  await page.locator('#new-research-question').fill(question);
  const rail=page.getByRole('navigation',{name:'工作空间导航'});
  await rail.getByRole('link',{name:'我的研究',exact:true}).click();
  await page.locator('.fin-rail summary').filter({hasText:'资料与研究'}).click();
    await page.locator('.fin-rail').getByRole('link',{name:'新建个人研究',exact:true}).click();
  await page.getByText(/优先查阅/).waitFor();
  assert.equal(await page.getByLabel('费用来源').inputValue(),'group');
  assert.equal(await page.locator('#new-research-question').inputValue(),question);
  assert.deepEqual(writes,[]);
  await page.getByRole('button',{name:'开始研究',exact:true}).click();
  await page.waitForURL(/thread=saved/);
  assert.equal(writes.length,1);
  const [path,body]=writes[0];
  assert.match(path,/research-sessions$/);
  assert.deepEqual(body.sponsorship,choice);
  assert.equal(body.question,question);
  assert.equal(body.defer_start,false);
  assert.equal(body.execution.mode,'normal');
  assert.equal(body.execution.model,'deepseek-flash');
  assert.equal(body.project_materials,undefined);
  assert.equal(body.studio_assistant_id,undefined);
});

test('one eligible project is the default for an unfunded owner, and busy or lost access cannot silently charge a different account',async t=>{
  const {page,state,writes}=await fixture(t);
  state.funding=[funded];
  await page.goto(origin+'/workspace/session?view=new');
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.locator('#new-research-question').fill(question);
  const start=page.getByRole('button',{name:'开始研究',exact:true});
  assert.ok(await start.isEnabled());
  state.funding=[{...funded,status:'busy',message:'正在结算上次调用'}];
  const refresh=page.getByRole('button',{name:'刷新组织额度'});
  await refresh.click();
  await page.getByText(/正在结算上次调用/).waitFor();
  assert.ok(await start.isDisabled());
  assert.ok(await page.getByRole('button',{name:'存草稿',exact:true}).isEnabled());
  state.funding=[funded];
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
  await page.getByText(/正在结算上次调用/).waitFor({state:'hidden'});
  // The busy message also disappears while the new balance is in flight.
  await page.getByText('正在核对项目额度…').waitFor({state:'hidden'});
  await page.getByText(/可用 ¥18.306449/).waitFor();
  assert.ok(await start.isEnabled());
  state.funding=[];
  await refresh.click();
  await page.getByText(/没有可用的组织资助/).waitFor();
  assert.ok(await start.isDisabled());
  assert.deepEqual(writes,[]);
});

test('sponsored conversation pins the project and original execution for both direct send and an empty draft',async t=>{
  const {page,state,writes}=await fixture(t);
  state.funding=[funded];
  await page.goto(old);
  await page.getByRole('link',{name:'发起对话',exact:true}).click();
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.getByLabel('发送消息').fill(question);
  const send=page.getByRole('button',{name:'发送',exact:true});
  for(const [width,height] of [[1360,800],[390,844]]){
    await page.setViewportSize({width,height});
    assert.ok(await send.evaluate(button=>{
      const {x,y,width,height}=button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(x+width/2,y+height/2));
    }),'发送按钮无需滚动即可操作');
  }
  await send.click();
  await page.waitForURL(/thread=empty/);
  assert.deepEqual(writes[0][1].sponsorship,choice);
  assert.equal(writes[0][1].model,'deepseek-v4-flash');
  await page.getByRole('link',{name:'返回原组织对话'}).waitFor();
  await page.goto(old);
  await page.getByRole('link',{name:'发起对话',exact:true}).click();
  await page.getByText(/可用 ¥18.306449/).waitFor();
  await page.getByRole('button',{name:'创建空对话'}).click();
  await page.waitForURL(/thread=empty/);
  assert.deepEqual(writes[1][1].sponsorship,choice);
  assert.equal(writes.length,2);
});

test('a delivered answer without a history receipt is distinguishable from one that opened a source',async t=>{
  const {page,state}=await fixture(t);
  state.activity={thread_id:'live',title:'普通问题',messages:[],runs:[{run_id:'new',status:'success'}],
    events:[{kind:'stage',actor:'history',event:'read',status:'completed',run_id:'old',objective:'上一轮的旧稿'}]};
  await page.goto(origin+'/workspace/assistant?thread=live');
  await page.getByText('核对历史查阅记录').click();
  const panel=page.getByRole('region',{name:'本轮历史查阅'});
  await panel.getByText(/没有本轮查阅历史研究的记录/).waitFor();
  assert.doesNotMatch(await panel.innerText(),/上一轮的旧稿/);
});

test('a completed parallel history lookup does not hide the pending filing or mix earlier runs into chat',async t=>{
  const {page,state,writes,errors}=await fixture(t);
  const at=delta=>new Date(Date.now()-70000+delta).toISOString();
  const filing={kind:'tool',actor:'assistant',event:'started',tool:'read_company_library',call_id:'filing',recorded_at:at(0)};
  const history={...filing,tool:'read_project_history',call_id:'history',recorded_at:at(1)};
  state.activity={thread_id:'live',title:'核对公开资料',messages:[],runs:[{run_id:'current',status:'running'}],
    events:[{...filing,run_id:'current'},{...history,run_id:'previous',tool:'read_research_history'}]};
  state.stream=[filing,history,{...history,event:'outcome',status:'success',recorded_at:at(2)},
    {...history,run_id:'previous',tool:'read_research_history',call_id:'stale'}];
  await page.goto(origin+'/workspace/assistant?thread=live');
  const live=page.getByLabel('实时助理活动');
  const group=page.locator('.flow-group').filter({hasText:'查阅本项目的组织研究'});
  await group.getByText('已完成',{exact:false}).waitFor();
  const waiting=live.getByLabel('尚未返回的操作');
  assert.match(await waiting.innerText(),/查询公司原文与财务数据.*距发起/);
  assert.doesNotMatch(await waiting.innerText(),/查阅/);
  assert.doesNotMatch(await group.innerText(),/查阅个人历史研究/);
  assert.doesNotMatch(await live.innerText(),/查阅个人历史研究/);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});

test('history receipts distinguish discovery from actual reads in the current chat run',async t=>{
  const {page,state,writes,errors}=await fixture(t);
  const event={kind:'stage',actor:'history',event:'discovery',run_id:'new',status:'partial',
    recorded_at:'2026-03-01T03:00:00Z',objective:'本次找到 2 条历史研究候选。'};
  state.activity={thread_id:'live',title:'一个新问题',messages:[],runs:[{run_id:'new',status:'running'}],
    events:[{...event,event:'read',run_id:'old',objective:'先前轮次的旧正文'},event]};
  state.stream=[event,{kind:'tool',actor:'assistant',tool:'read_project_history',event:'outcome',status:'success'}];
  await page.goto(origin+'/workspace/assistant?thread=live');
  await page.getByText('核对历史查阅记录').click();
  const panel=page.getByRole('region',{name:'本轮历史查阅'});
  await panel.getByText('部分可查').waitFor();
  await panel.getByText('本轮还没有读取历史正文的记录。').waitFor();
  assert.doesNotMatch(await panel.innerText(),/先前轮次/);
  state.activity.runs[0].status='success';
  const included={...event,event:'read',recorded_at:'2026-03-01T03:00:01Z',status:'completed',
    objective:'随检索读回个人历史研究正文 157 个字符。'};
  state.activity.events.push({...event},included,{...included},
    {...included,objective:'随检索读回当前组织项目历史研究正文 206 个字符。'},
    {...event,event:'read',recorded_at:'2026-03-01T03:00:02Z',
    status:'completed',objective:'本次读回历史研究正文 350 个字符。'});
  await page.setViewportSize({width:390,height:844});
  await page.reload();
  await page.getByText('核对历史查阅记录').click();
  await panel.getByText(/350 个字符/).waitFor();
  assert.equal(await panel.getByText(/2 条历史研究候选/).count(),1);
  assert.equal(await panel.getByText(/随检索读回个人/).count(),1);
  await panel.getByText(/随检索读回当前组织项目/).waitFor();
  assert.doesNotMatch(await panel.innerText(),/先前轮次|还没有读取/);
  assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
  state.activity.status='idle';
  state.activity.runs[0].status='error';
  state.activity.events.push({...event,actor:'conversation',event:'failure',status:'error',
    objective:'模型未交付本轮回答。未执行指令，也未自动重发。'});
  await page.reload();
  const failure=page.getByRole('alert').filter({hasText:'本轮未完成'});
  await failure.locator('summary').click();
  await failure.getByText(/未自动重发/).waitFor();
  await page.getByText('核对历史查阅记录').click();
  await panel.getByText(/350 个字符/).waitFor();
  assert.equal(await page.getByRole('navigation',{name:'导出这条回答'}).count(),0);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});

test('a slow or failed organization list never looks empty and does not hide a complete archive',async t=>{
  const {page,state,writes}=await fixture(t);
  let release;
  state.archive=true;state.holdOrganization=new Promise(resolve=>{release=resolve;});
  t.after(()=>release());
  await page.goto(origin+'/workspace/session?view=all&from=组织研究');
  await page.getByRole('button',{name:'组织研究 读取中'}).waitFor();
  await page.getByText('正在读取组织研究…').waitFor();
  await page.getByRole('button',{name:'历史研究 2'}).click();
  await page.getByText('共 2 条记录',{exact:true}).waitFor();
  release();
  await page.getByRole('button',{name:'组织研究 未核实'}).click();
  await page.getByText(/仅显示已读取的 0 条记录/).waitFor();
  assert.equal(await page.getByText('共 0 条记录',{exact:true}).count(),0);
  assert.deepEqual(writes,[]);
});

test('an empty account is distinct from a filtered archive, and the switch link returns through the identity provider',async t=>{
  const {page,state,writes}=await fixture(t);
  state.projects=false;state.identity={authenticated:true,mode:'oidc_product',login_name:'example-reader',owner:'example',account_switch:true};
  await page.goto(origin+'/workspace/session?view=all&from=组织研究');
  await page.getByText('当前账户还看不到研究记录').waitFor();
  await page.getByRole('link',{name:'example-reader'}).waitFor();
  await page.getByRole('link',{name:'查看或切换账户'}).click();
  assert.equal(await page.getByRole('link',{name:'切换账户并查看全部研究'}).getAttribute('href'),'/auth/login?switch=true');
  state.archive=true;
  await page.goto(origin+'/workspace/session?view=all&from=组织研究');
  await page.getByRole('button',{name:/查看 2 条历史研究/}).click();
  await page.getByText('共 2 条记录',{exact:true}).waitFor();
  await page.locator('.ri-rows').getByText('旧报告',{exact:true}).waitFor();
  await page.getByText('旧问题',{exact:true}).waitFor();
  await page.getByRole('button',{name:'清除筛选，查看全部记录'}).click();
  assert.equal(new URL(page.url()).searchParams.get('from'),null);
  assert.deepEqual(writes,[]);
});

test('a transient identity error preserves the unsent draft but an account change clears it',async t=>{
  const {page,state,writes}=await fixture(t);
  await page.goto(origin+'/workspace/session?view=new');
  const field=page.locator('#new-research-question');
  await field.fill(question);
  const focus=()=>page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  state.offline=true;await focus();
  await page.getByText(/暂时无法核对账户/).waitFor();
  assert.ok(await field.isHidden());
  state.offline=false;await focus();
  await field.waitFor();
  assert.equal(await field.inputValue(),question);
  state.identity={authenticated:true,mode:'oidc_product',owner:'another-reader',display_name:'Another'};
  await focus();await page.getByText('账号与设置',{exact:true}).click();await page.getByRole('link',{name:'我的账户'}).waitFor();
  assert.equal(await field.inputValue(),'');
  assert.deepEqual(writes,[]);
});

const signed={mode:'oidc_product',authenticated:true,owner:'oidc:reader-a',browser_login:true};
const expired={mode:'oidc_product',authenticated:false,owner:null,browser_login:true};
const wake=page=>page.evaluate(()=>window.dispatchEvent(new Event('focus')));

test('confirmed expiry removes private DOM and restores only same-owner in-memory chat and file',async t=>{
  const {page,state,writes,errors}=await fixture(t);
  state.identity=signed;
  let documents=0;
  page.on('request',r=>{if(r.resourceType()==='document')documents++;});
  await page.goto(origin+'/workspace/assistant');
  const field=page.getByLabel('发送消息');
  await field.fill('只属于这个标签页的输入');
  await page.getByLabel('添加对话资料',{exact:true}).setInputFiles({
    name:'草稿附件.txt',mimeType:'text/plain',buffer:Buffer.from('sample'),
  });
  state.identity=expired;await wake(page);
  const login=page.getByRole('link',{name:'在新标签页登录'});
  await login.waitFor();
  assert.equal(await login.getAttribute('target'),'_blank');
  assert.equal(await field.count(),0);
  assert.doesNotMatch(await page.locator('body').textContent(),/草稿附件/);
  state.identity=signed;await page.getByRole('button',{name:'已登录，重新核对'}).click();
  await field.waitFor();
  assert.equal(await field.inputValue(),'只属于这个标签页的输入');
  await page.getByRole('button',{name:'草稿附件.txt',exact:true}).waitFor();
  state.identity={...signed,owner:'oidc:reader-b'};await wake(page);
  await page.getByText('浏览器已切换账户').waitFor();
  assert.equal(await field.count(),0);
  state.identity=signed;await wake(page);await field.waitFor();
  assert.equal(await field.inputValue(),'');
  assert.equal(documents,1);assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
});

test('issuer outage masks the account, recovers on reconnect and does not remount the editor',async t=>{
  const {page,state,writes}=await fixture(t);state.identity=signed;
  await page.goto(origin+'/workspace/session?view=new');
  const field=page.locator('#new-research-question');
  await field.fill(question);
  const original=await field.elementHandle();
  state.temporary=true;await wake(page);
  await page.getByRole('dialog',{name:'重新核对账户'}).waitFor();
  assert.ok(await field.isHidden());
  state.temporary=false;await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await field.waitFor();
  assert.ok(await original.evaluate(el=>el.isConnected));
  assert.equal(await field.inputValue(),question);
  assert.deepEqual(writes,[]);
});

test('a single network interruption is silent, focus bursts serialize, stale tab events force a fresh check',async t=>{
  const {page,state,writes}=await fixture(t);state.identity=signed;
  await page.goto(origin+'/workspace/session?view=new');
  const field=page.locator('#new-research-question');await field.fill(question);
  state.offline=true;const before=state.checks;
  const lost=page.waitForEvent('requestfailed',{predicate:req=>req.url().endsWith('/auth/status'),timeout:3000});
  await wake(page);await lost;
  state.offline=false;
  assert.ok(await field.isVisible());
  let release;state.holdIdentity=new Promise(r=>release=r);
  const base=state.checks;
  const start=page.waitForRequest('**/auth/status');
  await wake(page);await start;
  await page.evaluate(()=>{for(let i=0;i<10;i++)window.dispatchEvent(new Event('focus'));});
  await page.waitForTimeout(90);
  assert.equal(state.checks,base+1);
  state.identity=expired;
  await page.evaluate(()=>{const c=new BroadcastChannel('finsight.identity.v1');c.postMessage('check');c.close();});
  state.holdIdentity=null;release();
  await page.getByText('需要重新登录').waitFor();
  assert.ok(state.checks>=before+3);
  assert.deepEqual(writes,[]);
});

test('same-origin 401 verifies status once without resending, 403 is scoped and external requests have no owner hint',async t=>{
  const {page,state,writes}=await fixture(t);state.identity=signed;
  await page.goto(origin+'/workspace/session?view=new');
  const field=page.locator('#new-research-question');await field.fill(question);
  const requests=[];
  await page.route('**/api/v1/check-only',route=>{
    requests.push(route.request().headers()['x-workbench-expected-owner']);
    return route.fulfill({status:requests.length===1?403:401,json:{}});
  });
  const invoke=()=>page.evaluate(async()=>(await fetch('/api/v1/check-only',{method:'POST'})).status);
  const before=state.checks;
  assert.equal(await invoke(),403);assert.equal(state.checks,before);
  const checked=page.waitForResponse('**/auth/status');
  assert.equal(await invoke(),401);await checked;
  assert.equal(await field.inputValue(),question);
  assert.deepEqual(requests,[signed.owner,signed.owner]);assert.deepEqual(writes,[]);
  let leaked;
  await page.route('https://example.invalid/api/v1/demo',route=>{
    leaked=route.request().headers()['x-workbench-expected-owner']||'none';
    return route.fulfill({headers:{'Access-Control-Allow-Origin':'*'},json:{}});
  });
  await page.evaluate(()=>fetch('https://example.invalid/api/v1/demo').then(()=>true));
  assert.equal(leaked,'none');
});

test('a successful detail poll clears the interruption and allows editing without resubmitting',async t=>{
  const {page,state,writes}=await fixture(t);
  state.identity=signed;
  let down=true;
  await page.route(u=>u.pathname==='/api/v1/conversations/live'&&u.searchParams.get('view')==='latest',r=>down?
    r.fulfill({status:503,json:{}}):r.fulfill({json:{thread_id:'live',title:'恢复同步',messages:[],events:[],runs:[]}}));
  await page.goto(origin+'/workspace/assistant?thread=live');
  const sync=page.getByRole('button',{name:'立即同步'});
  await sync.waitFor();down=false;await sync.click();
  await sync.waitFor({state:'hidden'});
  await page.getByLabel('发送消息').fill('接着问');
  assert.deepEqual(writes,[]);
});

test('explicit logout in another tab discards even the same owner draft',async t=>{
  const {page,state,writes}=await fixture(t);state.identity=signed;
  await page.goto(origin+'/workspace/session?view=new');
  const field=page.locator('#new-research-question');await field.fill(question);
  state.identity=expired;
  const other=await page.context().newPage();
  await other.route('**/*',r=>r.fulfill({contentType:'text/html',body:'<p>tab</p>'}));
  await other.goto(origin+'/empty');
  await other.evaluate(()=>{const c=new BroadcastChannel('finsight.identity.v1');c.postMessage('logout');c.close();});
  await page.getByText('进入研究工作区').waitFor();
  state.identity=signed;await wake(page);await field.waitFor();
  assert.equal(await field.inputValue(),'');assert.deepEqual(writes,[]);
});
