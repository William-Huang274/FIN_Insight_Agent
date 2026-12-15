import {chromium} from 'playwright';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {randomInt} from 'node:crypto';
import test from 'node:test';
import assert from 'node:assert/strict';
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs';
import {mergeEvents,currentGeneration,failureInfo,publicText} from '../vite/src/app/researchActivity.ts';

const started={kind:'model',event:'started',actor:'conversation',run_id:run,call_id:'first',model:'gpt-6.2-sol',recorded_at:'2026-01-02T01:00:00Z'};
const snap=(sequence,preview_text,status='writing',extra={})=>({...started,kind:'stage',event:'generation',sequence,status,preview_text,...extra});
const chat=origin+'/workspace/assistant?thread='+id;
const active={thread_id:id,title:'公开资料核对',messages:[{id:'q',role:'user',content:'收入与经营现金流如何变化？'}],
  events:[started],runs:[{run_id:run,status:'running'}],status:'busy'};

test('generation snapshots replace, never concatenate, revive a closed call or mix runs',()=>{
  const rows=mergeEvents([snap(4,'新版'),snap(2,'旧版')],[snap(3,'乱序'),snap(4,'新版'),snap(2,'并行','writing',{call_id:'other'}),snap(9,'另一轮','writing',{run_id:'else'})]);
  assert.deepEqual(currentGeneration(rows,run).map(e=>e.preview_text),['新版','并行']);
  for(const status of ['completed','failed','withdrawn']){
    assert.deepEqual(currentGeneration([snap(5,'撤销',status),snap(4,'迟到')],run),[]);
  }
  assert.equal(currentGeneration([snap(1,'一段'),snap(2,undefined)],run)[0].preview_text,undefined);
  assert.equal(currentGeneration([snap(1,'内容','tool')],run)[0].preview_text,undefined);
  assert.deepEqual(currentGeneration([snap(1,'内容'),{...started,event:'outcome'}],run),[]);
  assert.deepEqual(currentGeneration([snap(1,'内容')],undefined),[]);
  assert.equal(currentGeneration([snap(8,'缓存')],run,[snap(7,null)])[0].preview_text,undefined);
  for(const raw of ['<think>隐藏','<｜｜DSML｜｜invoke','{"arguments":"private"}','<tool_call>','<analysis>'])assert.equal(publicText(raw),false);
});

test('old failure stays unclassified, with elapsed time and the independent end event',()=>{
  const info=failureInfo([{...started,event:'outcome',status:'provider_failed',elapsed_ms:90825.843},
    {...started,kind:'stage',event:'failure',objective:'原生checkpoint，检查工具、权限或上下文容量',recorded_at:'2026-01-02T01:01:31Z'}]);
  assert.equal(info.duration,'90.8 秒');assert.equal(info.at,'2026-01-02T01:01:31Z');
  assert.doesNotMatch(info.message,/超时|上下文/);
});

async function setup(t,width){
  const f=await browserPage(width),{browser,page,state,errors,writes}=f;
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);});
  state.chat=structuredClone(active);
  state.evidence={checkpoint_id:cp,actions:[],items:[],citations:[],warnings:[],next_offset:null};
  await page.addInitScript(()=>{
    window.EventSource=class extends EventTarget{
      constructor(url){super();window.channel=this;this.url=url;setTimeout(()=>this.onopen?.(),0);}
      close(){}
    };
  });
  const emit=(value,type='custom')=>page.evaluate(([v,type])=>window.channel.dispatchEvent(new MessageEvent(type,{data:JSON.stringify(v)})),[value,type]);
  const disconnect=()=>page.evaluate(()=>window.channel.onerror());
  const open=async()=>{await page.goto(chat);await page.waitForFunction(()=>!!window.channel);};
  return {...f,emit,disconnect,open,preview:page.locator('.gen-preview')};
}

test('streamed public prose renders Chinese emphasis and safe sources before the final message',async t=>{
  const {open,emit,preview}=await setup(t);
  await open();
  await emit(snap(1,'**核对：**查阅[季报](https://example.org/report)'));
  await preview.locator('strong').filter({hasText:'核对：'}).waitFor();
  const link=preview.getByRole('link',{name:'季报'});
  assert.equal(await link.getAttribute('target'),'_blank');
  assert.equal(await link.getAttribute('rel'),'noopener noreferrer');
  await emit(snap(2,undefined,'withdrawn'));
  await preview.waitFor({state:'detached'});
});

test('chat streams public snapshots, clears protocol text and replaces the preview with one saved answer',async t=>{
  const {page,state,open,emit,preview,disconnect}=await setup(t);
  await open();
  await emit(snap(1,null,'accepted',{reasoning:'不可见推理',arguments:'不可见参数'}));
  await page.locator('.chat-now').getByText(/查看动态/).waitFor();
  assert.match(await page.locator('.chat-now').innerText(),/已接收/);
  assert.equal(await page.locator('.trail-counts').count(),0);
  await emit(snap(2,'初步'));await preview.getByText('初步').waitFor();
  await emit(snap(4,'初步核对 <img src=x>'));await emit(snap(3,'迟到'));
  await emit(snap(4,'初步核对 <img src=x>'));await emit(snap(5,'另一轮','writing',{run_id:'wrong'}));
  await preview.getByText('初步核对 <img src=x>').waitFor();
  assert.equal(await preview.locator('img,a').count(),0);
  assert.doesNotMatch(await page.locator('body').innerText(),/不可见|迟到|另一轮/);
  await emit(snap(5,'<think>不应显示'));await preview.waitFor({state:'detached'});
  await emit(snap(6,'终稿正文'));await preview.waitFor();
  state.chat.messages.push({id:'answer',role:'assistant',content:'终稿正文',final_answer:true});
  state.chat.runs[0].status='success';state.chat.status='idle';
  await disconnect();await preview.waitFor({state:'detached'});
  await page.getByText('终稿正文',{exact:true}).waitFor();
  assert.equal(await page.getByText('终稿正文',{exact:true}).count(),1);
});

test('disconnect recovers from detail, failure removes the preview and shows the actual cause',async t=>{
  const {page,state,open,emit,disconnect,preview}=await setup(t,390);
  await open();await emit(snap(1,'第一段'));await preview.waitFor();
  state.chat.events.push(snap(3,'详情补齐第二段'));await disconnect();
  await preview.getByText('详情补齐第二段').waitFor();
  await emit(snap(2,'延迟重放'));assert.doesNotMatch(await preview.innerText(),/重放/);
  state.chat.events.push({...started,kind:'stage',event:'failure',error_code:'read_timeout',error_phase:'read',objective:'读取模型响应超时',elapsed_ms:91000});
  state.chat.runs[0].status='error';state.chat.status='error';await disconnect();
  const alert=page.locator('.gen-failure');await alert.getByText('读取模型响应超时').waitFor();
  await alert.getByText('错误详情').click();
  assert.match(await alert.innerText(),/read_timeout/);assert.equal(await preview.count(),0);
  assert.ok(await alert.evaluate(el=>el.scrollWidth<=el.clientWidth));
});

test('legacy stream drops incomplete text on disconnect and does not concatenate replay',async t=>{
  const {open,emit,disconnect,preview}=await setup(t);
  await open();await emit({id:'old',text:'原有公开回答'},'assistant_delta');await preview.waitFor();
  await disconnect();await emit({id:'old',text:'断线后的残片'},'assistant_delta');
  await preview.waitFor({state:'detached'});
});

test('research shows only the active public preview, including a restored checkpoint',async t=>{
  const {page,state,preview}=await setup(t);
  state.study={...active,question:'核对收入',phase:'research',conversation:[],model_events:[started],
    activity_events:[started,snap(2,'公开的研究正文'),snap(1,'过期正文')]};
  await page.goto(origin+'/workspace/session?view=activity&thread='+id);
  await preview.getByText('公开的研究正文').waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(),/过期正文/);
  state.study.status='error';state.study.runs=[{run_id:run,status:'error'}];
  state.study.activity_events.push({...started,kind:'stage',event:'failure',objective:'响应在中途断开',error_code:'stream_interrupted'});
  await page.reload();await page.locator('.gen-failure').getByText('响应在中途断开').waitFor();
  assert.equal(await preview.count(),0);
});

test('native EventSource paints each public snapshot before the HTTP response closes',async t=>{
  const browser=await chromium.launch({channel:process.env.FINSIGHT_TEST_BROWSER||undefined});
  const page=await browser.newPage({locale:'zh-CN'});
  page.setDefaultTimeout(10000);
  const errors=[],writes=[];
  page.on('pageerror',e=>errors.push(e.message));
  const dist=process.env.FINSIGHT_TEST_DIST||fileURLToPath(new URL('../dist',import.meta.url));
  let response;
  const server=createServer(async(req,res)=>{
    const path=new URL(req.url,'http://localhost').pathname;
    if(req.method!=='GET'){writes.push(path);res.writeHead(405).end();return;}
    if(path.endsWith('/stream')){
      response=res;
      res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-store'});
      res.write(': connected\n\n');
      return;
    }
    if(path.startsWith('/workspace/')||/^\/assets\/[\w.-]+\.(js|css)$/.test(path)){
      const asset=path.startsWith('/assets/');
      res.writeHead(200,{'Content-Type':asset?(path.endsWith('.js')?'text/javascript':'text/css'):'text/html'});
      res.end(await readFile(join(dist,asset?path:'index.html')));
      return;
    }
    const body=path==='/auth/status'?{authenticated:true,mode:'local'}:
      path.endsWith('/conversations/'+id)?active:path.endsWith('/conversations')||path.endsWith('/research-sessions')?[]:
      {items:[],actions:[],citations:[],warnings:[],projects:[],assignments:{},pinned:[],versions:[],revision:0};
    res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(body));
  });
  t.after(async()=>{await browser.close();server.closeAllConnections();if(server.listening)server.close();});
  // Some Windows ephemeral ranges include browser-blocked ports (e.g. 6566).
  // Bind directly in the dynamic range, without probing or changing browser policy.
  for(let attempt=1;;attempt++){
    try{
      server.listen(randomInt(49152,65536),'127.0.0.1');
      await once(server,'listening');
      break;
    }catch(error){
      if(attempt>=12||!['EADDRINUSE','EACCES'].includes(error.code))throw error;
    }
  }
  await page.goto('http://127.0.0.1:'+server.address().port+'/workspace/assistant?thread='+id);
  await page.getByText('实时连接',{exact:true}).waitFor();
  const send=e=>response.write('event: custom\ndata: '+JSON.stringify(e)+'\n\n');
  send(snap(1,'第一段'));
  await page.getByText('第一段',{exact:true}).waitFor();
  send(snap(2,'第一段和第二段'));
  await page.getByText('第一段和第二段',{exact:true}).waitFor();
  assert.equal(response.writableEnded,false);
  send(snap(3,null,'withdrawn'));
  await page.locator('.gen-preview').waitFor({state:'detached'});
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
});


test('a tool burst streams progress without repeatedly loading the evidence page and still refreshes on completion',async t=>{
  const {page,state,open,emit,disconnect}=await setup(t);
  const reads=[];
  const snapshot=state.evidence;
  state.evidence=url=>{reads.push(url.searchParams.get('include_live'));return snapshot;};
  await open();
  await page.waitForFunction(()=>performance.getEntriesByType('resource').some(e=>e.name.includes('/evidence?')));
  for(let n=0;n<5;n++){
    await emit({...started,kind:'tool',event:'outcome',tool:'search_project_assets',call_id:'read-'+n,status:'success'});
    await page.waitForTimeout(65);
  }
  await page.getByText(/查看动态/).first().waitFor();
  assert.equal(reads.filter(r=>r==='true').length,1);
  state.chat.messages.push({id:'reply',role:'assistant',content:'查询完毕',final_answer:true});
  state.chat.runs[0].status='success';state.chat.status='idle';
  const settled=page.waitForResponse(r=>r.url().includes('/evidence?')&&!r.url().includes('include_live=true'));
  await disconnect();
  await settled;
  await page.getByText('查询完毕',{exact:true}).waitFor();
  assert.equal(reads.filter(r=>r==='true').length,1);
});
