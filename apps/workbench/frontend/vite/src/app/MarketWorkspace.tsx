import { uiText, displayLocale } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';
import {useSearchParams} from 'react-router';
import {ArrowDownUp,ArrowRight,BookOpen,ChartNoAxesCombined,ChevronRight,Database,ExternalLink,FileSearch,Pause,Play,RefreshCw,Search,Star} from 'lucide-react';
import {Table,TableBody,TableCell,TableHead,TableHeader,TableRow} from '../ui/table';
import {Tooltip,TooltipContent,TooltipTrigger} from '../ui/tooltip';
import {browserOwner} from './IdentityBoundary';
import {ProjectNavigation} from './ProjectNavigation';
import {useWorkspaceProjects} from './workspaceProjects';
import MarketChart,{Spark} from './MarketChart';
import {assets,change,direction,library,old,precision,price,regions,research,stamp,useResource,type Asset,type Board,type Quote,type Region} from './market';
import './research-session.css';
import './workspace-design.css';
import './market.css';

type Company={entity_id:string;name:string;ticker:string;source_count:number};
type Document={id:string;title:string;category:string;published_at?:string};
const watchKey=()=>'finsight.watch.v1:'+browserOwner;
function readWatch():string[]{
  try{
    const rows=JSON.parse(localStorage.getItem(watchKey())||'[]');
    return Array.isArray(rows)?rows.filter((s):s is string=>typeof s==='string').slice(0,20):[];
  }catch{return [];}
}
function ResearchLinks({q}:{q:Quote}){
  const match=useResource<{items:Company[];next_offset:number|null}>(q.ticker?'/api/v1/data-library/companies?limit=200&query='+encodeURIComponent(q.ticker):'');
  const exact=match.data?.items.filter(c=>c.ticker.toUpperCase()===q.ticker.toUpperCase())||[];
  const company=exact.length===1&&match.data?.next_offset==null?exact[0]:null;
  const card=useResource<{sources:Document[]}>(company?'/api/v1/data-library/companies/'+encodeURIComponent(company.entity_id):'');
  const sources=card.data?.sources||[];
  const annual=sources.find(d=>/10-K|年报/.test(d.title));
  const featured=[...new Set([annual,...sources].filter((s):s is Document=>!!s))].slice(0,2);
  const snapshot=q.price!=null?'行情参考（'+q.source+'，'+stamp(q)+'，可能延迟）：'+price(q.price,precision(q))+' '+q.unit+'。':'';
  const subject=q.name+'（'+q.symbol+'，'+regions[q.region]+'）';
  const question='请研究'+subject+'近期'+(q.unit==='%'?'收益率':'价格')+'变化的主要驱动因素，区分已披露事实与待验证的解释，并附原始来源和对应期间。'+snapshot;
  return <section className="mk-research">
    <header>
      <a className="fin-primary" href={research(question)}><FileSearch size={16}/>{uiText("准备研究")}<ArrowRight size={15}/></a></header>
    {match.busy?<p>{uiText("正在匹配证券代码…")}</p>:company?<><div className="mk-links">
      <a href={library(company.entity_id)}><BookOpen size={16}/>{uiText("知识库 ·") + " "}{company.source_count}{" " + uiText("份资料")}</a>
      <a href={'/workspace/assets?view=financial-data&company='+encodeURIComponent(company.entity_id)}><Database size={16}/>{uiText("财务数据")}</a>
      <a href={'/workspace/assets?view=companies&company='+encodeURIComponent(company.entity_id)}>{uiText("公司全景")}<ChevronRight size={15}/></a></div>
      {card.error&&<p>{uiText("暂时无法读取资料目录。")}</p>}
      {featured.length>0&&<details className="mk-related"><summary>{uiText("直达披露原文 ·") + " "}{featured.length}{" " + uiText("份")}</summary>{featured.map(d=><a className="mk-document" key={d.id} href={library(company.entity_id,d.id)}><span>{d.title}</span><time>{d.published_at||uiText("日期待核")}</time><ChevronRight size={14}/></a>)}</details>}</>:
      <p>{match.error?uiText("未能读取公司目录。"):q.ticker?uiText("资料库中没有唯一匹配的证券代码。"):uiText("这一类标的没有直接关联的公司档案。")} <a href={library('','',q.ticker||'')}>{uiText("查找公开资料 →")}</a></p>}
  </section>;
}

function ClosingCurve({q}:{q:Quote}){
  const max=Math.max(1,...q.curve!.map(p=>Math.abs(p.value)));
  return <section className="mk-curve">
    <h3>{uiText("同日收市收益率 · 按到期日排列")}</h3>
    <p className="mk-foot">{uiText("到期") + " "}{q.maturity}{" " + uiText("票息") + " "}{price(q.coupon,3)}{uiText("%　参考价") + " "}{price(q.bondPrice,2)}</p>
    <p className="mk-foot">{uiText("横条对应各券收益率的绝对值，右侧列出实际收益率。该来源只提供当期截面，变动留空。")}</p>
    <ol>{q.curve!.map(n=><li key={n.symbol} data-current={n.symbol===q.symbol}>
      <time>{n.maturity}</time><span>{n.symbol}</span><i style={{width:(Math.abs(n.value)/max*100)+'%'}}/><b>{price(n.value,3)}%</b>
    </li>)}</ol>
  </section>;
}

function Details({q,tick,back}:{q:Quote;tick:number;back:()=>void}){
  const digits=precision(q);
  return <div className="mk-detail">
    <button className="mk-back" onClick={back}>{uiText("← 返回行情列表")}</button>
    <section className="mk-quote">
      <div className="mk-quote-head"><div><span className="fin-eyebrow">{q.symbol}　/　{regions[q.region]} · {assets[q.asset]}</span><h2>{q.name}</h2></div>
        <div className="mk-price"><b>{price(q.price,digits)} <small>{q.unit}</small></b><strong className={direction(q)}>{change(q)}</strong></div></div>
      <div className="mk-meta">{q.url&&<a href={q.url} target="_blank" rel="noreferrer">{q.source} <ExternalLink size={12}/></a>}<time>{stamp(q)}</time>
        {old(q)&&<span className="mk-badge">{uiText("超过 36 小时")}</span>}{q.error&&<span className="mk-badge">{q.price==null?uiText("暂缺报价"):uiText("更新失败 · 保留旧值")}</span>}</div>
      <ResearchLinks q={q}/>
      {q.curve?<ClosingCurve q={q}/>:q.price!=null&&<><MarketChart q={q} tick={tick}/>
        <dl className="mk-stats">{[[q.unit==='%'?'前次收益率':'前收',q.previous],['开盘',q.opening],['最高',q.high],['最低',q.low]].map(([k,v])=>
          <div key={String(k)}><dt>{k}</dt><dd>{price(v as number|undefined,digits)}</dd></div>)}</dl></>}
      <p className="mk-foot">{q.curve?uiText("列表中的期限历史取自金管局统计月报，观测日期和逐券报价分别标示。"):q.unit==='%'?uiText("收益率用 % 表示，变动与前次观测比较。1 个基点（bp）等于 0.01 个百分点。"):q.asset==='fund'?uiText("展示交易所 ETF 成交价，基金净值另行披露。"):q.asset==='bond'?uiText("上交所债券报价，按每百元面值列示。"):uiText("涨跌幅相对前收。红色表示上涨，绿色表示下跌。")}</p>
    </section>
  </div>;
}

export default function MarketWorkspace(){
  const projects=useWorkspaceProjects();
  const [params,setParams]=useSearchParams();
  const region=(Object.hasOwn(regions,params.get('region')||'')?params.get('region'):'US') as Region;
  const asset=(Object.hasOwn(assets,params.get('asset')||'')?params.get('asset'):'stock') as Asset;
  const [watch,setWatch]=useState(readWatch),[message,setMessage]=useState('');
  const [tick,setTick]=useState(0),[auto,setAuto]=useState(true),[sort,setSort]=useState(0);
  const search=params.get('q')||'',symbol=params.get('symbol');
  const url='/api/v1/markets/board?'+new URLSearchParams({region,asset,...(asset==='watch'?{symbols:watch.join(',')}:{})});
  const board=useResource<Board>(url,tick);
  const detailRef=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(!auto)return;
    const refresh=()=>{if(!document.hidden)setTick(n=>n+1);};
    const timer=setInterval(refresh,60000);
    document.addEventListener('visibilitychange',refresh);
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',refresh);};
  },[auto]);
  const lookup=(s:string)=>board.data!.quotes.find(q=>q.symbol===s)!;
  const items=(board.data?.selected||[]).map(lookup).filter(q=>(q.name+' '+q.symbol).toLowerCase().includes(search.trim().toLowerCase()));
  if(sort&&asset!=='watch')items.sort((a,b)=>a.change==null?1:b.change==null?-1:sort*(a.change-b.change));
  const selected=items.find(i=>i.symbol===symbol)||items[0];
  const showing=!!selected&&params.get('detail')==='1';
  function select(next:Region,type:Asset,id?:string,keepSearch=true){
    setParams({region:next,asset:type,...(id?{symbol:id,detail:'1'}:{}),...(keepSearch&&id&&next===region&&type===asset&&search?{q:search}:{})});
    if(id&&window.matchMedia('(max-width: 940px)').matches)requestAnimationFrame(()=>detailRef.current?.scrollIntoView({block:'start'}));
  }
  function toggle(s:string){
    if(!watch.includes(s)&&watch.length>=20){setMessage(uiText("自选最多 20 个，请先移除一个。"));return;}
    const next=watch.includes(s)?watch.filter(v=>v!==s):[...watch,s];
    try{localStorage.setItem(watchKey(),JSON.stringify(next));setMessage('');}catch{setMessage(uiText("浏览器无法保存自选，本次选择仅在当前页面有效。"));}
    setWatch(next);
  }
  return <div className="fs-workspace pw-shell mk-shell" data-theme={localStorage.getItem('finsight.theme')||'system'}>
    <ProjectNavigation projects={projects.index.projects} global="markets"/>
    <main className="pw-main mk-main">
      <header className="mk-heading"><div><span className="fin-eyebrow">MARKET MONITOR</span><h1>{uiText("市场行情")}</h1></div>
        <div className="mk-refresh"><span className={auto?'mk-pulse':''}>{auto?uiText("每分钟检查"):uiText("已暂停")}{board.checked?' · '+board.checked.toLocaleTimeString(displayLocale,{hour12:false}):''}</span>
          <button aria-label={auto?uiText("暂停自动刷新"):uiText("恢复自动刷新")} title={auto?uiText("暂停自动刷新"):uiText("恢复自动刷新")} onClick={()=>setAuto(!auto)}>{auto?<Pause size={14}/>:<Play size={14}/>}</button>
          <button disabled={board.busy} onClick={()=>setTick(t=>t+1)}><RefreshCw size={14}/>{board.busy?uiText("读取中"):uiText("刷新")}</button></div></header>
      <div className="mk-ribbon" aria-label={uiText("全球主要指数")}>{!board.data&&<p role="status">{board.busy?uiText("正在同步主要指数…"):uiText("暂无指数数据")}</p>}{(board.data?.benchmarks||[]).map(lookup).map(q=>
        <button key={q.symbol} onClick={()=>select(q.region,'index',q.symbol,false)} aria-label={uiText("查看")+q.name}>
          <div><strong>{q.name}</strong><small>{q.at?.slice(5,10)||uiText("暂无")}{q.error?(" " + uiText("· 更新失败")):old(q)?(" " + uiText("· 较早")):''}</small></div>
          <div><b>{price(q.price)}</b><span className={direction(q)}>{change(q)}</span></div>
          <span className={direction(q)}><Spark points={q.history}/></span>
        </button>)}</div>
      <div className="mk-controls">
        <div role="group" aria-label={uiText("市场地区")}>{(Object.keys(regions) as Region[]).map(k=><button key={k} aria-pressed={region===k&&asset!=='watch'} onClick={()=>select(k,asset==='watch'?'stock':asset)}>{regions[k]}</button>)}</div>
        <div role="group" aria-label={uiText("资产类别")}>{(Object.keys(assets) as Asset[]).map(k=><button key={k} aria-pressed={asset===k} onClick={()=>select(region,k)}>{k==='watch'&&<Star size={14}/>}{assets[k]}{k==='watch'&&watch.length?' '+watch.length:''}</button>)}</div>
      </div>
      <div className="mk-note"><span>{region==='HK'&&asset==='bond'?uiText("逐券收市参考与期限历史分列，日期见详情。"):uiText("精选标的 · 公开报价可能延迟，各市场时间以详情为准。")}</span><span>{uiText("指数小图为最近最多 24 个交易日")}</span></div>
      {message&&<p role="status">{message}</p>}
      {board.error&&<p role="alert" className="mk-warning">{uiText("本次行情读取失败。")}{board.data?uiText("仍显示上次结果。"):uiText("请稍后刷新。")}</p>}
      <div className="mk-grid" data-detail={showing} ref={detailRef}>
        <section className="mk-list">
          <label className="mk-search"><Search size={16}/><input type="search" placeholder={uiText("搜索当前列表的名称或代码")} aria-label={uiText("筛选行情")} value={search} onChange={e=>{const p=new URLSearchParams(params);p.set('q',e.target.value);p.delete('detail');setParams(p,{replace:true});}}/></label>
          <Table aria-label={uiText("行情列表")}><TableHeader><TableRow><TableHead>{uiText("名称 / 代码")}</TableHead><TableHead>{uiText("最新")}</TableHead><TableHead aria-sort={sort&&asset!=='watch'?sort>0?'ascending':'descending':'none'}>
            {asset==='watch'?uiText("变动"):<button onClick={()=>setSort(sort===0?-1:sort===-1?1:0)}>{uiText("变动")}<ArrowDownUp size={12}/></button>}</TableHead></TableRow></TableHeader>
            <TableBody>{items.map(q=><TableRow key={q.symbol} data-selected={selected===q} onClick={()=>select(region,asset,q.symbol)}>
              <TableCell><div className="mk-name"><Tooltip><TooltipTrigger asChild><button className="mk-star" aria-label={(watch.includes(q.symbol)?(uiText("移出自选") + " "):(uiText("加入自选") + " "))+q.name} aria-pressed={watch.includes(q.symbol)} onClick={e=>{e.stopPropagation();toggle(q.symbol);}}><Star size={16} fill={watch.includes(q.symbol)?'currentColor':'none'}/></button></TooltipTrigger><TooltipContent sideOffset={6}>{watch.includes(q.symbol)?uiText("移出自选"):uiText("加入自选")}{" " + uiText("· 保存在本机")}</TooltipContent></Tooltip>
                <button aria-current={selected===q?'true':undefined}><strong>{q.name}</strong><small>{q.symbol}{q.error?(" " + uiText("· 更新失败")):old(q)?' · '+q.at?.slice(0,10):''}</small></button></div></TableCell>
              <TableCell>{price(q.price,precision(q))}{q.unit==='%'?'%':''}{asset==='watch'&&<small>{q.unit==='%'?uiText("收益率"):q.unit}</small>}</TableCell>
              <TableCell className={direction(q)}>{change(q)}</TableCell></TableRow>)}</TableBody>
          </Table>
          {!items.length&&<p className="mk-empty">{board.busy?uiText("正在读取行情…"):search?uiText("当前列表没有匹配项，试试切换地区或类别。"):asset==='watch'?uiText("点名称左边的星号，把不同市场的标的放在一起。"):uiText("暂无可用行情。")}</p>}
        </section>
        {selected&&<Details key={selected.symbol} q={selected} tick={tick} back={()=>{const p=new URLSearchParams(params);p.delete('detail');setParams(p);}}/>}
      </div>
      <footer className="mk-end"><ChartNoAxesCombined size={15}/>{uiText("数据来自腾讯行情、Yahoo Finance 和香港金管局。刷新频率不代表交易所推送速度。")}<a href="/assets/fin-notices.txt" target="_blank">{uiText("组件署名")}</a></footer>
    </main>
  </div>;
}
