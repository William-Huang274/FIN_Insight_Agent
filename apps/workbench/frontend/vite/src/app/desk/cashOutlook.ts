import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {formatNumber,today,type Source} from './records'

const D=Decimal.clone({precision:64})
const num=/^-?(?:0|[1-9]\d{0,17})(?:\.\d{1,6})?$/
export const fmt=(x:Decimal)=>formatNumber(x.toDecimalPlaces(3).toFixed())
export const positive=(x:Decimal)=>x.gt(0)?'+'+fmt(x):fmt(x)
export const columns='期间\t资料齐备日\t累计经营现金\t累计现金购建\t本期原表网址\t版本定位'
export const label=[uiText("去年同季"),uiText("沿用上季"),uiText("经营现金季节调整 + 购建趋势")]
export const method='经营现金按去年同季加最近两季同比增量的均值估算。购建以最近四季单季付款对时间做线性回归，外推一期，下限为零。各期只用此前披露值。'
export function pair(oc:Decimal,cap:Decimal){return {oc,cap,net:oc.minus(cap)}}
type Pair=ReturnType<typeof pair>
export type CashRow=Pair&{period:string;date:string;url:string;locator:string;ytd:Pair}
function next(period:string){
  const q=Number(period[5])
  return q===4?String(Number(period.slice(0,4))+1)+'Q1':period.slice(0,5)+(q+1)
}
const ends=['03-31','06-30','09-30','12-31']
export function parseSeries(text:string){
  const lines=text.trim().split(/\r?\n/)
  if(lines[0].startsWith('期间\t'))lines.shift()
  if(lines.length>80)throw Error(uiText("单次最多核对 80 季。"))
  const rows:CashRow[]=[]
  for(const raw of lines){
    const [period,date,cash,spend,url,locator='',...rest]=raw.split('\t').map(x=>x.trim())
    const prior=rows.at(-1)
    const prefix='第 '+(rows.length+1)+' 期'
    if(!/^(19|20)\d\dQ[1-4]$/.test(period)||(!prior&&!period.endsWith('Q1'))||(prior&&next(prior.period)!==period))
      throw Error(prefix+uiText("应为")+(prior?next(prior.period):uiText("首年 Q1"))+uiText("，请按时间连续输入，不得重复。"))
    const end=period.slice(0,4)+'-'+ends[Number(period[5])-1]
    if(!/^\d{4}-\d\d-\d\d$/.test(date)||!Number.isFinite(Date.parse(date))||new Date(date).toISOString().slice(0,10)!==date||date<=end||date>today())
      throw Error(period+(" " + uiText("的资料齐备日必须晚于季末，且不得晚于今天。")))
    if(!num.test(cash)||!num.test(spend)||rest.length||locator.length>460||!/^https?:\/\/[^\s<>|]+$/i.test(url||'')||url.length>1600||!URL.canParse(url))
      throw Error(period+(" " + uiText("请核对两项累计金额、原表网址和列数。金额不含千分位。")))
    const ytd=pair(new D(cash),new D(spend))
    const prev=prior&&!period.endsWith('Q1')?prior.ytd:pair(new D(0),new D(0))
    const value=pair(ytd.oc.minus(prev.oc),ytd.cap.minus(prev.cap))
    if(value.cap.lt(0))throw Error(period+(" " + uiText("购建付款应按正数输入，年内累计不能减少。请核对修订和口径。")))
    rows.push({...value,period,date,url,locator,ytd})
  }
  return rows
}

// Forecast accepts only the prefix. OLS weights at x=5 for x=1..4
// are [-1/2, 0, 1/2, 1]. No future outcomes enter these estimates.
function estimates(history:CashRow[]):Pair[]{
  const [a,b,c,,e,f]=history.slice(-6)
  const growth=e.oc.minus(a.oc).plus(f.oc.minus(b.oc)).div(2)
  const spending=f.cap.plus(e.cap.minus(c.cap).div(2))
  return [pair(c.oc,c.cap),pair(f.oc,f.cap),pair(c.oc.plus(growth),D.max(0,spending))]
}
export function replay(text:string,validation:number,test:number){
  const rows=parseSeries(text)
  const train=rows.length-test-validation
  if(!Number.isInteger(validation)||!Number.isInteger(test)||train<6||validation<1||test<1)throw Error(uiText("请保留至少 6 季用于初始训练、1 季验证、1 季测试。"))
  const observations=rows.slice(train).map((r,i)=>{
    const before=rows.slice(0,train+i)
    const available=before.reduce((latest,x)=>x.date>latest?x.date:latest,'')
    if(available>=r.date)throw Error(r.period+(" " + uiText("之前的原表没有提前齐备，不能用于当期回测。")))
    const estimatesAtDate=estimates(before)
    return {actual:r,available,estimatesAtDate,errors:estimatesAtDate.map(p=>r.net.minus(p.net))}
  })
  const score=(slice:typeof observations)=>label.map((_,j)=>({
    mae:slice.reduce((s,r)=>s.plus(r.errors[j].abs()),new D(0)).div(slice.length),
    wrong:slice.filter(r=>r.actual.net.isNeg()!==r.estimatesAtDate[j].net.isNeg()&&!r.actual.net.isZero()&&!r.estimatesAtDate[j].net.isZero()).length
  }))
  const valid=score(observations.slice(0,validation))
  const selected=valid.reduce((k,v,i)=>v.mae.lt(valid[k].mae)?i:k,0)
  const last=rows[rows.length-1]
  const carry=last.period.endsWith('Q4')?new D(0):last.ytd.net
  return {rows,train,validation,test,observations,valid,selected,results:score(observations.slice(validation)),carry,
    forecasts:estimates(rows),target:next(last.period),cutoff:rows.reduce((s,r)=>s>r.date?s:r.date,'')}
}
export type Run=ReturnType<typeof replay>
export function scenario(run:Run,cashChange:string,deliveries:string,price:string,delayed:string,choice=-1){
  if(![cashChange,deliveries,price,delayed].every(x=>num.test(x))||[deliveries,price].some(x=>new D(x).lt(-100)))
    throw Error(uiText("请输入有效数字。交付量和单价降幅不得超过 100%。"))
  const index=choice===-1?run.selected:choice
  const base=run.forecasts[index]
  if(!base)throw Error(uiText("请核对情景基准。"))
  const volume=base.cap.mul(deliveries).div(100)
  const prices=base.cap.plus(volume).mul(price).div(100)
  const due=base.cap.plus(volume).plus(prices)
  const total=due.minus(delayed)
  if(total.lt(0))throw Error(uiText("递延金额不能超过当季预计购建付款。"))
  const adjusted=pair(base.oc.plus(cashChange),total)
  const cumulative=adjusted.net.plus(run.carry)
  return {adjusted,cumulative,volume,prices,threshold:adjusted.oc.plus(run.carry),base,index}
}
export function references(name:string,rows:CashRow[]):Source[]{
  return rows.map(r=>({kind:'web',id:crypto.randomUUID(),url:r.url,title:name+' '+r.period+' · 现金流量表',unit:'百万美元',
    period:r.period,locator:['累计经营现金 '+r.ytd.oc.toFixed()+'，累计购建 '+r.ytd.cap.toFixed(),'资料齐备 '+r.date,r.locator].filter(Boolean).join(' · ')}))
}
