import { uiText } from '../i18n/locale';
import {Original} from './EvidencePanel';
import {OriginalLinks} from './OriginalLinks';
import {itemLabel,metadata,readPath,type Trail} from './evidence';
import {useEffect,useRef,useState} from 'react';
import {ArrowLeft,BookOpen,Calculator,ExternalLink} from 'lucide-react';
import type {Citation,Source} from '../api/reportSessions';
import {sourceCalculation} from './sourceCalculation';
import {sourceHost,sourceUrl} from './sourceUrl';
import {sourceLabel} from './BoundCitationMarkdown';
import {ReadingDialog} from './ReadingDialog';
import {Passage} from './Passage';

export type SelectedClaim={key:string;citation:Citation;checkpoint?:string;version?:number;index?:number;scope?:string};
// Markdown may recreate the clicked button when the dialog opens.
export function useCitationFocus(){
  const last=useRef<{element:HTMLElement;selector:string;index:number}|null>(null);
  return {
    remember(){
      const element=document.activeElement;
      if(!(element instanceof HTMLElement))return;
      const selector=element.matches('.rs-cite')?'.rs-cite':'.read-list button,.fs-reference-card';
      last.current={element,selector,index:Array.from(document.querySelectorAll(selector)).indexOf(element)};
    },
    restore(){
      const trigger=last.current;
      requestAnimationFrame(()=>{
        if(!trigger)return;
        const el=trigger.element.isConnected?trigger.element:document.querySelectorAll<HTMLElement>(trigger.selector)[trigger.index];
        el?.focus({preventScroll:true});
      });
    }
  };
}
type Load=(id:string,offset:number)=>Promise<Source>;
const verified=(v?:boolean)=>v===true?'通过':v===false?'未通过':'没有核验记录';

function SavedSource({id,summary,quotes,load,operand}:{
  id:string;summary?:Source;quotes:string[];load:Load;operand:(id:string,quote?:string)=>void;
}){
  const [record,setRecord]=useState<Source>();
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);
  const [retry,setRetry]=useState(0);
  const generation=useRef(0);
  async function read(offset=0){
    const seq=++generation.current;
    setLoading(true);setError('');
    try{
      const result=await load(id,offset);
      if(seq!==generation.current)return;
      if(result.source_id!==id)throw Error(uiText("返回的来源与所选记录不一致。"));
      if(result.next_offset!=null&&(!Number.isSafeInteger(result.next_offset)||result.next_offset<=offset))
        throw Error(uiText("原文位置没有向后移动，已停止读取。"));
      setRecord(prev=>offset&&prev?{...prev,next_offset:result.next_offset,text:(prev.text||'')+(result.text||'')}:result);
    }catch(e){
      if(seq===generation.current){setRecord(undefined);setError((e as Error).message);}
    }finally{if(seq===generation.current)setLoading(false);}
  }
  useEffect(()=>{void read();return ()=>{generation.current++;};},[id,retry]);
  if(error)return <div className="read-warning" role="alert">{uiText("这版来源暂时无法读取。")}{error} <button onClick={()=>setRetry(n=>n+1)}>{uiText("重新读取")}</button></div>;
  if(!record)return <p role="status">{uiText("正在读取所选版本的原文…")}</p>;
  const s={...summary,...record};
  const calc=sourceCalculation(s);
  const links=Array.from(new Set([s.source_url,...(s.citation_urls||[])].map(sourceUrl).filter((v):v is string=>!!v)));
  const more=record.next_offset==null?undefined:()=>void read(record.next_offset);
  return <>
    <small className="read-kicker">{calc?uiText("计算记录"):s.numeric_fact_authority?uiText("财务数据"):uiText("来源原文")}</small>
    <h3>{sourceLabel(s)}</h3>
    {s.partial&&<p className="read-warning">{uiText("这项来源只保留了预览。")}{s.available_characters!=null?(uiText("可读") + " ")+s.available_characters+(" " + uiText("字。")):''}{uiText("请结合原件核对上下文。")}</p>}
    <p className="read-meta">{[s.ticker,s.period_end,s.unit].filter(Boolean).join(' · ')}</p>
    {!calc&&s.value_decimal!=null&&<p className="read-value">{s.value_decimal} {s.unit}</p>}
    {links.map((url,i)=><a className="read-link" key={url} href={url} target="_blank" rel="noopener noreferrer">{uiText("打开原件")}{links.length>1?' '+(i+1):''} · {sourceHost(url)} <ExternalLink size={14}/></a>)}
    {calc&&<section className="read-calc" aria-label={uiText("计算与操作数")}>
      <h4>{uiText("计算过程")}</h4><code>{calc.expression} = {calc.value_decimal??s.value_decimal??uiText("未记录")} {calc.result_unit??s.unit}</code>
      {calc.rationale&&<p>{calc.rationale}</p>}
      {calc.table&&<p>{[calc.table.label,calc.table.period,calc.table.scope,calc.table.basis].filter(Boolean).join(' · ')}
        {calc.table.kind==='check'&&<>{" " + uiText("· 分项合计减对照值 ·") + " "}{calc.table.check==='matched'&&/^[+-]?0+(?:\.0+)?$/.test(String(calc.value_decimal))?uiText("已对平"):calc.table.check==='mismatch'||Number(calc.value_decimal)?uiText("存在差额"):uiText("尚未核实")}</>}</p>}
      {Object.entries(calc.operands).map(([name,o])=><div className="read-input" key={name}>
        <b>{name}　{o.value_decimal??o.literal} {o.unit||o.source_provenance?.unit}</b>
        {o.period&&<small>{o.period}</small>}
        {(o.assumption_note||o.authority==='assumption'||(!o.source_id&&o.literal!=null))&&<p><strong>{o.assumption_note||o.authority==='assumption'?uiText("假设输入"):uiText("直接输入")}</strong>　{o.assumption_note||uiText("请核对取值依据")}</p>}
        <small>{[o.ticker||o.source_provenance?.ticker,o.metric_id,o.period_start,o.period_end||o.source_provenance?.fiscal_period,o.authority].filter(Boolean).join(' · ')}</small>
        {o.quote&&<p>{o.quote}</p>}
        {o.source_id?<button onClick={()=>operand(calc.operand_source_aliases?.[o.source_id!]||o.source_id!,o.quote)}>{uiText("查看操作数") + " "}{name}{" " + uiText("来源")}</button>:<small>{uiText("没有保存可打开的输入来源")}</small>}
      </div>)}
      <p>{uiText("算术核验") + " "}{verified(calc.arithmetic_verified)}<br/>{uiText("财务口径核验") + " "}{verified(calc.financial_semantics_verified)}</p>
    </section>}
    {(s.notice||s.authority_note)&&<p className="read-note">{[s.notice,s.authority_note].filter(Boolean).join(' ')}</p>}
    {calc?<details><summary>{uiText("原始计算记录")}</summary><pre>{s.text}</pre>{more&&<button disabled={loading} onClick={more}>{uiText("继续读取原文")}</button>}</details>:
      s.text||more?<Passage text={s.text||''} quotes={quotes} more={more} loading={loading}/>:
      <><p>{uiText("此来源没有保存可定位的正文。")}{links.length?uiText("请打开原件核对。"):''}</p>{quotes.map((q,i)=><blockquote key={i}>{uiText("保存的引文 ·") + " "}{q}</blockquote>)}</>}
    <details><summary>{uiText("来源标识")}</summary><code>{s.source_id}</code></details>
  </>;
}

export function CitationReader({selection,load,onClose,trail}:{selection:SelectedClaim;load:Load;onClose:()=>void;trail?:Trail}){
  const {citation,key,version,index}=selection;
  const [choice,setChoice]=useState(0);
  const [chain,setChain]=useState<{id:string;quote?:string}[]>([]);
  const chosen=citation.sources[choice],input=chain.at(-1);
  const id=input?.id||chosen?.source_id;
  const bindings=trail?.data?.citations.filter(c=>c.citation_id===key&&['narrative_markdown','title'].includes(c.field))||[];
  function bound(sourceId:string){
    const rows=bindings.flatMap(b=>b.sources).filter(i=>i.source_id===sourceId);
    const first=rows[0];
    if(!first||rows.some(i=>i.read_url!==first.read_url))return;
    return first;
  }
  const evidence=!input&&id?bound(id):undefined;
  const value=input?input.quote:citation.claim.citation_quotes?.[id];
  const quotes=(Array.isArray(value)?value:value?[value]:[]).filter(Boolean);
  const body=useRef<HTMLElement>(null);
  useEffect(()=>{body.current?.scrollTo(0,0);},[id]);
  return <ReadingDialog title={uiText("结论与原文")} caption={(version?uiText("报告 v")+version+' · ':'')+(index?(uiText("依据") + " ")+index:uiText("引用依据"))} onClose={onClose}>
    <div className="read-split">
      <aside className="read-left">
        <small className="read-kicker">{uiText("这条判断")}</small>
        <p className="read-claim">{citation.claim.statement||uiText("这条引用没有单独保存判断文字。")}</p>
        <h3>{uiText("对应依据 ·") + " "}{citation.sources.length}</h3>
        {citation.sources.map((s,i)=><button className="read-choice" key={i} aria-pressed={i===choice}
          onClick={()=>{setChoice(i);setChain([]);}}>
          {s.calculation||s.source_id.startsWith('CALC::')?<Calculator size={16}/>:<BookOpen size={16}/>}
          <span>{bound(s.source_id)?itemLabel(bound(s.source_id)!):sourceLabel(s)}
            <small>{bound(s.source_id)?metadata(bound(s.source_id)!):[s.ticker,s.period_end,s.unit].filter(Boolean).join(' · ')}</small></span>
        </button>)}
        {evidence&&<OriginalLinks key={evidence.id} item={evidence}/>}
        <details><summary>{uiText("引用标识")}</summary><code>{key}</code></details>
      </aside>
      <section className="read-right" ref={body} aria-label={uiText("引用快照内容")}>
        {input&&<button className="read-back" onClick={()=>setChain(c=>c.slice(0,-1))}><ArrowLeft size={15}/>{uiText("返回上一级计算")}</button>}
        {trail&&evidence&&readPath(trail.scope,evidence)?
          <Original links={false} key={evidence.read_url} trail={trail} item={{...evidence,quotes:evidence.quotes?.length?evidence.quotes:quotes}}/>:
          id?<SavedSource key={id+'-'+choice+'-'+chain.length} id={id} summary={input?undefined:chosen} quotes={quotes}
          load={load} operand={(id,quote)=>setChain(c=>[...c,{id,quote}])}/>:<p>{uiText("这条判断没有可回读的来源。可返回报告核对作者说明。")}</p>}
      </section>
    </div>
  </ReadingDialog>;
}
