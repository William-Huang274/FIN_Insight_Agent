import { uiText, displayLocale } from '../i18n/locale';
import {useEffect,useState} from 'react';
import {assetRequest as api} from '../api/assetWorkspace';
import {projectUrl} from './ProjectNavigation';
import './ongoing.css';

type Entry={kind:string;text:string;unit?:string;period?:string;value?:string|null;expression?:string|null;review_on?:string|null;
  sources?:{source:string;location:string;version:string;excerpt?:string}[];links?:{asset:string;version:number;key?:string;relation:string}[]};
type Change={key:string;entry:Entry|null;why:string};
type Summary={asset:string;title:string;kind:string;version:number;reminders:{key:string;date:string;text:string}[]};
type Snapshot={ref:{version_id:string};edition:Summary&{entries:Record<string,Entry>;results:Record<string,string>;workbook?:string;reason:string}};
type Review={id:string;origin:string;proposal:{base:number;changes:Change[]};pending:string[];stale:boolean;decisions:{item:string;choice:string;reason:string}[]};
type Impact={affected_results:Record<string,{before:string|null;after:string|null;unit_after:string|null}>};
const show=(e?:Entry|null)=>e?[e.text,e.value,e.expression,e.unit,e.period,e.review_on].filter(Boolean).join(' · '):'无';
export function OngoingResearch({project,archived}:{project:string;archived:boolean}){
  const params=new URLSearchParams(location.search),id=params.get('track'),version=params.get('v');
  const root='projects/'+project+'/ongoing',path=root+'/'+id,home=projectUrl(project,'ongoing');
  const href=(asset:string,v?:number)=>home+'&track='+encodeURIComponent(asset)+(v?'&v='+v:'');
  const [rows,list]=useState<Summary[]>([]),[data,set]=useState<Snapshot>(),[reviews,inbox]=useState<Review[]>([]);
  const [history,versions]=useState<{version:number;saved_at:string}[]>([]),[links,dependents]=useState<{asset:string;item:string;relation:string;needs_review:boolean}[]>([]);
  const [busy,wait]=useState(false),[error,fail]=useState(''),[notice,tell]=useState(''),[query,search]=useState('');
  const [title,name]=useState(''),[kind,type]=useState('长期问题'),[key,select]=useState(''),[entry,edit]=useState<Entry>({kind:'判断',text:''});
  const [editing,mark]=useState('');
  const [reason,why]=useState(''),[impact,preview]=useState<Impact>(),[review,pick]=useState<Review>();
  const [choices,choose]=useState<Record<string,string>>({}),[alias,remember]=useState('');
  const e=data?.edition,writable=!archived&&!version;
  async function run(fn:()=>Promise<void>){wait(true);fail('');tell('');try{await fn();}catch(err){fail((err as Error).message);}finally{wait(false);}}
  async function load(q:string){
    const result=await api<{items:Summary[];warning?:string}>(root+'?limit=100&q='+encodeURIComponent(q));
    list(result.items);tell(result.warning||'');
    if(id){
      const found=await api<Snapshot>(path+(version?'?version='+encodeURIComponent(version):''));
      if(found.edition.asset!==id||(version&&found.edition.version!==Number(version))){
        set(undefined);
        throw Error(uiText("返回的跟踪记录或版本不一致，请重新核对。"));
      }
      set(found);
      versions(await api(path+'/history'));dependents(await api(path+'/dependents'));
      if(!version)inbox(await api(path+'/suggestions'));
    }
  }
  useEffect(()=>{void run(()=>load(''));},[project,id,version]);
  function change(key:string,next:Entry){mark(key);select(key);edit(next);preview(undefined);pick(undefined);why('');document.getElementById('ongoing-edit')?.scrollIntoView();}
  async function upload(file:File){
    const r=await fetch('/api/v1/'+root+'/workbooks',{method:'POST',body:file,headers:{'X-File-Name':encodeURIComponent(file.name),'X-Workbench-Request':'1'}});
    const result=await r.json();if(!r.ok)throw Error(result.detail||uiText("未能导入工作簿"));location.assign(href(result.edition.asset));
  }
  async function apply(save:boolean){
    if(!e)return;
    let result:Impact|Snapshot;
    if(review){
      const selected=(c:string)=>Object.keys(choices).filter(k=>choices[k]===c);
      result=await api(path+'/suggestions/'+review.id+(save?'/decide':'/preview'),'POST',
        {expected_version:e.version,accept:selected('accept'),reject:selected('reject'),reason:reason||'预览'});
    }else{
      let n=1;while(e.entries['item'+n])n++;
      const target=key||'item'+n;
      if(!editing&&e.entries[target])throw Error(uiText("这个代号已在使用。需要修改时请点该项旁的修改按钮。"));
      result=await api(path+(save?'/edit':'/preview'),'POST',
        {base:e.version,changes:[{key:target,entry,why:reason||'预览'}],...(save?{reason}:{})});
    }
    if('edition' in result){location.assign(href(e.asset));return;}
    preview(result);
  }
  const status=<>{error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}{busy&&<p role="status">{uiText("处理中…")}</p>}</>;
  if(!id)return <div className="ongoing">
    <form className="pw-toolbar" onSubmit={ev=>{ev.preventDefault();void run(()=>load(query));}}>
      <input aria-label={uiText("找以前的工作")} placeholder={uiText("问题、模型、曾用说法")} value={query} onChange={ev=>search(ev.target.value)}/><button disabled={busy}>{uiText("查找")}</button>
    </form>{status}
    <section className="pw-panel">{rows.map(x=><a className="pw-row" key={x.asset} href={href(x.asset)}>
      <span><strong>{x.title}</strong>{x.reminders.map(r=><small key={r.key}>{r.date}　{r.text}</small>)}</span><span>{x.kind} · v{x.version}</span></a>)}
      {!busy&&!rows.length&&<p className="pw-empty">{uiText("这里还没有匹配的记录。可以先记一个问题，以后再补判断、分歧或模型。")}</p>}</section>
    {!archived&&<section className="pw-card"><h2>{uiText("开始跟踪")}</h2>
      <form className="pw-toolbar" onSubmit={ev=>{ev.preventDefault();void run(async()=>{
        const v=await api<Snapshot>(root,'POST',{kind,title,reason:'开始跟踪'});location.assign(href(v.edition.asset));
      });}}><select aria-label={uiText("记录类型")} value={kind} onChange={ev=>type(ev.target.value)}>{['长期问题','研究模型','预测复盘','研究方法'].map(k=><option key={k}>{k}</option>)}</select>
      <input aria-label={uiText("研究标题")} placeholder={uiText("想持续弄清什么？")} value={title} maxLength={120} onChange={ev=>name(ev.target.value)}/><button className="pw-primary" disabled={busy||!title.trim()}>{uiText("新建")}</button></form>
      <details><summary>{uiText("从 Excel 迁入")}</summary><p>{uiText("导入小型 .xlsx 跟踪表，最多 5 MiB、128 项。原件留在个人项目。可识别的四则运算在这里试算，其他公式交给 Excel。请先检查内容是否适合交给后续研究。")}</p>
        <input aria-label={uiText("选择工作簿")} type="file" accept=".xlsx" disabled={busy} onChange={ev=>{const f=ev.target.files?.[0];ev.target.value='';if(f)void run(()=>upload(f));}}/></details></section>}
  </div>;
  if(!e||!data)return <><a href={home}>{uiText("返回持续研究")}</a>{status}</>;
  const download='/api/v1/'+path+'/workbook?version='+e.version;
  return <div className="ongoing">
    <div className="pw-toolbar"><a href={home}>{uiText("← 全部跟踪")}</a><select aria-label={uiText("打开历史版本")} value={version||''} onChange={ev=>location.assign(href(e.asset,Number(ev.target.value)))}>
      <option value="">{uiText("当前采用")}</option>{history.map(h=><option key={h.version} value={h.version}>v{h.version} · {new Date(h.saved_at).toLocaleString(displayLocale)}</option>)}</select>
      <a href={projectUrl(project,'files')+'&ask=1&asset='+encodeURIComponent(data.ref.version_id)}>{uiText("带此版本去提问或研究 →")}</a></div>
    <h2>{e.title} · v{e.version}</h2><p>{version?(uiText("历史记录 ·") + " "):''}{e.reason}</p>
    {e.workbook&&<p><a href={download+'&original=true'}>{uiText("下载原表")}</a>　<a href={download}>{uiText("下载本版输入副本")}</a>{" " + uiText("仅回填原表数字格。请用 Excel 重算，新增判断和平台算式留在项目中。")}</p>}
    {links.map((l,i)=><p key={i}><a href={href(l.asset)}>{l.relation} · {l.item}</a>　{l.needs_review?uiText("所依赖的内容已有变化，待复核"):uiText("已关联")}</p>)}
    {writable&&<details><summary>{uiText("记一个方便以后查找的说法")}</summary><div className="pw-toolbar"><input aria-label={uiText("曾用说法")} value={alias} onChange={ev=>remember(ev.target.value)}/>
      <button disabled={busy||!alias.trim()} onClick={()=>void run(async()=>{await api(path+'/aliases','POST',{phrase:alias});tell('已记入项目查找，未加入研究正文。');remember('');})}>{uiText("记住")}</button></div></details>}
    <section className="pw-panel">{Object.entries(e.entries).map(([k,x])=><div className="pw-row" key={k}><span><strong>{k}　{x.text}</strong>
      <small>{[x.kind,x.period,x.expression,x.value??e.results[k],x.unit,x.review_on,x.kind==='excel_formula'?'请在 Excel 重算':''].filter(Boolean).join(' · ')}</small>
      {x.sources?.map((s,i)=><small key={i}>{s.source} · {s.location} · {s.version} {s.excerpt}</small>)}
      {x.links?.map((l,i)=><a key={i} href={href(l.asset,l.version)}>{l.relation} · v{l.version} {l.key}</a>)}</span>
      {writable&&<button onClick={()=>change(k,x)}>{uiText("修改") + " "}{k}</button>}</div>)}
      {!Object.keys(e.entries).length&&<p className="pw-empty">{uiText("可以先写一句判断，或者记下下次想查什么。")}</p>}</section>
    {writable&&<div className="pw-toolbar"><button onClick={()=>change('',{kind:'判断',text:''})}>{uiText("添加一项")}</button>
      {reviews.map(r=><button key={r.id} onClick={()=>{pick(r);choose({});why('');preview(undefined);}}>
        {r.origin.startsWith('task:')?uiText("研究任务"):r.origin==='researcher'?uiText("本人"):uiText("导入")}{" " + uiText("· 基于 v")}{r.proposal.base} · {r.pending.length?(uiText("待看") + " ")+r.pending.length:uiText("已处置")}</button>)}</div>}
    {writable&&<section id="ongoing-edit" className="pw-card pw-settings"><h2>{review?uiText("逐项审阅"):editing?(uiText("修改") + " ")+key:uiText("补充研究")}</h2>
      {review?<>{review.stale&&<p>{uiText("这是旧版建议。仍想采纳时，请在当前版本重新核对和编辑。")}</p>}
        {review.proposal.changes.map(x=><div key={x.key}><strong>{x.key}</strong><p>{uiText("目前") + " "}{show(e.entries[x.key])}</p><p>{uiText("建议") + " "}{show(x.entry)}</p><p>{x.why}</p>
          {x.entry?.sources?.map((s,i)=><p key={i}>{s.source} · {s.version} · {s.location}　{s.excerpt}</p>)}
          {review.pending.includes(x.key)?<select aria-label={(uiText("处置") + " ")+x.key} value={choices[x.key]||''} onChange={ev=>{choose({...choices,[x.key]:ev.target.value});preview(undefined);}}>
            <option value="">{uiText("暂留")}</option><option value="accept" disabled={review.stale}>{uiText("采纳")}</option><option value="reject">{uiText("不采纳")}</option></select>:
            review.decisions.filter(d=>d.item===x.key).map(d=><small key={d.item}>{d.choice==='accept'?uiText("已采纳"):uiText("未采纳")} · {d.reason}</small>)}</div>)}</>:
        <div className="ongoing-fields" onChange={()=>preview(undefined)}>
          <label>{uiText("代号，留空自动生成")}<input disabled={!!editing} placeholder={uiText("算式可引用英文代号，如 revenue")} value={key} onChange={ev=>select(ev.target.value)}/></label>
          <label>{uiText("类型")}<input value={entry.kind} onChange={ev=>edit({...entry,kind:ev.target.value})}/></label>
          <label className="wide">{uiText("内容")}<textarea value={entry.text} onChange={ev=>edit({...entry,text:ev.target.value})}/></label>
          <label>{uiText("期间")}<input value={entry.period||''} onChange={ev=>edit({...entry,period:ev.target.value})}/></label>
          <label>{uiText("回看日期")}<input type="date" value={entry.review_on||''} onChange={ev=>edit({...entry,review_on:ev.target.value||null})}/></label>
          <label>{uiText("输入值（25% 填 0.25）")}<input value={entry.value??''} onChange={ev=>edit({...entry,value:ev.target.value||null})}/></label>
          <label>{uiText("单位")}<input value={entry.unit||''} onChange={ev=>edit({...entry,unit:ev.target.value})}/></label>
          <label className="wide">{uiText("或填四则算式")}<input placeholder={uiText("例如 revenue * margin")} value={entry.expression??''} onChange={ev=>edit({...entry,expression:ev.target.value||null})}/></label>
          {entry.sources?.map((s,i)=><fieldset className="wide" key={i}><legend>{uiText("依据") + " "}{i+1}</legend>
            {(['source','version','location','excerpt'] as const).map(f=><label key={f}>{{source:'原件名称或链接',version:'版本或披露日',location:'页、表或段落',excerpt:'原文摘录（可选）'}[f]}
              <input value={s[f]||''} onChange={ev=>edit({...entry,sources:entry.sources?.map((old,j)=>i===j?{...old,[f]:ev.target.value}:old)})}/></label>)}
            <button onClick={()=>{edit({...entry,sources:entry.sources?.filter((_,j)=>j!==i)});preview(undefined);}}>{uiText("移除此依据")}</button></fieldset>)}
          <button onClick={()=>{edit({...entry,sources:[...(entry.sources||[]),{source:'',version:'',location:''}]});preview(undefined);}}>{uiText("添加依据")}</button>
          <label className="wide">{uiText("关联本项目的已采用版本")}<select value="" onChange={ev=>{const x=rows.find(r=>r.asset===ev.target.value);if(x)edit({...entry,links:[...(entry.links||[]),{asset:x.asset,version:x.version,relation:x.title.slice(0,100)}]});}}>
            <option value="">{uiText("选择要引用的问题或模型")}</option>{rows.filter(x=>x.asset!==id).map(x=><option value={x.asset} key={x.asset}>{x.title} v{x.version}</option>)}</select></label>
          {entry.links?.map((l,i)=><button key={i} onClick={()=>{edit({...entry,links:entry.links?.filter((_,j)=>i!==j)});preview(undefined);}}>{uiText("移除关联") + " "}{l.relation} v{l.version}</button>)}
        </div>}
      <label>{uiText("本次理由")}<input value={reason} onChange={ev=>why(ev.target.value)}/></label>
      <div className="pw-toolbar"><button disabled={busy} onClick={()=>void run(()=>apply(false))}>{uiText("预览影响")}</button>
        <button className="pw-primary" disabled={busy||!reason.trim()||!impact} onClick={()=>void run(()=>apply(true))}>{uiText("确认保存")}</button></div>
      {impact&&<div role="status"><strong>{uiText("尚未保存")}</strong>{!review&&<p>{show(e.entries[key])} → {show(entry)}</p>}{Object.entries(impact.affected_results).map(([k,d])=><p key={k}>{k}　{d.before??uiText("无")} → {d.after??uiText("无")} {d.unit_after}</p>)}
        {!Object.keys(impact.affected_results).length&&<p>{uiText("可复算的结果没有变化。请另外核对定性判断和 Excel 公式。")}</p>}</div>}
    </section>}{status}</div>;
}
