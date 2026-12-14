import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';
const at='2026-01-01T02:00:00Z'
async function open(t,events,actions=[],failed=false,notes=[]){
  const f=await browserPage(425)
  t.after(async()=>{await f.browser.close();assert.deepEqual(f.errors,[]);assert.deepEqual(f.writes,[])})
  const {state,page}=f
  state.chat={thread_id:id,status:failed?'error':'idle',title:'回测',checkpoint_id:cp,
    messages:[{id:'q',role:'user',content:'请核对上次的预测'},...notes,...failed?[]:[{id:'a',role:'assistant',content:'已回测',final_answer:true}]],
    events:events.map(e=>({actor:'conversation',recorded_at:at,run_id:run,...e})),
    runs:[{created_at:at,elapsed_ms:47000,request_message_id:'q',run_id:run,status:failed?'error':'success'}]}
  state.evidence={checkpoint_id:cp,actions,items:[],citations:[],next_offset:null}
  await page.goto(origin+'/workspace/assistant?thread='+id)
  return f
}
test('workbook attempts share an expandable summary and separate safe details',async t=>{
  const tool='backtest_model_copy'
  const {page}=await open(t,[{kind:'stage',event:'delivery',objective:'本轮最多 32 次主模型响应'},
    ...['bad','good'].flatMap(call_id=>[
      {kind:'tool',event:'started',call_id,tool},
      {kind:'tool',event:'outcome',status:call_id==='bad'?'failed':'success',elapsed_ms:300,call_id,tool},
      {kind:'stage',event:'tool_result',actor:'evidence',status:call_id==='bad'?'failed':'completed',call_id,objective:tool}
    ])],['bad','good'].map(call_id=>({id:call_id,run_id:run,tool,call_id,status:call_id==='bad'?'failed':'completed',
      parameters:{'工作表':'Amazon'},result_fields:call_id==='bad'?{'未保存副本':'引用了当期值'}:{'回测期数':'7'}})))
  const flow=page.locator('.human-flow')
  await flow.getByText('已回测 7 期',{exact:true}).waitFor()
  assert.equal(await flow.locator('.flow-title').count(),1)
  assert.doesNotMatch(await flow.innerText(),/backtest_model_copy|32 次主模型/)
  await flow.locator('.flow-title').click()
  await flow.locator('.human-call summary').first().click()
  await flow.getByText('引用了当期值').waitFor()
  assert.match(await flow.innerText(),/Amazon/)
  assert.ok(await flow.evaluate(n=>n.scrollWidth<=n.clientWidth+2))
})
test('a malformed tool request offers a draft, never a second dispatch',async t=>{
  const {page}=await open(t,[{kind:'stage',event:'failure',objective:'模型返回了无法交付的工具指令。'}],[],true)
  await page.getByRole('button',{name:'起草接续请求'}).click()
  assert.match(await page.getByLabel('发送消息').inputValue(),/^\/resume/)
})
test('sandbox denial cannot be treated as an unsent request',async t=>{
  const {page}=await open(t,[{kind:'stage',event:'failure',objective:'沙箱拒绝访问'}],[],true)
  await page.getByText('需要核对执行权限').waitFor()
  assert.equal(await page.getByRole('button',{name:/起草接续请求|带回原问题/}).count(),0)
})
test('unsent failure restores only the draft and an uncertain receive never resends',async t=>{
  const {page}=await open(t,[{kind:'stage',event:'failure',error_code:'connect',error_phase:'tls',objective:'生成请求未发出。'}],[],true)
  await page.getByRole('button',{name:'带回原问题'}).click()
  assert.equal(await page.getByLabel('发送消息').inputValue(),'请核对上次的预测')
  assert.ok(await page.getByRole('button',{name:'带回原问题'}).isDisabled())
})
test('lost response offers status sync without a new paid dispatch',async t=>{
  const {page}=await open(t,[{kind:'stage',event:'failure',error_code:'read',error_phase:'stream',objective:'接收响应超时。'}],[],true)
  await page.getByRole('button',{name:'同步运行状态'}).click()
  await page.getByText('未收到完整回答').waitFor()
  assert.equal(await page.getByRole('button',{name:'带回原问题'}).count(),0)
  assert.equal(await page.getByLabel('发送消息').inputValue(),'')
})

test('public updates precede actions and a saved checkpoint retains complete evidence',async t=>{
  const plan='我先核对同一版预测和实绩。'
  const {page}=await open(t,[
    {kind:'stage',event:'progress',objective:plan},
    {kind:'tool',event:'started',tool:'inspect_model_workbook',call_id:'r'},
    {kind:'tool',event:'outcome',tool:'inspect_model_workbook',call_id:'r',status:'success'},
  ],[],false,[
    {id:'p',role:'assistant',content:plan},
    {id:'i',role:'assistant',content:'**阶段底稿（尚未定稿）**\n\n已找到两版回测（均为 revision 1、state=review、is_trial_copy=true），但样本不同。\n\n**目前依据**\n\n核对原始工作表 C18\n\n**仍待核对**\n\n仍需确认期间。'}
  ])
  await page.locator('.human-plan').filter({hasText:plan}).waitFor()
  assert.equal(await page.getByText(plan,{exact:true}).count(),1)
  await page.getByText('已找到两版回测，但样本不同。').waitFor()
  const note=page.getByLabel('阶段进展')
  assert.doesNotMatch(await note.innerText(),/is_trial_copy/)
  await note.getByText('查看阶段底稿与依据').click()
  assert.match(await note.innerText(),/is_trial_copy=true/)
  assert.match(await note.innerText(),/C18/)
})

test('a delivered answer folds the review draft but keeps it inspectable',async t=>{
  const {page}=await open(t,[],[],false,[{id:'stage',role:'assistant',content:'**阶段判断（尚待核对）**\n\n本次先核对模型版本。'}])
  const text=page.getByText('本次先核对模型版本。',{exact:true})
  await page.getByText('已回测',{exact:true}).waitFor()
  assert.equal(await text.isVisible(),false)
  await page.getByText('查看复核前的判断').click()
  await text.waitFor()
})

test('mid-run text goes to this run only, persists and stays available for follow-up if late',async t=>{
  const {page,state,browser,writes,errors}=await browserPage(425)
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[])})
  const posted=[]
  state.chat={thread_id:id,status:'busy',title:'回测',checkpoint_id:cp,directions:[],
    messages:[{id:'q',role:'user',content:'比较误差'}],events:[],
    runs:[{created_at:at,request_message_id:'q',run_id:run,status:'running'}]}
  await page.route('**/conversations/'+id+'/runs/'+run+'/directions',route=>{
    if(route.request().method()==='GET')return route.fulfill({json:state.chat.directions})
    const body=route.request().postDataJSON()
    posted.push(body)
    const saved={...body,run_id:run,created_at:at,received_at:null}
    state.chat.directions=[saved]
    return route.fulfill({json:saved})
  })
  await page.goto(origin+'/workspace/assistant?thread='+id)
  const input=page.locator('#assistant-message')
  await input.fill('优先核对最大误差')
  await page.getByRole('button',{name:'补充指令'}).click()
  await page.getByText(/等待模型下一步读取/).waitFor()
  assert.equal(await input.inputValue(),'')
  assert.equal(posted.length,1)
  assert.equal(posted[0].text,'优先核对最大误差')
  assert.equal(await page.getByText('模型已带着这条补充返回响应').count(),0)
  state.chat.runs[0].status='success'
  state.chat.status='idle'
  state.chat.messages.push({id:'a',role:'assistant',content:'已回测',final_answer:true})
  await page.reload()
  await page.getByRole('button',{name:'带到下一轮'}).click()
  assert.equal(await input.inputValue(),'优先核对最大误差')
  assert.equal(posted.length,1)
})
