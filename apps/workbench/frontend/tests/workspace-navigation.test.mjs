import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import {chromium} from 'playwright';

const dist=process.env.FINSIGHT_TEST_DIST||fileURLToPath(new URL('../dist',import.meta.url));
const origin='http://localhost:5173';
const sessions=Array.from({length:53},(_,i)=>({
  thread_id:'task-'+i,title:'示例研究 '+i,status:i===0?'busy':'idle',has_report:i===52,
}));
const call={kind:'tool',actor:'lead',run_id:'run',call_id:'lookup',tool:'read_source_document',event:'started'};
const result={...call,event:'outcome',status:'success'};

test('navigation, drafts, paginated discovery and reconnect use a single document and no writes',async()=>{
  const browser=await chromium.launch({channel:process.env.FINSIGHT_TEST_BROWSER||undefined});
  try{
    const page=await browser.newPage({locale:'zh-CN',viewport:{width:1440,height:900}});
    const errors=[],writes=[];
    let documents=0,identities=0;
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url()),path=url.pathname;
      const ok=json=>route.fulfill({json});
      if(request.method()!=='GET'){writes.push(path);return route.abort();}
      if(url.origin!==origin)return route.abort();
      if(request.resourceType()==='document'){
        documents++;
        return route.fulfill({contentType:'text/html',body:await readFile(join(dist,'index.html'))});
      }
      if(/^\/assets\/[\w.-]+$/.test(path))return route.fulfill({path:join(dist,path)});
      if(path==='/auth/status'){identities++;return ok({authenticated:true,mode:'local'});}
      if(path.endsWith('/business/workspaces'))return ok({organizations:[]});
      if(path.endsWith('/business/config'))return ok({organization_projects:true});
      if(path.endsWith('/business/workspaces/projects'))return ok({
        items:url.searchParams.get('archived')==='true'?[{id:'past',name:'旧项目',organization_name:'测试组织'}]:[],next_offset:null,
      });
      if(path.endsWith('/organization-projects/past/research'))return ok({
        items:[{execution_id:'missing',title:'缺失原会话',summary_available:false,summary_unavailable_reason:'native_thread_missing',has_report:null}],
        next_offset:null,
      });
      if(path.endsWith('/asset-workspace/catalog')&&url.searchParams.get('role')==='report'&&!url.searchParams.get('query'))return ok({
        items:[{project_id:'private',project_name:'历史研究',current:{title:'【原版文件】年报 · 1234567.pdf',ref:{version_id:'fixed'},access_status:'active'}}],next_offset:null,
      });
      if(path.endsWith('/projects'))return ok({projects:[],assignments:{},pinned:[],revision:0});
      if(path.endsWith('/research-session-config'))return ok({fresh_research_enabled:true});
      if(path.endsWith('/research-sessions')){
        const offset=Number(url.searchParams.get('offset'));
        return ok(sessions.slice(offset,offset+50));
      }
      if(path.endsWith('/research-sessions/task-0'))return ok({
        ...sessions[0],question:'示例问题',runs:[{run_id:'run',status:'running'}],
        activity_events:[call,
          {kind:'stage',actor:'history',run_id:'run',event:'discovery',status:'completed',objective:'本次找到 2 条历史研究候选。'},
          {kind:'stage',actor:'history',run_id:'run',event:'read',status:'completed',objective:'本次读回历史研究正文 819 个字符。'},
          {kind:'stage',actor:'history',run_id:'previous',event:'read',status:'completed',objective:'上轮查阅记录'},
        ],model_events:[],
      });
      if(path.endsWith('/stream'))return route.fulfill({
        contentType:'text/event-stream',body:'event: custom\ndata: '+JSON.stringify(result)+'\n\n',
      });
      if(path.endsWith('/markets/board'))return ok({selected:[],quotes:[],benchmarks:[]});
      if(path.endsWith('/companies'))return ok({items:[],total:0,next_offset:null,sectors:[]});
      return ok({items:[],next_offset:null,versions:[],projects:[]});
    });
    page.setDefaultTimeout(8000);
    await page.goto(origin+'/workspace/session?view=new');
    const rail=page.locator('.fin-rail'),original=await rail.elementHandle();
    await rail.getByText('资料与研究',{exact:true}).click();
    const go=name=>rail.getByRole('link',{name,exact:true}).click();
    const input=page.locator('#new-research-question');
    await input.fill('尚未提交的问题');
    await page.getByLabel('上传本次资料').setInputFiles({name:'明细.csv',mimeType:'text/csv',buffer:Buffer.from('year,value')});
    for(const [name,selector] of [['市场行情','.mk-main'],['知识库','.kb-desk'],['所有项目','.pw-content'],['我的研究','.ri-list'],['资料库','.rw-types'],['新建个人研究','.pr-start']]){
      await go(name);
      // A shared layout such as .pw-content can still belong to the previous route.
      await rail.getByRole('link',{name,exact:true}).and(rail.locator('[aria-current="page"]')).waitFor();
      await page.locator(selector).first().waitFor();
      assert.equal(await page.title(),name+' · FinSight');
      assert.equal(await rail.getByRole('link',{name,exact:true}).getAttribute('aria-current'),'page');
      assert.equal(await original.evaluate(el=>el.isConnected),true,`${name} disconnected the sidebar. ${errors.join(' ')}`);
    }
    assert.equal(await input.inputValue(),'尚未提交的问题');
    await page.getByRole('button',{name:'移除 明细.csv'}).waitFor();
    await page.getByRole('link',{name:'研究报告',exact:true}).click();
    await page.getByText('示例研究 52',{exact:true}).waitFor();
    await page.getByText('共 2 条记录',{exact:true}).waitFor();
    assert.equal(await page.getByText('缺失原会话',{exact:true}).count(),0);
    await page.getByRole('button',{name:'原版文件 · 1'}).click();
    const saved=page.locator('.ri-rows article a');
    assert.match(await saved.getAttribute('href'),/project=private&asset=fixed/);
    await page.getByRole('link',{name:'查看这些记录'}).click();
    await page.getByText(/历史会话缺失，无法核实报告/).waitFor();
    await page.getByText('共 1 条记录',{exact:true}).waitFor();
    await go('新建个人研究');
    await page.getByText('示例研究 0',{exact:true}).click();
    await page.getByText('逐项活动与筛选结果').click();
    await page.locator('.pr-call summary').getByText('已完成',{exact:true}).waitFor();
    assert.equal(await page.locator('.pr-call').count(),1);
    const panel=page.getByRole('region',{name:'本轮历史查阅'});
    await panel.getByText(/819 个字符/).waitFor();
    assert.match(await panel.innerText(),/2 条历史研究候选/);
    assert.doesNotMatch(await panel.innerText(),/上轮查阅记录/);
    await page.locator('.pr-call summary').click();
    await page.locator('.pr-call[open] dd').first().waitFor();
    await page.setViewportSize({width:390,height:844});
    await page.goBack();
    await input.waitFor();
    assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
    assert.equal(documents,1);
    assert.equal(identities,1);
    assert.deepEqual(writes,[]);
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
});
