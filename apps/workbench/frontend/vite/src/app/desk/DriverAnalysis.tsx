import { uiText } from '../../i18n/locale';
import {useState} from 'react'
import Decimal from 'decimal.js'
import {asSource,textOf} from './records'
import {money,signed,type Point} from './forecastReview'
import {Modal,useDesk} from './workspace'

const Amount=Decimal.clone({precision:80})
const keys=['base','scenario','actual'] as const
const labels={base:uiText("预测拆分"),scenario:uiText("情景假设"),actual:uiText("实际拆分")}
const empty=(name='',sign='+')=>({name,sign,base:'',scenario:'',actual:''})
const safe=(s:string)=>s.trim().replaceAll('|','／')
const numeric=(value:string)=>/^[+-]?(?:\d{1,30})(?:\.\d{1,18})?$/.test(value.trim())

export default function DriverAnalysis({row}:{row:Point}){
  const d=useDesk(),f=row.forecast,settled=f.actual!=null
  const [open,toggle]=useState(false),[busy,wait]=useState(false)
  const [items,set]=useState([empty(),empty('','−')])
  const [note,explain]=useState('')
  if(!open)return <button className="adk-btn adk-border" onClick={()=>toggle(true)}>{uiText("驱动拆解与情景试算")}</button>
  const cols=keys.filter(k=>settled||k!=='actual')
  const valid=items.every(x=>x.name.trim()&&cols.every(c=>numeric(x[c])))&&new Set(items.map(x=>safe(x.name))).size===items.length
  const values=valid?items.map(x=>{
    const amount=(v:string)=>new Amount(v.trim()).mul(x.sign==='+'?1:-1)
    const base=amount(x.base),scenario=amount(x.scenario),actual=settled?amount(x.actual):null
    return {base,scenario,actual,impact:scenario.minus(base),error:actual?.minus(base)}
  }):[]
  const sum=(key:typeof keys[number])=>values.reduce((s,row)=>s.plus(row[key]!),new Amount(0))
  const base=sum('base'),scenario=sum('scenario'),rest=new Amount(f.expected).minus(base)
  const gap=settled?new Amount(f.actual!).minus(sum('actual')):null
  const change=scenario.minus(base)
  const output='情景结果 '+money(change.plus(f.expected))+'　相对原预测 '+signed(change)+'　预测未拆分 '+signed(rest)
  const impact=gap?'实际未拆分 '+signed(gap)+'　未解释偏差 '+signed(gap.minus(rest))+'　总偏差 '+signed(new Amount(f.actual!).minus(f.expected)):'实绩待披露，暂不计算归因。'
  const description=f.period+' · '+f.metric+'（'+f.unit+(uiText("）　原预测") + " ")+f.expected+(settled?(" " + uiText("实际") + " ")+f.actual:'')
  async function save(){
    if(busy||!valid||!note.trim())return
    const cols=['业务因素','预测拆分','情景假设','情景贡献',...(settled?['实际拆分','偏差贡献']:[])]
    const lines=items.map((x,i)=>[x.sign+' '+safe(x.name),x.base,x.scenario,signed(values[i].impact),...(settled?[x.actual,signed(values[i].error!)]:[])])
    const markdown=[description,'信息截至 '+f.as_of+' · 固定预测 v'+row.revision+(f.released_on?' · 实绩披露 '+f.released_on:''),
      note.trim(),[cols,cols.map(()=>'---'),...lines].map(line=>'| '+line.join(' | ')+' |').join('\n'),
      output,impact,'研究员手工拆分。贡献按各项增减方向乘以相对预测拆分的差额计算。情景保留未拆分的预测余额。未解释偏差为实际余额减预测余额。此试算未改动原预测。'].join('\n\n')
    wait(true)
    try{
      await d.create({kind:'document',values:{title:('驱动分析｜'+row.title+' · '+f.period).slice(0,150),category:'情景试算',
        brief:output+'　'+impact,origin:row.origin==='replay'?'replay':'manual',links:[row.id],sources:[asSource(row),...(f.proof?[f.proof]:[])]},data:{markdown}})
      toggle(false)
    }catch(e){d.notify(textOf(e))}
    finally{wait(false)}
  }
  return <Modal title={uiText("驱动拆解与情景试算")} wide block={busy} onClose={()=>toggle(false)}>
    <div className="adk-drivers">
      <strong>{description}</strong>
      <p>{uiText("按同一单位拆成加减项，例如经营现金流减购建付款。减项填正数，方向只计算一次。情景沿用未拆分的预测余额。")}</p>
      <div className="adk-driver-grid"><table><thead><tr><th>{uiText("方向")}</th><th>{uiText("业务因素")}</th>{cols.map(c=><th key={c}>{labels[c]}</th>)}
        <th>{uiText("情景贡献")}</th>{settled&&<th>{uiText("偏差贡献")}</th>}<th/></tr></thead>
        <tbody>{items.map((x,i)=>{
          const patch=(key:string,value:string)=>set(items.map((item,j)=>i===j?{...item,[key]:value}:item))
          return <tr key={i}><td><select className="adk-input" aria-label={uiText("方向")+(i+1)} value={x.sign} onChange={e=>patch('sign',e.target.value)}><option>+</option><option>−</option></select></td>
            <td><input className="adk-input" aria-label={uiText("业务因素")+(i+1)} placeholder={(uiText("因素") + " ")+(i+1)} value={x.name} maxLength={48} onChange={e=>patch('name',e.target.value)}/></td>
            {cols.map(c=><td key={c}><input className="adk-input" aria-label={labels[c]+(i+1)} inputMode="decimal" maxLength={50} value={x[c]} aria-invalid={!!x[c]&&!numeric(x[c])} onChange={e=>patch(c,e.target.value)}/></td>)}
            <td>{valid?signed(values[i].impact):'—'}</td>{settled&&<td>{valid?signed(values[i].error!):'—'}</td>}
            <td><button aria-label={uiText("移除因素")+(i+1)} className="adk-btn adk-quiet" disabled={items.length===1} onClick={()=>set(items.filter((_,j)=>i!==j))}>{uiText("移除")}</button></td></tr>
        })}</tbody></table></div>
      <button className="adk-btn adk-border" disabled={items.length>=12} onClick={()=>set([...items,empty()])}>{uiText("添加因素")}</button>
      <div role="status">{valid?<><b>{output}</b><br/>{impact}</>:uiText("因素名称须唯一。请填齐数字，零值填 0，无需千位分隔符。")}</div>
      <label>{uiText("假设、取数出处与口径")}<textarea className="adk-input" maxLength={2000} rows={3} value={note} onChange={e=>explain(e.target.value)}/></label>
      <button className="adk-btn adk-primary" disabled={!valid||!note.trim()||d.locked||busy||d.ro} onClick={()=>void save()}>{uiText("保存试算与归因")}</button>
    </div>
  </Modal>
}
