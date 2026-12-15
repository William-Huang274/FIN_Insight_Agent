import { uiText } from '../i18n/locale';
import React, {useEffect, useMemo, useRef, useState} from 'react'
import {useSearchParams} from 'react-router'
import {useOptionalDesk} from './desk/workspace'
const DataExport=React.lazy(()=>import('./desk/DataExport'))
import {Search, X, ExternalLink,FileSpreadsheet} from 'lucide-react'
import {entityArea} from './IndustryNavigation'
import {ChartActions, Charts, InputSelect, QuickChart} from './FinancialCharts'
import {PeerPicker} from './AnalysisSplit'
import {cashSubject, amount, displayUnit, groupOrder, periodKind, scales, subject, type Scale} from './statementDisplay'
import {companyChoices,useEntityPages,type CompanyChoice as Company} from './entityPages'
import './entity-preview.css'
import './workspace-type.css'
import './statement.css'

type Row = Record<string, any>
type Fact = {value: unknown; row: Row}
type Metric = {
  name: string; original: string; unit: string; group: string; summary: boolean
  cells: Map<string, Fact[]>
}
const statements: Record<string,string> = {'现金流量表':'cashflow','资产负债表':'balance','利润表':'income'}
const quotes: Record<string,string> = {open:'开盘',high:'最高',low:'最低',close:'收盘',volume:'成交量'}
const label = (c: Company) => c.name + (c.ticker ? ' · ' + c.ticker : '')
const dateOf = (r: Row) => String(r.trade_date || r.period_end || '期间待核')

type SourceDetail = {title:string; entity:string; raw:string; row:Row; href:string; unit:string}
const SourceContext = React.createContext<(detail: SourceDetail) => void>(() => {})

function SourceDialog({detail, close}: {detail:SourceDetail; close:()=>void}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  const {title,entity,raw,row,href,unit} = detail
  const period = [row.period_start, row.period_end || row.trade_date].filter(Boolean).join(' 至 ')
  return <dialog className="fact-dialog" ref={dialog} aria-labelledby="fact-title" onClose={close}
    onClick={event => { if (event.target === event.currentTarget) dialog.current?.close() }}>
    <div>
      <header><strong>{entity}</strong>
        <button type="button" aria-label={uiText("关闭数据详情")} onClick={() => dialog.current?.close()}><X size={18}/></button>
      </header>
      <h3 id="fact-title">{title}</h3>
      {row.label && row.label !== title && <p>{row.label}</p>}
      <div className="fact-value">{raw} <small>{unit}</small></div>
      <dl>
        {period && <><dt>{row.trade_date ? uiText("交易日") : uiText("报告期间")}</dt><dd>{period}</dd></>}
        {row.tagged_value != null && <><dt>{uiText("原表口径")}</dt><dd>{uiText("按现金流量表列示正负号")}</dd><dt>{uiText("XBRL 标签值")}</dt><dd>{amount(row.tagged_value,1)} {unit}</dd></>}
        {row.instant && <><dt>{uiText("余额日期")}</dt><dd>{row.instant}</dd></>}
        {row.form && <><dt>{uiText("申报类型")}</dt><dd>{row.form}</dd></>}
        {row.filed_at && <><dt>{uiText("披露日期")}</dt><dd>{row.filed_at}</dd></>}
      </dl>
      <a href={href} onClick={() => dialog.current?.close()}>{uiText("查看来源材料") + " "}<ExternalLink size={15}/></a>
    </div>
  </dialog>
}

const FactCell=React.memo(function FactCell({facts, project, company, divisor, unit, financial, quote, suffix, title}: {
  facts?: Fact[]; project: string; company: Company; title: string; divisor: number; unit: string; financial: boolean; quote?: boolean; suffix?: string
}) {
  const inspect = React.useContext(SourceContext)
  const [expanded,expand]=useState(false)
  if (!facts?.length) return <td className="no-value">—</td>
  const conflict = facts.some(f => String(f.value) !== String(facts[0].value))
  function entry({row, value}: Fact) {
    const text = amount(value, divisor, quote)
    const raw = amount(value, 1)
    const hint = [raw, unit, row.form, row.filed_at].filter(Boolean).join(' · ')
    if (!row.source_id) return <span title={hint}>{text}</span>
    const params = new URLSearchParams({project, view:'library', company:company.entity_id, doc:row.source_id})
    if (financial && row.label) params.set('originalFind', row.label)
    const href = '/workspace/projects?' + params
    return <a href={href} title={hint} onClick={event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      inspect({title, entity:company.name, raw, row, href, unit:displayUnit(unit,'原值').text})
    }}>{text}</a>
  }
  if (facts.length === 1) return <td>{entry(facts[0])}{suffix && <small className="position-unit">{suffix}</small>}</td>
  return <td><details className="disclosures" onToggle={e=>expand(e.currentTarget.open)}>
    <summary title={uiText("展开查看各次披露及来源")}>{conflict ? uiText("披露值有差异") : amount(facts[0].value, divisor, quote)}</summary>
    {expanded&&facts.map((fact, i) => <div key={i}><small>{fact.row.filed_at}</small>{entry(fact)}</div>)}
  </details>{suffix && <small className="position-unit">{suffix}</small>}</td>
})

export default function EntityAnalysis({project}: {project:string}) {
  const desk=useOptionalDesk()
  const [params]=useSearchParams()
  const [unmatched,matchError]=useState('')
  const [exporting,showExport]=useState(false)
  const [detail, inspect] = useState<SourceDetail|null>(null)
  const [coverage, channels] = useState<Record<string,string[]>>({})
  const [basis, setBasis] = useState('原表列示')
  const [catalog, setCatalog] = useState<Company[]>([])
  const [area, setArea] = useState('公司')
  const [id, setId] = useState('')
  const [others, compare] = useState<string[]>([])
  const [sheet, setSheet] = useState('现金流量表')
  const [host, setHost] = useState<HTMLDivElement|null>(null)
  const [search, setSearch] = useState('')
  const [query, submit] = useState('')
  const [catalogError, fail] = useState('')
  const [retry, again] = useState(0)
  const [duration, filterDuration] = useState('全部口径')
  const [cutoff, filterCutoff] = useState('')
  const [positionScale, setPositionScale] = useState<Scale>('原值')
  const [scale, setScale] = useState<Scale>('百万')
  const [more, next] = useState(0)

  useEffect(() => {
    const c = new AbortController()
    fail('')
    Promise.all([companyChoices(c.signal),fetch('/api/v1/data-library/entity-coverage',{signal:c.signal}).then(r=>{
      if (!r.ok) throw Error(uiText("无法读取各主体的数据范围"))
      return r.json()
    })]).then(([v,available]) => {
      if (!c.signal.aborted) {channels(available);setCatalog(v)}
    }).catch(e => { if (!c.signal.aborted) fail(e.message) })
    return () => c.abort()
  }, [retry])

  const names = catalog.filter(c => coverage[c.entity_id]?.length && entityArea(c.profile) === (area === '公司' ? 'companies' : 'institutions'))
  const main = names.find(c => c.entity_id === id) || names.find(c => area === '投资机构' ? c.profile?.roles?.includes('reporting_manager') : /GOOGL/.test(c.ticker)) || names[0]
  const peers = main ? [main, ...names.filter(c => c !== main && others.includes(label(c))).slice(0,2)] : []
  const available = (c:Company) => coverage[c.entity_id] || []
  const kind = sheet === '申报持仓' ? 'positions' : sheet === '交易表现' ? 'prices' : 'financial'
  const financial = kind === 'financial'
  const isCash = sheet === '现金流量表'
  const originalSheet = isCash && !!main && available(main).includes('original') && (basis === '原表列示'||!available(main).includes('financial'))
  const channel = originalSheet ? 'original' : kind
  const key = JSON.stringify([project, peers.map(c => c.entity_id), sheet, kind, query, retry,channel])
  const chartScope = JSON.stringify([project,main?.entity_id,sheet,channel])
  const tabsFor = (c:Company) => {
    const options = available(c)
    return [...(options.includes('financial') ? Object.keys(statements) : options.includes('original') ? ['现金流量表'] : []),
      ...(options.includes('prices') ? ['交易表现'] : []), ...(options.includes('positions') ? ['申报持仓'] : [])]
  }
  const selectedTabs = main ? tabsFor(main) : []
  const peerOptions = names.filter(c => available(c).includes(channel))
  const requestSymbol=params.get('ticker')
  useEffect(()=>{
    if(!requestSymbol||!catalog.length)return
    const requested=requestSymbol.trim().toLowerCase()
    const match=catalog.find(c=>[c.name,c.ticker,c.entity_id].some(s=>s?.toLowerCase()===requested)&&available(c).length)
    if(!match){matchError(requestSymbol);return}
    matchError('');setArea(entityArea(match.profile)==='companies'?'公司':'投资机构');setId(match.entity_id)
    compare([]);resetFilters();setSheet(tabsFor(match)[0]||'现金流量表')
  },[requestSymbol,catalog])
  const result=useEntityPages({project,revision:retry,channel,account:statements[sheet],sheet,ids:peers.map(p=>p.entity_id),query,more})
  const {pages,waiting}=result
  const error=catalogError||result.error
  const hasMore = pages.some(p => p.next_offset != null)
  const activeScale = kind === 'prices' ? '原值' : kind === 'positions' ? positionScale : scale


  function resetFilters() {
    filterDuration('全部口径')
    filterCutoff('')
    setSearch('')
    submit('')
  }

  const {rows, periods, ends, holdings} = useMemo(() => {
    const holdings = new Map<string, {name:string; category:string; cells:Map<string,Fact[]>}>()
    const metrics = new Map<string,Metric>()
    const dates = new Map<string,{start:string; end:string; kind:string}>()
    const ends = [...new Set(pages.flatMap(p => p.items.map(dateOf)))].sort().reverse()
    const needle = search.trim().toLowerCase()
    pages.forEach((page,i) => page.items.forEach(r => {
      const end = dateOf(r)
      if (cutoff && end !== cutoff) return
      const bucket = financial ? periodKind(r.period_start, end, r.form, r.report_end) : ''
      if (financial && duration !== '全部口径' && duration !== bucket) return
      const date = [r.period_start, end].filter(Boolean).join(' 至 ') + (bucket==='滚动十二个月'?' · '+bucket:'')
      const fields = kind === 'prices' ? Object.keys(quotes) : kind === 'positions' ? ['value','shares'] : ['value']
      for (const field of fields) {
        const original = financial ? String(r.label || r.concept) : kind === 'prices' ? quotes[field] :
          [r.issuer_name, r.security_class, r.put_call, field === 'shares' ? '数量' : '市值'].filter(Boolean).join(' · ')
        const name = originalSheet ? cashSubject(r.concept, original, r.slot) :
          financial ? subject(String(r.concept), r.display_label || original) : original
        if (financial && needle && ![name,original,r.concept].join(' ').toLowerCase().includes(needle)) continue
        const unit = String(field === 'shares' ? r.shares_type || '数量单位未标注' :
          field === 'volume' ? '股' : r.unit || r.value_unit || r.currency || '')
        const identity = JSON.stringify([financial ? (originalSheet ? [r.taxonomy,r.concept,r.slot] : [r.taxonomy,r.concept]) : kind === 'positions' ?
          [r.cusip || r.issuer_name,r.security_class,r.put_call,field] : field, unit])
        const group = financial ? r.account_labels?.[1] || '其他科目' : ''
        const summary = financial && /\/(net|total|gross|operating)$/.test(r.account_path || '') && r.account_path !== 'income/expenses/operating'
        const item = metrics.get(identity) || {name,original,unit,group,summary,cells:new Map<string,Fact[]>()}
        const cell = i + '|' + date
        item.cells.set(cell, [...(item.cells.get(cell) || []), {value:r[field],row:r}])
        if (kind === 'positions') {
          const code = JSON.stringify([r.cusip || r.issuer_name,r.security_class,r.put_call,r.value_unit,r.shares_type])
          const holding = holdings.get(code) || {
            name:r.issuer_name, category:[r.security_class, r.put_call].filter(Boolean).join(' · '),
            cells:new Map<string,Fact[]>()
          }
          const slot = cell+'|'+field
          holding.cells.set(slot, [...(holding.cells.get(slot) || []), {value:r[field],row:r}])
          holdings.set(code,holding)
        }
        metrics.set(identity,item)
        dates.set(date, {start:r.period_start || '', end, kind:bucket})
      }
    }))
    const periods = [...dates].sort(([,a],[,b]) => b.end.localeCompare(a.end) || b.start.localeCompare(a.start))
    const order = (r:Metric) => groupOrder.includes(r.group) ? groupOrder.indexOf(r.group) : groupOrder.length
    const rows = [...metrics].sort(([,a],[,b]) => order(a)-order(b) || (originalSheet ? 0 : Number(b.summary)-Number(a.summary)))
    return {rows, periods, ends, holdings}
  }, [result,key,duration,cutoff,financial ? search : ''])
  // Keep existing chart references stable even when the display language or scale changes.
  const chartKey = (id:string,r:Metric) => originalSheet ? id : r.original + ' · ' + r.unit + ' [' + JSON.parse(id)[0] + ']'
  const metrics = useMemo(()=>new Map(rows.map(([id,r]) => [chartKey(id,r), r])),[rows,originalSheet])
  const durationChoices=useMemo(()=>{
    const types=['全部口径','单季','半年累计','九个月累计','全年','滚动十二个月','期末余额','其他期间']
    if(!originalSheet)return types
    const shown=new Set(['全部口径',duration])
    for(const page of pages)for(const r of page.items)shown.add(periodKind(r.period_start,r.period_end,r.form,r.report_end))
    return types.filter(v=>shown.has(v))
  },[pages,duration,originalSheet])
  const unitOf = (r:Metric) => displayUnit(r.unit,activeScale)
  const total = pages.reduce((n,p) => n+p.total,0)
  const loaded = pages.reduce((n,p) => n+p.items.length,0)
  const commonUnit = new Set(rows.map(([,r]) => unitOf(r).text)).size === 1 ? unitOf(rows[0][1]).text : ''
  const compareMode = peers.length > 1
  const heading = kind === 'positions' ? uiText("持仓证券") : kind === 'prices' ? uiText("交易指标") : uiText("科目")
  return <SourceContext.Provider value={inspect}><ChartActions.Provider value={host}>
    <div className="ed statements">
      {unmatched&&<p role="status">{uiText("暂无与「")}{unmatched}{uiText("」精确匹配的已收录实体，请在下方手动选择。")}<button onClick={()=>matchError('')}>{uiText("知道了")}</button></p>}
      {exporting&&desk&&<React.Suspense fallback={<p>{uiText("准备导出范围…")}</p>}><DataExport title={sheet} basis={financial?[originalSheet?'原表列示':'标准科目',duration,activeScale].join(' · '):sheet}
        rows={rows} peers={peers} periods={periods} units={unitOf} partial={hasMore} close={()=>showExport(false)}/></React.Suspense>}
      {detail && <SourceDialog detail={detail} close={() => inspect(null)}/>}
      <div className="entity-toolbar">
        <select aria-label={uiText("实体类型")} value={area} onChange={e => {
          matchError('');setArea(e.target.value); setSheet(e.target.value==='公司'?'现金流量表':'申报持仓');setBasis('原表列示');setId(''); compare([]); resetFilters()
        }}>
          <option value="公司">{uiText("公司")}</option><option value="投资机构">{uiText("投资机构")}</option>
        </select>
        {main && <>
          <select className="entity-name" aria-label={uiText("查看")} title={label(main)} value={main.entity_id}
            onChange={e => {
              const selected = names.find(c => c.entity_id === e.target.value)!
              matchError('');setId(selected.entity_id); compare([]);resetFilters()
              if (!tabsFor(selected).includes(sheet)) setSheet(tabsFor(selected)[0] || '现金流量表')
            }}>
            {names.map(c => <option key={c.entity_id} value={c.entity_id}>{label(c)}</option>)}
          </select>
          <PeerPicker key={area} names={peerOptions.map(label)} primary={label(main)} chosen={others} change={compare}/>
        </>}
        {desk&&!desk.ro&&<button type="button" disabled={!rows.length||waiting||!!unmatched} onClick={()=>showExport(true)} className="aw-export"><FileSpreadsheet size={15}/>{uiText("写入工作簿")}</button>}
        <div className="chart-host" ref={setHost}/>
      </div>
      <div className="statement-tools">
        <div className="ed-tabs">{selectedTabs.map(n =>
          <button key={n} aria-pressed={sheet === n} onClick={() => {setSheet(n); resetFilters();compare(others.filter(o => names.some(c=>label(c)===o && tabsFor(c).includes(n) && (n!=='现金流量表' || basis!=='原表列示'||!available(main).includes('original')||available(c).includes('original')))))}}>{uiText(n)}</button>
        )}</div>
        <div className="statement-filters">
          {isCash && main && available(main).includes('original') && available(main).includes('financial') && <InputSelect label={uiText("数据")} value={basis} items={['原表列示','标准科目']} set={v=>{
            setBasis(v)
            const scope=v==='原表列示'?'original':'financial'
            compare(others.filter(n=>names.some(c=>label(c)===n&&available(c).includes(scope))))
          }}/>}
          {financial && sheet !== '资产负债表' && <InputSelect label={uiText("口径")} items={durationChoices} value={duration} set={filterDuration}/>}
          <label>{uiText("截止日")}<select value={cutoff} onChange={e => filterCutoff(e.target.value)}>
            <option value="">{uiText("全部期间")}</option>{cutoff&&!ends.includes(cutoff)&&<option value={cutoff}>{cutoff}{waiting?'':(" " + uiText("· 无对应期间"))}</option>}{ends.map(d => <option key={d}>{d}</option>)}
          </select></label>
          {kind !== 'prices' && <InputSelect label={uiText("金额")} items={Object.keys(scales)} value={activeScale} set={v => (financial ? setScale : setPositionScale)(v as Scale)}/>}
          {kind !== 'prices' && <form className="statement-search" onSubmit={e => {
            e.preventDefault()
            if (!financial) submit(search.trim())
          }}>
            <Search size={15}/>
            <input type="search" aria-label={uiText("搜索数据")} maxLength={200} placeholder={financial ? uiText("查找中英文科目") : uiText("搜索持仓证券")}
              value={search} onChange={e => {
                setSearch(e.target.value)
                if (!e.target.value) submit('')
              }}/>
            {!financial && <button>{uiText("搜索")}</button>}
          </form>}
        </div>
      </div>
      {error && <p role="alert">{error} <button onClick={() => again(retry+1)}>{uiText("重试")}</button></p>}
      <Charts key={key} scope={chartScope} legacy={JSON.stringify([project,peers.map(c=>c.entity_id),sheet,kind,query,retry])} original={originalSheet} metrics={[...metrics.keys()]} caption={k => metrics.get(k)?.name || (originalSheet?uiText("当前筛选未包含此科目"):k.split(' · ')[0])} group={k=>metrics.get(k)?.group||''} get={k => {
        const r = metrics.get(k)
        const labels = [...periods].reverse().map(([d]) => d)
        const unit = r ? unitOf(r) : {text:'', divisor:1}
        return {labels, buckets:[...periods].reverse().map(([,p])=>p.kind),unit:unit.text,series:peers.map((p,i) => ({
          label:p.name, values:labels.map(d => {
            const vals = r?.cells.get(i+'|'+d)
            if (!vals?.length || vals.some(x => x.value == null || String(x.value).trim() === '' || String(x.value) !== String(vals[0].value))) return null
            const n = Number(vals[0].value) / unit.divisor
            return Number.isFinite(n) ? n : null
          })
        }))}
      }}>
        <div className="ed-table financial-grid" tabIndex={0}>
          {kind === 'positions' ? <table className="position-table" aria-label={uiText("申报持仓")}>
            <thead>
              <tr>
                <th rowSpan={2}>{uiText("持仓证券")}</th>
                {periods.flatMap(([d]) => peers.map(p =>
                  <th className="manager" key={d+p.entity_id} colSpan={2} scope="colgroup" title={p.name+' · '+d}>
                    {compareMode && <span>{p.name}</span>}{d}
                  </th>))}
              </tr>
              <tr>{periods.flatMap(([d]) => peers.map(p =>
                <React.Fragment key={d+p.entity_id}><th scope="col">{uiText("市值")}</th><th scope="col">{uiText("持有数量")}</th></React.Fragment>
              ))}</tr>
            </thead>
            <tbody>{[...holdings].map(([key,h]) => <tr key={key}>
              <th scope="row" title={h.name+' · '+h.category}>
                <div className="subject-line"><span>{h.name}</span><small>{h.category}</small></div>
              </th>
              {periods.flatMap(([d]) => peers.flatMap((p,i) => ['value','shares'].map(field => {
                const facts = h.cells.get(i+'|'+d+'|'+field)
                const row = facts?.[0].row
                const unit = row ? String(field === 'shares' ? row.shares_type || '数量单位未标注' : row.value_unit || '') : ''
                const converted = displayUnit(unit,activeScale)
                return <FactCell key={d+p.entity_id+field} facts={facts} project={project} company={p} title={h.name+' · '+(field === 'shares' ? uiText("持有数量") : uiText("市值"))}
                  unit={unit} divisor={converted.divisor} suffix={converted.text} financial={false}/>
              })))}
            </tr>)}</tbody>
          </table> : <table aria-label={uiText(sheet)}>
            <thead><tr><th>{heading}{commonUnit && <span className="unit-caption">{commonUnit}</span>}</th>
              {periods.flatMap(([d,period]) => peers.map(p =>
                <th scope="col" key={d+p.entity_id} title={p.name+' · '+d}>
                  {period.end}
                  {(compareMode || period.start) && <small>{[compareMode ? p.ticker || p.name : '',period.start ? uiText(period.kind) : ''].filter(Boolean).join(' · ')}</small>}
                </th>
              ))}
          </tr></thead>
            <tbody>{rows.map(([metricId,r],idx) => {
              const unit = unitOf(r)
              return <React.Fragment key={metricId}>
                {r.group && rows[idx-1]?.[1].group !== r.group && <tr className="ed-group">
                  <th scope="rowgroup">{groupOrder.includes(r.group)?uiText(r.group):r.group}</th><td colSpan={periods.length * peers.length}/>
                </tr>}
                <tr className={r.summary ? 'statement-total' : ''}>
                  <th scope="row" title={r.name + ' · ' + r.original + ' · ' + r.unit}>
                    <div className="subject-line"><span>{r.name}</span>{!commonUnit && <small>{unit.text}</small>}<QuickChart metric={chartKey(metricId,r)} title={r.name}/></div>
                  </th>
                  {periods.flatMap(([d]) => peers.map((p,i) => <FactCell key={d+p.entity_id}
                    facts={r.cells.get(i+'|'+d)} project={project} company={p} title={r.name}
                    unit={r.unit} divisor={unit.divisor} financial={financial} quote={kind === 'prices' && r.name !== '成交量'}/>))}
                </tr>
              </React.Fragment>
            })}</tbody>
          </table>}
          {!rows.length && !error && <p className="statement-empty">{waiting || !catalog.length ? uiText("正在读取数据…") : uiText("当前条件下没有已收录的数据。")}</p>}
        </div>
        <footer className="statement-status">
          <span>{kind === 'positions' ? uiText("{0} 项持仓证券", holdings.size) :
            kind === 'prices' ? uiText("{0} 项交易指标", rows.length) : uiText("{0} 项科目", rows.length)} · {uiText("{0} 个期间", periods.length)}</span>
          {isCash && main && <span>{originalSheet ?
            (uiText("按原表符号 · 已读") + " ")+pages.reduce((n,p)=>n+(p.parsed||0),0)+(" " + uiText("份申报 · 各期仅列本期栏")) +
              (pages.some(p=>p.skipped || p.available!==p.parsed) ? (" " + uiText("· 部分标记未解析")) : '') :
            (available(main).includes('original')?uiText("标准科目 · 按标签取值，支出可能为正"):uiText("无可用 SEC 原表 · 仅显示已归类的标准科目"))}</span>}
          <span>{waiting ? (uiText("正在读取") + " ") : ''}{hasMore && !originalSheet ? loaded.toLocaleString()+' / ' : ''}{financial ? uiText("{0} 条披露", total.toLocaleString()) : uiText("{0} 条记录", total.toLocaleString())}</span>
          {hasMore && !waiting && <button onClick={() => next(more+1)}>{uiText("加载更多")}</button>}
          {main&&!error&&<button disabled={waiting} onClick={()=>again(n=>n+1)}>{uiText("刷新数据")}</button>}
        </footer>
      </Charts>
    </div>
  </ChartActions.Provider></SourceContext.Provider>
}
