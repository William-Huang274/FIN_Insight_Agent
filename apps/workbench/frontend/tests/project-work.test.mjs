import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';
import {chars,checkItem,checkSource,fieldsError,matchHint,sourceRange,turnPointer,workUrl} from '../vite/src/api/projectWork.ts';

const project={id:run,name:'云业务与现金流',description:'跟踪收入增长能否转化为现金流'};
const base='/api/v1/projects/'+run+'/work',url=origin+workUrl(run);
const old='00000000-0000-0000-0000-000000000011',saved='00000000-0000-0000-0000-000000000012';
const now='2025-07-15T06:00:00Z',answer='先核对预收款。\r\n📊 现金流要剔除季节性，再和上年同期比较。';
const dialogue='用户\n收入增速和现金流差了多少？\n\n助手\n'+answer;
const excerpt=answer.slice(answer.indexOf('📊')),start=chars(dialogue)-chars(excerpt);
const report={title:'增长质量复核',narrative_markdown:'## 本期变化\n\n收入增速回升。\n\n## 下期核对\n\n续约率还有待披露。',citations:{}};
const labels={title:'跟踪经营现金流的季节性',tags:['云业务','现金流'],important:true,tracking:true,adopted:false,note:'下一次披露后复核回款节奏。',recall:true};
const item={...labels,id:saved,thread_id:id,kind:'conversation',part:'dialogue',created_at:now,updated_at:now,
  source_title:'经营现金流和利润的差异',checkpoint_id:cp,sha256:'same',start,end:chars(dialogue),revision:1,preview:excerpt};
const record={thread_id:id,title:item.source_title,kind:'conversation',question:'收入增速和现金流差了多少？',status:'idle',
  checkpoint_id:cp,updated_at:now,answer_count:1,last_answer:answer,evidence_url:'/api/v1/conversations/'+id+'/evidence?checkpoint_id='+cp};
const button=(p,name)=>p.getByRole('button',{name,exact:true});
const link=(p,name)=>p.getByRole('link',{name,exact:true});
const windowOf=(value,offset,size=8000)=>{
  const text=Array.from(value).slice(offset,offset+size).join('');
  return {offset,end_offset:offset+chars(text),characters:chars(value),text};
};
const answerRange={role:'assistant',message_id:'answer',content_start:chars(dialogue)-chars(answer),end:chars(dialogue)};
test('versions and Unicode ranges preserve CRLF, surrogate pairs, message identity and whole-label semantics',()=>{
  const raw='甲\r\n😄乙';
  assert.deepEqual(sourceRange(raw,1,4),{start:1,end:4});
  assert.equal(sourceRange(raw,2,3),null);
  assert.equal(sourceRange(raw,4,4),null);
  const source={...windowOf(dialogue,0),ranges:[answerRange]};
  assert.deepEqual(matchHint(source,answer,'answer'),{start:answerRange.content_start,end:answerRange.end});
  assert.equal(matchHint(source,answer,'other'),null);
  assert.equal(matchHint(windowOf('重复重复',0),'重复'),null);
  assert.equal(matchHint(windowOf('甲乙',0,1),'甲'),null);
  assert.equal(fieldsError({...labels,title:'📊'.repeat(120),tags:['带,标点，的标签']}),'');
  assert.ok(fieldsError({...labels,adopted:true,note:' '}));
  assert.ok(fieldsError({...labels,tags:Array(13).fill('多')}));
  const first={...item,...windowOf(dialogue,0,3)};
  assert.throws(()=>checkSource({...first,...windowOf(dialogue,3),checkpoint_id:old},item,3,first));
  assert.throws(()=>checkSource({...first,...windowOf(dialogue,2)},item,3,first));
  const selected={item,...windowOf(excerpt,0,2)};
  assert.throws(()=>checkItem({...windowOf(excerpt,2),item:{...item,revision:2}},saved,2,selected));
});
async function setup(t,width){
  const ctx=await browserPage(width),{page,state,errors,writes,browser}=ctx;
  const index={revision:4,projects:[{...project}],assignments:{[id]:run},pinned:[]};
  const data={project,revision:8,original_goal:'确认云业务的收入来源',current_goal:project.description,
    goals:[{text:project.description,at:now,reason:'本期回款和利润增速出现分歧'}],
    records:[record,{...record,thread_id:old,kind:'research',title:report.title,question:'新增收入的质量如何？',
      has_report:true,report_version:2,last_answer:'',answer_count:0}],items:[{...item}],unavailable:0,
    events:[{id:saved,action:'create',title:item.title,at:now}]};
  const calls=[],reads=[],flags={},bodies={report:report.narrative_markdown,dialogue};
  state.chat={...record,harness:'native',messages:[{id:'answer',role:'assistant',content:answer,final_answer:true}],events:[],runs:[]};
  state.study={thread_id:old,title:report.title,checkpoint_id:cp,status:'idle',phase:'human_review',report,report_version:2,runs:[],activity_events:[]};
  state.evidence={checkpoint_id:cp,actions:[],items:[],citations:[],warnings:[],next_offset:null};
  state.extra=u=>{
    const p=u.pathname;
    if(p.endsWith('/projects')&&!p.includes('business'))return index;
    if(p.endsWith('/conversations'))return flags.chats?.(Number(u.searchParams.get('offset')))||[record];
    if(p.endsWith('/report-versions'))return {versions:[{version:1,checkpoint_id:old,title:'第一版'}],next_cursor:null};
    if(p.endsWith('/report-versions/'+old))return {checkpoint_id:old,report_version:1,report};
    if(p.endsWith('/personal-funding'))return {items:[{project_id:'sponsor',organization_id:'org',status:'available',currency:'CNY',
      available_micros:10000000,reservation_micros:1000000,message:'示例经费',model:'deepseek-flash'}]};
    if(p.endsWith('/personal-research-key')||p.endsWith('/research-session-config'))return {fresh_research_enabled:true,
      personal_key_required:true,personal_budget:{conversation:{status:'unbound'},research:{status:'unbound'}}};
  };
  await page.route('**/api/v1/**',async route=>{
    const req=route.request(),u=new URL(req.url()),p=u.pathname,q=u.searchParams,method=req.method(),offset=Number(q.get('offset'));
    const ok=json=>route.fulfill({json}),fail=status=>route.fulfill({status,json:{detail:status===403?'原资料已不可读':'版本已更新'}});
    if(method==='GET'){
      if(p!==base&&!p.startsWith(base+'/'))return route.fallback();
      reads.push(u);
      if(p===base)return ok({...data,topics:data.items.flatMap(v=>v.tags.map(label=>({label,count:1})))});
      if(flags.denied)return fail(403);
      if(p.startsWith(base+'/source/')){
        const part=q.get('part');
        return ok({thread_id:p.split('/').at(-1),title:part==='report'?report.title:record.title,kind:part==='report'?'research':'conversation',
          part,checkpoint_id:q.get('checkpoint_id')||cp,sha256:flags.changed?'other':flags.digest||'same',has_dialogue:true,has_report:part==='report',
          ranges:part==='report'?[]:(flags.ranges||[answerRange]).filter(r=>r.end>offset&&(r.start||0)<offset+Number(q.get('limit'))),...windowOf(bodies[part],offset,Math.min(flags.size||8000,Number(q.get('limit'))))});
      }
      const v=data.items.find(row=>p.endsWith('/items/'+row.id));
      return v?ok({item:v,...windowOf(Array.from(bodies[v.part]).slice(v.start,v.end).join(''),offset,flags.size)}):fail(403);
    }
    const body=req.postData()?req.postDataJSON():null;
    calls.push({p,method,body,q,guard:req.headers()['x-workbench-request']});
    if(p===base+'/goal'){
      if(flags.conflict||body.revision!==data.revision)return fail(409);
      data.current_goal=body.text;data.goals.push({...body,at:now});return ok({revision:++data.revision});
    }
    if(p===base+'/items'){
      const v={...item,...body,preview:Array.from(bodies[body.part]).slice(body.start,body.end).join('')};
      data.items=[v];return ok(v);
    }
    if(p===base+'/items/'+saved){
      if(method==='DELETE'){data.items=[];return ok({removed:true});}
      const v={...data.items[0],...body,revision:body.revision+1};data.items=[v];return ok(v);
    }
    if(p.endsWith('/projects')){Object.assign(index,body,{revision:index.revision+1});return ok(index);}
    if(/\/(research-sessions|conversations|conversations\/drafts)$/.test(p)){
      const thread_id=p.endsWith('research-sessions')?old:id;index.assignments[thread_id]=body.personal_project_id;index.revision++;
      return ok({thread_id});
    }
    return route.fallback();
  });
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);assert.ok(calls.every(c=>c.guard==='1'));});
  return {...ctx,index,data,calls,reads,flags,bodies,dialog:page.getByRole('dialog')};
}
test('project overview, search, original context, independent marks, scoped adoption, reversal and removal',async t=>{
  const {page,dialog,calls,reads}=await setup(t);
  await page.goto(origin+'/workspace/projects');
  await link(page,'打开工作台 →').first().click();
  await page.getByLabel('数据与资料',{exact:true}).click();
  await button(page.locator('.adk-header'),'会话整理').click();
  const work=page.locator('.wk-project');
  await work.getByText(project.description,{exact:true}).first().waitFor();
  await work.getByText(/起点与目标变化/).click();
  await work.getByText('确认云业务的收入来源').waitFor();
  await work.getByText(/起点与目标变化/).click();
  await work.getByRole('button',{name:/工作清单/}).click();
  await page.getByLabel('搜索当前项目工作').fill('季节性');
  assert.equal(await work.locator('article').count(),1);
  assert.match(await link(work,'查阅过程与计算').getAttribute('href'),/workEvidence=1/);
  await button(work,'现金流 · 1').click();
  await button(work,'查看原文与整理').click();
  await dialog.locator('.wk-original').waitFor();
  assert.equal(await dialog.locator('.wk-original').textContent(),excerpt);
  assert.equal(new URL(page.url()).searchParams.get('item'),saved);
  await button(dialog,'查看同版原文上下文').click();
  assert.equal(await dialog.locator('mark').textContent(),excerpt);
  assert.equal(reads.find(u=>u.pathname.includes('/source/')).searchParams.get('checkpoint_id'),cp);
  await button(dialog,'修改整理').click();
  await dialog.getByLabel('我已采用').check();
  await dialog.getByLabel(/采用说明/).fill('   ');
  await button(dialog,'保存修改').click();
  assert.equal(calls.length,0);
  await dialog.getByLabel(/采用说明/).fill('仅用于本期与去年同季度比较');
  await dialog.getByLabel('加入跟踪').uncheck();
  await dialog.getByLabel(/允许本项目/).uncheck();
  await button(dialog,'保存修改').click();
  await dialog.getByText('我采用的判断与适用范围').waitFor();
  assert.deepEqual(calls[0].body,{...labels,revision:1,adopted:true,note:'仅用于本期与去年同季度比较',tracking:false,recall:false});
  await button(dialog,'修改整理').click();
  await dialog.getByLabel('我已采用').uncheck();
  await button(dialog,'保存修改').click();
  await dialog.getByText('我的备注').waitFor();
  assert.equal(calls[1].body.revision,2);assert.equal(calls[1].body.adopted,false);
  await button(dialog,'移出项目').click();
  await button(dialog,'确认移除').click();
  await page.getByText('已移除整理记录，原会话保留。').waitFor();
  assert.equal(calls.length,3);assert.equal(calls[2].method,'DELETE');assert.equal(calls[2].q.get('revision'),'3');
});
test('select only a fragment from a later page of unassigned chat, preserving Unicode, label punctuation and original ownership',async t=>{
  const {page,dialog,index,data,flags,calls,reads}=await setup(t,390);
  index.assignments={};data.records=[];data.items=[];flags.size=start;
  flags.chats=offset=>offset?[record]:Array.from({length:100},(_,i)=>({thread_id:String(i),title:'其他会话',...(i?{personal_project_id:'elsewhere'}:{harness:'hermes'})}));
  await page.goto(url);
  await button(page,'从已有会话整理').click();
  await dialog.getByText('找到 1 条会话').waitFor();
  await button(dialog,'整理整份或选段').click();
  await button(dialog,'继续载入原文').click();
  const text=dialog.getByLabel('可选取的版本原文');
  await page.waitForFunction(fragment=>document.querySelector('.wk-source')?.value.endsWith(fragment),excerpt);
  await text.evaluate((el,fragment)=>{el.focus();el.setSelectionRange(el.value.indexOf(fragment),el.value.length);el.dispatchEvent(new Event('select',{bubbles:true}));},excerpt);
  await dialog.getByText(/已选 .*📊/).waitFor();
  await button(dialog,'整理所选片段').click();
  await dialog.getByLabel('整理标题').fill(labels.title);
  const tag=dialog.getByPlaceholder('一次一个标签，按回车添加');
  await tag.fill('回款,应收，口径');await tag.press('Enter');await tag.fill('下期');
  assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await button(dialog,'保存到项目').click();
  await link(dialog,'查看项目中的原文').click();
  await dialog.locator('.wk-original').waitFor();
  assert.equal(await dialog.locator('.wk-original').textContent(),excerpt);
  assert.equal(reads.filter(u=>u.pathname.includes('/source/'))[1].searchParams.get('checkpoint_id'),cp);
  assert.equal(calls.length,1);assert.equal(calls[0].p,base+'/items');
  assert.deepEqual(calls[0].body,{thread_id:id,checkpoint_id:cp,part:'dialogue',sha256:'same',start,end:chars(dialogue),
    title:labels.title,tags:['回款,应收，口径','下期'],important:false,tracking:false,adopted:false,note:'',recall:true});
  assert.deepEqual(index.assignments,{});
  await button(dialog,'关闭项目窗口').click();
  await page.locator('.wk-row').first().waitFor();
  assert.equal(await page.locator('.wk-row h3').first().textContent(),labels.title);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
});
test('a conversation answer is preselected by message and checkpoint, including line breaks',async t=>{
  const {page,dialog,calls}=await setup(t);
  await page.goto(origin+'/workspace/assistant?thread='+id);
  await page.getByText('资料、引用与导出',{exact:true}).click();
  await button(page,'整理这段回答').click();
  await dialog.locator('.wk-selection').waitFor();
  assert.equal(await dialog.locator('.wk-selection pre').textContent(),answer);
  await button(dialog,'保存到项目').click();
  await button(dialog,'完成').click();
  assert.equal(calls[0].body.start,answerRange.content_start);
  assert.equal(calls[0].body.end,answerRange.end);assert.equal(calls[0].body.checkpoint_id,cp);
});
test('a historical report uses its own checkpoint and whole size even if the original has more pages',async t=>{
  const {page,dialog,calls,reads,index,flags}=await setup(t);
  index.assignments[old]=run;flags.size=12;
  await page.goto(origin+'/workspace/session?thread='+old+'&view=report');
  await page.getByLabel('阅读报告版本').selectOption(old);
  await page.getByText('历史稿 v1').waitFor();
  await button(page,'整理这版报告或选段').click();
  await button(dialog,'整理整份报告').click();
  await button(dialog,'保存到项目').click();await button(dialog,'完成').click();
  assert.equal(reads.find(u=>u.pathname.includes('/source/')).searchParams.get('checkpoint_id'),old);
  assert.equal(calls[0].body.checkpoint_id,old);assert.equal(calls[0].body.part,'report');
  assert.equal(calls[0].body.start,0);assert.equal(calls[0].body.end,chars(report.narrative_markdown));
});
test('a deep link to an archived selection is read-only and discards both excerpt and directory on loss of permission',async t=>{
  const {page,dialog,index,flags,data,calls}=await setup(t);
  index.projects[0].archived=true;
  await page.goto(origin+workUrl(run,saved));
  await dialog.locator('.wk-original').waitFor();
  assert.equal(await button(dialog,'修改整理').count(),0);
  assert.equal(await button(page,'调整目标').count(),0);
  flags.denied=true;data.items=[];data.unavailable=1;
  await button(dialog,'查看同版原文上下文').click();
  await dialog.getByText(/原资料已不可读/).waitFor();
  assert.equal(await dialog.locator('.wk-original').count(),0);
  await button(dialog,'关闭项目窗口').click();
  await page.getByText(/有 1 项暂时无法核对/).waitFor();
  assert.equal(await page.getByText(labels.title,{exact:true}).count(),0);
  assert.equal(calls.length,0);
});

test('opening another project with an unsent research draft preserves the question and requires an explicit destination',async t=>{
  const {page,index,calls}=await setup(t);
  index.projects.push({id:old,name:'供应链研究'});
  await page.goto(url);
  await link(page.locator('.wk-project'),'新建个人研究').click();
  const question='这笔预收款什么时候会转化为收入？';
  await page.locator('#new-research-question').fill(question);
  await link(page.locator('.fin-rail'),'所有项目').click();
  await link(page.locator('article').filter({hasText:'供应链研究'}),'打开工作台 →').click();
  await page.getByLabel('数据与资料',{exact:true}).click();
  await button(page.locator('.adk-header'),'会话整理').click();
  await link(page.locator('.wk-project'),'新建个人研究').click();
  await page.getByText(/还有另一份未提交的输入/).waitFor();
  assert.equal(await page.locator('#new-research-question').inputValue(),question);
  assert.equal(await button(page,'存草稿').isEnabled(),false);
  await page.getByLabel('新会话归属的个人项目').selectOption(old);
  await button(page,'存草稿').click();
  await page.waitForURL(/thread=/);
  assert.equal(calls.length,1);assert.equal(calls[0].body.personal_project_id,old);
  assert.equal(calls[0].body.question,question);
});

function turnFixture(ctx){
  const before='用户\n早期问题\n\n助手\n另一个回答\n\n',from=chars(before),to=from+chars(dialogue);
  const {flags,data,bodies}=ctx;
  flags.digest='b'.repeat(64);
  flags.ranges=[{role:'user',start:from,end:from+answerRange.content_start-5,content_start:from+3},
    {...answerRange,start:from+answerRange.content_start-3,content_start:from+answerRange.content_start,end:to}];
  bodies.dialogue=before+dialogue+'\n\n用户\n后来的问题';
  data.records=[{...record,checkpoint_id:old,turns:[{question:'中间一轮',start:from,end:to}],dialogue_sha256:flags.digest}];
  return url+'&turn='+id+'&checkpoint='+cp+'&start='+from+'&end='+to+'&digest='+flags.digest;
}
test('a project turn switches between rendered links and exact source characters',async t=>{
  const ctx=await setup(t),{page,dialog,bodies,flags}=ctx;
  const href=turnFixture(ctx),start=Number(new URL(href).searchParams.get('start'));
  const raw='📊 **核对：**阅读[报告](https://example.org/report)';
  const end=start+chars(raw);
  bodies.dialogue='甲'.repeat(start)+raw;
  flags.ranges=[{role:'user',start,end,content_start:start+3}];
  await page.goto(href.replace(/&end=\d+/,'&end='+end));
  await dialog.locator('strong').filter({hasText:'核对：'}).waitFor();
  assert.equal(await dialog.getByRole('link',{name:'报告',exact:true}).getAttribute('target'),'_blank');
  await button(dialog,'查看逐字原文').click();
  assert.equal(await dialog.locator('.wk-original').textContent(),raw);
  await button(dialog,'返回排版阅读').click();
  await dialog.getByRole('link',{name:'报告',exact:true}).waitFor();
});

test('a project question link reads only the exact earlier checkpoint, then organizes the same passage',async t=>{
  const ctx=await setup(t),{page,dialog,reads,calls}=ctx;
  const href=turnFixture(ctx);
  await page.goto(url);
  await page.getByText(/逐轮查看/).click();
  const current=await link(page,'本轮原文').getAttribute('href');
  assert.equal(turnPointer(new URL(current,origin).searchParams).checkpoint,old);
  await page.goto(href);
  assert.equal(await dialog.locator('.wk-original').textContent(),dialogue);
  const get=reads.find(u=>u.pathname.includes('/source/'));
  assert.equal(get.searchParams.get('checkpoint_id'),cp);
  await button(dialog,'整理这一轮或选段').click();
  await button(dialog,'整理本轮问答').click();await button(dialog,'保存到项目').click();
  await button(dialog,'完成').click();
  assert.equal(calls[0].body.checkpoint_id,cp);
  assert.equal(calls[0].body.start,+get.searchParams.get('offset'));
  assert.equal(calls[0].body.end-calls[0].body.start,chars(dialogue));
});
test('project question links reject foreign, ambiguous, mismatched and out-of-range requests without a newer fallback',async t=>{
  const ctx=await setup(t),{page,dialog,reads,flags,calls}=ctx;
  const href=turnFixture(ctx);
  await page.goto(href+'&checkpoint='+old);
  await dialog.getByText(/链接不完整/).waitFor();
  await page.goto(href.replace('turn='+id,'turn='+saved));
  await dialog.getByText(/无法确认这段会话/).waitFor();
  assert.equal(reads.some(u=>u.pathname.includes('/source/')),false);
  flags.changed=true;
  await page.goto(href);await dialog.getByText(/版本不一致/).waitFor();
  flags.changed=false;
  await page.goto(href.replace(/&end=\d+/,'&end=30'));await dialog.getByText(/问答范围不一致/).waitFor();
  assert.equal(await dialog.locator('.wk-original').count(),0);
  assert.ok(reads.filter(u=>u.pathname.includes('/source/')).every(u=>u.searchParams.get('checkpoint_id')===cp));
  assert.equal(calls.length,0);
});
test('a long pinned question continues in the same version, with the correct absolute offset',async t=>{
  const ctx=await setup(t,390),{page,dialog,reads,flags,bodies}=ctx;
  const data=turnFixture(ctx),raw='甲'.repeat(7999)+'📌再读下一段';
  const offset=Number(new URL(data).searchParams.get('start')),end=offset+chars(raw);
  bodies.dialogue='乙'.repeat(offset)+raw;flags.ranges=[{role:'user',start:offset,end,content_start:offset+3}];
  await page.goto(data.replace(/&end=\d+/,'&end='+end));
  await button(dialog,'继续阅读这一轮').click();
  await dialog.getByText(new RegExp('已读 '+chars(raw)+' /')).waitFor();
  assert.equal(await dialog.locator('.wk-original').textContent(),raw);
  assert.deepEqual(reads.filter(u=>u.pathname.includes('/source/')).map(u=>+u.searchParams.get('offset')),[offset,offset+8000]);
});

test('older chat pages remain reachable and the project control stays outside the message scroll area',async t=>{
  const {page,flags,calls}=await setup(t);
  flags.chats=offset=>offset?[record]:Array.from({length:100},(_,i)=>({thread_id:String(i),title:'近期待办 '+i}));
  await page.goto(origin+'/workspace/assistant');
  await button(page,'对话列表').click();
  await button(page,'更早的对话').click();
  await button(page,record.title).click();
  await page.locator('.wk-chat-project').getByRole('link',{name:/项目脉络/}).waitFor();
  assert.equal(await page.locator('.fs-assistant-messages .wk-chat-project').count(),0);
  assert.deepEqual(calls,[]);
});
test('business intake remains outside the personal project organizer',async t=>{
  const {page,state,calls}=await setup(t);
  state.study.business_task_id='intake';
  await page.goto(origin+'/workspace/session?thread='+old+'&view=report');
  await page.getByText('导出或保存这版报告').waitFor();
  assert.equal(await button(page,'整理这版报告或选段').count(),0);
  assert.equal(await button(page,'整理到项目').count(),0);
  assert.equal(calls.length,0);
});
test('goal conflicts retain unsaved text and require rechecking the latest revision before another submission',async t=>{
  const {page,dialog,flags,data,calls}=await setup(t);
  await page.goto(url);
  await button(page,'调整目标').click();
  await dialog.getByLabel('当前要解决的问题').fill('分开看续约和新签');
  await dialog.getByLabel('为什么调整').fill('新增了分部披露');
  flags.conflict=true;await button(dialog,'保存新目标').click();
  await button(dialog,'读取最新目标').waitFor();
  assert.equal(await dialog.getByLabel('为什么调整').inputValue(),'新增了分部披露');
  assert.equal(calls.length,1);
  data.revision=17;flags.conflict=false;
  await button(dialog,'读取最新目标').click();
  await button(dialog,'保存新目标').click();
  await page.locator('.wk-goal').getByText('分开看续约和新签').first().waitFor();
  assert.deepEqual(calls.map(c=>c.body.revision),[8,17]);
});
for(const [name,path] of [['发送','conversations'],['创建空对话','conversations/drafts'],['存草稿','research-sessions'],['开始研究','research-sessions']]){
  test('project and sponsor are distinct and bound on first request only · '+name,async t=>{
    const {page,calls,index}=await setup(t);
    const study=path==='research-sessions';
    index.assignments={};
    await page.goto(url);
    await link(page.locator('.wk-project'),study?'新建个人研究':'项目新对话').click();
    assert.equal(await page.getByLabel('新会话归属的个人项目').inputValue(),run);
    await page.getByRole('checkbox',{name:/本会话不查历史研究/}).check();
    if(study)await page.locator('#new-research-question').fill('本期回款有什么变化？');
    else if(name==='发送')await page.getByLabel('发送消息').fill('本期回款有什么变化？');
    await button(page,name).click();
    await page.waitForURL(/thread=/);
    assert.equal(calls.length,1);
    assert.equal(calls[0].p,'/api/v1/'+path);assert.equal(calls[0].body.personal_project_id,run);
    assert.deepEqual(calls[0].body.sponsorship,{project_id:'sponsor'});
    assert.equal(calls[0].body.exclude_research_history,true);
  });
}

test('search finds an earlier turn and stores just its absolute range at the recorded version',async t=>{
  const {page,dialog,bodies,data,reads,calls}=await setup(t);
  const before='用户\n📌 第一问\n\n助手\n更早的答复\n\n';
  bodies.dialogue=before+dialogue+'\n\n用户\n下一问';
  const turn={start:chars(before),end:chars(before+dialogue),question:'期中临时计算',last_answer:answer};
  data.records=[{...record,turns:[turn,{question:'下一问',start:turn.end+2,end:chars(bodies.dialogue)}],dialogue_sha256:'same'}];
  await page.goto(url);
  await page.getByLabel('搜索当前项目工作').fill(turn.question);
  await button(page,'查看原文并整理这一轮').click();
  const raw=dialog.getByLabel('可选取的版本原文');
  assert.equal(await raw.inputValue(),dialogue.replace('\r\n','\n'));
  const q=reads.find(u=>u.pathname.includes('/source/')).searchParams;
  assert.equal(q.get('checkpoint_id'),cp);assert.equal(+q.get('offset'),turn.start);
  await button(dialog,'整理本轮问答').click();await button(dialog,'保存到项目').click();
  await button(dialog,'完成').click();
  assert.equal(calls.length,1);assert.equal(calls[0].body.title,turn.question);
  assert.equal(calls[0].body.start,turn.start);assert.equal(calls[0].body.end,turn.end);
});
test('changed dialogue digest cannot turn a saved question range into another excerpt',async t=>{
  const {page,dialog,data,calls}=await setup(t);
  data.records=[{...record,turns:[{question:'旧问题',start:0,end:chars(dialogue)}],dialogue_sha256:'stale'}];
  await page.goto(url);await page.getByText(/逐轮查看/).click();
  await button(page,'查看原文并整理这一轮').click();
  await dialog.getByText(/来源或版本不一致/).waitFor();
  assert.equal(await dialog.locator('.wk-source').count(),0);assert.equal(calls.length,0);
});
test('an existing chat can be assigned without creating a selection or sending a message',async t=>{
  const {page,dialog,index,data,calls}=await setup(t);
  index.assignments={other:'different'};data.records=[];data.items=[];
  await page.goto(url);await button(page,'从已有会话整理').click();
  await button(dialog,'将整段归入本项目').click();
  assert.equal(calls.length,0);await button(dialog,'确认归属').click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(calls.length,1);assert.equal(calls[0].method,'PUT');
  assert.equal(calls[0].p,'/api/v1/projects');assert.equal(calls[0].body.revision,4);
  assert.deepEqual(calls[0].body.assignments,{other:'different',[id]:run});
});
test('a stale or archived project cannot silently become a different new chat destination',async t=>{
  const {page,index,calls}=await setup(t);
  index.projects[0].archived=true;
  await page.goto(origin+'/workspace/assistant?workProject='+run);
  await page.getByText(/请重新选择可用项目/).waitFor();
  assert.equal(await button(page,'创建空对话').isEnabled(),false);
  await page.getByLabel('发送消息').fill('保存草稿前核对归属');
  assert.equal(await button(page,'发送').isEnabled(),false);
  assert.equal(calls.length,0);
});

test('a saved answer can become evidence, reopen at the same revision and enter a new question without dispatch',async t=>{
  const {page,dialog,data,calls}=await setup(t);
  data.items=[];
  const question={id:cp,revision:1,title:'回款能否持续改善',status:'watching',conditions:[],updated_at:now};
  const desk={questions:[question],relations:[],suggestions:[],models:[],documents:[],unavailable:0};
  const resolved=[];
  await page.route('**/work/desk**',async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    if(req.method()==='GET'&&path===base+'/desk')return route.fulfill({json:desk});
    assert.equal(req.headers()['x-workbench-request'],'1');
    const body=req.postDataJSON();
    if(path===base+'/desk/relations'){
      assert.deepEqual([body.question_id,body.question_revision,body.item_id,body.item_revision,body.relation,body.status],
        [cp,1,saved,1,'qualify','confirmed']);
      const r={...body,id:old,revision:1,updated_at:now};
      desk.relations=[r];return route.fulfill({json:r});
    }
    if(path===base+'/desk/resolve'){
      assert.deepEqual(body.desk_refs,[{kind:'item',id:saved,revision:1}]);
      resolved.push(body.desk_refs);
      return route.fulfill({json:{items:[{...body.desk_refs[0],title:data.items[0].title,text:answer,url:workUrl(run,saved)+'&revision=1'}]}});
    }
    return route.abort();
  });
  await page.goto(origin+'/workspace/assistant?thread='+id);
  await page.getByText('资料、引用与导出',{exact:true}).click();
  await button(page,'整理这段回答').click();
  await button(dialog,'保存到项目').click();
  await link(dialog,'关联到判断').click();
  await button(page,'关联到当前判断').click();
  await dialog.getByLabel('它与假设的关系').selectOption('qualify');
  await dialog.getByLabel('依据与适用条件').fill('需核实季节性');
  await button(dialog,'确认关系').click();
  await page.locator('.rd-edge[data-suggest=false]').click();
  const href=await link(dialog,'核对固定原文 ↗').getAttribute('href');
  assert.equal(new URL(href,origin).searchParams.get('revision'),'1');
  await page.goto(new URL(href,origin).href);
  await dialog.locator('.wk-original').waitFor();
  assert.match(await dialog.innerText(),/现金流要剔除季节性/);
  await link(dialog,'带入会话 ↗').click();
  await dialog.getByRole('button',{name:/查看内容/}).click();
  await button(dialog,'确认带入本轮').click();
  await button(page,'查看带入原文').click();
  assert.match(await dialog.innerText(),/现金流要剔除季节性/);
  assert.ok(resolved.length>0);
  assert.deepEqual(calls.map(c=>c.p),[base+'/items']);
});
