import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin} from './reader-fixture.mjs';
import {assignment,canJoin,editable,groupKey,isRunning,needsAttention,needsReview,questionGroups,recordState,statusLabel} from '../vite/src/app/questionGroups.ts';

const question='这家公司的经营现金流为什么和利润增速不同？';
const common={title:'经营质量跟踪',question,question_scope_id:'scope',question_group_id:'cash',
  question_opening_id:'one',question_edition_id:'first',research_as_of:'2025-06-30',question_relation:'auto',
  summary_available:true,has_report:false,status:'idle',activity_at:'2025-07-03'};
const records=()=>[
  {...common,execution_id:'report',draft_id:'a',record_state:'submitted_report',report_version:1,has_report:true},
  {...common,execution_id:'fail',draft_id:'a',title:'周转资金旧标题',record_state:'failed',activity_at:'2025-07-10'},
  {...common,execution_id:'closed',draft_id:'a',record_state:'closed',execution_closed:true,status:'interrupted',phase:'ready_for_human_review'},
  {...common,execution_id:'answer',draft_id:'b',question_opening_id:'two',record_state:'submitted_answer'},
  {...common,execution_id:'later',draft_id:'c',question_opening_id:'three',question_edition_id:'second',question_relation:'linked',research_as_of:'2025-09-30',record_state:'running',activity_at:'2025-10-01'},
  {...common,execution_id:'next',draft_id:'d',question:'应收款账龄有哪些新变化？',question_group_id:'credit',question_opening_id:'four',record_state:'interrupted',phase:'ready_for_human_review',has_report:true},
  {...common,execution_id:'missing',question:'原会话待核实',question_group_id:'lost',question_opening_id:'five',record_state:'unknown',summary_available:false,summary_unavailable_reason:'native_thread_missing'},
];
const project={id:'team',name:'公司跟踪',organization_name:'研究组',organization_id:'org',role:'researcher',archived:false};
const personal={...common,thread_id:'personal',status:'idle',has_report:true,record_state:'submitted_report',question_scope_id:'private',question_group_id:'personal-group'};
const url='/workspace/session?view=all';
const btn=(parent,name)=>parent.getByRole('button',{name,exact:true});
const asRow=r=>({...r,key:r.execution_id,code:r.execution_id,origin:'组织研究',organizationProject:project.id,report:r.has_report});
test('group identity, edition, opening, reference, filters and assignment direction are independent of title',()=>{
  const rows=records().map(asRow),[report,fail,closed,answer,later,next,missing]=rows;
  const groups=questionGroups(rows,new Set([fail.key]),true);
  assert.equal(groups.length,1);
  assert.equal(groups[0].primary,report);
  assert.deepEqual(groups[0].editions.map(e=>e.openings.map(a=>a.length)),[[1],[3,1]]);
  assert.deepEqual(groups[0].hits,[fail]);
  assert.equal(groups[0].records[0],later);
  const pinned=rows.map(r=>({...r,is_reference:r===answer}));
  assert.equal(questionGroups(pinned,new Set([fail.key]),true)[0].primary.key,answer.key);
  assert.equal(canJoin(closed,report),false);
  assert.equal(canJoin(answer,report),true);
  assert.equal(canJoin({...answer,question_scope_id:'foreign'},report),false);
  assert.equal(canJoin({...answer,organizationProject:'other'},report),false);
  assert.equal(editable(missing),false);
  assert.throws(()=>assignment(missing,'link',report));
  assert.deepEqual(assignment(next,'link',report),{path:'organization-projects/team/research-groups/assignment',
    body:{action:'link',record_id:'next',target_record_id:'report',expected_group_id:'credit',expected_target_group_id:'cash'}});
  for(const k of ['question_scope_id','question_group_id','question_opening_id','question_edition_id']){
    const a={...report,[k]:null},b={...fail,[k]:null};
    assert.notEqual(groupKey(a),groupKey(b));assert.equal(editable(a),false);
  }
  assert.notEqual(groupKey(report),groupKey({...report,question_scope_id:'another'}));
});
test('closure and missing summaries never become a review request',()=>{
  const [,,closed,answer,,next,missing]=records();
  assert.equal(statusLabel(closed,''),'执行已关闭');
  const ongoing={...answer,status:'busy'};
  assert.equal(isRunning(ongoing),true);
  assert.equal(recordState(ongoing),'submitted_answer');
  assert.equal(statusLabel(ongoing,''),'已提交问答 · 运行中');
  assert.equal(isRunning({...closed,status:'busy'}),false);
  assert.equal(needsReview(next),true);
  for(const r of [closed,answer,missing,{status:'error'},{status:'busy'},{is_draft:true}]){
    assert.equal(needsAttention({...r,phase:'ready_for_human_review'}),false);
  }
  assert.equal(needsReview({status:'interrupted'}),false);
  assert.equal(recordState({artifact_kind:'answer',artifact_status:'submitted'}),'submitted_answer');
  assert.equal(needsAttention({phase:'research_needs_attention'}),true);
});
async function setup(t,width=1440){
  const env=await browserPage(width),{browser,page,state}=env;
  t.after(async()=>{await browser.close();assert.deepEqual(env.errors,[]);assert.deepEqual(env.writes,[]);});
  page.setDefaultTimeout(15000);
  const org=records(),own=[{...personal}],sent=[];
  let index={projects:[{id:'mine',name:'自选公司'}],assignments:{personal:'mine'},pinned:[],revision:1};
  let draft=null;
  state.extra=u=>{
    const p=u.pathname;
    if(p.endsWith('/business/workspaces/projects'))return {items:u.searchParams.get('archived')==='true'?[]:[project],next_offset:null};
    if(p.endsWith('/projects/team'))return project;
    if(p.endsWith('/members')||p.endsWith('/executions'))return [];
    if(p.endsWith('/resources'))return {items:[{id:'annual',space_name:'资料',title:'示例年报'}],next_offset:null};
    if(p.endsWith('/projects'))return index;
    if(p.endsWith('/research-sessions'))return own;
    if(p.endsWith('/research-sessions/personal'))return {...personal,sponsorship:{project_id:'team',preferred_execution_id:'private-hint'}};
    if(p.endsWith('/team/research'))return u.searchParams.get('offset')==='0'?{items:org.slice(0,2),next_offset:2}:{items:org.slice(2),next_offset:null};
    if(p.endsWith('/research/report'))return {title:'已提交的报告',checkpoint_id:'original',draft_id:'a',status:'idle'};
    if(draft&&p.endsWith('/research-drafts/'+draft.id))return draft;
    if(p.endsWith('/asset-workspace/catalog')&&u.searchParams.get('role')==='report')return {items:[{project_id:'mine',project_name:'历史研究',
      current:{title:'【历史稿】经营质量跟踪.md',ref:{version_id:'archive'},access_status:'active'}}],next_offset:null};
  };
  await page.route('**/api/v1/**',async route=>{
    const req=route.request(),u=new URL(req.url()),p=u.pathname;
    if(req.method()==='GET'||u.origin!==origin)return route.fallback();
    const body=req.postDataJSON();sent.push({p,body,method:req.method(),header:req.headers()['x-workbench-request']});
    const ok=json=>route.fulfill({json});
    if(p.endsWith('/research-groups/assignment')){
      if(state.deny)return route.fulfill({status:409,json:{detail:'归属已变化'}});
      const rows=p.includes('/organization-projects/')?org:own;
      const byId=id=>rows.find(r=>(r.execution_id||r.thread_id)===id);
      const r=byId(body.record_id);
      if(body.action==='link')Object.assign(r,{question_group_id:byId(body.target_record_id).question_group_id,question_edition_id:'linked',question_relation:'linked'});
      if(body.action==='pin'||body.action==='unpin')r.is_reference=body.action==='pin';
      if(body.action==='separate'||body.action==='reset')for(const item of rows.filter(x=>x.question_opening_id===r.question_opening_id)){
        item.question_relation=body.action==='separate'?'separate':'auto';
        item.question_group_id=body.action==='separate'?'isolated':'cash';
      }
      return ok({});
    }
    if(p.endsWith('/research-sessions')){
      if(body.personal_project_id)index.assignments['new-private']=body.personal_project_id;
      own.push({...personal,thread_id:'new-private',title:body.title,question:body.question,question_opening_id:'new-opening',question_group_id:'new-group',record_state:'draft',has_report:false});
      return ok({thread_id:'new-private',run_id:null});
    }
    if(p.endsWith('/projects')){index={...body,revision:2};return ok(index);}
    if(p.endsWith('/research-drafts')){
      draft={id:body.id,title:body.title,question:body.question,manifest_digest:'version',manifest:{research_as_of:body.research_as_of,inputs:[]}};
      return ok(draft);
    }
    if(p.endsWith('/prepare')){
      org.push({...common,execution_id:body.execution_id,title:draft.title,question:draft.question,question_group_id:'new',question_opening_id:'new-opening',record_state:'draft'});
      return ok({status:'received'});
    }
    return route.fallback();
  });
  return {...env,org,own,sent};
}
test('paged directory, old title, active work, unknown, archive and report links',async t=>{
  const {page,sent}=await setup(t);
  await page.goto(origin+url);
  const card=page.locator('.qg-question').filter({hasText:'5 条记录'}).first();
  await card.getByText(/2 期 · 3 次开题 · 5 条记录/).waitFor();
  assert.match(await card.getByText('打开报告 v1').getAttribute('href'),/execution=report/);
  assert.match(await card.getByText('打开问答').getAttribute('href'),/execution=answer/);
  await btn(page,'待处理 1').click();
  await page.getByText('共 1 条记录',{exact:true}).waitFor();
  await btn(page,'待处理 1').click();
  await page.getByLabel('搜索研究记录').fill('周转资金旧标题');
  await card.locator('.qg-hits a[href*="execution=fail"]').waitFor();
  await btn(card,'展开全部记录').click();
  await card.locator('.qg-opening article').first().waitFor();
  assert.equal(await card.locator('.qg-opening article').count(),5);
  await card.getByText('执行已关闭',{exact:true}).waitFor();
  const updated=await card.locator('article').filter({has:page.locator('a[href*="execution=fail"]')}).innerText();
  assert.ok(updated.includes('更新于 '+new Date('2025-07-10').toLocaleString('zh-CN',{hour12:false})));
  await page.getByLabel('搜索研究记录').fill('');
  await btn(page,'逐条记录').click();
  await page.locator('.ri-rows article').nth(8).waitFor();
  assert.equal(await page.locator('.ri-rows article').count(),9);
  await page.locator('.ri-rows a[href*="asset=archive"]').waitFor();
  await btn(page,'待核实 1').click();
  await page.getByText('共 1 条记录',{exact:true}).waitFor();
  await page.getByText(/历史会话缺失/).waitFor();
  assert.equal(await page.locator('.ri-rows button').count(),0);
  await page.goto(origin+'/workspace/assets?view=reports');
  await page.locator('.ri-rows a[href*="execution=report"]').waitFor();
  await page.locator('.ri-rows a[href*="execution=next"]').waitFor();
  assert.equal(await page.locator('.ri-rows a[href*="execution=answer"]').count(),0);
  assert.deepEqual(sent,[]);
});
test('organize, pin, release, and reject a stale move without retry on narrow screens',async t=>{
  const {page,state,sent}=await setup(t,390);
  await page.goto(origin+url+'&from=组织研究');
  const card=page.locator('.qg-question').filter({hasText:'5 条记录'}).first();
  await btn(card,'展开全部记录').click();
  const answer=card.locator('article').filter({has:page.locator('a[href*="execution=answer"]')});
  await btn(answer,'整理').click();
  await btn(page,'设为我的参考').click();
  await btn(page,'确认设为我的参考').click();
  await card.getByText(/我的参考 · 打开问答/).waitFor();
  await btn(answer,'整理').click();
  await btn(page,'取消参考').click();
  await btn(page,'确认取消参考').click();
  await page.getByText('取消参考已保存。',{exact:false}).waitFor();
  await btn(card,'追踪新一期').click();
  await btn(page,'选择已有开题作为新一期').click();
  const modal=page.getByRole('dialog');
  assert.equal(await modal.getByRole('radio').count(),3);
  assert.equal(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await modal.getByRole('radio',{name:/应收款账龄/}).check();
  state.deny=true;
  await btn(page,'确认关联为新一期').click();
  await modal.getByText(/归属已变化/).waitFor();
  assert.deepEqual(sent.map(s=>s.body.action),['pin','unpin','link']);
  assert.equal(sent.every(s=>s.method==='PUT'&&s.header==='1'),true);
  assert.equal(sent[2].body.record_id,'next');assert.equal(sent[2].body.target_record_id,'report');
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});
test('new private edition saves only a blank-origin draft, checks project and asks before linking',async t=>{
  const {page,sent}=await setup(t);
  await page.goto(origin+url+'&follow=personal');
  await btn(page,'新建个人研究草稿').click();
  const input=page.getByLabel('本期研究问题');
  assert.equal(await input.inputValue(),'');
  await input.fill('本季经营性现金流有哪些变化？');
  await btn(page,'保存草稿，下一步确认关联').click();
  await btn(page,'确认关联为新一期').waitFor();
  assert.deepEqual(sent.map(s=>s.p),['/api/v1/research-sessions']);
  assert.equal(sent[0].body.defer_start,true);
  assert.deepEqual(sent[0].body.sponsorship,{project_id:'team'});
  assert.equal(sent[0].body.project_materials,undefined);
  assert.equal(sent[0].body.personal_project_id,'mine');
  await btn(page,'确认关联为新一期').click();
  await page.getByText(/关联为新一期已保存/).waitFor();
  assert.equal(sent.length,2);assert.equal(sent[1].p,'/api/v1/research-groups/assignment');
  assert.equal(sent[1].body.target_record_id,'personal');assert.equal(sent[1].body.record_id,'new-private');
});
test('old organization study opens a blank shared draft and only links after prepare and confirmation',async t=>{
  const {page,sent}=await setup(t);
  await page.goto(origin+'/workspace/projects?project=team&scope=organization&view=results&execution=report');
  await page.getByRole('link',{name:'追踪新一期'}).click();
  await page.getByRole('link',{name:/新建本项目的共享研究/}).click();
  await page.getByLabel('追踪组织研究').waitFor();
  assert.equal(await page.getByLabel('研究问题',{exact:true}).inputValue(),'');
  await page.getByLabel('议题名称').fill('新季度');
  await page.getByLabel('研究问题',{exact:true}).fill('本季经营性现金流有哪些变化？');
  await page.getByLabel('研究截止日期').fill('2026-01-01');
  await page.getByRole('checkbox',{name:/示例年报/}).check();
  await btn(page,'保存研究输入').click();
  await btn(page,'准备研究执行').click();
  await btn(page,'确认关联为新一期').waitFor();
  assert.equal(sent.length,2);assert.equal(sent[0].body.parent_draft_id,undefined);
  await btn(page,'确认关联为新一期').click();
  await page.getByText(/关联为新一期已保存/).waitFor();
  assert.equal(sent.length,3);assert.equal(sent[2].p,'/api/v1/organization-projects/team/research-groups/assignment');
  assert.equal(sent[2].body.record_id,sent[1].body.execution_id);assert.equal(sent[2].body.target_record_id,'report');
});

test('split and reset act once per opening, leaving other openings and their original links intact',async t=>{
  const {page,sent}=await setup(t);
  await page.goto(origin+url+'&from=组织研究&layout=records');
  const row=page.locator('article').filter({has:page.locator('a[href*="execution=fail"]')});
  await btn(row,'整理').click();
  await btn(page,'独立收纳这次开题').click();
  await page.getByText(/共有 3 条可见记录/).waitFor();
  await btn(page,'确认独立收纳').click();
  await page.getByText(/独立收纳已保存/).waitFor();
  await btn(row,'整理').click();
  await btn(page,'恢复默认收纳').click();
  await btn(page,'确认恢复默认收纳').click();
  await page.getByText(/恢复默认收纳已保存/).waitFor();
  await btn(page,'按问题').click();
  await page.getByText(/2 期 · 3 次开题 · 5 条记录/).waitFor();
  assert.deepEqual(sent.map(w=>w.body),[
    {action:'separate',record_id:'fail',expected_group_id:'cash'},
    {action:'reset',record_id:'fail',expected_group_id:'isolated'},
  ]);
});
test('directory paginates after grouping, keeps unlinked legacy titles distinct and finds a later-page record',async t=>{
  const {page,org,sent}=await setup(t);
  for(let i=0;i<30;i++)org.push({execution_id:'legacy-'+i,title:'相同的历史标题',has_report:false});
  await page.goto(origin+url+'&from=组织研究');
  await page.getByText('共 37 条记录',{exact:true}).waitFor();
  assert.equal(await page.locator('.ri-rows > *').count(),25);
  await btn(page,'下一页').click();
  await page.locator('.ri-list footer button:first-child:enabled').waitFor();
  assert.equal(await page.locator('.ri-rows > *').count(),8);
  assert.equal(await page.locator('.ri-rows article button').count(),0);
  await page.getByLabel('搜索研究记录').fill('legacy-29');
  await page.locator('.ri-rows article a[href*="execution=legacy-29"]').waitFor();
  assert.deepEqual(sent,[]);
});
test('an existing same-day opening may be a new edition, without copying content or starting it',async t=>{
  const {page,sent}=await setup(t);
  await page.goto(origin+url+'&follow=org%2Fteam%2Freport');
  await btn(page,'选择已有开题作为新一期').click();
  await page.getByRole('radio',{name:/已提交问答/}).check();
  await btn(page,'确认关联为新一期').click();
  await page.getByText(/关联为新一期已保存/).waitFor();
  assert.deepEqual(sent.map(w=>w.body),[{record_id:'answer',target_record_id:'report',action:'link',expected_group_id:'cash',expected_target_group_id:'cash'}]);
});

test('a new private edition uses its own sponsored model and effort, without copying the preferred source',async t=>{
  const {page,sent}=await setup(t,390);
  const model='gpt-6.2-sol';
  const ledger={provider:'openai',currency:'USD',pool_id:'test-usd',funded:true,can_manage:false,
    authorized_micros:10000000,available_micros:7000000,used_micros:3000000,held_micros:0,limits:[]};
  const provider={id:'openai',status:'ok',balances:[],models:[{
    id:model,primary:true,listed:true,executable:true,authorized:true,enabled:true,can_draft:true,
    purposes:['research'],reasoning_efforts:['low','medium','high'],default_reasoning_effort:'medium',
    currency:'USD',funded:true,reservation_dynamic:true,reservation_micros:150000,
  }]};
  await page.route('**/api/v1/model-access',route=>route.fulfill({json:{usage:[],items:[{
    project_id:'team',pool_id:'legacy',limits:[],accounts:[ledger],providers:[provider],default_model:model,
    default_reasoning_effort:'low',
  }]}}));
  await page.goto(origin+url+'&follow=personal');
  await btn(page,'新建个人研究草稿').click();
  const effort=page.getByLabel('思维强度',{exact:true});
  await effort.waitFor();
  assert.equal(await effort.inputValue(),'low');
  await effort.selectOption('high');
  await page.getByLabel('本会话上限',{exact:true}).fill('1.25');
  await page.getByLabel('本期研究问题').fill('本季经营性现金流有哪些变化？');
  await btn(page,'保存草稿，下一步确认关联').click();
  await btn(page,'确认关联为新一期').waitFor();
  assert.equal(sent.length,1);
  assert.deepEqual(sent[0].body.sponsorship,{project_id:'team',model,reasoning_effort:'high',session_limit_micros:1250000});
  assert.equal(sent[0].body.execution.model,'default');
  assert.equal(sent[0].body.defer_start,true);
});
