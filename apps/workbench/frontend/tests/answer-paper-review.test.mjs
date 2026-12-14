import test from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {browserPage,origin,id,run,cp} from './reader-fixture.mjs'

for(const [width,scenario] of [[1440,'mixed'],[390,'reject'],[1200,'stale']]){
 test('answer-scoped paper review '+scenario,async()=>{
  const {browser,page,state,requests,errors}=await browserPage(width)
  const fixture=process.env.FINSIGHT_TEST_ANSWER?JSON.parse(await readFile(process.env.FINSIGHT_TEST_ANSWER,'utf8')):null
  const mid=fixture?.summary.message||'answer-one'
  const note='working-paper',pid='proposal-a',title='预算会议底稿'
  const edit={changed:true,old:'沿用旧值',new:'增加现金流核对',line:3,kind:'fact',reason:'期间更新',impact:'重新核算',evidence:'季度披露'}
  const detail=structuredClone(fixture?.detail||{pid,note,title,base:2,version:2,decisions:null,result:null,chunks:Array.from({length:4},()=>({...edit})),links:[],prior:[]})
  if(scenario==='stale')detail.version++
  const revision=()=>({pid:detail.pid,note:detail.note,title:detail.title,base:detail.base,version:detail.version,result:detail.result,decisions:detail.decisions,total:4,rationale:detail.rationale})
  const record={thread_id:id,title:'公司研究',kind:'conversation',updated_at:'2026-12-10',status:'idle',checkpoint_id:cp}
  state.chat={...record,personal_project_id:run,harness:'native',permissions_notice:'',events:[],runs:[],messages:[
    {id:'old-question',role:'user',content:'之前的问题'},{id:'old-answer',role:'assistant',content:'之前的结论',final_answer:true},
    {id:'new-question',role:'user',content:'根据已核实信息更新判断'},{id:mid,role:'assistant',content:fixture?.answer||'本轮改变的是现金覆盖的判断。',final_answer:true}]}
  const project={id:run,name:'研究项目'}
  state.extra=u=>{
    const k=u.pathname
    if(k.endsWith('/projects'))return {projects:[project],assignments:{[id]:run},revision:1,pinned:[]}
    if(k.endsWith('/work'))return {project,records:[record],items:[],topics:[],events:[],goals:[]}
    if(k.endsWith('/desk'))return {questions:[],models:[],relations:[],suggestions:[],corrections:[],documents:[]}
    if(k.endsWith('/review/'+id)){
      assert.equal(u.searchParams.get('view'),'answer')
      const message=u.searchParams.get('message')
      return {message,writable:true,status:'submitted',reason:detail.rationale||'本轮需更新假设',revisions:message===mid?[revision()]:[{...revision(),pid:'unrelated',title:'其他轮次的八处建议',total:8}]}
    }
  }
  const posts=[]
  await page.route(origin+'/api/v1/conversations/'+id+'/working-notes/proposals/'+detail.pid,async r=>{
    if(r.request().method()==='POST'){
      const {choices}=r.request().postDataJSON()
      assert.equal(choices.length,4);posts.push(choices)
      detail.decisions=choices;detail.result=choices.some(Boolean)?++detail.version:null
      return r.fulfill({json:{saved:!!detail.result,version:detail.version}})
    }
    return r.fulfill({json:detail})
  })
  try{
    await page.goto(origin+'/workspace/assistant?thread='+id+'&answer='+encodeURIComponent(mid))
    const article=page.locator('[data-quote-id="'+mid+'"]')
    await article.waitFor()
    const mark=article.locator('.ans-change')
    await mark.scrollIntoViewIfNeeded()
    await mark.getByRole('button',{name:/4 处修改待审/}).click()
    const panel=page.getByRole('complementary',{name:'本轮底稿审阅'})
    await panel.getByText('当前生效 · 第 '+detail.version+' 版').waitFor()
    assert.equal(await panel.locator('.ans-edits>section').count(),4)
    assert.equal(await panel.getByText('其他轮次的八处建议').count(),0)
    assert.equal(await panel.getByText('提交审阅').isDisabled(),true)
    if(scenario==='stale')assert.equal(await panel.getByRole('button',{name:'接受',exact:true}).first().isDisabled(),true)
    const mixed=scenario==='mixed'
    for(let i=0;i<4;i++)await panel.locator('.ans-edits>section').nth(i).getByRole('button',{name:mixed&&i%2===0?'接受':'否决',exact:true}).click()
    await panel.getByRole('button',{name:'提交审阅'}).click()
    await panel.getByText(mixed?'本次合入第 3 版':'本次全部否决，保留原稿').waitFor()
    await panel.getByText('当前生效 · 第 '+detail.version+' 版').waitFor()
    assert.deepEqual(posts,[mixed?[true,false,true,false]:[false,false,false,false]])
    await panel.getByRole('button',{name:'关闭本轮审阅'}).click()
    await mark.getByRole('button',{name:/查看 4 处审阅记录/}).click()
    await panel.getByText('已否决',{exact:true}).first().waitFor()
    assert.equal(requests.filter(u=>u.pathname.endsWith('/working-notes/proposals')).length,0)
    assert.deepEqual(errors,[])
  }finally{await browser.close()}
 })
}
