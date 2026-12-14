import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';

test('project disagreements use the loaded response and never auto-send a follow-up',async t=>{
  const {browser,page,state,requests,writes,errors}=await browserPage(1150);
  t.after(()=>browser.close());
  const r={title:'原先推算',receipt:'read',revision:1,url:'/workspace/projects?project='+run+'&document=doc',
    ref:'J1',linked:true,changes:[],updates:0,excerpt:'两个口径仍有差异。'};
  const change={status:'revise',view:'旧口径',reason:'按原表更正',next_check:'检查修订版',receipt:'b'};
  const a={period:'2030E', net:'-25'},b={period:'2031E',net:'-10.0000000000002'},c={period:'2030 全年',net:'-5'};
  const judgments=[{...r,cash:{base:a,target:b,unit:'万元',change:'14.9999999999998'},
    trials:[{ref:'J1',alternate:'J2',flips:true,change:'-5.0000000000002'}]},
    {...r,title:'独立底稿',ref:'J2',linked:false,updates:2,cash:{base:c,target:c,unit:'万元',change:'0'},
    changes:[{...change,reason:'尚无法判断',status:'open',receipt:'a'},change]}];
  const latest={view:'latest',snapshot:'a',checkpoint_id:cp,thread_id:id,title:'研究判断',status:'idle',personal_project_id:run,
    messages:[{id:'q',role:'user',content:'问',turn_index:1},{id:'a',role:'assistant',content:'答',final_answer:true,judgments,turn_index:1}],
    runs:[{run_id:run,status:'success',request_message_id:'q'}],events:[],deferred_turns:[],deferred_runs:[]};
  state.extra=u=>u.pathname.endsWith('/'+id)?latest:undefined;
  state.evidence={checkpoint_id:cp,actions:[],items:[],citations:[],next_offset:null};
  await page.goto(origin+'/workspace/assistant?thread='+id);
  const el=page.locator('.jt-panel');
  await el.getByRole('button',{name:/判断与分歧/}).waitFor();
  const count=()=>requests.filter(u=>u.pathname.endsWith('/'+id)).length;
  const before=count();
  const alert=el.locator('.jt-basis');
  await alert.getByText(/更换基期后/).click();
  const text=await alert.innerText();
  for(const expected of ['缺口 25','缺口 10','增加 15','2030 全年','减少 5 万元','仅作敏感性检查'])
    assert.ok(text.includes(expected),expected);
  assert.doesNotMatch(text,/\.\d{5}/);
  await alert.locator('summary').click();
  await el.getByRole('button',{name:/判断与分歧/}).click();
  await el.getByRole('button',{name:/未见来源链接/}).click();
  assert.equal(await el.locator('li').count(),1);
  await el.getByText('核对已读版本与历次意见').click();
  await el.getByText('尚无法判断').waitFor();
  await el.getByRole('button',{name:/^待核对或未表态/}).first().click();
  await el.getByText('未表态',{exact:true}).waitFor();
  await el.getByText('起草追问').click();
  assert.match(await page.locator('#assistant-message').inputValue(),/^\/resume/);
  assert.equal(count(),before);
  assert.deepEqual(writes,[]);
  assert.deepEqual(errors,[]);
});
