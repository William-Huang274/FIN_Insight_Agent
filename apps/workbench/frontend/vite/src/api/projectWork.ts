import { uiText, displayLocale } from '../i18n/locale.ts';
export type WorkKind='conversation'|'research';
export type WorkPart='dialogue'|'report';
export type WorkTurn={question:string;last_answer?:string;start:number;end:number};
export type WorkOrigin={thread_id:string;kind:WorkKind;title:string;checkpoint_id?:string|null;part:WorkPart;messageId?:string;turn?:WorkTurn;dialogue_sha256?:string};
export type WorkRecord={filing?:"normal"|"archived"|"pinned";
  saved?:{id:string;title:string}[];
  thread_id:string;kind:WorkKind;title:string;question?:string;status:string;phase?:string;artifact_status?:string|null;
  updated_at?:string;has_report?:boolean;checkpoint_id?:string|null;
  question_count?:number;last_question?:string;is_draft?:boolean;turns?:WorkTurn[];dialogue_sha256?:string;
  report_version?:number|null;answer_count?:number;last_answer?:string|null;evidence_url?:string|null;
};
export type WorkFields={title:string;tags:string[];important:boolean;tracking:boolean;adopted:boolean;note:string;recall:boolean};
export type WorkIdentity={thread_id:string;checkpoint_id:string;part:WorkPart;sha256:string};
export type WorkItem=WorkIdentity&WorkFields&{
  id:string;revision:number;kind:WorkKind;start:number;end:number;preview:string;source_title:string;
  created_at:string;updated_at:string;report_version?:number|null;research_as_of?:string|null;
};
export type Goal={text:string;at:string;reason:string;mode?:string};
export type WorkEvent=Partial<WorkFields>&{revision?:number;at:string;action:'create'|'update'|'remove'|'goal';id:string;title:string;reason?:string};
export type ProjectWork={has_archive?:boolean;
  project:{id:string;name:string;description:string};revision:number;original_goal:string;current_goal:string;
  goals:Goal[];topics:{label:string;count:number}[];records:WorkRecord[];items:WorkItem[];unavailable:number;events:WorkEvent[];
};
export type TextWindow={text:string;offset:number;end_offset:number;characters:number};
export type WorkSource=TextWindow&Omit<WorkIdentity,'checkpoint_id'>&{
  checkpoint_id:string|null;title:string;kind:WorkKind;has_dialogue:boolean;has_report:boolean;status:string;report_version?:number|null;
  ranges?:{role:string;start?:number;content_start:number;end:number;message_id?:string|null}[];
};
export type WorkRead=TextWindow&{item:WorkItem};
export const workPath=(id:string)=>'projects/'+encodeURIComponent(id)+'/work';
export const itemPath=(project:string,id:string)=>workPath(project)+'/items/'+encodeURIComponent(id);
export const workUrl=(project:string,item?:string)=>'/workspace/projects?'+new URLSearchParams({
  project,view:'work',...(item?{item}:{}),
});
export const newWorkUrl=(project:string,kind:WorkKind)=>kind==='conversation'
  ?'/workspace/assistant?'+new URLSearchParams({workProject:project})
  :'/workspace/session?'+new URLSearchParams({view:'new',workProject:project});
export const threadUrl=(s:{thread_id:string;kind:WorkKind},report=false)=>s.kind==='conversation'
  ?'/workspace/assistant?'+new URLSearchParams({thread:s.thread_id})
  :'/workspace/session?'+new URLSearchParams({thread:s.thread_id,view:report?'report':'conversation'});
export const kindName=(kind:WorkKind)=>kind==='research'?uiText("个人研究"):uiText("通用对话");
export const shortVersion=(id:string)=>id.length>15?id.slice(0,8)+'…'+id.slice(-6):id;
export const partName=(part:WorkPart)=>part==='report'?uiText("报告"):uiText("对话");
export const failure=(e:unknown)=>e instanceof Error?e.message:uiText("暂时无法完成操作，请重新核对。");
export const chars=(text:string)=>Array.from(text).length;
export const dateLabel=(value?:string)=>value&&Number.isFinite(Date.parse(value))
  ?new Date(value).toLocaleString(displayLocale,{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):uiText("时间未记录");
export function tagsFrom(raw:string){
  return raw.trim()?[raw.trim()]:[];
}
export function fieldsError(f:WorkFields){
  if(!f.title.trim()||chars(f.title.trim())>120)return uiText("请填写 1 到 120 字的标题。");
  if(f.tags.length>12||f.tags.some(t=>!t.trim()||chars(t)>40))return uiText("最多 12 个标签，每个不超过 40 字。");
  if(f.adopted&&!f.note.trim())return uiText("请说明你采用了什么判断，以及适用的对象、期间或条件。");
  if(chars(f.note.trim())>1000)return uiText("备注最多 1000 字。");
  return '';
}
export function checkWindow(page:TextWindow,offset:number){
  if(![page.offset,page.end_offset,page.characters].every(Number.isSafeInteger)||page.offset!==offset||offset<0||
    page.end_offset>page.characters||typeof page.text!=='string'||page.end_offset-offset!==chars(page.text)||
    (page.end_offset===offset&&offset<page.characters))throw Error(uiText("原文范围不连续，请重新打开核对。"));
}
export function checkSource(page:WorkSource,origin:WorkOrigin,offset:number,prior?:WorkSource){
  checkWindow(page,offset);
  if(page.thread_id!==origin.thread_id||page.kind!==origin.kind||page.part!==origin.part||
    (origin.checkpoint_id&&page.checkpoint_id!==origin.checkpoint_id)||
    (origin.part==='dialogue'&&origin.dialogue_sha256&&origin.dialogue_sha256!==page.sha256)||
    (prior&&(prior.checkpoint_id!==page.checkpoint_id||prior.sha256!==page.sha256||prior.characters!==page.characters)))
    throw Error(uiText("来源或版本不一致，已停止读取。请重新打开原记录。"));
}
export function checkItem(page:WorkRead,id:string,offset:number,prior?:WorkRead){
  checkWindow(page,offset);
  const a=page.item,b=prior?.item;
  if(a?.id!==id||!a.thread_id||!a.checkpoint_id||!a.sha256||!Number.isSafeInteger(a.start)||!Number.isSafeInteger(a.end)||
    a.start<0||a.end<=a.start||a.end-a.start!==page.characters||(b&&(a.revision!==b.revision||a.thread_id!==b.thread_id||
    a.checkpoint_id!==b.checkpoint_id||a.part!==b.part||a.sha256!==b.sha256||a.start!==b.start||a.end!==b.end)))
    throw Error(uiText("整理内容已变化，请重新打开核对。"));
}
// Native text controls normalize CRLF and count UTF-16 units. The API addresses
// Unicode code points in the unmodified source, including both characters of CRLF.
export function sourceRange(raw:string,start:number,end:number){
  if(start<0||end<=start)return null;
  let from=-1,to=-1,units=0;
  const points=Array.from(raw);
  for(let i=0;i<=points.length;i++){
    if(units===start)from=i;
    if(units===end){to=i;break;}
    if(i===points.length)break;
    units+=points[i].length;
    if(points[i]==='\r'&&points[i+1]==='\n')i++;
  }
  return from>=0&&to>from?{start:from,end:to}:null;
}
// Auto-select only an exact, unique span in the intended message or complete document.
// Never substitute another answer with the same words, or map approximate rendered Markdown.
export function matchHint(source:WorkSource,hint:string,messageId?:string){
  const points=Array.from(source.text);
  let start=0,end=points.length;
  if(messageId&&source.ranges?.length){
    const found=source.ranges.filter(r=>r.role==='assistant'&&r.message_id===messageId);
    if(found.length!==1)return null;
    start=found[0].content_start;end=found[0].end;
    if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<=start||end>points.length)return null;
  }else if(messageId||source.end_offset!==source.characters)return null;
  const selected=points.slice(start,end).join('');
  const at=selected.indexOf(hint);
  if(!hint.trim()||at<0||selected.indexOf(hint,at+1)>=0)return null;
  const from=start+chars(selected.slice(0,at));
  return {start:from,end:from+chars(hint)};
}
export const fieldsOf=(item:WorkFields):WorkFields=>({
  title:item.title.trim(),tags:item.tags,important:item.important,tracking:item.tracking,adopted:item.adopted,
  note:item.note.trim(),recall:item.recall,
});

// A link identifies a past transcript, never a list position or the latest answer.
export const turnKeys=['turn','checkpoint','start','end','digest'] as const;
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
export function turnPointer(params:URLSearchParams){
  if(turnKeys.some(k=>params.getAll(k).length!==1))return null;
  const [thread,checkpoint,a,b,digest]=turnKeys.map(k=>params.get(k)!);
  const start=Number(a),end=Number(b);
  if(!uuid.test(thread)||!uuid.test(checkpoint)||!/^[0-9a-f]{64}$/.test(digest)||
    !Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<=start||String(start)!==a||String(end)!==b)return null;
  return {thread,checkpoint,start,end,digest};
}
export function turnUrl(params:URLSearchParams,record:WorkRecord,turn:WorkTurn){
  const next=new URLSearchParams(params);
  next.delete('item');
  next.set('turn',record.thread_id);next.set('checkpoint',record.checkpoint_id||'');
  next.set('start',String(turn.start));next.set('end',String(turn.end));next.set('digest',record.dialogue_sha256||'');
  return turnPointer(next)?'/workspace/projects?'+next:null;
}
