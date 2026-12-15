import { uiText } from '../../i18n/locale';
import {useState} from 'react'
import {asSource,readEntry,textOf,type FileData} from './records'
import {roles,type Cycle,type Stage} from './cyclePlan'
import {useDesk} from './workspace'

const checks=[
  ['核心观点','结论回答了什么问题？哪些条件下不成立？'],
  ['证据充分性','关键数字能否回到原件、期间和单位？同源材料只算一次。'],
  ['预测逻辑','从业务假设到预测值能否复算？压力情景有何变化？'],
  ['反方意见','最强反例在哪？分歧如何裁决，哪些仍有保留？'],
  ['信息增量','相对旧判断或市场预期，哪项新证据改变了判断？'],
  ['可验证性','下次核验的日期、指标和改判门槛是什么？']
]
export async function fixedDraft(project:string,work:FileData,s:Stage){
  const ref=work.sources.find(r=>r.kind==='entry'&&r.id===s.document&&r.version===String(s.revision))
  if(!s.document||!s.revision||!ref?.digest)throw Error(uiText("尚未保存可核对的文稿版本。"))
  const row=await readEntry(project,s.document,s.revision)
  if(row.id!==s.document||row.revision!==s.revision||row.digest!==ref.digest||row.kind!=='document'||
      typeof row.data.markdown!=='string'||!row.data.markdown.trim())throw Error(uiText("文稿与计划留存的版本不一致，请核对原件。"))
  return {source:asSource(row),body:row.data.markdown}
}
export default function DeliveryReview({work,cycle}:{work:FileData;cycle:Cycle}){
  const d=useDesk()
  const drafts=cycle.stages.map((s,i)=>({...s,i})).filter(s=>s.document)
  const partial=cycle.stages.some(s=>s.state!=='done')
  const [files,setFiles]=useState<Awaited<ReturnType<typeof fixedDraft>>[]>()
  const [busy,wait]=useState(false)
  const [notes,edit]=useState(()=>checks.map(()=>({status:'待核',note:''})))
  const [main,pick]=useState(drafts.find(s=>s.i===2&&s.state==='done')?.i??drafts[0].i)
  const label=(s:typeof drafts[number])=>roles[s.i].name+' · v'+s.revision+(s.state==='done'?'':(" " + uiText("· 中断稿")))
  const passed=notes.filter(n=>n.status==='通过'&&n.note.trim()).length
  const missing=notes.some(n=>n.status!=='待核'&&!n.note.trim())
  async function load(){
    wait(true)
    try{setFiles(await Promise.all(drafts.map(s=>fixedDraft(d.p,work,s))))}
    catch(e){d.notify(textOf(e))}
    finally{wait(false)}
  }
  async function save(){
    if(!files||missing||busy)return
    wait(true)
    try{
      const lead=drafts.findIndex(s=>s.i===main)
      const brief=(partial?'研究未完成，缺少完整的'+cycle.stages.map((s,i)=>s.state!=='done'?roles[i].name:'').filter(Boolean).join('、')+'。':'')+
        '研究员核对通过 '+passed+'/6 项。底稿取自'+label(drafts[lead])+'，尚未发布。'
      const markdown=[brief,cycle.question,files[lead].body,'## 交付核对记录',
        ...checks.map(([name],i)=>'**'+name+' · '+notes[i].status+'**　'+(notes[i].note.trim()||'尚未核对')),
        '## 对照稿件',...drafts.map((s,i)=>label(s)+'　'+files[i].source.title)].join('\n\n')
      await d.create({kind:'document',values:{title:((partial?'阶段交付':'审阅稿')+'｜'+cycle.question).slice(0,150),
        origin:'assistant',category:'研究交付',brief,links:[work.id],sources:[asSource(work),...files.map(f=>f.source)]},data:{markdown}})
    }catch(e){d.notify(textOf(e))}
    finally{wait(false)}
  }
  return <section className="rc-box">
    <h2>{partial?uiText("用已有稿件继续交付"):uiText("报告质量核对")}</h2>
    <p>{uiText("按计划保存的版本对照原稿，选一份作为正文。核对记录随新草稿保存，不改原件，也不会调用模型。")}</p>
    {!files?<button className="adk-btn adk-border" disabled={busy} onClick={()=>void load()}>{uiText("对照稿件与核对质量")}</button>:<>
      <div className="rc-actions">{drafts.map(s=><label key={s.i}><input type="radio" checked={main===s.i} onChange={()=>{pick(s.i);edit(checks.map(()=>({status:'待核',note:''})))}} disabled={busy}/> {label(s)}</label>)}</div>
      <p>{uiText("更换正文会重置本次核对。")}</p>
      <div className="rc-compare">{files.map((f,i)=><article key={f.source.id}><strong>{label(drafts[i])}</strong><div tabIndex={0}>{f.body}</div></article>)}</div>
      <h3>{uiText("研究员核对") + " "}{passed}{" " + uiText("/ 6 项通过")}</h3>
      {checks.map(([name,hint],i)=><div key={name} className="rc-check">
        <div><strong>{name}</strong><p>{hint}</p></div>
        <select className="adk-input" aria-label={name+uiText("状态")} disabled={busy} value={notes[i].status} onChange={e=>edit(notes.map((n,k)=>k===i?{...n,status:e.target.value}:n))}>
          {['待核','需修改','通过'].map(v=><option key={v}>{v}</option>)}</select>
        <input className="adk-input" aria-label={name+uiText("依据")} maxLength={600} placeholder={uiText("记录依据或缺口")} disabled={busy} value={notes[i].note} onChange={e=>edit(notes.map((n,k)=>k===i?{...n,note:e.target.value}:n))}/>
      </div>)}
      {missing&&<p>{uiText("请选择待核，或补充核对依据。")}</p>}
      <button className="adk-btn adk-primary" disabled={busy||missing||d.ro||d.locked} onClick={()=>void save()}>{uiText("另存交付草稿")}</button>
    </>}
  </section>
}
