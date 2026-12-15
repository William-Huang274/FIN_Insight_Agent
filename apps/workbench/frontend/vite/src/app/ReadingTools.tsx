import { uiText } from '../i18n/locale';
import {useEffect,useLayoutEffect,useRef,useState,type ReactNode} from 'react';
import {BookOpen,ChevronDown,ChevronUp,FileSearch,List,Search,Type,X} from 'lucide-react';
import type {Citation} from '../api/reportSessions';
import {sourceLabel} from './BoundCitationMarkdown';
import './reading.css';

type Options={lookup?:{text:string};children:ReactNode;citations?:Record<string,Citation>;onCitation?:(id:string,c:Citation)=>void;archive?:boolean};
type Section={title:string;node:HTMLElement};
function matches(root:HTMLElement,query:string){
  const ranges:Range[]=[];
  if(!query.trim())return ranges;
  const literal=query.trim().replace(/[.*+?^$()|[\]\\]/g,'\\$&').replace(/\s+/g,'\\s+');
  const pattern=new RegExp(literal,'giu');
  const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  // Search across inline Markdown within one paragraph, never across unrelated cells.
  const groups=new Map<Element,Node[]>();
  for(let n=walk.nextNode();n;n=walk.nextNode()){
    if(!n.textContent||n.parentElement?.closest('button,details:not([open]),[hidden]'))continue;
    const block=n.parentElement?.closest('p,li,h1,h2,h3,h4,h5,h6,td,th,pre,blockquote')||root;
    if(!groups.has(block))groups.set(block,[]);
    groups.get(block)!.push(n);
  }
  for(const nodes of groups.values()){
    let text='';
    const parts=nodes.map(node=>{const start=text.length;text+=node.textContent;return {node,start,end:text.length};});
    let i=0;
    for(const hit of text.matchAll(pattern)){
      const start=hit.index!,end=start+hit[0].length;
      while(parts[i].end<=start)i++;
      const range=new Range();range.setStart(parts[i].node,start-parts[i].start);
      while(parts[i].end<end)i++;
      range.setEnd(parts[i].node,end-parts[i].start);ranges.push(range);
    }
  }
  return ranges;
}

/** Locate text in the rendered manuscript without altering saved offsets, citations or export. */
export function ReadingTools({children,citations,onCitation,archive,lookup}:Options){
  const body=useRef<HTMLDivElement>(null);
  const [panel,setPanel]=useState<'sections'|'claims'|'search'>();
  const [large,setLarge]=useState(false);
  const [query,setQuery]=useState(''),[filter,setFilter]=useState('');
  const [sections,setSections]=useState<Section[]>([]);
  const [ranges,setRanges]=useState<Range[]>([]),[index,setIndex]=useState(0);
  useEffect(()=>{
    if(!lookup)return;
    setPanel('search');setQuery(lookup.text);setIndex(0);
    body.current?.previousElementSibling?.scrollIntoView({block:'start'});
  },[lookup]);
  const entries=Object.entries(citations||{});
  const selected=entries.map(([key,c],i)=>({key,c,i})).filter(({c})=>
    [c.claim.statement,...c.sources.map(s=>[sourceLabel(s),s.ticker,s.period_end,s.unit].join(' '))].join(' ').toLowerCase().includes(filter.trim().toLowerCase()));
  useLayoutEffect(()=>{
    const article=body.current!;
    const update=()=>setSections(Array.from(article.querySelectorAll<HTMLElement>('h1,h2,h3,h4')).map(node=>({node,title:node.textContent||'章节'})));
    update();
    const watcher=new MutationObserver(update);
    watcher.observe(article,{childList:true,subtree:true,characterData:true});
    return ()=>watcher.disconnect();
  },[]);
  useEffect(()=>{
    const all=panel==='search'?matches(body.current!,query):[];
    setRanges(all);setIndex(0);
  },[panel,query,sections]);
  useEffect(()=>{
    const r=ranges[index];if(!r)return;
    if(typeof Highlight!=='undefined'){
      CSS.highlights.set('fin-find',new Highlight(...ranges));
      CSS.highlights.set('fin-current',new Highlight(r));
    }
    r.startContainer.parentElement?.scrollIntoView({block:'center',inline:'nearest'});
    return ()=>{if(typeof Highlight!=='undefined'){CSS.highlights.delete('fin-find');CSS.highlights.delete('fin-current');}};
  },[ranges,index]);
  function move(by:number){if(ranges.length)setIndex((index+by+ranges.length)%ranges.length);}
  return <div className={'read-document'+(large?' read-large':'')}>
    <div className="read-toolbar" onKeyDown={e=>{if(e.key==='Escape'&&panel){e.stopPropagation();setPanel(undefined);}}}>
      <nav aria-label={uiText("阅读工具")}>
        {!!sections.length&&<button title={(uiText("目录 ·") + " ")+sections.length+(" " + uiText("节"))} aria-expanded={panel==='sections'} onClick={()=>setPanel(panel==='sections'?undefined:'sections')}><List size={16}/>{uiText("目录") + " "}<small>{sections.length}</small></button>}
        {citations&&<button title={(uiText("结论与依据 ·") + " ")+entries.length+(" " + uiText("项"))} aria-label={(uiText("结论与依据") + " ")+entries.length} aria-expanded={panel==='claims'} onClick={()=>setPanel(panel==='claims'?undefined:'claims')}><FileSearch size={16}/><span><span className="read-long-label">{uiText("结论与")}</span>{uiText("依据")}</span> <small>{entries.length}</small></button>}
        <button title={uiText("查找正文")} aria-expanded={panel==='search'} onClick={()=>setPanel(panel==='search'?undefined:'search')}><Search size={16}/>{uiText("查找")}</button>
        <button title={large?uiText("标准字号"):uiText("放大正文")} aria-label={large?uiText("标准字号"):uiText("放大正文")} aria-pressed={large} onClick={()=>setLarge(v=>!v)}><Type size={16}/><span>{large?uiText("标准"):uiText("放大")}<span className="read-long-label">{large?uiText("字号"):uiText("正文")}</span></span></button>
        {panel&&<button aria-label={uiText("收起阅读工具")} onClick={()=>setPanel(undefined)}><X size={15}/></button>}
      </nav>
      {panel==='sections'&&<div className="read-list" aria-label={uiText("跳到章节")}>{sections.map(({title,node},i)=><button key={i} onClick={()=>{
        setPanel(undefined);requestAnimationFrame(()=>{node.tabIndex=-1;node.focus({preventScroll:true});node.scrollIntoView({block:'start'});});
      }}><small>{String(i+1).padStart(2,'0')}</small>{title}</button>)}</div>}
      {panel==='search'&&<div className="read-search"><Search size={15}/><input type="search" autoFocus placeholder={uiText("在已展开的正文中查找")} aria-label={uiText("查找正文")} value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();move(e.shiftKey?-1:1);}}}/>
        <small aria-live="polite">{ranges.length?String(index+1)+' / '+ranges.length:query.trim()?uiText("没有匹配"):''}</small>
        <button aria-label={uiText("正文上一处")} disabled={!ranges.length} onClick={()=>move(-1)}><ChevronUp size={16}/></button>
        <button aria-label={uiText("正文下一处")} disabled={!ranges.length} onClick={()=>move(1)}><ChevronDown size={16}/></button>
      </div>}
      {panel==='claims'&&<div className="read-list">
        {entries.length>0&&<input aria-label={uiText("筛选判断与来源")} placeholder={uiText("按判断、来源或期间筛选")} value={filter} onChange={e=>setFilter(e.target.value)}/>}
        {selected.map(({key,c,i})=><button key={key} onClick={()=>onCitation?.(key,c)}>
          <b>[{i+1}]</b><span>{c.claim.statement||uiText("查看保存的引用")}<small>{c.sources.length}{" " + uiText("项依据") + " "}{c.sources.slice(0,2).map(sourceLabel).join(' · ')}</small></span><BookOpen size={15}/>
        </button>)}
        {!selected.length&&<p className="read-note">{entries.length?uiText("没有匹配的判断。"):uiText("这版报告没有保存可逐条打开的引用关系。可以核对正文中的出处。")}</p>}
      </div>}
    </div>
    {archive&&<small className="read-note">{uiText("历史存档按原文件展示。未保存的查阅过程和引用关系无法还原。")}</small>}
    <div ref={body} className="read-manuscript">{children}</div>
  </div>;
}
