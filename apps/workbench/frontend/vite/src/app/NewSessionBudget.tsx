import { uiText } from '../i18n/locale';
import {useState} from 'react';
import type {PersonalBudget, ResearchConfiguration} from '../api/reportSessions';

export function useNewSessionBudget(initial:PersonalBudget|undefined, purpose:'conversation'|'research'){
  const [latest,setLatest]=useState<PersonalBudget>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const budget=latest||initial;
  async function refresh(){
    setBusy(true);setError('');
    try{
      const response=await fetch('/api/v1/personal-research-key',{cache:'no-store'});
      if(!response.ok)throw Error();
      const value=(await response.json() as Pick<ResearchConfiguration,'personal_budget'>).personal_budget?.[purpose];
      if(!value)throw Error();
      setLatest(value);
    }catch{setError(uiText("暂时无法更新，仍显示上次核对结果。"));}
    finally{setBusy(false);}
  }
  const blocked=budget?.status==='unbound'||budget?.status==='insufficient';
  return {blocked,notice:<NewSessionBudget {...{budget,busy,error,refresh}}/>};
}

function NewSessionBudget({budget,busy,error,refresh}:{budget?:PersonalBudget;busy:boolean;error:string;refresh:()=>void}){
  if(!budget || budget.status==='unmetered') return null;
  const ready=budget.status==='available';
  return <div className="session-budget" data-ready={ready} role="status">
    <strong>{ready?uiText("新任务有可用额度"):uiText("新任务额度提醒")}</strong> {budget.message}
    <button type="button" disabled={busy} onClick={refresh}>{busy?uiText("正在核对…"):uiText("重新核对额度")}</button>
    {error&&<span>{error}</span>}
  </div>;
}
