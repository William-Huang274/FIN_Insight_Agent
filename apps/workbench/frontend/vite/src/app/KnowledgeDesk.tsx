import { uiText } from '../i18n/locale';
import {Children,useEffect,useImperativeHandle,useRef,useState,type ReactNode,type Ref} from 'react';
import {useSearchParams} from 'react-router';
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from 'remark-gfm';
import {ArrowLeft,ArrowRight,BookOpen,Columns2,FileSearch,Search,X} from 'lucide-react';
import {name as categoryName,type Source} from './CompanyWorkspace';
import MaterialReader from './MaterialReader';
import {useWorkspaceProjects} from './workspaceProjects';
import {research,useResource} from './market';
import './knowledge.css';

type Company={entity_id:string;name:string;ticker:string;source_count:number};
type Card=Company&{sources:Source[]};
type Update=(values:Record<string,string>,replace?:boolean)=>void;
const enc=encodeURIComponent;
const num=(v:string|null)=>Math.max(0,Math.floor(Number(v)||0));
const companyUrl='/api/v1/data-library/companies';
const clearPosition={at:'',term:'',hit:'',matchPage:'',passage:''};
const clearDoc={...clearPosition,doc:'',reading:''};
const info=(s:Source)=>s.display_title||s.title||'未命名资料';
const yearReport=(s:Source)=>/10-K|年报/.test(s.title);
const title=(s:Source)=>s.material_group_label||categoryName(s.category);

function Citation({token}:{token:string}){
  const [open,setOpen]=useState(false);
  return <><button className="kb-citation" type="button" aria-expanded={open} title={token} onClick={()=>setOpen(!open)}>
    {token.startsWith('[CALC::')?uiText("计算"):uiText("出处")} · {token.slice(-6,-1)}</button>{open&&<code className="kb-original">{token}</code>}</>;
}

function reportText(children:ReactNode,find:(term:string)=>void){
  return Children.map(children,child=>typeof child!=='string'?child:
    child.split(/(\[(?:PASSAGE|CALC)::[^\]\n]+\]|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b)/g).map((part,index)=>
      index%2===0?part:part.startsWith('[')?<Citation key={index} token={part}/>:
        <button key={index} type="button" className="kb-amount" title={(uiText("在当前原文中查找") + " ")+part} onClick={()=>find(part)}>{part}</button>));
}

function Comparison({update,find}:{update:Update;find:(term:string)=>void}){
  const [params]=useSearchParams(),projects=useWorkspaceProjects();
  const id=params.get('compare')||'',file=params.get('file')||'',offset=num(params.get('filePage'));
  const base=id?'/api/v1/projects/'+enc(id)+'/documents':'';
  const list=useResource<{items:{document_id:string;name:string;access_status:string}[];next_offset:number|null}>(base?base+'?offset='+offset:'');
  const detail=useResource<{name:string;digest:string;sections:{heading?:string;text:string}[]}>(base&&file?base+'/'+enc(file):'');
  return <section className="kb-comparison">
    <header><strong>{uiText("项目文件对读")}</strong><button aria-label={uiText("退出对读")} onClick={()=>update({split:'',compare:'',file:'',filePage:''})}><X size={17}/></button></header>
    <select aria-label={uiText("对读项目")} value={id} onChange={e=>update({compare:e.target.value,file:'',filePage:''})}>
      <option value="">{uiText("选择个人项目")}</option>{projects.index.projects.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
    {id&&<select aria-label={uiText("对读文件")} value={file} onChange={e=>update({file:e.target.value})}>
      <option value="">{uiText("选择项目文件")}</option>{list.data?.items.filter(d=>d.access_status==='active').map(d=><option key={d.document_id} value={d.document_id}>{d.name}</option>)}
    </select>}
    {(offset>0||list.data?.next_offset!=null)&&<div><button disabled={!offset} onClick={()=>update({filePage:String(Math.max(0,offset-50)),file:''})}>{uiText("上一页文件")}</button>
      <button disabled={list.data?.next_offset==null} onClick={()=>update({filePage:String(list.data!.next_offset),file:''})}>{uiText("下一页文件")}</button></div>}
    {(list.error||detail.error||projects.error)&&<p role="alert">{uiText("无法读取项目或文件，请检查当前账号的访问权限。")}</p>}
    {detail.busy&&<p>{uiText("正在读取项目文件…")}</p>}
    {!file&&<p className="kb-hint">{uiText("选一份报告或底稿，与右侧公开原文对照。这里只展示当前账号有权读取的个人项目文件。两份材料的引用关系需要自行核对。")}</p>}
    {detail.data&&<article key={file} className="kb-paper"><small>{uiText("项目文件 ·") + " "}{detail.data.name}</small>
      <p className="kb-tip">{uiText("点击带下划线的数字，在当前原文中查找。点击出处或计算可展开原编号。相同数字仍需核对科目、单位和期间。")}</p>
      {detail.data.sections.map((s,i)=><ReactMarkdown key={i} remarkPlugins={[remarkGfm]} components={{
        p:({children})=><p>{reportText(children,find)}</p>,li:({children})=><li>{reportText(children,find)}</li>,
        td:({children})=><td>{reportText(children,find)}</td>,strong:({children})=><strong>{reportText(children,find)}</strong>,img:()=>null}}>{s.text}</ReactMarkdown>)}
    </article>}
  </section>;
}

type FindHandle={search:(text:string)=>void};
function FindPassage({source,update,ref}:{source:Source;update:Update;ref:Ref<FindHandle>}){
  const [params]=useSearchParams();
  const term=params.get('term')||'',hit=num(params.get('hit')),page=num(params.get('matchPage'));
  const [input,setInput]=useState(term),[pending,setPending]=useState<{term:string;page:number;last?:boolean}|null>(null);
  useEffect(()=>setInput(term),[term]);
  const result=useResource<{items:{id:string;pos:number}[];next_offset:number|null}>(term?
    '/api/v1/data-library/research-sources/'+enc(source.id)+'/matches?'+new URLSearchParams({query:term,offset:String(page)}):'');
  function move(index:number){
    const anchor=result.data?.items[index];
    if(anchor)update({hit:String(index),at:String(anchor.pos),passage:anchor.id},true);
  }
  useEffect(()=>{
    // Router transitions can commit after local state. Only move in the requested result set.
    if(!pending||pending.term!==term||pending.page!==page||result.busy)return;
    if(result.data?.items.length)move(pending.last?result.data.items.length-1:0);
    setPending(null);
  },[pending,term,page,result.data,result.busy]);
  const count=result.data?.items.length||0;
  function switchPage(next:number){update({matchPage:String(next),hit:'',passage:''});setPending({term,page:next,last:next<page});}
  function search(text:string){
    setInput(text);
    update({...clearPosition,term:text.trim()});
    setPending({term:text.trim(),page:0});
  }
  useImperativeHandle(ref,()=>({search}));
  return <form className="kb-find" onSubmit={e=>{e.preventDefault();search(input);}}>
    <label><Search size={15}/><input aria-label={uiText("在原文中查找")} maxLength={100} type="search" placeholder={uiText("在原文中查找，如 Intelligent Cloud")} value={input} onChange={e=>setInput(e.target.value)}/></label>
    <button type="submit">{uiText("查找")}</button>
    {term&&<><span role="status">{result.busy?uiText("查找中…"):result.error?uiText("无法检索这份资料"):count?(uiText("第") + " ")+(page+hit+1)+(" " + uiText("处 /") + " ")+(page+count)+(result.data?.next_offset!=null?'+':'')+(" " + uiText("个片段")):uiText("没有匹配片段")}</span>
      <button type="button" aria-label={uiText("上一个匹配片段")} disabled={!count||(!hit&&!page)} onClick={()=>hit?move(hit-1):switchPage(Math.max(0,page-25))}><ArrowLeft size={15}/></button>
      <button type="button" aria-label={uiText("下一个匹配片段")} disabled={!count||(hit+1>=count&&result.data?.next_offset==null)} onClick={()=>hit+1<count?move(hit+1):switchPage(result.data!.next_offset!)}><ArrowRight size={15}/></button>
      <button type="button" aria-label={uiText("清除查找")} onClick={()=>update(clearPosition)}><X size={15}/></button></>}
  </form>;
}

/** A filing can have a verified passage even if it has no company card. */
function PinnedOriginal({params,update}:{params:URLSearchParams;update:Update}){
  const doc=params.get('doc')||'', company=params.get('company')||'';
  const expected=params.get('digest')||'', position=params.get('passage')||'', offset=num(params.get('at'));
  const finder=useRef<FindHandle>(null);
  const meta=useResource<{source?:Source&{digest?:string}}>(doc?'/api/v1/data-library/research-sources/'+enc(doc)+'?limit=1':'');
  const s=meta.data?.source;
  const source=!meta.error&&s?.id===doc&&(!expected||expected===s.digest)?{...s,metadata:s.metadata||{},category:s.category||'公开文件'}:null;
  return <section className="kb-desk kb-pinned" data-reading="true">
    <header className="kb-top"><div><span className="fin-eyebrow">DOCUMENT LIBRARY</span><h2>{uiText("引用原件")}</h2></div>
      <nav><a href={'/workspace/assets?view=library'+(company?'&company='+enc(company):'')}>{uiText("浏览知识库")}</a></nav>
    </header>
    {source?<section className="kb-reader">
      <FindPassage ref={finder} key={doc} source={source} update={update}/>
      <MaterialReader key={[doc,offset,position,expected].join('/')} inline label={categoryName}
        source={{...source,read_offset:offset,read_passage_id:position||undefined,expected_digest:expected,
          expected_passage:position&&position===params.get('citedPassage')?params.get('passageDigest')||undefined:undefined}}
        highlight={params.get('term')||''} onPage={n=>update({...clearPosition,at:String(n)})} onClose={()=>{}}/>
      <small className="kb-id">{uiText("来源编号") + " "}{doc}{position?(" " + uiText("· 片段") + " ")+position:''}</small>
    </section>:meta.busy?<p role="status">{uiText("正在核对引用原件…")}</p>:
      <p role="alert">{uiText("无法确认所引文件的版本或访问权限。请返回报告查看当时保存的摘录。")}</p>}
  </section>;
}

export default function KnowledgeDesk(){
  const [params,setParams]=useSearchParams();
  if(params.get('original')==='1'&&params.get('doc')){
    const update:Update=(values,replace=false)=>setParams(old=>{
      const next=new URLSearchParams(old);
      for(const [key,value] of Object.entries(values))value?next.set(key,value):next.delete(key);
      return next;
    },{replace});
    return <PinnedOriginal params={params} update={update}/>;
  }
  return <CatalogReader/>;
}

function CatalogReader(){
  const [params,setParams]=useSearchParams();
  const find=params.get('find')||'',id=params.get('company')||'',doc=params.get('doc')||'';
  const filter=params.get('filter')||'',group=params.get('group')||'',offset=num(params.get('at'));
  const split=params.get('split')==='1',term=params.get('term')||'',position=params.get('passage')||'';
  const page=num(params.get('companyPage'));
  const finder=useRef<FindHandle>(null);
  const [choosing,setChoosing]=useState(!!find&&!id);
  const update:Update=(values,replace=false)=>setParams(prev=>{
    const next=new URLSearchParams(prev);
    for(const [k,v] of Object.entries(values))v?next.set(k,v):next.delete(k);
    return next;
  },{replace});
  const catalog=useResource<{items:Company[];total:number;next_offset:number|null}>(companyUrl+'?'+new URLSearchParams({query:find,offset:String(page),limit:'50'}));
  const companies=catalog.data?.items||[];
  const initial=companies.find(c=>c.ticker&&c.source_count>0)||companies.find(c=>c.source_count>0);
  const current=id||initial?.entity_id||'';
  const detail=useResource<Card>(current?companyUrl+'/'+enc(current):'');
  const card=detail.data;
  const sources=card?.sources||[];
  const groups=Array.from(new Set(sources.map(title)));
  const visible=sources.filter(s=>(!group||title(s)===group)&&[info(s),s.title,s.category,s.published_at,title(s)].join(' ').toLowerCase().includes(filter.toLowerCase().trim()));
  const source=doc?visible.find(s=>s.id===doc):visible.find(yearReport)||visible[0];
  const list=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const box=list.current,active=box?.querySelector<HTMLElement>('[aria-current="true"]');
    if(!box||!active)return;
    const y=active.getBoundingClientRect().top-box.getBoundingClientRect().top;
    if(y<0||y+active.offsetHeight>box.clientHeight)box.scrollTop+=y-box.clientHeight/3;
  },[source?.id,split,params.get('reading')]);
  function choose(company:string){setChoosing(false);update({...clearDoc,company,filter:'',group:'',find:'',companyPage:''});}
  function pin(values:Record<string,string>,replace=false){update({company:current,doc:source?.id||'',...values},replace);}
  const companyQuery='&company='+enc(current);
  const project=params.get('project');
  const catalogPath=project?'/workspace/projects?'+new URLSearchParams({project,view:'library',layout:'catalog'}):'/workspace/assets?view=library&layout=catalog';
  const question=source&&card?'请先在知识库中按资料编号读取《'+source.title+'》，再分析与 '+card.name+' 有关的重要披露，列明期间、单位和原文出处。主体编号 '+card.entity_id+'，资料编号 '+source.id+
    (source.published_at?'，发布于 '+source.published_at:'')+(position?'，片段 '+position:'')+(term?'，重点核对 “'+term+'”':'')+'。':'';
  return <section className="kb-desk" data-reading={params.get('reading')==='1'||split} data-split={split}>
    <header className="kb-top"><div><span className="fin-eyebrow">DOCUMENT LIBRARY</span><h2>{uiText("公开原文")}</h2></div>
      <nav>{!project&&<a href={catalogPath+companyQuery}>{uiText("分类浏览")}</a>}
        <a href={'/workspace/assets?view=companies'+companyQuery}>{uiText("公司与机构")}</a>{!project&&<a href={'/workspace/assets?view=financial-data'+companyQuery}>{uiText("财务数据")}</a>}</nav>
    </header>
    <div className="kb-tools">
      <button className="kb-company" aria-expanded={choosing} onClick={()=>setChoosing(v=>!v)}><Search size={16}/>{card?.name||uiText("选择公司或机构")} {card?.ticker} <small>{uiText("切换")}{catalog.data&&' · '+catalog.data.total+(" " + uiText("个匹配主体"))}</small></button>
      {card&&<span>{sources.length}{" " + uiText("份资料")}</span>}
      <button aria-pressed={split} disabled={!source} onClick={()=>pin({split:split?'':'1',reading:'1'})}><Columns2 size={16}/>{split?uiText("返回目录"):uiText("与项目文件对读")}</button>
      {source&&<a href={'/workspace/assistant?'+new URLSearchParams({question})}>{uiText("在通用对话中提问")}</a>}
      {source&&<a className="fin-primary" href={research(question)}><FileSearch size={16}/>{uiText("带入研究问题")}</a>}
    </div>
    {choosing&&<section className="kb-picker"><input autoFocus type="search" aria-label={uiText("查找公司或机构")} placeholder={uiText("输入名称或证券代码")} value={find} onChange={e=>update({company:current,find:e.target.value,companyPage:''},true)}/>
      <div>{companies.map(c=><button key={c.entity_id} onClick={()=>choose(c.entity_id)}>{c.name} {c.ticker}<small>{c.source_count}{" " + uiText("份")}</small></button>)}</div>
      <footer><button disabled={!page} onClick={()=>update({companyPage:String(Math.max(0,page-50))})}>{uiText("上一页")}</button>
        <span>{catalog.busy?uiText("查询中…"):(catalog.data?.total||0)+(" " + uiText("个结果"))}</span>
        <button disabled={catalog.data?.next_offset==null} onClick={()=>update({companyPage:String(catalog.data!.next_offset)})}>{uiText("下一页")}</button></footer>
    </section>}
    {(detail.error||catalog.error)&&<p role="alert">{uiText("暂时无法读取公开资料，请重新选择公司或检查资料库连接。")}</p>}
    <div className="kb-columns">
      {split?(source?<Comparison update={pin} find={text=>finder.current?.search(text)}/>:<aside className="kb-list"><button onClick={()=>update({split:'',reading:''})}>{uiText("返回目录")}</button>{detail.busy?uiText("正在读取原文…"):uiText("请重新选择资料。")}</aside>):<aside className="kb-list">
        <input type="search" aria-label={uiText("筛选资料标题")} placeholder={uiText("搜索标题、年份或披露类型")} value={filter} onChange={e=>update({...clearDoc,company:current,filter:e.target.value},true)}/>
        <select aria-label={uiText("资料类别")} value={group} onChange={e=>update({...clearDoc,company:current,group:e.target.value})}><option value="">{uiText("全部类型 ·") + " "}{sources.length}</option>
          {groups.map(g=><option key={g} value={g}>{g} · {sources.filter(s=>title(s)===g).length}</option>)}</select>
        <div className="kb-items" ref={list}>{visible.map(s=><button key={s.id} aria-current={s===source?'true':undefined} onClick={()=>pin({...clearPosition,doc:s.id,reading:'1'})}>
          <small>{title(s)}　{s.published_at?.slice(0,10)||uiText("日期未确认")}</small><strong>{info(s)}</strong>
        </button>)}
        {!visible.length&&<p>{detail.busy||catalog.busy?uiText("正在读取目录…"):uiText("没有匹配资料，请调整筛选或切换主体。")}</p>}</div>
      </aside>}
      <section className="kb-reader">
        {!split&&<button className="kb-return" onClick={()=>pin({reading:''})}><ArrowLeft size={15}/>{uiText("资料目录")}</button>}
        {source?<><FindPassage ref={finder} key={source.id} source={source} update={pin}/>
          <MaterialReader key={source.id+':'+offset+':'+position} source={{...source,read_offset:offset,read_passage_id:position||undefined}} label={categoryName} inline highlight={term}
            onPage={n=>pin({at:String(n),term:'',passage:'',hit:'',matchPage:''})} onClose={()=>{}}/>
          <small className="kb-id">{uiText("来源编号") + " "}{source.id}{position?(" " + uiText("· 片段") + " ")+position:''}</small></>:
          <p className="kb-hint"><BookOpen size={18}/> {catalog.busy||detail.busy?uiText("正在读取公开资料。首次打开需要校验资料版本。"):doc?uiText("当前目录中未找到这份资料，请从列表重新选择。"):uiText("从目录选择一份资料阅读原文。")}</p>}
      </section>
    </div>
  </section>;
}
