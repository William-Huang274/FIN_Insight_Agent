import { uiText } from '../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react';
import {ChevronDown,ChevronUp,Search} from 'lucide-react';
import ResearchMarkdown,{hasFormatting} from './ResearchMarkdown';

function ranges(text:string,search:string){
  const terms=search.trim().split(/\s+/).map(s=>s.replace(/[.*+?^$()|[\]\\]/g,'\\$&'));
  if(!search.trim())return [];
  const re=new RegExp(terms.join('\\s+'),'giu');
  return Array.from(text.matchAll(re),m=>({at:m.index!,end:m.index!+m[0].length}));
}

/** Only highlight words present in the returned source. Keep whitespace and casing verbatim. */
export function Passage({text,quotes=[],more,loading=false,label='已保存原文'}:{
  text:string;quotes?:string[];more?:()=>void;loading?:boolean;label?:string;
}){
  const [query,setQuery]=useState(quotes[0]||'');
  const [index,setIndex]=useState(0);
  const [raw,setRaw]=useState(false);
  const formatted=hasFormatting(text);
  const showRaw=raw||!!query.trim();
  const current=useRef<HTMLElement>(null);
  const hits=useMemo(()=>ranges(text,query),[text,query]);
  const pos=hits.length?index%hits.length:0;
  useEffect(()=>{
    const mark=current.current;
    if(mark)mark.scrollIntoView({block:'center',inline:'nearest'});
  },[query,pos,hits.length]);
  function find(value:string){
    if(query===value&&pos===0)current.current?.scrollIntoView({block:'center',inline:'nearest'});
    setQuery(value);setIndex(0);
  }
  return <section className="read-passage" aria-label={label}>
    {quotes.length>0&&<div className="read-quotes"><strong>{uiText("保存的引文")}</strong>
      {quotes.map((q,i)=><button key={i} aria-pressed={q===query} onClick={()=>find(q)}>{q}<small>{uiText("定位这段引文")}</small></button>)}
    </div>}
    <div className="read-search">
      <Search size={15} aria-hidden="true"/>
      <input type="search" aria-label={uiText("在已加载原文中查找")} placeholder={uiText("查找已加载的原文")} value={query}
        onChange={e=>find(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&hits.length){e.preventDefault();setIndex((pos+(e.shiftKey?-1:1)+hits.length)%hits.length);}}}/>
      <small aria-live="polite">{hits.length?String(pos+1)+' / '+hits.length:query.trim()?uiText("未匹配"):''}</small>
      <button aria-label={uiText("上一处")} disabled={!hits.length} onClick={()=>setIndex((pos+hits.length-1)%hits.length)}><ChevronUp size={16}/></button>
      <button aria-label={uiText("下一处")} disabled={!hits.length} onClick={()=>{if(hits.length===1)current.current?.scrollIntoView({block:'center'});else setIndex(pos+1);}}><ChevronDown size={16}/></button>
    </div>
    {query.trim()&&!hits.length&&<p className="read-note">{uiText("已加载的文字中没有匹配。")}{more?uiText("可以继续读取后查找。"):uiText("可缩短关键词核对，或查看原件。")}</p>}
    {formatted&&<button type="button" className="reading-switch" aria-pressed={showRaw} onClick={()=>{if(showRaw)find('');setRaw(!showRaw);}}>{showRaw?uiText("返回排版阅读"):uiText("查看逐字原文")}</button>}
    {formatted&&!showRaw?<div className="reading-copy"><ResearchMarkdown>{text}</ResearchMarkdown></div>:<div className="read-original">{hits.map(({at,end},i)=><span key={at}>{text.slice(i?hits[i-1].end:0,at)}
      <mark data-current={i===pos} ref={i===pos?current:null}>{text.slice(at,end)}</mark></span>)}{text.slice(hits.at(-1)?.end||0)}</div>}
    {more?<button className="read-more" disabled={loading} onClick={more}>{loading?uiText("正在读取…"):uiText("继续读取原文")}</button>:
      <small className="read-note">{uiText("已到这条记录的末尾。保存的内容可能只包含原件的一部分。")}</small>}
  </section>;
}
