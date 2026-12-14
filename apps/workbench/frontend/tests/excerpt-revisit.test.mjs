import test from 'node:test'
import assert from 'node:assert/strict'
import {browserPage,origin,id,cp,run} from './reader-fixture.mjs'

test('the excerpt reader stays in the selected view, checks each original once and does not reread the directory',async t=>{
 const {browser,page,state,requests,errors,writes}=await browserPage(1420)
 t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);assert.deepEqual(writes,[])})
 const p=run,project={id:p,name:'跟踪项目'},root='/api/v1/projects/'+p
 const text='## 当期\n\n这是**已披露数据**。'+'第一个口径和第二个口径要分别保留。'.repeat(40)+'完整原文到这里。'
 const item={id:cp,thread_id:id,kind:'conversation',title:'设备付款复核',tags:['现金流'],revision:1,part:'dialogue',
  source_title:'原始会话',checkpoint_id:cp,sha256:'abc',start:7,end:7+text.length,preview:text.slice(0,200),
  note:'确认口径',recall:false,important:true,adopted:false,tracking:false,created_at:'2026-01-20',updated_at:'2026-01-20'}
 let resume
 const hold=new Promise(resolve=>{resume=resolve})
 state.extra=async u=>{
  if(u.pathname==='/api/v1/projects')return {projects:[project],assignments:{[id]:p},pinned:[p],revision:2}
  if(u.pathname===root+'/work'){
   const view=u.searchParams.get('view')
   if(view==='items')await hold
   return {project,revision:1,items:view==='items'?[item]:[],records:[],events:[],topics:[],goals:[],focus:[],counts:{},view,snapshot:'stable',total:1,next_offset:null}
  }
  if(u.pathname===root+'/work/desk/continuity')return {rows:[],next_offset:null}
  if(u.pathname===root+'/work/items/'+cp)return {item,text,characters:text.length,offset:0,end_offset:text.length}
  if(u.pathname===root+'/workspace')return {items:[],shared:{},bytes:0,capacity:1000000}
  if(u.pathname===root+'/workspace/materials')return {items:[],folders:[],filing:0}
 }
 const url=origin+'/workspace/projects?project='+p+'&view=memory'
 await page.goto(url)
 const by=name=>page.getByRole('button',{name,exact:true})
 await by('全部摘录与设置').click()
 await page.getByText('正在核对摘录与原文版本…').waitFor()
 assert.equal(await page.getByText('没有匹配的摘录').count(),0)
 resume()
 await page.getByText('已披露数据',{exact:true}).waitFor()
 await by('仅留存 1').click()
 await page.getByRole('searchbox',{name:'检索摘录'}).fill('设备付款')
 const original=by('原文与整理设置')
 for(let i=0;i<2;i++){
  await original.click()
  const dialog=page.getByRole('dialog')
  await dialog.getByText(/完整原文到这里/).waitFor()
  await by('关闭项目窗口').click()
  await dialog.waitFor({state:'hidden'})
  assert.equal(page.url(),url)
  assert.equal(await page.getByRole('searchbox',{name:'检索摘录'}).inputValue(),'设备付款')
 }
 for(let i=0;i<2;i++){
  await by('实际使用记录').click()
  await page.getByText('当前范围没有可显示的记录。',{exact:true}).filter({visible:true}).waitFor()
  await by('全部摘录与设置').click()
  await original.waitFor()
 }
 const count=(path,type='')=>requests.filter(r=>r.pathname===root+path&&(!type||r.searchParams.get('view')===type)).length
 assert.equal(count('/work','items'),1)
 assert.equal(count('/work/items/'+cp),2)
 assert.equal(count('/work/desk/continuity','uses'),1)
 assert.ok(count('/work','records')<=1)
})
