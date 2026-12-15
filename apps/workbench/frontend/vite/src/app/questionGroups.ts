import { uiText } from '../i18n/locale.ts';
/** Identities come from the permission-checked directory. Titles and dates are display fields. */
import type {GroupFields} from '../api/reportSessions';
export type {GroupFields} from '../api/reportSessions';
export type ResearchRecord = GroupFields & {
  key:string; title:string; project:string; personalProject?:string; organizationProject?:string;
  origin:'个人研究'|'组织研究'|'项目报告'|'历史题目'; archive?:boolean; date?:string;
  status:string; report?:boolean; version?:number; url:string; question?:string; thread?:string;
  code?:string; note?:string; attention?:boolean; running?:boolean; activityUrl?:string; canCreate?:boolean;
};
type StateInput = GroupFields & {
  summary_available?:boolean; has_report?:boolean|null; status?:string; phase?:string; artifact_kind?:string|null;
  artifact_status?:string|null; is_draft?:boolean; can_respond?:boolean; can_accept?:boolean;
};
export function recordState(s:StateInput):NonNullable<GroupFields['record_state']> {
  if(s.summary_available===false || s.record_state==='unknown')return 'unknown';
  if(s.record_state==='submitted_report'||s.record_state==='submitted_answer')return s.record_state;
  if(s.record_state)return s.execution_closed?'closed':s.record_state;
  if(s.artifact_status==='submitted'){
    if(s.artifact_kind==='report'&&s.has_report!==false)return 'submitted_report';
    if(s.artifact_kind==='answer')return 'submitted_answer';
  }
  if(s.execution_closed)return 'closed';
  if(s.status==='busy'||s.status==='running'||s.status==='pending')return 'running';
  if(s.status==='error'||s.status==='failed')return 'failed';
  if(s.is_draft||s.phase==='draft')return 'draft';
  return s.status==='interrupted'?'interrupted':'saved';
}
export function isRunning(s:StateInput){
  return !s.execution_closed&&s.record_state!=='closed'&&(s.record_state==='running'||['busy','running','pending'].includes(s.status||''));
}
export function needsReview(s:StateInput) {
  if(isRunning(s)||!['saved','interrupted'].includes(recordState(s)))return false;
  return ['ready_for_human_review','human_review','needs_revision'].includes(s.phase||'')||s.can_accept===true;
}
export function needsAttention(s:StateInput) {
  return needsReview(s)||(!isRunning(s)&&['saved','interrupted'].includes(recordState(s))&&s.phase==='research_needs_attention');
}
export function statusLabel(s:StateInput, fallback:string){
  const state=recordState(s);
  if(state==='submitted_report'||state==='submitted_answer')
    return (state==='submitted_report'?uiText("已提交报告"):uiText("已提交问答"))+(s.execution_closed?(" " + uiText("· 执行已关闭")):isRunning(s)?(" " + uiText("· 运行中")):'');
  if(state==='unknown')return uiText("报告状态待核实");
  if(state==='closed')return uiText("执行已关闭");
  if(state==='running')return uiText("运行中");
  if(state==='failed')return uiText("执行失败");
  if(state==='draft')return uiText("资料准备中");
  if(needsReview(s))return s.phase==='needs_revision'?uiText("报告待修订"):uiText("等待审阅");
  if(s.phase==='research_needs_attention')return uiText("研究受阻 · 待处理");
  if(state==='interrupted'&&!['human_completed','human_reviewed_not_released'].includes(s.phase||''))return uiText("已中断，查看详情");
  return fallback;
}
export const orgKey=(project:string,id:string)=>'org/'+project+'/'+id;
export function followUrl(key:string,created?:string){
  return '/workspace/session?'+new URLSearchParams({view:'all',follow:key,...(created?{editionRecord:created}:{})});
}
const present=(id?:string|null)=>typeof id==='string'&&!!id.trim();
export const identified=(r:ResearchRecord)=>!!r.code&&[r.question_scope_id,r.question_group_id,r.question_edition_id,r.question_opening_id].every(present);
export const editable=(r:ResearchRecord)=>identified(r)&&r.record_state!=='unknown';
export const groupKey=(r:ResearchRecord)=>identified(r)
  ?JSON.stringify([r.origin,r.organizationProject,r.question_scope_id,r.question_group_id]):JSON.stringify([r.key]);
export const canJoin=(r:ResearchRecord,target:ResearchRecord)=>editable(r)&&editable(target)&&
  r.origin===target.origin&&r.organizationProject===target.organizationProject&&r.question_scope_id===target.question_scope_id&&
  r.question_opening_id!==target.question_opening_id;
export const searchable=(r:ResearchRecord)=>[r.title,r.question,r.project,r.date,r.activity_at,r.research_as_of,r.status,r.code].join(' ').toLocaleLowerCase();
export const timeOf=(r:ResearchRecord)=>Date.parse(r.activity_at||r.date||'')||0;
const rank=(r:ResearchRecord)=>r.is_reference?0:r.record_state==='submitted_report'?1:r.record_state==='submitted_answer'?2:
  r.report?3:4;
export const prefer=(a:ResearchRecord,b:ResearchRecord)=>rank(a)-rank(b)||timeOf(b)-timeOf(a)||a.key.localeCompare(b.key);
function partition<T>(rows:T[],key:(r:T)=>string){
  const parts=new Map<string,T[]>();
  for(const row of rows){
    const id=key(row),part=parts.get(id);
    if(part)part.push(row);else parts.set(id,[row]);
  }
  return Array.from(parts.values());
}
// Keep the directory's pin/archive ordering. Search decides which groups to show,
// never which record represents a group or which editions may be expanded.
export function questionGroups(rows:ResearchRecord[],matches:Set<string>,grouped:boolean){
  return partition(rows,grouped?groupKey:r=>r.key).flatMap(records=>{
    const hits=records.filter(r=>matches.has(r.key));
    if(!hits.length)return [];
    const ordered=[...records].sort(prefer);
    const timeline=[...records].sort((a,b)=>timeOf(b)-timeOf(a)||a.key.localeCompare(b.key));
    const editions=partition(timeline,r=>r.question_edition_id||r.key).map(edition=>({
      first:edition[0],openings:partition(edition,r=>r.question_opening_id||r.key),
    }));
    return [{key:grouped?groupKey(records[0]):records[0].key,records:timeline,hits,ordered,editions,primary:ordered[0]}];
  });
}
export type QuestionGroup=ReturnType<typeof questionGroups>[number];
export type Assignment='link'|'separate'|'reset'|'pin'|'unpin';
export function assignment(row:ResearchRecord,action:Assignment,target?:ResearchRecord){
  if(!editable(row)||action==='link'&&(!target||!canJoin(row,target)))throw Error(uiText("请重新读取目录，选择同一范围内的另一道问题。"));
  const prefix=row.organizationProject?'organization-projects/'+encodeURIComponent(row.organizationProject)+'/':'';
  return {path:prefix+'research-groups/assignment',body:{
    record_id:row.code!,action,expected_group_id:row.question_group_id,
    ...(action==='link'&&target?{target_record_id:target.code!,expected_target_group_id:target.question_group_id}:{}),
  }};
}
