import { uiText } from '../i18n/locale';
import {useEffect,useMemo,useRef,useState} from 'react';
import {AreaSeries,ColorType,createChart,LineStyle,type Time,type UTCTimestamp} from 'lightweight-charts';
import {Tabs,TabsContent,TabsList,TabsTrigger} from '../ui/tabs';
import {price,precision,useResource,type Point,type Quote} from './market';

const periods={'day':'分时','1':'1 月','3':'3 月','6':'6 月'};
const clock=(time:number,zone:string,withDate=false)=>new Intl.DateTimeFormat('sv-SE',{
  timeZone:zone,...(withDate?{year:'numeric',month:'2-digit',day:'2-digit'} as const:{}),
  hour:'2-digit',minute:'2-digit',hourCycle:'h23'
}).format(time*1000);

export function Spark({points=[]}:{points?:Point[]}){
  const data=points.slice(-24).map(p=>p.value);
  if(data.length<2)return null;
  const min=Math.min(...data),span=Math.max(...data)-min;
  return <svg viewBox="0 0 88 32" className="mk-spark" aria-hidden="true"><polyline fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinejoin="round"
    points={data.map((n,i)=>(1+86*i/(data.length-1))+','+(span?29-26*(n-min)/span:16)).join(' ')}/></svg>;
}

function Plot({points,q,minutes}:{points:Point[];q:Quote;minutes:boolean}){
  const host=useRef<HTMLDivElement>(null),caption=useRef<HTMLSpanElement>(null);
  const zone=q.region==='US'?'America/New_York':'Asia/Shanghai';
  const digits=precision(q);
  useEffect(()=>{
    if(!host.current||points.length<2)return;
    const root=host.current;
    const style=getComputedStyle(root),text=style.getPropertyValue('--muted').trim(),line=style.getPropertyValue('--line').trim();
    const color=style.getPropertyValue('--fin-blue').trim();
    const zoneLabel=(t:Time)=>typeof t==='number'?clock(t,zone,true):typeof t==='string'?t:
      [t.year,String(t.month).padStart(2,'0'),String(t.day).padStart(2,'0')].join('-');
    const chart=createChart(root,{autoSize:true,layout:{background:{type:ColorType.Solid,color:'transparent'},textColor:text,
      fontFamily:'Arial, sans-serif',attributionLogo:true},grid:{vertLines:{visible:false},horzLines:{color:line,style:LineStyle.Dotted}},
      rightPriceScale:{borderVisible:false,scaleMargins:{top:.12,bottom:.12}},
      timeScale:{borderVisible:false,timeVisible:minutes,secondsVisible:false,fixLeftEdge:true,fixRightEdge:true,
        tickMarkFormatter:minutes?(t:Time)=>clock(Number(t),zone):undefined},
      localization:{locale:'zh-CN',timeFormatter:zoneLabel},handleScroll:{mouseWheel:false,vertTouchDrag:false},
      handleScale:{mouseWheel:false,pinch:true}});
    const area=chart.addSeries(AreaSeries,{lineColor:color,lineWidth:2,topColor:'rgba(57,105,232,.22)',bottomColor:'rgba(57,105,232,.01)',
      priceLineVisible:false,priceFormat:{type:'price',precision:digits,minMove:10**(-digits)}});
    area.setData(points.map(p=>({time:p.time as string|UTCTimestamp,value:p.value})));
    const reset=()=>{if(caption.current)caption.current.textContent=zoneLabel(points[0].time as Time)+' — '+zoneLabel(points.at(-1)!.time as Time);};
    reset();
    chart.subscribeCrosshairMove(p=>{
      const datum=p.seriesData.get(area);
      if(!p.time||!datum||!('value' in datum)||!caption.current){reset();return;}
      caption.current.textContent=zoneLabel(p.time)+'   '+price(datum.value,digits)+' '+q.unit;
    });
    chart.timeScale().fitContent();
    return ()=>chart.remove();
  },[points,zone,digits,q.unit,minutes]);
  if(points.length<2)return <p className="mk-empty">{uiText("来源未提供足够的历史点位，已保留可用报价。")}{!minutes&&q.asset==='bond'&&q.region==='CN'?uiText("可切换到分时。"):''}</p>;
  return <><div className="mk-chart-caption"><span ref={caption}/><span>{minutes?(q.region==='US'?uiText("美东时间"):uiText("北京时间")):uiText("交易日")}</span></div>
    <div className="mk-plot" ref={host} aria-label={q.name+uiText("走势")}/>
    <details className="mk-data"><summary>{uiText("查看采样数据与图表署名")}</summary>
      <small>TradingView Lightweight Charts™ · Copyright © 2026 TradingView, Inc. · <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView</a> · <a href="/assets/fin-notices.txt" target="_blank">{uiText("开源说明")}</a></small>
      <ol>{points.slice().reverse().map(p=><li key={p.time}>{typeof p.time==='number'?clock(p.time,zone,true):p.time}　{price(p.value,digits)} {q.unit}</li>)}</ol>
    </details></>;
}

export default function MarketChart({q,tick}:{q:Quote;tick:number}){
  const dailyOnly=q.region==='HK'&&q.asset==='bond';
  const [period,setPeriod]=useState(!dailyOnly&&(q.history?.length||0)<2?'day':'3');
  const minutes=period==='day';
  const intraday=useResource<{source:string;interval:number;history:Point[]}>(minutes?'/api/v1/markets/intraday?symbol='+encodeURIComponent(q.symbol):'',tick);
  const points=useMemo(()=>{
    if(period==='day')return intraday.data?.history||[];
    const all=q.history||[],end=new Date(String(all.at(-1)?.time));
    const start=new Date(end);
    start.setUTCDate(1);
    start.setUTCMonth(start.getUTCMonth()-Number(period));
    const lastDay=new Date(Date.UTC(start.getUTCFullYear(),start.getUTCMonth()+1,0)).getUTCDate();
    start.setUTCDate(Math.min(end.getUTCDate(),lastDay));
    return all.filter(p=>Date.parse(String(p.time))>=start.getTime());
  },[period,intraday.data,q.history]);
  const last=points.at(-1)?.time;
  const different=minutes&&typeof last==='number'&&clock(last,q.region==='US'?'America/New_York':'Asia/Shanghai',true).slice(0,10)!==q.at?.slice(0,10);
  return <Tabs value={period} onValueChange={setPeriod}>
    <div className="mk-chart-tools"><strong>{minutes?(intraday.data?intraday.data.interval+(" " + uiText("分钟 ·") + " ")+intraday.data.source:uiText("分时走势")):q.unit==='%'?uiText("收益率走势"):uiText("价格走势")}<small>{!minutes&&q.unit!=='%'?(" " + uiText("· 日线，按来源收盘价")):''}</small></strong>
      <TabsList aria-label={uiText("图表周期")}>{(['day','1','3','6'] as const).filter(k=>!dailyOnly||k!=='day').map(k=><TabsTrigger key={k} value={k}>{periods[k]}</TabsTrigger>)}</TabsList></div>
    <TabsContent value={period}>
      {minutes&&intraday.error&&<p className="mk-warning">{uiText("分时更新失败。")}{intraday.data?uiText("保留上次曲线。"):uiText("可切换到日线。")}</p>}
      {different&&<p className="mk-warning">{uiText("分时与最新报价的日期不同，请以图上时间为准。")}</p>}
      {minutes&&intraday.busy&&!intraday.data?<p className="mk-empty">{uiText("正在读取分时…")}</p>:<Plot q={q} points={points} minutes={minutes}/>}
    </TabsContent>
  </Tabs>;
}
