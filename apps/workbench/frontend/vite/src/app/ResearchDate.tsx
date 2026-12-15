import { uiText } from '../i18n/locale';
import type {ResearchConfiguration} from '../api/reportSessions';

export function validDay(day:string){
  const d=new Date(day+'T00:00:00Z');
  return Number.isFinite(+d)&&d.toISOString().slice(0,10)===day;
}
// Only suggest an explicit information boundary. A reporting period alone is not a cutoff.
export function requestedDay(question:string){
  const m=/(?:截至|截止(?:日|到)?|as\s+of)\s*(?:为|至|on|[:：])?\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?!\d)/i.exec(question);
  const day=m?[m[1],m[2].padStart(2,'0'),m[3].padStart(2,'0')].join('-'):'';
  return validDay(day)?day:'';
}
type Choice={day:string;ack:string};
export const emptyDate:Choice={day:'',ack:''};
export function dateCheck(config:ResearchConfiguration|null,question:string,choice:Choice){
  const today=config?.research_today||'',enabled=!!config?.supports_research_as_of&&validDay(today);
  const day=choice.day||today,hint=requestedDay(question),key=hint+'|'+day;
  const conflict=enabled&&!!hint&&hint!==day;
  return {today,enabled,day,hint,key,conflict,blocked:enabled&&(!validDay(day)||day>today||conflict&&choice.ack!==key)};
}
export function ResearchDate({config,question,value,change,disabled}:{
  config:ResearchConfiguration|null;question:string;value:Choice;change:(next:Choice)=>void;disabled:boolean;
}){
  const {today,enabled,day,hint,key,conflict}=dateCheck(config,question,value);
  if(!enabled)return null;
  return <div className="launch-date">
    <label>{uiText("研究资料截止日") + " "}<input type="date" max={today} aria-label={uiText("研究资料截止日")} value={day} disabled={disabled}
      onChange={e=>change({day:e.target.value,ack:''})}/></label>
    <small>UTC · {day===today?uiText("今天截至创建时"):uiText("历史日期截至当日结束")}{uiText("。仅支持日期筛选的工具按此取材，请核对手选资料的披露时间。")}</small>
    {day>today&&<p role="alert">{uiText("截止日不能晚于") + " "}{today}。</p>}
    {conflict&&<div className="launch-warning" role="alert">{uiText("题目写的是") + " "}{hint}{uiText("，与设置不同。")}{hint<=today&&<button type="button" disabled={disabled} onClick={()=>change({day:hint,ack:''})}>{uiText("按题目改为") + " "}{hint}</button>}
      <label><input type="checkbox" checked={value.ack===key} disabled={disabled} onChange={e=>change({day,ack:e.target.checked?key:''})}/>{uiText("确认使用") + " "}{day}</label>
    </div>}
  </div>;
}
