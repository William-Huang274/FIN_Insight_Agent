import { uiText } from '../../i18n/locale';
import Decimal from 'decimal.js'
import {today,type Start,type Source} from './records'

export const names=[uiText("去年同季"),uiText("上季不变"),uiText("年度同比倍数"),uiText("季节调整与购建趋势"),uiText("收入与购建强度"),uiText("收入强度与应付调整"),uiText("购建趋势与应付调整")]
export const code=(i:number)=>'ABCDEFG'[i]
export const money=(x:number)=>x.toLocaleString('en-US',{maximumFractionDigits:2})
const cash='NetCashProvidedByUsedInOperatingActivities',cap='PaymentsToAcquirePropertyPlantAndEquipment'
const ap='IncreaseDecreaseInAccountsPayable',income=['RevenueFromContractWithCustomerExcludingAssessedTax','Revenues','SalesRevenueNet']
type Point={start:string;end:string;form:string;accn:string;filed:string;val:number}
type Quarter={period:string;start:string;end:string;filed:string;acc:string;form:string;url:string;actual:number[];ytd:number[];tags:string[]}
export type Series={name:string;cik:string;fy:number;rows:Quarter[];sha:string}
const first=2019
const split='2025Q1'
const start='2022Q1'
const endOf=(year:number,q:number)=>year+'-'+['03-31','06-30','09-30','12-31'][q-1]
const validDay=(day:string)=>/^\d{4}-\d\d-\d\d$/.test(day)&&Number.isFinite(Date.parse(day))&&new Date(day).toISOString().slice(0,10)===day
function quarterDates(year:number,q:number,fy:number){
  const from=(year-Number(q*3<fy))+'-'+String(fy).padStart(2,'0')+'-01'
  return {from,end:endOf(year,q),form:q*3===(fy===1?12:fy-1)?'10-K':'10-Q'}
}
export async function extractSeries(file:File):Promise<Series>{
  if(file.size>35*1024*1024)throw Error(uiText("单家公司文件不能超过 35 MB。"))
  const buf=await file.arrayBuffer()
  const input=JSON.parse(new TextDecoder().decode(buf))
  const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',buf)),x=>x.toString(16).padStart(2,'0')).join('')
  const tags=input?.facts?.['us-gaap'],id=Number(input?.cik)
  if(!tags||!Number.isSafeInteger(id)||id<=0||id>=1e10||typeof input.entityName!=='string')throw Error(uiText("请导入 SEC Company Facts 的 US GAAP 原始 JSON。"))
  const cik=String(id).padStart(10,'0')
  const name=input.entityName.trim().slice(0,90)
  const points=(k:string):Point[]=>(tags[k]?.units?.USD||[]).filter((p:Point)=>p.start&&validDay(p.filed)&&p.filed<=today()&&
    validDay(p.end)&&p.filed>p.end&&Date.parse(p.filed)-Date.parse(p.end)<100*86400000&&/^(\d{10})-\d\d-\d{6}$/.test(p.accn))
  const op=points(cash)
  const fiscal=new Set(op.filter(x=>x.form==='10-K'&&x.end>='2019-01-01').map(x=>Number(x.end.slice(5,7))%12+1))
  if(fiscal.size!==1||![1,7].includes([...fiscal][0]))throw Error(name+(" " + uiText("仅支持稳定的 1 月或 7 月起始财年。")))
  const fy=[...fiscal][0]
  // Amazon uses this broader tag for its disclosed PP&E purchases. Do not
  // apply it to vendors that combine acquisitions of intangibles or software.
  const spend=id===1018724?'PaymentsToAcquireProductiveAssets':cap
  const facts=new Map([cash,spend,ap,...income].map(t=>[t,points(t)]))
  const end=op.filter(x=>['10-Q','10-K'].includes(x.form)).map(x=>x.end).sort().at(-1)!
  const rows:Quarter[]=[]
  for(let y=fy===7?first-1:first;y<=Number(end.slice(0,4));y++)for(let q=1;q<=4;q++){
    if(y<first&&q<3)continue
    const dates=quarterDates(y,q,fy),period=y+'Q'+q
    if(dates.end>end)break
    const get=(k:string)=>facts.get(k)!.filter(x=>x.form===dates.form&&x.start===dates.from&&x.end===dates.end)
    const head=get(cash).sort((a,b)=>a.filed.localeCompare(b.filed))[0]
    if(!head)throw Error(name+' '+period+(" " + uiText("缺少首报累计经营现金。")))
    const used:string[]=[]
    const ytd=[[cash],[spend],[ap],income].map((list,j)=>{
      const candidates=list.flatMap(k=>get(k).filter(f=>f.accn===head.accn&&f.filed===head.filed).map(f=>({k,v:f.val})))
      if(!candidates.length||!Number.isSafeInteger(candidates[0].v)||new Set(candidates.map(c=>c.v)).size!==1)
        throw Error(name+' '+period+(" " + uiText("的"))+['经营现金','购建付现','经营应付变动','收入'][j]+uiText("缺失或存在冲突，未补零。"))
      used.push(candidates[0].k)
      return candidates[0].v/1e6
    })
    const prev=rows.at(-1)
    if(prev&&prev.filed>=head.filed)throw Error(name+(" " + uiText("季报日期倒序或重叠，无法逐期回测。")))
    const actual=ytd.map((v,j)=>new Decimal(v).minus(prev?.start===dates.from?prev.ytd[j]:0).toNumber())
    if(actual[1]<0||actual[3]<=0)throw Error(name+' '+period+(" " + uiText("请核对单季购建和收入。")))
    const url='https://www.sec.gov/Archives/edgar/data/'+id+'/'+head.accn.replaceAll('-','')+'/'+head.accn+'-index.htm'
    rows.push({period,start:dates.from,end:dates.end,filed:head.filed,acc:head.accn,form:head.form,url,actual,ytd,tags:used})
  }
  if(!rows.some(x=>x.period>=split)||rows.at(-1)?.end!==end)throw Error(name+(" " + uiText("缺少完整验证期、测试期或最新一季。")))
  return {name,cik,fy,rows,sha}
}

function predict(history:Quarter[]){
  const [a,b,c,,e,f]=history.slice(-6).map(x=>x.actual)
  const [prior,last]=history.filter(r=>r.form==='10-K').slice(-2).map(x=>x.ytd)
  if([prior[0],prior[1],last[0],last[1]].some(v=>v<=0))throw Error(uiText("年度倍数法要求基期经营现金和购建为正。"))
  const annual=(i:number)=>new Decimal(c[i]).mul(last[i]).div(prior[i]).round().toNumber()
  const growth=(i:number)=>(e[i]+f[i]-a[i]-b[i])/2
  const oc=c[0]+growth(0),adjusted=oc-growth(2)
  const trend=Math.max(0,f[1]+(e[1]-c[1])/2)
  const sales=c[3]*(e[3]+f[3])/(a[3]+b[3])
  const intensity=(e[1]+f[1])/(e[3]+f[3])
  const spend=sales*intensity
  return [[c[0],c[1]],[f[0],f[1]],[annual(0),annual(1)],[oc,trend],[oc,spend],[adjusted,spend],[adjusted,trend]]
    .map(([cash,cap])=>({cash,cap,net:cash-cap}))
}
const mean=(values:number[])=>values.reduce((a,b)=>a+b,0)/values.length
export function runHistory(series:Series,until:string){
  const rows=series.rows.filter(x=>x.period<=until)
  const observations=rows.flatMap((r,i)=>{
    if(r.period<start)return []
    const net=r.actual[0]-r.actual[1]
    const paths=predict(rows.slice(0,i)).map(p=>({...p,error:net-p.net,operating:r.actual[0]-p.cash,payment:p.cap-r.actual[1]}))
    return [{period:r.period,filed:r.filed,asOf:rows[i-1].filed,paths,net,url:r.url}]
  })
  const validation=observations.filter(x=>x.period<split),test=observations.filter(x=>x.period>=split)
  if(validation.length!==12||!test.length||test.at(-1)!.period!==until)throw Error(uiText("分段所需期间不完整。"))
  const mae=(sample:typeof observations,i:number)=>mean(sample.map(x=>Math.abs(x.paths[i].error)))
  const valid=names.map((_,i)=>mae(validation,i))
  const winner=valid.indexOf(Math.min(...valid))
  const stats=names.map((_,i)=>{
    const worst=test.reduce((a,b)=>Math.abs(a.paths[i].error)>=Math.abs(b.paths[i].error)?a:b)
    const nonzero=test.filter(x=>x.net!==0&&x.paths[i].net!==0)
    const errors=test.map(x=>x.paths[i].error)
    // Positive advantage means the selected rule beats the seasonal baseline.
    // Use the same dates on both sides, never the holdout to choose a new rule.
    const gains=test.map((x,k)=>Math.abs(x.paths[0].error)-Math.abs(errors[k]))
    const total=gains.reduce((a,b)=>a+b,0)
    const omitted=gains.length>1?gains.map(v=>(total-v)/(gains.length-1)):[]
    return {valid:valid[i],mae:mae(test,i),hits:nonzero.filter(x=>x.net*x.paths[i].net>0).length,
      rmse:Math.sqrt(mean(errors.map(v=>v*v))),bias:mean(errors),
      wins:gains.filter(x=>x>0).length,ties:gains.filter(x=>x===0).length,
      low:omitted.length?Math.min(...omitted):null,high:omitted.length?Math.max(...omitted):null,
      count:nonzero.length,worst:worst.period,max:Math.abs(worst.paths[i].error)}
  })
  const last=rows.at(-1)!,q=Number(last.period[5])
  const target=q===4?(Number(last.period.slice(0,4))+1)+'Q1':last.period.slice(0,5)+(q+1)
  return {series:{...series,rows},winner,stats,validation,test,until,target,forward:predict(rows)}
}
export type Backtest=ReturnType<typeof runHistory>
export const headers=[uiText("模型"),uiText("验证 MAE"),uiText("测试 MAE"),uiText("测试 RMSE"),uiText("平均偏差"),uiText("方向命中"),uiText("最大误差季"),uiText("最大绝对误差")]
export const details=['自然季','输入截至','实际披露','估计余量','实际余量','偏差','经营现金贡献','购建贡献']
export const compare=(r:Backtest)=>r.stats.map((s,i)=>[code(i)+' '+names[i],money(s.valid),money(s.mae),money(s.rmse),money(s.bias),s.count?s.hits+'/'+s.count:'—',s.worst,money(s.max)])
export const metricNote=uiText("测试 RMSE 为均方根误差，对大偏差更敏感。平均偏差取实际减预测，正值表示平均低估。金额单位为百万美元。")
export function stability(r:Backtest,i:number){
  const s=r.stats[i]
  if(i===0)return '去年同季为对照方法。选其他规则可检验误差改善是否依赖个别季度。'
  const lead='相对去年同季，'+r.test.length+' 个测试季中 '+s.wins+' 季误差更小，'+s.ties+' 季持平。'
  if(s.low===null||s.high===null)return lead+'仅一期，无法检验单季影响。'
  const note=s.low>0?uiText("每次仍优于对照。"):s.high<0?uiText("每次仍落后于对照。"):
    s.low===0&&s.high===0?uiText("与对照持平。"):uiText("优劣取决于保留哪些季度。")
  return lead+'每次从评分中剔除一个测试季，MAE 改善范围为 '+money(s.low)+' 至 '+money(s.high)+' 百万美元。'+note+'仅重算评分，不修改输入与选型。'
}
export const breakdown=(r:Backtest,i:number)=>r.test.map(x=>{
  const p=x.paths[i]
  return [x.period,x.asOf,x.filed,...[p.net,x.net,p.error,p.operating,p.payment].map(money)]
})
export const definitions=[
  'A 沿用去年同季，B 沿用上季。C 以上年同季乘最近两个完整财年的同比倍数，两项各自四舍五入到百万。',
  'D 的经营现金等于去年同季加最近两季同比增量均值。购建按最近四季线性趋势外推，最低为零。',
  'E 沿用 D 的经营现金。上年同季收入乘近两季合计收入同比倍数，再乘近两季合计购建占收入比，估算购建。这等价于按上年季节分布推算近期购建，无法单独识别收入增长的因果效应。',
  'F 在 E 上扣除最近两季经营应付变动的平均同比增量。G 对 D 做同一调整。经营性应付的现金贡献与设备应付款分开，不能据此推断设备交货或延期。'
]
const table=(head:string[],body:string[][])=>[head,head.map(()=>'---'),...body].map(line=>'| '+line.join(' | ')+' |').join('\n')
export const summary=(r:Backtest)=>{
  const s=r.stats[r.winner]
  return r.series.name+' · '+code(r.winner)+' '+names[r.winner]+(uiText("，测试 MAE") + " ")+money(s.mae)+(uiText("，去年同季") + " ")+money(r.stats[0].mae)+(uiText("。最差一期") + " ")+s.worst+(uiText("，绝对误差") + " ")+money(s.max)+'。'
}
export const category='跨公司模型回测'
export function historyDraft(runs:Backtest[],note:string):Start{
  const first=runs[0]
  const sources:Source[]=runs.flatMap(({series:s})=>s.rows.map(r=>({kind:'web' as const,id:crypto.randomUUID(),title:s.name+' · '+r.period+' '+r.form,
    url:r.url,period:r.start+' 至 '+r.end,unit:'百万美元',locator:r.acc+' · '+r.filed+' · '+r.tags.join(' / ')+' · 累计 '+r.ytd.join(' / ')})))
  if(sources.length>160)throw Error(uiText("原表超过单份稿件容量，请分公司另存。"))
  const brief=runs.map(summary).join('\n')
  const markdown=['**历史回放 · 非事前成绩**　集团经营活动现金流减毛购建，百万美元。按原财年拆为自然季。前一季公告后才计算下一季，可能已经进入目标季度。',
    '初始历史 2019–2021 年。按 2022–2024 年平均绝对误差（MAE）最低选型，同分取顺序靠前者。测试从 2025Q1 至 '+first.until+'，选型固定，输入逐季更新。方向统计排除零值。',brief,note,
    metricNote,
    ...runs.flatMap(r=>['## '+r.series.name+' · '+names[r.winner],table(headers,compare(r)),stability(r,r.winner),table(details,breakdown(r,r.winner)),
      '最后一列为估计购建减实际购建，经营现金贡献为实际减估计。两者相加等于余量偏差，显示值四舍五入。',
      r.target+' 机械外推余量 '+money(r.forward[r.winner].net)+'，不替换已锁定预测。','输入文件 SHA-256　'+r.series.sha]),
    '## 规则与来源',...definitions,'数据来自 SEC Company Facts 的 10-Q 和 10-K，按原始申报号取同一财年累计值。按申报索引回查原件。历史资料可能存在后来更正。'
  ].join('\n\n')
  return {kind:'document',values:{title:runs.map(r=>r.series.name).join(' / ').slice(0,115)+'｜截至 '+first.until+' 扩建现金模型检验',
    category,origin:'replay',brief,tags:['历史回放','现金覆盖','滚动检验'],sources},data:{markdown,cashHistory:{version:1,series:runs.map(r=>r.series),note}}}
}
