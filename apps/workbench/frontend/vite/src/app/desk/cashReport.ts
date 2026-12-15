import { uiText } from '../../i18n/locale';
import {fmt,label,method,positive,references,type Run,scenario} from './cashOutlook'
import {asSource,today,type Start,type Entry} from './records'

export type Plan={name:string;raw:string;validation:number;test:number;inputs:string[];note:string;subject:string;entity:string;choice:number}
export const inputs=['经营现金增减','交付量变化 %','采购单价变化 %','净递延付款']
export const category='现金预测复盘'
const table=(head:string[],body:string[][])=>[head,head.map(()=>'---'),...body].map(line=>'| '+line.join(' | ')+' |').join('\n')
type Estimate=ReturnType<typeof scenario>
export function scorecard(r:Run){
  return label.map((name,i)=>[name,fmt(r.valid[i].mae),fmt(r.results[i].mae),String(r.results[i].wrong),fmt(r.forecasts[i].net)])
}
export function detail(r:Run){
  return r.observations.map(({actual,available,estimatesAtDate,errors},i)=>{
    const p=estimatesAtDate[r.selected]
    return [actual.period,i<r.validation?'验证':'测试',available,fmt(p.net),fmt(actual.net),positive(errors[r.selected]),
      positive(actual.oc.minus(p.oc)),positive(p.cap.minus(actual.cap))]
  })
}
export const scoreHead=[uiText("方法"),uiText("验证 MAE"),uiText("测试 MAE"),uiText("正负相反次数"),uiText("下季余量")]
export const periodHead=[uiText("期间"),uiText("分段"),uiText("此前资料齐备"),uiText("预测"),uiText("实际"),uiText("偏差"),uiText("经营现金贡献"),uiText("购建贡献")]
export function record(plan:Plan,run:Run,s:Estimate,parent?:Entry):Start{
  const {name,inputs:values,note,subject}=plan
  const brief=run.target+' 单季余量，基准 '+fmt(s.base.net)+'，情景 '+fmt(s.adjusted.net)+'，年初至该季 '+fmt(s.cumulative)+'（百万美元）。'
  const title=name+'｜'+run.target+(" " + uiText("现金预测与回测"))
  const markdown=[
    brief,'**口径**　经营活动现金流减现金购建毛额，不加处置或激励回款。自然年累计还原单季。末期 '+run.rows.at(-1)!.period+'，历史资料最晚齐备于 '+run.cutoff+'。',
    '## 方法与历史误差',
    '初始训练 '+run.train+' 季，验证 '+run.validation+' 季，测试 '+run.test+' 季。每次向前滚动一季。按验证期平均绝对误差（MAE）最小选择「'+label[run.selected]+'」，平手取表中先列的方法，测试结果不参与选择。'+method,
    table(scoreHead,scorecard(run)),
    '测试为历史回放，可能有样本偏差。逐期预测基于当时已经披露的往期值。调整分段或查阅结果后再改规则，不能声称是独立前瞻成绩。',
    table(periodHead,detail(run)),
    '## '+run.target+' 情景与改判条件','情景基准为「'+label[s.index]+'」。'+(s.index!==run.selected?'研究员另选方法进行压力测试，历史选型保持不变。':'沿用验证期选择。'),note,
    inputs.map((k,i)=>k+' '+values[i]).join('　'),
    '交付量与单价依次相乘，分别影响购建付款 '+positive(s.volume)+' 和 '+positive(s.prices)+'。再减去净递延付款。交付和单价是情景假设，无法由现金流量表独立辨认。',
    '经营现金 '+fmt(s.adjusted.oc)+' 减购建 '+fmt(s.adjusted.cap)+'。当季购建超过 '+fmt(s.adjusted.oc)+' 时当季余量为负。计入此前本年余量 '+fmt(run.carry)+' 后，累计收支平衡对应的当季购建为 '+fmt(s.threshold)+'。',
    '下次披露按相同口径回填，分别核对经营现金、设备付款、应付变动与非现金租赁。不能把延付直接解释为需求减少。',
    '## 原表与还原过程',
    table(['期间','齐备日','累计经营现金','累计购建','单季经营现金','单季购建','单季余量'],run.rows.map(r=>[r.period,r.date,...[r.ytd.oc,r.ytd.cap,r.oc,r.cap,r.net].map(fmt)])),
    '逐期出处和定位见引用。若手工更改了输入，请对照原件核实。'
  ].join('\n\n')
  return {kind:'document',values:{title,brief,category,origin:'replay',links:subject?[subject]:[],
    sources:[...references(name,run.rows),...(parent?[asSource(parent)]:[])]},data:{markdown,cashPlan:plan}}
}
export function lockDraft(plan:Plan,r:Run,s:Estimate,source:Entry):Start{
  const period=r.target+' 单季'
  return {kind:'forecast',values:{title:plan.name+'｜'+period+' 购建后现金余量',origin:'manual',links:[source.id,...(plan.subject?[plan.subject]:[])],
    sources:[asSource(source)],next_check:'下次发布现金流量表时按相同口径回填并复盘两项偏差。',
    forecast:{metric:plan.name+' 集团经营现金减现金购建毛额',period,unit:'百万美元',as_of:today(),expected:s.adjusted.net.toDecimalPlaces(3).toFixed(),
      basis:['历史资料截至 '+r.cutoff+'。自然年累计还原单季。验证期选择'+label[r.selected]+'，本情景采用'+label[s.index]+'，基准余量 '+fmt(s.base.net)+'。',
        plan.note,inputs.map((k,i)=>k+' '+plan.inputs[i]).join('　'),
        '经营现金 '+fmt(s.adjusted.oc)+' 减购建 '+fmt(s.adjusted.cap)+'。当季购建超过经营现金即转负，本年累计平衡的购建上限 '+fmt(s.threshold)+'。实际披露后核对付款时点和应付变动。'].join('\n')}}}
}
