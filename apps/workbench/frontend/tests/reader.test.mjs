import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';

const study=origin+'/workspace/session?thread='+id+'&view=';
const chat=origin+'/workspace/assistant?thread='+id;
test('interrupted turn retains a readable source and distinguishes sending from citation',async t=>{
  const {page,state}=await setup(t);
  state.chat.messages=[{id:'q',role:'user',content:'核对原件'}];
  state.chat.runs=[{run_id:run,status:'error',request_message_id:'q',request_message:'核对原件'}];
  Object.assign(state.evidence.actions[0],{request_message_id:'q',sent_passages:1});
  const saved={...item,sent_passage:true,read_url:path('a').replace('/research-sessions/','/conversations/')};
  state.evidence.items=[saved];
  const read=state.read;
  state.read=u=>({...read(u),item:saved});
  await page.goto(chat);
  const section=page.getByLabel('本轮阶段记录');
  await section.getByText(/保留 1 项可回读材料/).waitFor();
  await section.getByRole('button').click();
  await page.getByText(/公司披露单位毛利 12 元/).first().waitFor();
  await page.getByText(/是否在结论中引用/).first().waitFor();
});
const root='/api/v1/research-sessions/'+id+'/evidence/';
const path=(key,checkpoint=cp)=>root+key.repeat(64)+'?checkpoint_id='+checkpoint;
const original={entity_id:'COMPANY::demo',document_id:'SRC::filing',passage_id:'CHUNK::exact',passage_offset:71,title:'示例公司年度报告'};
const item={id:'a',action_id:'one',kind:'document',stage:'read',title:'原始披露',read_url:path('a'),sha256:'same',version:'v1',original};
const citation={claim:{statement:'毛利下滑需要结合产品结构核对',kind:'judgment',citation_quotes:{src:['单位毛利 12 元']}},sources:[{source_id:'src',title:'年度报告'}]};
const report={title:'示例研究',narrative_markdown:'## 收入与成本\n\n毛利变化 [P01:C1]\n\n## 待验证\n\n后续核对产品结构。',citations:{'P01:C1':citation}};
const event={kind:'tool',tool:'read_company_library',actor:'lead',run_id:run,call_id:'call',event:'outcome',status:'success'};
async function setup(t,width){
  const ctx=await browserPage(width);
  const {browser,page,errors,writes,state}=ctx;
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);});
  state.study={thread_id:id,title:'研究示例',status:'idle',phase:'human_review',report,report_version:1,checkpoint_id:cp,
    runs:[{run_id:run,status:'success'}],activity_events:[event,{...event,run_id:'stale'}]};
  state.chat={thread_id:id,title:'普通问答',status:'idle',checkpoint_id:cp,runs:state.study.runs,
    messages:[{id:'answer',role:'assistant',content:'📊 毛利变化 [1]。',final_answer:true}],events:[event]};
  state.evidence={checkpoint_id:cp,report_version:1,next_offset:null,warnings:[],
    actions:[{id:'one',call_id:'call',run_id:run,operation:'read',tool:event.tool,status:'completed'}],
    items:[item,{...item,id:'b',stage:'candidate',title:'没有正文的线索',read_url:null,original:null}],citations:[]};
  state.read=url=>({item,text:url.searchParams.has('offset')?'下一段原文':'公司披露单位毛利 12 元，需核对。',offset:Number(url.searchParams.get('offset')),next_offset:url.searchParams.has('offset')?null:20});
  state.source=()=>({source_id:'src',title:'固定底稿',text:'公司披露单位毛利 12 元，需核对。'});
  page.setDefaultTimeout(12000);
  return ctx;
}

test('public search distinguishes returned text, discovery and failure, keeping saved text beside a safe external link',async t=>{
  const {page,state}=await setup(t);
  const url='https://www.sec.gov/Archives/example.htm?part=2#cash';
  state.study.activity_events=[{...event,tool:'read_public_source'}];
  state.evidence.actions=[
    {...state.evidence.actions[0],tool:'read_public_source',operation:'search'},
    {id:'two',tool:'read_public_source',operation:'read',status:'failed',run_id:run},
  ];
  state.evidence.items=[{...item,document_id:'WEB::example',characters:37,original:null,public_url:url}];
  const read=state.read;
  state.read=u=>({...read(u),item:state.evidence.items[0]});
  await page.goto(study+'activity');
  await page.getByText(/最近一次网页操作失败记录/).first().waitFor();
  await page.getByText('逐项活动与筛选结果').click();
  await page.locator('.trail-call .trace-button').filter({hasText:'搜索公开网页 · 读回 37 个字符'}).click();
  const external=page.getByRole('link',{name:'打开发布方页面'});
  assert.equal(await external.getAttribute('href'),url);
  assert.equal(await external.getAttribute('rel'),'noopener noreferrer');
  assert.equal(await external.getAttribute('target'),'_blank');
  await page.locator('dialog .read-original').waitFor();
});

test('publisher links reject credentials, unsafe protocols, private targets and search-only candidates',async t=>{
  const {page,state}=await setup(t);
  const invalid=['http://example.org','https://user:pw@example.org','javascript:alert(1)','//example.org',
    'https://localhost/file','https://127.0.0.1/path','https://example.org/?access_token=demo'];
  state.evidence.items=invalid.map((public_url,i)=>({...item,id:String(i),title:'安全检查'+i,public_url,original:null}));
  state.evidence.items.push({...item,id:'candidate',title:'仅候选',stage:'candidate',original:null,public_url:'https://example.org/'});
  await page.goto(study+'activity');
  await page.getByText('逐项活动与筛选结果').click();
  await page.locator('.trail-call .trace-button').click();
  for(const name of [...invalid.map((_,i)=>'安全检查'+i),'仅候选']){
    await page.getByRole('dialog').getByRole('button',{name:new RegExp(name)}).click();
    assert.equal(await page.getByRole('link',{name:'打开发布方页面'}).count(),0);
  }
});

test('one click opens pinned source, highlights quote and restores the reading position',async t=>{
  const {page,requests}=await setup(t);
  await page.goto(study+'report');
  const cite=page.getByRole('button',{name:'依据 1',exact:true});
  await cite.click();
  const dialog=page.getByRole('dialog');
  await dialog.getByText(citation.claim.statement).waitFor();
  await dialog.locator('mark').getByText('单位毛利 12 元').waitFor();
  assert.equal(requests.find(u=>u.pathname.endsWith('/source')).searchParams.get('checkpoint_id'),cp);
  await page.keyboard.press('Escape');
  await dialog.waitFor({state:'hidden'});
  await page.waitForFunction(()=>document.activeElement?.classList.contains('rs-cite'));
  assert.equal(await cite.evaluate(b=>b===document.activeElement),true);
  await page.getByRole('button',{name:/结论与依据/}).click();
  await page.getByLabel('筛选判断与来源').fill('产品结构');
  await page.locator('.read-list button').click();
  await dialog.getByRole('button',{name:'关闭，返回阅读'}).click();
  await page.locator('.read-toolbar').getByRole('button',{name:'查找',exact:true}).click();
  await page.getByLabel('查找正文').fill('后续核对');
  await page.locator('.read-search').getByText('1 / 1').waitFor();
});

test('an exact report binding opens the longer evidence and points at the correct public passage',async t=>{
  const {page,state,requests}=await setup(t,390);
  state.evidence.citations=[{citation_id:'P01:C1',field:'narrative_markdown',claim:citation.claim.statement,
    sources:[{...item,stage:'cited',source_id:'src',quotes:['单位毛利 12 元']}]}];
  const read=state.read;
  state.read=u=>({...read(u),item:state.evidence.citations[0].sources[0]});
  await page.goto(study+'report');
  await page.locator('.trail-open').waitFor();
  await page.locator('.rs-report-pane .rs-cite').click();
  await page.locator('dialog mark').first().waitFor();
  const link=await page.getByRole('link',{name:'去知识库看这一段'}).first().getAttribute('href');
  const params=new URL(link,origin).searchParams;
  assert.equal(params.get('doc'),original.document_id);assert.equal(params.get('at'),'71');assert.equal(params.get('passage'),original.passage_id);
  await page.getByRole('button',{name:'继续读取原文'}).click();
  await page.getByText(/下一段原文/).waitFor();
  assert.match(await page.locator('.read-original').innerText(),/单位毛利 12 元.*下一段原文/);
  assert.equal(await page.locator('.read-dialog').evaluate(d=>d.scrollWidth<=d.clientWidth),true);
  assert.equal(requests.some(u=>u.pathname.endsWith('/source')),false);
});

test('run actions link only by run and call, with separate candidates, pagination and revoked access',async t=>{
  const {page,state,requests}=await setup(t);
  const first=state.evidence;
  state.evidence=u=>u.searchParams.get('offset')==='0'?{...first,next_offset:1}:
    {...first,items:[{...item,id:'other',kind:'history',title:'旧稿',original:null,read_url:path('b')}],actions:[]};
  await page.goto(study+'activity');
  await page.getByText('逐项活动与筛选结果').click();
  await page.locator('.trail-call .trace-button').click();
  await page.locator('dialog .read-original').waitFor();
  await page.getByRole('button',{name:'搜索候选',exact:true}).click();
  await page.getByText(/这条记录没有可打开的原文/).waitFor();
  await page.keyboard.press('Escape');
  await page.locator('.trail-open').click();
  await page.getByRole('button',{name:'载入更多记录'}).click();
  state.read=()=>null;
  await page.getByRole('dialog').getByRole('button',{name:/旧稿/}).click();
  await page.getByText(/当前账号已无权/).waitFor();
  assert.equal(await page.locator('dialog .read-original').count(),0);
  const next=requests.find(u=>u.pathname.endsWith('/evidence')&&u.searchParams.get('offset')==='1');
  assert.equal(next.searchParams.get('checkpoint_id'),cp);assert.equal(next.searchParams.get('run_id'),run);
  assert.equal(await page.locator('.trail-call').count(),1);
});

test('a chat marker binds only at the exact Unicode offset and rejects other-thread or external read paths',async t=>{
  const {page,state,requests}=await setup(t);
  const content=state.chat.messages[0].content,start=Array.from(content).indexOf('[');
  const binding={field:'content',citation_id:'a',message_id:'answer',claim:'核对毛利',marker:'[1]',start,end:start+3,sources:[item]};
  state.evidence.citations=[binding,{...binding,start:0},{...binding,message_id:'other'}];
  state.evidence.items.push({...item,id:'c',read_url:'https://example.invalid/private'});
  await page.goto(chat);
  const button=page.locator('.fs-assistant-message .trace-button:visible');
  await button.first().waitFor();assert.equal(await button.count(),1);await button.click();
  await page.getByText(/这条记录没有可打开的原文/).waitFor();
  assert.equal(requests.some(u=>u.pathname.includes('/evidence/')),false);
});

test('a mismatched saved version never displays text and a previous run cannot supply a call link',async t=>{
  const {page,state}=await setup(t);
  state.evidence.actions[0].run_id='another';
  state.read=()=>({item:{...item,sha256:'changed'},offset:0,next_offset:null,text:'错误版本正文'});
  await page.goto(study+'activity');
  await page.locator('.trail-open').click();
  await page.getByText(/原文位置不一致/).waitFor();
  assert.equal(await page.getByText('错误版本正文').count(),0);
  assert.equal(await page.locator('.trail-call .trace-button').count(),0);
});

test('a calculation opens its saved input and can return to the formula',async t=>{
  const {page,state}=await setup(t);
  state.source=u=>u.searchParams.get('source_id')==='input'?{source_id:'input',text:'输入来源原文'}:
    {source_id:'src',calculation:{expression:'a / 2',value_decimal:'6',result_unit:'元',operands:{a:{source_id:'legacy',value_decimal:'12'}},operand_source_aliases:{legacy:'input'}}};
  await page.goto(study+'report');
  await page.locator('.rs-report-pane .rs-cite').click();
  await page.getByRole('button',{name:'查看操作数 a 来源'}).click();
  await page.getByText('输入来源原文').waitFor();
  await page.getByRole('button',{name:'返回上一级计算'}).click();
  await page.getByText(/a \/ 2 = 6/).waitFor();
});

test('long answers keep controls beside the text and release the toolbar on narrow screens',async t=>{
  const {page,state}=await setup(t,1640);
  const block='经营活动现金流需要结合投资支出和营运资本的变化核对。'.repeat(22);
  state.chat.messages[0].content=['## 经营现金流',block,'## 利润对照','| 项目 | 上年 | 本年 |','| --- | ---: | ---: |','| 净利润 | 100 | 120 |','',block,'## 下一期','跟踪线索',block].join('\n');
  await page.goto(chat);
  const doc=page.locator('.read-document'),bar=doc.locator('.read-toolbar'),body=doc.locator('.read-manuscript');
  const box=async locator=>{const rect=await locator.boundingBox();assert.ok(rect);return rect;};
  await page.locator('.answer-unbound').waitFor({state:'attached'});
  await body.locator('table').evaluate(n=>n.scrollIntoView({block:'center'}));
  const beside=async()=>{const a=await box(body),b=await box(bar);assert.ok(b.x>=a.x+a.width-1);};
  await beside();
  assert.ok((await box(bar)).width<60);
  assert.ok((await box(bar)).y>=0);
  await bar.getByRole('button',{name:/目录/}).click();
  await beside();
  await bar.getByRole('button',{name:/利润对照/}).click();
  assert.equal(await bar.locator('.read-list').count(),0);
  await bar.getByRole('button',{name:'放大正文'}).click();
  await bar.getByRole('button',{name:'标准字号'}).click();
  await bar.getByRole('button',{name:'查找',exact:true}).click();
  await bar.getByLabel('查找正文').fill('跟踪线索');
  await bar.getByText('1 / 1').waitFor();
  await beside();
  await bar.getByLabel('查找正文').press('Escape');
  await page.setViewportSize({width:390,height:844});
  await body.locator('table').scrollIntoViewIfNeeded();
  assert.equal(await bar.evaluate(n=>getComputedStyle(n).position),'static');
  assert.ok((await box(bar)).y+(await box(bar)).height<=(await box(body)).y+1);
  assert.equal(await doc.evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
});

test('a cross-period check refuses the wrong CALC body and a changed financial record ID',async t=>{
  const {page,state}=await setup(t);
  const calc={...item,kind:'calculation',stage:'calculated',source_id:'CALC::expected',original:null};
  const fact={...item,id:'b',kind:'financial',stage:'data',source_id:'dataset',record_id:'one',title:'核验具体行',read_url:path('b'),original:null};
  state.evidence.items=[calc,fact];
  state.read=u=>u.pathname.endsWith('a')?{item:calc,text:JSON.stringify({calculation_id:'CALC::other',expression:'wrong'}),offset:0,next_offset:null}:
    {item:{...fact,record_id:'two'},text:'错误财务原行',offset:0,next_offset:null};
  await page.goto(study+'activity');
  await page.getByText('逐项活动与筛选结果').click();
  await page.locator('.trail-call .trace-button').click();
  await page.getByText(/计算编号不一致/).waitFor();
  await page.locator('dialog .read-choice').filter({hasText:'核验具体行'}).click();
  await page.getByText(/原文位置不一致/).waitFor();
  assert.equal(await page.getByText('错误财务原行').count(),0);
});

test('a cross-period check follows nested calculations to a later page and identifies assumptions',async t=>{
  const {page,state}=await setup(t);
  const first=state.evidence;
  const row=(k,kind,title)=>({...item,id:k,kind,title,original:null,source_id:k,read_url:path(k),
    stage:kind==='financial'?'data':'calculated'});
  const check=row('a','calculation','对账行'),calc=row('b','calculation','推算行'),fact=row('c','financial','原披露行');
  Object.assign(fact,{source_id:'dataset',record_id:'c',version:'filing-v1'});
  first.actions[0].reconciliation='mismatch';
  first.actions[0].signals=[{label:'应付',signal:'单季与累计同比反向',period:'第三季',rows:['a']}];
  state.evidence=u=>u.searchParams.get('offset')==='0'?{...first,items:[check],next_offset:1}:{...first,items:[calc,fact],actions:[]};
  state.read=u=>{
    const i=[check,calc,fact].find(x=>x.read_url===u.pathname+u.search);
    return {item:i,offset:0,next_offset:null,text:JSON.stringify(i===check?
      {expression:'a-b',value_decimal:'2',table:{kind:'check',period:'前三季',check:'matched'},operands:{a:{source_id:'b',value_decimal:'12'},b:{literal:'10',authority:'assumption',assumption_note:'测算基准'}}}:
      i===calc?{expression:'x',value_decimal:'12',operands:{x:{source_id:'c',value_decimal:'12'}}}:{concept:'回款原始科目',value:'12'})};
  };
  await page.goto(study+'activity');
  await page.getByText('逐项活动与筛选结果').click();
  await page.locator('.trail-call .trace-button').click();
  await page.getByText('存在差额',{exact:true}).waitFor();
  await page.getByLabel('本批对账').getByText(/单季与累计同比反向/).waitFor();
  const batch=page.getByLabel('本批对账');
  await batch.locator('summary').click();
  await batch.locator('tbody button').first().click();
  assert.equal(await batch.locator('table').isVisible(),false);
  await page.getByText(/测算基准/).first().waitFor();
  if(await page.getByText('继续查找输入出处').count())await page.getByText('继续查找输入出处').click();
  await page.getByText('展开上一步计算').click();
  await page.getByText('查看输入财务行').click();
  await page.getByText('回款原始科目',{exact:true}).waitFor();
});

test('a published research progress event opens only the matching action in this run',async t=>{
  const {page,state}=await setup(t);
  const progress={...event,kind:'stage',event:'progress',status:'planned'};
  state.study.activity_events=[progress,{...progress,call_id:'other',objective:'另一项工作'}];
  await page.goto(study+'activity');
  await page.getByRole('button',{name:/有查阅记录\s*1/}).click();
  assert.equal(await page.locator('.fs-live-feed').getByText('另一项工作').count(),0);
  const row=page.locator('.fs-live-feed .trail-action button');
  await row.click();
  await page.locator('.read-dialog .read-original').getByText(/单位毛利/).waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:/阶段与交付/}).click();
  await page.locator('.fs-live-feed').getByText('另一项工作').waitFor();
});

test('organization report uses the selected project checkpoint and labels partial captures',async t=>{
  const {page,state,requests}=await setup(t);
  const project={id:'group',organization_id:'org',organization_name:'示例组织',name:'示例项目',role:'researcher',archived:false};
  state.extra=u=>{
    const p=u.pathname;
    if(p.endsWith('/business/workspaces/projects'))return {items:u.searchParams.get('archived')==='true'?[]:[project],next_offset:null};
    if(p.endsWith('/projects/group'))return project;
    if(p.endsWith('/members')||p.endsWith('/executions'))return [];
    if(p.endsWith('/group/research'))return {items:[{execution_id:'original',title:report.title,has_report:true}],next_offset:null};
    if(p.endsWith('/group/research/original'))return {title:report.title,status:'idle',checkpoint_id:'saved-project-version',report_version:2,report,conversation:[]};
  };
  state.source=()=>({source_id:'src',title:'年报快照',text:'单位毛利 12 元',partial:true,available_characters:9});
  await page.goto(origin+'/workspace/projects?scope=organization&project=group&view=research&execution=original');
  await page.locator('.rs-cite').first().click();
  const dialog=page.locator('dialog.read-dialog');
  await dialog.getByText(/只保留了预览/).waitFor();
  await dialog.locator('mark').first().waitFor();
  const url=requests.find(u=>u.pathname.endsWith('/source'));
  assert.match(url.pathname,/organization-projects\/group\/research\/original\/source$/);
  assert.equal(url.searchParams.get('checkpoint_id'),'saved-project-version');
  assert.equal(url.searchParams.get('source_id'),'src');
});

test('chat puts the latest action above the answer and opens its material list directly',async t=>{
  const {page,state}=await setup(t);
  state.chat.runs=[{run_id:run,status:'running'}];
  state.chat.events=[{...event,event:'started',status:'pending'}];
  await page.goto(chat);
  await page.locator('.chat-now').getByText(/查看动态/).waitFor();
  assert.match(await page.locator('.chat-now').innerText(),/等待返回.*查询公司原文/);
  await page.getByRole('button',{name:'查阅资料',exact:true}).click();
  await page.getByRole('dialog',{name:'查阅与引用'}).waitFor();
  await page.keyboard.press('Escape');
});

test('a verified filing opens without a company card and a changed document stays hidden',async t=>{
  const {page,state,requests}=await setup(t);
  const doc=original.document_id;
  const url=origin+'/workspace/assets?'+new URLSearchParams({view:'library',original:'1',doc,passage:original.passage_id,at:'71',digest:'original',citedPassage:original.passage_id,passageDigest:'segment'});
  state.extra=u=>{
    if(u.pathname.endsWith('/presentation'))return {kind:'body'};
    if(u.pathname.includes('/research-sources/'))return {
      source:{id:doc,title:'独立申报文件',digest:'original',metadata:{}},offset:71,total:72,
      items:[{id:original.passage_id,digest:'segment',locator:'第 72 段',body:'文件原句，只出现在此段。'}]
    };
  };
  await page.goto(url);
  await page.getByText('文件原句，只出现在此段。').waitFor();
  assert.ok(requests.some(u=>u.searchParams.get('passage_id')===original.passage_id&&u.searchParams.get('offset')==='71'));
  await page.goto(url.replace('passageDigest=segment','passageDigest=changed'));
  await page.getByText(/所引段落与保存的版本不一致/).waitFor();
  assert.equal(await page.getByText('文件原句，只出现在此段。').count(),0);
  await page.goto(url.replace('digest=original','digest=another'));
  await page.getByText(/无法确认所引文件的版本/).waitFor();
  assert.equal(await page.getByText('文件原句，只出现在此段。').count(),0);
});

test('an unlinked operation remains inspectable without attributing it to the chat answer',async t=>{
  const {page,state}=await setup(t);
  state.evidence.actions[0].call_id=null;
  state.evidence.actions.push({id:'gap',run_id:run,tool:event.tool,operation:'read',status:'completed'});
  await page.goto(chat);
  await page.getByRole('button',{name:'查阅资料',exact:true}).click();
  const picker=page.getByLabel('按操作查找');
  await picker.selectOption('gap');
  await page.getByText(/这次操作没有可回读的材料/).waitFor();
  await picker.selectOption('one');
  await page.locator('.read-dialog .trail-item').first().waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.chat-trace .trace-button').count(),0);
  assert.equal(await page.locator('.answer-bindings').count(),0);
});

test('review quote searches the displayed version across emphasis without changing the report',async t=>{
  const {page,state,requests}=await setup(t);
  state.study.report={...report,narrative_markdown:'## 观察\n\n增长**仍待**确认。'};
  state.study.report_review={unresolved_data_requests:[],research_limitations:[],summary:'需要补充证据',findings:[{finding_id:'R1',severity:'material',report_quote:'增长仍待确认',diagnosis:'证据不足',requested_change:'补充出处'}]};
  await page.goto(study+'report');
  await page.getByRole('button',{name:/查看复核/}).click();
  await page.getByRole('button',{name:'在本版报告中查找这段话'}).click();
  await page.locator('.read-search').getByText('1 / 1').waitFor();
  assert.ok(requests.filter(u=>u.pathname.endsWith('/evidence')).every(u=>u.searchParams.get('checkpoint_id')===cp&&u.searchParams.get('include_live')==='false'));
});

test('an older report pins its own evidence and never follows a newer checkpoint link',async t=>{
  const {page,state,requests}=await setup(t);
  const old='00000000-0000-0000-0000-000000000009';
  state.study.report_version=2;
  state.extra=u=>{
    if(u.pathname.endsWith('/report-versions'))return {versions:[{version:1,checkpoint_id:old,title:'原稿'}],next_cursor:null};
    if(u.pathname.endsWith('/report-versions/'+old))return {checkpoint_id:old,report_version:1,report};
  };
  const base=state.evidence;
  state.evidence=u=>u.searchParams.get('checkpoint_id')===old?{...base,checkpoint_id:old,citations:[
    {citation_id:'P01:C1',field:'narrative_markdown',sources:[{...item,source_id:'src',read_url:path('a',cp)}]}
  ]}:{...base,report_version:2};
  await page.goto(study+'report');
  await page.getByLabel('阅读报告版本').selectOption(old);
  await page.getByText('历史稿 v1').waitFor();
  await page.locator('.rs-report-pane .trail-open').waitFor();
  await page.locator('.rs-report-pane .rs-cite').click();
  await page.locator('.read-dialog mark').first().waitFor();
  assert.ok(requests.some(u=>u.pathname.endsWith('/evidence')&&u.searchParams.get('checkpoint_id')===old&&u.searchParams.get('include_live')==='false'));
  assert.equal(requests.find(u=>u.pathname.endsWith('/source')).searchParams.get('checkpoint_id'),old);
  assert.equal(requests.some(u=>u.pathname.includes('/evidence/')),false);
});

test('a private archive keeps its saved text, navigation and download without inventing native events',async t=>{
  const {page,state,requests}=await setup(t);
  const ref={kind:'document',asset_id:'doc',version_id:'fixed',project_id:'archive'};
  const current={ref,title:'【历史稿】公司回顾',sequence:1,role:'report',status:'complete',access_status:'active',created_at:'2025-01-03'};
  state.extra=u=>{
    if(u.pathname.endsWith('/asset-workspace/projects/archive'))return {items:[{...ref,current,versions:[current]}]};
    if(u.pathname.endsWith('/asset-workspace/profile'))return {version:0,body:''};
    if(u.pathname.endsWith('/projects'))return {projects:[{id:'archive',name:'历史研究'}],assignments:{},revision:0,pinned:[]};
  };
  state.archive=selected=>selected.version_id==='fixed'?{version:current,editable:false,text:'## 现金流\n\n原稿留存内容。',truncated:false}:null;
  await page.goto(origin+'/workspace/assets?view=project&project=archive&asset=fixed');
  const article=page.getByLabel('资产正文');
  await article.getByText(/原稿留存内容/).waitFor();
  await article.getByText(/未保存的查阅过程/).waitFor();
  await article.getByRole('button',{name:/目录/}).click();
  await article.locator('.read-list button').click();
  assert.match(await page.getByRole('link',{name:'下载原文件'}).getAttribute('href'),/fixed\/download$/);
  assert.equal(requests.some(u=>u.pathname.includes('/evidence')),false);
});
