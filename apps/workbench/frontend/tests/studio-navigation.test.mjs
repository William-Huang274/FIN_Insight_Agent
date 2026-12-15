import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,run} from './reader-fixture.mjs'

test('analyst tabs preserve canvas edits, reuse the project list and open the research home',async()=>{
 const {browser,page,state,requests,errors}=await browserPage()
 const project={id:run,name:'测试研究项目'}
 state.extra=u=>{
   const path=u.pathname
   if(path.endsWith('/projects'))return {projects:[project],assignments:{},revision:1}
   if(path.endsWith('/filing'))return {revision:1,folders:['预算与分歧'],files:{}}
   if(path.endsWith('/'+run))return {items:[],next_offset:null}
   if(path.endsWith('/canvas'))return {revision:1,nodes:[],edges:[],pool:[],sources:{}}
   if(path.endsWith('/tasks'))return {items:[],next_offset:null}
   if(path.endsWith('/continuity'))return {rows:[],next_offset:null}
   if(path.endsWith('/work'))return {project,view:u.searchParams.get('view'),snapshot:'s1',total:1,records:[{thread_id:run,kind:'conversation',title:'预算复核'}],items:[],events:[],topics:[],goals:[],revision:1}
   if(path.endsWith('/desk'))return {questions:[],models:[],documents:[],suggestions:[],relations:[]}
 }
 try{
   const path=origin+'/workspace/projects?project='+run
   await page.goto(path+'&view=network')
   const nav=page.getByRole('navigation',{name:'工作空间导航',exact:true})
   const tabs=page.getByRole('tablist',{name:'已打开的工作区'})
   const tool=async name=>{
     await page.getByLabel('数据与资料',{exact:true}).click()
     await page.locator('.adk-menu:visible').getByRole('button',{name,exact:true}).click()
   }
   const active=page.locator('.studio-page:visible')
   await nav.waitFor()
   const rail=page.locator('.rd-rail .pt-list')
   const reads=()=>requests.filter(u=>u.pathname.endsWith('/work')&&u.searchParams.get('view')==='records').length
   await rail.getByText('预算复核',{exact:true}).waitFor()
   assert.equal(reads(),1)
   await page.waitForTimeout(4100)
   await page.evaluate(()=>{window.dispatchEvent(new Event('focus'));document.dispatchEvent(new Event('visibilitychange'))})
   assert.deepEqual(await nav.getByRole('link').allTextContents(),['研究首页','工作计划','我的研究','模型库','跟踪与复盘','文件与成果','新建会话'])
   await active.getByRole('button',{name:'公司',exact:true}).click()
   await active.getByText('新公司',{exact:true}).first().waitFor()
   assert.equal(requests.filter(u=>u.searchParams.get('view')==='nodes').length,0,requests.map(u=>u.pathname+u.search).join(' '))
   await tool('工作底稿')
   await active.getByRole('heading',{name:'工作底稿'}).waitFor()
   await tabs.getByRole('tab',{name:'关系网'}).click()
   await active.getByText('新公司',{exact:true}).first().waitFor()
   assert.equal(requests.filter(u=>u.pathname.endsWith('/canvas')).length,1)
   await tabs.getByRole('tab',{name:'工作底稿'}).click()
   await active.getByText('研究记忆',{exact:true}).first().click()
   await active.getByRole('heading',{name:'研究记忆'}).waitFor()
   assert.ok(!requests.some(u=>u.pathname.endsWith('/work')&&u.searchParams.get('view')==='items'))
   await rail.getByText('预算复核',{exact:true}).waitFor()
   assert.equal(reads(),1)
   await Promise.all([page.waitForResponse(r=>r.url().includes('view=records')),
     rail.getByRole('button',{name:'刷新项目会话'}).click()])
   assert.equal(reads(),2)
   await page.getByLabel('分屏布局',{exact:true}).click()
   await page.getByTitle('左右分屏 关系网',{exact:true}).click()
   await page.getByRole('separator',{name:'调整工作区比例'}).press('ArrowRight')
   assert.equal(await page.getByRole('separator',{name:'调整工作区比例'}).getAttribute('aria-valuenow'),'52')
   assert.equal(await page.locator('.adk-window:visible').count(),2)
   assert.equal(requests.filter(u=>u.pathname.endsWith('/canvas')).length,1)
   await page.goto(path+'&view=studio')
   await page.getByRole('heading',{name:'研究首页'}).waitFor()
   assert.equal(await nav.locator('[aria-current=page]').textContent(),'研究首页')
   await page.setViewportSize({width:390,height:840})
   await tool('工作底稿')
   await active.getByRole('heading',{name:'工作底稿'}).waitFor()
   assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
   assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
