import { uiText } from '../../i18n/locale';
import {useState} from 'react'
import Decimal from 'decimal.js'
import {asSource, type Start} from './records'
import {type Point,money,signed} from './forecastReview'
import {useDesk} from './workspace'

const D=Decimal.clone({precision:60})
const summarize=(values:Decimal[])=>values.reduce((sum,x)=>sum.plus(x),new D(0)).div(values.length)
const fmt=(x:Decimal)=>money(x.toDecimalPlaces(3))
type Result={points:Point[]; train:number; validation:number; adjustment:Decimal; chosen:boolean;
  valid:[Decimal,Decimal]; test:[Decimal,Decimal]; errors:Decimal[]; rolling:Decimal[]; rollingTest:Decimal}

// As-of dates, not row insertion dates, define this historical simulation.
// The check deliberately excludes same-day releases without time-of-day evidence.
export function trial(rows:Point[],train:number,validation:number):Result|string{
  if(rows.some(r=>r.forecast.actual==null||!r.forecast.released_on||!r.forecast.proof))
    return '范围内有未披露或缺少原件的记录。请按信息截止日缩小范围。'
  if(train<2||validation<1||train+validation>=rows.length)return '至少需要两期训练、一期验证和一期测试。'
  if(new Set(rows.map(r=>r.forecast.period.normalize('NFKC').trim())).size!==rows.length)return '同一期间有多份预测，请先核对序列。'
  for(const [i,r] of rows.entries()){
    const f=r.forecast
    if(f.as_of>=f.released_on!||i>0&&rows[i-1].forecast.released_on!>=f.as_of)
      return '无法确认上一期实绩在下一次预测前已经披露。为避免提前使用实绩，暂停分段检验。'
  }
  const errors=rows.map(r=>new D(r.forecast.actual!).minus(r.forecast.expected))
  const adjustment=summarize(errors.slice(0,train))
  const measure=(sample:Decimal[]):[Decimal,Decimal]=>[summarize(sample.map(e=>e.abs())),summarize(sample.map(e=>e.minus(adjustment).abs()))]
  const valid=measure(errors.slice(train,train+validation))
  const chosen=valid[1].lt(valid[0])
  const test=measure(errors.slice(train+validation))
  const rolling=errors.map((_,i)=>i<train?new D(0):summarize(errors.slice(i-train,i)))
  const rollingTest=summarize(errors.map((e,i)=>e.minus(rolling[i]).abs()).slice(train+validation))
  return {points:rows,train,validation,adjustment,chosen,valid,test,errors,rolling,rollingTest}
}
function report(v:Result):Start{
  const {points,errors,chosen,train,validation,adjustment,valid,test}=v
  const last=points[points.length-1].forecast
  const labels=[uiText("原预测"),uiText("均值纠偏")]
  const lines=points.map(({forecast:f},i)=>{
    const section=i<train?'训练':i<train+validation?'验证':'测试'
    const adj=i<train?'—':fmt(new D(f.expected).plus(adjustment))
    const moving=i<train?['—','—']:[fmt(v.rolling[i].plus(f.expected)),fmt(errors[i].minus(v.rolling[i]))]
    return '| '+[section,f.period.replaceAll('|','／'),f.as_of,f.released_on,f.expected,adj,f.actual,fmt(errors[i]),...moving].join(' | ')+' |'
  })
  const title=last.metric+(" " + uiText("· 分段检验"))
  const brief='按验证期选择'+labels[Number(chosen)]+'，测试期平均绝对误差 '+fmt(test[Number(chosen)])+' '+last.unit
  const markdown=['# '+title,brief,
    '按信息截止日排序。训练期用实绩减原预测的平均值 '+signed(adjustment.toDecimalPlaces(3))+' 作固定修正。验证期误差相同时保留原预测。测试结果不参与选择。',
    '平均绝对误差（'+last.unit+'）按原预测、纠偏依次为验证期 '+valid.map(fmt).join(' / ')+'，测试期 '+test.map(fmt).join(' / ')+'。',
    '独立参照采用此前 '+train+' 期已披露偏差的滚动均值，加回原预测。滚动测试期平均绝对误差 '+fmt(v.rollingTest)+' '+last.unit+'。此参照不参与选型。',
    '| 分段 | 期间 | 信息截止日 | 披露日 | 原预测 | 固定纠偏 | 实绩 | 实绩减原预测 | 滚动预测 | 实绩减滚动预测 |\n|---|---|---|---|---:|---:|---:|---:|---:|---:|\n'+lines.join('\n'),
    '历史方法复盘，可能存在样本偏差，不能作为真实前瞻成绩。逐期版本见引用。'].join('\n\n')
  return {kind:'document',values:{title:title.slice(0,160),brief,origin:'replay',category:'预测检验',sources:points.map(asSource)},data:{markdown}}
}
export default function ForecastTrial({rows}:{rows:Point[]}){
  const d=useDesk(),n=rows.length
  const [train,setTrain]=useState(Math.max(2,Math.floor(n*.5)))
  const [validation,setValidation]=useState(Math.max(1,Math.floor(n*.25)))
  const result=trial(rows,train,validation)
  return <details className="adk-panel adk-trial"><summary>{uiText("训练、验证与测试　·　检验预测偏差")}</summary>
    <p>{uiText("在训练期计算「实际减预测」的平均值，加回后续原预测。验证期按平均绝对误差选取方案，平手保留原预测。测试期不参与选型。")}</p>
    <div className="adk-row">
      <label>{uiText("训练期数") + " "}<select className="adk-input" value={train} onChange={e=>{const count=Number(e.target.value);setTrain(count);setValidation(Math.min(validation,n-count-1))}}>
        {Array.from({length:n-3},(_,i)=><option key={i}>{i+2}</option>)}</select></label>
      <label>{uiText("验证期数") + " "}<select className="adk-input" value={validation} onChange={e=>setValidation(Number(e.target.value))}>
        {Array.from({length:n-train-1},(_,i)=><option key={i}>{i+1}</option>)}</select></label>
      <b>{uiText("测试") + " "}{n-train-validation}{" " + uiText("期")}</b>
    </div>
    {typeof result==='string'?<p className="adk-period-watch">{result}</p>:<>
      <p>{uiText("训练修正量") + " "}{signed(result.adjustment.toDecimalPlaces(3))}{" " + uiText("·　验证期选择") + " "}<b>{result.chosen?uiText("均值纠偏"):uiText("原预测")}</b></p>
      <p>{uiText("平均绝对误差（")}{rows[0].forecast.unit}）</p>
      {['原预测','均值纠偏'].map((label,i)=><div key={label} className="adk-row"><b>{label}</b><span>{uiText("验证") + " "}{fmt(result.valid[i])}</span><span>{uiText("测试") + " "}{fmt(result.test[i])}</span></div>)}
      <details><summary>{uiText("滚动回测　·　测试期平均绝对误差") + " "}{fmt(result.rollingTest)}</summary>
        <p>{uiText("每期只取前") + " "}{train}{" " + uiText("期已披露的平均偏差，加回本期原预测。单独作为参照，不参与上方选型。")}</p>
        {rows.map(({id,forecast:f},i)=>i>=train&&<div key={id} className="adk-row">
          <b>{f.period} · {i<train+validation?uiText("验证"):uiText("测试")}</b><span>{uiText("滚动预测") + " "}{fmt(result.rolling[i].plus(f.expected))}</span>
          <span>{uiText("实绩减滚动预测") + " "}{fmt(result.errors[i].minus(result.rolling[i]))}</span>
        </div>)}
      </details>
      <p className="adk-subtle">{uiText("历史回放。调整分段会重新选型和计算，请勿将反复调参后的结果当成前瞻成绩。")}</p>
      {!d.ro&&<button className="adk-btn adk-border" onClick={()=>void d.create(report(result)).catch(e=>d.notify(e.message))}>{uiText("保存检验报告与逐期依据")}</button>}
    </>}
  </details>
}
