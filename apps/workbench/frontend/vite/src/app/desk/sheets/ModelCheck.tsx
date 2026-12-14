import {useMemo,useState} from 'react'
import Decimal from 'decimal.js'
import {address,columnName,parseAddress} from './addresses'
import {scenarioValues} from './budget'
import {calculate,display,type Calculation} from './calculation'
import {Dialog,errorText} from './Dialog'
import {newSheet,uniqueName,used} from './workbook'
import type {Workbook,Worksheet} from './types'
import type {Selection} from '../EditorBridge'
import './model-check.css'

type Row=(string|number)[]
type Result={summary:Row[];detail:Row[];note:string}
type Pair={period:string;actual:Decimal;forecast:Decimal}
const number=(v:Decimal)=>v.toSignificantDigits(13).toNumber()
function metrics(name:string,errors:Decimal[]):Row{
  const mean=(values:Decimal[])=>Decimal.sum(...values).div(values.length)
  return [name,errors.length,number(mean(errors.map(e=>e.abs()))),number(mean(errors.map(e=>e.pow(2))).sqrt()),number(mean(errors))]
}
function validate(pairs:Pair[],train:number,validation:number,window:number):Result{
  if(![train,validation,window].every(x=>Number.isInteger(x)&&x>0)||train+validation>=pairs.length||window>train)
    throw Error('训练、验证和测试各至少保留一期，校正窗口不能超过训练期。')
  const detail:Row[]=[['期间','分组','预测','实际','实际减预测','校正预测','校正误差']]
  const errors:Decimal[]=[],adjusted:Decimal[]=[]
  pairs.forEach(({period,actual,forecast},i)=>{
    const err=actual.minus(forecast)
    const estimate=i>=train?forecast.plus(Decimal.sum(...errors.slice(-window)).div(window)):undefined
    const corrected=estimate?actual.minus(estimate):undefined
    errors.push(err)
    if(corrected)adjusted.push(corrected)
    detail.push([period,i<train?'训练':i<train+validation?'验证':'测试',number(forecast),number(actual),number(err),estimate?number(estimate):'',corrected?number(corrected):''])
  })
  return {summary:[['样本','期数','MAE','RMSE','平均偏差'],metrics('训练 · 原始',errors.slice(0,train)),
    metrics('验证 · 原始',errors.slice(train,train+validation)),metrics('验证 · 校正',adjusted.slice(0,validation)),
    metrics('测试 · 原始',errors.slice(train+validation)),metrics('测试 · 校正',adjusted.slice(validation))],detail,
    note:'以实际减预测计算偏差，逐期加回前 '+window+' 期平均误差。假设上期实际值在本期预测前已知。请核对披露时间与公式，事后回放不能证明事前预测能力。'}
}
function Table({rows}:{rows:Row[]}){
  return <div className="fsx-scroll"><table><tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=>i?<td key={j} title={String(v)}>{typeof v==='number'?v.toLocaleString('en-US',{maximumSignificantDigits:8}):v}</td>:<th key={j}>{v}</th>)}</tr>)}</tbody></table></div>
}
export function ModelCheck({book,sheet,calc,add,ask,close,readOnly}:{book:Workbook;sheet:Worksheet;calc:Calculation;add:(s:Worksheet)=>boolean;ask:(s:Selection)=>void;close:()=>void;readOnly:boolean}){
  const box=used(sheet),cash=sheet.cells.A7?.raw==='去年同季余额（基准）'
  const [vertical,rotate]=useState(sheet.cells.A1?.raw==='期间'&&sheet.cells.B1?.raw==='锁定预测')
  const last=vertical?box.bottom:box.right,fields=vertical?box.right:box.bottom
  const [mode,choose]=useState(sheet.scenarios.length&&!cash?'impact':'test')
  const [period,setPeriod]=useState(1),[actual,setActual]=useState(cash?6:3),[forecast,setForecast]=useState(cash?7:2)
  const [start,from]=useState(cash?5:1),[end,to]=useState(last)
  const count=end-start+1
  const [train,fit]=useState(Math.max(1,Math.floor(count/2))),[valid,verify]=useState(Math.max(1,Math.floor(count/4))),[window,roll]=useState(1)
  const key=(i:number,j:number)=>address(vertical?{r:i,c:j-1}:{r:j-1,c:i})
  const axis=(i:number)=>vertical?String(i+1):columnName(i)
  const field=vertical?'列':'行'
  const example=sheet.name==='驱动假设'&&book.sheets.find(s=>s.name==='现金测算')
  const [target,select]=useState(example?example.id:sheet.id),[cell,watch]=useState(example?'B7':sheet.scenarios[0]?.outputs[0]||'B7')
  const dest=book.sheets.find(s=>s.id===target)!
  const result=useMemo(():Result|string=>{
    try{
      if(mode==='impact'){
        if(!sheet.scenarios.length)throw Error('请先在驱动表的「敏感性」中保存情景，再跨表检查结果。')
        if(!parseAddress(cell)||cell.includes('$'))throw Error('请输入目标单元格，如 B7。')
        const base=calc.get(dest,cell)
        if(!Decimal.isDecimal(base))throw Error('观察格需要有效数值。')
        const summary:Row[]=[['情景','基准','试算','变化','相对变化']],detail:Row[]=[['情景','输入格','原始值','试算值']]
        for(const s of sheet.scenarios){
          const v=calculate(book,scenarioValues(book,sheet,s)).get(dest,cell)
          if(!Decimal.isDecimal(v))throw Error(s.name+' 的结果无效，请核对公式。')
          const delta=v.minus(base)
          summary.push([s.name,number(base),number(v),number(delta),base.isZero()?'—':delta.div(base.abs()).mul(100).toFixed(2)+'%'])
          for(const input of s.inputs)detail.push([s.name,input.cell,display(calc.get(sheet,input.cell)),input.value])
        }
        return {summary,detail,note:'独立对比各个已保存情景。变化按试算减基准，相对变化以基准绝对值为分母。'}
      }
      if(new Set([period,actual,forecast]).size!==3||start>end||start<1||end>last||[period,actual,forecast].some(r=>r>fields+1))throw Error('请检查期间、预测和实际的范围，三项不可重复。')
      const pairs:Pair[]=[],seen=new Set<string>(),units=new Set<string>()
      let prior=''
      for(let c=start;c<=end;c++){
        const pv=calc.get(sheet,key(c,period)),p=display(pv).trim(),a=calc.get(sheet,key(c,actual)),f=calc.get(sheet,key(c,forecast))
        if(typeof pv!=='string'&&!Decimal.isDecimal(pv)||!p||seen.has(p)||!Decimal.isDecimal(a)||!Decimal.isDecimal(f))throw Error(axis(c)+(vertical?' 行':' 列')+'含缺失、重复期间或无效数值，请调整范围。不会补零。')
        if(prior&&p.localeCompare(prior,'zh-CN',{numeric:true})<=0)throw Error('期间须按时间递增。')
        prior=p
        seen.add(p)
        for(const r of [actual,forecast]){
          const v=sheet.cells[key(c,r)]
          if(v?.source?.unit)units.add(v.source.unit)
        }
        if(units.size>1)throw Error('来源单位不一致，请统一单位再检验。')
        pairs.push({period:p,actual:a,forecast:f})
      }
      return validate(pairs,train,valid,window)
    }catch(e){return errorText(e)}
  },[mode,book,sheet,calc,dest,cell,start,end,vertical,last,fields,period,actual,forecast,train,valid,window])
  const description=mode==='impact'?sheet.name+' → '+dest.name+'!'+cell:sheet.name+' · '+axis(start)+'–'+axis(end)+' · 期间'+field+period+' · 预测'+field+forecast+' · 实际'+field+actual
  const rows:Row[]=typeof result==='string'?[]:[[description],[result.note],...result.summary,[],...result.detail]
  function snapshot(){
    if(rows.length>5000)return
    const next=newSheet(uniqueName(book.sheets,mode==='impact'?'情景快照':'回测快照'))
    next.rows=Math.max(next.rows,rows.length)
    next.widths[0]=215
    rows.forEach((line,r)=>line.forEach((v,c)=>next.cells[address({r,c})]={raw:String(v),kind:'input',literal:typeof v==='string',format:r===2||r===rows.length-(typeof result==='string'?0:result.detail.length)?{bold:true,fill:'#eaf0fa'}:undefined}))
    add(next)
  }
  function row(label:string,value:number,on:(v:number)=>void){
    return <label>{label}<select value={value} onChange={e=>on(+e.target.value)}>{Array.from({length:fields+1},(_,i)=><option key={i} value={i+1}>{i+1}　{sheet.cells[key(0,i+1)]?.raw.slice(0,25)}</option>)}</select></label>
  }
  function column(label:string,value:number,on:(v:number)=>void){
    return <label>{label}<select value={value} onChange={e=>on(+e.target.value)}>{Array.from({length:last},(_,i)=><option key={i} value={i+1}>{axis(i+1)}　{display(calc.get(sheet,key(i+1,period)))}</option>)}</select></label>
  }
  function size(label:string,value:number,on:(v:number)=>void){
    return <label>{label}<input type="number" min="1" max={count} value={value||''} onChange={e=>on(+e.target.value)}/></label>
  }
  const text=rows.map(row=>row.join('\t')).join('\n')
  return <Dialog title="模型检验" close={close} className="fsx-check"><div className="fsx-body">
    <div><button className={mode==='test'?'fsx-primary':''} onClick={()=>choose('test')}>滚动回测</button> <button className={mode==='impact'?'fsx-primary':''} onClick={()=>choose('impact')}>跨表情景</button></div>
    {mode==='impact'?<div className="check-fields"><label>观察工作表<select value={target} onChange={e=>select(e.target.value)}>{book.sheets.map(s=><option value={s.id} key={s.id}>{s.name}</option>)}</select></label><label>观察格<input value={cell} onChange={e=>watch(e.target.value.toUpperCase())}/></label></div>:<>
      <p>按时间递增排列，首行和首列用作标题。请使用同一口径与单位的预测和实际值。</p>
      <div className="check-fields"><label>数据方向<select value={vertical?'down':'right'} onChange={e=>{
          const v=e.target.value==='down',n=v?box.bottom:box.right
          rotate(v);from(1);to(n);setPeriod(1);setForecast(2);setActual(3);fit(Math.max(1,Math.floor(n/2)));verify(Math.max(1,Math.floor(n/4)));roll(1)
        }}><option value="right">每列一期</option><option value="down">每行一期</option></select></label>
      {row('期间'+field,period,setPeriod)}{row('预测'+field,forecast,setForecast)}{row('实际'+field,actual,setActual)}{column(vertical?'起始行':'起始列',start,from)}{column(vertical?'截止行':'截止列',end,to)}
      {size('训练期数',train,fit)}{size('验证期数',valid,verify)}{size('校正窗口',window,roll)}</div></>}
    {typeof result==='string'?<p className="fsx-caution">{result}</p>:<>
      <h4>{description}</h4><Table rows={result.summary}/><p>{result.note}</p>
      <details><summary>{mode==='impact'?'输入变更':'逐期误差'}</summary><Table rows={result.detail}/></details>
    </>}
  </div><div className="fsx-actions">
    <button disabled={!rows.length||text.length>18000} title="预览后自行决定是否发送" onClick={()=>{close();ask({label:'模型检验 · '+description,text})}}>交给助手复核</button>
    {!readOnly&&<button className="fsx-primary" title={rows.length>5000?"快照超过 5000 行，请缩小范围":undefined} disabled={!rows.length||rows.length>5000} onClick={snapshot}>追加为静态快照</button>}
  </div></Dialog>
}
