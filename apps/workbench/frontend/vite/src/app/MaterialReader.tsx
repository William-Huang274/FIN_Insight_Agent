import { uiText } from '../i18n/locale';
import {OriginalPage} from './OriginalPage'
import {createPortal} from 'react-dom';
import {useEffect,useRef,useState} from 'react';
import {sourceUrl} from './sourceUrl';
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from 'remark-gfm';
import {X,ExternalLink} from 'lucide-react';

type RecordItem={record_index:number;title:string;url?:string;publisher?:string;published_at?:string;created_at?:string;updated_at?:string;summary:string;body:string;body_available:boolean;record_kind:string;metrics:Record<string,unknown>};
type Presentation={kind:string;items?:RecordItem[];total?:number;next_offset?:number;notice?:string};
type SourceRef={expected_digest?:string;expected_passage?:string;read_passage_id?:string;read_offset?:number;id:string;title:string;url:string;category:string;published_at:string|null;captured_at?:string;publisher_names?:string[];metadata:{original_filing_url?:string;[key:string]:unknown}};
const metricNames:Record<string,string>={stargazers_count:'Stars',forks_count:'Forks',downloads:uiText("下载次数"),likes:uiText("喜欢"),comments:uiText("评论数"),state:uiText("状态"),language:uiText("语言")};
function TextBody({text}:{text:string}){
  try{
    const parsed=JSON.parse(text);
    if(parsed&&typeof parsed==='object')return <dl className="cw-structured-record">{Object.entries(parsed).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{typeof v==='object'?JSON.stringify(v,null,2):String(v??'未提供')}</dd></div>)}</dl>;
  }catch{/* Archived prose is rendered as Markdown, never executable HTML. */}
  return <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>;
}
export default function MaterialReader({source,onClose,label,inline=false,onPage,highlight=''}:{source:SourceRef;onClose:()=>void;label:(x:string)=>string;inline?:boolean;onPage?:(offset:number)=>void;highlight?:string}){
  const [offset,setOffset]=useState(source.read_offset||0),[view,setView]=useState<Presentation|null>(null),[parts,setParts]=useState<{body:string;id:string;locator:string;context?:string}[]>([]),[total,setTotal]=useState(0),[error,setError]=useState('');
  const [original,showOriginal]=useState(inline&&!source.expected_digest&&!source.read_offset&&!source.read_passage_id&&!highlight);
  const reader=useRef<HTMLElement>(null);
  useEffect(()=>{if(inline)return;const previous=document.activeElement as HTMLElement|null;reader.current?.focus();const listener=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.stopImmediatePropagation();onClose();}if(e.key==='Tab'){const items=reader.current?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href]');if(!items?.length)return;const first=items[0],last=items[items.length-1];if(e.shiftKey&&(document.activeElement===first||document.activeElement===reader.current)){e.preventDefault();last.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}}};window.addEventListener('keydown',listener,true);return()=>{window.removeEventListener('keydown',listener,true);previous?.focus();};},[onClose,inline]);
  useEffect(()=>{const controller=new AbortController();setError('');setView(null);setParts([]);
    const base='/api/v1/data-library/research-sources/'+encodeURIComponent(source.id);
    const read=async()=>{
      const response=await fetch(`${base}/presentation?offset=${offset}&limit=20`,{signal:controller.signal});if(!response.ok)throw new Error(uiText("材料结构解析失败，原始记录仍保留，请检查解析记录。"));const presentation=await response.json() as Presentation;
      if(presentation.kind==='directory'&&!source.read_passage_id){setView(presentation);setTotal(presentation.total||0);return;}
      const anchor=source.read_passage_id&&offset===(source.read_offset||0)?`&passage_id=${encodeURIComponent(source.read_passage_id)}`:"";
      const r=await fetch(`${base}?offset=${offset}&limit=3${anchor}`,{signal:controller.signal});if(!r.ok)throw new Error(uiText("材料读取失败"));const result=await r.json();
      if(source.expected_digest&&(result.source?.id!==source.id||result.source?.digest!==source.expected_digest))throw new Error(uiText("文件版本已变化，请返回报告核对当时保存的摘录。"));
      if(inline&&source.read_passage_id&&(result.items?.[0]?.id!==source.read_passage_id||result.offset!==offset))throw new Error(uiText("原文位置已变化，请清除查找后重新定位。"));
      if(source.expected_passage&&result.items?.[0]?.digest!==source.expected_passage)throw new Error(uiText("所引段落与保存的版本不一致，请返回报告查看摘录。"));
      setParts(result.items||[]);setTotal(result.total||0);setView({...presentation,kind:'body'});
    };void read().catch(e=>{if(e.name!=='AbortError')setError(e.message);});return()=>controller.abort();
  },[source.id,source.expected_digest,source.expected_passage,source.read_passage_id,source.read_offset,offset,inline]);
  const directory=view?.kind==='directory',size=directory?20:3;
  useEffect(()=>{
    if(!inline||!reader.current)return;
    const body=reader.current.querySelector<HTMLElement>('.cw-reader-body');
    if(!body)return;
    body.scrollTop=0;
    if(!highlight||!('highlights' in CSS))return;
    const walker=document.createTreeWalker(body,NodeFilter.SHOW_TEXT);
    const ranges:Range[]=[];
    const needle=highlight.toLowerCase();
    for(let node=walker.nextNode();node;node=walker.nextNode()){
      const text=(node.textContent||'').toLowerCase();
      for(let i=text.indexOf(needle);i>=0;i=text.indexOf(needle,i+needle.length)){
        if(i+needle.length>(node.textContent||'').length)break;
        const range=new Range();range.setStart(node,i);range.setEnd(node,i+needle.length);ranges.push(range);
      }
    }
    CSS.highlights.set('fin-match',new Highlight(...ranges));
    if(ranges[0])body.scrollTop+=ranges[0].getBoundingClientRect().top-body.getBoundingClientRect().top-Math.min(175,body.clientHeight*.33);
    return ()=>{CSS.highlights.delete('fin-match');};
  },[inline,highlight,parts,view]);
  const go=(n:number)=>{if(onPage)onPage(n);else setOffset(n);};
  const content=<section ref={reader} tabIndex={-1} className="cw-reader" role={inline?'region':'dialog'} aria-modal={inline?undefined:true} aria-label={uiText("材料原文")} onClick={e=>e.stopPropagation()}>
    <header><div><small>{label(source.category)} · {source.published_at?uiText("发布于 {0}", source.published_at):uiText("原件未确认发布日期")}{source.captured_at&&(" " + uiText("· 抓取于 {0}", source.captured_at.slice(0,10)))}</small><h2>{source.title||uiText("未命名材料")}</h2>{sourceUrl(source.metadata.original_filing_url||source.url)&&<a href={sourceUrl(source.metadata.original_filing_url||source.url)} target="_blank" rel="noopener noreferrer">{uiText("打开来源") + " "}<ExternalLink size={12}/></a>}</div>{!inline&&<button aria-label={uiText("关闭原文")} onClick={onClose}><X size={20}/></button>}</header>
    {inline&&<nav><button aria-pressed={original} onClick={()=>showOriginal(true)}>{uiText("原件版式")}</button><button aria-pressed={!original} onClick={()=>showOriginal(false)}>{uiText("检索摘录")}</button></nav>}
    {original?<OriginalPage url={'/api/v1/data-library/research-sources/'+encodeURIComponent(source.id)+'/original'} onMissing={()=>showOriginal(false)}/>:<><div className="cw-reader-body">{error&&<p role="alert">{error}</p>}{!view&&!error&&<p>{uiText("正在读取…")}</p>}
      {directory&&<><p className="cw-caption">{view.notice}</p>{view.items?.map(r=><article className="cw-record-card" key={r.record_index}><h3><a href={r.url} target="_blank" rel="noopener noreferrer">{r.title}</a></h3><p className="cw-record-meta">{r.publisher&&`${r.publisher} · `}{r.published_at?uiText("发布 {0}", r.published_at):r.created_at?uiText("创建 {0}", r.created_at.slice(0,10)):uiText("发布日期未提供")}{r.updated_at&&(" " + uiText("· 更新 {0}", r.updated_at.slice(0,10)))}</p>{r.summary&&<p>{r.summary}</p>}{r.body?<TextBody text={r.body}/>:r.record_kind==='news_discovery'&&<p className="cw-caption">{uiText("目前仅保存标题和来源链接，尚未获取新闻正文。")}</p>}<div className="cw-record-metrics">{Object.entries(r.metrics).map(([k,v])=><span key={k}>{metricNames[k]||k}：{String(v)}</span>)}</div></article>)}</>}
      {!directory&&parts.map(part=><article className="cw-reader-fragment" key={part.id}><small>{part.locator}</small>{part.context&&<details className="cw-fragment-context" open><summary>{uiText("章节与表头上下文")}</summary><TextBody text={part.context}/></details>}<TextBody text={part.body}/></article>)}
    </div><footer><button disabled={!offset||!view} onClick={()=>go(Math.max(0,offset-size))}>{uiText("上一组")}</button><span>{directory?uiText("目录条目"):uiText("原文片段")} {total?offset+1:0}–{Math.min(offset+size,total)} / {total}</span><button disabled={!view||offset+size>=total} onClick={()=>go(offset+size)}>{uiText("下一组")}</button></footer></>}
  </section>;
  if(inline)return content;
  return createPortal(<div className="cw-reader-backdrop" role="presentation" onClick={onClose}>{content}</div>,document.querySelector('.fa-workspace')||document.body);
}
