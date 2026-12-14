import {createContext,useContext,useEffect,useState,type ReactNode} from 'react';
import {emptyDate} from './ResearchDate';
import type {ModelDraft} from './SponsoredModels';
import {defaultExecution,type ExecutionOptions,type Sponsorship} from '../api/reportSessions';

type Materials={project_id:string;project_name:string;documents:{document_id:string;name:string}[];sec_version?:string};
function useForm() {
  const [question,setQuestion]=useState('');
  const [files,setFiles]=useState<File[]>([]);
  const [materials,setMaterials]=useState<Materials|null>(null);
  const [assistant,setAssistant]=useState('');
  const [execution,setExecution]=useState<ExecutionOptions>(defaultExecution);
  const [effort,setEffort]=useState('default');
  const [modelDraft,setModelDraft]=useState<ModelDraft>(()=>new Map());
  const [fundingChoice,setFundingChoice]=useState<Sponsorship>();
  const [excludeHistory,setExcludeHistory]=useState(false);
  const [workProject,setWorkProject]=useState<string>();
  const [submitting,setSubmitting]=useState(false);
  const [date,setDate]=useState(emptyDate);
  // Scoped to the signed-in workspace, like the global research draft. Never persist file handles or questions on disk.
  const [buffers,setBuffers]=useState<Map<string,unknown>>(()=>new Map());
  return {buffers,setBuffers,date,setDate,effort,setEffort,modelDraft,setModelDraft,workProject,setWorkProject,question,setQuestion,files,setFiles,materials,setMaterials,assistant,setAssistant,execution,setExecution,fundingChoice,setFundingChoice,excludeHistory,setExcludeHistory,submitting,setSubmitting};
}
// Keep drafts in this tab, keyed above by the last verified owner.
const Form=createContext<ReturnType<typeof useForm>|null>(null);
export function ResearchDraftProvider({children}:{children:ReactNode}){
  const form=useForm();
  const dirty=!!(form.question.trim()||form.files.length||Array.from(form.buffers).some(([key,v])=>{
    if(key.startsWith('chat-text:'))return typeof v==='string'&&!!v.trim();
    if(key.startsWith('chat-files:'))return Array.isArray(v)&&v.length>0;
    if(!key.startsWith('compose:'))return false;
    const draft=v as {question?:string;files?:File[]};
    return !!(draft.question?.trim()||draft.files?.length);
  }));
  useEffect(()=>{
    if(!dirty)return;
    const warn=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true;};
    window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[dirty]);
  return <Form.Provider value={form}>{children}</Form.Provider>;
}
export function useResearchDraft(){
  const value=useContext(Form);
  if(!value)throw Error('Missing research draft provider');
  return value;
}

export function useBuffer<T>(key:string,initial:()=>T){
  const {buffers,setBuffers}=useResearchDraft();
  const [fallback]=useState(initial);
  const value=buffers.has(key)?buffers.get(key) as T:fallback;
  function update(change:T|((old:T)=>T)){
    setBuffers(prev=>{
      const old=prev.has(key)?prev.get(key) as T:fallback;
      return new Map(prev).set(key,typeof change==='function'?(change as (v:T)=>T)(old):change);
    });
  }
  return [value,update] as const;
}
