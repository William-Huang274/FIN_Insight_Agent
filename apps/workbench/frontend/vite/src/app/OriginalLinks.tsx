import { uiText, displayLocale } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {BookOpen,ExternalLink} from 'lucide-react';
import type {EvidenceItem} from './evidence';
import {publisherUrl,sourceUrl} from './sourceUrl';

/** A filing identity may be known even when no exact passage was recorded. */
export function OriginalLinks({item}:{item:EvidenceItem}){
  const o=item.original;
  const [offset,set]=useState<number>();
  const [failed,fail]=useState(false);
  useEffect(()=>{
    set(undefined);fail(false);
    if(!o?.entity_id||!o.passage_id||o.passage_offset!=null)return;
    const controller=new AbortController();
    const query=new URLSearchParams({limit:'1',passage_id:o.passage_id});
    fetch('/api/v1/data-library/research-sources/'+encodeURIComponent(o.document_id)+'?'+query,
      {signal:controller.signal,cache:'no-store',redirect:'error'})
      .then(async r=>{if(!r.ok)throw Error();return r.json();})
      .then(p=>{
        if(!Number.isSafeInteger(p.offset)||p.offset<0||p.items?.[0]?.id!==o.passage_id)throw Error();
        if(!controller.signal.aborted)set(p.offset);
      }).catch(()=>{if(!controller.signal.aborted)fail(true);});
    return ()=>controller.abort();
  },[o?.document_id,o?.passage_id,o?.entity_id,o?.passage_offset]);
  const page=item.stage==='candidate'?undefined:publisherUrl(item.public_url);
  const publisher=page&&<div className="original-links">
    <a className="read-link" href={page.href} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">{uiText("打开发布方页面") + " "}<ExternalLink size={14}/></a>
    <small>{page.hostname}{" " + uiText("· 网页可能已更新，核对本次依据请看保存的原文。")}</small>
  </div>;
  if(!o)return publisher||null;
  const at=o.passage_offset??offset;
  const exact=!!o.passage_id&&at!=null&&Number.isSafeInteger(at)&&at>=0;
  const external=sourceUrl(o.source_url||'');
  const params=new URLSearchParams({view:'library',original:'1',doc:o.document_id});
  if(o.entity_id)params.set('company',o.entity_id);
  if(o.document_sha256)params.set('digest',o.document_sha256);
  if(exact){params.set('passage',o.passage_id!);params.set('at',String(at));}
  if(exact&&item.kind==='document'&&item.sha256){
    params.set('citedPassage',o.passage_id!);
    params.set('passageDigest',item.sha256);
  }
  return <>{publisher}<div className="original-links">
    {o.document_id&&<a className="read-link" href={'/workspace/assets?'+params} target="_blank" rel="noopener noreferrer"><BookOpen size={15}/>{exact?uiText("去知识库看这一段"):uiText("打开对应文件")}</a>}
    {external&&<a className="read-link" href={external} target="_blank" rel="noopener noreferrer">{uiText("打开发布方原件") + " "}<ExternalLink size={14}/></a>}
    {failed&&<small>{uiText("未能确认段落位置，只提供文件入口。")}</small>}
  </div></>;
}

export function StructuredRecord({kind,text,locate}:{kind:string;text:string;locate?:(id:string,quote?:string)=>React.ReactNode}){
  let row;
  try{row=JSON.parse(text);}catch{return null;}
  if(!row||typeof row!=='object')return null;
  const scalar=(v:unknown)=>typeof v==='string'||typeof v==='number'?String(v):'';
  if(kind==='financial')return <dl className="trail-data">
    {Object.entries({公司:row.entity_id,财年:row.fiscal_year,期间:row.fiscal_period,期初:row.period_start,期末:row.period_end,原始数值:row.value_decimal??row.value,单位:row.unit,申报类型:row.form,披露日期:row.filed_at,对应申报:row.accession,修订:row.revision,原始科目:row.concept}).map(([k,v])=>scalar(v)?<div key={k}><dt>{k}</dt><dd>{scalar(v)}</dd></div>:null)}
  </dl>;
  if(kind!=='calculation'||!scalar(row.expression))return null;
  const inputs=row.operands&&typeof row.operands==='object'?row.operands:{};
  const rendered=row.expression.replace(/[A-Za-z_]\w*/g,(name:string)=>{
    const input=Object.hasOwn(inputs,name)?inputs[name]:undefined;
    const value=scalar(input?.value_decimal??input?.literal);
    return /^-?\d+(?:\.\d+)?$/.test(value)?(value.startsWith('-')?'('+value+')':value):name;
  });
  const exact=scalar(row.value_decimal);
  const decimal=/^-?\d+\.\d{5,}$/.test(exact)&&Number.isFinite(Number(exact))&&Math.abs(Number(exact))>=0.0001;
  const result=decimal?Number(exact).toLocaleString(displayLocale,{maximumFractionDigits:4}):exact;
  const status=(v:unknown)=>v===true?uiText("通过"):v===false?uiText("未通过或未确认"):uiText("无核验记录");
  return <section className="read-calc">
    <h4>{uiText("公式与输入")}</h4>
    <code>{scalar(row.expression)}</code>
    <p className="read-equation">{rendered!==row.expression&&rendered+' '}{decimal?'≈':'='} {result||uiText("结果未记录")} {scalar(row.result_unit)}</p>
    {decimal&&<small>{uiText("显示值已四舍五入。完整精度可在原始返回记录中查看。")}</small>}
    {row.table&&<section className="calc-period">
      <h4>{scalar(row.table.label)||uiText("跨期计算")}　{scalar(row.table.period)}</h4>
      <p>{scalar(row.table.scope)}　{scalar(row.table.basis)}</p>
      {row.table.kind==='check'&&<p><strong>{row.table.check==='matched'&&/^[+-]?0+(?:\.0+)?$/.test(exact)?uiText("已对平"):row.table.check==='mismatch'||(/^[+-]?\d+(?:\.\d+)?$/.test(exact)&&Number(exact)!==0)?uiText("存在差额"):uiText("尚未核实")}</strong>{" " + uiText("分项合计减对照值为") + " "}{exact||uiText("未知")} {scalar(row.result_unit)}</p>}
    </section>}
    {Object.entries(row.operands||{}).map(([key,o])=>{
      if(!o||typeof o!=='object')return null;
      const v=o as Record<string,unknown>,id=scalar(v.source_id),quote=scalar(v.quote);
      return <div className="read-input" key={key}><strong>{key}　{scalar(v.value_decimal)||scalar(v.literal)} {scalar(v.unit)}</strong>
        {(v.period||v.period_start||v.period_end)?<p>{uiText("期间") + " "}{scalar(v.period)||[scalar(v.period_start),scalar(v.period_end)].filter(Boolean).join(' 至 ')}</p>:null}
        {(v.assumption_note||v.authority==='assumption'||(!id&&v.literal!=null))?<p><strong>{v.assumption_note||v.authority==='assumption'?uiText("假设输入"):uiText("直接输入")}</strong>　{scalar(v.assumption_note)||uiText("请核对取值依据")}</p>:null}
        {quote&&<p>{quote}</p>}{id&&locate?.(id,quote)}
      </div>;
    })}
    <p>{uiText("算术核验") + " "}{status(row.arithmetic_verified)}<br/>{uiText("财务口径核验") + " "}{status(row.financial_semantics_verified)}</p>
  </section>;
}
