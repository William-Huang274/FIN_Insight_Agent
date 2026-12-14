import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,id,run,cp} from './reader-fixture.mjs'
test('open fixed inputs, review permission and search the archive on desktop and mobile',async()=>{
 const {browser,page,state,errors}=await browserPage(1440)
 const p=run,project={id:p,name:'研究项目'},key='a'.repeat(64)
 let allowed=false
 const summary=()=>({key,title:'资金情景差额',kind:'number',period:'2027E',grade:'scenario',value:'125.2100',unit:'亿美元',allowed,permitted:allowed,at:'2026-12-10',policy:'review'})
 state.extra=u=>{
  if(u.pathname.endsWith('/projects'))return {projects:[project],assignments:{[id]:p},revision:1,pinned:[]}
  if(u.pathname.endsWith('/work'))return {project,view:'records',snapshot:'s',total:0,next_offset:null,records:[],items:[],events:[],topics:[],goals:[],revision:1,has_archive:false}
  if(u.pathname.endsWith('/fields/archive'))return {rows:[summary()],next_offset:null}
  if(u.pathname.endsWith('/archive/'+key))return {...summary(),inputs:[],uses:[{thread:id,run,at:'2026-12-10'}],item:{expression:'a-b',operands:{a:{value_decimal:'225.21',relationship:'revised',original_value:'200',project_input:{url:'/workspace/projects?project='+p+'&view=database&revision=1',revision:1,title:'原预算',period:'2027',unit:'亿美元'}}}}}
 }
 await page.route('**/archive/*/permission',async r=>{allowed=r.request().postDataJSON().allowed;await r.fulfill({json:summary()})})
 try{
  await page.goto(origin+'/workspace/projects?project='+p+'&view=database&record='+key)
  await page.getByText('125.21 亿美元',{exact:true}).last().waitFor()
  assert.match(await page.getByRole('link',{name:/原预算/}).getAttribute('href'),/revision=1/)
  await page.getByRole('button',{name:'允许 Agent 使用此记录'}).click()
  await page.getByRole('button',{name:'停止复用'}).click()
  await page.getByRole('button',{name:'允许 Agent 使用此记录'}).waitFor()
  await page.setViewportSize({width:390,height:844})
  await page.getByLabel('搜索研究归档').fill('资金')
  await page.getByRole('heading',{name:'资金情景差额'}).waitFor()
  assert.equal(await page.locator('.ra').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true)
  assert.equal(allowed,false)
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
test('large dollars keep exact decimals and later copies stay distinguishable',async()=>{
 const {browser,page,state,errors}=await browserPage(1440)
 const p=run,project={id:p,name:'研究项目'},key='b'.repeat(64)
 const row={key,title:'披露金额',kind:'number',period:'2026',grade:'verified',value:'9007199254740993.12',unit:'USD',allowed:true,permitted:true,at:'2026-12-10',policy:'auto'}
 state.extra=u=>{
  if(u.pathname.endsWith('/projects'))return {projects:[project],assignments:{[id]:p},revision:1,pinned:[]}
  if(u.pathname.endsWith('/work'))return {project,view:'records',snapshot:'s',total:0,next_offset:null,records:[],items:[],events:[],topics:[],goals:[],revision:1,has_archive:false}
  if(u.pathname.endsWith('/fields/archive'))return {rows:[row],next_offset:null}
  if(u.pathname.endsWith('/archive/'+key))return {...row,inputs:[],uses:[],item:{},file:{size:180,matched_at:'2026-12-10'}}
 }
 try{
  await page.goto(origin+'/workspace/projects?project='+p+'&view=database&record='+key)
  await page.getByText('90,071,992.5474099312 亿美元',{exact:true}).last().waitFor()
  await page.getByText('查看原始美元金额').click()
  assert.ok((await page.locator('.ra-detail details[open]').innerText()).includes('9,007,199,254,740,993.12 USD'))
  await page.getByRole('link',{name:/下载核对副本/}).waitFor()
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
test('archive links use the recorded run before evidence pagination',async()=>{
 const {browser,page,state,errors}=await browserPage(1440)
 const p=run,project={id:p,name:'研究项目'}
 state.chat={thread_id:id,title:'研究',checkpoint_id:cp,personal_project_id:p,harness:'native',permissions_notice:'',runs:[{run_id:run,request_message_id:'q',status:'success'}],events:[{kind:'stage',event:'archive',run_id:run,status:'completed',objective:'已保存归档'}],messages:[{id:'q',role:'user',content:'问题'},{id:'a',role:'assistant',content:'回答',final_answer:true}]}
 state.extra=u=>u.pathname.endsWith('/projects')?{projects:[project],assignments:{[id]:p},revision:1,pinned:[]}:undefined
 try{
  await page.goto(origin+'/workspace/assistant?thread='+id)
  for(const name of ['本轮材料','本轮计算']){
   const url=new URL(await page.getByRole('link',{name:new RegExp(name)}).getAttribute('href'),origin)
   assert.equal(url.searchParams.get('sourceThread'),id)
   assert.equal(url.searchParams.get('sourceRun'),run)
  }
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
