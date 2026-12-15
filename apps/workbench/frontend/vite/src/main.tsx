import { uiText } from './i18n/locale';
import React from "react";
import { createRoot } from "react-dom/client";

import { BrowserRouter, useLocation, useNavigate } from "react-router";
import { IdentityBoundary } from './app/IdentityBoundary';
import {ProjectReadsProvider} from './app/projectReads';
import { ProjectProvider } from './app/workspaceProjects';
import { NavigationContext, NavigationRail } from './app/ProjectNavigation';
import { ModelDesk, useModelAccess } from './app/ModelAccessContext';
import './app/frame.css';

const OperationsConsole = React.lazy(() => import("./operations/OperationsConsole").then(m => ({ default: m.OperationsConsole })));
const loaders = {
  markets: () => import('./app/MarketWorkspace'),
  projects: () => import('./app/ProjectWorkspace'),
  assets: () => import('./app/AssetWorkspace'),
  assistant: () => import('./app/ConversationWorkspace'),
  session: () => import('./app/ResearchSession').then(m => ({default:m.ResearchSession})),
};
const pages = {
  markets: React.lazy(loaders.markets), projects: React.lazy(loaders.projects),
  assets: React.lazy(loaders.assets), assistant: React.lazy(loaders.assistant), session: React.lazy(loaders.session),
};
function route(path: string) {
  return Object.keys(loaders).find(k => path === '/workspace/'+k) as keyof typeof loaders | undefined;
}
function destination(target: EventTarget) {
  const a = target instanceof Element ? target.closest<HTMLAnchorElement>('a[href]') : null;
  if (!a || (a.target && a.target !== '_self') || a.hasAttribute('download') || a.relList.contains('external')) return;
  const url = new URL(a.href, location.href);
  if (url.origin !== location.origin || url.hash) return;
  if (url.pathname === '/workspace' && !url.search) {url.pathname='/workspace/projects';url.search='?view=studio';}
  if (route(url.pathname)) return url;
}
function Workspace() {
  const {pathname,search}=useLocation();
  const {open}=useModelAccess();
  const models=pathname==='/workspace/session'&&new URLSearchParams(search).get('view')==='models';
  const navigate=useNavigate();
  const Page=pages[route(pathname)||'session'];
  const [context,publish]=React.useState<React.ComponentProps<typeof NavigationRail>>({});
 const limit=(n:number)=>Math.max(172,Math.min(Math.min(460,innerWidth*.43),n))
 const [width,resize]=React.useState(()=>limit(Number(localStorage.getItem('fin.workbench.rail'))||232))
 const changeWidth=(n:number)=>{const v=limit(n);resize(v);localStorage.setItem('fin.workbench.rail',String(v))}
  const warm=(event:React.SyntheticEvent)=>{
    const name=route(destination(event.target)?.pathname||'');
    if(name) void loaders[name]().catch(()=>{ /* Navigation retries the import. */ });
  };
  return <NavigationContext.Provider value={publish}>
    <div className="fin-frame" style={{"--rail-width":width+"px"} as React.CSSProperties} onPointerOver={warm} onFocus={warm} onClick={e=>{
      if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.altKey||e.shiftKey)return;
      const url=destination(e.target);
      if(!url)return;
      e.preventDefault();
      if(!models&&url.pathname==='/workspace/session'&&url.searchParams.get('view')==='models'&&
        (pathname==='/workspace/assistant'||pathname==='/workspace/session')){
        open();return;
      }
      const go=()=>React.startTransition(()=>void navigate(url.pathname+url.search));
      if(window.dispatchEvent(new CustomEvent('finsight-away',{cancelable:true,detail:{url,go}})))go();
    }}>
      <div className="fs-workspace pw-shell fin-rail"><NavigationRail {...context}/></div>
 <div className="rail-grip" role="separator" aria-label={uiText("调整项目侧栏宽度")} aria-orientation="vertical" tabIndex={0} aria-valuemin={172} aria-valuemax={460} aria-valuenow={Math.round(width)}
 onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId)}} onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))changeWidth(e.clientX)}} onPointerUp={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId)}}
 onDoubleClick={()=>changeWidth(232)} onKeyDown={e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();changeWidth(e.key==='Home'?172:e.key==='End'?460:width+(e.key==='ArrowRight'?12:-12))}}}/>
      <div className="fin-body">
        <React.Suspense fallback={<div className="fin-opening" role="status">{uiText("正在载入内容…")}</div>}>
          {models?<ModelDesk key={search}/>:<Page/>}
        </React.Suspense>
      </div>
    </div>
  </NavigationContext.Provider>;
}
const EvidencePackWorkspace = React.lazy(() => import("./app/ResearchWorkspace")
  .then(module => ({ default: module.ResearchWorkspace })));


function canonicalEntry(pathname: string): "/workspace" | "/operations" {
  if (pathname === "/operations" || pathname.startsWith("/operations/")) {
    return "/operations";
  }
  if (pathname === "/legacy" || pathname.startsWith("/legacy/")) {
    window.history.replaceState({}, "", "/operations");
    return "/operations";
  }
  if (
    pathname === "/"
    || pathname === "/current"
    || pathname.startsWith("/current/")
    || pathname === "/next"
    || pathname.startsWith("/next/")
    || pathname === "/tasks"
    || pathname === "/cases"
    || pathname.startsWith("/cases/")
  ) {
    window.history.replaceState({}, "", "/workspace");
  }
  return "/workspace";
}


const root = document.getElementById("root");
if (!root) throw new Error("workbench_root_missing");

// Preserve old links while making the asset workspace the canonical data surface.
const oldView=new URLSearchParams(window.location.search).get('view');
if(['/workspace','/workspace/session'].includes(window.location.pathname)&&['library','financial-data'].includes(oldView||'')){
  window.history.replaceState({},'',`/workspace/assets?view=${oldView}`);
}
const entry = canonicalEntry(window.location.pathname);
// Load only the requested static page in parallel with the identity check.
// No private data request runs here. Hover and keyboard focus warm other pages.
const initial=route(window.location.pathname);
if(entry==='/workspace'&&initial)void loaders[initial]().catch(()=>{});
if(window.location.pathname==='/workspace'&&!window.location.search){
  window.history.replaceState({},'','/workspace/projects?view=studio');
}
createRoot(root).render(
  <React.StrictMode>
    <IdentityBoundary>
    {entry === "/operations" ? (
      <React.Suspense fallback={<p role="status">{uiText("正在打开运行状态…")}</p>}><OperationsConsole /></React.Suspense>
    ) : window.location.pathname === "/workspace/evidence-packs" ? (
      <React.Suspense fallback={<p role="status">{uiText("正在读取历史证据工作台…")}</p>}><EvidencePackWorkspace /></React.Suspense>
    ) : <BrowserRouter><ProjectProvider><ProjectReadsProvider><Workspace/></ProjectReadsProvider></ProjectProvider></BrowserRouter>}
    </IdentityBoundary>
  </React.StrictMode>,
);
