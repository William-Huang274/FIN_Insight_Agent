import { uiText } from '../i18n/locale';
/** A failed resource request is a reason to verify identity, never a reason to replay it. */
export type Identity = { mode: string; authenticated: boolean; browser_login?: boolean; owner?: string | null;
  display_name?:string|null;login_name?:string|null;account_switch?:boolean;registration?:boolean;account_url?:string|null };
export const ownerOf=(v:Identity)=>v.mode==='local'?'local-pilot':v.authenticated?v.owner!:'signed-out';

export function watchIdentity(
  receive:(value:Identity)=>void, unavailable:()=>void, forget:()=>void,
){
  const original=window.fetch;
  let active=true, pending:AbortController|undefined, again=false, invalidated=false;
  let owner='', bound='', firstAccount='', failures=0, next=0, lastDenied=-Infinity;
  const channel=typeof BroadcastChannel==='function'?new BroadcastChannel('finsight.identity.v1'):null;
  // Broadcast only a wake-up signal. Every tab obtains its own identity from the server.
  const check=async()=>{
    if(!active)return;
    if(pending){again=true;return;}
    window.clearTimeout(next);
    const controller=new AbortController();
    pending=controller;
    const timeout=window.setTimeout(()=>controller.abort(),15000);
    invalidated=false;
    try{
      const response=await original('/auth/status',{cache:'no-store',redirect:'error',signal:controller.signal});
      if(active&&!invalidated&&(response.status===401||response.headers.has('X-Workbench-Identity')))unavailable();
      if(!response.ok)throw Error('identity_unavailable');
      const value:Identity=await response.json();
      if(!value||typeof value.authenticated!=='boolean'||typeof value.mode!=='string'||!value.mode||
        (value.authenticated&&value.mode!=='local'&&(typeof value.owner!=='string'||!value.owner.trim()))||
        (!value.authenticated&&value.mode==='local'))throw Error('invalid_identity_response');
      if(!active||invalidated)return;
      const changed=owner!==ownerOf(value);
      owner=ownerOf(value);
      bound=value.authenticated&&value.mode!=='local'?value.owner!:'';
      if(bound&&!firstAccount)firstAccount=bound;
      failures=0;
      receive(value);
      if(changed&&value.authenticated)channel?.postMessage('check');
    }catch{
      if(!active||invalidated)return;
      failures++;
      // Ignore a single dropped connection on an already verified screen. A
      // denied session or explicit issuer outage takes effect immediately.
      if(!bound||failures>1)unavailable();
    }finally{
      window.clearTimeout(timeout);
      pending=undefined;
      if(active){
        const wait=again?0:failures===1?1000:failures?Math.min(30000,3000*2**Math.min(4,failures-2)):30000;
        again=false;
        next=window.setTimeout(check,wait);
      }
    }
  };
  const wake=()=>{void check();};
  const visible=()=>{if(!document.hidden)wake();};
  const restored=(e:PageTransitionEvent)=>{if(e.persisted)interrupt(false);};
  function interrupt(logout:boolean){
    invalidated=true;
    pending?.abort();
    if(logout){owner='';bound='';forget();}
    else unavailable();
    wake();
  }
  if(channel)channel.onmessage=e=>{
    if(e.data==='logout')interrupt(true);
    else if(e.data==='check'){invalidated=true;wake();}
  };
  // The API uses several clients, including native fetch for uploads and event streams.
  // The comparison header is a rejection guard only, never an identity credential.
  const guarded:typeof fetch=async(input,init)=>{
    const url=new URL(input instanceof Request?input.url:String(input),location.href);
    if(url.origin!==location.origin||!url.pathname.startsWith('/api/v1/'))return original(input,init);
    const expected=bound;
    if(owner==='signed-out'||!owner||(firstAccount&&firstAccount!==expected))throw Error(uiText("请先核对登录账户。"));
    let options=init;
    if(expected){
      const headers=new Headers(init?.headers??(input instanceof Request?input.headers:undefined));
      headers.set('X-Workbench-Expected-Owner',expected);
      options={...init,headers,redirect:'error'};
    }
    const response=await original(input,options);
    if(!active||expected!==bound)throw Error(uiText("登录已变化，请重新核对本次操作。"));
    const hint=response.headers.get('X-Workbench-Identity');
    if(hint==='changed'||hint==='unavailable'){
      // One burst of concurrent responses requires only one status check.
      if(performance.now()-lastDenied>=1000){lastDenied=performance.now();interrupt(false);}
    }else if(response.status===401&&performance.now()-lastDenied>=3000){
      lastDenied=performance.now();
      wake();
    }
    return response;
  };
  window.fetch=guarded;
  window.addEventListener('focus',wake);
  window.addEventListener('online',wake);
  window.addEventListener('pageshow',restored);
  document.addEventListener('visibilitychange',visible);
  wake();
  return {
    check:wake,
    signedOut(){channel?.postMessage('logout');interrupt(true);},
    dispose(){
      active=false;pending?.abort();window.clearTimeout(next);
      if(window.fetch===guarded)window.fetch=original;
      channel?.close();
      window.removeEventListener('focus',wake);
      window.removeEventListener('online',wake);
      window.removeEventListener('pageshow',restored);
      document.removeEventListener('visibilitychange',visible);
    }
  };
}
