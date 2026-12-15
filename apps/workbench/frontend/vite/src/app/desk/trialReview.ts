import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {address,parseAddress} from './sheets/addresses'
import {parseFormula} from './sheets/formulas'
import {calculate,plain,deduction} from './sheets/calculation'
import {loadBook} from './sheets/workbook'
import {readEntry,type Entry,type FileData,type Source} from './records'

type Params={id:string;revision:number;sheet:string;review_id:string;start:string;end:string;actual:string;period:string;driver?:string;unit:string;reason:string;replacement:string}
type Validation={source:Source;parameters:Params;thread:string;run:string}
export const baseOf=(e:Entry)=>e.sources.find(s=>s.kind==='entry'&&s.digest&&s.version&&e.links.includes(s.id))
const check=(ok:unknown)=>{if(!ok)throw Error(uiText("版本、公式或实绩与原回执不一致。请打开原件核对，重新回测后再评审。"))}
function numeric(x:unknown){
  if(!Decimal.isDecimal(x)||!x.isFinite()||x.abs().gte('1e50'))throw Error(uiText("复验数据缺失或无法计算，未按零处理。"))
  return x
}
function stats(xs:Decimal[]){
  const avg=(a:Decimal[])=>Decimal.sum(...a).div(a.length)
  return [avg(xs.map(v=>v.abs())),avg(xs.map(v=>v.pow(2))).sqrt(),avg(xs),Decimal.max(...xs.map(v=>v.abs()))]
}
export function verifyTrial(original:FileData,copy:FileData){
  const {source,parameters:q,thread,run}=copy.data.validation as Validation
  check(original.kind==='sheet'&&copy.kind==='sheet'&&original.id!==copy.id&&q.id===original.id&&q.revision===original.revision)
  check(source.id===original.id&&source.digest===original.digest&&source.version===String(q.revision)&&baseOf(copy)?.digest===source.digest)
  const from=loadBook(original.data),to=loadBook(copy.data)
  const a=from.sheets.find(s=>s.name===q.sheet)!,b=to.sheets.find(s=>s.id===a.id)!,receipt=to.sheets.find(s=>s.id===q.review_id)!
  check(a&&b&&receipt&&b.name===q.sheet)
  const before=calculate(from),after=calculate(to)
  const first=parseAddress(q.start)!,last=parseAddress(q.end)!,vertical=first.c===last.c
  const count=1+(vertical?last.r-first.r:last.c-first.c)
  const at=(key:string,i:number)=>{const p=parseAddress(key)!;return address({r:p.r+(vertical?i:0),c:p.c+(vertical?0:i)})}
  check(count>=2&&count<=96&&at(q.start,count-1)===q.end)
  const raw=(k:string)=>receipt.cells[k]?.raw
  const rows=Array.from({length:count},(_,i)=>{
    const f=at(q.start,i),actual=at(q.actual,i),p=at(q.period,i),edit=at(q.driver||q.start,i)
    const period=plain(before.get(a,p)),value=numeric(before.get(a,actual))
    const old=numeric(before.get(a,f)),next=numeric(after.get(b,f)),e=value.minus(old),delta=value.minus(next)
    check(period&&period===plain(after.get(b,p))&&value.eq(numeric(after.get(b,actual)))&&raw('A'+(i+2))===period)
    ;[value,old,next,e,delta].forEach((v,j)=>check(v.eq(new Decimal(raw('BCDEF'[j]+(i+2))!))))
    const oldFormula=a.cells[edit]?.raw,newFormula=b.cells[edit]?.raw
    const line=count+16+i
    check(raw('A'+line)===edit&&raw('B'+line)===oldFormula&&raw('C'+line)===newFormula)
    check(i>0||newFormula===q.replacement)
    function attribution(){
      const expr=parseFormula(a.cells[actual].raw)
      if(expr.kind!=='binary'||expr.op!=='-'||expr.a.kind!=='reference'||expr.b.kind!=='reference')return
      const left=expr.a.ref,right=expr.b.ref
      if(left.sheet||right.sheet||left.end||right.end)return
      const k=parseAddress(actual)!
      if([left,right].some(ref=>vertical?ref.start.r!==k.r:ref.start.c!==k.c))return
      const name=(p:typeof k)=>plain(before.get(a,address(vertical?{r:0,c:p.c}:{r:p.r,c:0})))
      const income=name(left.start),expense=name(right.start)
      if(!income||!expense||income===expense)return
      const input=address(right.start),paid=numeric(before.get(a,input))
      if(!paid.eq(numeric(after.get(b,input))))return
      const firstOut=deduction(before,a,f,right.start,vertical),nextOut=deduction(after,b,f,right.start,vertical)
      if(!firstOut||!nextOut)return
      const original=firstOut.minus(paid),candidate=nextOut.minus(paid)
      return {income,expense,paid,firstOut,nextOut,original,candidate,source:a.cells[input]?.source}
    }
    let parts:ReturnType<typeof attribution>
    try{parts=attribution()}catch{parts=undefined}
    return {period,value,old,next,e,delta,edit,oldFormula,newFormula,parts,change:delta.abs().cmp(e.abs())}
  })
  const baseline=stats(rows.map(r=>r.e)),proposed=stats(rows.map(r=>r.delta))
  ;[baseline,proposed].forEach((v,i)=>v.slice(0,3).forEach((x,j)=>check(x.toSignificantDigits(12).eq(new Decimal(raw('BCD'[j]+(count+4+i))!)))))
  check(raw('B'+(count+11))===q.unit)
  const wins=rows.filter(r=>r.change<0).length,losses=rows.filter(r=>r.change>0).length
  const worst=rows.reduce((l,r)=>l.delta.abs().gte(r.delta.abs())?l:r)
  return {q,thread,run,source,rows,baseline,proposed,wins,losses,ties:count-wins-losses,worst,
    method:plain(before.get(a,vertical?address({r:0,c:first.c}):address({r:first.r,c:0})))}
}
export type Review=ReturnType<typeof verifyTrial>
export function trialReader(project:string){
  const loaded=new Map<string,Promise<FileData>>()
  function get(id:string,rev:number,digest:string){
    const key=id+'/'+rev+'/'+digest
    if(!loaded.has(key)){
      if(loaded.size>=5)loaded.delete(loaded.keys().next().value!)
      loaded.set(key,readEntry(project,id,rev).then(v=>{
        check(v.id===id&&v.revision===rev&&v.digest===digest)
        return v
      }).catch(e=>{loaded.delete(key);throw e}))
    }
    return loaded.get(key)!
  }
  return async(e:Entry)=>{
    const s=baseOf(e)!
    const [base,copy]=await Promise.all([get(s.id,Number(s.version),s.digest!),get(e.id,e.revision,e.digest)])
    return verifyTrial(base,copy)
  }
}
