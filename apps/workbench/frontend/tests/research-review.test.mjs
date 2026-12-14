import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,id,run,cp} from './reader-fixture.mjs'

for(const width of [1440,390])test('project review and protected answer copy '+width,async()=>{
 const {browser,page,state,errors}=await browserPage(width)
 const project={id:run,name:'研究项目'},record={thread_id:id,title:'本次研究',kind:'conversation',status:'idle'}
 const a={message:'answer',digest:'a'.repeat(64),title:'原答',text:'💡改变了假设',passages:[{group:'与此前研究的比较',start:1,end:7}]}
 const edit={line:4,old:'旧假设',new:'**调整后**',reason:'交付期改变',kind:'assumption',impact:'重新核算',evidence:'来源附注 CALC::1234567890',changed:true}
 const rev={pid:'r1',title:'受保护的底稿',base:1,current:1,pending:true,total:1,edits:[edit]}
 a.text+='\n## 改判条件\n\n**观察交付。** 查看下季进度。\n\n## 附录\n\n不应串入'
 a.passages.push({group:'假设与复核条件',start:7,end:14})
 const review={previous:{...a,message:'old',text:'上次的独立判断'},revisions:[rev],selected:a,answers:[a],checkpoint:cp,writable:true,papers:[],proposals:[rev]}
 state.extra=u=>{
  const p=u.pathname
  if(p.endsWith('/citations/'+id)&&u.searchParams.get('key')==='CALC::1234567890')return {'CALC::1234567890':{title:'核对算式',url:'/workspace/projects?project='+run}}
  if(p.endsWith('/working-notes/proposals/r1'))return {...rev,version:1,chunks:[edit]}
  if(p.endsWith('/working-notes'))return {items:[],proposals:[rev]}
  if(p.endsWith('/projects'))return {projects:[project],assignments:{[id]:run},revision:1,pinned:[]}
  if(p.endsWith('/work'))return {project,records:[record],topics:[],items:[],events:[],goals:[],unavailable:0}
  if(p.endsWith('/desk'))return {questions:[],models:[],relations:[],suggestions:[],corrections:[],documents:[]}
  if(p.endsWith('/items/'+cp)&&u.searchParams.get('revision')==='1')return {text:'固定旧原文',offset:0,end_offset:5,characters:5,item:{revision:1}}
  if(p.endsWith('/review/'+id))return {...review,objections:[{original_title:'原判断',original_url:'/old',comment:'尚有不同意见',reason:'口径待核',revision:2}],history:[{kind:'item',mode:'read',id:cp,title:'历史研究',url:'/old',revision:1},{kind:'item',mode:'read',id:run,title:'文件摘录',url:'/workspace/projects?document='+run,revision:2}],changes:[{title:'旧假设',status:'changed',url:'/old',revision:1,current:2,latest_url:'/new'}],archive:{rows:[{new:true,kind:'document',title:'原件甲',url:'/doc',allowed:true}]}}
  if(p.endsWith('/continuity'))return {rows:[],next_offset:null}
 }
 const posts=[]
 await page.route('**/desk/resolve',r=>{
  assert.deepEqual(r.request().postDataJSON(),{desk_refs:[{kind:'item',id:run,revision:2}]})
  return r.fulfill({json:{items:[{kind:'item',id:run,revision:width===390?3:2,text:'固定文件摘录'}]}})
 })
 await page.route('**/review/*/paper',r=>{posts.push(r.request().postDataJSON());return r.fulfill({json:{saved:true}})})
 try{
  await page.goto(origin+'/workspace/projects?project='+run+'&view=overview&review='+id+'&answer=answer')
  await page.getByText('改变了假设',{exact:true}).waitFor()
  await page.getByText('本会话有 1 项已提交的待审修改').waitFor()
  await page.getByText('用原答对照底稿').click()
  assert.equal(await page.evaluate(()=>document.activeElement.id),'rr-paper')
  await page.getByText('查看当前 v2').waitFor()
  await page.getByText('尚有不同意见').waitFor()
  await page.getByText(/本会话新增归档/).click()
  await page.locator('.rr summary').filter({hasText:'原件 · 1'}).click()
  await page.getByText('原件甲',{exact:true}).waitFor()
  await page.getByText(/对照会话用过的项目材料/).click()
  await page.getByLabel('选择历史原文对照').selectOption(cp+':1')
  await page.getByText('固定旧原文',{exact:true}).waitFor()
  await page.getByLabel('选择历史原文对照').selectOption(run+':2')
  await page.locator('.rr-pair>div').filter({hasText:width===390?'此版暂不可读，请核对授权。':'固定文件摘录'}).waitFor()
  if(width===390)assert.equal(await page.getByText('固定文件摘录').count(),0)
  await page.getByText('上次的独立判断',{exact:true}).first().waitFor()
  const conditions=page.locator('details').filter({has:page.locator('summary').filter({hasText:'假设与复核条件'})}).last()
  await conditions.locator('summary').first().click()
  assert.match(await conditions.innerText(),/查看下季进度/)
  assert.doesNotMatch(await conditions.innerText(),/不应串入/)
  assert.equal(posts.length,0)
  await page.getByText('保存为协作底稿',{exact:true}).click()
  await page.getByText(/已保存可编辑副本/).waitFor()
  assert.deepEqual(posts,[{checkpoint:cp,message:a.message,digest:a.digest,target:'',base:0}])
  await page.locator('.rr-revisions').getByText('重新核算').waitFor()
  await page.getByText('打开逐段审阅').click()
  const diff=page.locator('dialog[open] .wp-new')
  assert.equal(await diff.locator('strong').innerText(),'调整后')
  await diff.getByText('查看逐字原文与编号').click()
  assert.equal(await diff.locator('.wp-verbatim').innerText(),'**调整后**')
  await page.locator('dialog[open]').getByText('接受这处').waitFor({timeout:5000})
  await page.locator('dialog[open]').getByText('提议所据材料与假设').click()
  await page.locator('dialog[open]').getByText('来源附注').waitFor()
  await page.locator('dialog[open]').getByText('核对本段归档与历史计算').click()
  assert.equal(await page.locator('dialog[open]').getByText(/核对算式 · 67890/).getAttribute('target'),'_blank')
  assert.equal(posts.length,1)
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})

for(const width of [1440,390])test('summary, deferred history and dependent edits '+width,async()=>{
 const {browser,page,state,errors}=await browserPage(width)
 const project={id:run,name:'研究项目'},record={thread_id:id,title:'本次研究',kind:'conversation',status:'idle'}
 const a={message:'answer',digest:'a'.repeat(64),title:'原答',text:'💡改变了假设',passages:[{group:'与此前研究的比较',start:1,end:7}]}
 const edit={line:4,old:'旧假设',new:'**调整后**',reason:'交付期改变',kind:'assumption',impact:'重新核算',evidence:'来源附注 CALC::1234567890',changed:true}
 const rev={pid:'r1',title:'受保护的底稿',base:1,current:1,pending:true,total:1,edits:[edit]}
 a.text+='\n## 改判条件\n\n**观察交付。** 查看下季进度。\n\n## 附录\n\n不应串入'
 a.passages.push({group:'假设与复核条件',start:7,end:14})
 const review={previous:{...a,message:'old',text:'上次的独立判断'},revisions:[rev],selected:a,answers:[a],checkpoint:cp,writable:true,papers:[],proposals:[rev]}
 state.extra=u=>{
  const p=u.pathname
  if(p.endsWith('/citations/'+id)&&u.searchParams.get('key')==='CALC::1234567890')return {'CALC::1234567890':{title:'核对算式',url:'/workspace/projects?project='+run}}
  if(p.endsWith('/working-notes/proposals/r1'))return {...rev,version:1,chunks:[edit]}
  if(p.endsWith('/working-notes'))return {items:[],proposals:[rev]}
  if(p.endsWith('/projects'))return {projects:[project],assignments:{[id]:run},revision:1,pinned:[]}
  if(p.endsWith('/work'))return {project,records:[record],topics:[],items:[],events:[],goals:[],unavailable:0}
  if(p.endsWith('/desk'))return {questions:[],models:[],relations:[],suggestions:[],corrections:[],documents:[]}
  if(p.endsWith('/items/'+cp)&&u.searchParams.get('revision')==='1')return {text:'固定旧原文',offset:0,end_offset:5,characters:5,item:{revision:1}}
  if(p.endsWith('/review/'+id))return {...review,objections:[{original_title:'原判断',original_url:'/old',comment:'尚有不同意见',reason:'口径待核',revision:2}],history:[{kind:'item',mode:'read',id:cp,title:'历史研究',url:'/old',revision:1},{kind:'item',mode:'read',id:run,title:'文件摘录',url:'/workspace/projects?document='+run,revision:2}],changes:[{title:'旧假设',status:'changed',url:'/old',revision:1,current:2,latest_url:'/new'}],archive:{rows:[{new:true,kind:'document',title:'原件甲',url:'/doc',allowed:true}]}}
  if(p.endsWith('/continuity'))return {rows:[],next_offset:null}
 }

 const fallback=state.extra
 const prior=[{row:2,title:'关联底稿',proposal:'p2',change:1,status:'rejected'}]
 let full=0
 const links=[{kind:'requires',rows:[1,0],label:'前置修改'},{kind:'hint',rows:[1,2],label:'共同引用'}]
 state.extra=u=>{
  if(u.pathname.endsWith('/working-notes/proposals/r1'))return {...rev,version:1,chunks:[edit,edit,edit],links,prior}
  if(u.pathname.endsWith('/working-notes/proposals/p2'))return {pid:'p2',chunks:[{changed:true,old:'旧数字',new:'前置改动的原句'}]}
  if(u.pathname.endsWith('/working-notes')&&u.searchParams.get('note_id')==='saved')return {found:true,id:'saved',version:2,title:'阶段模型',body:'写入时的底稿正文',next_offset:null}
  if(u.pathname.endsWith('/review/'+id)){
   if(u.searchParams.get('view')==='summary')return {...review,view:'summary',written:[{id:'saved',version:2,title:'阶段模型'}],delivery:{pid:'r1',status:'submitted',base:1,reason:'本轮已送审'}}
   full++
  }
  return fallback(u)
 }
 try{
  await page.goto(origin+'/workspace/projects?project='+run+'&view=overview&review='+id)
  await page.getByText('本轮已送审').waitFor()
  assert.equal(full,0)
  await page.getByText('查看当时写入的版本').click()
  await page.locator('dialog[open] article p:visible').filter({hasText:'写入时的底稿正文'}).waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.rr-receipt').getByText('打开逐段审阅').click()
  const d=page.locator('dialog[open]')
  assert.ok(await d.getByText('接受这处').nth(2).isDisabled())
  await d.getByText(/关联底稿.*已否决/).click()
  await d.getByText('前置改动的原句').waitFor()
  await d.getByText('接受这处').nth(1).click()
  await d.getByText('否决这处').nth(2).click()
  await d.getByText(/同时选为接受第/).click()
  const apply=d.getByText('提交逐段选择')
  assert.ok(await apply.isDisabled())
  await d.getByLabel(/已核对上述关联/).check()
  assert.ok(await apply.isEnabled())
  await page.keyboard.press('Escape')
  await page.locator('.rr-tabs').getByText('依据与历史').click()
  await page.getByText(/条使用记录需复核/).waitFor()
  assert.equal(full,1)
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
