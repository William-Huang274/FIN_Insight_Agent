import { uiText } from '../i18n/locale';
import React, { useEffect, useState } from 'react';
import './identity.css';
import {AccessLink,ModelAccessProvider,RetryAccess,useModelAccess} from './ModelAccessContext';

import {ResearchDraftProvider} from './ResearchDraft';
import {ownerOf,watchIdentity,type Identity} from './browserIdentity';
export let browserOwner = 'local-pilot';
const CurrentIdentity=React.createContext<Identity|null>(null);
export const useIdentity=()=>React.useContext(CurrentIdentity);
export function accountLabel(identity:Identity){
  if(identity.mode==='local')return uiText("本机工作区");
  return identity.login_name||[identity.display_name,identity.owner?.slice(-8)].filter(Boolean).join(' · ')||uiText("已登录账户");
}

function AccountModels(){
  const {account}=useModelAccess();
  return <section><h2>{uiText("模型与额度")}</h2>
    <p role="status">{account.error?<RetryAccess resource={account}/>:account.busy?uiText("正在同步授权范围…"):(
      account.legacy?uiText("当前部署使用原有模型设置。"):account.data?.items.length?(uiText("已核对") + " ")+account.data.items.length+(" " + uiText("个资助项目。共用同一账本的项目使用同一份余额。")):
      account.data?.personal_providers?.length?uiText("已读取个人通道状态。可查看服务商目录和余额。"):uiText("未查到可核实的组织资助。个人模型配置仍可从对话或研究入口查看。"))}</p>
    <AccessLink>{uiText("查看服务商目录、可用模型和限额 →")}</AccessLink>
  </section>;
}

function Reconnecting({retry}:{retry:()=>void}){
  const ref=React.useRef<HTMLDialogElement>(null);
  React.useLayoutEffect(()=>{
    const el=ref.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  return <dialog className="identity-wait" ref={ref} aria-label={uiText("重新核对账户")} onCancel={e=>e.preventDefault()}>
    <h2>{uiText("正在恢复连接")}</h2>
    <p role="status">{uiText("暂时无法核对账户。请保留此页，连接恢复后会自动核对。不会自动重发问题。")}</p>
    <button onClick={retry}>{uiText("立即核对")}</button>
  </dialog>;
}

export function IdentityBoundary({children}:{children:React.ReactNode}){
  const [identity,setIdentity]=useState<Identity|null>(null);
  const [draftOwner,setDraftOwner]=useState('');
  const [offline,setOffline]=useState(false);
  const [error,setError]=useState('');
  const monitor=React.useRef<ReturnType<typeof watchIdentity>|null>(null);
  const firstAccount=React.useRef('');
  const recovering=React.useRef(false);
  useEffect(()=>{
    if(offline){recovering.current=true;return;}
    if(recovering.current&&identity?.authenticated)window.dispatchEvent(new Event('finsight-identity-restored'));
    recovering.current=false;
  },[offline,identity]);
  useEffect(()=>{
    const watcher=watchIdentity(value=>{
      browserOwner=ownerOf(value);
      if(value.authenticated&&value.mode!=='local'&&!firstAccount.current)firstAccount.current=browserOwner;
      if(value.authenticated)setDraftOwner(browserOwner);
      setIdentity(old=>JSON.stringify(old)===JSON.stringify(value)?old:value);
      setOffline(false);
    },()=>setOffline(true),()=>{
      browserOwner='signed-out';setDraftOwner('');setIdentity(null);setOffline(false);
    });
    monitor.current=watcher;
    return ()=>{watcher.dispose();monitor.current=null;};
  },[]);
  const retry=()=>monitor.current?.check();
  async function signOut(){
    try{
      const response=await fetch('/auth/logout',{method:'POST',headers:{'X-Workbench-Request':'1',
        'X-Workbench-Expected-Owner':browserOwner},redirect:'error'});
      if(!response.ok)throw Error();
      setError('');monitor.current?.signedOut();
    }catch{setError(uiText("退出未完成，请核对当前账户后重试。"));retry();}
  }
  const returning=!!draftOwner;
  // Keep only the owner-keyed draft provider across an expired login. The private
  // workspace, dialogs, polling effects and saved results unmount while signed out.
  const content=!identity?<main className="identity-entry"><h1>FinSight</h1><p role="status">{uiText("正在连接工作区…")}</p></main>
    :!identity.authenticated?<main className="identity-entry">
    <span className="identity-brand">FinSight</span><h1>{returning?uiText("需要重新登录"):uiText("进入研究工作区")}</h1>
    <p>{returning?uiText("请保留此页，在新标签页登录原账户后返回。未发送的会话草稿暂存在本页，刷新、关闭或切换账户会丢失。"):uiText("整理资料、开展研究，并保存你的报告与依据。")}</p>
    {identity.browser_login?<a href="/auth/login" target={returning?'_blank':undefined} rel="noopener noreferrer">{returning?uiText("在新标签页登录"):uiText("安全登录")}</a>:<p>{uiText("当前部署尚未配置浏览器登录，请联系管理员。")}</p>}
    {returning&&<button className="identity-check" onClick={retry}>{uiText("已登录，重新核对")}</button>}
    {identity.account_switch&&<a className="identity-secondary" href="/auth/login?switch=true">{uiText("使用其他账户")}</a>}
    {identity.registration&&<a className="identity-secondary" href="/auth/register">{uiText("创建账户")}</a>}
  </main>
  :firstAccount.current&&firstAccount.current!==ownerOf(identity)?<main className="identity-entry">
    <h1>{uiText("浏览器已切换账户")}</h1><p>{uiText("此页已停止原账户的操作，未发送的内容不会转入新账户。")}</p>
    <a href="/workspace">{uiText("进入新账户的工作区")}</a>
  </main>
  :location.pathname==='/workspace/account'?<ModelAccessProvider offline={offline}><main className="identity-account">
    <a href="/workspace/projects">{uiText("← 返回项目")}</a>
    <header><span className="identity-brand">FinSight</span><h1>{uiText("账户与权限")}</h1><p>{identity.display_name||uiText("我的研究工作区")}</p></header>
    <section><h2>{uiText("登录账户")}</h2><p>{accountLabel(identity)}</p>
      {identity.account_switch&&<><p>{uiText("研究记录和项目权限跟随登录账户。切换前请保存其他标签页的草稿。")}</p><a href="/auth/login?switch=true">{uiText("切换账户并查看全部研究")}</a></>}
      {identity.owner&&<label>{uiText("工作区身份标识")}<code>{identity.owner}</code></label>}
      {identity.account_url&&<a href={identity.account_url} target="_blank" rel="noreferrer">{uiText("管理个人信息与密码 ↗")}</a>}
      {identity.mode!=='local'&&<button onClick={()=>void signOut()}>{uiText("退出工作区")}</button>}
    </section>
    {!offline&&<AccountModels/>}
    <section><h2>{uiText("团队与资料权限")}</h2><p>{uiText("在资料空间中创建组织、生成邀请码或加入团队，为成员分配资料访问权限。项目成员与资料空间权限分别管理。")}</p>
      <a href="/workspace/assets?view=files&manage=1">{uiText("管理组织、邀请码与资料空间 →")}</a>
      <a href="/workspace/projects">{uiText("查看组织项目 →")}</a>
    </section>{error&&<p role="alert">{error}</p>}
  </main></ModelAccessProvider>
  :<CurrentIdentity.Provider value={identity}><ModelAccessProvider offline={offline}>
    {identity.mode!=='local'&&['/operations','/workspace/evidence-packs'].includes(location.pathname)&&<a className="identity-signout" href="/workspace/account">{uiText("我的账户")}</a>}{children}
  </ModelAccessProvider></CurrentIdentity.Provider>;
  return <>
    {offline&&<Reconnecting retry={retry}/>}
    <div hidden={offline} inert={offline} style={offline?{display:'none'}:{display:'contents'}}>
      <ResearchDraftProvider key={draftOwner}>{content}</ResearchDraftProvider>
    </div>
  </>;
}
