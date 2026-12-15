import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage, origin, id} from './reader-fixture.mjs';

const project={name:'人工智能研究',id,archived:false};
const root='/api/v1/projects/'+id;
const app=origin+'/workspace/projects?project='+id+'&view=studio';
const button=(target,name)=>target.getByRole('button',{name,exact:true});
const nav=(p,label)=>p.locator('.rd-analyst').getByText(label,{exact:true}).click();
const visible=(p)=>p.locator('.adk-window:not([hidden])');

async function open(t,seeds=[],initialResponse) {
  const {browser,page,state,requests,errors,writes}=await browserPage(1432);
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[])});
  const items=new Map(), history=[], files=new Map();
  for(const [i,seed] of seeds.entries()){
    const key='6d729d62-2eda-44f5-9724-00000000000'+i;
    items.set(key,{id:key,title:seed.title,kind:seed.kind,category:'',state:'draft',brief:'',
      tags:[],links:[],sources:seed.sources??[],due:null,owner_label:'',origin:'manual',forecast:null,next_check:'',
      position:'',archived:false,starred:false,revision:1,updated_at:'2025-04-17T01:00:00Z',digest:'d'+i,action:'save',reason:'',...seed.card});
    files.set(key,seed.data);
  }
  let reject=false;
  state.extra=u=>{
    const path=u.pathname;
    if(path==='/api/v1/projects')return {projects:[project],assignments:{},pinned:[id],revision:2};
    if(path===root+'/work')return {project,revision:1,items:[],records:[],goals:[],topics:[],focus:[],counts:{},events:[],view:u.searchParams.get('view'),total:0,snapshot:'s',next_offset:null};
    if(path===root+'/work/desk')return {models:[],questions:[],relations:[],documents:[],suggestions:[],unavailable:[],corrections:[],archived:[]};
    if(path===root+'/workspace')return {items:[...items.values()],shared:{},bytes:0,capacity:1000000};
    if(path===root+'/workspace/materials')return {items:[],folders:[],filing:0};
    if(path.startsWith(root+'/workspace/')){
      const key=path.slice((root+'/workspace/').length);
      if(items.has(key))return {...items.get(key),data:files.get(key)};
    }
  };
  await page.route(origin+root+'/workspace',async route=>{
    const r=route.request();
    if (r.method()!=='PUT')return route.fallback();
    const e=r.postDataJSON(),head=items.get(e.id);
    assert.ok(r.headers()['x-workbench-request']);
    if(reject||e.base!==(head?.revision||0))return route.fulfill({status:409,json:{detail:'另一窗口已经保存了新版本。'}});
    const row={...e.card,id:e.id,revision:e.base+1,updated_at:'2025-04-17T01:00:00Z',digest:'digest-'+e.base,action:e.action,reason:e.reason||''};
    history.push(e);
    items.set(e.id,row);
    if (e.data) files.set(e.id,e.data);
    return route.fulfill({json:row});
  });
  if(initialResponse){
    const prior=state.extra;
    state.extra=u=>initialResponse(u,prior(u));
  }
  await page.goto(app);
  await page.getByRole('heading',{name:'研究首页'}).waitFor();
  const form=page.getByRole('dialog');
  const create=async title=>{
    await form.locator('[data-focus]').fill(title);
    await form.locator('button[type=submit]').click();
    await form.waitFor({state:'hidden'});
    return history.at(-1);
  };
  const traffic=()=>requests.filter(r=>r.pathname.startsWith(root)).map(r=>r.pathname+r.search);
  return {page,state,requests,history,form,create,traffic,reject:()=>{reject=true}};
}
test('project discovery finds both views and fixed versions without requests or writes',async t=>{
  const topic='6d729d62-2eda-44f5-9724-000000000000'
  const shared={links:[topic],tags:['现金缺口'],next_check:'核对设备应付款'}
  const {page,traffic,history,form}=await open(t,[
    {kind:'subject',title:'Microsoft'},
    {kind:'claim',title:'扩建缺口收窄',card:{...shared,position:'support'}},
    {kind:'claim',title:'缺口扩大',card:{...shared,position:'oppose'}},
    {kind:'sheet',title:'MSFT 预算工作簿',card:{revision:3}},
    {kind:'document',title:'Amazon 预算'},
    {kind:'document',title:'微软旧预算',card:{archived:true}},
    {kind:'document',title:'Microsoft 人事变动'},
  ],(u,x)=>u.pathname===root+'/workspace'?{...x,shared:{
    [topic.slice(0,-1)+'3']:{active:true,version:1,revision:1,title:'预算摘录'}
  }}:x)
  const box=page.getByLabel('按问题查找已有研究')
  await box.fill('微软')
  const panel=page.locator('.asset-lookup')
  await panel.getByText('有相反判断').waitFor()
  const before=traffic()
  await box.fill('微软明年扩建的钱够吗？')
  await panel.getByText(/扩建投资/).first().waitFor()
  assert.equal(await panel.getByText('相反判断',{exact:true}).count(),2)
  assert.equal(await panel.getByText(/Amazon|旧预算|人事变动/).count(),0)
  await button(panel,'MSFT 预算工作簿 · v3').waitFor()
  await button(panel,'仅开放 v1 摘要 ›').click()
  await form.getByText(/准备开放的摘要 · v3/).waitFor()
  await page.keyboard.press('Escape')
  assert.deepEqual(traffic(),before)
  assert.equal(history.length,0)
})

function fundingCycle(u,other){
  const account={provider:'openai',currency:'USD',pool_id:'test',authorized_micros:50000000,available_micros:50000000,funded:true,limits:[]};
  const project_id='10000000-1111-4000-8000-000000000001';
  const grant={project_id,organization_id:'org',accounts:[account],limits:[],providers:[{id:'openai',status:'ok',balances:[],models:['gpt-6.2-sol','gpt-6.3-astra'].map(id=>({id,primary:true,listed:true,enabled:true,authorized:true,executable:true,purposes:['conversation'],reasoning_efforts:['high']}))}]};
  if(u.pathname==='/api/v1/model-access')return {items:[grant],usage:[]};
  if(u.pathname==='/api/v1/personal-funding')return {items:[{project_id,organization_id:'org',status:'available'}]};
  return other;
}
test('background failure requires a second explicit mandate for remaining work only',async t=>{
  const key='6d729d62-2eda-44f5-9724-000000000000'
  const base=root+'/workspace/cycles/'+key
  const steps=['done','failed','ready'].map((state,i)=>({
    model:i===1?'gpt-6.2-sol':'gpt-6.3-astra',state,limit:(i+1)*1000000
  }))
  const {page:p}=await open(t,[{kind:'work',title:'研究',card:{category:'深度研究'},data:{
    researchCycle:{question:'原先的研究情况如何？',background:true,stages:steps,project:'10000000-1111-4000-8000-000000000001'}
  }}],(u,x)=>u.pathname===base?{status:'blocked',revision:1,note:'已停止'}:fundingCycle(u,x))
  const requests=[]
  await p.route(origin+base+'/continue',r=>{
    requests.push(r.request().postDataJSON())
    return r.fulfill({status:409,json:{detail:'请核实用量'}})
  })
  await p.goto(app+'&section=cycle&id='+key)
  await button(p,'从独立反证继续后台研究').click()
  await p.getByText(/2 个新会话 · 合计上限 US\$5.00/).waitFor()
  assert.equal(requests.length,0)
  await button(p,'确认委托').click()
  await p.getByText(/请核实用量/).first().waitFor()
  assert.deepEqual(requests,[{revision:1,confirm:true}])
})

test('background research delegates once and only polls the saved plan on reopening',async t=>{
  let plan,paused=false,starts=0;
  const base=root+'/workspace/';
  const question='请复查先前的研究意见并核对新披露。';
  const progress=()=>({status:paused?'paused':'active',note:paused?'已暂停后续派发':'主研进行中',revision:1});
  const {page:p,history}=await open(t,[],(u,x)=>{
    if(plan&&u.pathname===base+plan.id)return plan;
    if(plan&&u.pathname===base+'cycles/'+plan.id)return progress();
    return fundingCycle(u,x);
  });
  await p.route(origin+base+'cycles/start',async route=>{
    starts++;
    const body=route.request().postDataJSON();
    assert.equal(body.catalog,true);
    assert.equal(body.workbook_access,true);
    assert.equal(body.confirm,true);
    assert.equal(body.question,question);
    assert.equal(body.stages.length,3);
    plan={id:body.id,revision:1,kind:'work',category:'深度研究',sources:[],links:[],title:question,
      data:{researchCycle:{...body,background:true,stages:body.stages.map(s=>({...s,state:'ready'}))}}};
    await route.fulfill({json:{id:plan.id}});
  });
  await p.route(origin+base+'cycles/*/pause',async route=>{
    paused=true;
    await route.fulfill({json:progress()});
  });
  await button(p,'深度研究').click();
  await p.getByLabel('研究问题',{exact:true}).fill(question);
  await p.getByRole('checkbox',{name:/允许主研会话检索/}).check();
  await p.getByRole('checkbox',{name:/允许主研检索本项目工作簿/}).check();
  await button(p,'开始三步研究').click();
  assert.equal(starts,0);
  await button(p,'确认委托').click();
  await p.waitForURL(/section=cycle.*id=/);
  await p.reload();
  await p.getByText(/主研进行中/).first().waitFor();
  await button(p,'暂停后续派发').click();
  await p.getByText(/已暂停后续派发/).first().waitFor();
  assert.equal(starts,1);
  assert.equal(history.length,0);
});

for(const outcome of ['success','error','reload'])test('deep research from home · '+outcome,async t=>{
  const {page:p,history,traffic}=await open(t,[],fundingCycle);
  const posted=[],tid=i=>'70000000-0000-4000-8000-00000000000'+i;
  const status=i=>i===2&&outcome==='error'?'error':'success';
  await p.route(origin+'/api/v1/conversations',async r=>{
    if(r.request().method()!=='POST')return r.fallback();
    posted.push(r.request().postDataJSON());
    const n=posted.length;
    assert.equal(history.at(-1).data.researchCycle.stages[n-1].state,'reserved');
    return r.fulfill({json:{thread_id:tid(n),run_id:tid(n+4)}});
  });
  let conflict=outcome==='reload'
  await p.route(origin+'/api/v1/conversations/*?view=latest',async r=>{
    if(conflict){conflict=false;return r.fulfill({status:409,json:{detail:'会话或项目已变化，请刷新。'}})}
    const thread_id=new URL(r.request().url()).pathname.split('/').pop(),i=Number(thread_id.slice(-1));
    await r.fulfill({json:{thread_id,personal_project_id:id,checkpoint_id:tid(0),runs:[{run_id:tid(i+4),status:status(i)}],messages:[{role:'assistant',content:'固定原稿'+i}]}});
  });
  await button(p,'深度研究').click();
  await p.getByLabel('研究问题',{exact:true}).fill('为什么去年经营现金和利润方向相反？');
  const before=traffic().length;
  await p.getByLabel('主研模型').selectOption('gpt-6.2-sol');
  await p.getByLabel('主研模型').selectOption('gpt-6.3-astra');
  const delegation=p.getByRole('checkbox',{name:/后台执行三步/});
  assert.equal(await delegation.isChecked(),true);
  assert.equal(await p.getByRole('checkbox',{name:/允许主研会话检索/}).isChecked(),false);
  await delegation.uncheck();
  assert.equal(before,traffic().length);
  if(outcome==='reload'){
    await button(p,'仅保存计划').click();
    await p.waitForURL(/section=cycle.*id=/);
    await p.reload();
    await p.getByText('本次研究问题',{exact:true}).waitFor();
    assert.equal(posted.length,0);
    await button(p,'继续至审稿').click();
  }else await button(p,'开始三步研究').click();
  assert.equal(posted.length,0);
  await button(p,'确认委托').click();
  await button(p,outcome==='error'?'阶段底稿':'编辑研究报告').waitFor();
  assert.equal(posted.length,outcome==='error'?2:3);
  assert.equal(conflict,false);
  assert.deepEqual(posted.map(r=>r.exclude_research_history),[false,true,true].slice(0,posted.length));
  assert.equal(posted[1].message.includes('固定原稿'),false);
  if(posted[2])assert.match(posted[2].message,/固定原稿1.*固定原稿2/);
  assert.equal(history.filter(h=>h.card.kind==='document').length,posted.length);
  assert.equal(history.at(-1).card.state,outcome==='error'?'active':'review');
  assert.equal(history.at(-1).card.sources.length,2*posted.length);
  const original=history.at(-1);
  if(outcome==='error'){
    await button(p,'从独立反证另建续研计划').click();
    await button(p,'继续至审稿').waitFor();
    const resumed=history.at(-1);
    assert.notEqual(resumed.id,original.id);
    assert.deepEqual(resumed.data.researchCycle.stages.map(s=>s.state),['done','ready','ready']);
    assert.deepEqual(resumed.card.links,[original.id]);
    assert.deepEqual(resumed.card.sources.map(s=>s.id),[tid(1),tid(1)]);
    assert.equal(posted.length,2);
    await p.goto(app+'&section=cycle&id='+original.id);
    await button(p,'阶段底稿').waitFor();
  }
  await button(p,'对照稿件与核对质量').click();
  const start=traffic().length;
  await p.getByLabel('核心观点状态').selectOption('通过');
  assert.ok(await button(p,'另存交付草稿').isDisabled());
  await p.getByLabel('核心观点依据').fill('已核对原件第 5 页');
  assert.equal(traffic().length,start);
  await button(p,'另存交付草稿').click();
  await p.waitForURL(/section=record/);
  const review=history.at(-1);
  assert.equal(review.card.sources.length,posted.length+1);
  assert.equal(review.card.state,'draft');
  assert.match(review.data.markdown,/核对通过 1\/6 项/);
  assert.match(review.data.markdown,/已核对原件第 5 页/);
  assert.match(review.data.markdown,outcome==='error'?/研究未完成.*独立反证.*审稿与成文/s:/固定原稿3/);
  assert.equal(posted.length,outcome==='error'?2:3);
});

test('one directory read per project, saved subject and linked work remain editable across split views',async t=>{
  const {page:p,create,history,traffic}=await open(t);
  await nav(p,'我的研究');
  await button(p,'新建研究对象').click();
  const subject=await create('精密光学');
  assert.equal(subject.card.kind,'subject');
  assert.ok(subject.data.blocks.length>=4);
  await button(visible(p),'添加章节').click();
  await p.getByLabel('章节标题',{exact:true}).fill('产能跟踪');
  const note=visible(p).getByPlaceholder('记录证据、自己的理解、还要验证的假设…');
  await note.fill('先区分交付与订单');
  await button(visible(p),'完成').click();
  await visible(p).locator('.adk-filebar').getByRole('button',{name:'v2',exact:true}).waitFor();
  assert.equal(history.at(-1).data.blocks.at(-1).text,'先区分交付与订单');
  await nav(p,'工作计划');
  await button(visible(p),'新建工作').click();
  const task=await create('精密光学交付跟踪');
  assert.equal(task.card.kind,'work');
  assert.ok(task.card.links.includes(subject.id));
  const baseline=traffic();
  await p.getByTitle('分屏布局',{exact:true}).click();
  await p.getByTitle('左右分屏 精密光学',{exact:true}).click();
  await p.getByText('先区分交付与订单',{exact:true}).waitFor();
  assert.equal(await visible(p).count(),2);
  await p.getByTitle('分屏布局',{exact:true}).click();
  await button(p,'改为上下分屏').click();
  await p.locator('.adk-split-y').waitFor();
  await p.getByTitle('分屏布局',{exact:true}).click();
  await button(p,'取消分屏').click();
  await nav(p,'研究首页');
  await p.getByRole('tab',{name:'精密光学',exact:true}).click();
  await visible(p).getByText('先区分交付与订单',{exact:true}).waitFor();
  assert.deepEqual(traffic(),baseline);
  assert.equal(baseline.filter(x=>x.includes('view=records')).length,1);
  assert.equal(baseline.filter(x=>x===root+'/workspace').length,1);
  await p.getByTitle('分屏布局',{exact:true}).click();
  await p.getByTitle('上下分屏 精密光学交付跟踪',{exact:true}).click();
  await p.reload();
  await p.locator('.adk-split-y').waitFor();
  await p.getByText('先区分交付与订单',{exact:true}).waitFor();
  await p.getByText('交付清单',{exact:true}).waitFor();
  assert.equal(await visible(p).count(),2);
});

test('one authorized first page fills the sidebar and excerpt search without a second directory pass',async t=>{
  const {page:p,requests,form}=await open(t,[],(u,base)=>{
    if (u.pathname!==root+'/work'||u.searchParams.get('include_nodes')!=='true')return base;
    const excerpt={id:'saved',title:'原话与扩建进展',preview:'本周合同',revision:1,tags:[],updated_at:'2026-04-21T00:00:00Z'};
    return {...base,nodes:{...base,view:'nodes',items:[excerpt],total:1,snapshot:'n'}};
  });
  await p.keyboard.press('Control+k');
  await form.getByRole('searchbox').fill('本周合同');
  await form.getByText('原话与扩建进展',{exact:true}).waitFor({timeout:6500});
  await form.getByRole('button',{name:'关闭窗口'}).click();
  await nav(p,'我的研究');
  await nav(p,'研究首页');
  const pages=requests.filter(u=>u.pathname===root+'/work');
  assert.deepEqual(pages.map(u=>u.searchParams.get('view')),['records']);
  assert.equal(pages[0].searchParams.get('include_nodes'),'true');
});

test('activity combines recent saved work, dissent, forecast and usage without reopening the catalog or excerpts',async t=>{
  const seeds=[
    {title:'主要供应商变了吗',kind:'claim',card:{category:'分歧',state:'review',revision:3,position:'uncertain'},data:{}},
    {title:'扩容后的余量',kind:'forecast',card:{state:'checked',revision:2},data:{}},
    {title:'汇报前的跟踪',kind:'work',card:{state:'done'},data:{}},
    {title:'不显示内部设置',kind:'settings',data:{}}
  ];
  const {page:p,state,requests}=await open(t,seeds);
  const orig=state.extra;
  state.extra=u=>{
    if(u.pathname.endsWith('/fields/archive-activity'))return {items:[{key:'ref',at:'2025-04-17T02:00:00Z',title:'采购合同',purpose:'核对承诺'}]};
    if(u.pathname.endsWith('/continuity'))return {rows:[{mode:'memory',title:'旧判断',at:'2025-04-17T03:00:00Z',url:''}]};
    return orig(u);
  };
  const panel=visible(p).locator('.adk-panel').filter({hasText:'项目动态'});
  await panel.getByText('主要供应商变了吗').waitFor();
  const before=requests.length;
  await button(panel,'查看全部').click();
  const stream=visible(p).locator('.rf-activity');
  const rows=stream.locator('.rf-event');
  await stream.getByText('旧判断').waitFor();
  await stream.getByText('核对承诺').waitFor();
  assert.equal(await rows.count(),5);
  assert.match(await rows.first().innerText(),/记忆检索/);
  assert.ok(!requests.slice(before).some(u=>u.pathname.includes('catalog')||u.searchParams.get('view')==='items'||u.pathname===root+'/workspace'));
  const reads=requests.length;
  await stream.getByRole('button',{name:/判断与预测/}).click();
  assert.equal(await rows.count(),2);
  await stream.getByLabel('查找项目动态').fill('已复盘');
  assert.match(await rows.first().innerText(),/扩容后的余量/);
  await stream.getByLabel('查找项目动态').fill('供应商');
  assert.match(await rows.first().innerText(),/待核实 · v3/);
  assert.equal(requests.length,reads);
  await rows.first().getByRole('link').click();
  await visible(p).getByText('意见与复核',{exact:true}).waitFor();
  await p.getByRole('tab',{name:'项目动态',exact:true}).click();
  assert.equal(await stream.getByLabel('查找项目动态').inputValue(),'供应商');
  assert.equal(requests.filter(u=>u.pathname.endsWith('/continuity')).length,1);
});

test('an unpaired objection can lead to a dated check without adoption, followed by a new stance and a visible version difference',async t=>{
  const key=i=>'6d729d62-2eda-44f5-9724-00000000000'+i;
  const seeds=[
    {title:'项目客户甲',kind:'subject',card:{category:'非上市公司'},data:{}},
    {title:'设备真的迁走了吗',kind:'claim',card:{category:'分歧',position:'uncertain',origin:'replay',
      links:[key(0)],revision:3,state:'review',next_check:'对照两地的任务清单',brief:'新增订单不能说明旧厂停产。'},data:{}},
    {title:'项目客户乙',kind:'subject',card:{category:'公司'},data:{}},
    {title:'投入成本减少了吗',kind:'claim',card:{state:'rejected',links:[key(2)],brief:'存在其他成本。'},data:{}}
  ];
  const {page:p,form,state,history,traffic}=await open(t,seeds);
  const old=state.extra;
  state.extra=u=>u.pathname===root+'/workspace/'+key(1)&&u.searchParams.get('revision')==='3'?
    {...old(u),...seeds[1].card,revision:3,digest:'d1',reason:''}:old(u);
  const main=visible(p);
  await main.locator('.adk-panel').filter({hasText:'值得复核'}).getByText(seeds[1].title,{exact:true}).waitFor();
  await nav(p,'跟踪与复盘');
  const pending=main.locator('.adk-panel').filter({hasText:'分歧与异议'});
  await pending.getByText(seeds[3].title).waitFor();
  const before=traffic();
  await main.getByLabel('筛选对象').selectOption(key(0));
  await button(main.getByRole('group',{name:'按跟踪状态筛选'}),'待核实').click();
  await main.getByLabel('查找判断、期间或指标').fill('两地');
  assert.equal(await pending.getByText(seeds[3].title).count(),0);
  assert.deepEqual(traffic(),before);
  await pending.getByText(seeds[1].title).click();
  await button(main,'安排下一轮核查').click();
  assert.equal(await form.getByLabel('交付要求',{exact:true}).inputValue(),seeds[1].card.next_check);
  assert.equal(history.length,0);
  await button(form,'创建').click();
  await main.getByText('交付清单',{exact:true}).waitFor();
  const planned=history.at(-1);
  assert.equal(planned.card.origin,'replay');
  assert.equal(planned.card.category,'日常跟踪');
  assert.equal(planned.card.state,'active');
  assert.deepEqual(planned.card.links,[key(1),key(0)]);
  assert.equal(planned.card.sources[0].version,'3');
  assert.equal(planned.card.sources[0].digest,'d1');
  await p.getByRole('tab',{name:seeds[1].title,exact:true}).click();
  await button(main,'继续核查').waitFor();
  await button(main,'复核、修改或采用').click();
  await button(form,'反对').click();
  await button(form,'保存变更').click();
  await form.getByText('请说明本次变更依据。').waitFor();
  assert.equal(history.length,1);
  await form.getByLabel('变更理由',{exact:true}).fill('原任务仍在运行。');
  await button(form,'保存变更').click();
  await form.waitFor({state:'hidden'});
  assert.equal(history.at(-1).action,'review');
  assert.equal(history.at(-1).card.state,'review');
  await p.getByRole('tab',{name:'跟踪与复盘',exact:true}).click();
  await main.getByLabel('筛选对象').selectOption('');
  await main.getByLabel('查找判断、期间或指标').clear();
  const changed=main.locator('.adk-panel').filter({hasText:'版本变化'});
  await changed.getByText(/v3 → v4/).waitFor();
  await button(changed,'查原版').click();
  await main.getByText(/暂不确定 · 待核实 · 历史回放/).waitFor();
  await button(main,'对照当前版').click();
  await p.getByRole('tabpanel',{name:seeds[1].title,exact:true}).getByText('原任务仍在运行。',{exact:true}).waitFor();
  assert.equal(await visible(p).count(),2);
  assert.equal(history.length,2);
});

test('a chapter can start a pending opinion with only its own sources and the selected text of the saved version',async t=>{
  const seeds=handoffSeeds();
  const first={kind:'web',id:'orders',url:'https://example.org/orders',period:'2025-04-14',title:'设备合同',locator:'第二段，仅为订单。'};
  seeds[0].sources=[first,{...first,id:'other',title:'另一份合同',url:'https://example.org/other'}];
  seeds[0].data.blocks[0].sources=['web/orders/'];
  const {page:p,form,history,traffic}=await open(t,seeds);
  const main=visible(p);
  await button(p,'继续研究工作').click();
  const section=main.locator('.adk-note').filter({hasText:'用于交接'});
  await button(section,'编辑').click();
  const text=main.getByLabel('用于交接内容',{exact:true});
  await text.fill('初判。等待交付证明。最终结论待核实。');
  await text.evaluate(el=>el.setSelectionRange(3,10));
  const baseline=traffic();
  await button(main,'记录本节判断 用于交接').click();
  assert.equal(await form.getByLabel('我的记录',{exact:true}).inputValue(),'等待交付证明。');
  await form.getByText(/工作记录 \/ 用于交接/).waitFor();
  await button(form,'分歧').click();
  await button(form,'暂不确定').click();
  await button(form,'创建').click();
  await button(main,'复核、修改或采用').waitFor();
  const record=history.at(-1).card;
  assert.deepEqual(history.map(r=>r.card.kind),['work','claim']);
  assert.equal(record.origin,'replay');
  assert.equal(record.position,'uncertain');
  assert.equal(record.category,'分歧');
  assert.equal(record.state,'review');
  assert.deepEqual(record.links,[handoffKey]);
  assert.equal(record.sources.length,2);
  assert.equal(record.sources[0].version,'2');
  assert.equal(record.sources[0].digest,'digest-1');
  assert.equal(record.sources[0].locator,'工作记录 / 用于交接');
  assert.deepEqual(record.sources[1],first);
  assert.deepEqual(traffic(),baseline);
});

test('subject sources count exact versions once and distinguish pinned web, projects and work without additional reads',async t=>{
  const id0='6d729d62-2eda-44f5-9724-000000000000';
  const ref={kind:'web',id:'orders',url:'https://example.org/orders',period:'2025-04-14',title:'设备合同',locator:'第 7 段，客户的采购上限'};
  const pinned={kind:'document',id:'file',version:'1',title:'客户甲 · 纪要'};
  const seeds=[
    {title:'客户甲',kind:'subject',sources:[ref,pinned,{kind:'entry',id:id0+'1',version:'1',title:'预算'}],card:{category:'非上市公司',brief:'研究采购可持续性'},data:{}},
    {title:'预算',kind:'claim',card:{links:[id0]},data:{}},
    {title:'历史异议',kind:'claim',card:{archived:true,links:[id0]},data:{}},
  ];
  const m={...pinned,role:'working',folder:'供应商',updated_at:'2025-04-14T00:00:00Z',preview:''};
  const items=[m,{...m,version:'2',title:'客户甲 · 供货记录'},{...m,id:'other',title:'无关资料'}];
  const {page:p,form,traffic,history}=await open(t,seeds,(u,base)=>u.pathname===root+'/workspace/materials'?{items,folders:[],filing:0}:base);
  const source=()=>button(visible(p),'查看 客户甲 的资料（3）');
  await source().waitFor();
  assert.match(await visible(p).locator('.adk-coverage').innerText(),/1 判断 · 0 成果/);
  const baseline=traffic();
  for(const page of ['研究首页','我的研究']){
    if(page!=='研究首页')await nav(p,page);
    await source().click();
    await form.getByRole('searchbox',{name:'搜索对象资料'}).waitFor({timeout:6000});
    const rows=form.locator('.adk-tree .adk-line');
    assert.equal(await rows.count(),3);
    await form.getByRole('button',{name:/^固定依据/}).click();
    assert.equal(await rows.count(),2);
    const q=form.getByRole('searchbox');
    await q.fill('采购上限');
    assert.equal(await rows.count(),1);
    assert.match(await rows.innerText(),/设备合同/);
    await q.fill('2025-04');
    assert.equal(await rows.count(),1);
    await q.clear();
    await form.getByRole('button',{name:/^相关项目资料/}).click();
    assert.equal(await rows.count(),1);
    assert.match(await rows.innerText(),/供货记录.*v2/s);
    await button(form,'关闭窗口').click();
  }
  assert.deepEqual(traffic(),baseline);
  assert.deepEqual(history,[]);
});

test('a late material index never reports an empty subject or blocks access to the object',async t=>{
  const {page:p,form}=await open(t,[{title:'光学平台',kind:'subject',card:{category:'产品'},data:{}}]);
  let release;
  const ready=new Promise(resolve=>{release=resolve});
  let reads=0;
  await p.route(origin+root+'/workspace/materials',async route=>{
    reads++;
    await ready;
    return route.fulfill({json:{items:[{kind:'document',id:'p',version:'1',title:'光学平台 · 访谈',role:'working',folder:'',updated_at:'2025-04-21T00:00:00Z',preview:''}],folders:[],filing:0}});
  });
  try{
    await p.goto(app,{waitUntil:'domcontentloaded'});
    await button(visible(p),'查看 光学平台 的资料（…）').click();
    await form.getByText('正在读取项目资料…').waitFor();
    assert.doesNotMatch(await form.innerText(),/尚无资料|没有匹配项/);
    assert.ok(await button(form,'打开研究对象').isEnabled());
  }finally{release()}
  await form.getByText('光学平台 · 访谈').waitFor();
  await button(form,'关闭窗口').click();
  await button(visible(p),'查看 光学平台 的资料（1）').waitFor();
  assert.equal(reads,1);
});

test('web citations are searchable across active records and Enter never saves a partial judgment',async t=>{
  const seeds=handoffSeeds();
  const ref={kind:'web',id:'orders',url:'https://example.org/orders',period:'2025-04-14',title:'设备合同',locator:'第 7 段，客户的采购上限'};
  seeds[1].sources=[ref];
  seeds[7].sources=[ref];
  seeds[6].sources=[{...ref,id:'archive-only',title:'已归档旧合同'}];
  const {page:p,form,history,traffic}=await open(t,seeds);
  const main=visible(p);
  await button(p,'继续研究工作').click();
  await button(main,'记录判断').click();
  const fill=(label,text)=>form.getByLabel(label,{exact:true}).fill(text);
  await fill('要判断的问题','交付会推迟吗？');
  await fill('我的记录','需要核实实际交付。');
  const baseline=traffic();
  await form.locator('summary').filter({hasText:'关联对象'}).click();
  await button(form,'已有资料').click();
  const q=form.getByRole('searchbox');
  assert.equal(await form.getByTitle('已归档旧合同').count(),0);
  for(const key of ['设备合同','2025-04','example.org','采购上限']){
    await q.fill(key);
    assert.equal(await form.getByTitle('设备合同',{exact:true}).count(),1);
  }
  await q.press('Enter');
  await form.getByTitle('设备合同',{exact:true}).click();
  await button(form,'网页来源').click();
  await fill('来源名称','交付日说明');
  await fill('来源链接','https://test:name@example.org/evidence');
  assert.ok(await button(form,'添加').isDisabled());
  await button(form,'已有资料').click();
  assert.ok(await button(form,'创建').isDisabled());
  await button(form,'网页来源').click();
  const link=form.getByLabel('来源链接',{exact:true});
  const lengthTest='https://example.org/query?q='+'w'.repeat(600);
  await link.fill(lengthTest);
  await link.press('Enter');
  assert.equal(history.length,0);
  await form.getByTitle('引用 · 交付日说明',{exact:true}).waitFor();
  await button(form,'创建').click();
  await button(main,'复核、修改或采用').waitFor();
  const refs=history.at(-1).card.sources;
  assert.equal(refs.length,2);
  assert.deepEqual(refs[0],ref);
  assert.equal(refs[1].url,lengthTest);
  assert.ok(refs[1].id.length<512);
  await p.keyboard.press('Control+k');
  await form.getByRole('searchbox').fill('采购上限');
  await form.getByText('设备合同',{exact:true}).click();
  const linkOut=main.getByRole('link',{name:'前往发布方'});
  assert.equal(await linkOut.getAttribute('href'),ref.url);
  await main.getByText('第 7 段，客户的采购上限',{exact:true}).waitFor();
  assert.deepEqual(traffic(),baseline);
  await p.reload();
  await main.getByText('第 7 段，客户的采购上限',{exact:true}).waitFor();
  assert.equal(await linkOut.getAttribute('href'),ref.url);
  assert.equal(history.length,1);
});

test('chapter links keep disclosure dates and research uses across sections and export without a background fetch',async t=>{
  const seeds=handoffSeeds();
  seeds[0].data.blocks.push({id:'c',title:'继续跟踪',text:'跟踪实际交付',links:[]});
  const {page:p,form,history,traffic}=await open(t,seeds);
  const main=visible(p);
  await button(p,'继续研究工作').click();
  await button(main,'展示内容 用于交接').click();
  const baseline=traffic();
  await button(form,'添加网页').click();
  const input=(label,v)=>form.getByLabel(label,{exact:true}).fill(v);
  await input('来源名称','设备合同');
  await input('来源链接','javascript:alert(1)');
  assert.ok(await button(form,'加入本节').isDisabled());
  assert.ok(await button(form,'应用').isDisabled());
  await input('来源链接','https://example.org/orders');
  await input('来源期间','2025-04-14');
  await input('原文位置或依据','第二段，仅为订单。');
  await button(form,'加入本节').click();
  await input('来源名称','后续说明');
  await input('来源链接','https://example.org/orders');
  assert.ok(await button(form,'加入本节').isDisabled());
  await input('来源链接','https://example.org/update');
  await button(form,'加入本节').click();
  await form.getByTitle('上移依据 后续说明').click();
  await button(form,'应用').click();
  await main.getByText('第二段，仅为订单。',{exact:true}).waitFor();
  await button(main,'展示内容 继续跟踪').click();
  await button(form,'原始资料').click();
  await input('查找资料、出处、日期或网址','2025-04-14');
  await form.getByTitle('设备合同',{exact:true}).click();
  await button(form,'应用').click();
  await button(main,'选章成稿').click();
  await button(form,'创建文稿').click();
  await form.waitFor({state:'hidden',timeout:8000});
  const work=history.findLast(h=>h.card.kind==='work');
  assert.equal(work.card.sources.length,2);
  assert.deepEqual(work.data.blocks[0].sources,['web/https://example.org/update/','web/https://example.org/orders/']);
  assert.deepEqual(work.data.blocks[1].sources,['web/https://example.org/orders/']);
  const memo=history.at(-1);
  assert.equal(memo.card.sources.filter(s=>s.kind==='web').length,2);
  const text=JSON.stringify(memo.data.doc);
  assert.match(text,/设备合同 · 2025-04-14 · 第二段，仅为订单。/);
  assert.ok(!text.includes('javascript:'));
  assert.equal(text.match(/第二段，仅为订单。/g)?.length,2);
  assert.deepEqual(traffic(),baseline);
});

function chapterSeeds(){
  const data=handoffSeeds();
  const id=i=>handoffKey.slice(0,-1)+i;
  const link={kind:'web',id:'origin',url:'https://example.org/annual',title:'年度来源',period:'2025-04-11',locator:'会计年度末'};
  data[0].sources=[link];
  data[0].data.blocks=[
    {id:'b',title:'关键偏差',text:'只保留这段原话。',links:[id(3),id(4),id(5)],sources:['web/origin/'],
      tables:{[id(3)]:{sheetId:'b',name:'季度',range:'B13:D15',raw:false,title:'交付情况',revision:1}}},
    {id:'c',title:'其他讨论',text:'未勾选的章节应略去',links:[id(1)]}
  ];
  data[5]={title:'交付和开票无法混用',kind:'claim',card:{brief:'开票不能证明客户验收。',origin:'assistant',position:'oppose',state:'review'},data:{}};
  return {data,id};
}

test('chapter drafting takes only selected ranges, charts, labelled dissent and exact versions into an editable memo',async t=>{
  const {data,id}=chapterSeeds();
  const {page:p,form,history,traffic}=await open(t,data);
  await button(p,'继续研究工作').click();
  const main=visible(p);
  await main.getByText('12.50%',{exact:true}).waitFor();
  await main.getByRole('img',{name:'同业图',exact:true}).waitFor();
  const start=traffic();
  await button(main,'选章成稿').click();
  await form.getByLabel('其他讨论',{exact:true}).uncheck();
  await form.getByLabel('文稿标题',{exact:true}).fill('其中一页');
  await button(form,'创建文稿').click();
  await form.waitFor({state:'hidden',timeout:8000});
  await main.locator('.tiptap table').getByText('12.50%',{exact:true}).waitFor({timeout:6000});
  const note=history.at(-1),doc=JSON.stringify(note.data.doc);
  assert.equal(note.card.title,'其中一页');
  assert.equal(note.card.state,'draft');
  assert.equal(note.card.origin,'replay');
  assert.equal(note.card.sources.find(s=>s.id===id(4)).version,'2');
  assert.equal(note.card.sources.find(s=>s.id===id(3)).version,'1');
  assert.ok(!note.card.sources.some(s=>s.id===id(1)));
  assert.match(doc,/交付情况/);
  assert.match(doc,/季度!B13:D15/);
  assert.match(doc,/data:image\/png/);
  assert.match(doc,/反对 · 待核实/);
  assert.match(doc,/example.org\/annual/);
  assert.doesNotMatch(doc,/未勾选的章节|不应被带出|未选业务/);
  assert.deepEqual(traffic(),start);
});

test('a chapter deck is editable and keeps its sources, dissent, sheet selection and dates even across continuation slides',async t=>{
  const {data,id}=chapterSeeds();
  const text='出货与验收不在同一天。'.repeat(108);
  data[0].data.blocks[0].text=text;
  const {page:p,form,history,traffic}=await open(t,data);
  await button(p,'继续研究工作').click();
  const main=visible(p);
  await main.getByText('12.50%',{exact:true}).waitFor();
  await main.getByRole('img',{name:'同业图',exact:true}).waitFor();
  const start=traffic();
  await button(main,'选章成稿').click();
  await form.getByLabel('其他讨论',{exact:true}).uncheck();
  await button(form,'演示文稿').click();
  await form.getByLabel('演示主题').selectOption('jade');
  await form.getByLabel('文稿标题',{exact:true}).fill('验收偏差复盘');
  await button(form,'创建演示文稿').click();
  await form.waitFor({state:'hidden',timeout:8000});
  await button(main,'选择第 2 页').click({timeout:10000});
  const note=history.at(-1),{slides,theme}=note.data;
  assert.equal(note.card.kind,'deck');
  assert.equal(theme,'jade');
  assert.equal(note.card.state,'draft');
  assert.equal(note.card.origin,'replay');
  assert.equal(note.card.sources.find(s=>s.id===id(4)).version,'2');
  assert.equal(note.card.sources.find(s=>s.id===id(3)).version,'1');
  assert.ok(!note.card.sources.some(s=>s.id===id(1)));
  assert.equal(slides[0].title,'验收偏差复盘');
  assert.match(slides[0].body,/2025-04-11/);
  const body=slides.filter(s=>s.title==='关键偏差'&&!s.figure&&!s.table);
  assert.ok(body.length>1);
  assert.equal(body.map(s=>s.body).join(''),text);
  for (const s of body){
    assert.match(s.notes,/example.org\/annual/);
    assert.match(s.notes,/会计年度末/);
    assert.match(s.notes,/section=source/);
  }
  const tab=slides.find(s=>s.table)?.table;
  assert.equal(tab.sourceRange,'B13:D15');
  assert.ok(tab.rows.flat().includes('12.50%'));
  assert.equal(slides.find(s=>s.figure)?.figure.galleryRevision,2);
  assert.match(slides.at(-1).body,/反对 · 待核实/);
  assert.doesNotMatch(JSON.stringify(slides),/未勾选的章节|不应被带出|未选业务/);
  assert.deepEqual(traffic(),start);
  const changed=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:7000});
  await main.getByLabel('幻灯片标题').fill('核实跨期验收');
  await changed;
  assert.equal(history.at(-1).data.slides[1].title,'核实跨期验收');
  assert.equal(history.at(-1).data.slides[1].notes,slides[1].notes);
});

test('a briefing takes an Excel block as native cells and rejects out-of-range writes to a cited table',async t=>{
  const {data}=chapterSeeds();
  const {page:p,form,history,traffic}=await open(t,data);
  await button(p,'继续研究工作').click();
  const main=visible(p);
  await main.getByText('12.50%',{exact:true}).waitFor();
  await main.getByRole('img',{name:'同业图',exact:true}).waitFor();
  await button(main,'选章成稿').click();
  await button(form,'演示文稿').click();
  const title='在手订单与营收确认｜第二季度客户跟踪与核实';
  await form.getByLabel('文稿标题',{exact:true}).fill(title);
  await button(form,'创建演示文稿').click();
  await form.waitFor({state:'hidden',timeout:8000});
  await button(main,'选择第 2 页').click();
  const original=history.at(-1);
  assert.equal(original.card.title,title);
  assert.equal(original.data.slides[0].title,title.replace('｜','\n'));
  const cell=(r,c)=>form.getByLabel('第 '+r+' 行第 '+c+' 列',{exact:true});
  async function paste(r,c,text){
    await cell(r,c).evaluate((input,text)=>{
      const data=new DataTransfer();
      data.setData('text/plain',text);
      input.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));
    },text);
  }
  const before=traffic();
  await button(main,'插入空白表格').click();
  await paste(1,1,'季度\t进展\t下次确认\r\n一季度\t"合同\n已签"\t数量\r\n二季度\t开通\t实际付款\r\n');
  await form.getByText('已粘贴 3 行 × 3 列').waitFor();
  assert.equal(await cell(4,1).count(),0);
  assert.equal(await cell(2,2).inputValue(),'合同\n已签');
  await paste(2,3,'2025\n=未执行');
  await paste(1,1,'a\tb\nc');
  assert.match(await form.getByRole('alert').innerText(),/列数不同/);
  assert.equal(await cell(1,1).inputValue(),'季度');
  const changed=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:8000});
  await button(form,'插入表格').click();
  await changed;
  const current=history.at(-1).data.slides;
  assert.deepEqual(current[1].table.rows,[['季度','进展','下次确认'],['一季度','合同\n已签','2025'],['二季度','开通','=未执行']]);
  assert.equal(current[1].notes,original.data.slides[1].notes);
  const ix=current.findIndex(s=>s.table?.sourceRange);
  await button(main,'选择第 '+(ix+1)+' 页').click();
  await button(main,'编辑图表或表格').click();
  const value=await cell(3,3).inputValue();
  await paste(3,3,'比率\t数量');
  assert.match(await form.getByRole('alert').innerText(),/超出原表范围/);
  assert.equal(await cell(3,3).inputValue(),value);
  await button(form,'取消').click();
  assert.deepEqual(traffic(),before);
});

test('an updated worksheet never silently replaces a previous range in a chapter draft',async t=>{
  const data=handoffSeeds(),sheet=handoffKey.slice(0,-1)+'3';
  data[3].card.revision=2;
  data[0].data.blocks=[{id:'r',title:'数据',text:'复核',links:[sheet],tables:{[sheet]:{
    sheetId:'b',name:'季度',range:'B13:D15',raw:false,title:'现金',revision:1}}}];
  const {page:p,form,history}=await open(t,data);
  await button(p,'继续研究工作').click();
  const main=visible(p);
  await main.getByText(/原表有新版本/).waitFor();
  await button(main,'选章成稿').click();
  await button(form,'创建文稿').click();
  await form.getByText(/选区或版本已变/).waitFor({timeout:7500});
  assert.equal(history.length,0);
  await form.getByRole('checkbox',{name:/插入所选表格区域/}).uncheck();
  await button(form,'创建文稿').click();
  await form.waitFor({state:'hidden'});
  assert.equal(history.at(-1).card.sources.find(s=>s.id===sheet).version,'2');
  assert.doesNotMatch(JSON.stringify(history.at(-1).data),/12\.50%/);
});

const handoffKey='6d729d62-2eda-44f5-9724-000000000000';
function handoffSeeds(){
  const fig=handoffKey.slice(0,-1)+'4';
  const cite=n=>({kind:'entry',id:fig,version:String(n),title:'同业图'});
  const card={links:[handoffKey]};
  return [
    {title:'二季度 / 报告',kind:'work',card:{state:'active',brief:'下次看单季现金',owner_label:'文婷',origin:'replay',category:'财报更新',links:[handoffKey.slice(0,-1)+'2']},
      data:{steps:[{id:'a',label:'复核',done:false}],blocks:[{id:'b',title:'用于交接',text:'未决的资金问题',links:[]}]}},
    {title:'同业/笔记',kind:'document',card:{...card,origin:'replay'},sources:[cite(1),cite(2)],data:{markdown:'# 本周结论\n\n收款仍需核实'}},
    {title:'公司更新',kind:'deck',card:{state:'done'},data:{markdown:'# 复盘现金流\n\n检验第二季度的现金余额'}},
    {...sheetForPublishing(),card},
    {title:'同业图',kind:'figure',card:{...card,revision:2},data:{figure:{title:'同业图',png:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='}}},
    {title:'助手未核对',kind:'document',card:{...card,origin:'assistant'},data:{markdown:'此内容不可默认导出'}},
    {title:'旧版别的工作',kind:'document',card:{archived:true},data:{}},
    {title:'其他成果夹',kind:'document',data:{markdown:'# 附表'}},
  ];
}
test('a deep-linked handoff opened before the directory arrives populates once without a retry or lost choice',async t=>{
  const seeds=handoffSeeds();
  seeds[0].data.blocks[0].links=[handoffKey.slice(0,-1)+'1'];
  const {page:p,form,traffic,history}=await open(t,seeds);
  let release;
  const ready=new Promise(resolve=>{release=resolve});
  let reads=0;
  await p.route(origin+root+'/workspace',async route=>{
    if(route.request().method()==='GET'){
      reads++;
      await ready;
    }
    return route.fallback();
  });
  const main=visible(p);
  try{
    await p.goto(app+'&section=record&id='+handoffKey,{waitUntil:'domcontentloaded'});
    await button(main,'打包交付').waitFor();
    assert.equal(await main.getByText('部分展示内容已归档或不再可见。').count(),0);
    assert.ok(await button(main,'生成笔记初稿').isDisabled());
    await button(main,'打包交付').click();
    await form.getByText('正在核对项目关联和版本…').waitFor();
    assert.doesNotMatch(await form.innerText(),/当前还没有|已选 0 份/);
  }finally{release()}
  await form.getByText('已选 4 份',{exact:true}).waitFor();
  await button(form,'清空').click();
  await form.getByText('已选 0 份',{exact:true}).waitFor();
  await button(form,'取消').click();
  await button(main,'生成笔记初稿').waitFor();
  assert.equal(reads,1);
  assert.equal(history.length,0);
  assert.ok(traffic().some(s=>s.endsWith(handoffKey)));
});

async function handoffContext(t,seeds=handoffSeeds()){
  const ctx=await open(t,seeds),p=ctx.page;
  await nav(p,'工作计划');
  await visible(p).getByLabel('查找工作或负责人').fill('文婷');
  await visible(p).getByTitle('二季度 / 报告',{exact:true}).click({timeout:3800});
  await button(visible(p),'打包交付').waitFor();
  const baseline=ctx.traffic();
  await button(visible(p),'打包交付').click();
  return {...ctx,p,baseline};
}

test('delivery package keeps the selected editions and order, editable files and checksums without promoting drafts',async t=>{
  const [{readFile},{createHash},{unzipSync,strFromU8}]=await Promise.all([import('node:fs/promises'),import('node:crypto'),import('fflate')]);
  const {form,p,baseline,traffic,history,create}=await handoffContext(t);
  await form.getByText('已选 4 份').waitFor({timeout:3200});
  assert.equal(await form.getByLabel('打包 助手未核对').isChecked(),false);
  assert.equal(await form.getByText(/更新可查/).count(),0);
  await button(form,'从其他成果补充').click();
  assert.equal(await form.getByLabel('打包 其他成果夹').count(),1);
  assert.equal(await form.getByText('旧版别的工作').count(),0);
  await button(form,'上移 公司更新').click();
  await form.getByLabel('打包 同业/笔记').uncheck();
  // Moving can skip an unchecked row. The second check restores its position.
  await button(form,'上移 季度原表').click();
  await button(form,'下移 季度原表').click();
  await form.getByLabel('打包 同业/笔记').check();
  await form.getByLabel(/附上已存试算/).check();
  assert.deepEqual(traffic(),baseline);
  const result=p.waitForEvent('download',{timeout:18000});
  await button(form,'下载 ZIP').click();
  await form.getByText(/已生成 4 份成果/).waitFor({timeout:15000});
  const dl=await result;
  assert.doesNotMatch(dl.suggestedFilename(),/[\\/]/);
  const files=unzipSync(new Uint8Array(await readFile(await dl.path())));
  const xml=(file,key)=>strFromU8(unzipSync(files[file])[key]);
  const receipt=JSON.parse(strFromU8(files['versions.json']));
  assert.equal(Object.keys(files).length,6);
  assert.deepEqual(receipt.files.map(x=>x.kind),['deck','document','sheet','figure']);
  const [pptx,docx,xlsx,png]=receipt.files;
  for(const part of [receipt.cover,...receipt.files]){
    assert.equal(createHash('sha256').update(files[part.name]).digest('hex'),part.sha256);
    assert.doesNotMatch(part.name,/[\\/]/);
  }
  assert.equal(png.revision,2);
  assert.match(xml(pptx.name,'ppt/slides/slide1.xml'),/复盘现金流/);
  assert.match(xml(docx.name,'word/document.xml'),/收款仍需核实/);
  assert.match(xml(xlsx.name,'xl/worksheets/sheet1.xml'),/<f>B1<\/f>/);
  assert.match(xml(receipt.cover.name,'word/document.xml'),/未决的资金问题/);
  assert.match(xml(receipt.cover.name,'word/document.xml'),/尚待核实 · 1 项[\s\S]*复核/);
  assert.match(xml(receipt.cover.name,'word/_rels/document.xml.rels'),/section=source.*%2F2/);
  assert.equal(traffic().slice(baseline.length).filter(x=>x.includes('?revision=')).length,4);
  assert.equal(history.length,0);
  await button(form,'留存交接清单').click();
  const saved=await create('交接记录');
  assert.equal(saved.card.kind,'document');
  assert.equal(saved.card.origin,'replay');
  assert.equal(saved.card.sources.length,5);
  assert.equal(saved.card.sources.at(-1).version,'2');
  assert.ok(!JSON.stringify(saved.data).includes('助手未核对'));
});

test('the work filter includes one-sided associations without redundant project requests',async t=>{
  const {page:p,history,traffic}=await open(t,handoffSeeds());
  await nav(p,'文件与成果');
  const page=visible(p);
  await page.getByText('其他成果夹',{exact:true}).waitFor();
  const before=traffic();
  await page.getByLabel('按研究对象或工作筛选',{exact:true}).selectOption(handoffKey);
  assert.equal(await page.getByTitle('公司更新',{exact:true}).count(),1);
  assert.equal(await page.getByTitle('同业/笔记',{exact:true}).count(),1);
  assert.equal(await page.getByText('其他成果夹',{exact:true}).count(),0);
  assert.deepEqual(traffic(),before);
  assert.equal(history.length,0);
});

test('handoff fails as a unit on changed identity, lets the analyst deselect, never downloads a partial bundle',async t=>{
  const seeds=handoffSeeds();
  seeds[1].sources=[seeds[1].sources[0]];
  const {p,form,traffic,history}=await handoffContext(t,seeds);
  assert.match(await form.innerText(),/同业图 · v1 → v2/);
  await button(form,'清空').click();
  assert.equal(await button(form,'下载 ZIP').isEnabled(),false);
  await form.getByLabel('打包 同业图').check();
  const key=handoffKey.slice(0,-1)+'4',files=[];
  p.on('download',dl=>files.push(dl));
  await p.route(origin+root+'/workspace/'+key+'?revision=2',route=>route.fulfill({json:{id:key,kind:'figure',revision:3,digest:'wrong'}}));
  await button(form,'下载 ZIP').click();
  await form.getByRole('alert').filter({hasText:/所选版本已变化/}).waitFor({timeout:5200});
  assert.equal(files.length,0);
  assert.equal(history.length,0);
  await button(form,'取消').click();
});

function sheetForPublishing(){
  const source={title:'经营现金',ref:'FY25 · 公司原报',url:'https://example.org/cash'},
    skipped={title:'未选业务',ref:'分部表',url:'https://example.org/other'};
  const cells={A1:{raw:'不应被带出'},B1:{raw:'-4407',kind:'source',source},C1:{raw:'8800',kind:'source',source:skipped},
    B13:{raw:'期间'},C13:{raw:'预测'},D13:{raw:'占比'},
    B14:{raw:'000002'},C14:{raw:'=B1'},D14:{raw:'=1/8',format:{number:'percent',decimals:2}},
    B15:{raw:'Q3'},C15:{raw:'430',kind:'source',source},D15:{raw:'0.06',format:{number:'percent',decimals:2}},
    M36:{raw:'分部表尾'}};
  return {kind:'sheet',title:'季度原表',sources:[
    {kind:'web',id:'cash',title:'本期原报',url:'https://example.org/filing'},
    {kind:'web',id:'unrelated',title:'其他年度',url:'https://example.org/other'},
    {kind:'web',id:'invalid',title:'无效链接',url:'javascript:void(0)'}
  ],data:{format:'finsight.sheet.v1',active:'b',
    sheets:[{id:'b',name:'季度',cells,rows:90,cols:17,widths:{},heights:{},charts:[],scenarios:[],sources:[source,skipped]}]}};
}

async function selectTable(t,kind){
  const context=await open(t,[{kind,title:'现金跟踪交付',data:{}},sheetForPublishing()]);
  const {page:p}=context;
  await nav(p,'文件与成果');
  await p.getByRole('tabpanel',{name:'文件与成果',exact:true}).getByText('现金跟踪交付',{exact:true}).first().click();
  await button(visible(p),'插入图片或项目数据').click({timeout:10000});
  await p.getByRole('combobox',{name:'从项目中读取'}).selectOption({label:'季度原表 · v1'});
  await p.getByRole('button',{name:/季度原表.*季度.*选择区域/}).click({timeout:4500});
  const range=p.getByRole('dialog',{name:'选择表格区域'});
  await range.waitFor({timeout:5400});
  return {...context,range,area:range.getByLabel('工作表区域',{exact:true}),
    cell:key=>range.locator('[data-cell="'+key+'"]'),format:range.getByLabel('插入数字格式')};
}

test('publishing a selected region preserves number styles, references, original grid coordinates and one edition',async t=>{
  const {page:p,history,traffic,range,area,cell,format}=await selectTable(t,'deck');
  const before=traffic();
  await range.getByLabel('快速选择数据区').selectOption('M36');
  assert.equal(await cell('M36').innerText(),'分部表尾');
  await area.fill('B13：Z999');
  assert.ok(await button(range,'插入选区').isDisabled());
  await area.fill('B13：D15');
  await cell('B13').click();
  await cell('D15').click({modifiers:['Shift']});
  assert.equal(await area.inputValue(),'B13:D15');
  assert.equal(await range.locator('[data-selected=true]').count(),9);
  assert.equal(await cell('C14').innerText(),'-4,407');
  assert.equal(await cell('D14').innerText(),'12.50%');
  await format.selectOption('raw');
  assert.equal(await cell('D14').innerText(),'0.125');
  await format.selectOption('display');
  await range.getByLabel('插入表格标题').fill('余量预测');
  await range.getByText(/附上原始资料链接/).click();
  assert.equal(await range.getByRole('checkbox').count(),2);
  await range.getByLabel('本期原报').check();
  assert.deepEqual(traffic(),before);
  const put=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:6500});
  await button(range,'插入选区').click();
  await put;
  assert.equal(history.length,1);
  const {data,card}=history[0];
  assert.equal(data.slides.length,1);
  const {table}=data.slides[0];
  assert.equal(table.title,'余量预测');
  assert.equal(table.sourceRange,'B13:D15');
  assert.match(table.sources[0].url,/section=source&id=entry%2F.*%2F1$/);
  assert.equal(table.sources.at(-1).url,'https://example.org/filing');
  assert.doesNotMatch(JSON.stringify(table),/其他年度|javascript:/);
  assert.deepEqual(table.rows,[['期间','预测','占比'],['000002','-4,407','12.50%'],['Q3','430','6.00%']]);
  assert.deepEqual(Object.keys(table.sourceCells),['C15']);
  assert.ok(table.sources.some(s=>s.title==='经营现金'));
  assert.doesNotMatch(JSON.stringify(table),/分部表|不应被带出/);
  assert.equal(card.sources[0].id,table.originId);
  assert.equal(card.sources[0].version,'1');
});

test('document insert from the same workbook exports only the dragged range in raw mode',async t=>{
  const {page:p,history,traffic,range,area,cell,format}=await selectTable(t,'document');
  const before=traffic();
  await range.getByLabel('快速选择数据区').selectOption('B13:D15');
  await cell('B13').dragTo(cell('D14'));
  assert.equal(await area.inputValue(),'B13:D14');
  await format.selectOption('raw');
  assert.deepEqual(before,traffic());
  const put=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:6500});
  await button(range,'插入选区').click();
  await put;
  const body=JSON.stringify(history.at(-1).data);
  assert.match(body,/0\.125/);
  assert.match(body,/B13:D14/);
  assert.doesNotMatch(body,/Q3|分部表尾|未选业务|不应被带出/);
  assert.equal(history.at(-1).card.sources.length,1);
});

test('a folder keeps one editable office file and rejects stale autosave without reloading other work',async t=>{
  const {page:p,create,traffic,reject,history}=await open(t);
  await nav(p,'文件与成果');
  await button(p,'新建文件夹').click();
  const folder=await create('访谈笔记');
  await visible(p).getByText('访谈笔记',{exact:true}).first().waitFor();
  await button(visible(p),'新建文稿').click();
  const doc=await create('客户访谈');
  assert.deepEqual(doc.card.links,[folder.id]);
  const editor=visible(p).locator('.ProseMirror[contenteditable=true]').first();
  await editor.waitFor({timeout:18000});
  await editor.fill('首轮记录');
  await visible(p).locator('.adk-filebar').getByRole('button',{name:'v2',exact:true}).waitFor();
  const base=traffic();
  const count=history.length;
  reject();
  await editor.fill('未合并的修订');
  await visible(p).getByRole('alert').filter({hasText:'另一窗口'}).waitFor();
  assert.match(await editor.textContent(),/未合并的修订/);
  assert.equal(history.length,count);
  assert.deepEqual(traffic(),base);
  assert.ok(await button(visible(p),'保存').isDisabled());
});

test('peer choice is local, annual filters keep TTM separate, export pins zero, dates and citations after compaction',async t=>{
  const {page:p,form,state,requests,history,traffic}=await open(t);
  const fallback=state.extra;
  const names=['AA','BB','CC','DD'];
  state.extra=u=>{
    const path=u.pathname;
    if(path.endsWith('/companies'))return {items:names.map(ticker=>({entity_id:ticker,ticker,name:ticker+' Corp'})),sectors:[],next_offset:null};
    if(path.endsWith('/entity-coverage'))return Object.fromEntries(names.map(n=>[n,['financial','original']]));
    if(/\/companies\/[A-D]{2}\/(data|cash-flows)$/.test(path)){
      const who=path.split('/').at(-2);
      const point={period_start:'2024-01-01',period_end:'2024-12-31',form:'10-K',filed_at:'2025-02-03',
        source_id:'doc-'+who,source_sha256:who.toLowerCase()[0].repeat(64),report_end:'2024-12-31',
        taxonomy:'us-gaap',concept:'NetCashProvidedByUsedInOperatingActivities',slot:'operating',label:'Cash flow',unit:'USD',
        account_path:'cashflow/operating/net',account_labels:['现金流量表','经营活动'],value:who==='AA'?12000000:0};
      const items=[point,
        {...point,period_start:'2023-07-02',period_end:'2024-06-29',report_end:'2025-06-30',
          filed_at:'2025-07-25',form:'10-Q/A',value:61000000},
        {...point,period_start:'2024-07-01',period_end:'2025-06-30',report_end:'2025-06-30',
        filed_at:'2025-07-25',form:'10-Q',value:87000000},{...point,label:'Plant',concept:'Plant'+who,slot:'purchase',value:-3000000}];
      return {release:'edition-1',items,total:items.length,parsed:2,available:2,next_offset:null};
    }
    return fallback(u);
  };
  const reads=()=>requests.filter(u=>/\/companies\/.+\/(data|cash-flows)$/.test(u.pathname));
  await p.getByLabel('数据与资料',{exact:true}).click();
  await button(p.locator('.adk-menu:visible'),'实体数据').click();
  const frame=p.locator('.ed.statements:visible');
  const ctrl=name=>frame.getByRole('combobox',{name,exact:true});
  await frame.locator('thead').getByText('滚动十二个月').first().waitFor();
  assert.equal(await frame.locator('thead').getByText('滚动十二个月').count(),2);
  await ctrl('口径').selectOption('全年');
  const base=traffic();
  await button(frame,'同业对比 ＋').click();
  await form.getByText('BB Corp · BB',{exact:true}).click();
  await form.getByText('CC Corp · CC',{exact:true}).click();
  assert.ok(await form.getByRole('checkbox',{name:'DD Corp · DD'}).isDisabled());
  await form.getByRole('checkbox',{name:'CC Corp · CC'}).uncheck();
  assert.equal(reads().length,1);
  await button(form,'对比 2 家').click();
  await frame.locator('thead').getByText('BB · 全年',{exact:true}).waitFor();
  assert.equal(reads().length,2);
  assert.deepEqual(reads().map(u=>u.pathname.split('/').at(-2)),['AA','BB']);
  assert.equal(await frame.locator('thead small').count(),2);
  await ctrl('数据').selectOption('标准科目');
  await frame.locator('thead').getByText('BB · 全年',{exact:true}).waitFor();
  assert.equal(reads().length,4);
  assert.ok(reads().slice(2).every(u=>u.searchParams.get('view')==='statement'&&u.searchParams.get('account')==='cashflow'));
  await ctrl('数据').selectOption('原表列示');
  await frame.locator('thead').getByText('BB · 全年',{exact:true}).waitFor();
  assert.equal(await ctrl('口径').inputValue(),'全年');
  await button(frame,'写入工作簿').click();
  await button(form,'全选筛选结果').click();
  await form.getByText(/5 列 × 2 行 · 4 个有值/).waitFor();
  const skip=form.getByRole('checkbox',{name:/略过所选期间/});
  await skip.uncheck();
  await form.getByText(/7 列 × 2 行 · 4 个有值/).waitFor();
  await skip.check();
  await form.getByRole('checkbox',{name:/标记为历史回放/}).check();
  await form.locator('input[type=date]').fill('2024-12-31');
  assert.ok(await button(form,'创建工作簿').isDisabled());
  await form.locator('input[type=date]').fill('2025-02-10');
  assert.equal(reads().length,4);
  assert.deepEqual(traffic(),base);
  await button(form,'创建工作簿').click();
  await form.waitFor({state:'hidden'});
  assert.equal(history.at(-1).card.origin,'replay');
  const {rows,sourceCells}=history.at(-1).data.seed;
  assert.deepEqual(rows[1].slice(1),[12,0,-3,-3]);
  assert.match(sourceCells.C2.ref,/doc-BB/);
  assert.match(sourceCells.E2.ref,/PlantBB/);
  assert.ok(!sourceCells.F2);
  assert.equal(reads().length,4);
});

test('switching among loaded models, a memo and a deck reuses each saved edition without GETs or saves',async t=>{
  const entries=['现金计划原表','年度预测','讨论稿','内部汇报','原假设','替代预算','讨论稿二','对照版','去年的预测','首版现金流'].map((title,i)=>{
    const kind=['sheet','sheet','document','deck'][i%4];
    const data=kind==='sheet'?{seed:{title,rows:Array.from({length:80},(_,r)=>Array.from({length:12},(_,c)=>c?r*100+c:'科目 '+r))}}:
      kind==='document'?{markdown:'# 讨论稿\n\n'+('避免混用历史基期和本年现金。\n\n').repeat(36)}:{};
    return {title,kind,data};
  });
  const {page:p,traffic,history}=await open(t,entries);
  const tab=title=>p.getByRole('tab',{name:title,exact:true});
  const active=title=>p.getByRole('tabpanel',{name:title,exact:true});
  await nav(p,'文件与成果');
  for(const {title,kind} of entries){
    if(!await active('文件与成果').isVisible()) await tab('文件与成果').click();
    await visible(p).getByText(title,{exact:true}).first().click();
    const el=active(title);
    await el.waitFor();
    await el.locator(kind==='sheet'?'.fsx-root':'.fp-editor').first().waitFor({timeout:12000});
  }
  const before=traffic();
  const samples=[];
  await p.evaluate(()=>{
    window.frameSamples=[];
    document.addEventListener('click',e=>{
      const tab=e.target.closest('[role="tab"]');
      if(!tab)return;
      const start=performance.now();
      const check=()=>{
        if(tab.getAttribute('aria-selected')==='true'&&document.querySelector('.adk-window:not([hidden])')?.getAttribute('aria-label')===tab.title)
          window.frameSamples.push(Math.round(performance.now()-start));
        else if(performance.now()-start<2500)requestAnimationFrame(check);
      };
      requestAnimationFrame(check);
    },true);
  });
  const targets=['研究首页',...entries.map(e=>e.title),'文件与成果','讨论稿','年度预测','研究首页'];
  for(const title of targets) {
    const start=Date.now();
    await tab(title).click({timeout:5500});
    await active(title).waitFor({timeout:5500});
    await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    samples.push(Date.now()-start);
  }
  const frames=await p.evaluate(()=>window.frameSamples);
  t.diagnostic('click to selected tab at animation frame, ms: '+frames.join(', '));
  assert.equal(frames.length,targets.length);
  t.diagnostic('switch, including automation and two frames, ms: '+samples.join(', '));
  assert.deepEqual(traffic(),before);
  assert.equal(history.length,0);
});

test('a saved workbook link opens the named edition with no dependency on a citation, and compares to the live head',async t=>{
  const book=sheetForPublishing();
  const {page:p,history,traffic}=await open(t,[book]);
  const ref='6d729d62-2eda-44f5-9724-000000000000';
  const href=app+'&section=source&id='+encodeURIComponent('entry/'+ref+'/1');
  await p.goto(href);
  const saved=p.getByRole('tabpanel',{name:'季度原表 · v1',exact:true});
  await saved.locator('.fsx-root').waitFor({timeout:12000});
  assert.equal(await button(saved,'创建图表').count(),0);
  assert.equal(await button(saved,'新增工作表').count(),0);
  assert.equal(traffic().filter(x=>x.includes('/'+ref)).length,1);
  assert.ok(traffic().some(x=>x.endsWith('/'+ref+'?revision=1')));
  await button(saved,'内容与引用').click();
  await saved.getByText('当时的依据').or(saved.getByText('资料信息')).first().waitFor();
  await button(saved,'按原版式查阅').click();
  await button(saved,'对照当前版').click();
  const head=p.getByRole('tabpanel',{name:'季度原表',exact:true});
  await head.locator('.fsx-root').waitFor({timeout:8400});
  assert.equal(await visible(p).count(),2);
  assert.equal(await button(head,'创建图表').count(),1);
  assert.equal(await button(saved,'新增工作表').count(),0);
  assert.deepEqual(history,[]);
  assert.equal(traffic().filter(x=>x.includes('/'+ref)).length,2);
  await p.goto(app+'&section=source&id='+encodeURIComponent('entry/'+ref+'/2'));
  await p.getByText('返回的文件和固定版本不符。').waitFor({timeout:5200});
  assert.equal(await p.locator('.fsx-root').count(),0);
});

test('a historical document stays read only while the live edition changes directly beside it',async t=>{
  const {page:p,history,traffic}=await open(t,[{kind:'document',title:'当时的假设',data:{markdown:'# 收入核对\n\n只是初步判断'}}]);
  const ref='6d729d62-2eda-44f5-9724-000000000000';
  const saved=p.getByRole('tabpanel',{name:'当时的假设 · v1',exact:true});
  await p.goto(app+'&section=source&id='+encodeURIComponent('entry/'+ref+'/1'));
  const doc=saved.locator('.ProseMirror[contenteditable=false]').first();
  await doc.waitFor({timeout:9200});
  await button(saved,'对照当前版').click();
  const current=p.getByRole('tabpanel',{name:'当时的假设',exact:true}).locator('.ProseMirror[contenteditable=true]').first();
  await current.waitFor({timeout:6500});
  const put=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:6500});
  await current.fill('本期已重估');
  await put;
  assert.equal(history.length,1);
  assert.equal(history[0].id,ref);
  assert.match(await doc.innerText(),/只是初步判断/);
  assert.equal((await current.innerText()).trim(),'本期已重估');
  assert.equal(traffic().filter(x=>x.endsWith('/'+ref+'?revision=1')).length,1);
});

test('changing associations stays on the edited page, retains undo, and adds a page after it with no extra reads',async t=>{
  const {page:p,form,traffic,history}=await open(t,[{kind:'deck',title:'季度观点',data:{markdown:'# 起点\n\n口径\n\n---\n\n# 复核\n\n为什么出现差异'}}]);
  await nav(p,'文件与成果');
  const deckRow=visible(p).locator('.adk-library').getByText('季度观点',{exact:true});
  await deckRow.waitFor({state:'visible'});
  assert.ok((await deckRow.boundingBox())?.width>20);
  await deckRow.click();
  const panel=visible(p),heading=panel.getByLabel('幻灯片标题');
  await button(panel,'选择第 2 页').click({timeout:12000});
  const before=traffic();
  const commit=async action=>{
    const next=p.waitForResponse(r=>r.request().method()==='PUT'&&r.url().endsWith('/workspace'),{timeout:7000});
    await action();
    assert.equal((await next).status(),200);
    await panel.getByText('已保存',{exact:true}).waitFor();
  };
  await commit(()=>heading.fill('两笔误差'));
  await button(panel,'编辑标题与关联').click();
  await form.getByLabel('摘要',{exact:true}).fill('滚动十二个月的判断');
  await commit(()=>button(form,'保存变更').click());
  await form.waitFor({state:'hidden'});
  assert.equal(history.at(-1).data,undefined);
  assert.equal(await heading.inputValue(),'两笔误差');
  await button(panel,'撤销').click();
  assert.equal(await heading.inputValue(),'复核');
  await button(panel,'重做').click();
  await commit(()=>button(panel,'新增幻灯片').click());
  assert.equal(await button(panel,'选择第 3 页').getAttribute('aria-pressed'),'true');
  assert.equal(history.at(-1).card.brief,'滚动十二个月的判断');
  assert.equal(history.at(-1).data.slides[1].title,'两笔误差');
  assert.deepEqual(traffic(),before);
});

for(const mode of ['missing','complete'])test('annual budget links original cells, tests both year bases and keeps '+mode+' assumptions',async t=>{
  const key=i=>'6d729d62-2eda-44f5-9724-00000000000'+i;
  const cells=Object.fromEntries(Object.entries({A1:'2025E · 亿美元',B1:'最初预算',C1:'修正稿',B2:'200',B3:'180',C2:'=B2+10',C3:'=B3+20',B14:'15'}).map(([k,raw])=>[k,{kind:raw.startsWith('=')?'formula':'input',raw}]));
  const raw=[...cashSeries().map(x=>x.line),'2024Q3\t2024-10-27\t354\t141\thttps://example.org/q3'].join('\n');
  const seeds=[
    {title:'星海',kind:'subject',data:{},card:{category:'公司'}},
    {title:'两版预算',kind:'sheet',card:{links:[key(0)]},data:{format:'finsight.sheet.v1',active:'one',sheets:[{name:'计划',id:'one',rows:25,cols:8,widths:{},heights:{},charts:[],scenarios:[],cells}]}},
    {title:'上年模型',kind:'document',card:{origin:'replay',category:'现金预测复盘',links:[key(0)]},data:{cashPlan:{subject:key(0),raw,validation:2,test:2,choice:0,inputs:['0','0','0','0']}}},
    {title:'尚有分歧',kind:'claim',card:{state:'review',links:[key(0)],brief:'核对客户直购'},data:{}}
  ];
  const {page:p,history,traffic}=await open(t,seeds,fundingCycle);
  const field=n=>p.getByLabel(n,{exact:true});
  await p.getByRole('button',{name:/年度资金复核/}).click();
  await field('预算研究对象').selectOption(key(0));
  await field('预算工作簿').selectOption(key(1));
  await button(p,'查看取值位置').click();
  await field('工作簿金额单位').selectOption('百万美元');
  await button(p,'按公式带入').click();
  await p.getByText(/金额单位和工作表/).first().waitFor();
  await field('工作簿金额单位').selectOption('亿美元');
  await button(p,'按公式带入').click();
  await p.getByText(/净变化 -10 亿美元/).waitFor();
  await field('上年预测').selectOption(key(2));
  await button(p,'带入全年缺口').click();
  await p.getByText(/换基期后方向反转/).waitFor();
  await button(p,'引用尚有分歧').click();
  const count=traffic().length;
  await field('反方意见与待核事项').fill('暂未核实客户付款，金额只用于情景。');
  if(mode==='complete'){
    for(const [name,value] of Object.entries({'增量设备数量':'10000','每台采购成本':'10','配套工程投入':'2','客户直接购买':'2','非现金租赁取得':'12','购建应付款净增加':'3','购建预付款净增加':'1','新增客户经营回款':'5','新增经营现金支出':'1'}))await field(name).fill(value);
    await p.getByText(/请排除重复扣除/).waitFor();
    assert.equal(await button(p,'另存复核稿').isEnabled(),false);
    await field('非现金租赁取得').fill('1');
    await p.getByText(/新增付现 7/).waitFor();
  }
  assert.equal(traffic().length,count);
  await button(p,'另存复核稿').click();
  await button(p,'查看复核稿').waitFor();
  const saved=history.at(-1);
  assert.equal(saved.card.sources.length,3);
  assert.match(saved.card.sources[0].locator,/B2.*B3.*C2.*C3.*B14/);
  assert.equal(saved.data.budgetCase.versions[1].oc,'200');
  assert.match(saved.data.markdown,mode==='missing'?/暂不计算新增项目总缺口/:/缺口 13，.*变化 \+3/);
  await p.reload();
  await field('已存年度复核').selectOption(saved.id);
  await button(p,'载入复核初版').click();
  await button(p,'查看复核稿').waitFor();
  if(mode==='missing'){
    await button(p,'准备独立复核').click();
    const q=await field('研究问题').inputValue();
    assert.match(q,/星海 2025/);
    assert.doesNotMatch(q,/修正稿|210|暂未核实客户付款/);
    assert.equal(history.length,1);
  }else{
    await button(p,'生成公式工作簿').click();
    await p.waitForURL(/section=record/);
    assert.equal(history.length,2);
    const book=history.at(-1);
    assert.equal(book.card.sources[0].id,saved.id);
    assert.match(book.data.sheets[0].cells.B29.raw,/B27-B28/);
  }
});

function cashSeries(){
  // The two components grow linearly. Only the rolling driver extrapolator
  // returns the exact held-out values, without reading their releases.
  const list=[];
  let cash=0,cap=0;
  for(let i=0;i<10;i++){
    if(i%4===0){cash=0;cap=0}
    cash+=100+i*2;cap+=20+i*3;
    const year=2022+Math.floor(i/4),q=i%4+1;
    const end=year+['-03-31','-06-30','-09-30','-12-31'][i%4];
    const date=q===4?(year+1)+'-01-27':year+['-04-27','-07-27','-10-27'][i%4];
    list.push({end,q,year,date,cash,cap,line:[year+'Q'+q,date,cash,cap,'https://example.org/report/'+i,'原件 '+i].join('\t')});
  }
  return list;
}
test('cash outlook from home isolates future outcomes, checks missing and stale data and preserves a pinned report',async t=>{
  const {page:p,history,traffic}=await open(t);
  await p.getByRole('button',{name:/扩建现金预测/}).click();
  const field=n=>p.getByLabel(n,{exact:true}), input=field('累计原表');
  const raw=cashSeries().map(v=>v.line);
  await field('预测主体').fill('甲公司');
  await input.fill(raw.filter((_,i)=>i!==6).join('\n'));
  await p.getByText(/应为2023Q3/).waitFor();
  await input.fill(raw.join('\n').replace('2023-04-27','2024-06-30'));
  await p.getByText(/没有提前齐备/).waitFor();
  await input.fill(raw.join('\n'));
  await p.getByRole('heading',{name:/验证期选择.*购建趋势/}).waitFor();
  const before=traffic().length;
  const test=p.getByRole('row',{name:/^2024Q2 测试/});
  assert.match(await test.innerText(),/71\s+71\s+0/);
  await input.fill(raw.join('\n').replace('2024-07-27\t234','2024-07-27\t224'));
  assert.match(await test.innerText(),/71\s+61\s+-10/);
  await p.getByRole('heading',{name:/验证期选择.*购建趋势/}).waitFor();
  await field('交付量变化 %').fill('10');
  await field('采购单价变化 %').fill('-10');
  await field('净递延付款').fill('100');
  await p.getByText(/递延金额不能超过/).waitFor();
  await field('净递延付款').fill('4');
  await field('情景基准').selectOption('0');
  await field('假设依据与下次核对事项').fill('复核设备付款');
  assert.equal(traffic().length,before);
  await button(p,'保存预测底稿').click();
  await button(p,'查看预测底稿').waitFor();
  assert.ok(await button(p,'核对并锁定预测').isDisabled());
  assert.equal(history.length,1);
  assert.equal(history[0].card.sources.length,10);
  assert.match(history[0].data.markdown,/研究员另选方法/);
  assert.match(history[0].data.markdown,/情景 78.38/);
  await p.reload();
  await field('已存现金预测').selectOption(history[0].id);
  await button(p,'读取初版').click();
  await button(p,'查看预测底稿').waitFor();
  assert.equal(await field('净递延付款').inputValue(),'4');
  await button(p.locator('.adk-headlinks'),'模型').click()
  await button(p,'转为工作簿').click()
  await button(p,'模型检验').waitFor()
  assert.equal(history[1].data.sheets[0].cells.B8.raw,'4')
  assert.equal(history[1].card.sources[0].id,history[0].id)
});
test('cash outlook loads original columns once, ignores late comparative rows and appends a cited quarter',async t=>{
  const rows=cashSeries().flatMap(({end,year,date,cash,cap},i)=>['NetCashProvidedByUsedInOperatingActivities','PaymentsToAcquirePropertyPlantAndEquipment'].map((concept,k)=>({
    id:'row'+i+'-'+k,source_id:'source'+i,entity_id:'co',form:'10-Q',accession:'0000001234-24-00000'+i,
    concept,period_start:year+'-01-01',period_end:end,report_end:end,taxonomy:'us-gaap',unit:'USD',value:String([cash,cap][k]*1e6),filed_at:date})));
  rows.push({...rows[0],report_end:'2024-03-31',value:'991'});
  const {page:p,requests}=await open(t,[],(u,other)=>{
    if(u.pathname.endsWith('/companies'))return {items:[{name:'样本',ticker:'ABC',entity_id:'co'}],next_offset:null};
    if(u.pathname.endsWith('/companies/co/data'))return {items:rows,total:rows.length,next_offset:null,release:'version'};
    return other;
  });
  await nav(p,'跟踪与复盘');
  await button(p,'扩建现金预测').click();
  await button(p,'选择数据库公司').click();
  await p.getByLabel('数据库公司',{exact:true}).fill('样本 · ABC');
  await button(p,'读取现金流量表').click();
  await p.getByText('补录 2024Q3 原表').click();
  for(const [key,v] of Object.entries({'资料齐备日期':'2024-10-30','本年累计经营现金':'354','本年累计现金购建':'141','原表网址':'https://example.org/q3','申报号或定位':'q3'}))await p.getByLabel(key,{exact:true}).fill(v);
  await button(p,'追加当期并重算').click();
  await p.getByText('补录 2024Q4 原表').waitFor();
  assert.equal(requests.filter(x=>x.pathname.endsWith('/companies/co/data')).length,1);
});

test('new disclosure review keeps the old view, attributes errors, checks net guidance and isolates financing',async t=>{
  let oc=0,cap=0
  const rows=Array.from({length:11},(_,i)=>{
    const year=2022+Math.floor(i/4),k=i%4
    if(!k){oc=0;cap=0}
    oc+=i<4?100:i<8?120:[150,135,110][k]
    cap+=i<4?50:i<8?70:[100,115,250][k]
    const period_end=year+['-03-31','-06-30','-09-30','-12-31'][k]
    const filed_at=k===3?(year+1)+'-02-01':year+['-04-25','-07-31','-10-30'][k]
    return ['NetCashProvidedByUsedInOperatingActivities','PaymentsToAcquirePropertyPlantAndEquipment'].map((concept,j)=>({
      concept,period_end,filed_at,entity_id:'co',id:'x'+i+'-'+j,source_id:'m'+i,accession:'0000001234-24-'+String(i).padStart(6,'0'),
      taxonomy:'us-gaap',form:k===3?'10-K':'10-Q',period_start:year+'-01-01',unit:'USD',value:String((j?cap:oc)*1e6),report_end:period_end}))
  }).flat()
  const {page:p,requests,history}=await open(t,[{kind:'claim',title:'扩建缺口会收窄吗',card:{revision:3,next_check:'新付款何时落地'}}],(u,other)=>{
    if(u.pathname.endsWith('/companies'))return {items:[{name:'样本',ticker:'ABC',entity_id:'co'}],next_offset:null}
    if(u.pathname.endsWith('/companies/co/data'))return {items:rows,total:rows.length,next_offset:null,release:'batch'}
    return other
  })
  const field=name=>p.getByLabel(name,{exact:true})
  await nav(p,'跟踪与复盘')
  await button(p,'新披露复核').click()
  await field('原判断或底稿').selectOption({index:1})
  await button(p,'选择数据库公司').click()
  await field('复核公司').selectOption('co')
  await button(p,'读取最新原表').click()
  await field('上次研究截至').selectOption('2024Q1')
  const txt=async()=>visible(p).innerText()
  assert.match(await txt(),/2024Q3\s+46\s+-140\s+-186\s+-34\s+-152/)
  assert.match(await txt(),/2024Q3\s+110\s+250\s+-140\s+-120\s+-20/)
  await field('前三季出售及激励回款').fill('25')
  await field('全年净购建指引').fill('555')
  await field('指引原件网址').fill('https://example.org/q3')
  assert.match(await txt(),/全年约 -16/)
  await p.getByText('补充披露或事件 · 单列，不并入现金流').click()
  await field('公开日').fill('2024-03-12')
  await field('原件网址').fill('https://example.org/event')
  await field('事件及影响').fill('融资 200')
  await field('哪些假设要改，哪些仍待核实').fill('核实付款集中度')
  const agree=p.getByRole('checkbox',{name:/按历史回放保存/}),save=button(p,'另存增量复核稿')
  await agree.check();await save.click()
  await p.getByText(/补充事件请填写/).waitFor()
  assert.equal(history.length,0)
  await field('公开日').fill('2024-12-01')
  await agree.check();await save.click()
  await button(p,'查看增量复核稿').waitFor()
  const {card,data}=history[0]
  assert.equal(history.length,1)
  assert.equal(card.origin,'replay')
  assert.equal(card.sources[0].version,'3')
  assert.equal(card.sources.length,14)
  assert.match(data.markdown,/融资 200/)
  assert.match(data.markdown,/全年约 -16/)
  assert.match(data.markdown,/新付款何时落地/)
  assert.equal(requests.filter(r=>r.pathname.endsWith('/companies/co/data')).length,1)
})

test('new disclosure requires the original narrow equipment line and can append an unindexed filing',async t=>{
  const entries=cashSeries().flatMap(({year,end,cash,cap,date},i)=>['NetCashProvidedByUsedInOperatingActivities','PaymentsToAcquireProductiveAssets'].map((concept,k)=>({
    id:'row'+i+'-'+k,source_id:'source'+i,entity_id:'co',form:'10-Q',accession:'0000001234-24-00000'+i,
    concept,period_start:year+'-01-01',period_end:end,report_end:end,taxonomy:'us-gaap',unit:'USD',value:String([cash,cap][k]*1e6),filed_at:date})))
  let narrow=false
  const {page:p,requests}=await open(t,[],(u,other)=>{
    if(u.pathname.endsWith('/companies'))return {items:[{name:'样本',ticker:'ABC',entity_id:'co'}],next_offset:null}
    if(u.pathname.endsWith('/companies/co/data')){
      const items=u.searchParams.get('view')==='statement'?entries:entries.map(r=>({...r,statement_release_sha256:'release',
        statement_occurrences:[{source_id:'filing-'+r.id,locator:'f-30',displayed:'-'+r.value,statement:'cashflow',is_current:1,in_label:0,dimensions:[],
          raw_label:narrow?'Purchases of property and equipment':'Purchases of property, equipment and intangible assets'}]}))
      return {items,total:items.length,next_offset:null,release:'release'}
    }
    return other
  })
  await nav(p,'跟踪与复盘')
  await button(p,'新披露复核').click()
  await button(p,'选择数据库公司').click()
  await p.getByLabel('复核公司',{exact:true}).selectOption('co')
  await button(p,'读取最新原表').click()
  await p.getByText(/生产性资产可能包含/).waitFor()
  narrow=true
  await button(p,'读取最新原表').click()
  await p.getByText(/补充下一期 · 2024Q3/).click()
  for(const [k,v] of Object.entries({'原表公开日':'2024-10-30','年初至今经营现金':'354','年初至今毛购建':'141','申报原件网址':'https://example.org/q3','申报号与行名':'10-Q 购建'}))await p.getByLabel(k,{exact:true}).fill(v)
  await button(p,'追加并核对').click()
  await p.getByText(/补充下一期 · 2024Q4/).waitFor()
  await p.getByLabel('上次研究截至').selectOption('2024Q1')
  await p.getByText(/可检验 2 季/).waitFor()
  assert.equal(requests.filter(r=>r.pathname.endsWith('/companies/co/data')).length,4)
})

function quarterFixture(fiscal=1,short=false){
  const facts={}
  const tags=['NetCashProvidedByUsedInOperatingActivities','PaymentsToAcquirePropertyPlantAndEquipment','IncreaseDecreaseInAccountsPayable','Revenues']
  for(const key of tags)facts[key]={units:{USD:[]}}
  let totals=[]
  for(let y=fiscal===7?2018:2019;y<=2025;y++)for(let q=1;q<=4;q++){
    if(y===2018&&q<3||y===2025&&q>2)continue
    const end=y+['-03-31','-06-30','-09-30','-12-31'][q-1]
    const filed=q===4?(y+1)+'-02-04':y+['-04-28','-07-25','-10-29'][q-1]
    const start=(y-Number(q*3<fiscal))+(fiscal===7?'-07-01':'-01-01')
    if(q===(fiscal===1?1:3))totals=[0,0,0,0]
    tags.forEach((key,i)=>{
      totals[i]+=[150,100,10,500][i]*1e6
      if(short&&q===1&&y===2024&&i===2)return
      facts[key].units.USD.push({start,end,filed,accn:'0000000001-'+String(y).slice(2)+'-00000'+q,
        form:q===(fiscal===1?4:2)?'10-K':'10-Q',val:totals[i]})
    })
  }
  return {name:'annual'+fiscal+'.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({
    entityName:'公司'+fiscal,cik:fiscal,facts:{'us-gaap':facts}}))}
}
test('held-out forecast errors retain signs and do not reselect after a single-quarter shock',async t=>{
  const {page:p,traffic}=await open(t)
  await nav(p,'跟踪与复盘')
  await button(p,'历史模型验证').click()
  const fixture=quarterFixture()
  const body=JSON.parse(fixture.buffer.toString())
  const series=body.facts['us-gaap'].NetCashProvidedByUsedInOperatingActivities.units.USD
  // Changes in cumulative cash of +3 and -1 imply quarter errors +3 and -4.
  series.at(-2).val+=3000000
  series.at(-1).val-=1000000
  await p.getByLabel('导入公司事实文件').setInputFiles({...fixture,buffer:Buffer.from(JSON.stringify(body))})
  const base=button(p,'A 去年同季 · 选中')
  await base.waitFor()
  const cells=await p.locator('tr').filter({has:base}).locator('td').allTextContents()
  assert.deepEqual(cells.slice(1,6),['0','3.5','3.54','-0.5','2/2'])
  const before=traffic()
  await button(p,'B 上季不变').click()
  await p.getByText(/MAE 改善范围为 -3 至 0 百万美元/).waitFor()
  await base.waitFor()
  assert.deepEqual(traffic(),before)
})

test('historical validation aligns fiscal calendars, rejects gaps and keeps the fixed selection across tabs',async t=>{
  const {page:p,history,traffic}=await open(t)
  await nav(p,'跟踪与复盘')
  await button(p,'历史模型验证').click()
  const files=p.getByLabel('导入公司事实文件')
  await files.setInputFiles(quarterFixture(1,true))
  await p.getByText(/经营应付变动缺失/).waitFor()
  assert.equal(history.length,0)
  await files.setInputFiles([quarterFixture(),quarterFixture(7)])
  await p.getByText('公司7',{exact:true}).waitFor()
  const before=traffic()
  await p.getByText('公司7',{exact:true}).click()
  await button(p,'G 购建趋势与应付调整').click()
  await p.getByText('测试 RMSE',{exact:true}).waitFor()
  await p.getByText(/每次从评分中剔除一个测试季/).waitFor()
  await p.getByText(/固定选型\s*去年同季/).waitFor()
  assert.deepEqual(traffic(),before)
  await p.getByLabel('跨公司复核意见').fill('只做历史对照')
  await button(p,'另存回测与依据').click()
  await button(p,'查看回测底稿').waitFor()
  assert.equal(history[0].card.sources.length,54)
  assert.match(history[0].data.markdown,/测试 RMSE.*平均偏差/)
  assert.equal(history[0].card.origin,'replay')
  assert.equal(history[0].data.cashHistory.series[1].rows[2].period,'2019Q1')
  assert.deepEqual(history[0].data.cashHistory.series[1].rows[2].actual,[150,100,10,500])
  await button(p,'查看回测底稿').click()
  await button(p,'回看初版模型').click()
  await visible(p).getByText('公司7',{exact:true}).waitFor()
  assert.equal(history.length,1)
})

function cycleSeed(){
  const key=n=>'6d729d62-2eda-44f5-9724-00000000000'+n;
  const company={title:'公司甲',kind:'subject',data:{},card:{category:'公司'}};
  const period=(i,expected,actual,prior,opts={})=>{
    const forecast={metric:'现金余量',expected,actual,unit:'百万美元',period:'第 '+i+' 期',
      as_of:'2025-0'+i+'-01',basis:'本期依据 '+i, ...opts};
    if(actual!=null)Object.assign(forecast,{released_on:'2025-0'+i+'-20',finding:'复盘发现 '+i,next_check:'下一期查应付',
      proof:{kind:'web',title:'第 '+i+' 期原件',id:'source-'+i,unit:forecast.unit,period:forecast.period,url:'https://example.com/file/'+i,locator:'原文第 3 页'}});
    return {kind:'forecast',title:'余量研究 '+i,sources:prior?[{kind:'entry',id:key(prior),version:'1',title:'旧预测 '+prior}]:[],data:{},
      card:{forecast,links:[key(0)],state:actual==null?'locked':'checked',origin:'replay',revision:i===1?2:1,
        variance:actual==null?null:{delta:String(Number(actual)-Number(expected)),pct:Number(expected)===0?null:'0.00'}}};
  };
  const wrongOrigin=period(6,'2','10',3); wrongOrigin.card.origin='manual';
  const wrongCompany=period(7,'1','3',1);wrongCompany.card.links=[];
  const out=[company,period(1,'-12','7'),period(2,'0','0',1),period(3,'11','9',2),period(4,'12',null,3),
    period(5,'3','5',3,{unit:'亿美元'}),wrongOrigin,wrongCompany,period(8,'5','2')];
  out[1].card.variance.pct='158.33';
  out[3].card.variance.pct='-18.18';
  return out;
}

for(const invalid of [false,true])test('forecast selection ignores test results and checks disclosure order '+invalid,async t=>{
  const seed=cycleSeed().slice(0,5);
  for(const [i,r] of seed.slice(1).entries()){
    const f=r.card.forecast;
    Object.assign(f,{expected:'100',actual:i===3?'80':'110',released_on:'2025-0'+(i+1)+'-20',
      proof:{kind:'web',title:'原表',url:'https://example.com',id:'e'+i}});
    r.card.state='checked';
  }
  if(invalid)seed[2].card.forecast.released_on='2025-03-01';
  const {page:p,history}=await open(t,seed);
  const w=visible(p);
  await w.getByRole('button',{name:/跨期复盘/}).click();
  await w.getByText(/训练、验证与测试/).click();
  if(invalid){
    await w.getByText(/无法确认上一期实绩/).waitFor();
    assert.equal(await button(w,'保存检验报告与逐期依据').count(),0);
    return;
  }
  await button(w,'保存检验报告与逐期依据').click();
  await p.waitForURL(/section=record/);
  const report=history.at(-1);
  assert.equal(report.card.sources.length,4);
  assert.match(report.data.markdown,/按验证期选择均值纠偏，测试期平均绝对误差 30/);
  assert.match(report.data.markdown,/测试期 20 \/ 30/);
  assert.match(report.data.markdown,/滚动测试期平均绝对误差 30/);
});

test('forecast selection rolling window drops stale observations without seeing the current release',async t=>{
  const seed=cycleSeed().slice(0,6);
  for(const [i,r] of seed.slice(1).entries()){
    const f=r.card.forecast;
    Object.assign(f,{expected:'100',actual:['110','110','90','130','125'][i],unit:'百万美元',
      released_on:'2025-0'+(i+1)+'-20',proof:{kind:'web',title:'原表',url:'https://example.com',id:'e'+i}});
    r.card.state='checked';
  }
  const {page:p,history}=await open(t,seed);
  const w=visible(p);
  await w.getByRole('button',{name:/跨期复盘/}).click();
  await w.getByText(/训练、验证与测试/).click();
  await button(w,'保存检验报告与逐期依据').click();
  await p.waitForURL(/section=record/);
  const doc=history.at(-1).data.markdown;
  assert.match(doc,/滚动测试期平均绝对误差 22.5/);
  assert.match(doc,/130 \| 30 \| 100 \| 30/);
  assert.match(doc,/125 \| 25 \| 110 \| 15/);
});

test('driver analysis keeps unexplained differences and evidence attached to original',async t=>{
  const {page:p,history,traffic}=await open(t,cycleSeed().slice(0,4));
  const w=visible(p);
  await w.getByRole('button',{name:/跨期复盘/}).click();
  await button(w,'驱动拆解与情景试算').click();
  const start=traffic().length;
  for(const [i,vals] of [['收入','15','20','17'],['支出','5','6','10']].entries()){
    for(const [j,key] of ['业务因素','预测拆分','情景假设','实际拆分'].entries())
      await p.getByLabel(key+(i+1),{exact:true}).fill(vals[j]);
  }
  await p.getByText(/情景结果 15.*预测未拆分 \+1/).waitFor();
  await p.getByText(/实际未拆分 \+2.*未解释偏差 \+1.*总偏差 -2/).waitFor();
  assert.ok(await button(p,'保存试算与归因').isDisabled());
  await p.getByLabel('假设、取数出处与口径').fill('同口径假设，见原表');
  assert.equal(traffic().length,start);
  await button(p,'保存试算与归因').click();
  await p.waitForURL(/section=record/);
  const doc=history.at(-1);
  assert.equal(doc.card.sources[0].version,'1');
  assert.equal(doc.card.sources[1].id,'source-3');
  assert.match(doc.data.markdown,/未解释偏差 \+1/);
  assert.equal(history.length,1);
});

test('a forecast cycle keeps compatible, explicitly connected periods, zero and late corrections distinct',async t=>{
  const {page:p,traffic,form,history}=await open(t,cycleSeed());
  const w=visible(p);
  await w.getByRole('button',{name:/跨期复盘/}).click();
  const table=w.locator('table');
  await table.waitFor();
  assert.equal(await w.getByLabel('预测序列',{exact:true}).locator('option').count(),5);
  assert.equal(await table.locator('tbody tr').count(),4);
  assert.match(await w.innerText(),/3 \/ 4/);
  assert.match(await w.innerText(),/1 次/);
  assert.match(await w.innerText(),/平均绝对误差\s*7/);
  const initial=traffic();
  await w.getByRole('button',{name:/查看最大偏差/}).click();
  const focus=w.getByRole('complementary',{name:'本期依据与判断'});
  assert.match(await focus.innerText(),/复盘发现 1/);
  await table.getByRole('button',{name:/第 2 期/}).click();
  assert.match(await focus.innerText(),/旧预测 1/);
  await button(focus,'从复盘记录判断').click();
  assert.equal(await form.getByLabel('我的记录',{exact:true}).inputValue(),'复盘发现 2');
  await form.getByText(/余量研究 2 · v1/).waitFor();
  await button(form,'取消').click();
  await button(focus,'下一版预测').click();
  assert.equal(await form.locator('input[type=date]').first().inputValue(),'');
  assert.equal(await form.getByLabel('预测指标').inputValue(),'现金余量');
  await button(form,'取消').click();
  await w.getByLabel('起始信息日').fill('2025-02-01');
  assert.equal(await table.locator('tbody tr').count(),3);
  await w.getByLabel('结束信息日').fill('2025-01-01');
  assert.equal(await button(w,'生成复盘工作簿').isDisabled(),true);
  await button(w,'全部日期').click();
  assert.deepEqual(traffic(),initial);
  await button(w,'生成复盘工作簿').click();
  await form.waitFor();
  assert.equal(history.length,0);
  await form.locator('button[type=submit]').click();
  await form.waitFor({state:'hidden'});
  const e=history.at(-1);
  assert.equal(e.card.origin,'replay');
  assert.equal(e.card.sources.length,4);
  assert.equal(e.card.sources[0].version,'2');
  const cells=e.data.sheets[0].cells;
  assert.equal(cells.B3.raw,'0');
  assert.equal(cells.C3.raw,'0');
  assert.equal(cells.D3.raw,'=C3-B3');
  assert.equal(cells.C3.source.url,'https://example.com/file/2');
  assert.match(cells.B2.source.url,/entry%2F.+%2F2/);
  assert.equal(cells.C5,undefined);
  assert.equal(cells.D5,undefined);
  await w.locator('.fsx-root').waitFor();
  assert.equal((await w.getByRole('gridcell',{name:'F3',exact:true}).innerText()).trim(),'');
  assert.equal((await w.getByRole('gridcell',{name:'D2',exact:true}).innerText()).trim(),'19');
});

test('duplicate periods appear side by side with no aggregate and archived forecasts are excluded',async t=>{
  const seeds=cycleSeed();
  seeds[3].card.forecast.period=seeds[2].card.forecast.period;
  seeds[4].card.archived=true;
  const {page:p}=await open(t,seeds);
  const w=visible(p);
  await w.getByRole('button',{name:/跨期复盘/}).click();
  await w.getByText(/期间存在多份预测/).waitFor({timeout:5000});
  assert.equal(await w.locator('tbody tr').count(),3);
  assert.match(await w.innerText(),/平均绝对误差\s*—/);
});

test('research pages are editable, ordered and reversible and use one saved preview per workbook',async t=>{
  const example=sheetForPublishing();
  const cells=example.data.sheets[0].cells;
  cells.B2={raw:'=1/8',format:{number:'percent',decimals:2}};
  cells.A2={raw:'000041'};
  const {page:p,create,history,form,traffic}=await open(t,[example]);
  await nav(p,'我的研究');
  await button(visible(p),'新建研究对象').click();
  await button(form,'非上市公司').click();
  await form.getByText(/股权与融资进度/).waitFor();
  const subject=await create('商用卫星');
  assert.equal(subject.card.category,'非上市公司');
  const main=visible(p);
  const addPage=async title=>{
    await button(main,'新建页面').click();
    await form.getByLabel('页面名称').fill(title);
    await button(form,'创建页面').click();
    await main.getByRole('heading',{name:title,exact:true}).waitFor();
  };
  const choose=title=>main.locator('.adk-page-links').getByTitle(title,{exact:true}).click();
  const menu=label=>main.getByTitle(label,{exact:true}).click();
  const save=async()=>{
    await p.keyboard.press('Control+s');
    await main.locator('.adk-filebar').getByText('已保存',{exact:true}).waitFor();
  };
  await addPage('业务');
  await button(main,'添加章节').click();
  await main.getByLabel('章节标题',{exact:true}).fill('核心指标');
  await main.getByLabel('核心指标内容').fill('用交付核对下单量。');
  await button(main,'完成').click();
  await button(main,'展示内容 核心指标').click();
  await button(form,'图表和表格').click();
  await form.getByTitle('季度原表',{exact:true}).click();
  await button(form,'应用').click();
  const preview=main.locator('.adk-minitable');
  await preview.getByText('-4,407',{exact:true}).waitFor();
  await preview.getByText('000041',{exact:true}).waitFor();
  await preview.getByText('12.50%',{exact:true}).waitFor();
  await button(main,'选择区域 季度原表').click();
  await form.getByLabel('工作表区域',{exact:true}).fill('B13:D15');
  await button(form,'应用到研究页').click();
  await preview.getByText('000002',{exact:true}).waitFor();
  assert.equal(await preview.getByText('000041',{exact:true}).count(),0);
  await preview.getByText('12.50%',{exact:true}).waitFor();
  await button(main,'选择区域 季度原表').click();
  assert.equal(await form.getByLabel('工作表区域',{exact:true}).inputValue(),'B13:D15');
  await form.getByLabel('工作表区域',{exact:true}).fill('Q200:Z280');
  assert.equal(await button(form,'应用到研究页').isEnabled(),false);
  await button(form,'取消').click();
  await save();
  const baseline=traffic();
  assert.equal(baseline.filter(u=>u.endsWith('?revision=1')).length,1);
  await choose('研究框架');
  await choose('业务');
  await preview.waitFor();
  assert.deepEqual(traffic(),baseline);
  await addPage('现金');
  await menu('页面设置');
  await button(main,'页面左移').click();
  await menu('页面设置');
  await button(main,'重命名页面').click();
  await form.getByLabel('页面名称').fill('业务');
  await form.getByText(/已有同名页面/).waitFor();
  assert.equal(await button(form,'保存名称').isEnabled(),false);
  await form.getByLabel('页面名称').fill('现金回收');
  await button(form,'保存名称').click();
  await menu('页面设置');
  await button(main,'设为首页').click();
  await choose('业务');
  await menu('调整章节 核心指标');
  await button(main,'移至「现金回收」').click();
  await main.getByRole('heading',{name:'现金回收',exact:true}).waitFor();
  await preview.waitFor();
  assert.equal(traffic().filter(u=>u.endsWith('?revision=1')).length,1);
  await save();
  let last=history.at(-1);
  assert.deepEqual(last.data.studyPages.map(p=>p.title),['现金回收','业务']);
  assert.equal(last.data.studyStart,last.data.studyPages[0].id);
  assert.deepEqual(last.card.links,[handoffKey]);
  await p.reload();
  await main.getByRole('heading',{name:'现金回收',exact:true}).waitFor();
  await preview.getByText('000002',{exact:true}).waitFor();
  assert.equal(await preview.getByText('000041',{exact:true}).count(),0);
  await button(main,'生成笔记初稿').click();
  const note=await create('卫星工作底稿');
  assert.match(note.data.markdown,/## 现金回收[\s\S]*### 核心指标[\s\S]*用交付核对下单量。[\s\S]*季度原表 · v1/);
  assert.match(note.data.markdown,/季度!B13:D15/);
  assert.doesNotMatch(note.data.markdown,/股权与融资进度|## 业务/);
  assert.equal(note.card.sources.find(s=>s.id===handoffKey).version,'1');
  await p.getByRole('tab',{name:'商用卫星',exact:true}).click();
  await menu('页面设置');
  await button(main,'移除页面').click();
  await button(form,'保留章节并移除页面').click();
  await main.getByText('用交付核对下单量。',{exact:true}).waitFor();
  await preview.waitFor();
  await save();
  last=history.at(-1);
  assert.equal(last.data.studyStart,'');
  assert.equal(last.data.blocks.at(-1).page,'');
  assert.deepEqual(last.data.blocks.at(-1).links,[handoffKey]);
});

test('a delivery plan previews its editable checklist and the researcher may also start blank',async t=>{
  const {page:p,create,form}=await open(t);
  const newAssignment=async()=>{
    await nav(p,'工作计划');
    // The overview has a button with the same name. Do not bind to it
    // while navigation is still activating the work plan.
    const plan=visible(p).filter({has:p.getByRole('heading',{name:'工作计划',exact:true})});
    await button(plan,'新建工作').click();
  };
  await newAssignment();
  await button(form,'财报更新').click();
  await form.getByText(/和披露前预测差在哪里/).waitFor();
  await form.getByText('预览 5 个步骤',{exact:true}).click();
  await form.getByText('记录原预测与实际差额',{exact:true}).waitFor();
  const planned=await create('从季报拆解增量');
  assert.equal(planned.data.steps[1].label,'记录原预测与实际差额');
  assert.equal(planned.data.blocks.length,4);
  await newAssignment();
  await button(form,'临时问答').click();
  await form.getByRole('checkbox',{name:/会前快答/}).uncheck();
  const blank=await create('临时回复');
  assert.deepEqual(blank.data,{});
  await button(visible(p),'添加章节').click();
  await visible(p).getByLabel('章节标题',{exact:true}).waitFor();
});

test('model studio filters locally and runs cross-sheet trials without mutating inputs',async t=>{
  const {page:p,history,traffic}=await open(t,[{kind:'forecast',title:'旧预测'}])
  await button(p.locator('.adk-headlinks'),'模型').click()
  const hub=p.locator('.ms-page')
  await hub.getByText('旧预测').waitFor()
  const before=traffic()
  await hub.getByPlaceholder('搜索模型、指标或标签').fill('别的')
  await hub.getByText(/没有匹配/).waitFor()
  await hub.getByPlaceholder('搜索模型、指标或标签').clear()
  assert.deepEqual(traffic(),before)
  await button(hub,'算力模型示例').click()
  await button(p,'模型检验').click()
  const check=p.getByRole('dialog',{name:'模型检验'})
  await check.getByText('利用率承压').first().waitFor()
  assert.equal(history.length,1)
  assert.equal(history[0].data.sheets[0].cells.B4.raw,'0.68')
  const values=await check.locator('table').first().locator('tr').nth(1).locator('td').allTextContents()
  assert.equal(+values[1],-14.07072)
  assert.ok(+values[2]<+values[1])
  await button(check,'追加为静态快照').click()
  await check.waitFor({state:'hidden'})
  await p.getByText('情景快照',{exact:true}).first().waitFor()
})
test('model studio converts a pinned replay into an editable and traceable rolling test',async t=>{
  const {page:p,history}=await open(t)
  await nav(p,'模型库')
  await button(p,'历史模型验证').click()
  await p.getByLabel('导入公司事实文件').setInputFiles([quarterFixture(),quarterFixture(7)])
  await p.getByText('公司7',{exact:true}).waitFor()
  await p.getByLabel('跨公司复核意见').fill('复算首报单季数值')
  await button(p,'另存回测与依据').click()
  await button(p,'查看回测底稿').waitFor()
  await button(p.locator('.adk-headlinks'),'模型').click()
  await button(p,'转为工作簿').click()
  await button(p,'模型检验').click()
  const check=p.getByRole('dialog',{name:'模型检验'})
  await check.getByText('测试 · 原始').waitFor()
  assert.equal(history.length,2)
  assert.equal(history[1].card.sources[0].version,'1')
  assert.equal(history[1].data.sheets.length,2)
  assert.equal(history[1].data.sheets[0].cells.F7.raw,'=B6')
  assert.match(history[1].data.sheets[0].cells.F2.source.url,/sec.gov/)
  await check.getByLabel('起始列').selectOption('1')
  await check.getByText(/不会补零/).waitFor()
  assert.ok(await button(check,'追加为静态快照').isDisabled())
})

test('model validation accepts period rows, shows actual less forecast, and never corrects from current outcomes',async t=>{
  const table={seed:{title:'预测复盘',rows:[['期间','锁定预测','实际值'],['2025Q1',10,11],['2025Q2',10,12],['2025Q3',10,13],['2025Q4',10,25]]}}
  const {page:p,history}=await open(t,[{kind:'sheet',title:'逐期样本',data:table}])
  await nav(p,'模型库')
  await p.locator('.ms-open').click()
  await button(p,'模型检验').click()
  const check=p.getByRole('dialog',{name:'模型检验'})
  assert.equal(await check.getByLabel('数据方向').inputValue(),'down')
  const stats=check.locator('table').first()
  assert.deepEqual(await stats.locator('tr').last().locator('td').allTextContents(),['测试 · 校正','1','12','12','12'])
  await check.getByText('逐期误差').click()
  assert.deepEqual(await check.locator('details tr').last().locator('td').allTextContents(),['2025Q4','测试','10','25','15','13','12'])
  await check.getByLabel('校正窗口').fill('3')
  await check.getByText(/校正窗口不能超过/).waitFor()
  assert.equal(history.length,0)
})

test('trial review verifies both editions, counts ties, and writes only a human decision',async t=>{
  const base='6d729d62-2eda-44f5-9724-000000000000';
  const source={kind:'entry',version:'1',title:'预算原表',id:base,digest:'d0'};
  const sheet=(name,sid,cells)=>({id:sid,name,rows:80,cols:20,cells,widths:{},heights:{},charts:[],scenarios:[]});
  const grid=o=>Object.fromEntries(Object.entries(o).map(([k,raw])=>[k,{raw,kind:raw.startsWith('=')?'formula':'input'}]));
  const book={format:'finsight.sheet.v1',active:'main',sheets:[sheet('样本','main',grid({B1:'Q1',C1:'Q2',D1:'Q3',B2:'2',C2:'3',D2:'3',A3:'上季外推',C3:'=B2',D3:'=C2'}))]};
  const parameters={id:base,revision:1,sheet:'样本',start:'C3',end:'D3',actual:'C2',period:'C1',unit:'元',review_id:'review',reason:'测试新假设',replacement:'=B2+2'};
  const review=sheet('模型复验','review',grid({A2:'Q2',B2:'3',C2:'2',D2:'4',E2:'1',F2:'-1',A3:'Q3',B3:'3',C3:'3',D3:'5',E3:'0',F3:'-2',B6:'0.5',C6:'0.707106781187',D6:'0.5',B7:'1.5',C7:'1.58113883008',D7:'-1.5',B13:'元',A18:'C3',B18:'=B2',C18:'=B2+2',A19:'D3',B19:'=C2',C19:'=C2+2'}));
  const copy=structuredClone(book);
  Object.assign(copy.sheets[0].cells,grid({C3:'=B2+2',D3:'=C2+2'}));
  copy.sheets.push(review);
  copy.validation={source,parameters};
  const card={state:'review',category:'模型候选',links:[base],sources:[source],origin:'assistant'};
  const damaged=structuredClone(copy);
  damaged.sheets[0].cells.C3.raw='=B2+9';
  const {page:p,history,traffic}=await open(t,[{title:'预算原表',kind:'sheet',data:book},
    {title:'候选甲',kind:'sheet',card,data:copy},{title:'候选乙',kind:'sheet',card,data:damaged}]);
  await button(p.locator('.adk-headlinks'),'模型').click();
  await p.getByRole('button',{name:/模型复验 · 2/}).click();
  const panel=p.locator('.mt-page');
  await panel.getByText('逐期核对通过').waitFor({timeout:12000});
  await panel.getByText('1 期持平').waitFor();
  await panel.getByText('1 期变差').waitFor();
  const ready=traffic();
  await button(panel,'Q2').click();
  await panel.getByLabel('业务环节').selectOption('付款');
  await panel.getByLabel('业务假设').fill('账期延长');
  await panel.getByLabel('判断依据').fill('与实际值的偏差增加');
  await panel.getByLabel('下次复查条件').fill('下季付款日披露');
  await panel.getByLabel('评审决定').selectOption('adopted');
  assert.equal(await button(panel,'保存评审').isEnabled(),false);
  await panel.getByLabel('评审决定').selectOption('rejected');
  assert.deepEqual(traffic(),ready);
  await button(panel,'保存评审').click();
  await panel.getByText(/未采用 · v2/).waitFor({timeout:5000});
  assert.equal(history.length,1);
  assert.equal(history[0].data,undefined);
  assert.equal(history[0].card.next_check,'下季付款日披露');
  assert.equal(history[0].reason,'付款\n账期延长\n与实际值的偏差增加');
  await panel.getByRole('button',{name:/候选乙/}).click();
  await panel.getByRole('alert').getByText(/不一致/).waitFor({timeout:5000});
  assert.equal(await button(panel,'保存评审').count(),0);
});
