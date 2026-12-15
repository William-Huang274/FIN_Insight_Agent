import { uiText } from '../../i18n/locale';
// Only bind an answer to the target selected for that submission. Navigating
// around the workbench must not retarget a pending edit.
export type ChatStatus={
  thread:string;run:string;checkpoint:string;title:string;answer:string;answerId:string
  busy:boolean;incomplete:boolean;project:string;waiting:boolean
}

// Use only the user's title for the directory. Raw answers and links stay in
// the draft and conversation, without turning an unverified reply into a claim.
export function draftLabel(title:string){
  const question=title.split('【本轮选定')[0].replace(/\s+/g,' ').trim()
  const first=question.match(/^.{9,46}?[。？！!?](?=\s*\S)/u)?.[0]||question
  const clean=first.replace(/[，。；：\s]+$/u,'').trim()
  return Array.from(clean).length>46?Array.from(clean).slice(0,45).join('')+'…':clean||uiText("项目助手研究")
}
export type Assistance={
  project:string;thread:string;context:string
  onThread:(thread:string)=>void;onStatus:(update:ChatStatus)=>void
  onSubmitted:(thread:string,run:string)=>void
}
export const stripFence=(value:string)=>{
  const body=value.trim()
  const match=body.match(/^```(?:text|plaintext|md|markdown|tsv|csv|formula|excel|json)?\s*\n([\s\S]*?)\n```$/i)
  return match?.[1]??body
}
export type SavedTask={thread:string;run:string;draft:string;previous:string;checkpoint:string;fileId?:string;revision?:number}
// This browser tab can resume a delegation after navigation. Never cache
// selected text, prompts or an editor callback. The server owns the run.
export function restoredTask(key:string):SavedTask|undefined{
  try{
    const t=JSON.parse(sessionStorage.getItem(key)||'null')
    if(t&&['thread','run','draft'].every(k=>typeof t[k]==='string'&&/^[0-9a-f-]{36}$/i.test(t[k])))return t
  }catch{/* corrupt session preferences have no effect on the run */}
}
