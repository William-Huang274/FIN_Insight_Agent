import {useMemo,useState} from 'react'
import {ArrowLeft,ArrowRight,ClipboardCheck,FileSpreadsheet,History,Plus} from 'lucide-react'
import {asSource,formatNumber,origins,textOf,type Entry} from './records'
import {Empty,SourceButton,useDesk} from './workspace'
import {Title} from './Overview'
import {analyze,assessment,comparisonSheet,continuation,end,forecastChains,isPoint,money,signed,type Point} from './forecastReview'
import './forecast-review.css'
import ForecastTrial from './ForecastTrial'
import DriverAnalysis from './DriverAnalysis'

function caption(rows:Point[],items:Entry[]){
  const r=end(rows)
  const names=items.filter(e=>r.links.includes(e.id)&&e.kind==='subject'&&['公司','机构','非上市公司','上市公司'].includes(e.category))
  return [names.length?names.map(e=>e.title).join('、'):r.title,r.forecast.metric,r.forecast.unit].join(' · ')
}

function ReviewContext({row:r}:{row:Point}){
  const d=useDesk(),f=r.forecast
  const updated=r.sources.filter(s=>s.kind==='entry'&&s.version&&d.entries.some(e=>isPoint(e)&&e.id===s.id&&e.revision>Number(s.version)))
  return <aside className="adk-panel adk-period-info" aria-label="本期依据与判断">
    <div className="adk-row"><span className="adk-tag">{f.period}</span><small>信息截至 {f.as_of}</small>
      <div className="adk-grow"/><button className="adk-btn adk-quiet" onClick={()=>d.source(asSource(r))}><History/>固定版 v{r.revision}</button></div>
    <h2><button type="button" className="adk-period-heading" onClick={()=>d.open(r)}>{r.title} <ArrowRight size={15}/></button></h2>
    {!!updated.length&&<div className="adk-period-watch">前期记录后来有过修订。对照表使用当前版本，原预测引用了以下版本。
      {updated.map(s=><SourceButton key={s.id+'/'+s.version} s={s}/>)}</div>}
    <h3>当时的预测依据</h3><p>{f.basis}</p>
    {f.actual!=null?<><h3>实际披露 <small>{f.released_on}</small></h3>
      {f.proof&&<><SourceButton s={f.proof}/><p>{f.proof.locator}</p></>}
      <h3>预期差与判断变化</h3><p>{f.finding}</p></>:<p className="adk-subtle">实绩尚未录入，暂不计算偏差。</p>}
    {(f.next_check||r.next_check)&&<><h3>下一步验证</h3><p>{f.next_check||r.next_check}</p></>}
    {!d.ro&&<div className="adk-row">
      {f.actual==null?<button className="adk-btn adk-primary" onClick={()=>d.modal({mode:'review',row:r})}>录入实绩并复盘</button>:
        <button className="adk-btn adk-border" onClick={()=>d.show(assessment(r,d.entries))}><ClipboardCheck/>从复盘记录判断</button>}
      <button className="adk-btn adk-border" onClick={()=>d.show(continuation(r,d.entries))}><Plus/>下一版预测</button>
      <DriverAnalysis row={r}/>
    </div>}
  </aside>
}

function Series({records,focus}:{records:Point[];focus:string}){
  const d=useDesk()
  const [selected,show]=useState(focus),[since,from]=useState(''),[until,to]=useState('')
  const [busy,wait]=useState(false)
  const rows=records.filter(e=>(!since||e.forecast.as_of>=since)&&(!until||e.forecast.as_of<=until))
  const {n,flips,high,low,deltas,maximum,mean,worst,repeated}=analyze(rows)
  const selection=rows.find(x=>x.id===selected)||end(rows)
  const r=end(records)
  async function generate(){
    if(busy||!rows.length)return
    wait(true)
    try{d.show(await comparisonSheet(d.p,rows,d.entries))}
    catch(e){d.notify(textOf(e))}
    finally{wait(false)}
  }
  const avg=mean&&mean.toDecimalPlaces(2)
  const meanLabel=mean&&avg?(mean.eq(avg)?'':'≈ ')+money(avg):'—'
  return <>
    <div className="adk-row adk-cycle-tools">
      <span className="adk-tag">{origins[r.origin]}</span><b>{r.forecast.unit}</b><div className="adk-grow"/>
      <label>信息截止日 <input type="date" value={since} onChange={e=>from(e.target.value)} className="adk-input" aria-label="起始信息日"/></label>
      <label>至 <input type="date" value={until} onChange={e=>to(e.target.value)} className="adk-input" aria-label="结束信息日"/></label>
      {!!(since||until)&&<button className="adk-btn adk-quiet" onClick={()=>{from('');to('')}}>全部日期</button>}
      {!d.ro&&<button className="adk-btn adk-border" disabled={!rows.length||busy} onClick={()=>void generate()}><FileSpreadsheet/>生成复盘工作簿</button>}
    </div>
    {!rows.length?<Empty>所选信息日范围内没有预测。</Empty>:<div className="adk-series">
      <div className="adk-stack">
        <section className="adk-panel adk-period-panel">
          <div className="adk-period-stats">
            <div><small>已复盘 / 已锁定</small><b>{n} / {rows.length}</b></div>
            <div><small>实际高于 / 低于预测</small><b>{high} / {low}</b></div>
            <div><small>预测与实际正负相反</small><b>{flips} 次</b></div>
            <div title="按实际值减预测值的绝对值计算，最多显示两位小数"><small>平均绝对误差</small><b>{meanLabel}</b></div>
          </div>
          {repeated.size>0&&<p className="adk-period-watch">有 {repeated.size} 个期间存在多份预测。逐条列示，不计算跨期均值。</p>}
          {worst&&maximum.gt(0)&&<button className="adk-peak" onClick={()=>show(worst.id)}>查看最大偏差 <b>{worst.forecast.period}　{signed(deltas.get(worst.id)!)}</b><ArrowRight size={14}/></button>}
          <div className="adk-period-grid" role="region" aria-label="逐期对照" tabIndex={0}>
            <table>
              <thead><tr><th>期间 / 信息截止日</th><th>预测</th><th>实际</th><th>实际减预测</th><th>差额占比</th></tr></thead>
              <tbody>{rows.map(row=>{
                const f=row.forecast,diff=deltas.get(row.id)
                const span=diff&&!maximum.isZero()?diff.abs().div(maximum).toNumber()*50:0
                return <tr key={row.id} data-pick={selection.id===row.id} onClick={()=>show(row.id)}>
                  <th scope="row"><button aria-pressed={selection.id===row.id} onClick={()=>show(row.id)} title={row.title}>
                    {f.period}<small>{f.as_of}</small></button></th>
                  <td>{formatNumber(f.expected)}</td><td>{f.actual==null?'—':formatNumber(f.actual)}</td>
                  <td><div>{diff?signed(diff):'待披露'}</div>{diff&&<div aria-hidden className="adk-zero"><i style={{width:span+'%',left:(diff.lt(0)?50-span:50)+'%',background:diff.lt(0)?'#b75b2a':'#168773'}}/></div>}</td>
                  <td>{row.variance?.pct!=null?formatNumber(row.variance.pct)+'%':'—'}</td>
                </tr>
              })}</tbody>
            </table>
          </div>
          <p className="adk-subtle">按信息截止日排序。差额占比使用预测绝对值作分母，预测为零时留空。点击期间核对当时的依据。</p>
          {r.origin==='replay'&&<p className="adk-subtle">历史回放用于检验方法，不能据此评估真实前瞻表现。</p>}
        </section>
        {rows.length>=4&&rows.length<=160&&<ForecastTrial rows={rows} key={rows.map(r=>r.id).join('/')}/>}
      </div>
      <ReviewContext row={selection} key={selection.id}/>
    </div>}
  </>
}
export function ReviewPanel({id}:{id:string}){
  const d=useDesk()
  const chains=useMemo(()=>forecastChains(d.entries),[d.entries])
  const rows=chains.find(x=>x.some(v=>v.id===id))||(id==='periods'?chains[0]:undefined)
  return <div className="adk-page adk-review">
    <Title title="跨期复盘"><button className="adk-btn adk-border" onClick={()=>d.go('track')}><ArrowLeft/>返回跟踪与复盘</button></Title>
    {chains.length>0&&<label className="adk-series-choice">预测序列
      <select className="adk-input" value={rows?end(rows).id:''} aria-label="预测序列" onChange={e=>d.go('track',e.target.value)}>
        {!rows&&<option value="" disabled>选择一组预测</option>}
        {chains.map(group=>{
          const last=end(group)
          return <option key={last.id} value={last.id}>{caption(group,d.entries)} · {origins[last.origin]} · {group.length} 条 · {last.forecast.period}</option>
        })}
      </select>
    </label>}
    {rows?<Series records={rows} key={end(rows).id} focus={id}/>:<Empty>{d.pending?'正在打开复盘…':'在当前项目中没有找到这组有效预测。'}</Empty>}
    <p className="adk-subtle adk-cycle-help">从已有预测选择「下一版预测」即可延续。仅按明确引用串联，使用相同指标、单位、公司或机构和记录性质。跨期比较前还需核对计算口径。</p>
  </div>
}
