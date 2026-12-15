import { uiText, displayLocale } from '../i18n/locale';
// A provider identifier is authoritative. Aliases are only display labels
// for older saved configurations, never a directory or a permission grant.
const oldNames:Record<string,string>={
  default:uiText("按角色配置"),
  'deepseek-flash':'DeepSeek Flash',
  'deepseek-v4-flash':'DeepSeek V4 Flash',
  'deepseek-v4-pro':'DeepSeek V4 Pro',
};
export function modelName(id?:string|null){
  if(!id)return uiText("模型未记录");
  if(Object.hasOwn(oldNames,id))return oldNames[id];
  return /^gpt-\d/.test(id)?id.split('-').map((v,i)=>i?v.charAt(0).toUpperCase()+v.slice(1):'GPT').join(' '):id;
}
const levels:Record<string,string>={none:uiText("关闭"),low:uiText("低"),medium:uiText("中"),high:uiText("高"),xhigh:uiText("很高"),max:uiText("最高"),ultra:uiText("极高")};
export const effortName=(id:string)=>Object.hasOwn(levels,id)?levels[id]:id;
export const fixedEffort=(value?:string|null,model?:string|null)=>value&&value!=='default'?effortName(value):
  value==='default'&&model?.startsWith('gpt-')?'模型默认（中）':'按原配置';
export const modelAccessUrl='/workspace/session?view=models';

const unit=(currency?:string|null)=>currency==='CNY'?'¥':currency==='USD'?'US$':currency?currency+' ':'';
// Wire amounts are integer millionths. Preserve all six decimal places when
// needed and refuse imprecise JSON numbers. Never add different accounts.
export function money(micros:number|string|null|undefined,currency?:string|null){
  if(micros==null||!currency||typeof micros==='number'&&!Number.isSafeInteger(micros)||!/^[-]?\d+$/.test(String(micros)))return '未知';
  const n=BigInt(micros),abs=n<0n?-n:n;
  const fraction=String(abs%1000000n).padStart(6,'0').replace(/0+$/,'').padEnd(2,'0');
  return (n<0n?'-':'')+unit(currency)+(abs/1000000n).toLocaleString(displayLocale)+'.'+fraction;
}
export function inputAmount(n:number|null){
  if(n==null||!Number.isSafeInteger(n)||n<0)return '';
  const raw=String(n).padStart(7,'0');
  return (raw.slice(0,-6)+'.'+raw.slice(-6)).replace(/0+$/,'').replace(/\.$/,'');
}
export function parseMicros(raw:string){
  const value=raw.trim();
  const parts=/^(0|[1-9]\d{0,15})(?:\.(\d{1,6}))?$/.exec(value);
  if(!parts)return null;
  const n=BigInt(parts[1])*1000000n+BigInt((parts[2]||'').padEnd(6,'0'));
  return n<=BigInt(Number.MAX_SAFE_INTEGER)?Number(n):null;
}
export function localTime(value?:string|null){
  if(!value||!Number.isFinite(Date.parse(value)))return uiText("时间未提供");
  return new Date(value).toLocaleString(displayLocale,{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});
}
