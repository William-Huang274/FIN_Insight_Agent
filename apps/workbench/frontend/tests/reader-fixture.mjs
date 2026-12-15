import {chromium} from 'playwright';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

export const origin='http://localhost:5173';
export const id='00000000-0000-0000-0000-000000000001',cp='00000000-0000-0000-0000-000000000002',run='00000000-0000-0000-0000-000000000003';
export async function browserPage(width=1440,{popups=false,locale='zh-CN'}={}){
  const dist=process.env.FINSIGHT_TEST_DIST||fileURLToPath(new URL('../dist',import.meta.url));
  const browser=await chromium.launch({channel:process.env.FINSIGHT_TEST_BROWSER||undefined});
  const page=await browser.newPage({locale,viewport:{width,height:900}});
  page.setDefaultTimeout(8000);
  const requests=[],errors=[],writes=[];
  const state={study:null,chat:null,evidence:null,read:()=>null,source:()=>null,extra:()=>undefined};
  page.on('pageerror',e=>errors.push(e.message));
  await (popups?page.context():page).route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    if(url.origin===origin&&req.method()==='POST'&&p==='/api/v1/asset-workspace/read'&&state.archive){
      requests.push(url);return route.fulfill({json:state.archive(req.postDataJSON())});
    }
    if(url.origin===origin&&req.method()==='POST'&&p.endsWith('/fields/library/search')&&state.catalog){requests.push(url);return route.fulfill({json:await state.catalog(url,req.postDataJSON(),req.headers())})}
    if(req.method()!=='GET'||url.origin!==origin){writes.push(req.url());return route.abort();}
    if(req.resourceType()==='document')return route.fulfill({contentType:'text/html',body:await readFile(join(dist,'index.html'))});
    if(/^\/assets\/[\w.-]+$/.test(p))return route.fulfill({path:join(dist,p)});
    requests.push(url);
    const ok=json=>route.fulfill({json});
    const extra=await state.extra(url);
    if(extra!==undefined)return ok(extra);
    // Existing scenarios exercise the previous deployment without a directory.
    if(p==='/api/v1/model-access')return route.fulfill({status:404,json:{}});
    if(p==='/auth/status')return ok({authenticated:true,mode:'local'});
    if(p.endsWith('/research-session-config'))return ok({fresh_research_enabled:true});
    if(p.endsWith('/business/config'))return ok({organization_projects:true});
    if(p.endsWith('/business/workspaces'))return ok({organizations:[]});
    if(p.endsWith('/business/workspaces/projects'))return ok({items:[],next_offset:null});
    if(p.endsWith('/projects'))return ok({projects:[],assignments:{},pinned:[],revision:0});
    if(p.endsWith('/research-sessions')||p.endsWith('/conversations'))return ok([]);
    if(/\/research-sessions\/[^/]+$/.test(p))return ok(state.study);
    if(/\/conversations\/[^/]+$/.test(p))return ok(state.chat);
    if(p.endsWith('/stream')||p.endsWith('/events'))return route.fulfill({contentType:'text/event-stream',body:': wait\n\n'});
    if(p.endsWith('/evidence'))return ok(typeof state.evidence==='function'?await state.evidence(url):state.evidence);
    if(p.includes('/evidence/')||p.endsWith('/source')){
      const data=await (p.endsWith('/source')?state.source:state.read)(url);
      return data?ok(data):route.fulfill({status:403,json:{detail:'denied'}});
    }
    return ok({items:[],versions:[],next_offset:null,next_cursor:null,projects:[],sources:[],sections:[],passages:[]});
  });
  return {browser,page,requests,errors,writes,state};
}
