import { uiText, displayLocale } from '../../i18n/locale';
import {useState} from 'react'
import {ArrowLeft,FileSpreadsheet,Save,ShieldCheck} from 'lucide-react'
import {Title} from './Overview'
import {useDesk,SourceButton} from './workspace'
import {asSource,readEntry,textOf,includes,status,type FileData,type Source,type Entry} from './records'
import {loadBook} from './sheets/workbook'
import {category as cashCategory} from './cashReport'
import {fmt,positive} from './cashOutlook'
import {empty,category,compare,stress,summary,bridgeRows,heads,fields,cells,readBudget,priorResult,reviewDraft,flip,direction,type CaseData} from './budgetBridge'
import {budgetWorkbook} from './budgetWorkbook'
import './budget.css'

const fieldLabels=[uiText("A 购建"),uiText("A 经营现金"),uiText("B 购建"),uiText("B 经营现金"),uiText("基期一缺口")]
function safe<T,>(fn:()=>T){try{return fn()}catch(e){return textOf(e)}}
export default function BudgetPanel(){
  const d=useDesk()
  const [p,set]=useState(empty),[busy,wait]=useState(false),[error,fail]=useState('')
  const [file,load]=useState<FileData>(),[sheet,page]=useState(0),[addresses,point]=useState(cells)
  const [unit,scale]=useState('亿美元'),[book,pick]=useState(''),[ref,select]=useState(''),[q,search]=useState('')
  const [parent,base]=useState<Entry>(),[saved,save]=useState<Entry>(),[prior,choose]=useState('')
  const [dirty,mark]=useState(false)
  const update=(part:Partial<CaseData>)=>{set(old=>({...old,...part}));mark(true);save(undefined);fail('')}
  const objects=d.entries.filter(x=>x.kind==='subject')
  const books=d.entries.filter(x=>x.kind==='sheet').sort((a,b)=>Number(b.links.includes(p.subject))-Number(a.links.includes(p.subject)))
  const earlier=d.entries.filter(x=>x.kind==='document'&&x.category===category)
  const forecasts=d.entries.filter(x=>x.kind==='document'&&x.category===cashCategory&&x.links.includes(p.subject))
  const candidates=d.entries.filter(x=>x.kind!=='subject'&&!x.archived&&x.category!==category&&
    (q?includes(q,x.title,x.brief,x.tags.join(' ')):p.subject&&x.links.includes(p.subject)&&['claim','document','forecast'].includes(x.kind)))
    .sort((a,b)=>Number(b.kind==='claim')-Number(a.kind==='claim'))
  const c=safe(()=>compare(p)),s=typeof c==='string'?null:safe(()=>stress(p,c))
  const calc=typeof s==='string'?null:s,impact=calc?.result
  const unlocked=!d.locked&&!d.ro&&!busy
  const changed=[p.book,p.base,...p.refs].filter((r):r is Source=>!!r&&d.entries.some(x=>x.id===r.id&&String(x.revision)!==r.version))
  async function act(fn:()=>Promise<void>){
    if(busy)return
    fail('');wait(true)
    try{await fn()}catch(e){fail(textOf(e))}finally{wait(false)}
  }
  async function get(id:string,initial=false){
    const entry=d.entries.find(e=>e.id===id)
    if(!entry)throw Error(uiText("请先选择一份当前项目的记录。"))
    const revision=initial?1:entry.revision
    const v=await readEntry(d.p,id,revision)
    if(v.revision!==revision||v.id!==entry.id||v.kind!==entry.kind||!v.digest||
      revision===entry.revision&&v.digest!==entry.digest)throw Error(uiText("文件版本已变，请核对后再用。"))
    return v
  }
  const available=file?loadBook(file.data).sheets:[]
  function reset(data:CaseData,edition?:Entry){
    if(dirty&&!window.confirm(uiText("将替换未保存的试算，是否继续？")))return
    set(data);mark(false);base(edition);save(edition);fail('');load(undefined);pick('');choose('');search('');select(edition?.id||'')
  }
  async function restore(){
    const row=await get(ref,true)
    const old=row.data.budgetCase as CaseData
    if(!old||old.versions?.length!==2||old.values?.length!==fields.length||!objects.some(o=>o.id===old.subject)||
      ![0,1].includes(old.side)||!Array.isArray(old.refs)||old.refs.length>20)throw Error(uiText("未找到完整的复核初版或原研究对象。"))
    stress(old,compare(old));reset(old,row)
  }
  function sourceHelp(r:Source){return <div className="bd-ref"><SourceButton s={r}/><small>{r.locator}</small></div>}
  return <div className="adk-page bd-page">
    <Title title={uiText("年度资金复核")} crumb={uiText("跟踪与复盘 / 预算差异")}>
      <button className="adk-btn adk-border" onClick={()=>d.go('track')}><ArrowLeft/>{uiText("跟踪与复盘")}</button>
      <button className="adk-btn adk-border" disabled={busy} onClick={()=>reset(empty())}>{uiText("新建复核")}</button>
    </Title>
    <div className="bd-row">
      <label>{uiText("研究对象")}<select className="adk-input" aria-label={uiText("预算研究对象")} disabled={busy||!!p.subject} value={p.subject} onChange={e=>update({subject:e.target.value,name:objects.find(x=>x.id===e.target.value)?.title.slice(0,90)||''})}>
        <option value="">{uiText("选择公司或项目对象")}</option>{objects.map(x=><option key={x.id} value={x.id}>{x.title}</option>)}</select></label>
      <label>{uiText("预算年份")}<input aria-label={uiText("预算年份")} className="adk-input bd-year" value={p.year} disabled={busy||!!p.base||!!p.book} maxLength={4} placeholder="YYYY" onChange={e=>update({year:e.target.value})}/></label>
      {!!earlier.length&&<><span className="adk-grow"/><select className="adk-input" aria-label={uiText("已存年度复核")} value={ref} onChange={e=>select(e.target.value)}><option value="">{uiText("恢复已存复核")}</option>
      {earlier.map(r=><option key={r.id} value={r.id}>{r.title} · {new Date(r.updated_at).toLocaleString(displayLocale)}</option>)}</select>
      <button className="adk-btn adk-border" disabled={busy||!ref} onClick={()=>void act(restore)}>{uiText("载入复核初版")}</button></>}
    </div>
    {error&&<p role="alert">{error}</p>}
    {!!changed.length&&<p className="bd-warn">{uiText("已引用的") + " "}{changed.length}{" " + uiText("份资料有新版。此处保留原版本，请核对后更新。")}</p>}
    {p.subject&&<fieldset disabled={busy} className="bd-layout">
      <div className="bd-stack">
      <section className="adk-panel">
        <h2>{uiText("两版预算为什么不一样") + " "}<small>{uiText("亿美元")}</small></h2>
        <p>{uiText("使用已保存的工作簿，或手填同一年度的两版金额。正缺口表示经营现金不足。")}</p>
        <div className="bd-row">
          <select aria-label={uiText("预算工作簿")} className="adk-input" value={book} onChange={e=>{pick(e.target.value);load(undefined)}}>
            <option value="">{uiText("选择预算工作簿")}</option>{books.map(b=><option key={b.id} value={b.id}>{b.title} · v{b.revision}</option>)}</select>
          <button className="adk-btn adk-border" disabled={!book||busy} onClick={()=>void act(async()=>{
            const v=await get(book)
            loadBook(v.data);page(0);point(cells);load(v)
          })}>{uiText("查看取值位置")}</button>
        </div>
        {file&&<div className="bd-pick">
          <div className="bd-row"><select aria-label={uiText("取值工作表")} className="adk-input" value={sheet} onChange={e=>page(Number(e.target.value))}>{available.map((v,i)=><option key={v.id} value={i}>{v.name}</option>)}</select>
          <select className="adk-input" aria-label={uiText("工作簿金额单位")} value={unit} onChange={e=>scale(e.target.value)}><option value="亿美元">{uiText("亿美元")}</option><option value="百万美元">{uiText("百万美元")}</option></select></div>
          <p>{uiText("核对原表的公司、年份、列标题和行名。单元格可改，缺口可空。缺口按购建减经营现金输入。")}</p>
          <div className="bd-cells">{addresses.map((a,i)=>{
            const tab=available[sheet],cell=tab.cells[a]
            return <label key={i}>{fieldLabels[i]}<input className="adk-input" aria-label={fieldLabels[i]+uiText("单元格")} value={a} onChange={e=>point(addresses.map((v,j)=>j===i?e.target.value.toUpperCase().trim():v))}/>
            <small>{a?tab.cells['A'+a.replace(/^[A-Z]+/,'')]?.raw:''}</small><small>{cell?.raw}</small></label>
          })}</div>
          <button className="adk-btn adk-border" disabled={busy} onClick={()=>void act(async()=>{
            const v=readBudget(file,sheet,addresses,unit)
            if(!v.year&&!p.year)throw Error(uiText("工作表 A1 未标明年份，请先填写预算年份。"))
            if(p.year&&v.year&&p.year!==v.year)throw Error(uiText("预算年份与工作表不符。"))
            update({...v,year:v.year||p.year,refs:p.refs.filter(r=>r.id!==file.id)});load(undefined)
          })}>{uiText("按公式带入")}</button>
        </div>}
        {p.book&&<>{sourceHelp(p.book)}<button className="adk-btn adk-quiet" onClick={()=>update({book:undefined})}>{uiText("解除绑定后手改")}</button></>}
        <div className="bd-table"><table><thead><tr><th>{uiText("方案")}</th><th>{uiText("经营现金")}</th><th>{uiText("购建付现")}</th><th>{uiText("缺口")}</th></tr></thead>
        <tbody>{p.versions.map((v,i)=><tr key={i}>
          {(['title','oc','cap'] as const).map((key,k)=><td key={key}><input className="adk-input" disabled={!!p.book||busy} maxLength={k?25:45}
            aria-label={(i?'B':'A')+['方案名称','经营现金','购建'][k]} value={v[key]} onChange={e=>update({versions:p.versions.map((x,j)=>j===i?{...v,[key]:e.target.value}:x)})}/></td>)}
          <td><b>{typeof c==='string'?'—':fmt(c.rows[i].gap)}</b></td></tr>)}</tbody></table></div>
        {typeof c==='string'?<p>{c}</p>:<div className="bd-explain">{summary(p,c)}</div>}
      </section>
      <section className="adk-panel">
        <h2>{uiText("换一个基期，方向会变吗")}</h2>
        <p>{uiText("用上年缺口作标尺。基期二可从同一对象的上年第四季度预测初版读取全年余量，反转符号并换算成亿美元。")}</p>
        <div className="bd-row">{(['prior','second'] as const).map((k,i)=><label key={k}>{uiText("基期")}{['一','二'][i]}{uiText("缺口")}<input className="adk-input bd-base" value={p[k]} placeholder={uiText("待核")} disabled={busy||(i?!!p.base:!!p.book&&!!p.boundPrior)} onChange={e=>update({[k]:e.target.value})}/></label>)}</div>
        {!!forecasts.length&&<div className="bd-row"><select className="adk-input" aria-label={uiText("上年预测")} value={prior} onChange={e=>choose(e.target.value)}><option value="">{uiText("选择上年预测")}</option>
        {forecasts.map(v=><option key={v.id} value={v.id}>{v.title}</option>)}</select>
        <button className="adk-btn adk-border" disabled={busy||!prior} onClick={()=>void act(async()=>{
          const v=await get(prior,true)
          update({second:priorResult(v,p),base:asSource(v),refs:p.refs.filter(r=>r.id!==v.id)})
        })}>{uiText("带入全年缺口")}</button></div>}
        {p.base&&<><SourceButton s={p.base}/><button className="adk-btn adk-quiet" onClick={()=>update({base:undefined,second:''})}>{uiText("移除基期二")}</button></>}
        {typeof c!=='string'&&<>
          <div className="bd-table"><table><thead><tr>{[heads[0],...heads.slice(-2)].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{bridgeRows(p,c).map((row,i)=><tr key={i}><td>{row[0]}</td><td>{row[4]}</td><td>{row[5]}</td></tr>)}</tbody></table></div>
          {c.rows.map((r,i)=>flip(c,r.gap)&&<div className="bd-warn" key={i}>「{p.versions[i].title}{uiText("」换基期后方向反转。沿用该方案购建，经营现金需达到") + " "}{fmt(r.cap.minus(c.second!))}{" " + uiText("才能追平基期二。")}</div>)}
        </>}
      </section>
      <section className="adk-panel"><h2>{uiText("原判断与反证") + " "}<small>{uiText("选中后保留当前版本")}</small></h2>
        <p>{uiText("默认列出关联判断和文稿。搜索可查找本项目的其他记录。多个版本或同源资料不能当作独立证据。")}</p>
        <input className="adk-input" placeholder={uiText("搜索项目文稿、预测与判断")} aria-label={uiText("查找反证")} value={q} onChange={e=>search(e.target.value)}/>
        {p.refs.map(r=><div className="bd-row" key={r.id}><SourceButton s={r}/><button className="adk-btn adk-quiet" onClick={()=>update({refs:p.refs.filter(x=>x.id!==r.id)})}>{uiText("移除引用")}</button></div>)}
        <div className="bd-list">{candidates.filter(e=>![p.book,p.base,...p.refs].some(v=>v?.id===e.id)).slice(0,16).map(e=>
          <article key={e.id}><div><strong>{e.title}</strong><small>{status[e.state]} · v{e.revision}</small><p>{e.brief||e.forecast?.basis}</p></div>
            <button className="adk-btn adk-border" aria-label={uiText("引用")+e.title} disabled={p.refs.length>=20} onClick={()=>update({refs:[...p.refs,asSource(e)]})}>{uiText("引用")}</button></article>)}</div>
      </section>
      </div>
      <section className="adk-panel bd-side">
        <h2>{uiText("追加项目要付多少现金")}</h2>
        <p>{uiText("只填原预算以外的变化。各项须互斥，未核实可留空，明确无影响才填 0。")}</p>
        <div className="bd-choice">{p.versions.map((v,i)=><button key={i} aria-pressed={p.side===i} onClick={()=>update({side:i})}>{v.title}</button>)}</div>
        {fields.map(([name,u,hint],i)=><label className="bd-field" key={name}>
          <div>{name}<small>{hint}</small></div>
          <input className="adk-input" aria-label={name} placeholder={uiText("待核")} maxLength={24} value={p.values[i]} onChange={e=>update({values:p.values.map((x,j)=>i===j?e.target.value:x)})}/><span>{u}</span>
        </label>)}
        {typeof s==='string'?<p role="alert">{s}</p>:impact?<div className="bd-explain" role="status">{uiText("设备与工程") + " "}{fmt(impact.total)}{" " + uiText("→ 自购") + " "}{fmt(impact.owned)}{" " + uiText("→ 新增付现") + " "}{fmt(impact.extra)}
          <br/>{uiText("调整后缺口") + " "}<b>{fmt(impact.gap)}</b>{" " + uiText("亿美元，较预算变化") + " "}{positive(impact.impact)}。
          <br/>{uiText("不计应付与预付时间差，缺口变化") + " "}{positive(impact.beforeTiming)}。
          <br/>{uiText("完全覆盖需新增经营回款") + " "}{fmt(impact.required)}。
          {typeof c!=='string'&&c.second&&<>{" " + uiText("比基期二")}{direction(impact.gap.minus(c.second))}。</>}
        </div>:<div className="bd-warn">{uiText("还有") + " "}{calc?.missing.length??fields.length}{" " + uiText("项待核，暂不计算追加后的总缺口。可以先保存分歧和取证计划。")}</div>}
        <label>{uiText("反方意见与待核事项")}<textarea className="adk-input" value={p.note} maxLength={1800} rows={5} placeholder={uiText("记录假设来源、尚缺证据和什么会让你改变判断。")} onChange={e=>update({note:e.target.value})}/></label>
        <div className="bd-row">
          {!saved?<button className="adk-btn adk-primary" disabled={!unlocked||typeof c==='string'||!calc||!p.note.trim()||!p.versions.every(v=>v.title.trim())||!(p.book||p.refs.length)} onClick={()=>void act(async()=>{
            if(typeof c==='string'||!calc)return
            const entry=await d.create(reviewDraft(p,c,calc,parent&&asSource(parent)),false)
            base(entry);save(entry);select(entry.id);mark(false)
          })}><Save/>{uiText("另存复核稿")}</button>:<>
            <button className="adk-btn adk-primary" onClick={()=>d.open(saved)}>{uiText("查看复核稿")}</button>
            <button className="adk-btn adk-border" disabled={!unlocked} onClick={()=>void act(async()=>{await d.create(budgetWorkbook(d.p,p,saved))})}><FileSpreadsheet/>{uiText("生成公式工作簿")}</button>
            <button className="adk-btn adk-border" disabled={!unlocked} onClick={()=>d.go('cycle','verify-'+saved.id)}><ShieldCheck/>{uiText("准备独立复核")}</button>
          </>}
        </div>
        {!saved&&<small>{uiText("请填写年份、金额与意见，并绑定工作簿或至少一项引用。新稿不会改写原始模型。")}</small>}
        {error&&<p role="alert">{error}</p>}
      </section>
    </fieldset>}
  </div>
}
