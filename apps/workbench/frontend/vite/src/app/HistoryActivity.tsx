import { uiText } from '../i18n/locale';
import {BookOpen,Search} from 'lucide-react';
import type {Event} from '../api/reportSessions';
import {isHistoryReceipt} from './researchActivity';
import './history-activity.css';

// A tool returning successfully can still mean zero hits. Show only the
// reader's own receipts, without adding repeated reads or inferring citations.
export function HistoryActivity({events,finished=false}:{events:Event[];finished?:boolean}){
  const receipts=events.filter(isHistoryReceipt);
  if(!receipts.length)return finished?<section className="history-activity" aria-label={uiText("本轮历史查阅")}>
    <strong>{uiText("本轮历史查阅")}</strong>
    <small>{uiText("没有本轮查阅历史研究的记录。仅凭答案无法确认是否读过旧稿。")}</small>
  </section>:null;
  const lastSearch=receipts.filter(e=>e.event==='discovery').at(-1);
  const lastRead=receipts.filter(e=>e.event==='read').at(-1);
  const recent=receipts.filter((e,i)=>i>=receipts.length-4||e===lastSearch||e===lastRead);
  const earlier=receipts.filter(e=>!recent.includes(e));
  const line=(e:Event,i:number)=>{
    const Icon=e.event==='read'?BookOpen:Search;
    return <li key={i}><Icon size={15} aria-hidden="true"/><span>{e.objective}</span>
      {e.status==='partial'&&<small>{uiText("部分可查")}</small>}</li>;
  };
  return <section className="history-activity" aria-label={uiText("本轮历史查阅")}>
    <strong>{uiText("本轮历史查阅")}</strong>
    <ul>{recent.map(line)}</ul>
    {earlier.length>0&&<details><summary>{uiText("其他查阅记录 ·") + " "}{earlier.length}</summary><ul>{earlier.map(line)}</ul></details>}
    <small>{lastRead?uiText("字数按每次读取单独记录，可能有重复。是否采用旧稿需核对最终答案。"):uiText("本轮还没有读取历史正文的记录。")}</small>
  </section>;
}
