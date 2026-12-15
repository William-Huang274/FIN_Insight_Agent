import { uiText } from '../i18n/locale';
import {failed,type Activity} from './researchActivity';

const filters={all:uiText("全部"),tools:uiText("工具调用"),notes:uiText("阶段与交付"),issues:uiText("异常")};
export type ActivityFilter=keyof typeof filters;
export function showsActivity(row:Activity,filter:ActivityFilter){
  const e=row.last;
  switch(filter){
    case 'tools':return e.kind==='tool';
    case 'notes':return e.kind==='stage'||e.kind==='task';
    case 'issues':return failed(e)||['partial','interrupted','cancelled'].includes(e.status||'');
    default:return true;
  }
}

export function ActivityFilters({rows,value,change,linked,selectLinked}:{rows:Activity[];value?:ActivityFilter;change:(f:ActivityFilter)=>void;linked:number;selectLinked:()=>void}){
  return <nav className="trail-filters" aria-label={uiText("筛选运行动态")}>
    {linked>0&&<button aria-pressed={value===undefined} onClick={selectLinked}>{uiText("有查阅记录") + " "}<small>{linked}</small></button>}
    {(Object.keys(filters) as ActivityFilter[]).map(k=><button key={k} aria-pressed={value===k} onClick={()=>change(k)}>
      {filters[k]} <small>{rows.filter(r=>showsActivity(r,k)).length}</small>
    </button>)}
  </nav>;
}
