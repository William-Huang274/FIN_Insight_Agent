// Compiled together with the editor's parser. One JSON request on stdin,
// one JSON result on stdout. No dynamic code, file or network formulas.
import Decimal from "decimal.js"
import {address, columnName, parseAddress} from "./vite/src/app/desk/sheets/addresses"
import {parseNumber, plain, calculate, isFormula} from "./vite/src/app/desk/sheets/calculation"
import {loadBook, newSheet, shiftFormula, uniqueName, used, validateBook} from "./vite/src/app/desk/sheets/workbook"

const requireValue=(ok,text)=>{if(!ok)throw Error(text)}
const text=v=>String(v??'').slice(0,240)
const point=key=>{
  const p=parseAddress(key)
  requireValue(p&&address(p)===key,'请输入不含 $ 的大写单元格地址')
  return p
}
function describe(book,sheet,q){
  const calc=calculate(book),box=used(sheet)
  const cell=key=>{
    const x=sheet.cells[key],v=calc.get(sheet,key)
    const data={cell:key,value:text(plain(v)),kind:x?.kind||'blank'}
    if(x?.source){
      const {title,period,unit,ref}=x.source
      data.source={title:text(title),period:text(period),unit:text(unit),ref:text(ref)}
    }
    if(x?.note)data.note=text(x.note)
    if(isFormula(x)){
      data.formula=x.raw.slice(0,1200)
      const deps=calc.inputs(sheet,key)
      data.dependencies=deps.slice(0,16).map(d=>d.sheet.name+'!'+d.key)
      data.dependency_count=deps.length
    }
    return data
  }
  const axis=(vertical,n)=>Array.from({length:Math.min(100,Math.max(0,n+1-q.offset))},(_,j)=>{
    const i=j+q.offset,key=address({r:vertical?i:0,c:vertical?0:i})
    return [key,text(plain(calc.get(sheet,key))).slice(0,80)]
  })
  const cells=q.cells.length?q.cells:Array.from({length:Math.min(20,box.bottom+1)},(_,r)=>address({r,c:box.right}))
  return {sheet:sheet.name,extent:address({r:box.bottom,c:box.right}),first_column:axis(true,box.bottom),first_row:axis(false,box.right),
    next_offset:Math.max(box.bottom,box.right)>=q.offset+100?q.offset+100:null,
    scenarios:(sheet.scenarios||[]).slice(0,12).map(s=>({name:text(s.name),inputs:s.inputs.slice(0,10),outputs:s.outputs.slice(0,10)})),
    cells:cells.map(k=>{point(k);return cell(k)})}
}

function numeric(calc,s,k){
  const n=calc.get(s,k)
  requireValue(Decimal.isDecimal(n)&&n.isFinite()&&n.abs().lt('1e50'),k+' 缺数或公式无效，不能补零')
  return n
}
// Trace every active link, including intermediate cells. A forecast may use
// past observations, or the declared same-period manual assumption only.
function trace(calc,s,key,limit,actual,{pos,changedKeys,assumption}){
  const done=new Set(),todo=[key]
  while(todo.length){
    const k=todo.pop()
    if(done.has(k))continue
    done.add(k)
    requireValue(done.size<5000,'公式链过长')
    if(actual)requireValue(!changedKeys.has(k),'实际或期间依赖了待修改区域')
    for(const dep of calc.inputs(s,k)){
      requireValue(dep.sheet===s,'跨表依赖须先核对期间对齐，暂不能自动回测')
      if(!actual){
        const n=pos(point(dep.key))
        requireValue(n<limit||(n===limit&&assumption&&changedKeys.has(dep.key)),k+' 引用了当期或未来值 '+dep.key)
        requireValue(s.cells[dep.key]?.raw?.trim(),dep.key+' 输入为空')
      }
      todo.push(dep.key)
    }
  }
  return done
}
function score(xs){
  const avg=list=>Decimal.sum(...list).div(xs.length)
  const fmt=n=>n.toSignificantDigits(12).toFixed()
  return {mae:fmt(avg(xs.map(x=>x.abs()))),rmse:fmt(avg(xs.map(x=>x.pow(2))).sqrt()),bias:fmt(avg(xs))}
}

// Only use named axes, never infer the target from whichever series scores best.
// Pair only unambiguous labels from this exact sheet, actual series and time window.
function sameSeriesPairs(models,periods){
  const groups=new Map()
  for(const m of models){
    const hit=/^(.+?)\s*\/\s*(original|revised|原版|修改版)$/i.exec(m.label.trim())
    if(!hit)continue
    const name=hit[1].trim()
    if(!name)continue
    const g=groups.get(name)||{original:[],revised:[]}
    g[/^(original|原版)$/i.test(hit[2])?'original':'revised'].push(m)
    groups.set(name,g)
  }
  const pairs=[]
  for(const [name,{original,revised}] of groups){
    if(original.length!==1||revised.length!==1)continue
    const [a]=original,[b]=revised
    const abs=m=>m.errors.map(e=>new Decimal(e).abs())
    const before=abs(a),after=abs(b)
    const i=periods.indexOf(b.worst_period)
    pairs.push({name,original:a.start+'–'+a.end,revised:b.start+'–'+b.end,
      mae:[a.mae,b.mae],rmse:[a.rmse,b.rmse],
      improved:after.filter((e,j)=>e.lt(before[j])).length,
      worst_revised:{period:b.worst_period,original_abs:before[i].toFixed(),revised_abs:after[i].toFixed(),
        increase:after[i].minus(before[i]).toFixed()}})
  }
  return pairs
}

function diagnose(book,sheet,q){
  const box=used(sheet),calc=calculate(book)
  const value=k=>text(plain(calc.get(sheet,k))).trim()
  const axes=[false,true].map(vertical=>{
    const key=(series,time)=>address(vertical?{r:time,c:series}:{r:series,c:time})
    const size=vertical?box.right:box.bottom, width=vertical?box.bottom:box.right
    const labels=Array.from({length:Math.min(size,160)+1},(_,i)=>value(key(i,0)))
    const targets=labels.map((s,i)=>({s,i})).filter(({s,i})=>i>0&&(q.target_label?
      s===q.target_label:/实际|实绩|实际值|\bactuals?\b/i.test(s)&&!/偏差|误差|error|vs\.?|减预测/i.test(s)))
    return {vertical,key,width,labels,targets}
  })
  const choices=axes.flatMap(axis=>axis.targets.map(t=>({axis,t})))
  requireValue(choices.length===1,'无法唯一识别实际值。用 inspect_model_workbook 核对行列后传 target_label。')
  const {axis:{vertical,key,width,labels},t}=choices[0]
  const time=p=>vertical?p.r:p.c,series=p=>vertical?p.c:p.r
  let end=width
  while(end>0&&!sheet.cells[key(t.i,end)]?.raw?.trim())end--
  const start=end-q.periods+1
  requireValue(start>=1,'实际期间不足，不能缩短要求的观察区间')
  const actual=key(t.i,start),period=key(0,start)
  const periods=[],observations=[],units=new Set(),evidence=[],drivers=[],models=[],excluded=[]
  const limits={pos:time,changedKeys:new Set(),assumption:false}
  for(let i=start;i<=end;i++){
    const k=key(t.i,i),date=value(key(0,i))
    requireValue(date&&(i===start||date.localeCompare(periods.at(-1),'zh-CN',{numeric:true})>0),'缺少期间或顺序错误')
    const refs=trace(calc,sheet,k,i,true,limits)
    for(const input of refs){
      const p=point(input),source=sheet.cells[input]?.source
      requireValue(time(p)<=i&&sheet.cells[input]?.raw?.trim(),'实际值含后期或缺失输入')
      if(source?.unit)units.add(source.unit)
      if(source&&i===end&&evidence.length<8)evidence.push([input,text(source.title),text(source.period),text(source.ref)])
    }
    periods.push(date)
    observations.push(numeric(calc,sheet,k))
  }
  const at=i=>key(i,start)
  for(let i=1;i<labels.length;i++){
    if(i===t.i)continue
    const k=at(i),cell=sheet.cells[k]
    if(!cell)continue
    if(!isFormula(cell)){
      if(drivers.length<32)drivers.push([k,labels[i],cell.kind,value(k),text(cell.note)])
      continue
    }
    try{
      const errors=[],forecasts=[],inputs=new Set(),variants=[]
      for(let j=start;j<=end;j++){
        const f=key(i,j)
        requireValue(isFormula(sheet.cells[f]),'非连续预测')
        if(sheet.cells[f].raw!==shiftFormula(cell.raw,point(f),point(k)))variants.push(f)
        const refs=trace(calc,sheet,f,j,false,limits)
        requireValue(refs.size>1,'常量')
        for(const r of refs)if(r!==f)inputs.add(labels[series(point(r))]||r)
        const estimate=numeric(calc,sheet,f)
        forecasts.push(estimate.toFixed())
        errors.push(observations[j-start].minus(estimate))
      }
      const worst=errors.reduce((a,x,j)=>x.abs().gt(errors[a].abs())?j:a,0)
      const sum=Decimal.sum(...errors.map(x=>x.abs()))
      models.push({_forecasts:forecasts,label:labels[i],start:k,end:key(i,end),formula:cell.raw.slice(0,600),
        inputs:[...inputs].slice(0,12),changed_formula_cells:variants,...score(errors),
        worst_period:periods[worst],worst_forecast:observations[worst].minus(errors[worst]).toSignificantDigits(10).toFixed(),worst_error:errors[worst].toSignificantDigits(10).toFixed(),
        worst_share:sum.isZero()?'0':errors[worst].abs().div(sum).toFixed(3),
        errors:errors.map(x=>x.toFixed())})
      if(models.length===16)break
    }catch(e){if(excluded.length<12)excluded.push([k,labels[i],text(e.message)])}
  }
  return {sheet:sheet.name,diagnosis:{orientation:vertical?'down':'across',header:value('A1'),
    target:t.s,actual,actual_formula:sheet.cells[actual]?.raw,period,periods,values:observations.map(n=>n.toFixed()),
    input_units:[...units],latest_sources:evidence,drivers,models,excluded,paired_trials:sameSeriesPairs(models,periods),
    scope:'按表头时间升序，最多扫描前160个字段和16条滞后公式。误差为实际减预测，worst_share 为最大绝对误差占比。核对目标、单位和披露日。看过误差后再修改属于历史敏感性分析。',
    next:'如已获授权要求复验，自行选择匹配目标的模型。用该行 start、end 与本页 actual、period，改写首期公式后调用 backtest_model_copy。无需逐格重读。'}}
}

function trial(book,sheet,q){
  const first=point(q.start),last=point(q.end),vertical=first.c===last.c
  const pos=p=>vertical?p.r:p.c
  const field=p=>vertical?p.c:p.r
  const count=pos(last)-pos(first)+1
  requireValue(field(first)===field(last)&&count>=2&&count<=96,'预测区间须为同一行或列，按时间升序取 2 至 96 期')
  const start=point(q.actual),dates=point(q.period),edit=q.driver?point(q.driver):first
  requireValue([start,dates,edit].every(p=>pos(p)===pos(first))&&new Set([first,start,dates].map(field)).size===3,'首期预测、实际与期间须对齐且各占一行或一列')
  const at=(p,i)=>address({r:p.r+(vertical?i:0),c:p.c+(vertical?0:i)})
  const base=calculate(book),changed={...sheet,cells:{...sheet.cells}},edits=[]
  const assumption=q.driver!==undefined&&q.driver!==null
  if(assumption)requireValue(parseNumber(q.replacement)&&field(edit)!==field(first)&&field(edit)!==field(start)&&field(edit)!==field(dates),'假设只能替换独立的数字输入格')
  else requireValue(q.replacement.startsWith('='),'请提供首期的替代公式，以 = 开头')
  const changedKeys=new Set()
  for(let i=0;i<count;i++){
    const key=at(edit,i),old=sheet.cells[key]
    requireValue(assumption?old?.kind==='input'&&!old.source&&!old.literal&&!isFormula(old)&&parseNumber(old.raw):isFormula(old),key+' 不是可改的'+(assumption?'手工数值':'预测公式'))
    const raw=assumption?q.replacement:shiftFormula(q.replacement,point(key),edit)
    requireValue(raw!==old.raw||i>0,'首格没有改动')
    changedKeys.add(key)
    changed.cells[key]={...old,raw,kind:assumption?'input':'formula'}
    edits.push({key,old:old.raw,raw})
  }
  const candidate={...book,sheets:book.sheets.map(s=>s===sheet?changed:s)}
  const after=calculate(candidate)
  const limits={pos,changedKeys,assumption}
  const rows=[],errors=[[],[]]
  let prior=''
  for(let i=0;i<count;i++){
    const f=at(first,i),a=at(start,i),t=at(dates,i),limit=pos(first)+i
    trace(base,sheet,t,limit,true,limits);trace(base,sheet,a,limit,true,limits)
    const period=plain(base.get(sheet,t)).trim()
    requireValue(period&&(!prior||period.localeCompare(prior,'zh-CN',{numeric:true})>0),'期间缺失、重复或倒序')
    prior=period
    const actual=numeric(base,sheet,a),old=numeric(base,sheet,f),next=numeric(after,changed,f)
    requireValue(actual.eq(numeric(after,changed,a))&&period===plain(after.get(changed,t)).trim(),'候选改变了实际值或期间')
    const beforeRefs=trace(base,sheet,f,limit,false,limits),afterRefs=trace(after,changed,f,limit,false,limits)
    requireValue(beforeRefs.size>1&&afterRefs.size>1,'预测不能是硬编码常数')
    if(assumption)requireValue(afterRefs.has(at(edit,i)),'修改的假设未进入预测公式')
    const e=actual.minus(old),delta=actual.minus(next)
    errors[0].push(e);errors[1].push(delta)
    rows.push([period,actual.toFixed(),old.toFixed(),next.toFixed(),e.toFixed(),delta.toFixed()])
  }
  const metrics=errors.map(score)
  const notice='历史回放，偏差为实际减预测。已检查公式时间方向，披露时点、单位、参数是否事后选定仍需人工复核。'
  const review=newSheet(uniqueName(book.sheets,'模型复验'),q.review_id)
  review.freezeRows=1;review.freezeCols=1
  review.widths={0:180,1:200,2:166,3:166,4:166,5:166}
  const table=[['期间','实际','原预测','候选预测','原偏差','候选偏差'],...rows,[],
    ['模型','MAE','RMSE','平均偏差'],...metrics.map((m,i)=>[i?'候选':'原始',m.mae,m.rmse,m.bias]),[],
    ['固定原件',q.id+' · v'+q.revision],['工作表',sheet.name],['预测范围',q.start+'–'+q.end],['实际首格',q.actual],['单位',q.unit],['改动理由',q.reason],['边界',notice],[],
    ['修改格','原值或公式','候选值或公式'],...edits.map(e=>[e.key,e.old,e.raw])]
  review.rows=Math.max(review.rows,table.length)
  table.forEach((row,r)=>row.forEach((raw,c)=>{
    const numeric=c>0&&((r>0&&r<=count)||[count+3,count+4].includes(r))
    review.cells[address({r,c})]={raw,kind:'input',literal:!numeric,format:r===0?{bold:true,fill:'#eaf2fa'}:numeric?{number:'number',decimals:3}:{}}
  }))
  candidate.sheets.push(review);candidate.active=review.id
  requireValue(candidate.sheets.length<=24,'工作表数量已达上限')
  validateBook(candidate)
  return {candidate,report:{sheet:sheet.name,unit:q.unit,reason:q.reason,periods:count,first_change:edits[0],last_change:edits.at(-1),
    baseline:metrics[0],proposed:metrics[1],columns:table[0],rows,notice}}
}

async function main(){
try{
  let raw=''
  process.stdin.setEncoding('utf8')
  for await(const part of process.stdin)raw+=part
  const {data,request:q}=JSON.parse(raw)
  const book=loadBook(data)
  validateBook(book)
  const sheet=book.sheets.find(s=>s.name===q.sheet)
  requireValue(sheet,'请使用目录中的工作表全名')
  console.log(JSON.stringify(q.start?trial(book,sheet,q):q.periods?diagnose(book,sheet,q):describe(book,sheet,q)))
}catch(e){console.log(JSON.stringify({error:text(e.message)}))}
}
main()
