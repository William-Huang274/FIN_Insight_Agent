import { displayLocale, uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';

export const regions = {CN:'中国内地',HK:'中国香港',US:'美国'};
export const assets = {stock:'股票',bond:'债券',fund:'基金 ETF',index:'指数',watch:'自选'};
export type Region = keyof typeof regions;
export type Asset = keyof typeof assets;
export type Point = {time:string|number;value:number};
export type Quote = {
  symbol:string;name:string;region:Region;asset:Exclude<Asset,'watch'>;unit:string;ticker:string;
  error:boolean;price?:number;previous?:number;change?:number;changeUnit?:string;at?:string;
  maturity?:string;coupon?:number;bondPrice?:number;curve?:{symbol:string;maturity:string;value:number}[];
  source?:string;url?:string;fetched?:string;history?:Point[];opening?:number;high?:number;low?:number;
};
export type Board = {benchmarks:string[];selected:string[];quotes:Quote[]};
export const precision=(q:Quote)=>q.unit==='%'||q.region==='HK'||q.asset==='fund'||q.asset==='bond'?3:2;
export function price(n:number|undefined, digits=2){
  return n==null?'—':n.toLocaleString(displayLocale,{minimumFractionDigits:digits,maximumFractionDigits:digits});
}
export function change(q:Quote){
  if(q.change==null)return '—';
  const digits=Math.abs(q.change)>0&&Math.abs(q.change)<.005?4:2;
  return (q.change>0?'+':'')+price(q.change,digits)+(q.changeUnit==='bp'?' bp':'%');
}
export const direction=(q:Quote)=>!q.change?'flat':q.change>0?'gain':'loss';
export const old=(q:Quote)=>!!q.at && Date.now()-Date.parse(q.at)>36*3600000;
export const stamp=(q:Quote)=>q.at?q.at.slice(0,19).replace('T',' ')+(q.at.length>10?' '+(q.region==='US'?'美东':'北京时间'):''):'暂无时间';
export const research=(question:string)=>'/workspace/session?'+new URLSearchParams({view:'new',question});
export const library=(company='',doc='',query='')=>'/workspace/assets?'+new URLSearchParams({
  view:'library',...(company?{company}:{}),...(doc?{doc,reading:'1'}:{}),...(query?{find:query}:{})
});

// Keep the last successful response only for the same query. An older request
// must never relabel a previous market or company as the current selection.
// Public quotes can be shown immediately on return while a fresh request runs.
const quotes=new Map<string,{data:unknown;checked:Date}>();
export function useResource<T>(url:string,tick=0){
  const cached=quotes.get(url);
  const initial={url,busy:!!url,error:undefined,data:cached?.data as T|undefined,checked:cached?.checked};
  const [state,set]=useState<{url:string;data?:T;error?:string;busy:boolean;checked?:Date}>(initial);
  useEffect(()=>{
    if(!url)return;
    const c=new AbortController();
    set(prev=>({...(prev.url===url?prev:initial),busy:true}));
    void fetch(url,{signal:c.signal,cache:'no-store'}).then(async r=>{
      if(!r.ok)throw new Error(uiText("请求失败"));
      return await r.json() as T;
    }).then(data=>{if(c.signal.aborted)return;
      const checked=new Date();
      if(url.startsWith('/api/v1/markets/board?')){
        quotes.delete(url);
        quotes.set(url,{data,checked});
        if(quotes.size>12)quotes.delete(quotes.keys().next().value!);
      }
      set({url,data,busy:false,checked});})
      .catch(()=>{if(!c.signal.aborted)set(prev=>({...prev,error:'读取失败',busy:false}));});
    return ()=>c.abort();
  },[url,tick]);
  return state.url===url&&url?state:initial;
}
