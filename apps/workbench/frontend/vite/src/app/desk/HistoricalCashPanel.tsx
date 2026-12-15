import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useState} from 'react'
import {ArrowLeft,FileUp,Save} from 'lucide-react'
import {Title} from './Overview'
import {useDesk} from './workspace'
import {readEntry,textOf,type Entry} from './records'
import {breakdown,category,code,compare,definitions,details,extractSeries,headers,historyDraft,metricNote,money,names,runHistory,stability,type Series,type Backtest} from './historicalCash'
import './cash-outlook.css'
import './historical-cash.css'

function Results({r}:{r:Backtest}){
  const [i,select]=useState(r.winner)
  const peak=Math.max(1,...r.test.flatMap(x=>[Math.abs(x.paths[i].net),Math.abs(x.net)]))
  const info=r.stats[i]
  const [oc,cap]=[r.test.reduce((s,x)=>s+Math.abs(x.paths[i].operating),0),r.test.reduce((s,x)=>s+Math.abs(x.paths[i].payment),0)]
  const chart=(v:number,tone:string)=><div title={money(v)} style={{height:Math.abs(v)*49/peak+'%',bottom:(v<0?50+v*49/peak:50)+'%',background:tone}}/>
  return <div className="co-left">
    <div className="adk-panel">
      <h2>{uiText("七种规则 · 点选查看偏差")}</h2>
      <p>{uiText("选型固定为") + " "}{code(r.winner)}{uiText("，查看其他规则不改变选型。误差越低越好，方向统计剔除零值。")}</p>
      <div className="co-scroll"><table><thead><tr>{headers.map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{compare(r).map(([title,...cells],j)=><tr key={j} data-chosen={i===j}>
          <td><button type="button" aria-pressed={i===j} onClick={()=>select(j)}>{title}{j===r.winner?(" " + uiText("· 选中")):''}</button></td>
          {cells.map((x,k)=><td key={k}>{x}</td>)}
        </tr>)}</tbody></table></div>
      <p>{metricNote}</p>
      <p aria-live="polite"><b>{code(i)}{" " + uiText("· 单季影响") + " "}</b>{stability(r,i)}</p>
      <details><summary>{uiText("规则、局限与资料范围")}</summary>{definitions.map(v=><p key={v}>{v}</p>)}
        <p>{uiText("首份 10-Q / 10-K 的财年累计金额还原自然单季。原件可在下方逐季查阅。收益、付款与资产交付可能跨期。验证期之前的历史用于提供滚动输入，不进行参数拟合。")}</p></details>
    </div>
    <section className="adk-panel">
      <h2>{code(i)}{" " + uiText("· 预测与实际余量")}</h2>
      <p>{uiText("百万美元") + " "}<span style={{color:'#435bcc'}}>{uiText("■ 预测")}</span>　<span style={{color:'#168072'}}>{uiText("■ 实际")}</span>{" " + uiText("零线上方为结余，下方为缺口。")}</p>
      <div className="hc-plot">{r.test.map(x=><div key={x.period}>{chart(x.paths[i].net,'#586fd4')}{chart(x.net,'#199685')}<small>{x.period}</small></div>)}</div>
      <p>{uiText("最大偏差发生在") + " "}{info.worst}{uiText("。整段经营现金和购建的平均绝对偏差分别为") + " "}{money(oc/r.test.length)}{" " + uiText("和") + " "}{money(cap/r.test.length)}{uiText("，两项可能相互抵销。")}</p>
      <div className="co-scroll"><table><thead><tr>{details.map(t=><th key={t}>{t}</th>)}</tr></thead><tbody>
        {breakdown(r,i).map(x=><tr key={x[0]} data-chosen={x[0]===info.worst}>{x.map((v,k)=><td key={k}>{v}</td>)}</tr>)}
      </tbody></table></div>
      <p>{uiText("余量偏差 = 实际 − 预测。购建高于预测时贡献为负。各列独立四舍五入。")}</p>
      <details><summary>{uiText("逐季输入和申报原件 ·") + " "}{r.series.rows.length}{" " + uiText("份")}</summary>
        <div className="co-scroll"><table><thead><tr>{['自然季','披露日','经营现金','毛购建','经营应付变动','收入'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{r.series.rows.map(x=><tr key={x.period}><td><a href={x.url} target="_blank" rel="noreferrer">{x.period} ↗</a></td>
          <td>{x.filed}</td>{x.actual.map((v,k)=><td key={k}>{money(v)}</td>)}</tr>)}</tbody></table></div>
      </details>
    </section>
  </div>
}
export default function HistoricalCashPanel({id}:{id:string}){
  const d=useDesk()
  const [series,set]=useState<Series[]>([]),[selected,pick]=useState(0),[note,edit]=useState('')
  const [saved,finish]=useState<Entry>(),[problem,fail]=useState(''),[busy,wait]=useState(false)
  const [file,choose]=useState(id)
  const reports=d.entries.filter(e=>e.kind==='document'&&e.category===category)
  const result=useMemo(()=>{
    if(!series.length)return
    try{
      const until=series.map(s=>s.rows.at(-1)!.period).sort()[0]
      return series.map(s=>runHistory(s,until))
    }catch(e){return textOf(e)}
  },[series])
  const runs=Array.isArray(result)?result:undefined,r=runs?.[selected]
  const restore=async(key:string)=>{
    wait(true);fail('')
    try{
      const e=await readEntry(d.p,key,1)
      const data=e.data.cashHistory as {version:number;series:Series[];note:string}
      if(e.kind!=='document'||e.category!==category||e.archived||e.id!==key||e.revision!==1||data?.version!==1||
        !Array.isArray(data.series)||!data.series.length||data.series.length>3||
        data.series.some(s=>!Array.isArray(s.rows)||s.rows.some(x=>!/^https:\/\/www\.sec\.gov\/Archives\//.test(x.url))))throw Error(uiText("无法恢复该版，请检查初版与权限。"))
      set(data.series);pick(0);edit(data.note);finish(e)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  useEffect(()=>{if(id)void restore(id)},[id])
  const load=async(files:File[])=>{
    if(!files.length)return
    wait(true);fail('')
    try{
      if(files.length>3)throw Error(uiText("一次至多选择三家公司。"))
      const values:Series[]=[]
      for(const f of files)values.push(await extractSeries(f))
      if(new Set(values.map(s=>s.cik)).size!==files.length)throw Error(uiText("请勿重复选择同一主体。"))
      if(note&&!saved&&!window.confirm(uiText("导入将替换当前回测与未保存意见。继续吗？")))return
      set(values);pick(0);edit('');finish(undefined);choose('')
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  const save=async()=>{
    if(!runs||busy)return
    wait(true);fail('')
    try{
      const draft=historyDraft(runs,note.trim())
      const links=d.entries.filter(e=>e.kind==='subject'&&runs.some(x=>x.series.name.toLowerCase().split(/[. ,]/)[0]===e.title.toLowerCase()))
      const entry=await d.create({...draft,values:{...draft.values,links:links.map(x=>x.id)}},false)
      finish(entry);choose(entry.id)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  return <div className="adk-page co-page hc-page">
    <Title title={uiText("历史模型验证")} crumb={uiText("跟踪与复盘 / 集团扩建现金")}>
      <button className="adk-btn adk-border" onClick={()=>d.go('track')}><ArrowLeft/>{uiText("返回跟踪")}</button>
    </Title>
    <section className="adk-panel">
      <div className="adk-row">
        <label className="adk-btn adk-primary"><FileUp/>{uiText("导入 SEC 财务数据")}<input type="file" multiple accept=".json" aria-label={uiText("导入公司事实文件")} disabled={busy||d.locked} hidden onChange={e=>{void load(Array.from(e.target.files||[]));e.target.value=''}}/></label>
        {!!reports.length&&<><select aria-label={uiText("已存回测")} className="adk-input" disabled={busy} value={file} onChange={e=>choose(e.target.value)}>
          <option value="">{uiText("从历史回测恢复…")}</option>{reports.map(e=><option value={e.id} key={e.id}>{e.title}</option>)}</select>
          <button className="adk-btn adk-border" disabled={!file||busy} onClick={()=>{if(!note||saved||window.confirm(uiText("替换未保存的复核意见？")))void restore(file)}}>{uiText("读取初版")}</button></>}
      </div>
      <p>{uiText("一次选择 1–3 份") + " "}<a href="https://www.sec.gov/search-filings/edgar-application-programming-interfaces" target="_blank" rel="noreferrer">SEC Company Facts ↗</a>{" " + uiText("原始 JSON。文件在浏览器内解析。保存时仅保留计算输入、原件定位与校验值。")}</p>
      <p>{uiText("初始历史 2019–2021　／　验证选型 2022–2024　／　滚动测试 2025Q1 至") + " "}{r?.until||uiText("共同末季")}{uiText("。每次只使用前一期披露时已知的数据，不能视作季初预测。")}</p>
      {busy&&<small role="status">{uiText("正在处理…")}</small>}
      {(problem||typeof result==='string')&&<p role="alert">{problem||String(result)}</p>}
    </section>
    {!r&&<section className="adk-panel"><h2>{uiText("本次验证什么")}</h2><p>{uiText("集团经营现金减毛购建。比较季节性、年度增速、付款趋势、收入和经营性应付对单季余量估计的作用。限 1 月或 7 月起始财年，金额为百万美元。遇到不完整的可比数据会停止。")}</p>{definitions.map(x=><p key={x}>{x}</p>)}</section>}
    {r&&runs&&<>
      <div className="hc-list">{runs.map((v,j)=>{
        const base=v.stats[0].mae,s=v.stats[v.winner],diff=base?(1-s.mae/base)*100:0
        return <button key={v.series.cik} type="button" aria-pressed={j===selected} onClick={()=>pick(j)}>
          <b>{v.series.name}</b><small>{code(v.winner)} · {names[v.winner]}</small>
          <strong>{money(s.mae)}</strong>{" " + uiText("测试 MAE")}<small>{!base?uiText("去年同季误差为零"):(uiText("较去年同季")+(diff>=0?(uiText("降低") + " "):(uiText("增加") + " "))+money(Math.abs(diff))+'%')} · {v.test.length}{" " + uiText("季")}</small>
        </button>
      })}</div>
      <div className="co-layout"><Results key={r.series.cik+r.series.sha} r={r}/>
        <aside className="adk-panel co-right">
          <h2>{r.target}{" " + uiText("· 下一季对照")}</h2>
          <p>{uiText("固定选型") + " "}{names[r.winner]}{uiText("。机械外推，不覆盖原有锁定预测。")}</p>
          <div className="co-stats">{['经营现金','购建付现','现金余量'].map((label,k)=><div key={label}><small>{label}</small><b>{money([r.forward[r.winner].cash,r.forward[r.winner].cap,r.forward[r.winner].net][k])}</b></div>)}</div>
          {r.forward.some(x=>x.net<0)&&r.forward.some(x=>x.net>0)&&<div className="co-watch">{uiText("不同方法对下一季是否出现缺口给出了相反方向。先核实付款安排。")}</div>}
          <div className="co-scroll"><table><thead><tr><th>{uiText("方法")}</th><th>{uiText("估计余量")}</th></tr></thead><tbody>{r.forward.map((v,j)=><tr key={j} data-chosen={j===r.winner}><td>{names[j]}</td><td>{money(v.net)}</td></tr>)}</tbody></table></div>
          <label>{uiText("跨公司复核意见")}<textarea className="adk-input" aria-label={uiText("跨公司复核意见")} rows={7} value={note} maxLength={2400} disabled={busy} onChange={e=>{edit(e.target.value);finish(undefined)}}/></label>
          {saved?<button className="adk-btn adk-primary" onClick={()=>d.open(saved)}>{uiText("查看回测底稿")}</button>:<button className="adk-btn adk-primary" disabled={!note.trim()||busy||d.ro||d.locked} onClick={()=>void save()}><Save/>{uiText("另存回测与依据")}</button>}
          <small>{uiText("按最短序列统一末季。MAE 为平均绝对误差，越低越好。此为历史回放，无法证明未来精度。")}</small>
        </aside>
      </div>
    </>}
  </div>
}
