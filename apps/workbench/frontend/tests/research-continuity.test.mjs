import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,id,run,cp} from './reader-fixture.mjs'

for(const width of [1440,390])test('review public outline, stage and exact citation at '+width,async()=>{
 const {browser,page,state,errors}=await browserPage(width)
 const p=run,project={id:p,name:'研究项目'},content='## 本期判断\n💡收入待核 CALC::abcd'
 state.chat={thread_id:id,title:'研究',checkpoint_id:cp,personal_project_id:p,harness:'native',permissions_notice:'',runs:[{run_id:run,request_message_id:'q',status:'success'}],events:[],messages:[
  {id:'q',role:'user',content:'问题'},
  {id:'s',role:'assistant',content:'正在核对',final_answer:false},
  {id:'a',role:'assistant',content,final_answer:true,research_outline:{sections:[{group:'判断',title:'本期判断',start:0,end:Array.from(content).length,refs:['CALC::abcd']}]}}]}
 state.extra=u=>{
  if(u.pathname.endsWith('/projects'))return {projects:[project],assignments:{[id]:p},revision:1,pinned:[]}
  if(u.pathname.endsWith('/citations/'+id))return {'CALC::abcd':{title:'原计算记录',url:'/workspace/projects?project='+p+'&view=database'}}
  if(u.pathname.endsWith('/impact'))return {rows:[{kind:'item',id,revision:1,title:'原版片段',depth:0,parents:[]},{kind:'model',id:cp,revision:2,title:'现金预算模型',depth:1,parents:['原版片段']}]}
  const proposal={pid:'test',note:cp,title:'预算底稿',base:1,version:1,decisions:null}
  if(u.pathname.endsWith('/proposals/test'))return {...proposal,chunks:[{line:1,old:'原句',new:'新句',changed:true},{line:2,old:'不变',new:'不变',changed:false}]}
  if(u.pathname.endsWith('/proposals')||u.pathname.endsWith('/working-notes'))return {proposals:[proposal],items:[]}
  if(u.pathname.endsWith('/continuity'))return {rows:[{id,title:'项目旧判断',status:'changed',revision:1,current:2,latest_url:'/workspace/projects',mode:'read',thread:id,kind:'item'}],next_offset:null}
 }
 try{
  await page.goto(origin+'/workspace/assistant?thread='+id)
  await page.getByText('资料、引用与导出',{exact:true}).click()
  await page.getByText(/按段复盘/).click()
  await page.locator('.rc-outline details>summary').first().click()
  await page.getByText('逐字核对',{exact:true}).click()
  assert.equal(await page.locator('.rc-outline p').innerText(),content)
  await page.getByText('核对本段归档').click()
  await page.getByRole('link',{name:/原计算记录/}).waitFor()
  assert.equal(await page.getByRole('link',{name:'Word',exact:true}).count(),1)
  if(width>600){
   await page.getByRole('button',{name:'项目工作区',exact:true}).click()
   await page.getByText('记忆',{exact:true}).last().click()
   await page.getByText(/本会话用过什么/).click()
   await page.getByRole('link',{name:/查看 v2/}).waitFor()
   await page.getByText('查看这一版的影响范围').first().click()
   await page.getByText('现金预算模型').waitFor()
   await page.getByText('底稿',{exact:true}).last().click()
   await page.getByText(/待审 · 预算底稿/).first().click()
   await page.getByText('不变',{exact:true}).waitFor()
   const submit=page.getByRole('button',{name:'提交逐段选择'})
   assert.equal(await submit.isEnabled(),false)
   await page.getByText('接受这处').click()
   assert.equal(await submit.isEnabled(),true)
   await page.getByText('否决这处').click()
   assert.equal(await page.getByText('否决这处').getAttribute('aria-pressed'),'true')
  }
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
})
