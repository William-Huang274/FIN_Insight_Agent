import { uiText } from '../i18n/locale';
import {OriginalPage} from './OriginalPage'
import {ArchiveUpload} from './ArchiveUpload'
import {useSearchParams} from 'react-router'
import {useEffect,useState,type ReactNode} from 'react'
import {Archive,ArrowUpRight,FileDown,Search,ShieldCheck,ChevronRight} from 'lucide-react'
import {assetRequest} from '../api/assetWorkspace'
import {desk,link} from '../api/desk'
import type {TraceAction} from './evidence'
import './research-archive.css'

const labels:Record<string,string>={disclosure:uiText("监管原文"),third_party:uiText("其他来源"),verified:uiText("结构化披露"),derived:uiText("披露值衍生"),scenario:uiText("情景试算"),calculated:uiText("计算 · 待核口径"),project_fact:uiText("项目披露"),project_input:uiText("项目输入"),check:uiText("待核数据"),quoted:uiText("原表取值 · 待核"),external_value:uiText("第三方取值")}
type Row={purpose?:string;tags?:string[];key:string;title:string;kind:string;url:string;period:string;value?:string;unit:string;issuer:string;grade:string;at:string;publication:string;origin:string;file?:{size:number;matched_at?:string};allowed:boolean;permitted:boolean;policy:string}
type Op={value_decimal:string;source_id?:string;quote?:string;assumption_note?:string;relationship?:string;original_value?:string;project_input?:{title:string;url:string;revision:number;period:string;unit:string}}
type Full=Row&{versions?:Row[];inputs:Row[];uses:{thread:string;run:string;at:string}[];pin?:Op['project_input'];item:{passage?:string;expression?:string;rationale?:string;company?:string;form?:string;metric_id?:string;operands?:Record<string,Op>}}
type Page={rows:Row[];next_offset:number|null}
const base=(p:string)=>desk(p)+'/fields/archive'
// Do not round source decimals through a JavaScript Number.
function digits(v:string,shift=0){
 const m=/^(-?)(\d+)(?:\.(\d+))?$/.exec(v)
 if(!m)return v
 const whole=m[2].padStart(shift+1,'0'),cut=whole.length-shift
 const fraction=(whole.slice(cut)+(m[3]||'')).replace(/0+$/,'')
 return m[1]+whole.slice(0,cut).replace(/^0+(?=\d)/,'').replace(/\B(?=(\d{3})+(?!\d))/g,',')+(fraction?'.'+fraction:'')
}
const large=(r:Row)=>r.unit==='USD'&&/^-?\d{9,}(?:\.\d+)?$/.test(r.value||'')
const amount=(r:Row)=>r.value==null?'':large(r)?digits(r.value,8)+' 亿美元':digits(r.value)+' '+r.unit
const fixed=(pin:Op['project_input'])=>pin?.url.startsWith('/workspace/projects?')?<a href={pin.url} target="_blank" rel="noopener">{pin.title} · {pin.period}{" " + uiText("· 第") + " "}{pin.revision}{" " + uiText("版 ↗")}</a>:null
function Detail({p,row,ro,update}:{p:string;row:Full;ro:boolean;update:()=>void}){
 const [busy,set]=useState(false),[error,fail]=useState('')
 const [purpose,describe]=useState(row.purpose||''),[tags,tag]=useState((row.tags||[]).join('，')),[edit,toggle]=useState(false)
 async function metadata(){set(true);fail('');try{await assetRequest(base(p)+'/'+row.key+'/description','POST',{purpose,tags:tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean)});toggle(false);update()}catch(e){fail((e as Error).message)}finally{set(false)}}
 const x=row.item
 async function change(){set(true);fail('');try{await assetRequest(base(p)+'/'+row.key+'/permission','POST',{allowed:!row.permitted});update()}catch{fail(uiText("未能更新，请重新核对项目权限。"))}finally{set(false)}}
 return <article className="ra-detail">
 <small>{labels[row.grade]} · {row.publication?(uiText("发布于") + " ")+row.publication:(uiText("收录于") + " ")+row.at.slice(0,10)}</small>
 <h2>{row.title}</h2><p>{[row.issuer,row.period,x.form].filter(Boolean).join(' · ')}</p>
 {row.kind==='document'&&<section><h3>{uiText("研究用途")}</h3>{edit?<div className="archive-meta"><textarea aria-label={uiText("研究用途")} maxLength={1200} value={purpose} onChange={e=>describe(e.target.value)}/><input aria-label={uiText("用途标签")} value={tags} onChange={e=>tag(e.target.value)}/><button disabled={busy||!purpose.trim()} onClick={metadata}>{uiText("保存用途")}</button><button onClick={()=>toggle(false)}>{uiText("取消")}</button></div>:<><p>{row.purpose||uiText("此材料尚未记录研究用途。")}</p><small>{row.tags?.join(' · ')}</small>{!ro&&<button onClick={()=>toggle(true)}>{uiText("编辑用途与标签")}</button>}</>}{row.file&&<details><summary>{uiText("预览归档原件")}</summary><ArchiveOriginal url={'/api/v1/'+base(p)+'/'+row.key+'/file'}/></details>}</section>}
 {amount(row)&&<strong className="ra-number">{amount(row)}</strong>}
 {large(row)&&<details><summary>{uiText("查看原始美元金额")}</summary>{digits(row.value!)} USD</details>}
 {x.expression&&<><h3>{uiText("怎么算的")}</h3><code>{x.expression}</code>{x.rationale&&!x.rationale.startsWith('financial-row-v1 ')&&<p>{x.rationale}</p>}
 {Object.entries(x.operands||{}).map(([k,v])=><section key={k}><b>{k} = {digits(String(v.value_decimal))} {v.project_input?.unit}</b> {v.relationship==='revised'?(uiText("调整自") + " ")+v.original_value:v.relationship==='reuse'?uiText("沿用项目值"):v.relationship==='independent'?uiText("独立估算"):v.assumption_note?uiText("情景输入"):''}
 {fixed(v.project_input)}{v.assumption_note&&<p>{v.assumption_note}</p>}{v.quote&&<blockquote>{v.quote}</blockquote>}</section>)}</>}
 {fixed(row.pin)}
 {!!row.versions?.length&&<details><summary>{uiText("同口径的其他披露值 · 核对变更")}</summary>{row.versions.map(v=><a key={v.key} target="_blank" rel="noopener" href={v.url}>{v.publication} · {amount(v)} ↗</a>)}</details>}
 {row.origin&&<a href={row.origin} target="_blank" rel="noopener noreferrer">{uiText("发布方页面 ↗")}</a>}
 {row.file?.matched_at&&<p>{uiText("这份副本于") + " "}{row.file.matched_at.slice(0,10)}{" " + uiText("重新取得，已核对所引段落。原会话读取时的文件字节未留存。")}</p>}
 {row.file&&<a href={'/api/v1/'+base(p)+'/'+row.key+'/file'} download><FileDown size={16}/> {row.file.matched_at?uiText("下载核对副本"):uiText("下载归档原件")} · {row.file.size.toLocaleString()}{" " + uiText("字节")}</a>}
 {x.passage&&<><h3>{uiText("已读原文")}{!row.file?(" " + uiText("· 仅保存片段")):''}</h3><div className="ra-text">{x.passage}</div></>}
 {!!row.inputs.length&&<><h3>{uiText("上游材料与计算")}</h3>{row.inputs.map(r=><a key={r.key} href={r.url} target="_blank" rel="noopener">{r.title} · {r.period} {amount(r)} ↗</a>)}</>}
 <section><b><ShieldCheck size={16}/> {row.allowed?uiText("允许 Agent 按此版本复用"):uiText("尚未开放复用")}</b>
 {row.policy==='blocked'?<p>{uiText("有输入无法完整追溯，保留本次记录，暂不可授权。")}</p>:<>
 {row.permitted&&!row.allowed&&<p>{uiText("仍有上游材料未获准复用，或当前项目不可用。")}</p>}
 <button disabled={ro||busy} onClick={change}>{row.permitted?uiText("停止复用"):uiText("允许 Agent 使用此记录")}</button></>}
 {error&&<p role="alert">{error}</p>}</section>
 <h3>{uiText("来自哪些会话")}</h3>{row.uses.map(u=><a key={u.thread+u.run} href={'/workspace/assistant?thread='+encodeURIComponent(u.thread)} target="_blank" rel="noopener">{new Date(u.at).toLocaleString()}{" " + uiText("· 打开原会话 ↗")}</a>)}
 </article>
}

function ArchiveOriginal({url}:{url:string}){const [open,show]=useState(false);return open?<OriginalPage url={url}/>:<button onClick={()=>show(true)}>{uiText("读取原件")}</button>}

export function ArchiveList({p,docs,thread='',run='',term='',launch,ro=false,rev=''}:{p:string;docs:boolean;thread?:string;run?:string;term?:string;launch?:(url:string,title:string)=>void;ro?:boolean;rev?:string}){
 const [params]=useSearchParams(),mini=!!launch
 const [q,find]=useState(''),[grade,filter]=useState(''),[offset,page]=useState(0),[tick,bump]=useState(0)
 const [selected,choose]=useState(mini?'':params.get('record')||'')
 const [data,list]=useState<Page>(),[row,display]=useState<Full>(),[error,fail]=useState(''),[detailError,missing]=useState(false)
 const group=docs?'documents':'numbers'
 useEffect(()=>{page(0)},[term,thread])
 useEffect(()=>{let live=true;fail('')
 const timer=setTimeout(()=>assetRequest<Page>(base(p)+'?'+new URLSearchParams({group,thread,run,q:term||q,grade,offset:String(offset)})).then(v=>{if(live&&Array.isArray(v.rows)){list(v)}}).catch(()=>{if(live){list(undefined);display(undefined);fail(uiText("暂时无法读取研究归档。"))}}),150)
 return()=>{live=false;clearTimeout(timer)}},[p,group,thread,run,q,term,grade,offset,tick,rev])
 const key=selected||data?.rows[0]?.key
 useEffect(()=>{let live=true;missing(false)
 if(!mini&&key)assetRequest<Full>(base(p)+'/'+key).then(v=>{if(live)display(v)}).catch(()=>{if(live){display(undefined);missing(true)}})
 return()=>{live=false}},[p,key,tick,mini])
 useEffect(()=>{const f=()=>{if(document.visibilityState==='visible')bump(n=>n+1)};window.addEventListener('finsight-identity-restored',f);return()=>window.removeEventListener('finsight-identity-restored',f)},[mini])
 const rows=data?.rows||[],more=data?.next_offset
 const entries=(rr:Row[])=>rr.map(r=><button key={r.key} className="ra-row" aria-pressed={!mini&&r.key===key} onClick={()=>launch?launch(r.url,r.title):choose(r.key)}><small>{labels[r.grade]} · {r.period||r.publication||r.at.slice(0,10)} · {r.allowed?uiText("可复用"):uiText("仅留存")}</small>{r.issuer&&<small> · {r.issuer}</small>}<b>{docs&&r.purpose?r.purpose:r.title}</b>{r.purpose&&<span>{docs?r.title:r.purpose}</span>}{!!r.tags?.length&&<small>{r.tags.join(" · ")}</small>}{amount(r)|| (r.file?.matched_at?uiText("已存核对副本"):r.file?uiText("已存原件"):uiText("已存片段"))} <ChevronRight size={14}/></button>)
 return <div className={'ra '+(mini?'ra-mini':'')}>
 {!mini&&docs&&!ro&&<ArchiveUpload project={p} done={k=>{choose(k);page(0);bump(n=>n+1)}}/>}
 {!mini&&<div className="ra-filters"><Search size={16}/><input aria-label={uiText("搜索研究归档")} placeholder={docs?uiText("用途、标签、公司或文件名"):uiText("公司、科目、期间或来源")} value={q} onChange={e=>{find(e.target.value);page(0);choose('')}}/><select aria-label={uiText("归档分类")} value={grade} onChange={e=>{filter(e.target.value);page(0);choose('')}}><option value="">{uiText("全部分类")}</option>{Object.keys(labels).filter(g=>docs===['disclosure','third_party'].includes(g)).map(g=><option key={g} value={g}>{labels[g]}</option>)}</select>
 {(thread||run)&&<a href={link(p,docs?'library':'database',{archive:'1'})}>{uiText("查看全项目")}</a>}<button onClick={()=>bump(n=>n+1)}>{uiText("刷新")}</button></div>}
 <div className="ra-grid"><div className="ra-list">{error||(!data?uiText("正在读取归档…"):!rows.length?uiText("没有匹配的归档记录。"):mini?Array.from(new Set(rows.map(r=>r.grade))).map(g=><details key={g}><summary>{labels[g]}</summary>{entries(rows.filter(r=>r.grade===g))}</details>):entries(rows))}
 {(offset>0||more!=null)&&<div><button disabled={!offset} onClick={()=>{page(Math.max(0,offset-32));choose('')}}>{uiText("上一页")}</button><button disabled={more==null} onClick={()=>{page(more!);choose('')}}>{uiText("下一页")}</button></div>}</div>
 {!mini&&(row&&row.key===key?<Detail key={key} p={p} row={row} ro={ro} update={()=>bump(n=>n+1)}/>:<p>{detailError?uiText("记录已不可读，请核对来源及项目权限。"):key?uiText("正在核对来源…"):uiText("选择左侧记录查看详情。")}</p>)}</div></div>
}

export function ArchiveTabs({p,docs,ro,children,controlled=false}:{p:string;docs:boolean;ro:boolean;children:ReactNode;controlled?:boolean}){
 const [params]=useSearchParams()
 const [on,show]=useState(params.has('archive')||params.has('record'))
 const [visited,visit]=useState(!on)
 useEffect(()=>{const archived=params.has('archive')||params.has('record');show(archived);if(!archived)visit(true)},[params.get('record'),params.get('archive')])
 return <>{!controlled&&<nav className="ra-tabs" aria-label={uiText("材料范围")}><button aria-pressed={!on} onClick={()=>{show(false);visit(true)}}>{docs?uiText("公共知识库"):uiText("公司财务与项目字段")}</button><button aria-pressed={on} onClick={()=>show(true)}><Archive size={16}/>{docs?uiText("研究归档"):uiText("研究取数与计算")}</button></nav>}
 {visited&&<div hidden={on}>{children}</div>}{on&&<ArchiveList p={p} docs={docs} ro={ro} thread={params.get('sourceThread')||''} run={params.get('sourceRun')||''}/>}</>
}

export function Changes({p,thread,run,actions,recorded}:{p:string;thread:string;run:string;actions:TraceAction[];recorded:boolean}){
 const logs=actions.filter(x=>x.run_id===run&&x.project_capture).map(x=>x.project_capture!)
 if(!recorded&&!logs.length)return null
 const args={archive:'1',sourceThread:thread,sourceRun:run}
 return <div className="ra-changes">{logs.some(x=>x.failed||x.blocked)&&<span>{uiText("运行时有未完整归档的内容，可在下方链接核对后续补录。")}</span>}
 <a target="_blank" rel="noopener" href={link(p,'library',args)}>{uiText("本轮材料") + " "}<ArrowUpRight size={13}/></a><a target="_blank" rel="noopener" href={link(p,'database',args)}>{uiText("本轮计算") + " "}<ArrowUpRight size={13}/></a></div>
}
