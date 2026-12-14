import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs'
test('project shelf, exact highlights, quotes, archival and split keep the conversation mounted',async()=>{
 const {browser,page,state,errors,writes}=await browserPage(1500,{popups:true})
 page.on("pageerror",e=>console.log(e.stack))
 const p=run,project={id:p,name:'基础设施研究'},answer='核对购建付款，再看现金流。',mid='answer-one'
 let marks=[],filing='normal'
 const record={thread_id:id,title:'现金流研究',kind:'conversation',updated_at:'2026-12-10',checkpoint_id:cp,status:'idle'}
 state.chat={...record,personal_project_id:p,harness:'native',permissions_notice:'',runs:[],events:[],messages:[{id:'user-one',role:'user',content:'如何核实？'},{id:mid,role:'assistant',content:answer,final_answer:true}]}
 const item={id:'e1',kind:'document',stage:'read',title:'申报现金流量表'}
 state.evidence={checkpoint_id:cp,items:[item,{...item,id:'e2',page:9},{id:'other',kind:'document',stage:'candidate',title:'未读候选'}],actions:[{tool:'read_project_asset',status:'completed',project_reads:[{project:p,kind:'field',title:'现金覆盖差额',revision:2,url:'/workspace/projects?project='+p+'&view=database&field='+cp+'&revision=2'}]}],citations:[],next_offset:null,warnings:[]}
 state.catalog=async()=>({rows:[],total:0,next_offset:null})
 state.extra=u=>{
  if(u.pathname.endsWith('/projects'))return {projects:[project],assignments:{[id]:p},revision:1,pinned:[]}
  if(u.pathname.endsWith('/work'))return {project,view:u.searchParams.get('view'),snapshot:'s',total:1,next_offset:null,records:[{...record,filing}],items:marks,events:[],topics:[],goals:[],revision:1,has_archive:filing==='archived'}
  if(u.pathname.endsWith('/fields'))return {rows:[],notes:[],reads:[],sources:[],unavailable:0}
  if(u.pathname.includes('/fields/library/'))return {pending:false,counts:{},issuer:[],sector:[],fy:[],fp:[],form:[],account:[],topic:[],rows:[],total:0}
  if(u.pathname.endsWith('/desk'))return {questions:[],models:[{title:'覆盖预测',id:cp,revision:1,period:'2027',review_hints:[],parameters:['ocf','capex','ocf_growth','capex_growth'].map(key=>({key,value:'10',period:'FY26',unit:'美元',source:'示例',condition:'',reason:''})),results:{ocf:'11',capex:'11',coverage:'1',gap:'0'},unit:'美元',updated_at:'2026-12-10'}],documents:[]}
 }
 await page.route('**/work/highlights',async r=>{
  const v=r.request().postDataJSON()
  assert.equal(v.message_id,mid);assert.equal(v.quote,answer)
  marks=[{id:cp,thread_id:id,kind:'conversation',title:answer,preview:answer,tags:['会话高亮'],updated_at:'2026-12-10',anchor:{message:mid,turn:1,quote:answer},revision:1,note:'',recall:false}]
  await r.fulfill({json:marks[0]})
 })
 await page.route('**/work/filing/*',async r=>{filing=r.request().postDataJSON().state;await r.fulfill({json:{state:filing}})})
 await page.route('**/work/items/*',async r=>{marks=[];await r.fulfill({json:{}})})
 const click=(name)=>page.getByRole('button',{name,exact:true}).first().click()
 try{
  await page.goto(origin+'/workspace/assistant?thread='+id)
  const msg=page.locator('[data-quote-id="'+mid+'"] p').filter({hasText:answer}).first()
  await msg.waitFor()
  await page.locator('#assistant-message').fill('未发送的问题')
  async function menu(){await msg.evaluate(el=>{const r=document.createRange();r.selectNodeContents(el);const s=getSelection();s.removeAllRanges();s.addRange(r);el.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,clientX:300,clientY:250}))})}
  await menu();await page.getByRole('menuitem',{name:'高亮',exact:true}).click()
  await page.waitForFunction(()=>CSS.highlights.get('fin-saved')?.size===1)
  await menu();await page.getByRole('menuitem',{name:'添加到当前会话'}).click()
  await click('项目工作区')
  const shelf=page.locator('.ss-shelf')
  await shelf.getByText('已读原文 · 2').click()
  await shelf.getByText(item.title+' · 2 条记录').click()
  await shelf.getByText(/第 9 页/).waitFor()
  if(process.env.SHELF_SCREEN)await page.screenshot({path:process.env.SHELF_SCREEN})
  assert.equal(await shelf.getByText('未读候选').count(),0)
  await shelf.getByRole('button',{name:'数据库',exact:true}).click()
  await shelf.getByText('按版本读取 · 1').click()
  await shelf.getByText(/现金覆盖差额 · v2/).waitFor()
  await shelf.getByRole('button',{name:'模型',exact:true}).click()
  await shelf.getByText('全部模型').click()
  await shelf.getByText('项目模型 · 1').click()
  await shelf.getByText(/覆盖预测/).click()
  await shelf.locator('iframe').waitFor()
  const draft=await page.locator('#assistant-message').inputValue()
  const otherPromise=page.waitForEvent('popup')
  await shelf.getByLabel('独立窗口').click()
  const other=await otherPromise
  await other.locator('.studio-page:visible').waitFor()
  const original=await page.locator('#assistant-message').elementHandle()
  for(let i=0;i<20;i++){
   await other.bringToFront()
   await page.bringToFront()
   assert.equal(await original.evaluate(n=>n.isConnected&&n.value),draft)
  }
  await other.close()
  await click('全屏工作区');await click('恢复分屏');await click('收起工作区')
  assert.match(await page.locator('#assistant-message').inputValue(),/未发送的问题[\s\S]*购建付款/)
  await click('置顶 现金流研究');await page.getByRole('button',{name:'取消置顶 现金流研究'}).waitFor()
  await page.goto(origin+'/workspace/projects?project='+p+'&view=highlights')
  await page.getByText('定位原会话').click()
  await page.waitForFunction(()=>CSS.highlights.get('fin-saved')?.size===1)
  await page.goto(origin+'/workspace/projects?project='+p+'&view=highlights')
  await click('取消高亮');await page.getByText(/在项目对话里选中文字/).waitFor()
  await page.goto(origin+'/workspace/projects?project='+p+'&view=work')
  await page.getByTitle('数据与资料',{exact:true}).click()
  const catalog=page.locator('.adk-header details[open]')
  for(const title of ['知识库','实体数据','工作底稿','假设与试算','研究记忆','关系网']){
   await catalog.getByRole('button',{name:title,exact:true}).waitFor()
  }
  await catalog.getByRole('button',{name:'研究记忆',exact:true}).click()
  await page.waitForURL(u=>u.searchParams.get('view')==='memory')
  await page.getByTitle('当前项目',{exact:true}).click()
  await page.locator('.adk-header details[open]').getByRole('button',{name:'项目管理'}).waitFor()
  // The former embedded view remains supported alongside the native two-pane editor.
  await page.goto(origin+'/workspace/projects?project='+p+'&view=work&classic=1')
  const nav=page.locator('.studio-tabs')
  for(const title of ['知识库','数据库','底稿与记忆','模型','关系网']){
   await nav.getByRole('link',{name:title,exact:true}).waitFor()
  }
  assert.match(await nav.getByRole('link',{name:'底稿与记忆',exact:true}).getAttribute('href'),/view=work|view=papers/)
  await page.locator('.studio-menu summary').click()
  await page.locator('.studio-menu').getByText('项目管理',{exact:true}).waitFor()
  await page.locator('.studio-menu summary').click()
  await click('分屏')
  const split=page.locator('.ss-split')
  await split.getByLabel('并排查看').selectOption('scenarios')
  const frame=split.frameLocator('iframe[title="并排 · 研究模型"]')
  await frame.locator('.ss-embedded .studio-page:not([hidden])').waitFor({timeout:10000})
  if(process.env.SPLIT_SCREEN)await page.screenshot({path:process.env.SPLIT_SCREEN})
  const left=await page.locator('.studio-page:visible').boundingBox(),right=await split.boundingBox()
  assert.ok(left.width>300&&right.width>300&&right.x>=left.x+left.width-1)
  await click('全屏右侧');await click('退出全屏')
  await page.reload()
  await split.waitFor()
  assert.equal(await split.getByLabel('并排查看').inputValue(),'scenarios')
  await page.setViewportSize({width:390,height:840})
  await click('收起右侧')
  assert.equal(await split.isVisible(),false)
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[])
 }finally{await browser.close()}
})
