import {useEffect,useState} from 'react';
import {FolderOpen,Paperclip,X} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {failure} from '../api/projectWork';
import type {Session} from '../api/reportSessions';

export type Doc={document_id:string;name:string;digest?:string};
type Result={items:(Doc&{access_status:string;version_info?:{sequence:number}})[];next_offset:number|null};
export function fromOriginal(s:Session,project:string){
  const docs:Doc[]=[],missing:string[]=[];
  for(const f of s.attachments||[]){
    const o=f.project_origin;
    if(o?.project_id===project&&o.document_id&&f.access_status==='active'&&/^[a-f0-9]{64}$/.test(o.raw_body_sha256)&&
        (f.digest||f.sha256)===o.raw_body_sha256){
      docs.push({document_id:o.document_id,name:f.name,digest:o.raw_body_sha256});
    }else missing.push(f.name);
  }
  return {docs,missing};
}

export function DocumentChoices({project,docs,change,single=false}:{project:string;docs:Doc[];change:(value:Doc[])=>void;single?:boolean}){
  const [query,search]=useState(''),[offset,page]=useState(0),[data,set]=useState<Result>(),[error,warn]=useState('');
  useEffect(()=>{
    let live=true;warn('');set(undefined);
    const timer=setTimeout(()=>void assetRequest<Result>('projects/'+encodeURIComponent(project)+'/documents?'+new URLSearchParams({query,offset:String(offset),limit:'30'}))
      .then(v=>{if(live)set(v);}).catch(e=>{if(live)warn(failure(e));}),150);
    return ()=>{live=false;clearTimeout(timer);};
  },[project,query,offset]);
  return <div className="pl-docs">
    <input type="search" placeholder="按文件名查找" aria-label="查找项目资料" value={query} onChange={e=>{search(e.target.value);page(0);}}/>
    {error?<p role="alert">{error}</p>:!data?'正在读取…':!data.items.length?'没有匹配的项目资料。':data.items.map(d=>{
      if(single)return <button type="button" key={d.document_id} disabled={d.access_status!=='active'} onClick={()=>change([d])}>打开 {d.name}{d.version_info&&' · v'+d.version_info.sequence}{d.access_status!=='active'&&' · 不可用'}</button>;
      const checked=docs.some(old=>old.document_id===d.document_id);
      return <label key={d.document_id}><input type="checkbox" checked={checked} disabled={!checked&&d.access_status!=='active'}
        onChange={()=>change(checked?docs.filter(old=>old.document_id!==d.document_id):[...docs,d])}/>{d.name}
        {d.version_info&&' · v'+d.version_info.sequence}{d.access_status!=='active'&&' · 不可用'}</label>;
    })}
    {(offset>0||data?.next_offset!=null)&&<div><button disabled={!offset} onClick={()=>page(offset-30)}>上一页</button>
      <button disabled={data?.next_offset==null} onClick={()=>page(data!.next_offset!)}>下一页</button></div>}
  </div>;
}

export function LaunchMaterials({project,research,docs,files,change,add}:{
  project:string;research:boolean;docs:Doc[];files:File[];change:(value:Doc[])=>void;add:(value:File[])=>void;
}){
  const [pick,show]=useState(false);
  return <>
    <div className="pl-materials">
      <label className="pl-upload"><Paperclip size={16}/>添加附件<input type="file" multiple aria-label="添加附件"
        accept={research?'.pdf,.docx,.md,.txt,.csv,.html,.htm,.png,.jpg,.jpeg,.webp':'.pdf,.docx,.md,.txt,.html,.htm'}
        onChange={e=>{add([...files,...Array.from(e.target.files||[])]);e.target.value='';}}/></label>
      {research&&project&&<button type="button" aria-expanded={pick} onClick={()=>show(!pick)}><FolderOpen size={16}/>选项目资料</button>}
      {files.map((f,i)=><button key={i} aria-label={'移除 '+f.name} onClick={()=>add(files.filter((_,j)=>j!==i))}>{f.name}<X size={13}/></button>)}
      {research&&docs.map(d=><button key={d.document_id} aria-label={'移除 '+d.name}
        onClick={()=>change(docs.filter(v=>v!==d))}>{d.name}<X size={13}/></button>)}
    </div>
    {pick&&research&&<DocumentChoices project={project} docs={docs} change={change}/>}
  </>;
}
