import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {failure} from '../api/projectWork';
import {readPage,useDirectoryDenial,type DirectoryPage} from './projectReads';

// Only display results for this exact selection and current authorized directory.
// Superseded responses cannot repopulate a different project or search.
export function usePage(project:string,base:DirectoryPage|undefined,params?:Record<string,string>){
  const deny=useDirectoryDenial(project);
  const key=JSON.stringify(params||null);
  const [state,set]=useState<{base:DirectoryPage;key:string;data?:DirectoryPage;error?:string}>();
  useEffect(()=>{
    if(!base?.view||key==='null'){set(undefined);return;}
    let current=true;
    const args=JSON.parse(key);
    const timer=window.setTimeout(()=>void readPage(project,args).then(data=>{
      if(!data.view)throw Error(uiText("目录版本已变化，请重新读取。"));
      if(current)set({base,key,data});
    }).catch(e=>{if(!current)return;if([401,403,503].includes(e?.status)||(e?.status===404&&args.view!=='thread'))deny(failure(e));else set({base,key,error:failure(e)});}),args.query?180:0);
    return ()=>{current=false;window.clearTimeout(timer);};
  },[project,base,key,deny]);
  const result=state?.base===base&&state?.key===key?state:undefined;
  return {data:result?.data,error:result?.error,pending:!!base?.view&&!!params&&!result};
}

export function useThreadRow(project:string,base:DirectoryPage|undefined,id:string){
  const page=usePage(project,base,id?{view:'thread',thread_id:id}:undefined);
  const record=(base?.view?page.data:base)?.records.find(r=>r.thread_id===id);
  return {...page,record};
}
