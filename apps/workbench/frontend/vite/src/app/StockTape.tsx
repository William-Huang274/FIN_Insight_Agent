import { uiText } from '../i18n/locale';
import {amount} from './statementDisplay'
import {useEffect,useMemo,useRef,useState} from 'react'
import {CandlestickSeries,HistogramSeries,createChart} from 'lightweight-charts'
import {allCompanies} from './CompanyWorkspace'
type Entity=Awaited<ReturnType<typeof allCompanies>>['items'][number]
type Bar={trade_date:string;open:number;high:number;low:number;close:number;volume:number|null;currency:string}
function weekStart(date:string){const day=new Date(date+'T00:00:00Z');day.setUTCDate(day.getUTCDate()-(day.getUTCDay()+6)%7);return day.toISOString().slice(0,10)}
function weekly(rows:Bar[]){const weeks=new Map<string,Bar>()
 for(const row of rows){const k=weekStart(row.trade_date),v=weeks.get(k);if(!v){weeks.set(k,{...row});continue}
 v.trade_date=row.trade_date;v.high=Math.max(v.high,row.high);v.low=Math.min(v.low,row.low);v.close=row.close;v.volume=v.volume==null||row.volume==null?null:v.volume+row.volume}
 return [...weeks.values()]}
export default function StockTape(){
 const [entities,list]=useState<Entity[]>([]),[id,select]=useState(''),[rows,store]=useState<Bar[]>([]),[period,setPeriod]=useState('日线'),[overview,switchView]=useState(false),[error,fail]=useState(''),[busy,wait]=useState(true)
 const plot=useRef<HTMLDivElement>(null)
 useEffect(()=>{const c=new AbortController();allCompanies(c.signal).then(r=>{if(c.signal.aborted)return;const items=r.items.filter(e=>e.ticker);list(items);select((items.find(e=>e.ticker==='GOOGL')||items[0])?.entity_id||'');if(!items.length)wait(false)}).catch(e=>{if(!c.signal.aborted){fail(e.message);wait(false)}});return()=>c.abort()},[])
 useEffect(()=>{if(!id)return;const c=new AbortController();store([]);wait(true);fail('')
 async function read(){const r=await fetch('/api/v1/data-library/companies/'+encodeURIComponent(id)+'/data?kind=prices&limit=100',{signal:c.signal});if(!r.ok)throw Error(uiText("获取行情失败"))
 const data=await r.json();const unique=new Map<string,Bar>();for(const x of data.items){if(!['open','high','low','close'].every(k=>x[k]!=null&&Number.isFinite(Number(x[k]))))continue;unique.set(x.trade_date,{trade_date:x.trade_date,currency:x.currency,open:+x.open,high:+x.high,low:+x.low,close:+x.close,volume:x.volume==null?null:+x.volume})}
 if(!c.signal.aborted)store([...unique.values()].sort((a,b)=>a.trade_date.localeCompare(b.trade_date)))}
 read().catch(e=>{if(!c.signal.aborted)fail(e.message)}).finally(()=>{if(!c.signal.aborted)wait(false)});return()=>c.abort()},[id])
 const bars=useMemo(()=>period==='周线'?weekly(rows):rows,[rows,period])
 useEffect(()=>{if(overview||!plot.current||!bars.length)return;const chart=createChart(plot.current,{autoSize:true,timeScale:{borderVisible:false},rightPriceScale:{scaleMargins:{top:.08,bottom:.26}},layout:{textColor:'#475569'}})
 chart.addSeries(CandlestickSeries,{upColor:'#238b76',downColor:'#c15d66',borderVisible:false,wickUpColor:'#238b76',wickDownColor:'#c15d66'}).setData(bars.map(r=>({...r,time:r.trade_date})))
 const volume=chart.addSeries(HistogramSeries,{priceScaleId:'volume',priceFormat:{type:'volume'},priceLineVisible:false});volume.priceScale().applyOptions({scaleMargins:{top:.8,bottom:0}});volume.setData(bars.filter(r=>r.volume!=null).map(r=>({time:r.trade_date,value:r.volume!,color:'#9eafca'})));chart.timeScale().fitContent();return()=>chart.remove()},[bars,overview])
 return <section className="paper-library"><header><h2>{uiText("市场行情")}</h2><button aria-pressed={!overview} onClick={()=>switchView(false)}>{uiText("个股交易")}</button><button aria-pressed={overview} onClick={()=>switchView(true)}>{uiText("市场总览")}</button></header>{overview?<iframe className="studio-market" title={uiText("市场总览")} src="/workspace/markets?pane=1"/>:<><nav><select aria-label={uiText("选择证券")} value={id} onChange={e=>select(e.target.value)}>{entities.map(e=><option key={e.entity_id} value={e.entity_id}>{e.name} · {e.ticker}</option>)}</select>{['日线','周线'].map(v=><button key={v} aria-pressed={period===v} onClick={()=>setPeriod(v)}>{v}</button>)}<small>{bars.length?(uiText("行情截至") + " ")+bars.at(-1)!.trade_date+' · '+bars.at(-1)!.currency:''}</small></nav>{busy?uiText("正在读取行情…"):error||(!bars.length?uiText("当前证券尚无可用的开高低收数据。"):<><div ref={plot} aria-label={uiText("K 线与成交量")} style={{height:'clamp(260px,42vh,550px)'}}/><div className="ed-table"><table><thead><tr>{['交易日','开盘','最高','最低','收盘','成交量'].map(v=><th key={v}>{v}</th>)}</tr></thead><tbody>{bars.slice().reverse().map(r=><tr key={r.trade_date}>{[r.trade_date,r.open,r.high,r.low,r.close,r.volume??'—'].map((v,i)=><td key={i}>{typeof v==='number'?amount(v,1,i!==5):v}</td>)}</tr>)}</tbody></table></div></>)}</>}</section>
}
