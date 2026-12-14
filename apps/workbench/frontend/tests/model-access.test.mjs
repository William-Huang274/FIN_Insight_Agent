async function openCosts(page){
  await page.locator('.rt-settings[data-existing="true"], .rs-flow-settings, .pl-cost').first().waitFor({state:'attached'});
  const panel=page.locator('.rt-settings, .rs-flow-settings').first();
  if(await panel.count()&&!await panel.evaluate(el=>el.open)){
    if(await panel.evaluate(el=>el.matches('.rt-settings'))){
      await page.getByRole('button',{name:'添加资料或复用研究'}).click();
      await page.getByRole('dialog').getByRole('button',{name:'会话设置与费用'}).click();
    }else await panel.locator(':scope > summary').click();
  }
}
import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';

const desk='/workspace/session?view=models',study='/workspace/session?view=new',chat='/workspace/assistant';
const question='收入与经营现金流的变化能否互相解释？';
const button=(where,name)=>where.getByRole('button',{name,exact:true});
const link=(where,name)=>where.getByRole('link',{name,exact:true});
const limit=(scope,target_id,label,editable=true)=>({scope,target_id,label,editable,limit_micros:null,
  used_micros:125001,held_micros:0,available_micros:9874999,revision:3});
function sample(){
  const supported={listed:true,executable:true,authorized:true,enabled:true,purposes:['research','conversation'],reason:''};
  const provider={id:'deepseek',auth:'api_key',status:'ok',checked_at:'2026-01-02T00:00:00Z',balance_status:'ok',
    balances:[{currency:'CNY',total:'31.000001',topped_up:'30.00',granted:'1.000001'}],
    models:[{...supported,id:'deepseek-flash',reservation_micros:1200000},{...supported,id:'deepseek-v4-pro',reservation_micros:2600000}]};
  const grant={organization_id:'org',project_id:cp,pool_id:'shared',currency:'CNY',can_manage:true,default_revision:2,
    authorized_micros:10000000,used_micros:125001,held_micros:0,available_micros:9874999,unattributed_micros:100000,
    default_model:'deepseek-flash',selected_model:'deepseek-v4-pro',
    providers:[provider,{id:'openai',auth:'api_key',status:'denied',reason:'凭据过期',balance_status:'unsupported',balances:[],models:[]},
      {id:'subscription-example',auth:'subscription',status:'ok',balance_status:'private',balances:[],models:[],
        windows:[{label:'周额度',remaining_percent:0,resets_at:'2026-01-09T00:00:00Z'}]}],
    limits:[limit('pool','shared','研究费用'),limit('member','exact-target','研究成员'),limit('thread',id,'本会话')]};
  return {items:[grant,{...structuredClone(grant),project_id:run}],usage:[
    {pool_id:'shared',currency:'CNY',model:'deepseek-v4-pro',calls:2,used_micros:25001,held_micros:0},
    {pool_id:'other',currency:'USD',model:'unrelated-model',calls:4,used_micros:900000,held_micros:0}]};
}
async function setup(t,width){
  const f=await browserPage(width),{page,state,errors,writes,browser}=f;
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);});
  const data=sample(),g=data.items[0],events=[],posts=[];
  const api={data,identity:{authenticated:true,mode:'local'},status:200,conflict:false};
  state.extra=url=>{
    const p=url.pathname;
    if(p==='/auth/status')return api.identity;
    if(p.endsWith('/personal-funding'))return {items:[{project_id:cp,organization_id:'org',status:api.oldStatus||'available',currency:'CNY',
      available_micros:g.available_micros,reservation_micros:1200000,message:'原费用说明'}]};
    if(p.includes('/workspaces/projects/'))return {organization_id:'org',organization_name:'示例组织',name:p.endsWith(cp)?'公司跟踪':'行业研究'};
    if(api.personal&&(p.endsWith('/personal-research-key')||p.endsWith('/research-session-config')))return {
      fresh_research_enabled:true,personal_key_configured:true,personal_budget:{conversation:{status:'available'},research:{status:'available'}}};
    if(p.endsWith('/personal-research-key')||p.endsWith('/research-session-config'))return {fresh_research_enabled:true,
      personal_key_required:true,personal_budget:{conversation:{status:'unbound'},research:{status:'unbound'}}};
    if(p.endsWith('/working-notes'))return {items:[],notes:[]};
  };
  await page.route('**/api/v1/**',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    if(url.origin!==origin)return route.abort();
    const method=req.method();
    if(p.startsWith('/api/v1/model-access')){
      const thread=url.searchParams.get('thread_id'),body=req.postDataJSON(),guard=req.headers()['x-workbench-request'];
      events.push({method,p,thread,body,guard});
      if(api.delay)await api.delay;
      if(api.status!==200)return route.fulfill({status:api.status,json:{}});
      if(method==='PUT'){
        if(api.conflict){api.conflict=false;g.limits[1].revision++;return route.fulfill({status:409,json:{}});}
        if(p.endsWith('/default')){g.default_model=body.model||'deepseek-flash';g.default_reasoning_effort=body.reasoning_effort||'default';g.default_revision++;}
        else{const row=(g.accounts?.find(a=>a.provider===body.provider)?.limits??g.limits).find(x=>x.target_id===body.target_id);row.limit_micros=body.limit_micros;row.revision++;
          row.available_micros=body.limit_micros===0?0:g.available_micros;}
        return route.fulfill({json:{ok:true}});
      }
      const out=structuredClone(api.data);
      if(thread)out.items=out.items.filter(x=>x.project_id===cp);
      else for(const item of out.items)item.limits=item.limits.filter(x=>x.scope!=='thread');
      return route.fulfill({json:out});
    }
    if(method==='POST'&&(p.endsWith('/messages')||p.endsWith('/actions'))){
      posts.push({p,body:req.postDataJSON()});return route.fulfill({json:{thread_id:id,run_id:run}});
    }
    if(method==='POST'&&/^\/api\/v1\/(conversations(\/drafts)?|research-sessions)$/.test(p)){
      const body=req.postDataJSON();posts.push({p,body});
      if(body.sponsorship){g.selected_model=body.sponsorship.model;g.selected_reasoning_effort=body.sponsorship.reasoning_effort;}
      const record={thread_id:id,reasoning_effort:body.reasoning_effort,sponsorship:body.sponsorship,title:'测试会话',messages:[],runs:[],events:[],status:'idle',
        is_draft:!!body.defer_start,question:body.question,activity_events:[],model_events:[]};
      state.study=state.chat=record;
      return route.fulfill({json:record});
    }
    return route.fallback();
  });
  return {...f,g,api,events,posts};
}

test('a temporary thread budget outage recovers automatically without reloading or sending the draft',async t=>{
  const {page,api,state,g,events,posts}=await setup(t);
  const {main}=dual(g,api);
  g.selected_model=main.id;
  state.chat={thread_id:id,title:'断线恢复',sponsorship:{project_id:cp,model:main.id},messages:[],events:[],runs:[]};
  await page.goto(origin+chat+'?thread='+id);
  const input=page.getByLabel('发送消息'),send=button(page,'发送');
  await input.fill(question);
  await page.waitForTimeout(850);
  api.status=503;
  await page.evaluate(()=>{window.keepEditor=document.querySelector('textarea:focus');window.dispatchEvent(new Event('finsight-identity-restored'));});
  const retry=button(page,'重新核对额度').first();
  await retry.waitFor();
  assert.ok(await send.isDisabled());
  const n=events.filter(e=>e.thread===id).length;
  api.status=200;
  await retry.waitFor({state:'detached',timeout:12000});
  assert.ok(events.filter(e=>e.thread===id).length>n);
  assert.ok(await input.evaluate(el=>window.keepEditor===el));
  assert.equal(await input.inputValue(),question);
  assert.ok(await send.isEnabled());
  assert.ok(events.every(e=>e.method==='GET'));
  assert.equal(posts.length,0);
});

test('assistant waits for one authorized detail after the project send and keeps the question visible',async t=>{
  const {page,state,posts}=await setup(t);
  const project={id:run,name:'云厂商对比',archived:false},root='/api/v1/projects/'+run;
  const before=state.extra;
  let release,confirm,reads=0;
  const ready=new Promise(res=>{release=res}),accepted=new Promise(res=>{confirm=res});
  state.extra=async u=>{
    if(u.pathname==='/api/v1/projects')return {projects:[project],assignments:posts.length?{[id]:run}:{},pinned:[run],revision:posts.length+1};
    if(u.pathname===root+'/work')return {project,revision:1,items:[],records:[],goals:[],topics:[],focus:[],counts:{},events:[],view:u.searchParams.get('view'),total:0,snapshot:'s',next_offset:null};
    if(u.pathname===root+'/work/desk')return {models:[],questions:[],relations:[],documents:[],suggestions:[],unavailable:[],corrections:[],archived:[]};
    if(u.pathname===root+'/workspace')return {items:[],shared:{},bytes:0,capacity:1000000};
    if(u.pathname===root+'/workspace/materials')return {items:[],folders:[],filing:0};
    if(u.pathname==='/api/v1/conversations/'+id&&u.searchParams.get('view')==='latest'){
      reads++;confirm();
      await ready;
      return {...state.chat,personal_project_id:run,messages:[{role:'user',content:question,id:'q1'}],status:'idle'};
    }
    return before(u);
  };
  await page.goto(origin+'/workspace/projects?project='+run+'&view=studio');
  await button(page,'AI 助手').click({timeout:6000});
  const side=page.getByRole('complementary',{name:'研究助手'});
  await side.getByLabel('本次模型',{exact:true}).waitFor({timeout:5000});
  await side.getByLabel('本会话上限',{exact:true}).fill('3.110009');
  const field=side.getByLabel('发送消息',{exact:true});
  await field.fill(question);
  try{
    await button(side,'发送').click({timeout:6000});
    await side.getByText('问题已提交，正在同步研究进度。').waitFor({timeout:6000});
    await accepted;
    assert.match(await side.locator('.chat-readback').innerText(),/收入与经营现金流/);
    await field.fill('下一步再看回款');
    assert.ok(await button(side,'发送').isDisabled());
    await button(side,'收起助手，继续后台任务').click();
    await button(page,'AI 助手').click();
    assert.equal(await field.inputValue(),'下一步再看回款');
  }finally{release()}
  await side.locator('.chat-readback').waitFor({state:'hidden',timeout:5500});
  await side.getByText(question,{exact:true}).first().waitFor({timeout:5500});
  assert.equal(reads,1);
  assert.equal(posts.length,1);
  assert.equal(await field.inputValue(),'下一步再看回款');
});

test('research can recheck in place after a denied read without treating it as an outage',async t=>{
  const {page,api,state,g,events,posts}=await setup(t);
  g.providers[0].models[1].id=g.selected_model='deepseek-v4-pro';
  state.study={thread_id:id,title:'原有研究',sponsorship:{project_id:cp,model:g.selected_model},can_respond:true,
    question,status:'idle',phase:'human_review',runs:[],activity_events:[],model_events:[],conversation:[]};
  await page.goto(origin+'/workspace/session?view=conversation&thread='+id);
  const input=page.getByLabel('问题或修订意见');
  await input.fill(question);
  await page.waitForTimeout(850);
  api.status=403;
  await page.evaluate(()=>window.dispatchEvent(new Event('finsight-identity-restored')));
  const retry=button(page,'重新核对额度').first();
  await retry.waitFor();
  await page.getByText(/无权查看此范围/).first().waitFor();
  const n=events.length;
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.waitForTimeout(3300);
  assert.equal(events.length,n);
  api.status=200;
  await retry.click();
  await retry.waitFor({state:'detached'});
  assert.equal(await input.inputValue(),question);
  assert.ok(await button(page,'发送').isEnabled());
  assert.ok(events.every(e=>e.method==='GET'));
  assert.equal(posts.length,0);
});

test('a failed explicit provider refresh recovers on reconnect with GET only, coalescing focus events',async t=>{
  const {page,api,events,posts}=await setup(t);
  await page.goto(origin+desk);
  await page.getByText('凭据过期').waitFor();
  api.status=502;
  await button(page,'同步模型与额度').click();
  await button(page,'重新核对额度').waitFor();
  const n=events.length;
  api.status=200;
  await page.evaluate(()=>{for(const e of ['online','focus','focus'])window.dispatchEvent(new Event(e));});
  await page.getByText('凭据过期').waitFor();
  assert.equal(events.length,n+1);
  assert.equal(events.at(-1).method,'GET');
  assert.equal(events.filter(e=>e.method==='POST').length,1);
  assert.equal(posts.length,0);
});

test('a stalled directory read times out and can be recovered without waiting for the old response',async t=>{
  const {page,api,events}=await setup(t);
  await page.addInitScript(()=>{
    const delay=window.setTimeout.bind(window);
    window.setTimeout=(fn,ms,...args)=>delay(fn,ms===45000?400:ms,...args);
  });
  let release;
  api.delay=new Promise(r=>{release=r;});
  try{
    await page.goto(origin+desk);
    await page.getByText(/核对模型和额度超时/).waitFor();
    api.delay=undefined;
    await button(page,'重新核对额度').click();
    await page.getByText('凭据过期').waitFor();
    assert.ok(events.every(e=>e.method==='GET'));
  }finally{release();}
});

test('login stays responsive, sync is read-only, scopes, balances and unknown permissions are distinct',async t=>{
  const {page,api,events,posts}=await setup(t);
  let release;api.delay=new Promise(r=>{release=r;});
  await page.goto(origin+desk);
  await page.getByRole('heading',{name:'模型与额度',exact:true}).waitFor();
  release();
  await page.getByText('凭据过期').waitFor();
  assert.equal(events.length,1);
  assert.equal(events[0].method,'GET');
  const text=await page.locator('.ma-body').innerText();
  for(const pattern of [/2 个项目共用/,/¥9\.874999/,/CNY 31\.000001/,/余额未知/,/剩余 0%/])assert.match(text,pattern);
  await page.getByLabel('筛选目录').selectOption('enabled');
  assert.equal(await page.locator('.ma-provider tbody tr').count(),2);
  await button(page,'同步模型与额度').click();
  await page.waitForFunction(()=>!document.querySelector('.ma-heading button').disabled);
  const refresh=events.filter(x=>x.method==='POST');
  assert.equal(refresh.length,1);assert.equal(refresh[0].guard,'1');assert.ok(refresh[0].p.endsWith('/refresh'));
  await button(page,'用量记录').click();
  assert.match(await page.locator('.ma-section').innerText(),/¥0\.025001/);
  assert.doesNotMatch(await page.locator('.ma-section').innerText(),/unrelated-model/);
  assert.equal(posts.length,0);
});

test('a provider outage permits the confirmed default draft but never a direct send',async t=>{
  const {page,api,g,posts}=await setup(t);
  api.data.partial=true;
  Object.assign(g.providers[0],{status:'unavailable',models:[]});
  await page.goto(origin+chat);
  await page.getByLabel('发送消息').fill(question);
  await page.getByText(/只.*存稿/).first().waitFor();
  assert.ok(await button(page,'发送').isDisabled());
  await button(page,'创建空对话').click();await page.waitForURL(/thread=/);
  assert.deepEqual(posts[0].body.sponsorship,{project_id:cp,model:'deepseek-flash'});
});

test('a known shared balance is shown once in the rail and a partial response is identified',async t=>{
  const {page,api}=await setup(t);
  await page.goto(origin+desk);
  const hint=link(page,'模型与额度').locator('.ma-nav-amount');
  await page.getByText('本人可用 ¥9.874999',{exact:true}).waitFor();
  assert.match(await hint.innerText(),/9\.874999/);
  api.data.partial=true;
  await button(page,'同步模型与额度').click();
  await page.getByText(/部分项目或个人通道未能核对/).waitFor();
  await page.getByText('部分已同步',{exact:true}).waitFor();
});

test('account identity replacement clears prior balances and permits personal-only read-only directory',async t=>{
  const {page,api,g,events}=await setup(t);
  await page.goto(origin+desk);await page.getByText('凭据过期').waitFor();
  const provider=structuredClone(g.providers[0]);provider.balances=[{currency:'USD',total:'0.00'}];
  api.identity={authenticated:true,mode:'oidc_product',owner:'another',display_name:'另一位'};
  api.data={items:[],personal_providers:[provider],usage:[]};
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await page.getByText(/USD 0.00/).waitFor();
  assert.equal(await page.getByText('凭据过期').count(),0);
  assert.equal(await page.getByText('调整限额').count(),0);
  assert.equal(events.filter(x=>x.method!=='GET').length,0);
});

for(const [action,path,endpoint] of [['开始研究',study,'research-sessions'],['发送',chat,'conversations'],
  ['创建空对话',chat,'conversations/drafts'],['存草稿',study,'research-sessions']]){
  test('new sponsored session binds the exact model and cap once · '+action,async t=>{
    const {page,posts,g,events}=await setup(t);
    const draft=['创建空对话','存草稿'].includes(action);
    if(draft){g.available_micros=0;for(const m of g.providers[0].models)m.enabled=false;}
    await page.goto(origin+path);
    const picker=page.getByLabel('本次模型',{exact:true}),amount=page.getByLabel('本会话上限',{exact:true});
    await picker.waitFor();
    assert.equal(await picker.locator('option').count(),3);
    await picker.selectOption('deepseek-v4-pro');
    const input=path===study?page.locator('#new-research-question'):page.getByLabel('发送消息');
    await input.fill(question);
    const send=button(page,path===study?'开始研究':'发送');
    await amount.fill('0.0000001');
    assert.ok(await button(page,action).isDisabled());
    await amount.fill('1.9');assert.ok(await send.isDisabled());
    await amount.fill('0');assert.ok(await send.isDisabled());
    if(!draft)await amount.fill('3.110009');
    await button(page,action).click();await page.waitForURL(/thread=/);
    assert.equal(posts.length,1);
    assert.equal(posts[0].p,'/api/v1/'+endpoint);
    assert.deepEqual(posts[0].body.sponsorship,{project_id:cp,model:'deepseek-v4-pro',session_limit_micros:draft?0:3110009});
  await openCosts(page);
    await link(page,'本会话限额').waitFor();
    assert.equal(await picker.count(),0);
    await link(page,'查看用量').click();
    await page.getByRole('heading',{name:'本会话用量'}).waitFor();
    assert.ok(events.some(x=>x.thread===id));
    assert.match(await page.locator('.ma-dialog').innerText(),/本会话固定模型 · DeepSeek V4 Pro/);
    assert.equal(await button(page,'保存默认模型').count(),0);
    assert.equal(events.filter(x=>x.method!=='GET').length,0);
  });
}

test('changing a default keeps the open question, attachment, model and cap and only affects a fresh form',async t=>{
  const {page,events,posts}=await setup(t);
  await page.goto(origin+chat);
  await page.getByLabel('发送消息').fill(question);
  await page.getByLabel('添加对话资料').setInputFiles({name:'draft.txt',mimeType:'text/plain',buffer:Buffer.from('sample')});
  await page.getByRole('button',{name:/draft.txt/}).waitFor();
  await page.getByLabel('本会话上限',{exact:true}).fill('4.1');
  await link(page,'全部模型与额度').click();
  const dialog=page.getByRole('dialog',{name:'模型与额度'});
  await dialog.locator('.ma-default select').selectOption('deepseek-v4-pro');
  await button(dialog,'保存默认模型').click();
  await dialog.getByText(/已保存。当前数值/).waitFor();
  const writes=events.filter(x=>x.method==='PUT');
  assert.equal(writes.length,1);assert.equal(writes[0].guard,'1');
  assert.deepEqual(writes[0].body,{project_id:cp,model:'deepseek-v4-pro',revision:2});
  await page.keyboard.press('Escape');
  assert.equal(await page.getByLabel('发送消息').inputValue(),question);
  assert.equal(await page.getByLabel('本次模型',{exact:true}).inputValue(),'deepseek-flash');
  assert.equal(await page.getByLabel('本会话上限',{exact:true}).inputValue(),'4.1');
  await page.getByRole('button',{name:/draft.txt/}).waitFor();
  await page.goto(origin+study);
  assert.equal(await page.getByLabel('本次模型',{exact:true}).inputValue(),'deepseek-v4-pro');
  assert.equal(posts.length,0);
});

test('admin changes use exact target, integer millionths, zero, null, revision and conflict without replay',async t=>{
  const {page,api,events}=await setup(t);
  await page.goto(origin+desk);
  await button(page,'额度分配').click();
  const row=page.locator('.ma-limit').filter({hasText:'exact-target'});
  async function save(raw){
    await button(row,'调整限额').click();
    if(raw===null)await row.getByLabel('取消这一层额外上限').check();
    else await row.getByLabel(/累计上限（/).fill(raw);
    await button(row,'核对修改').click();
    await button(row,'确认修改限额').click();
    await row.locator('.ma-editor').waitFor({state:'hidden'});
  }
  await save('0');await row.getByText('已暂停').waitFor();
  await save(null);await row.getByText('未另设上限').waitFor();
  api.conflict=true;await save('3.000001');
  await page.getByText(/没有自动重试/).waitFor();
  const edits=events.filter(x=>x.method==='PUT');
  assert.deepEqual(edits.map(x=>x.body),[0,null,3000001].map((limit_micros,i)=>({
    project_id:cp,scope:'member',target_id:'exact-target',limit_micros,revision:3+i,
  })));
  assert.ok(edits.every(x=>x.guard==='1'&&x.p.endsWith('/limit')));
});

test('a member can change this session cap, without admin controls or starting the saved session',async t=>{
  const {page,g,events,state,posts}=await setup(t);
  g.can_manage=false;
  state.chat={thread_id:id,title:'已保存',sponsorship:{project_id:cp,model:'deepseek-v4-pro'},messages:[],events:[],runs:[]};
  await page.goto(origin+chat+'?thread='+id);
  await page.getByLabel('发送消息').fill(question);
  await openCosts(page);
  await link(page,'本会话限额').click();
  await page.getByLabel('筛选限额范围').selectOption('all');
  assert.equal(await button(page,'调整限额').count(),1);
  await button(page,'调整限额').click();
  await page.getByLabel(/累计上限（/).fill('0');
  await button(page,'核对修改').click();await button(page,'确认修改限额').click();
  await page.getByText('已暂停',{exact:true}).waitFor();
  await button(page,'关闭模型与额度').click();
  await page.getByText(/已用尽、预留中或已暂停/).waitFor();
  assert.ok(await button(page,'发送').isDisabled());
  assert.deepEqual(events.filter(x=>x.method==='PUT').map(x=>x.body),[
    {project_id:cp,scope:'thread',target_id:id,limit_micros:0,revision:3}]);
  assert.equal(posts.length,0);
});

test('failed refresh and lost authorization never convert an edited draft to another paid model or personal billing',async t=>{
  const {page,g,api,posts}=await setup(t);
  await page.goto(origin+study);
  await page.locator('#new-research-question').fill(question);
  await page.getByLabel('本次模型',{exact:true}).selectOption('deepseek-v4-pro');
  await link(page,'全部模型与额度').click();
  g.providers[0].models[1].authorized=false;
  await button(page,'同步模型与额度').click();
  await page.locator('.ma-dialog .ma-provider').first().getByText('尚未授权',{exact:true}).first().waitFor();
  await page.keyboard.press('Escape');
  await page.getByText(/先前选择的模型/).waitFor();
  assert.ok(await button(page,'开始研究').isDisabled());
  assert.equal(await page.getByLabel('费用来源').inputValue(),cp);
  await link(page,'全部模型与额度').click();
  api.status=503;
  await button(page,'同步模型与额度').click();
  await page.locator('.ma-dialog').getByText(/暂时无法同步模型和额度/).waitFor();
  await page.keyboard.press('Escape');
  assert.ok(await button(page,'开始研究').isDisabled());
  assert.equal(await page.locator('#new-research-question').inputValue(),question);
  assert.equal(posts.length,0);
});

test('mobile directory and limit editor fit without horizontal overflow',async t=>{
  const {page}=await setup(t,390);
  await page.goto(origin+desk);await page.getByText('凭据过期').waitFor();
  const fits=()=>page.locator('.ma-page,.ma-body,.ma-table-wrap,.ma-editor').evaluateAll(nodes=>nodes.every(n=>n.scrollWidth<=n.clientWidth+1));
  assert.ok(await fits());
  await button(page,'额度分配').click();
  await button(page,'调整限额').first().click();
  assert.ok(await fits());
});

test('an existing sponsored research follow-up delegates model selection to the fixed session',async t=>{
  const {page,state,g,posts}=await setup(t);
  g.providers[0].models[1].id=g.selected_model='deepseek-v4-pro';
  state.study={thread_id:id,title:'已有研究',sponsorship:{project_id:cp,model:g.selected_model},can_respond:true,
    question,status:'idle',phase:'human_review',runs:[],activity_events:[],model_events:[],conversation:[]};
  await page.goto(origin+'/workspace/session?view=conversation&thread='+id);
  await page.getByLabel('问题或修订意见').fill(question);
  const submitted=page.waitForRequest(r=>r.url().endsWith('/actions'));
  await button(page,'发送').click();
  await submitted;
  assert.match(page.url(),/view=conversation/);
  assert.equal(posts.length,1);
  assert.ok(posts[0].p.endsWith('/actions'));
  assert.equal(posts[0].body.execution.mode,'normal');
  assert.equal(posts[0].body.execution.model,'default');
  assert.equal(posts[0].body.sponsorship,undefined);
});

test('an existing sponsored Pro chat preserves its model and never resubmits funding',async t=>{
  const {page,state,g,posts}=await setup(t);
  g.providers[0].models[1].id=g.selected_model='deepseek-v4-pro';
  state.chat={thread_id:id,title:'已有对话',sponsorship:{project_id:cp,model:g.selected_model},messages:[],events:[],runs:[]};
  await page.goto(origin+chat+'?thread='+id);
  await page.getByLabel('发送消息').fill(question);
  const sent=page.waitForRequest(r=>r.url().endsWith('/messages'));
  await button(page,'发送').click();
  const body=(await sent).postDataJSON();
  assert.equal(body.model,'deepseek-v4-pro');
  assert.equal(body.sponsorship,undefined);
  assert.equal(posts.length,1);
});

test('a configured personal directory narrows the supported choices and preserves the legacy Flash wire value',async t=>{
  const {page,g,api,posts}=await setup(t);
  api.personal=true;
  g.providers[0].models.pop();
  api.data={items:[],personal_providers:[g.providers[0]],usage:[]};
  await page.goto(origin+chat+'?sponsor=personal');
  await page.getByText(/个人目录已列出当前模型/).waitFor();
  const options=page.locator('.fs-assistant-controls option[value^=deepseek]');
  assert.deepEqual(await options.evaluateAll(rows=>rows.map(r=>[r.value,r.disabled])),[['deepseek-v4-flash',false],['deepseek-v4-pro',true]]);
  await page.getByLabel('发送消息').fill(question);await button(page,'发送').click();await page.waitForURL(/thread=/);
  assert.equal(posts[0].body.model,'deepseek-v4-flash');
  assert.equal(posts[0].body.sponsorship,undefined);
});

test('the navigation overlay leaves research text, attachments and limits intact, including after an invalid high cap',async t=>{
  const {page,posts}=await setup(t);
  await page.goto(origin+study);
  await page.locator('#new-research-question').fill(question);
  await page.getByLabel('上传本次资料').setInputFiles({name:'research.txt',mimeType:'text/plain',buffer:Buffer.from('example')});
  await page.getByLabel('本会话上限',{exact:true}).fill('10.000001');
  assert.ok(await button(page,'存草稿').isDisabled());
  await link(page,'模型与额度').click();
  await button(page,'关闭模型与额度').click();
  assert.equal(await page.locator('#new-research-question').inputValue(),question);
  assert.equal(await page.getByLabel('本会话上限',{exact:true}).inputValue(),'10.000001');
  await button(page,'移除 research.txt').waitFor();
  await page.getByLabel('本会话上限',{exact:true}).fill('10');
  assert.ok(await button(page,'存草稿').isEnabled());
  assert.equal(posts.length,0);
});

// Both projects use one pool per provider. Flat grant fields deliberately
// remain CNY even when testing an OpenAI choice.
function dual(g,api){
  const {pool_id,currency,can_manage,limits,authorized_micros,used_micros,held_micros,available_micros,unattributed_micros}=g;
  const cny={provider:'deepseek',funded:true,pool_id,currency,can_manage,limits,authorized_micros,used_micros,held_micros,available_micros,unattributed_micros};
  const usd={...cny,provider:'openai',pool_id:'usd-pool',currency:'USD',available_micros:7654321,
    limits:[limit('pool','usd-pool','美元共用'),limit('member','usd-member','美元成员'),limit('thread',id,'本会话')]};
  g.accounts=[cny,usd];
  const ds=g.providers[0].models;
  for(const m of ds)Object.assign(m,{primary:true,funded:true,can_draft:true,currency:'CNY',reasoning_efforts:['none','low','high','max'],default_reasoning_effort:'default'});
  const main={...ds[0],id:'gpt-6.2-astra',currency:'USD',reasoning_efforts:['low','medium','high','xhigh','max'],
    default_reasoning_effort:'medium',reservation_dynamic:true,reservation_micros:83010};
  Object.assign(g.providers[1],{status:'ok',reason:'',models:[main,{...main,id:'gpt-6.1-terra',reasoning_efforts:['none',...main.reasoning_efforts]},
    ...['gpt-5','gpt-image-1','gpt-6.2-astra-2026-10-01','gpt-6-codex','gpt-6-mini'].map(id=>({...main,id,primary:false}))]});
  g.default_reasoning_effort='high';
  api.data.items[1]=structuredClone({...g,project_id:run});
  api.data.usage.push({pool_id:usd.pool_id,currency:'USD',model:main.id,calls:1,used_micros:320003,held_micros:0},
    {pool_id:usd.pool_id,currency:'CNY',model:'wrong-currency',calls:1,used_micros:300000,held_micros:0});
  return {cny,usd,main};
}
const values=select=>select.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value));
const current=page=>page.getByLabel('本次模型',{exact:true});
const strength=page=>page.getByLabel('思维强度',{exact:true});
const capInput=page=>page.getByLabel('本会话上限',{exact:true});
const ready=page=>current(page).waitFor();

for(const path of [chat,study])test('primary choices, provider-specific caps and fixed effort · '+path,async t=>{
  const {page,g,api,posts}=await setup(t);
  const {main,cny}=dual(g,api);
  cny.available_micros=0;api.oldStatus='insufficient';
  await page.goto(origin+path);await ready(page);
  const pick=current(page),effort=strength(page),cap=capInput(page);
  assert.deepEqual(await values(pick),['','deepseek-flash','deepseek-v4-pro',main.id,'gpt-6.1-terra']);
  assert.deepEqual(await values(effort),['default','none','low','high','max']);
  assert.equal(await effort.inputValue(),'high');
  await cap.fill('0');
  await pick.selectOption(main.id);
  assert.equal(await effort.inputValue(),'default');
  assert.deepEqual(await values(effort),['default','low','medium','high','xhigh','max']);
  assert.equal(await cap.inputValue(),'');
  await cap.fill('1.000001');
  await pick.selectOption('gpt-6.1-terra');
  await effort.selectOption('none');
  await pick.selectOption('deepseek-v4-pro');
  assert.equal(await cap.inputValue(),'0');
  await pick.selectOption(main.id);
  assert.equal(await cap.inputValue(),'1.000001');
  await effort.selectOption('xhigh');
  const panel=await page.locator('.ma-choice').innerText();
  assert.match(panel,/US\$7\.654321/);assert.match(panel,/最低预留 US\$0\.08301/);assert.doesNotMatch(panel,/¥/);
  await (path===chat?page.getByLabel('发送消息'):page.locator('#new-research-question')).fill(question);
  await button(page,path===chat?'发送':'开始研究').click();
  await page.waitForURL(/thread=/);
  assert.equal(posts.length,1);
  const body=posts[0].body;
  assert.deepEqual(body.sponsorship,{project_id:cp,model:main.id,session_limit_micros:1000001,reasoning_effort:'xhigh'});
  assert.equal(body.reasoning_effort,undefined);
  if(path===study)assert.equal(body.execution.model,'default');
  await openCosts(page);
  await page.locator('.sp-record').getByText(/GPT 6.2 Astra · 思维强度 很高/).waitFor();
  assert.equal(await strength(page).count(),0);
  await link(page,'查看用量').click();
  await page.getByText('US$0.320003').waitFor();
  assert.doesNotMatch(await page.locator('.ma-dialog').innerText(),/wrong-currency|¥/);
});

test('an unfunded dollar model can only make a draft and has no dollar cap or default',async t=>{
  const {page,g,api,posts}=await setup(t,390);
  const {usd,main}=dual(g,api);
  Object.assign(usd,{funded:false,pool_id:'',limits:[],available_micros:0,can_manage:false});
  for(const m of g.providers[1].models)Object.assign(m,{funded:false,authorized:false,enabled:false});
  await page.goto(origin+study);await ready(page);
  await current(page).selectOption(main.id);
  await strength(page).selectOption('max');
  await page.locator('#new-research-question').fill(question);
  assert.equal(await capInput(page).count(),0);
  assert.ok(await button(page,'开始研究').isDisabled());
  assert.ok(await button(page,'存草稿').isEnabled());
  assert.ok(await page.locator('.ma-choice').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  await link(page,'全部模型与额度').click();
  const dialog=page.locator('.ma-dialog');
  assert.ok(!(await values(dialog.getByLabel('我的默认模型'))).includes(main.id));
  await button(dialog,'额度分配').click();
  assert.equal(await dialog.locator('.ma-editor,.ma-limit').count(),0);
  await button(page,'关闭模型与额度').click();
  await button(page,'存草稿').click();await page.waitForURL(/thread=/);
  assert.deepEqual(posts[0].body.sponsorship,{project_id:cp,model:main.id,reasoning_effort:'max'});
});

test('a dollar limit sends the correct provider and switching accounts dismisses the old confirmation',async t=>{
  const {page,g,api,events}=await setup(t);
  dual(g,api);
  await page.goto(origin+desk);
  await button(page,'额度分配').click();
  const usd=page.getByRole('button',{name:/OpenAI · USD/});
  const row=page.locator('.ma-limit').filter({hasText:'美元成员'});
  await usd.click();
  await button(row,'调整限额').click();
  await row.getByLabel(/累计上限（USD/).fill('2.123456');
  await button(row,'核对修改').click();
  await page.getByRole('button',{name:/DeepSeek · CNY/}).click();
  assert.equal(await button(page,'确认修改限额').count(),0);
  await usd.click();
  await button(row,'调整限额').click();
  await row.getByLabel(/累计上限（USD/).fill('2.123456');
  await button(row,'核对修改').click();await button(row,'确认修改限额').click();
  await row.locator('.ma-editor').waitFor({state:'hidden'});
  assert.deepEqual(events.filter(x=>x.method==='PUT').map(x=>x.body),[
    {project_id:cp,provider:'openai',scope:'member',target_id:'usd-member',limit_micros:2123456,revision:3}]);
});

test('project effort can change independently and a new draft can explicitly override it',async t=>{
  const {page,g,api,events,posts}=await setup(t);
  const {main}=dual(g,api);
  g.default_model=main.id;
  await page.goto(origin+desk);
  const pick=page.getByLabel('默认思维强度');
  await pick.selectOption('max');
  await button(page,'保存默认模型').click();
  await page.getByText(/已保存。当前数值/).waitFor();
  assert.deepEqual(events.filter(x=>x.method==='PUT').map(x=>x.body),[{project_id:cp,model:main.id,revision:2,reasoning_effort:'max'}]);
  await page.goto(origin+chat);await ready(page);
  assert.equal(await strength(page).inputValue(),'max');
  await strength(page).selectOption('default');
  await button(page,'创建空对话').click();await page.waitForURL(/thread=/);
  assert.deepEqual(posts[0].body.sponsorship,{project_id:cp,model:main.id,reasoning_effort:'default'});
});

for(const path of [chat,study])test('personal DeepSeek saves explicit none outside sponsorship · '+path,async t=>{
  const {page,g,api,posts}=await setup(t);
  dual(g,api);api.personal=true;
  api.data={items:[],personal_providers:[g.providers[0]],usage:[]};
  await page.goto(origin+path+(path===study?'&':'?')+'sponsor=personal');
  if(path===study)await page.locator('button[aria-controls="pr-settings"]').click();
  await strength(page).selectOption('none');
  if(path===study)await page.locator('#new-research-question').fill(question);
  await button(page,path===chat?'创建空对话':'存草稿').click();
  await page.waitForURL(/thread=/);
  assert.equal(posts[0].body.sponsorship,undefined);
  assert.equal(posts[0].body.reasoning_effort,'none');
  if(path===chat)await openCosts(page);
  await page.getByText(/思维强度 · 关闭/).waitFor();
  assert.equal(await strength(page).count(),0);
});

test('primary permission, purpose, unknown state and active draft are rechecked on refresh',async t=>{
  const {page,g,api,posts}=await setup(t);
  const {main}=dual(g,api);
  const models=g.providers[1].models;
  for(const [id,patch] of [['gpt-6-sol',{purposes:['conversation']}],['gpt-6-astra',{authorized:false,can_draft:false,enabled:false}],
    ['gpt-6-luna',{executable:false,enabled:false}],['gpt-6.1-sol',{authorized:null,can_draft:false,enabled:false}]]){
    models.push({...main,id,...patch});
  }
  await page.goto(origin+study);await ready(page);
  for(const id of ['gpt-6-sol','gpt-6-astra','gpt-6-luna','gpt-6.1-sol'])
    assert.ok(await current(page).locator('option[value="'+id+'"]').evaluate(o=>o.disabled),id);
  await current(page).selectOption(main.id);await strength(page).selectOption('max');
  await page.locator('#new-research-question').fill(question);
  main.reasoning_efforts=['low','medium'];
  await link(page,'全部模型与额度').click();
  const modal=page.locator('.ma-dialog');
  await modal.locator('.ma-provider').first().waitFor();
  const text=await modal.innerText();
  for(const pattern of [/尚未授权/,/工作台暂未接入/,/权限或接入状态未知/])assert.match(text,pattern);
  assert.doesNotMatch(text,/gpt-5|gpt-image|gpt-6-mini|gpt-6-codex|2026-10-01/);
  await button(modal,'同步模型与额度').click();
  await page.waitForFunction(()=>!document.querySelector('.ma-heading button').disabled);
  await button(page,'关闭模型与额度').click();
  await page.getByText(/原思维强度已不可选/).waitFor();
  assert.ok(await button(page,'存草稿').isDisabled());
  await strength(page).selectOption('medium');
  assert.ok(await button(page,'存草稿').isEnabled());assert.equal(posts.length,0);
});

test('a saved GPT thread shows its original effort and posts no override when the project default differs',async t=>{
  const {page,g,api,state}=await setup(t);
  const {main}=dual(g,api);
  g.selected_model=main.id;g.selected_reasoning_effort='low';
  state.chat={thread_id:id,title:'已有对话',sponsorship:{project_id:cp,model:main.id,reasoning_effort:'low'},messages:[],events:[],runs:[]};
  await page.goto(origin+chat+'?thread='+id);
  await openCosts(page);
  await page.locator('.sp-record').getByText(/GPT 6.2 Astra · 思维强度 低/).waitFor();
  assert.equal(await strength(page).count(),0);
  await page.getByLabel('发送消息').fill(question);
  const sent=page.waitForRequest(r=>r.url().endsWith('/messages'));
  await button(page,'发送').click();
  const body=(await sent).postDataJSON();
  assert.equal(body.sponsorship,undefined);
  assert.equal(body.reasoning_effort,undefined);
});

test('primary flag, matching account and currency are required for current catalogues',async t=>{
  const {page,g,api}=await setup(t);
  const {usd,main}=dual(g,api);
  for(const m of g.providers[0].models)delete m.primary;
  usd.currency='CNY';
  g.default_model=main.id;
  await page.goto(origin+chat);await ready(page);
  const pick=current(page);
  assert.equal((await values(pick)).some(x=>x.startsWith('deepseek')),false);
  assert.equal(await capInput(page).count(),0);
  assert.doesNotMatch(await page.locator('.ma-choice').innerText(),/¥/);
  assert.ok(await pick.locator('option[value="'+main.id+'"]').evaluate(o=>o.disabled));
  await page.getByLabel('发送消息').fill(question);
  assert.ok(await button(page,'发送').isDisabled());
  assert.ok(await button(page,'创建空对话').isDisabled());
});

test('one unknown charge is held once, stays with its own call and does not block an enabled model',async t=>{
  const {page,g,api,state,posts}=await setup(t,390);
  const {usd,main}=dual(g,api);
  g.selected_model=main.id;
  const amount={held_micros:59823,unknown_micros:59823,pending_micros:0,used_micros:0};
  Object.assign(usd,amount,{available_micros:9940177,unsettled_calls:[
    {status:'unknown',model:main.id,currency:'USD',created_at:'2026-01-02T01:00:00Z',call_id:'this-call',held_micros:59823},
    {status:'unknown',model:'wrong-currency',currency:'CNY',call_id:'this-call',held_micros:1000},
  ]});
  Object.assign(usd.limits[2],amount);
  Object.assign(api.data.usage.find(x=>x.pool_id===usd.pool_id&&x.currency==='USD'),amount);
  state.chat={thread_id:id,title:'已保存',sponsorship:{project_id:cp,model:main.id},messages:[],status:'error',
    events:[{run_id:run,call_id:'this-call',actor:'conversation',kind:'model',event:'outcome',status:'provider_failed',elapsed_ms:90825}],
    runs:[{run_id:run,status:'error'}]};
  state.evidence={checkpoint_id:cp,actions:[],items:[],citations:[],warnings:[],next_offset:null};
  await page.goto(origin+chat+'?thread='+id);
  const line=page.locator('.gen-money').filter({hasText:'本轮费用占用'});
  await line.getByText(/待核账 US\$0\.059823/).waitFor();
  await openCosts(page);
  await page.getByText(/本会话已记账 .*可用 US\$9\.940177/).first().waitFor();
  assert.doesNotMatch(await line.innerText(),/wrong-currency/);
  await page.getByLabel('发送消息').fill('准备新问题，不实际发送');
  assert.ok(await button(page,'发送').isEnabled());
  await page.getByText('查看用量',{exact:true}).first().click();
  const dialog=page.getByRole('dialog',{name:'模型与额度'});
  await dialog.getByText('本会话未结请求（最近 50 笔以内）').waitFor();
  assert.match(await dialog.innerText(),/待核账 US\$0\.059823/);
  assert.doesNotMatch(await dialog.innerText(),/wrong-currency/);
  assert.deepEqual(posts,[]);
});


test('a slow initial allowance check keeps costs closed until requested and preserves the open panel on success',async t=>{
  const {page,state,g,api,posts,events}=await setup(t);
  state.chat={thread_id:id,title:'会话设置',sponsorship:{project_id:cp,model:g.selected_model},
    messages:[],events:[],runs:[],status:'idle'};
  let resume;
  api.delay=new Promise(resolve=>{resume=resolve;});
  const panel=page.locator('.rt-settings[data-existing="true"]');
  const send=button(page,'发送');
  try{
    await page.goto(origin+chat+'?thread='+id);
    await panel.getByText('正在核对本会话额度…').waitFor({state:'attached'});
    const editor=page.getByLabel('发送消息');
    await editor.fill('核对期间继续写，但不发送');
    assert.equal(await send.isEnabled(),false);
    assert.equal(await panel.evaluate(el=>el.open),false);
    await openCosts(page);
    await panel.getByText('正在核对本会话额度…').waitFor();
  }finally{resume();}
  await panel.getByText(/本会话已记账/).waitFor();
  assert.equal(await send.isEnabled(),true);
  assert.equal(await page.getByLabel('发送消息').inputValue(),'核对期间继续写，但不发送');
  assert.equal(events.filter(e=>e.thread===id).length,1);
  assert.deepEqual(posts,[]);
});

test('reading an existing sponsored thread does not reissue a second directory or balance request',async t=>{
  const {page,state,events,g,posts}=await setup(t);
  state.chat={thread_id:id,title:'既有会话',sponsorship:{project_id:cp,model:g.selected_model},
    messages:[],events:[],runs:[],status:'idle'};
  const scoped=page.waitForResponse(r=>r.url().includes('model-access?thread_id='+id)&&r.status()===200);
  await page.goto(origin+chat+'?thread='+id);
  await scoped;
  const editor=page.getByLabel('发送消息');
  await editor.fill('只编辑，没有发送');
  await page.waitForTimeout(1100);
  assert.equal(events.filter(e=>e.thread===id).length,1);
  assert.equal(events.filter(e=>!e.thread).length,1);
  assert.deepEqual(posts,[]);
  assert.equal(await editor.inputValue(),'只编辑，没有发送');
});

test('personal connections isolate roles, always confirm paid checks and do not send project data',async t=>{
  const {page,posts}=await setup(t,390);
  let items=[],calls=[];
  const url='https://example.test/v1';
  await page.route('**/api/v1/model-access/connections**',async route=>{
    const r=route.request(),op=r.url().split('/').at(-1);
    if(op==='connections')return route.fulfill({json:{enabled:true,items,proxy:false,personal_key:false,
      endpoints:[{url,label:'Test',models:{embedding:'vec',rerank:'rank',chat:'model'}}]}});
    assert.equal(r.headers()['x-workbench-request'],'1');
    const body=r.postDataJSON();calls.push(op);
    if(op==='save'){
      const {name,url,role,model,secret}=body;
      assert.equal(secret,'fixture-only');
      items=[{id:'profile',rev:1,active:true,name,url,role,model}];
      return route.fulfill({json:{id:'profile',rev:1}});
    }
    assert.equal(body.secret,undefined);
    assert.equal(body.thread,undefined);
    if(op==='delete'){assert.equal(body.confirm,true);items=[];return route.fulfill({json:{}})}
    if(op==='sample')assert.equal(body.confirm,true);
    return route.fulfill({json:{route:'direct',operation:op,checked:new Date().toISOString(),elapsed_ms:13,
      status:op==='probe'?'failed':'ok',note:op==='probe'?'直连失败，请检查代理。':'收到 32 维向量'}});
  });
  await page.goto(origin+desk+'&tab=connections');
  await page.getByRole('button',{name:/向量模型/}).click();
  await button(page,'添加连接').click();
  await page.getByLabel('API Key',{exact:true}).fill('fixture-only');
  await button(page,'保存连接').click();
  await button(page,'检测直连').click();
  await page.getByText(/直连失败，请检查代理/).waitFor();
  await button(page,'实测维度与延迟').click();
  assert.deepEqual(calls,['save','probe']);
  await button(page,'确认发送').click();
  await page.getByText('收到 32 维向量').waitFor();
  assert.equal(await page.locator('.cn-center').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await page.getByRole('button',{name:/重排模型/}).click();
  assert.equal(await button(page,'检测直连').count(),0);
  await page.getByRole('button',{name:/向量模型/}).click();
  await button(page,'移除连接').click();await button(page,'确认移除').click();
  await page.getByText('已移除连接。').waitFor();
  assert.deepEqual(calls,['save','probe','sample','delete']);
  assert.equal(posts.length,0);
});

test('mouse wheel reaches both ends of model limits while editing',async t=>{
  const {page}=await setup(t);
  await page.setViewportSize({width:1366,height:660});
  await page.goto(origin+desk+'&tab=limits');
  await button(page,'调整限额').first().click();
  const input=page.getByLabel(/累计上限（/);
  await input.fill('0.8');
  const geometry=()=>page.locator('.ma-body').evaluate(el=>[el.getBoundingClientRect().top,el.getBoundingClientRect().bottom,el.parentElement.scrollTop,window.scrollY]);
  await page.mouse.move(760,320);
  await page.mouse.wheel(0,-2800);
  await page.waitForFunction(()=>document.querySelector('.ma-body').getBoundingClientRect().top>=-1,null,{timeout:2500}).catch(()=>{});
  const before=await geometry();
  await page.mouse.wheel(0,610);
  await page.waitForFunction(()=>document.querySelector('.ma-body').getBoundingClientRect().top< -40,null,{timeout:2500}).catch(()=>{});
  const after=await geometry();
  assert.ok(before[0]>=-1&&after[0]<before[0]-40,JSON.stringify({before,after}));
  assert.equal(await input.inputValue(),'0.8');
})

test('live balance polling refreshes without losing the limit draft',async t=>{
  const {page,api,events}=await setup(t);
  await page.clock.install();
  await page.goto(origin+desk+'&tab=limits');
  await button(page,'调整限额').first().click();
  const input=page.getByLabel(/累计上限（/);
  await input.fill('0.84');
  const requests=events.length;
  api.data.items[0].providers[0].balances=[{total:'16.98',currency:'CNY'}];
  await page.clock.fastForward(36000);
  await page.getByText(/服务商余额 CNY 16.98/).waitFor();
  assert.equal(await input.inputValue(),'0.84');
  assert.equal(events.length,requests+1);
  assert.ok(events.every(x=>x.method==='GET'));
});

test('automatic personal balance, measured dimensions and index warnings stay separate',async t=>{
  const {page}=await setup(t);
  const ops=[];
  const data={enabled:true,items:[
    {id:'cash',name:'DS',model:'flash',role:'chat',active:true,rev:1,balance_supported:true,url:'https://api.deepseek.com'},
    {id:'vec',name:'V',model:'V2',role:'embedding',rev:1,active:true,url:'https://example.test/v1'}
  ],endpoints:[{url:'https://example.test/v1',label:'Example',models:{chat:'flash',embedding:'V2'}}]};
  await page.route('**/api/v1/model-access/connections**',async route=>{
    const req=route.request();
    if(req.method()==='GET')return route.fulfill({json:data});
    const op=req.url().split('/').at(-1);ops.push(op);
    if(op==='balance')return route.fulfill({json:{operation:op,checked:new Date().toISOString(),note:'已自动同步',status:'ok',balances:[{total:'25',currency:'CNY'}]}});
    if(op==='sample'){
      assert.equal(req.postDataJSON().confirm,true);
      Object.assign(data.items[1],{rev:2,measurement:{dimensions:1024,checked:new Date().toISOString()},health:{reason:'同维不同模型',guidance:'重建索引',state:'rebuild'}});
      return route.fulfill({json:{rev:2,status:'ok',note:'已测量',checked:new Date().toISOString()}});
    }
    return route.abort()
  });
  await page.goto(origin+desk+'&tab=connections');
  await page.getByText('已自动同步').waitFor();
  await page.getByRole('button',{name:/向量模型/}).click();
  await button(page,'实测维度与延迟').click();
  assert.deepEqual(ops,['balance']);
  await button(page,'确认发送').click();
  await page.getByText(/1024 维 · 实测/).waitFor();
  await page.getByText(/同维不同模型/).waitFor();
  assert.deepEqual(ops,['balance','sample']);
});
