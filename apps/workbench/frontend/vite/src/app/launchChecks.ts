import { uiText } from '../i18n/locale';
import type {Session,Sponsorship} from '../api/reportSessions';
import {accountOf,findGrant,providerFor,type Access} from '../api/modelAccess';
import {assetRequest} from '../api/assetWorkspace';
import {browserOwner} from './IdentityBoundary';
import {fromOriginal,type Doc} from './LaunchMaterials';

export type CopyLimit={model:string;strength:string;currency:string;provider:string;limit:number|null};
export function carriedLimit(limit:number|null,spent:number|null,held:number|null){
  if(limit===null)return null;
  return Math.max(0,limit-(spent??limit)-(held??limit));
}
export type Expected={
  project:string;question:string;day:string;exclude:boolean;sponsor?:Sponsorship;docs:Doc[];sec?:Session['project_financial_data'];
  uploads:string[];mode:string;personalModel:string;effort:string;
};
const key=(id:string)=>'finsight:check-draft:'+browserOwner+':'+id;
// Persist only identities/digests for an unfinished verification. No file contents or questions.
type Check=Omit<Expected,'question'|'docs'|'uploads'|'sec'>&{docs:Pick<Doc,'document_id'|'digest'>[];uploads:string[];sec?:{version:string;digest:string};questionHash:string};
async function hash(value:BufferSource){
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',value)),n=>n.toString(16).padStart(2,'0')).join('');
}
export const fileHash=async(file:File)=>hash(await file.arrayBuffer());
const questionHash=(q:string)=>hash(new TextEncoder().encode(q.trim()));
export async function expectedCheck(e:Expected):Promise<Check>{
  const {question,docs,sec,...rest}=e;
  return {...rest,questionHash:await questionHash(question),docs:docs.map(({document_id,digest})=>({document_id,digest})),
    sec:sec?{version:sec.project_origin.sec_version,digest:sec.mart_sha256}:undefined};
}
export function markCheck(id:string,check:Check){sessionStorage.setItem(key(id),JSON.stringify(check));}
export function pendingCheck(id:string):Check|null{
  try{return JSON.parse(sessionStorage.getItem(key(id))||'null');}catch{throw Error(uiText("无法读取本页的草稿核对记录。"));}
}
export async function verifySaved(s:Session,check:Check){
  if(!s.is_draft||(s.personal_project_id||'')!==check.project
    ||await questionHash(s.question||'')!==check.questionHash||!!s.exclude_research_history!==check.exclude
    ||check.day&&s.research_as_of?.slice(0,10)!==check.day||s.execution?.mode!==check.mode)
    throw Error(uiText("新草稿的题目、项目、日期、历史范围或模式与选择不符。"));
  const wanted=check.sponsor,actual=s.sponsorship;
  if((actual?.project_id||'')!==(wanted?.project_id||'')||(actual?.preferred_execution_id||'')!==(wanted?.preferred_execution_id||'')
    ||wanted?.model&&actual?.model!==wanted.model
    ||!wanted&&check.personalModel!=='default'&&s.execution?.model?.replace('v4-flash','flash')!==check.personalModel.replace('v4-flash','flash')
    ||(actual?.reasoning_effort||s.reasoning_effort||'default')!==(check.effort==='default'&&wanted?.model?.startsWith('gpt-')?'medium':check.effort))
    throw Error(uiText("新草稿的经费来源、模型或思维强度与选择不符。"));
  if(s.project_access_error||s.project_materials_ready===false)throw Error(uiText("项目资料尚未全部就绪。"));
  const copied=fromOriginal(s,check.project).docs;
  const files=(s.attachments||[]).filter(f=>!f.project_origin);
  const matches=new Set(copied.map(d=>d.document_id)).size===copied.length&&check.docs.every(d=>copied.some(c=>c.document_id===d.document_id&&(!d.digest||c.digest===d.digest)));
  if(!matches||copied.length!==check.docs.length||s.attachments?.some(f=>f.access_status&&f.access_status!=='active')||
      (s.attachments||[]).length!==copied.length+files.length||
      JSON.stringify(files.map(f=>f.digest||f.sha256).sort())!==JSON.stringify([...check.uploads].sort())||
      check.sec?.version!==s.project_financial_data?.project_origin.sec_version||check.sec?.digest!==s.project_financial_data?.mart_sha256)
    throw Error(uiText("资料数量、版本或附件内容与选择不一致。请核对资料，必要时从原题重新准备。"));
  if(wanted){
    const access=await assetRequest<Access>('model-access?thread_id='+encodeURIComponent(s.thread_id));
    const grant=findGrant(access,wanted.project_id);
    const row=grant&&accountOf(grant,providerFor(grant,actual?.model||''))?.limits.find(l=>l.scope==='thread'&&l.target_id===s.thread_id);
    if(!row||row.limit_micros!==(wanted.session_limit_micros??null))throw Error(uiText("新草稿的会话限额未核对通过。"));
  }
  sessionStorage.removeItem(key(s.thread_id));
}
