import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {assetRequest} from '../api/assetWorkspace';
import type {PersonalBudget} from '../api/reportSessions';

export function OrganizationFunding({project,draft,execution}:{project:string;draft:string;execution:string}){
  const [revision,setRevision]=useState(0);
  const [budget,setBudget]=useState<PersonalBudget|null>(null);
  useEffect(()=>{
    let alive=true;
    setBudget(null);
    const path='organization-projects/'+encodeURIComponent(project)+'/research-drafts/'+encodeURIComponent(draft)
      +'/funding?'+new URLSearchParams({execution_id:execution});
    assetRequest<PersonalBudget>(path)
      .then(value=>{if(alive)setBudget(value);})
      .catch(()=>{if(alive)setBudget({status:'unavailable',message:'暂时无法核实本次组织额度，请刷新后查看。'});});
    return()=>{alive=false;};
  },[project,draft,execution,revision]);
  if(budget?.status==='unmetered')return null;
  return <div className="session-budget" data-ready={budget?.status==='available'} role="status">
    <strong>{uiText("仅用于这项团队共享研究的额度")}</strong> {budget?.message||uiText("正在核对…")}
    {budget&&<button onClick={()=>setRevision(n=>n+1)}>{uiText("重新核对")}</button>}
    {budget&&budget.status!=='available'&&<p>{uiText("执行编号") + " "}<code>{execution}</code></p>}
  </div>;
}
