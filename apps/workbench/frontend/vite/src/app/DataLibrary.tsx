import { uiText } from '../i18n/locale';
import { useEffect, useRef, useState } from "react";
import { BookOpen, Database, ExternalLink, Search, X, ArrowRight } from "lucide-react";
import ReactMarkdown from './ResearchMarkdown';
import remarkGfm from "remark-gfm";
import "./data-library.css";
import {AssetCaptureDialog,type CaptureSelection} from "./AssetCaptureDialog";

type Source = { document_id:string; title:string; ticker:string; company:string; fiscal_period:string; period_end:string; publication_date:string; source_role:string; stable_url:string; preview:string; sections:number; passages:number };
type Financial = { selection_id:string; ticker:string; legal_name:string; metric_id:string; value_decimal:string; unit:string; period_start:string; period_end:string; fiscal_year:number; fiscal_period:string; filed_at:string; citation_url:string; superseded_by_observation_id:string|null };
type Result = { snapshot:string;selection_query:Record<string,unknown>;items:(Source|Financial)[]; total:number; tickers:string[]; years:(string|number)[]; kinds?:string[]; metrics?:string[]; metric_labels?:Record<string,string>; periods?:string[]; notice:string };
const labels:Record<string,string> = {issuer_earnings_release:uiText("业绩新闻稿"),issuer_earnings_call:uiText("业绩电话会"),hyperscaler_demand_primary:uiText("云厂商披露"),industry_benchmark_primary:uiText("行业资料"),issuer_filing_narrative:uiText("公司申报文件"),issuer_management_disclosure:uiText("公司业绩披露"),model_provider_primary:uiText("模型厂商资料"),named_deployment_primary:uiText("产品部署资料"),peer_financial_disclosure:uiText("同业财务披露"),peer_management_disclosure:uiText("同业业绩披露"),regulator_primary:uiText("监管资料"),supplier_management_disclosure:uiText("供应商业绩披露"),supplier_platform_primary:uiText("供应商产品资料"),"10-K":uiText("年度报告 · 10-K"),"10-Q":uiText("季度报告 · 10-Q"),"8-K":uiText("重要事项 · 8-K"),earnings_release:uiText("业绩新闻稿"),revenue:uiText("营业收入"),operating_cash_flow:uiText("经营现金流"),capital_expenditures:uiText("资本开支"),net_income:uiText("净利润")};
export function DataLibrary({page,navigate,onSupplement}:{page:string;navigate:(page:string,id?:string)=>void;onSupplement:(question:string)=>void}) {
  const financial = page === "financial-data";
  const initial=new URLSearchParams(window.location.search);
  const [query,setQuery]=useState(initial.get('query')||""); const [ticker,setTicker]=useState(initial.get('ticker')||""); const [year,setYear]=useState(initial.get('fiscal_year')||"");
  const [kind,setKind]=useState(initial.get('metric')||""); const [offset,setOffset]=useState(0); const [submitted,setSubmitted]=useState(initial.get('query')||"");
  const [asOf,setAsOf]=useState(initial.get('as_of')||""); const [period,setPeriod]=useState(initial.get('period')||"");
  const reader=useRef<HTMLDialogElement>(null);
  const supplement=()=>onSupplement(`请研究并补充 ${ticker||"所选公司"} ${year||"所需期间"} 的 ${submitted||"公开财务资料"}。优先查询本地公司资料库和财务数据库；本地不足时允许查找并读取 SEC 或公司官网公开披露，保留来源和资料时点。`);
  const [storedData,setData]=useState<(Result&{financial:boolean})|null>(null); const [error,setError]=useState(""); const [loading,setLoading]=useState(false);
  const data=storedData?.financial===financial?storedData:null;
  const [selected,setSelected]=useState<Source|null>(null); const [sections,setSections]=useState<{title:string;text:string;selection_id:string}[]>([]);
  const [sectionTotal,setSectionTotal]=useState(0); const [readOffset,setReadOffset]=useState(0); const [readError,setReadError]=useState("");
  const [chosenRows,setChosenRows]=useState<string[]>([]),[chosenSections,setChosenSections]=useState<string[]>([]),[readSnapshot,setReadSnapshot]=useState('');
  const [capture,setCapture]=useState<{selection:CaptureSelection;title:string;summary:string}|null>(null);
  const toggle=(values:string[],id:string)=>values.includes(id)?values.filter(v=>v!==id):[...values,id];
  useEffect(()=>{const source=initial.get('source');const controller=new AbortController();if(!financial&&source)void fetch(`/api/v1/data-library/sources/${encodeURIComponent(source)}`,{signal:controller.signal}).then(r=>{if(!r.ok)throw new Error(uiText("原来源已不在当前知识库中，项目保存的快照仍可阅读。"));return r.json();}).then(r=>setSelected(r.document)).catch(e=>{if(e.name!=='AbortError')setError(e.message);});return()=>controller.abort();},[]);
  useEffect(()=>{setChosenRows([]);},[financial,submitted,ticker,year,kind,offset,asOf,period]);
  useEffect(()=>{setChosenSections([]);setReadSnapshot('');},[selected?.document_id]);
  useEffect(()=>{
    const controller=new AbortController(); setLoading(true);setError("");
    const params=new URLSearchParams({query:submitted,ticker,offset:String(offset),limit:"24"});
    if(year) params.set(financial?"fiscal_year":"year",year);
    if(kind) params.set(financial?"metric":"kind",kind);
    if(asOf) params.set("as_of",asOf);
    if(financial&&period) params.set("period",period);
    fetch(`/api/v1/data-library/${financial?"financials":"sources"}?${params}`,{signal:controller.signal})
      .then(async r=>{if(!r.ok)throw new Error((await r.json()).detail||uiText("资料暂不可用"));return r.json();})
      .then(r=>setData({...r,financial})).catch(e=>{if(e.name!=="AbortError")setError(e.message);}).finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return ()=>controller.abort();
  },[financial,submitted,ticker,year,kind,offset,asOf,period]);
  useEffect(()=>{
    if(!selected)return;
    reader.current?.showModal();
    const controller=new AbortController();setReadError("");setSections([]);
    fetch(`/api/v1/data-library/sources/${encodeURIComponent(selected.document_id)}?offset=${readOffset}`,{signal:controller.signal})
      .then(async r=>{if(!r.ok)throw new Error(uiText("原文暂不可用"));return r.json();}).then(r=>{setSections(r.sections);setSectionTotal(r.total);setReadSnapshot(previous=>{if(previous&&previous!==r.snapshot)setChosenSections([]);return r.snapshot;});})
      .catch(e=>{if(e.name!=="AbortError")setReadError(e.message);});return ()=>controller.abort();
  },[selected,readOffset]);
  return <section className="fs-page dl-page">
    <header className="dl-heading"><div><span className="fs-kicker">ASSET LIBRARY</span><h1>{financial?uiText("财务数据库"):uiText("知识库")}</h1><p>{financial?uiText("直接查阅已保存的财务数字，核对期间、单位与披露版本。"):uiText("先看看有哪些资料，再开始有依据的研究。")}</p></div><button onClick={()=>navigate(financial?"library":"financial-data")}><Database size={17}/>{financial?uiText("浏览公司资料"):uiText("查询财务数据")}<ArrowRight size={16}/></button></header>
    <form className="dl-filters" onSubmit={e=>{e.preventDefault();setOffset(0);setSubmitted(query);}}>
      <label><Search size={17}/><input aria-label={uiText("资料关键词")} placeholder={financial?uiText("公司、指标中英文名称或 SEC 标签"):uiText("搜索公司或资料标题")} value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <select aria-label={uiText("公司")} value={ticker} onChange={e=>{setTicker(e.target.value);setOffset(0);}}><option value="">{uiText("全部公司")}</option>{data?.tickers.map(t=><option key={t}>{t}</option>)}</select>
      <select aria-label={financial?uiText("财年"):uiText("报告期结束年份")} value={year} onChange={e=>{setYear(e.target.value);setOffset(0);}}><option value="">{financial?uiText("全部财年"):uiText("全部报告期年份")}</option>{data?.years.map(y=><option key={y}>{y}</option>)}</select>
      <select aria-label={financial?uiText("指标"):uiText("资料类型")} value={kind} onChange={e=>{setKind(e.target.value);setOffset(0);}}><option value="">{financial?uiText("全部指标"):uiText("全部资料类型")}</option>{(financial?data?.metrics:data?.kinds)?.map(k=><option key={k} value={k}>{data?.metric_labels?.[k]||labels[k]||k.replaceAll('_',' ')}</option>)}</select>
      {financial&&<select aria-label={uiText("财务期间")} value={period} onChange={e=>{setPeriod(e.target.value);setOffset(0);}}><option value="">{uiText("全部期间")}</option>{data?.periods?.map(p=><option key={p}>{p}</option>)}</select>}
      <label className="dl-date">{uiText("披露截至")}<input aria-label={uiText("披露截至日期")} type="date" value={asOf} onChange={e=>{setAsOf(e.target.value);setOffset(0);}}/></label><button type="submit">{uiText("查询")}</button>
    </form>
    <div className="dl-summary"><strong>{data?.total??"—"} {financial?uiText("条披露记录"):uiText("份公共资料")}</strong><span>{data?.notice}</span></div>
    {error&&<p role="alert">{error}</p>}{loading&&<p role="status">{uiText("正在读取资料…")}</p>}
    {!loading&&!error&&data?.total===0&&<div className="dl-empty"><BookOpen/><h2>{uiText("当前筛选范围尚无资料")}</h2><p>{uiText("这表示本地覆盖不足，不代表公司未披露。可允许研究使用公开外源补充，或添加你持有的原始文件。")}</p><button onClick={supplement}>{uiText("开始研究并补充资料")}</button></div>}
    {!financial&&<div className="dl-cards">{(data?.items as Source[]||[]).map(s=><button className="dl-card" key={s.document_id} onClick={()=>{setSelected(s);setReadOffset(0);}}><div className="dl-cover"><span>{s.ticker||uiText("公开资料")}</span><BookOpen size={28}/><strong>{labels[s.source_role]||s.source_role?.replaceAll('_',' ')}</strong><small>{s.period_end||s.fiscal_period}</small></div><div><small>{s.company}{" " + uiText("· 发布于") + " "}{s.publication_date}</small><h2>{s.title.replace("earnings_release","业绩新闻稿")}</h2><div className="dl-preview"><ReactMarkdown components={{a:({children})=><span>{children}</span>,img:()=>null,p:({children})=><span>{children}</span>}}>{s.preview}</ReactMarkdown></div><footer>{s.sections}{" " + uiText("个章节 · 查看内容") + " "}<ArrowRight size={16}/></footer></div></button>)}</div>}
    {financial&&!!data?.items.length&&<div className="dl-selection"><label><input type="checkbox" aria-label={uiText("选择本页财务记录")} disabled={loading} checked={chosenRows.length===data.items.length} onChange={e=>setChosenRows(e.target.checked?(data.items as Financial[]).map(r=>r.selection_id):[])}/>{uiText("本页全选")}</label><span>{uiText("已选") + " "}{chosenRows.length}{" " + uiText("条，仅保存所选记录")}</span><button disabled={loading||!!error||!chosenRows.length} onClick={()=>setCapture({selection:{kind:'financial',query:data.selection_query,snapshot:data.snapshot,row_ids:chosenRows},title:`${ticker||'财务'} · ${data.metric_labels?.[kind]||labels[kind]||'数据'}记录`,summary:`本次保存 ${chosenRows.length} 条财务记录；筛选共 ${data.total} 条。`})}>{uiText("保存所选记录")}</button></div>}
    {financial&&!!data?.items.length&&<div className="dl-table"><table><thead><tr>{["选择","公司 / 财年","指标","数值 / 来源单位","期间","披露版本","原始披露"].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{(data.items as Financial[]).map((r,i)=><tr key={r.selection_id}><td><input type="checkbox" aria-label={uiText("选择财务记录 {0}", i+1)} disabled={loading} checked={chosenRows.includes(r.selection_id)} onChange={()=>setChosenRows(toggle(chosenRows,r.selection_id))}/></td><td><b>{r.ticker}</b><br/>FY{r.fiscal_year} {r.fiscal_period}</td><td>{data?.metric_labels?.[r.metric_id]||labels[r.metric_id]||r.metric_id.replaceAll('_',' ')}</td><td><strong>{r.value_decimal}</strong><br/>{r.unit}</td><td>{r.period_start||uiText("时点")}<br/>{r.period_end}</td><td>{r.filed_at}<br/>{r.superseded_by_observation_id?uiText("有后续披露版本"):uiText("保留版本")}</td><td><a href={r.citation_url} target="_blank" rel="noopener noreferrer">{uiText("查看来源") + " "}<ExternalLink size={14}/></a></td></tr>)}</tbody></table></div>}
    <div className="dl-pagination"><button disabled={offset===0||loading} onClick={()=>setOffset(Math.max(0,offset-24))}>{uiText("上一页")}</button><span>{uiText("第") + " "}{Math.floor(offset/24)+1}{" " + uiText("页")}</span><button disabled={!data||offset+24>=data.total||loading} onClick={()=>setOffset(offset+24)}>{uiText("下一页")}</button></div>
    {!financial&&<aside className="dl-supplement"><strong>{uiText("没有所需的公司或期间？")}</strong><p>{uiText("允许研究搜索并读取公开披露；外源读取按现有缓存策略复用。个人上传文件仍属于对应研究，不会自动进入公共资料库。")}</p><button onClick={supplement}>{uiText("准备外源补充研究")}</button></aside>}
    {selected&&<dialog ref={reader} className="dl-overlay" aria-label={uiText("公共资料阅读")} onCancel={()=>setSelected(null)}><article className="dl-reader"><header><div><small>{selected.company} · {selected.publication_date}</small><h2>{selected.title}</h2><a href={selected.stable_url} target="_blank" rel="noopener noreferrer">{uiText("打开官方原文") + " "}<ExternalLink size={14}/></a></div><button autoFocus aria-label={uiText("关闭公共资料")} onClick={()=>setSelected(null)}><X/></button></header><div className="dl-selection"><button disabled={!sections.length||!!readError} onClick={()=>setChosenSections([...new Set([...chosenSections,...sections.map(s=>s.selection_id)])])}>{uiText("选择本页章节")}</button><span>{uiText("已选") + " "}{chosenSections.length}{" " + uiText("章")}</span><button disabled={!chosenSections.length||!!readError||!readSnapshot} onClick={()=>setCapture({selection:{kind:'library',document_id:selected.document_id,snapshot:readSnapshot,section_ids:chosenSections},title:selected.title,summary:`保存《${selected.title}》所选 ${chosenSections.length} 个章节。`})}>{uiText("将所选章节加入项目")}</button></div><div className="dl-reading">{readError&&<p role="alert">{readError}</p>}{!sections.length&&!readError&&<p>{uiText("正在读取正文…")}</p>}{sections.map((s,i)=><section key={s.selection_id}><label className="dl-section-choice"><input type="checkbox" aria-label={uiText("选择章节 {0}", readOffset+i+1)} checked={chosenSections.includes(s.selection_id)} onChange={()=>setChosenSections(toggle(chosenSections,s.selection_id))}/>{uiText("选择本章")}</label><h3>{s.title}</h3><ReactMarkdown remarkPlugins={[remarkGfm]}>{s.text}</ReactMarkdown></section>)}</div><footer><button disabled={readOffset===0} onClick={()=>setReadOffset(Math.max(0,readOffset-5))}>{uiText("前五章")}</button><span>{readOffset+1}–{Math.min(readOffset+5,sectionTotal)} / {sectionTotal}{" " + uiText("章")}</span><button disabled={readOffset+5>=sectionTotal} onClick={()=>setReadOffset(readOffset+5)}>{uiText("后五章")}</button></footer></article></dialog>}
    {capture&&<AssetCaptureDialog selection={capture.selection} initialTitle={capture.title} summary={capture.summary} onClose={()=>setCapture(null)}/>}
  </section>;
}
