import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {fmt,positive,replay,scenario} from './cashOutlook'
import {asSource,type FileData,type Source,type Start} from './records'
import {type Plan} from './cashReport'
import {loadBook} from './sheets/workbook'
import {calculate} from './sheets/calculation'

const D=Decimal.clone({precision:60})
export const category='年度资金复核'
export const fields=[
  [uiText("增量设备数量"),uiText("台"),uiText("与预算相比额外交付的设备台数")],
  [uiText("每台采购成本"),uiText("万美元"),uiText("同类设备的合同单价，不含下行工程款")],
  [uiText("配套工程投入"),uiText("亿美元"),uiText("新增电力、土地及建设投入，不重复计算设备款")],
  [uiText("客户直接购买"),uiText("亿美元"),uiText("客户直接承担、公司无需付款的部分")],
  [uiText("非现金租赁取得"),uiText("亿美元"),uiText("由租赁取得且本期不形成现金购建的部分")],
  [uiText("购建应付款净增加"),uiText("亿美元"),uiText("新增未付减补付旧款。延付为正，补付为负")],
  [uiText("购建预付款净增加"),uiText("亿美元"),uiText("已付未交付减已结转，按购建现金口径")],
  [uiText("新增客户经营回款"),uiText("亿美元"),uiText("仅计本期新增经营收现，不含客户直接购买")],
  [uiText("新增经营现金支出"),uiText("亿美元"),uiText("增量经营付款，按相同期间和现金分类")]
] as const
export type Version={title:string;oc:string;cap:string}
export type CaseData={
  subject:string;name:string;year:string;versions:Version[];prior:string;second:string
  book?:Source;base?:Source;refs:Source[];side:number;values:string[];note:string;boundPrior?:boolean
}
export const empty=():CaseData=>({subject:'',name:'',year:'',versions:[{title:uiText("方案 A"),oc:'',cap:''},{title:uiText("方案 B"),oc:'',cap:''}],
  prior:'',second:'',refs:[],side:1,values:fields.map(()=>''),note:''})
const signed=(s:string)=>/^-?(0|[1-9]\d{0,14})(?:\.\d{1,10})?$/.test(s)
const value=(s:string)=>{if(!signed(s))throw Error(uiText("请输入十进制金额，不含千位分隔符。"));return new D(s)}
export function compare(p:CaseData){
  if(!/^20\d\d$/.test(p.year))throw Error(uiText("请确认四位预算年份。"))
  const rows=p.versions.map(v=>{
    const cap=value(v.cap),oc=value(v.oc)
    if(cap.lt(0))throw Error(uiText("现金购建请填写正向金额。"))
    return {oc,cap,gap:cap.minus(oc)}
  })
  const prior=p.prior?value(p.prior):null,second=p.second?value(p.second):null
  const pay=rows[1].cap.minus(rows[0].cap),cash=rows[0].oc.minus(rows[1].oc)
  return {rows,prior,second,pay,cash,delta:pay.plus(cash)}
}
export type Comparison=ReturnType<typeof compare>
export function stress(p:CaseData,c:Comparison){
  const values=p.values
  const missing=fields.filter((_,i)=>!values[i]?.trim()).map(x=>x[0])
  values.forEach((s,i)=>{
    if(!s)return
    const v=value(s)
    if(v.lt(0)&&i!==5&&i!==6)throw Error(fields[i][0]+uiText("不能为负数。"))
    if(i===0&&!v.isInteger())throw Error(uiText("设备数量请填整数。"))
  })
  if(missing.length)return {missing}
  const [units,price,site,client,lease,payable,advance,receipts,cost]=values.map(value)
  const total=units.mul(price).div(10000).plus(site)
  const owned=total.minus(client).minus(lease)
  if(owned.lt(0))throw Error(uiText("客户直接购买与非现金租赁合计超过新增投入，请排除重复扣除。"))
  if(payable.gt(owned))throw Error(uiText("新增应付款超过自购投入，请核对是否混入旧预算。"))
  const extra=owned.minus(payable).plus(advance)
  const row=c.rows[p.side]
  const cap=row.cap.plus(extra),oc=row.oc.plus(receipts).minus(cost)
  if(cap.lt(0))throw Error(uiText("调整后购建不能为负，请核对预付款。"))
  return {missing,result:{total,owned,extra,cap,oc,gap:cap.minus(oc),impact:extra.minus(receipts).plus(cost),
    required:D.max(0,cap.minus(row.oc).plus(cost)),beforeTiming:total.minus(client).minus(lease).minus(receipts).plus(cost)}}
}
export type Stress=ReturnType<typeof stress>
export const direction=(delta:Decimal)=>delta.isZero()?'持平':delta.gt(0)?'恶化 '+fmt(delta):'改善 '+fmt(delta.abs())
export function priorResult(file:FileData,p:CaseData){
  const saved=file.data.cashPlan as Plan
  if(!saved||!p.subject||saved.subject!==p.subject||saved.inputs.length!==4)throw Error(uiText("请选同一研究对象的现金预测初版。"))
  const run=replay(saved.raw,saved.validation,saved.test)
  if(run.target!==String(Number(p.year)-1)+'Q4')throw Error(uiText("必须选择预算前一年第四季度的现金预测。"))
  const result=scenario(run,saved.inputs[0],saved.inputs[1],saved.inputs[2],saved.inputs[3],saved.choice)
  return result.cumulative.neg().div(100).toDecimalPlaces(10).toFixed()
}
export const cells=['B2','B3','C2','C3','B14']
export function readBudget(file:FileData,index:number,addresses:string[],unit:string){
  const book=loadBook(file.data),sheet=book.sheets[index],calc=calculate(book)
  const get=(s:string)=>calc.get(sheet,s)
  if(!sheet||file.kind!=='sheet'||new Set(addresses.filter(Boolean)).size!==addresses.filter(Boolean).length)
    throw Error(uiText("工作表或单元格不正确，两个字段不能指向同一格。"))
  const header=String(get('A1')||'')
  const declared=header.match(/百万美元|亿美元/)?.[0]
  if(declared&&declared!==unit)throw Error(uiText("金额单位和工作表 A1 不一致。"))
  const numbers=addresses.map((key,i)=>{
    if(!key&&i===4)return ''
    if(!/^[A-Z]{1,3}[1-9]\d{0,5}$/.test(key)||!Object.hasOwn(sheet.cells,key))throw Error((uiText("请核对单元格") + " ")+(key||uiText("地址")))
    const v=get(key)
    if(!Decimal.isDecimal(v)||sheet.cells[key].format?.number==='percent')throw Error(key+(" " + uiText("不是有效金额，请核对原表公式。")))
    return value(v.div(unit==='百万美元'?100:1).toDecimalPlaces(10).toFixed()).toFixed()
  })
  const title=(k:number)=>{const v=get(addresses[k].replace(/\d+$/,'1'));return typeof v==='string'&&v.trim()?v.slice(0,45):(uiText("方案") + " ")+(k?'B':'A')}
  return {year:header.match(/20\d\d/)?.[0]||'',versions:[0,2].map(k=>({title:title(k),cap:numbers[k],oc:numbers[k+1]})),prior:numbers[4],boundPrior:!!addresses[4],
    book:{...asSource(file),locator:sheet.name+' · '+unit+' · 依次为两版购建、经营现金及上年缺口 '+addresses.join(' / ')}}
}
export function bridgeRows(p:CaseData,c:Comparison){
  return c.rows.map((x,i)=>[p.versions[i].title,fmt(x.oc),fmt(x.cap),fmt(x.gap),
    c.prior?direction(x.gap.minus(c.prior)):'待核',c.second?direction(x.gap.minus(c.second)):'待核'])
}
export const heads=['年度方案','经营现金','购建付现','缺口','比基期一','比基期二']
export function summary(p:CaseData,c:Comparison){
  return uiText("从「")+p.versions[0].title+uiText("」到「")+p.versions[1].title+(uiText("」，购建使缺口变化") + " ")+positive(c.pay)+(uiText("，经营现金使缺口变化") + " ")+positive(c.cash)+(uiText("，净变化") + " ")+positive(c.delta)+(" " + uiText("亿美元。"))
}
export const flip=(c:Comparison,gap:Decimal)=>!!(c.prior&&c.second&&gap.minus(c.prior).mul(gap.minus(c.second)).lt(0))
const references=(p:CaseData)=>[...(p.book?[p.book]:[]),...(p.base?[p.base]:[]),...p.refs]
export function reviewDraft(p:CaseData,c:Comparison,s:Stress,parent?:Source):Start{
  const {result:v,missing}=s
  const ref=references(p)
  const selected=c.rows[p.side],name=p.versions[p.side].title
  const title=p.name+'｜'+p.year+(" " + uiText("扩建资金复核"))
  const brief=summary(p,c)+(flip(c,selected.gap)?' 两个基期得出的改善方向相反。':'')
  const table=[heads,heads.map(()=>'---'),...bridgeRows(p,c)].map(row=>'| '+row.map(t=>t.replaceAll('|','／')).join(' | ')+' |').join('\n')
  const markdown=[brief,'## 两套年度预算','单位为亿美元。正缺口代表经营现金不足，负值代表有余量。缺口不等于借款需求。',
    '上年缺口 · 基期一 '+(p.prior||'待核')+'，基期二 '+(p.second||'待核')+'。两种基期独立比较。',table,
    '## '+name+' · 追加项目压力测试',
    ...fields.map(([k,u],i)=>'- '+k+'　'+(p.values[i]?p.values[i]+' '+u:'待核')),
    v?'设备与工程投入 '+fmt(v.total)+'，扣除客户直购与非现金租赁后自购 '+fmt(v.owned)+'，调整应付及预付后新增购建付现 '+fmt(v.extra)+'。经营现金调整为 '+fmt(v.oc)+'，购建 '+fmt(v.cap)+'，缺口 '+fmt(v.gap)+'，比预算变化 '+positive(v.impact)+'。':'资料未齐，暂不计算新增项目总缺口。待核项目包括'+missing.join('、')+'。',
    '## 反方意见与改判条件',p.note,
    '原预算按购建不变测算，经营现金达到 '+fmt(selected.cap)+' 才能覆盖购建。'+(c.second?'经营现金达到 '+fmt(selected.cap.minus(c.second))+' 即与基期二持平。':''),
    v?'在上述追加项目假设下，额外客户经营回款至少需要 '+fmt(v.required)+' 才能完全覆盖购建。假设仅为敏感性试算。':'',
    '下一次按同口径核对交付、现金回款和设备应付。直购和已含在预算中的款项不能计入新增回款。延付仅改变时间，非现金租赁仍可能产生后续付款。',
    '## 版本与依据',...ref.map(r=>'- '+r.title+' · v'+r.version+' '+(r.locator||''))].filter(Boolean).join('\n\n')
  const sources=[...ref,...(parent?[parent]:[])]
  return {kind:'document',values:{title,brief,category,links:[...new Set([p.subject,...sources.filter(r=>r.kind==='entry').map(r=>r.id)])],sources},
    data:{markdown,budgetCase:p}}
}
