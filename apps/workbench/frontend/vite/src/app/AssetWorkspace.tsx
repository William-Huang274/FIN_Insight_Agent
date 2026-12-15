import { uiText } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {ResearchIndex} from './ResearchIndex';
import {useNavigate,useSearchParams} from 'react-router';
import {DataLibrary} from './DataLibrary';
import ProjectAssetWorkspace from './ProjectAssetWorkspace';
import KnowledgeDesk from './KnowledgeDesk';
import CompanyWorkspace from './CompanyWorkspace';
import {ProjectCatalog} from './ProjectCatalog';
import ResourceWorkspace from './ResourceWorkspace';
import './research-session.css';
import './workspace-design.css';
import './asset-workspace.css';

function LibraryStatus(){
  const [state,setState]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    let timer:number|undefined;
    async function check(){
      try{
        const response=await fetch('/api/v1/data-library/status',{signal:controller.signal,cache:'no-store'});
        if(!response.ok)return; // Older deployments still expose the catalogue directly.
        const result=await response.json();
        if(controller.signal.aborted)return;
        setState(result.state);
        if(result.state==='validating')timer=window.setTimeout(check,3000);
      }catch{ /* Each content request reports its own failure. */ }
    }
    void check();
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[]);
  if(state==='validating')return <p role="status">{uiText("正在校验公开资料库。完成后会自动显示内容，期间可以切换到其他页面。")}</p>;
  if(state==='invalid'||state==='unavailable')return <p role="alert">{state==='invalid'?uiText("公开资料库未通过版本校验。"):uiText("公开资料库暂不可用。")}{uiText("请检查部署的资料版本。")}</p>;
  return null;
}

export default function AssetWorkspace(){
  const go=useNavigate();
  const [params,setParams]=useSearchParams();
  const view=params.get('view')||(params.has('project')?'project':'files');
  const navigate=(next:string)=>setParams(current=>{current.set('view',next);return current;});
  const publicView=['companies','institutions','policy','company-data','financial-data','library'].includes(view);
  return <ResourceWorkspace>{view==='reports'?<ResearchIndex reports/>:view==='files'?<ProjectCatalog/>:view==='project'?<ProjectAssetWorkspace/>:publicView&&!params.has('source')&&!params.has('metric')?<>
    <LibraryStatus/>
    {params.has('scope')&&<p className="pw-muted">{uiText("这里展示部署级公开资料。项目筛选保留在文件资料页，尚未对公开知识库或数据库应用项目关联过滤。")}</p>}
    {view==='library'&&params.get('layout')!=='catalog'?<KnowledgeDesk/>:<CompanyWorkspace key={view+params.get("company")} area={['institutions','policy'].includes(view)?view:'companies'} database={['company-data','financial-data'].includes(view)} materials={view==='library'}/>}
  </>:<DataLibrary key={view} page={['financial-data','financial-history'].includes(view)?'financial-data':'library'} navigate={navigate} onSupplement={question=>go(`/workspace/session?view=new&question=${encodeURIComponent(question)}`)}/>}</ResourceWorkspace>;
}
