import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';

const project={id:run,name:'云业务与现金流',description:'跟踪增长与投资回报'};
const fresh='00000000-0000-0000-0000-000000000009',chat='00000000-0000-0000-0000-000000000008';
const home=origin+'/workspace/projects?project='+project.id;
const study=origin+'/workspace/session?thread='+id+'&view=graph';
const question='只用截至 2026 年 5 月 8 日已披露的资料，对比两家公司的收入和现金流，准备一页周会笔记。';
const button=(p,name)=>p.getByRole('button',{name,exact:true});
const pick=(p,name)=>p.getByLabel(name,{exact:true});
const gpt='gpt-6.2-sol';
const config={fresh_research_enabled:true,personal_key_required:true,personal_key_configured:false,supports_research_as_of:true,research_today:'2026-12-08'};
function sample(){
  const models=[{id:'deepseek-flash',provider:'deepseek',currency:'CNY'},{id:gpt,provider:'openai',currency:'USD'}];
  const grant={limits:[],project_id:cp,organization_id:run,default_model:models[0].id,providers:models.map(m=>({
    id:m.provider,status:'ok',balances:[],models:[{...m,primary:true,enabled:true,authorized:true,listed:true,executable:true,funded:true,can_draft:true,
      purposes:['conversation','research'],reasoning_efforts:['low','high'],reservation_micros:100000}]})),
    accounts:models.map(m=>({provider:m.provider,pool_id:m.provider,currency:m.currency,funded:true,available_micros:9000000,
      authorized_micros:10000000,limits:[{scope:'thread',target_id:id,limit_micros:null,available_micros:9000000,used_micros:0,held_micros:0}]}))};
  const draft={thread_id:id,title:'研究草稿样例',question,personal_project_id:project.id,is_draft:true,status:'idle',phase:'draft',
    execution:{mode:'normal',model:'deepseek-flash',branch_ids:[]},sponsorship:{project_id:cp,model:'deepseek-flash',reasoning_effort:'default'},
    research_as_of:'2026-12-07T01:00:00Z',runs:[],project_materials_ready:true,attachments:Array.from({length:6},(_,i)=>({
      document_id:'copy-'+i,name:'项目资料 '+(i+1)+'.md',digest:String(i).repeat(64),access_status:'active',sections:3,
      project_origin:{project_id:project.id,document_id:'original-'+i,raw_body_sha256:String(i).repeat(64)}}))};
  return {draft,grant};
}
async function setup(t,width=1440){
  const ctx=await browserPage(width),{page,state,browser,errors}=ctx;
  const {draft,grant}=sample(),posts=[],api={empty:false,bad:false,config:{...config},made:null};
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);});
  const history=[{thread_id:chat,title:'此前的现金流问答',kind:'conversation',status:'idle',updated_at:'2026-12-06'},
    {...draft,kind:'research',updated_at:'2026-12-07'}];
  const reply={thread_id:chat,title:history[0].title,harness:'native',personal_project_id:project.id,model:'deepseek-v4-flash',
    sponsorship:draft.sponsorship,messages:[{role:'assistant',content:'上次核对了资本开支。'}],runs:[],events:[],status:'idle'};
  state.extra=url=>{
    const path=url.pathname.slice(8),thread=url.searchParams.get('thread_id');
    if(path==='projects')return {projects:[project],assignments:{[id]:project.id,[chat]:project.id,[fresh]:project.id},pinned:[],revision:1};
    if(path.endsWith('/work'))return {project,records:api.empty?[]:history,items:[],unavailable:0};
    if(path==='research-session-config')return api.config;
    if(path==='personal-funding')return {items:[{project_id:grant.project_id,status:'available',organization_id:grant.organization_id}]};
    if(path.endsWith('workspaces/projects/'+grant.project_id))return {organization_id:grant.organization_id,name:'研究组',organization_name:'机构'};
    if(path==='model-access'){
      const g=structuredClone(grant),saved=thread===fresh?api.made:draft;
      g.selected_model=thread?saved?.sponsorship?.model:null;
      for(const a of g.accounts)a.limits=thread?[{...grant.accounts[0].limits.find(l=>l.scope==='thread'),target_id:thread,
        limit_micros:thread===fresh?saved?.sponsorship?.session_limit_micros??null:grant.accounts[0].limits.find(l=>l.scope==='thread')?.limit_micros}]:[];
      return {items:[g],usage:[]};
    }
    if(path==='research-sessions/'+id)return draft;
    if(path==='research-sessions/'+fresh)return api.made;
    if(path==='conversations/'+chat)return reply;
    if(path==='conversations')return [reply];
    if(path.endsWith("/evidence"))return {checkpoint_id:cp,actions:[],items:[],citations:[],warnings:[],next_offset:null};
  };
  await page.route('**/api/v1/**',async route=>{
    const req=route.request();
    if(req.method()!=='POST')return route.fallback();
    const path=new URL(req.url()).pathname.slice(8),body=req.postDataJSON();posts.push({path,body});
    if(path==='research-sessions'){
      api.made={...draft,...body,thread_id:fresh,research_as_of:body.research_as_of+'T23:59:59Z',
        attachments:body.project_materials?structuredClone(draft.attachments):[]};
      if(api.bad)api.made.attachments[0].digest='f'.repeat(64);
      return route.fulfill({json:{thread_id:fresh,run_id:null}});
    }
    if(path.endsWith('/start')){api.made.is_draft=false;return route.fulfill({json:{run_id:run}});}
    if(path.startsWith('conversations'))return route.fulfill({json:{thread_id:chat}});
    return route.fulfill({status:403,json:{}});
  });
  return {...ctx,api,posts,draft,grant};
}

test('project discovery respects history scope while editing a question',async t=>{
  const {api,page,posts}=await setup(t)
  api.empty=true
  const path='/api/v1/projects/'+project.id+'/workspace'
  let reads=0
  await page.route(origin+path,route=>{
    reads++
    return route.fulfill({json:{items:[{kind:'document',id,title:'Alphabet 预算表',category:'',state:'draft',
      updated_at:'2026-07-08',tags:[],links:[],sources:[],revision:3,brief:'测试',next_check:''}],shared:{}}})
  })
  await page.goto(home)
  const scope=page.locator('.history-scope input').first()
  await scope.check()
  await pick(page,'对话问题').fill('谷歌的预算怎么变了？')
  await page.waitForTimeout(400)
  const panel=page.locator('.research-discovery')
  assert.equal(await panel.count(),0)
  const before=reads
  await scope.uncheck()
  await panel.locator('summary').first().click()
  await panel.getByText(/Alphabet 预算表/).waitFor()
  await pick(page,'对话问题').fill('谷歌明年扩产的预算够不够？')
  await panel.getByText(/资金覆盖/).first().waitFor()
  await pick(page,'对话问题').fill('谷歌的云业务怎么样？')
  await panel.waitFor({state:'detached'})
  await pick(page,'对话问题').fill('谷歌预算够吗？')
  await panel.waitFor({state:'visible'})
  await scope.check()
  assert.equal(await panel.count(),0)
  assert.ok(reads<=before+1)
  assert.equal(posts.length,0)
})

test('blank project can send a priced chat, switch modes without losing input and return to the same project',async t=>{
  const {api,page,posts,grant}=await setup(t);api.empty=true;await page.goto(home);
  await page.getByText(/还没有会话/).waitFor();
  await pick(page,'对话问题').fill(question);
  await pick(page,'本次模型').selectOption(gpt);
  await pick(page,'思维强度').selectOption('high');
  await button(page,'普通研究').click();
  assert.equal(await pick(page,'研究问题').inputValue(),question);
  assert.equal(await button(page,'开始研究').isDisabled(),true);
  await button(page,'通用对话').click();
  await button(page,'发送消息').click();
  await page.waitForURL('**/assistant?thread='+chat);
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.personal_project_id,project.id);
  assert.equal(posts[0].body.message,question);
  assert.equal(posts[0].body.research_as_of,undefined);
  assert.deepEqual(posts[0].body.sponsorship,{project_id:grant.project_id,model:gpt,reasoning_effort:'high'});
  await page.getByText('上次核对了资本开支。').first().waitFor();
  await page.getByRole('navigation',{name:'工作空间导航'}).getByRole('link',{name:'新建会话'}).click();
  assert.equal(await pick(page,'对话问题').inputValue(),'');
});

test('a project question can launch ordinary research directly with the confirmed UTC cutoff',async t=>{
  const {page,posts}=await setup(t);await page.goto(home);
  await button(page,'普通研究').click();await pick(page,'研究问题').fill(question);
  await button(page,'按题目改为 2026-05-08').click();await button(page,'开始研究').click();
  await page.waitForURL('**/session?thread='+fresh+'&view=conversation');
  assert.equal(posts.length,1);assert.equal(posts[0].body.defer_start,false);
  assert.equal(posts[0].body.execution.mode,'normal');assert.equal(posts[0].body.research_as_of,'2026-05-08');
  assert.equal(posts[0].body.personal_project_id,project.id);
});

test('mixed history opens an existing chat or draft, keeps unsent text scoped and sends nothing on navigation',async t=>{
  const {page,posts}=await setup(t);await page.goto(home);
  await pick(page,'对话问题').fill('留在新会话');
  await page.locator('.rd-rail footer').getByText('资料与研究',{exact:true}).click();
  await page.getByRole('link',{name:'全部对话',exact:true}).click();
  await page.getByRole('navigation',{name:'已保存对话'}).getByText('此前的现金流问答').waitFor();
  await page.goBack();
  await pick(page,'搜索项目会话').fill('现金流问答');
  await page.locator('.pt-item').click();
  await page.locator('#assistant-message').fill('留在旧对话');
  await page.locator('.pt-item').filter({hasText:'继续草稿'}).click();
  await button(page,'开始研究').waitFor();
  await page.locator('.pt-item').filter({hasText:'继续对话'}).click();
  assert.equal(await page.locator('#assistant-message').inputValue(),'留在旧对话');
  await page.getByRole('navigation',{name:'工作空间导航'}).getByRole('link',{name:'新建会话'}).click();
  assert.equal(await pick(page,'对话问题').inputValue(),'留在新会话');
  assert.equal(posts.length,0);
});

test('a conflicting saved date requires an explicit decision, reopens all six originals and verifies before separate start',async t=>{
  const {page,posts,draft}=await setup(t);
  await page.goto(study);
  await button(page,'按 2026-05-08 另开草稿').waitFor();
  assert.ok(await button(page,'开始研究').isDisabled());
  assert.equal(await page.getByText(/报告尚未生成/).count(),0);
  await button(page,'按 2026-05-08 另开草稿').click();
  assert.equal(await pick(page,'研究资料截止日').inputValue(),'2026-05-08');
  assert.equal(await pick(page,'研究问题').inputValue(),draft.question);
  await pick(page,'本次模型').selectOption(gpt);await pick(page,'思维强度').selectOption('high');
  await button(page,'另存并核对新草稿').click();
  await page.waitForURL('**/session?thread='+fresh+'&view=graph');
  assert.equal(posts.length,1);
  const body=posts[0].body;
  assert.equal(body.defer_start,true);assert.equal(body.research_as_of,'2026-05-08');
  assert.deepEqual(body.project_materials.document_ids,draft.attachments.map(f=>f.project_origin.document_id));
  assert.equal(body.sponsorship.model,gpt);assert.equal(body.sponsorship.reasoning_effort,'high');
  assert.equal(body.personal_project_id,project.id);
  await page.locator('.pl-files>a').nth(5).waitFor();
  assert.equal(await page.locator('.pl-files>a').count(),6);
  await button(page,'开始研究').click();
  await page.waitForURL('**/session?thread='+fresh+'&view=conversation');
  assert.deepEqual(posts.map(p=>p.path),['research-sessions','research-sessions/'+fresh+'/start']);
});

test('a changed digest prevents start even after reopening the new draft in this tab',async t=>{
  const {page,api,posts}=await setup(t);api.bad=true;await page.goto(study);
  await button(page,'按 2026-05-08 另开草稿').click();await button(page,'另存并核对新草稿').click();
  await page.getByText('打开已创建的记录').click();
  await page.reload();await page.getByText(/资料数量、版本或附件内容/).waitFor();
  assert.ok(await button(page,'开始研究').isDisabled());assert.equal(posts.length,1);
});

test('a private upload needs an explicit decision and switching currencies cannot silently remove a limit',async t=>{
  const {page,grant,draft,posts}=await setup(t,390);
  grant.accounts[0].limits.find(l=>l.scope==='thread').limit_micros=5000000;
  delete draft.attachments[0].project_origin;
  await page.goto(study);await button(page,'改题目、模型或日期').click();
  await button(page,'按题目改为 2026-05-08').click();
  assert.ok(await button(page,'另存并核对新草稿').isDisabled());
  await page.getByLabel(/确认只用/).check();
  await pick(page,'本次模型').selectOption(gpt);
  assert.ok(await button(page,'另存并核对新草稿').isDisabled());
  await page.getByLabel(/确认新会话/).check();
  assert.ok(await button(page,'另存并核对新草稿').isEnabled());
  assert.ok(await page.locator('.pl-scroll').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  assert.equal(posts.length,0);
});

test('creating an empty project lands on the composer and binds its actual new ID',async t=>{
  const {page,state,posts}=await setup(t);
  let index={projects:[],assignments:{},pinned:[],revision:1};
  const old=state.extra;
  state.extra=url=>url.pathname==='/api/v1/projects'?index:url.pathname.endsWith('/work')?
    {project:index.projects[0],records:[],items:[],unavailable:0}:old(url);
  await page.route('**/api/v1/projects',route=>{
    if(route.request().method()!=='PUT')return route.fallback();
    index={...route.request().postDataJSON(),revision:2};
    return route.fulfill({json:index});
  });
  await page.goto(origin+'/workspace/projects');
  await button(page,'新建项目').click();
  await page.getByLabel('项目名称',{exact:true}).fill('新项目测试');
  await button(page,'创建项目').click();
  await pick(page,'对话问题').fill('先看看现金流');
  await button(page,'发送消息').click();
  await page.waitForURL('**/assistant?thread='+chat);
  assert.equal(posts[0].body.personal_project_id,index.projects[0].id);
});

test('continue chat sends only to the existing conversation',async t=>{
  const {page,posts}=await setup(t);
  await page.goto(study);
  await page.locator('.pt-item').filter({hasText:'继续对话'}).click();
  await page.locator('#assistant-message').fill('那自由现金流呢？');
  await button(page,'发送').click();
  await page.waitForFunction(()=>document.querySelector('#assistant-message')?.value==='');
  assert.equal(posts.length,1);
  assert.equal(posts[0].path,'conversations/'+chat+'/messages');
  assert.equal(posts[0].body.sponsorship,undefined);
});

test('small screen history is reachable from the top and returns without losing the unsent file or question',async t=>{
  const {page,posts}=await setup(t,390);
  await page.goto(home);
  await pick(page,'对话问题').fill('留在项目中');
  await page.locator('.pl-upload input').setInputFiles({name:'example.txt',mimeType:'text/plain',buffer:Buffer.from('demo')});
  await button(page,'查看项目历史 ↓').click();
  await page.locator('.pt-item').filter({hasText:'继续草稿'}).click();
  await page.locator('header a.pl-mobile').click();
  assert.equal(await pick(page,'对话问题').inputValue(),'留在项目中');
  await button(page,'移除 example.txt').waitFor();
  assert.equal(posts.length,0);
});

test('removing a snapshot requires acknowledgement and restoring it retains its original digest',async t=>{
  const {page,posts,draft,state}=await setup(t);
  const old=state.extra;
  const first=draft.attachments[0];
  state.extra=url=>url.pathname.endsWith('/documents')?{items:[{document_id:first.project_origin.document_id,name:first.name,access_status:'active'}],next_offset:null}:old(url);
  await page.goto(study.replace('view=graph','view=report'));
  await button(page,'按 2026-05-08 另开草稿').click();
  await button(page,'移除 '+first.name).click();
  assert.ok(await button(page,'另存并核对新草稿').isDisabled());
  await button(page,'添加资料或复用研究').click();
  await page.getByRole('dialog').getByRole('button',{name:/项目资料/}).click();
  await page.locator('.pl-docs').getByRole('checkbox').check();
  await button(page,'另存并核对新草稿').click();
  await page.locator('.pl-files>a').nth(5).waitFor();
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.project_materials.document_ids.length,6);
});
