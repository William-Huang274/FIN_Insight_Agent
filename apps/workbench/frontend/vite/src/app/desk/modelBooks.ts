import { uiText } from '../../i18n/locale';
import {asSource,type FileData,type Start} from './records'
import {names,type Series} from './historicalCash'
import {address} from './sheets/addresses'
import {newSheet,uid,uniqueName,validateBook} from './sheets/workbook'
import type {Workbook,Worksheet} from './sheets/types'

function grid(name:string,labels:string[],periods:string[]){
  const s=newSheet(name)
  s.freezeRows=s.freezeCols=1
  s.widths[0]=232
  s.cols=Math.max(s.cols,periods.length+1)
  labels.forEach((raw,r)=>s.cells['A'+(r+1)]={raw,literal:true,kind:'input',format:{bold:true,fill:'#edf2fa'}})
  periods.forEach((raw,i)=>s.cells[address({c:i+1,r:0})]={raw,literal:true,kind:'input',format:{fill:'#e4ecfa',bold:true,align:'right'}})
  return s
}
function book(sheets:Worksheet[]):Workbook {
  const value:Workbook={format:'finsight.sheet.v1',sheets,active:sheets[0].id}
  validateBook(value)
  return value
}
function series(s:Worksheet,c:number,values:(string|number)[]){
  values.forEach((v,i)=>{
    const formula=typeof v==='string'
    s.cells[address({r:i+1,c})]={raw:String(v),kind:formula?'formula':'input',
      format:formula?{number:'number',decimals:2}:{fill:'#eaf4ff',color:'#2057a7'}}
  })
}
export function capacity():Start{
  const periods=Array.from({length:8},(_,i)=>uiText("第 {0} 季",i+1))
  const a=grid(uiText("驱动假设"),[uiText("示例 · 蓝色为输入"),uiText("季初可用卡数"),uiText("季初新增投运卡数"),uiText("付费利用率"),uiText("每卡时价格（美元）"),uiText("当季天数"),uiText("每付费卡时成本（美元）"),uiText("每张新增卡成本（美元）"),uiText("可用卡时"),uiText("付费卡时"),uiText("收入（百万美元）"),uiText("购建支出（百万美元）")],periods)
  const b=grid(uiText("现金测算"),[uiText("示例 · 百万美元"),uiText("算力收入"),uiText("可变成本"),uiText("固定现金成本"),uiText("经营现金贡献"),uiText("当季购建付现"),uiText("购建后现金余量"),uiText("累计余量")],periods)
  for(let c=1;c<=8;c++){
    const col=String.fromCharCode(65+c),prev=String.fromCharCode(64+c),ref="='"+a.name+"'!"+col
    series(a,c,[c===1?12000:'='+prev+'2+'+prev+'3',2000,0.68,2.5,90,0.85,22000,'=('+col+'2+'+col+'3)*24*'+col+'6','='+col+'9*'+col+'4','='+col+'10*'+col+'5/1000000','='+col+'3*'+col+'8/1000000'])
    a.cells[col+'4'].format!.number='percent'
    series(b,c,[ref+'11',ref+"10*'"+a.name+"'!"+col+'7/1000000',4,'='+col+'2-'+col+'3-'+col+'4',ref+'12','='+col+'5-'+col+'6','=SUM(B7:'+col+'7)'])
  }
  a.scenarios=[uiText("利用率承压"),uiText("利用率提升")].map((name,i)=>({id:uid(),name,inputs:[{cell:'B4',value:i?'80%':'50%'}],outputs:['B10','B11']}))
  b.cells.A7.note=uiText("假设当季交付并付现、收入当季收回，未考虑税费、营运资金、融资与残值。仅作教学。")
  return {kind:'sheet',values:{title:uiText("AI 算力供给与回款 · 教学示例"),category:uiText("算力模型"),tags:[uiText("模拟数据")],brief:uiText("八季模拟数据。首季投运、当季收付，未计税费、营运资金及融资。")},data:book([a,b])}
}
export function replay(file:FileData):Start{
  const h=file.data.cashHistory as {version:number;series:Series[]}|undefined
  if(!h||h.version!==1||!h.series?.length||file.revision!==1)throw Error(uiText("初版缺少历史序列，请打开原报告核对。"))
  const sheets:Worksheet[]=[]
  for(const item of h.series){
    const s=grid(uniqueName(sheets,item.name),['单季 · 百万美元','经营现金净额','购建付现','经营应付变动','收入','购建后余额（实际）','去年同季余额（基准）','预测误差（实际减预测）','购建强度','购建付现变动假设','情景余额',...names.map((n,i)=>'ABCDEFG'[i]+' · '+n)],item.rows.map(q=>q.period))
    item.rows.forEach((q,i)=>{
      const c=i+1,col=address({r:0,c}).slice(0,-1)
      if(q.actual?.length!==4||!q.actual.every(Number.isFinite))throw Error(uiText("原始单季数值不完整，已中止转换。"))
      q.actual.forEach((n,j)=>{
        const ref=[q.tags[j],q.acc,q.filed,item.rows[i-1]?.start===q.start?'减上期累计 '+item.rows[i-1].acc:'首季'].join(' · ')
        const source={title:item.name+' '+q.form,ref,period:q.period,unit:'百万美元',url:q.url}
        s.cells[col+(j+2)]={kind:'source',raw:String(n),original:n,source,format:{fill:'#edf7f4',number:'number',decimals:2}}
      })
      const formula=(r:number,raw:string)=>s.cells[col+r]={kind:'formula',raw,format:{number:r===9?'percent':'number',decimals:2}}
      formula(6,'='+col+'2-'+col+'3')
      if(i>=4){
        if(!/^\d{4}Q[1-4]$/.test(q.period)||item.rows[i-4].period!==String(+q.period.slice(0,4)-1)+q.period.slice(4))throw Error(uiText("无法逐季对齐去年同期，请检查期间。"))
        formula(7,'='+address({r:5,c:c-4}));formula(8,'='+col+'6-'+col+'7')
      }
      // Mirror the original rolling rules as editable formulas. Annual inputs
      // end at the last two fiscal year ends known before this observation.
      if(q.period>='2022Q1'){
        const colAt=(index:number)=>address({r:0,c:index+1}).slice(0,-1)
        const [a,b,t,,e,f]=Array.from({length:6},(_,k)=>colAt(i-6+k))
        const years=item.rows.slice(0,i).flatMap((row,k)=>row.form==='10-K'?[k]:[]).slice(-2)
        if(i<6||years.length!==2||years[0]<3)throw Error(uiText("基期不足两个完整财年。"))
        const sum=(r:number,y:number)=>'SUM('+colAt(y-3)+r+':'+colAt(y)+r+')'
        const annual=(r:number)=>'ROUND('+t+r+'*'+sum(r,years[1])+'/'+sum(r,years[0])+',0)'
        const growth=(r:number)=>'('+e+r+'+'+f+r+'-'+a+r+'-'+b+r+')/2'
        const oc=t+'2+'+growth(2),adjusted=oc+'-'+growth(4)
        const trend='MAX(0,'+f+'3+('+e+'3-'+t+'3)/2)'
        const spend=t+'5*('+e+'3+'+f+'3)/('+a+'5+'+b+'5)'
        ;[t+'6',f+'6',annual(2)+'-'+annual(3),oc+'-'+trend,oc+'-'+spend,adjusted+'-'+spend,adjusted+'-'+trend]
          .forEach((expr,k)=>formula(12+k,'='+expr))
      }
      formula(9,'='+col+'3/'+col+'5')
      s.cells[col+'10']={kind:'input',raw:'0',format:{fill:'#eaf4ff',number:'percent'}}
      formula(11,'='+col+'2-'+col+'3*(1+'+col+'10)')
    })
    const last=address({r:0,c:item.rows.length}).slice(0,-1)
    s.scenarios=[{id:uid(),name:'末季购建增加 10%',inputs:[{cell:last+'10',value:'10%'}],outputs:[last+'11']}]
    sheets.push(s)
  }
  return {kind:'sheet',values:{title:'现金覆盖 · 单季回放与情景测算',category:'历史模型',origin:'replay',links:[file.id],sources:[asSource(file)],brief:'初版首报数据，按公司分表。第 6 行实际，第 7 行季节基准，12–18 行对应原回测 A–G 七种规则，自 2022Q1 起。'},data:book(sheets)}
}

export async function convertReport(project:string,file:FileData):Promise<Start>{
  if(file.kind!=='document'||file.revision!==1)throw Error(uiText("请核对初版底稿。"))
  if(file.category==='跨公司模型回测')return replay(file)
  if(file.category==='年度资金复核'){
    const model=file.data.budgetCase as import('./budgetBridge').CaseData
    const {compare,stress}=await import('./budgetBridge')
    if(!model||model.versions?.length!==2)throw Error(uiText("初版预算记录不完整。"))
    stress(model,compare(model))
    return (await import('./budgetWorkbook')).budgetWorkbook(project,model,file)
  }
  const p=file.data.cashPlan as import('./cashReport').Plan
  if(!p||p.inputs?.length!==4)throw Error(uiText("初版预测参数不完整。"))
  const {replay:runPlan,scenario,label}=await import('./cashOutlook')
  const run=runPlan(p.raw,p.validation,p.test)
  const v=scenario(run,p.inputs[0],p.inputs[1],p.inputs[2],p.inputs[3],p.choice)
  const a=grid('现金预测',['百万美元 · '+run.target,'基准经营现金','基准购建','年初至上季余量','经营现金增减','交付量变动（% 数值）','采购单价变动（% 数值）','净递延付款','调整后经营现金','调整后购建','当季余量','年初至本季余量'],[label[v.index]])
  a.widths[1]=246
  const fixed=[v.base.oc.toFixed(),v.base.cap.toFixed(),run.carry.toFixed()]
  fixed.forEach((raw,i)=>a.cells['B'+(i+2)]={raw,kind:'source',original:raw,source:{title:file.title,period:run.target,unit:'百万美元',ref:file.id+' · v1 · '+file.digest},format:{fill:'#edf7f4'}})
  p.inputs.forEach((raw,i)=>a.cells['B'+(i+5)]={raw,kind:'input',format:{fill:'#eaf4ff',color:'#2057a7'}})
  const pay='B3*(1+B6/100)*(1+B7/100)-B8'
  ;['=B2+B5','=IF(AND(COUNT(B2:B8)=7,B6>=-100,B7>=-100,'+pay+'>=0),'+pay+',"核对输入")',
    '=IF(COUNT(B9:B10)=2,B9-B10,"待核")','=IF(COUNT(B11)=1,B4+B11,"待核")'].forEach((raw,i)=>a.cells['B'+(i+9)]={raw,kind:'formula',format:{number:'number',decimals:3,bold:true}})
  a.scenarios=[{id:uid(),name:'回到原法基准',inputs:p.inputs.map((_,i)=>({cell:'B'+(i+5),value:'0'})),outputs:['B11','B12']}]
  return {kind:'sheet',values:{title:p.name+' · '+run.target+' 现金预测试算',category:'预测模型',links:[file.id],origin:file.origin,
    sources:[asSource(file)],brief:'基准与原始预测方法固定于初版。蓝色输入参与重算，变动百分数按 10 表示 10%。'},data:book([a])}
}
