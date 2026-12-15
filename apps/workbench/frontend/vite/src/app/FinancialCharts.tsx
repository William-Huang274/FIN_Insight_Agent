import { uiText } from '../i18n/locale';
import { groupOrder } from './statementDisplay'
import React,{useLayoutEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {Plus,Settings2,X,ChartColumn,ChartLine,Maximize2,Minimize2} from 'lucide-react'
import {AnalysisSplit} from './AnalysisSplit'

type Series={label:string;values:(number|null)[]}
type Data={series:Series[];labels:string[];unit:string;buckets:string[]}
type ChartSpec={id:string;key:string;style:string;title:string;bucket?:string}
const fmt=(v:number|null|undefined)=>v==null?'—':v.toLocaleString('en-US',{maximumSignificantDigits:8})
const tones=['#365fc3','#0e9381','#cf7328']
function InputSelect({label,value,items,set}:{label:string;value:string;items:string[];set:(s:string)=>void}){return <label>{label}<select aria-label={label} value={value} onChange={e=>set(e.target.value)}>{items.map(n=><option key={n} value={n}>{uiText(n)}</option>)}</select></label>}

function selectPeriod(data:Data,preferred?:string){
  const options = [...new Set(data.buckets)].filter(Boolean)
  const score=(b:string)=>data.buckets.reduce((n,v,i)=>n+Number(b===v&&data.series.some(s=>s.values[i]!=null)),0)
  const latest=(b:string)=>data.buckets.reduce((n,v,i)=>b===v&&data.series.some(s=>s.values[i]!=null)?i:n,-1)
  const bucket=preferred || options.sort((a,b)=>latest(b)-latest(a)||score(b)-score(a))[0]
  const indices=data.labels.map((_,i)=>i).filter(i=>!bucket||data.buckets[i]===bucket)
  return {bucket,options,labels:indices.map(i=>data.labels[i]),unit:data.unit,
    series:data.series.map(s=>({...s,values:indices.map(i=>s.values[i])}))}
}

function Plot({data,style}:{data:ReturnType<typeof selectPeriod>;style:string}){
  const {series,labels,unit}=data
  const el=useRef<HTMLDivElement>(null)
  const [[width,height],resize]=useState([600,220])
  const [focus,point]=useState<number|null>(null)
  useLayoutEffect(()=>{
    const ob=new ResizeObserver(([e])=>resize([Math.max(180,e.contentRect.width),Math.max(115,e.contentRect.height)]))
    ob.observe(el.current!)
    return ()=>ob.disconnect()
  },[])
  const all=series.flatMap(s=>s.values.filter((v):v is number=>v!=null))
  const bar=style==='柱状图'
  const lo=Math.min(...all),hi=Math.max(...all)
  const pad=(hi-lo||Math.abs(hi)||1)*.12
  const lower=bar?Math.min(0,lo-pad):lo-pad,upper=bar?Math.max(0,hi+pad):hi+pad
  const target=(upper-lower)/Math.max(2,Math.min(6,Math.floor(height/48)))
  const power=10**Math.floor(Math.log10(target))
  const interval=([1,2,2.5,5,10].find(x=>x*power>=target)||10)*power
  const min=Math.floor(lower/interval)*interval,max=Math.ceil(upper/interval)*interval
  const left=78, bottom=height-30, step=(width-left-14)/Math.max(labels.length,1)
  const x=(i:number)=>left+step*(i+.5)
  const y=(v:number)=>bottom-(v-min)/(max-min)*(bottom-14)
  const tick=Math.max(1,Math.ceil(106/step))
  const levels=Math.round((max-min)/interval)
  const pos=focus!=null&&focus<labels.length?focus:labels.length-1
  const axis=new Intl.NumberFormat('zh-CN',{maximumSignificantDigits:4})
  return <div className="plot-body">
    <div className="plot-readout"><span>{labels[pos]?.replace(' 至 ', uiText(" 至 "))}{unit?' · '+unit:''}</span>
      {series.map((s,i)=><span key={i}><i style={{background:tones[i]}}/>{s.label} <b>{fmt(s.values[pos])}</b></span>)}
    </div>
    <div className="plot-frame" ref={el}>
      {!all.length?<p>{uiText("当前筛选没有可绘制的数值，请更换科目或期间。")}</p>:
      <svg width="100%" height="100%" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={style+uiText("，左右键查看各期数值")}
        tabIndex={0} onPointerLeave={()=>point(null)}
        onKeyDown={e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();point(Math.min(labels.length-1,Math.max(0,pos+(e.key==='ArrowLeft'?-1:1))))}}}
        onPointerMove={e=>point(Math.max(0,Math.min(labels.length-1,Math.floor((e.clientX-e.currentTarget.getBoundingClientRect().left-left)/step))))}>
        {Array.from({length:levels+1},(_,i)=>{
          const value=(Math.round(min/interval)+i)*interval
          return <g key={i}><line x1={left} x2={width-14} y1={y(value)} y2={y(value)} stroke="#e6ebf3"/>
            <text x={left-10} y={y(value)+4} textAnchor="end">{axis.format(value)}</text></g>
        })}
        {min<=0&&max>=0&&<line x1={left} x2={width-14} y1={y(0)} y2={y(0)} stroke="#afbbd0"/>}
        <line x1={x(pos)} x2={x(pos)} y1={12} y2={bottom} stroke="#9baecb" strokeDasharray="4 4"/>
        {series.map((s,j)=>{
          const w=Math.min(52,step*.72/series.length)
          return <g key={j} fill={tones[j]}>
            {!bar&&<path stroke={tones[j]} strokeLinejoin="round" strokeWidth="2.5" fill="none"
              d={s.values.map((v,i)=>v==null?'':(s.values[i-1]==null?'M':'L')+x(i)+' '+y(v)).join(' ')}/>}
            {s.values.map((v,i)=>v==null?null:bar?
              <g key={i}><rect x={x(i)+(j-series.length/2)*w} y={Math.min(y(v),y(0))} rx={Math.min(w/5,3)}
                width={Math.max(.5,w*.9)} height={Math.max(.8,Math.abs(y(v)-y(0)))} opacity={pos===i?1:.78}/>
              {w>=46 && fmt(v).length<=7 && <text x={x(i)+(j-series.length/2+.45)*w}
                y={y(v)+(v<0?14:-6)} textAnchor="middle">{fmt(v)}</text>}</g>:
              <circle key={i} cx={x(i)} cy={y(v)} r={pos===i?5:step<14?1.6:3.6} stroke="white" strokeWidth={step<14?0:1.5}/>)}
          </g>
        })}
        {labels.map((label,i)=>(labels.length-1-i)%tick===0?
          <text key={i} y={height-7} x={Math.min(width-43,x(i))} textAnchor="middle">{label.slice(-10)}</text>:null)}
      </svg>}
    </div>
  </div>
}

const ChartActions=React.createContext<HTMLDivElement|null>(null)
const Quick=React.createContext<(key:string)=>void>(()=>{})
function QuickChart({metric,title}:{metric:string;title:string}){
 const open=React.useContext(Quick)
 return <button className="row-chart" aria-label={uiText("绘制")+title} title={uiText("用此科目创建图表")} onClick={()=>open(metric)}><ChartLine size={15}/></button>
}
function Charts({scope,legacy,original,metrics,caption,group,get,children}:{
  children:React.ReactNode;scope:string;legacy:string;original:boolean;metrics:string[]
  caption:(key:string)=>string;group:(key:string)=>string;get:(key:string)=>Data
}){
 const actions=React.useContext(ChartActions)
 const store='fin.workspace.chart.'+scope
 const [charts,setCharts]=useState<ChartSpec[]>(()=>{
   try{return JSON.parse(localStorage.getItem(store)||(!original&&localStorage.getItem('fin.workspace.chart.'+legacy))||'[]')}catch{return []}
 })
 const [draft,setDraft]=useState<ChartSpec|null>(null)
 const [active,activate]=useState('')
 const [filter,search]=useState('')
 const [expanded,expand]=useState(false)
 const editor=useRef<HTMLDialogElement>(null)
 useLayoutEffect(()=>{
   if (draft) editor.current?.querySelector('.chart-subjects [aria-pressed=true]')?.scrollIntoView({block:'nearest'})
 },[draft?.id])
 const commit=(v:ChartSpec[])=>{setCharts(v);localStorage.setItem(store,JSON.stringify(v))}
 const open=(key:string,edit?:ChartSpec)=>{
    search('')
    setDraft(edit||{id:crypto.randomUUID(),key,style:'折线图',title:''})
    editor.current?.showModal()
 }
 const current=charts.find(c=>c.id===active)||charts[charts.length-1]
 const series=current&&selectPeriod(get(current.key),current.bucket)
 const preview=draft&&selectPeriod(get(draft.key),draft.bucket)
 const groupLabel=(key:string)=>{
   const label=group(key)
   return !original&&groupOrder.includes(label)?uiText(label):label
 }
 const options=draft?metrics.filter(k=>(caption(k)+' '+group(k)+' '+groupLabel(k)+' '+k).toLowerCase().includes(filter.trim().toLowerCase())):[]
 const command=<div className="chart-command"><button disabled={!metrics.length} onClick={()=>open(metrics[0])}><Plus size={16}/>{uiText("创建图表")}</button></div>
 const panel=current&&series?<section className={'chart-panel'+(expanded?' enlarged':'')}>
    <header><div className="chart-tabs">{charts.map(c=><button key={c.id} aria-pressed={current===c}
        onClick={()=>activate(c.id)}>{c.title||caption(c.key)}</button>)}</div>
      {series.bucket&&<small>{uiText(series.bucket)}</small>}
      <button aria-label={uiText("切换图形")} title={uiText("切换折线或柱状")} onClick={()=>commit(charts.map(c=>c===current?{...c,style:c.style==='柱状图'?'折线图':'柱状图'}:c))}>
        {current.style==='柱状图'?<ChartLine size={16}/>:<ChartColumn size={16}/>}</button>
      <button aria-label={uiText("编辑图表")} title={uiText("编辑图表")} onClick={()=>open(current.key,current)}><Settings2 size={16}/></button>
      <button aria-label={expanded?uiText("还原图表"):uiText("放大图表")} title={expanded?uiText("还原"):uiText("放大")} onClick={()=>expand(!expanded)}>{expanded?<Minimize2 size={16}/>:<Maximize2 size={16}/>}</button>
      <button aria-label={uiText("删除图表")} title={uiText("删除图表")} onClick={()=>{expand(false);commit(charts.filter(v=>v!==current))}}><X size={16}/></button>
    </header>
    <Plot data={series} style={current.style}/>
 </section>:null
 return <Quick.Provider value={key=>open(key)}>
  {actions?createPortal(command,actions):command}
  <dialog className="analysis-dialog chart-dialog" ref={editor} aria-label={uiText("配置图表")} onClose={()=>setDraft(null)}
    onClick={e=>{if(e.target===editor.current)editor.current.close()}}>
    {draft&&preview&&<section>
      <header><strong>{charts.some(c=>c.id===draft.id)?uiText("编辑图表"):uiText("创建图表")}</strong>
        <button aria-label={uiText("关闭")} onClick={()=>editor.current?.close()}><X size={18}/></button></header>
      <div className="chart-builder">
       <div className="chart-subjects">
        <input type="search" placeholder={uiText("查找科目或证券")} aria-label={uiText("搜索图表指标")} value={filter} onChange={e=>search(e.target.value)}/>
        <div>{options.map((key,i)=><React.Fragment key={key}>
          {group(key)&&group(options[i-1])!==group(key)&&<small>{groupLabel(key)}</small>}
          <button aria-pressed={draft.key===key} onClick={()=>setDraft({...draft,key,bucket:undefined})}>{caption(key)} <small>{get(key).unit}</small></button>
        </React.Fragment>)}{!options.length&&<p>{uiText("未找到匹配的指标")}</p>}</div>
       </div>
       <div className="chart-preview">
        <div className="plot-controls">
         {['折线图','柱状图'].map(style=><button key={style} aria-pressed={draft.style===style} onClick={()=>setDraft({...draft,style})}>
           {style==='折线图'?<ChartLine size={16}/>:<ChartColumn size={16}/>}{uiText(style)}</button>)}
         {preview.options.length>0&&<InputSelect label={uiText("口径")} value={preview.bucket||''} items={preview.options}
            set={bucket=>setDraft({...draft,bucket})}/>}
        </div>
        <strong>{caption(draft.key)}</strong>
        <Plot data={preview} style={draft.style}/>
        <input aria-label={uiText("图表名称")} placeholder={uiText("图表名称（默认使用科目）")} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/>
       </div>
      </div>
      <footer><span>{uiText("缺失或有差异的数值留空")}</span>
        <button onClick={()=>editor.current?.close()}>{uiText("取消")}</button>
        <button className="primary-action" disabled={!preview.series.some(s=>s.values.some(v=>v!=null))}
          onClick={()=>{
            const saved={...draft,bucket:preview.bucket,title:draft.title.trim()||caption(draft.key)}
            commit(charts.some(v=>v.id===saved.id)?charts.map(v=>v.id===saved.id?saved:v):[...charts,saved])
            activate(saved.id);editor.current?.close()
          }}>{uiText("保存图表")}</button>
      </footer>
    </section>}
  </dialog>
  {expanded&&panel&&createPortal(<div className="ed statements expanded-plot">{panel}</div>,document.body)}
  <AnalysisSplit table={children} charts={expanded?null:panel}/>
 </Quick.Provider>
}
export {ChartActions,Charts,InputSelect,QuickChart}
