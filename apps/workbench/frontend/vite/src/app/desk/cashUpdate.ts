import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {fmt,pair,parseSeries,positive,references,type CashRow} from './cashOutlook'
import {asSource,today,validSourceUrl,type Entry,type Start,type Source} from './records'

const D=Decimal.clone({precision:48})
export const method='沿用上年同季经营现金和购建，各乘上一完整年度对前一年度的同比倍数，分别四舍五入到百万美元后相减。同期另以去年同季不变作对照。'
export const scope='集团 · 自然季 · 百万美元 · 购建毛额取正数。经营现金减购建为余量，独立于融资、资产出售回款和非现金租赁。'
const total=(rows:CashRow[])=>rows.reduce((sum,r)=>sum.add(r.net),new D(0))
function estimate(history:CashRow[],target:string){
  const year=Number(target.slice(0,4))
  const lookup=(n:number,s:string)=>history.find(r=>r.period===String(year-n)+s)
  const a=lookup(2,'Q4'),b=lookup(1,'Q4'),same=lookup(1,target.slice(4))
  if(!same||!a||!b||[a,b].some(x=>x.ytd.oc.lte(0)||x.ytd.cap.lte(0)))return
  const calc=(k:'oc'|'cap')=>same[k].times(b.ytd[k]).div(a.ytd[k]).round()
  return {...pair(calc('oc'),calc('cap')),same,annual:[a,b]}
}
export function inspectUpdate(raw:string,anchor:string){
  const rows=parseSeries(raw)
  const i=rows.findIndex(r=>r.period===anchor)
  if(i<3||i>=rows.length-1)throw Error(uiText("请选择已有四季记录、且至少还有一季新披露的基期。"))
  const stamp=rows[i].date
  if(rows.some((r,k)=>k&&rows[k-1].date>=r.date))throw Error(uiText("资料齐备日没有按季度递增，请核对补报、修订和实际可用时间。"))
  const prior=total(rows.slice(i-3,i+1))
  const tests=rows.slice(i+1).map((actual,k)=>{
    const j=i+k+1,history=rows.slice(0,j)
    const threshold=total(history.slice(-3)).neg()
    const after=actual.net.minus(threshold)
    const model=estimate(history,actual.period)
    const error=model&&actual.net.minus(model.net)
    return {actual,model,threshold,after,error,oc:model&&actual.oc.minus(model.oc),cap:model&&model.cap.minus(actual.cap)}
  })
  const valid=tests.flatMap(t=>t.model&&t.error?[{error:t.error.abs(),control:t.actual.net.minus(t.model.same.net).abs()}]:[])
  const avg=(key:'error'|'control')=>valid.reduce((v,x)=>v.add(x[key]),new D(0)).div(valid.length)
  const last=tests.at(-1)!,r=last.actual,year=Number(r.period.slice(0,4)),q=Number(r.period[5])
  const target=q===4?(year+1)+'Q1':year+'Q'+(q+1)
  const next=estimate(rows,target)
  const threshold=total(rows.slice(-3)).neg()
  const delta=last.after.minus(prior)
  const watch=target+' 单季余量至少达到 '+fmt(threshold)+'，滚动四季才能覆盖毛购建。'
  const brief=anchor+' 至 '+r.period+'，滚动四季余量从 '+fmt(prior)+' 变为 '+fmt(last.after)+'，变化 '+positive(delta)+'。'+watch
  const score=valid.length?'可检验 '+valid.length+' 季。年度倍数法平均绝对误差 '+fmt(avg('error'))+'，去年同季法 '+fmt(avg('control'))+'。':'缺少两个完整年度的正值基数，暂不评价年度倍数法。'
  return {rows,anchor,stamp,prior,tests,last,delta,watch,brief,target,next,threshold,score}
}
export type Result=ReturnType<typeof inspectUpdate>
export type Guidance={proceeds:string;annual:string;url:string}
export function netCheck(r:Result,g:Guidance){
  if(!g.proceeds&&!g.annual&&!g.url)return ''
  const a=r.last.actual
  if(!a.period.endsWith('Q3')||!r.next)throw Error(uiText("净额指引校验需三季报及完整的第四季模型基数。"))
  if(!validSourceUrl(g.url)||![g.proceeds,g.annual].every(x=>/^\d{1,15}(\.\d{1,6})?$/.test(x)))
    throw Error(uiText("请同时核对前三季累计处置与激励、全年净购建指引和披露网址。"))
  const paid=a.ytd.cap.minus(g.proceeds)
  const remaining=new D(g.annual).minus(paid)
  const oc=a.ytd.oc.plus(r.next.oc)
  return ['按净额核对（百万美元）','前三季毛购建 '+fmt(a.ytd.cap)+' 减出售及激励回款 '+fmt(new D(g.proceeds))+'，净额 '+fmt(paid)+'。',
    '若全年净购建约为 '+fmt(new D(g.annual))+'，第四季隐含净购建约 '+fmt(remaining)+'。沿用经营现金试算，第四季净口径余量约 '+fmt(r.next.oc.minus(remaining))+'，全年约 '+fmt(oc.minus(g.annual))+'。',
    '要使毛购建模型与指引同时成立，第四季出售及激励回款需约 '+fmt(r.next.cap.minus(remaining))+'。这只是差额检验，不能当作回款预测。'].join(' ')
}
export const columns=[uiText("期间"),uiText("单季经营现金"),uiText("单季购建"),uiText("单季余量"),uiText("平衡门槛¹"),uiText("滚动四季余量")]
export const drivers=[uiText("期间"),uiText("模型余量"),uiText("实际余量"),uiText("偏差"),uiText("经营现金贡献"),uiText("购建贡献"),uiText("去年同季余量")]
export const cashTable=(r:Result)=>r.tests.map(t=>[t.actual.period,...[t.actual.oc,t.actual.cap,t.actual.net,t.threshold,t.after].map(fmt)])
export const errorTable=(r:Result)=>r.tests.map(t=>[t.actual.period,...[t.model?.net,t.actual.net,t.error,t.oc,t.cap,t.model?.same.net].map(n=>n?fmt(n):'—')])
const table=(head:string[],rows:string[][])=>[head,head.map(()=>'---'),...rows].map(x=>'| '+x.join(' | ')+' |').join('\n')
export type UpdateEvent={date:string;url:string;note:string}
export function eventSource(event:UpdateEvent,stamp:string):Source|undefined{
  if(!event.date&&!event.url&&!event.note.trim())return
  const {date,url,note}=event
  if(!validSourceUrl(url)||!note.trim()||!date||date<=stamp||date>today()||!Number.isFinite(Date.parse(date))||new Date(date).toISOString().slice(0,10)!==date)
    throw Error(uiText("补充事件请填写基期披露后、截至今天的公开日期、原件网址和影响说明。"))
  return {kind:'web',title:date+' · '+note.trim().slice(0,72),id:crypto.randomUUID(),url,period:date,locator:note.trim()}
}
export function buildUpdate(r:Result,name:string,original:Entry,linked:Entry[],event:UpdateEvent,opinion:string,manual:boolean,g:Guidance):Start{
  const extra=eventSource(event,r.stamp)
  const guidance=netCheck(r,g)
  const refs=[asSource(original),...linked.map(asSource),...references(name,r.rows),...(extra?[extra]:[])]
  if(guidance)refs.push({kind:'web',title:name+' · 净购建指引核对',id:crypto.randomUUID(),period:r.last.actual.period,url:g.url,locator:guidance})
  const next=r.next,old=original.next_check||original.forecast?.next_check
  const title=name+'｜'+r.last.actual.period+(" " + uiText("扩建现金复核与下一季门槛"))
  const markdown=[
    r.brief,scope,'**原判断与检验范围**　'+original.title+' · v'+original.revision+'。基期 '+r.anchor+'，资料齐备日 '+r.stamp+'。最新原表 '+r.last.actual.date+'。'+(manual?'使用手工输入，需对照原件。':'使用数据库自然年累计首报。')+'历史回放，不能计为披露前的实盘预测。',
    original.brief,old?'原先待核对　'+old:'',
    '## 披露后的变化',table(columns,cashTable(r)),'¹ 滚动四季达到零所需的本季余量，等于此前三季余量合计的相反数。',
    '## 沿用原规则，误差来自哪里',method,table(drivers,errorTable(r)),r.score+' 偏差为实际减预测。经营现金贡献为实际减预测，购建贡献为预测减实际，空缺不按零处理。',
    guidance?'## 与管理层指引交叉核对':'',guidance,
    extra?'## 补充披露 · '+event.date:'',extra?event.note+'\n\n原件见引用。事件单列，未加进经营现金或购建。':'',
    '## 研究员复核意见',opinion,'## 下一次检验',r.watch,
    next?'年度倍数法外推 '+r.target+' 经营现金 '+fmt(next.oc)+'，购建 '+fmt(next.cap)+'，余量 '+fmt(next.net)+'，与滚动平衡门槛相差 '+positive(next.net.minus(r.threshold))+'。试算待验证。':'',
    '## 需复核的关联记录',linked.map(x=>'- '+x.title+' · v'+x.revision).join('\n')||'本次没有额外选取关联记录。原判断保持不变。',
    '## 计算输入与来源',table(['期间','资料齐备日','累计经营现金','累计购建','单季余量'],r.rows.map(x=>[x.period,x.date,fmt(x.ytd.oc),fmt(x.ytd.cap),fmt(x.net)])),
    '原表出处按版本保存在引用中。'
  ].filter(Boolean).join('\n\n')
  return {kind:'document',values:{title,category:'披露复核',origin:'replay',brief:r.brief+' 历史回放，非事前预测。'+opinion,links:Array.from(new Set([original.id,...linked.map(x=>x.id),...original.links])).slice(0,160),
    sources:refs,next_check:r.watch,tags:[r.anchor,r.last.actual.period,'现金覆盖','模型复盘']},data:{markdown}}
}
