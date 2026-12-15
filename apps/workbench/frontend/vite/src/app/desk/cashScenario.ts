import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import type {Scenario,Param} from '../../api/desk'
import type {TableSeed,TableSource} from './EditorBridge'
import type {Workbook} from './sheets/types'

const Amount=Decimal.clone({precision:80})
const keys=['ocf','capex','ocf_growth','capex_growth'] as const
const names=[uiText("经营现金"),uiText("现金购建"),uiText("经营现金增速"),uiText("购建增速")]
function show(v:Decimal){
  const [whole,fraction]=v.toDecimalPlaces(4).toFixed().split('.')
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(fraction?'.'+fraction:'')
}
const ratio=(net:Decimal,spend:Decimal)=>spend.isZero()?'无适用值':net.div(spend).mul(100).toFixed(2)+'%'

/** Use the exact parameter revision returned by desk/resolve, including when
 * the directory now points to another revision. Never splice in a newer value. */
export function reviewScenario(value:Scenario,ref:TableSource){
  const [cash,spend,cashRate,spendRate]=keys.map(key=>value.parameters.find(x=>x.key===key))
  if(!cash||!spend||!cashRate||!spendRate||spend.period!==cash.period||
    spend.unit!==cash.unit||value.unit!==cash.unit)throw Error(uiText("模型基期或单位不一致，请在原版本核查。"))
  const inputs=[cash,spend,cashRate,spendRate]
  const [a,b,c,d]=inputs.map(m=>new Amount(m.value))
  const x=a.mul(c.div(100).add(1)),y=b.mul(d.div(100).add(1))
  const base=a.sub(b),target=x.sub(y),change=target.sub(base)
  const direction=change.isPositive()&&!change.isZero()?'增加':change.isZero()?'持平':'减少'
  const summary=uiText("同版现金余量")+direction+(change.isZero()?'':' '+show(change.abs())+' '+value.unit)
  const rows=[
    ['口径 · '+value.unit,'经营现金','现金购建','现金余量','覆盖率'],
    ['基期 · '+cash.period,show(a),show(b),show(base),ratio(a,b)],
    ['试算 · '+value.period,show(x),show(y),show(target),ratio(x,y)]
  ]
  const note=uiText("经营现金减现金购建。负数表示缺口。增速和变动只适用于这组基期及试算。")
  const details=inputs.map((m,i)=>'### '+names[i]+'　'+m.value+' '+m.unit+' · '+m.period+
    '\n\n'+[m.source,m.reason,m.condition&&'重新评估条件　'+m.condition].filter(Boolean).join('\n\n')).join('\n\n')
  const text=['## '+summary,...rows.map(row=>row.join('　')),note,details,value.reason].filter(Boolean).join('\n\n')
  const grid:TableSeed={title:value.title,rows,sources:[ref]}
  return {text,grid,inputs,period:value.period,unit:value.unit,ref,summary,note,details}
}

export type CashReview=ReturnType<typeof reviewScenario>

function inputSource(ref:TableSource,m:Param):TableSource{
  return {...ref,unit:m.unit,period:m.period,
    ref:[ref.ref,m.field_id,m.field_revision,m.item_id,m.item_revision,m.source].filter(Boolean).join(' · ')}
}

export async function scenarioWorkbook(review:CashReview):Promise<Workbook>{
  const {inputs,period,unit,ref}=review
  const {fromSeed}=await import('./sheets/workbook')
  const sheet=fromSeed({title:review.grid.title,sources:[ref],rows:[
    ['期间 · '+unit,'经营现金','现金购建','现金余量','覆盖率','余量变动'],
    ['基期 · '+inputs[0].period,inputs[0].value,inputs[1].value],
    ['试算 · '+period],
    [],
    ['增速假设','经营现金','现金购建','输入单位'],
    [period,inputs[2].value,inputs[3].value,'百分数，10 表示 10%'],
    [],
    ['参数','期间','单位','依据','说明','重估条件'],
    ...inputs.map((m,i)=>[names[i],m.period,m.unit,m.source,m.reason,m.condition])
  ],sourceCells:Object.fromEntries(['B2','C2','B6','C6'].map((address,i)=>[address,inputSource(ref,inputs[i])]))},'现金覆盖','case')
  sheet.widths={0:205,1:152,2:152,3:204,4:175,5:205}
  sheet.freezeCols=1
  for(const [key,raw] of Object.entries({
    D2:'=B2-C2',E2:'=IF(C2=0,"",B2/C2)',
    B3:'=B2*(1+B6/100)',C3:'=C2*(1+C6/100)',D3:'=B3-C3',E3:'=IF(C3=0,"",B3/C3)',F3:'=D3-D2'
  })){
    sheet.cells[key]={raw,kind:'formula',format:{number:key.startsWith('E')?'percent':'number',decimals:2,bold:key.endsWith('3'),fill:'#edf8f4'}}
  }
  for(const key of ['B2','C2','B6','C6']){
    sheet.cells[key].format={number:'number',decimals:2,fill:'#eaf2ff',color:'#235ca5'}
  }
  for(const group of ['5','8'])for(const column of 'ABCDEF'){
    const cell=sheet.cells[column+group]
    if(cell)cell.format=sheet.cells.A1.format
  }
  sheet.charts.push({id:'bridge',range:'A1:C3',type:'bar',layout:'columns',headers:true,categories:true,
    title:'经营现金与现金购建',leftTitle:unit,labels:true,legend:true,series:{1:{color:'#335aa3'},2:{color:'#119583'}}})
  return {format:'finsight.sheet.v1',active:sheet.id,sheets:[sheet]}
}
