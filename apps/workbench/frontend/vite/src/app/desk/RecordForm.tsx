import {categoryName} from './organization'
import { uiText } from '../../i18n/locale';
import {useMemo,useState,type FormEvent} from 'react'
import {ArrowRight,Check,ChevronDown,ExternalLink,FileCheck2,Globe,Link2,LockKeyhole,ShieldCheck,X} from 'lucide-react'
import {addSource,byDate,cardOf,dateLabel,fileKinds,formatNumber,identifyWebSource,inProject,keyOf,listOf,includes,matchesSource,origins,projectWebSources,refOf,sourceHint,sourceNames,validSourceUrl,stableKey,status,today,types,type Card,type Entry,type Forecast,type Kind,type Source,type Start} from './records'
import {blocksFor,claimTypes,frames,workPlans,subjectLinks,subjectTypes,workSteps,workTypes} from './organization'
import {Field,Filter,kindIcon,Modal,Note,PickButton,SearchBox,sourceIcon,useDesk} from './workspace'

import {WebSourceField} from './WebSourceField'

const forecasts:Forecast={metric:'',expected:'',unit:'',period:'',as_of:'',basis:''}
const core:Record<string,string[]>={work:workTypes,subject:subjectTypes,claim:claimTypes}
const names:Partial<Record<Kind,string>>={subject:uiText("名称"),work:uiText("工作目标"),claim:uiText("要判断的问题"),forecast:uiText("预测名称"),folder:uiText("文件夹名称")}
const examples:Partial<Record<Kind,string>>={subject:'公司、行业或自定义研究对象',work:'例如，复核下季度预算并准备晨会材料',claim:'例如，新增订单能否按期转为经营现金流？',forecast:'例如，下一季经营现金流预测'}
const units=[uiText("百万美元"),uiText("亿美元"),uiText("亿元"),uiText("百万元"),uiText("元/股"),uiText("美元/股"),'%',uiText("百分点"),uiText("台"),uiText("人")]
const openLinks=(s:Source)=>['item','model','document','thread','question'].includes(s.kind)
export function Connections({id,value,change,forecast=false,editing}:{id?:string;value:Card;change:(v:Partial<Card>)=>void;forecast?:boolean;editing:(dirty:boolean)=>void}){
  const d=useDesk()
  const {links,sources}=value
  const [filter,find]=useState(''),[pick,mode]=useState('internal')
  const [limit,more]=useState(50)
  const related=useMemo(()=>d.entries.filter(r=>r.id!==id&&r.kind!=='settings'&&!(r.kind==='folder'&&value.kind==='folder'))
    .sort((a,b)=>Number(b.kind==='subject')-Number(a.kind==='subject')||Number(b.kind==='work')-Number(a.kind==='work')),[d.entries,id,value.kind])
  const web=useMemo(()=>forecast?[]:projectWebSources(d.entries),[d.entries,forecast])
  const selected=links.map(k=>related.find(r=>r.id===k)||d.index.items.find(r=>r.id===k)).filter((r):r is Entry=>!!r)
  const match=useMemo(()=>pick==='internal'?related.filter(e=>includes(filter,e.title,e.category,e.tags,types[e.kind])):[],[pick,filter,related])
  const items=useMemo(()=>pick!=='native'?[]:[
    ...web.filter(s=>matchesSource(filter,s)),
    ...d.materials.filter(m=>openLinks(m)&&(matchesSource(filter,m)||includes(filter,m.folder,m.tags)))
  ],[filter,web,d.materials,pick])
  const total=pick==='internal'?match.length:items.length
  function toggle(k:string){change({links:links.includes(k)?links.filter(v=>v!==k):[...links,k]})}
  function source(m:Source){if(!forecast)change({sources:sources.some(s=>keyOf(s)===keyOf(m))?sources.filter(s=>keyOf(s)!==keyOf(m)):addSource(sources,m)})}
  return <div className="adk-connections">
    <div className="adk-tags">
      {selected.map(r=><button type="button" className="adk-chip" key={r.id} onClick={()=>toggle(r.id)} title={(uiText("移除关联") + " ")+r.title}>{r.title}<X/></button>)}
      {sources.map(s=><button key={keyOf(s)} type="button" disabled={forecast} className="adk-chip adk-reference" title={(uiText("引用 ·") + " ")+s.title} onClick={()=>source(s)}>{s.title}{s.kind==='entry'&&s.version&&' · v'+s.version}{!forecast&&<X/>}</button>)}
    </div>
    <details open={undefined}>
      <summary><Link2/>{uiText("关联对象、工作、成果")}{!forecast?uiText("或原始依据"):''}<ChevronDown/></summary>
      <div className="adk-picker" onKeyDown={event=>{
        // Enter in the evidence picker should never submit the record form.
        if(event.key==='Enter'&&event.target instanceof HTMLInputElement&&!event.nativeEvent.isComposing)event.preventDefault()
      }}>
        {!forecast&&<Filter label={uiText("关联类型")} value={pick} onChange={next=>{mode(next);more(50)}} items={[['internal',uiText("工作区")],['native',uiText("已有资料")],['url',uiText("网页来源")]]}/>}
        {!forecast&&<div hidden={pick!=='url'}><WebSourceField existing={sources} known={web} add={source} editing={editing}/></div>}
        {pick!=='url'&&<>
          <SearchBox value={filter} onChange={q=>{find(q);more(50)}} label={pick==='native'?uiText("查找资料、出处、日期或网址"):uiText("输入名称筛选")}/>
          <div className="adk-options">
            {pick==='internal'?match.slice(0,limit).map(e=><PickButton key={e.id} title={e.title} active={links.includes(e.id)} onPick={()=>toggle(e.id)} icon={kindIcon[e.kind]} hint={types[e.kind]}/>):
              items.slice(0,limit).map(m=><PickButton key={keyOf(m)} title={m.title} active={sources.some(s=>keyOf(s)===keyOf(m))} onPick={()=>source(m)} icon={sourceIcon[m.kind]} hint={m.kind==='web'?sourceHint(m):sourceNames[m.kind]}/>)}
            {total>limit&&<button type="button" className="adk-btn adk-more" onClick={()=>more(limit+50)}>{uiText("更多（剩") + " "}{total-limit}）</button>}
            {!total&&<small>{uiText("没有匹配记录")}</small>}
          </div>
        </>}
      </div>
    </details>
  </div>
}
function ForecastFields({value,change}:{value:Forecast;change:(v:Forecast)=>void}){
  const set=(v:Partial<Forecast>)=>change({...value,...v})
  return <fieldset className="adk-form-block">
    <legend><LockKeyhole size={15}/>{uiText("锁定比较基准")}</legend>
    <div className="adk-grid2">
      <Field label={uiText("预测指标")}><input className="adk-input" required maxLength={150} placeholder={uiText("经营现金流")} value={value.metric} onChange={e=>set({metric:e.target.value})}/></Field>
      <Field label={uiText("预测期间")}><input className="adk-input" required maxLength={100} placeholder={uiText("2026 Q2 单季")} value={value.period} onChange={e=>set({period:e.target.value})}/></Field>
      <Field label={uiText("预测值")}><input className="adk-input" required inputMode="decimal" placeholder={uiText("直接输入数值")} value={value.expected} onChange={e=>set({expected:e.target.value})}/></Field>
      <Field label={uiText("单位")}><input className="adk-input" required list="adk-units" value={value.unit} maxLength={80} onChange={e=>set({unit:e.target.value})}/><datalist id="adk-units">{units.map(u=><option key={u}>{u}</option>)}</datalist></Field>
    </div>
    <Field label={uiText("信息截止日")} small={uiText("仅使用这一天及之前可得的信息")}><input className="adk-input" type="date" max={today()} required value={value.as_of} onChange={e=>set({as_of:e.target.value})}/></Field>
    <Field label={uiText("口径与假设")}><textarea className="adk-input" required rows={3} placeholder={uiText("数据来源、报告口径、模型版本、假设和推算方法")} value={value.basis} maxLength={1800} onChange={e=>set({basis:e.target.value})}/></Field>
  </fieldset>
}
export function RecordForm({start,row}:{start?:Start;row?:Entry}){
  const d=useDesk(),kind=(row||start)!.kind
  const [initial]=useState(()=>cardOf(row||{
    kind,state:kind==='forecast'?'locked':kind==='claim'?'review':['subject','folder','work'].includes(kind)?'active':'draft',
    category:kind==='claim'?'研究判断':core[kind]?.[0]||'',forecast:kind==='forecast'?{...forecasts,as_of:today()}:null,...start?.values,
  }))
  const [value,set]=useState<Card>(initial),[tags,tag]=useState(initial.tags.join('，'))
  const [busy,wait]=useState(false),[error,fail]=useState(''),[checked,check]=useState(false),[reason,explain]=useState('')
  const change=(part:Partial<Card>)=>set(old=>({...old,...part}))
  const forecast=kind==='forecast',claim=kind==='claim',work=kind==='work',subject=kind==='subject',folder=kind==='folder'
  const [guided,guide]=useState(true),[editingWeb,markEditingWeb]=useState(false)
  const plan=work?workPlans[value.category]:undefined
  const outline=subject?frames[value.category]:plan?.sections
  const needsDecision=value.state==='adopted'||row?.state==='adopted',lock=!row&&forecast
  const changed=claim&&!!row&&(row.brief!==value.brief||!!row.position&&row.position!==value.position)
  const available=work?['active','review','done']:claim?['review','active','adopted','rejected','done']:kind==='sheet'?['draft','review','adopted','done']:['draft','review','done']
  const candidate=useMemo(()=>!row?subjectLinks({...value,tags:listOf(tags)},d.index.items,d.prefs.auto).filter(id=>!initial.links.includes(id)):[],[value.title,tags,value.brief,d.index.items,d.prefs.auto])
  const [skip,ignore]=useState<string[]>([])
  const close=()=>d.modal(null)
  async function submit(event:FormEvent){
    event.preventDefault()
    if(busy||editingWeb)return
    wait(true);fail('')
    try{
      const card={...value,title:value.title.trim(),tags:listOf(tags),links:[...new Set([...value.links,...candidate.filter(k=>!skip.includes(k))])]}
      if(card.links.length>160||card.sources.length>160)throw Error(uiText("每项研究最多关联 160 项工作和 160 份依据。"))
      if(!card.title)throw Error(uiText("请输入名称。"))
      if(claim&&!card.brief.trim())throw Error(uiText("请记录你的判断或尚存的分歧。"))
      if((needsDecision||changed)&&!reason.trim())throw Error(uiText("请说明本次变更依据。"))
      if((needsDecision||lock)&&!checked)throw Error(uiText("请核对后确认。"))
      if(folder&&d.entries.some(e=>e.kind==='folder'&&e.id!==row?.id&&e.title===card.title))throw Error(uiText("此文件夹已存在。"))
      if(subject&&d.entries.some(e=>e.kind===kind&&e.id!==row?.id&&e.category===card.category&&e.title.toLowerCase()===card.title.toLowerCase()))throw Error(uiText("同一分类下已有同名对象，请直接打开。"))
      if(forecast&&card.forecast&&!/^-?(0|[1-9]\d{0,23})(\.\d{1,14})?$/.test(card.forecast.expected))throw Error(uiText("预测值请使用十进制数字，不含分位符。"))
      if(row){
        const cached=d.pool.cached(row.id)
        if(cached?.dirty||cached?.saving)throw Error(uiText("请先保存正文的改动，再修改信息。"))
        await d.write({id:row.id,base:row.revision,card,reason,confirm:checked,action:needsDecision||changed?'review':'organize'})
        d.notify(uiText("信息已更新"))
      }else{
        await d.create({kind,values:card,data:start?.data||(
          (work||subject)&&guided?{blocks:blocksFor(card.category),...work?{steps:workSteps(card.category)}:{}}:{}
        ),id:start?.id,confirm:checked,reason})
      }
      close()
    }catch(e){fail((e as Error).message)}finally{wait(false)}
  }
  return <Modal title={(row?uiText("编辑"):uiText("新建"))+types[kind]} onClose={close} block={busy}>
    <form onSubmit={submit} className="adk-form">
      <div className="adk-form-body">
        <Field label={names[kind]||uiText("标题")}><input className="adk-input" required autoComplete="off" data-focus maxLength={180} placeholder={examples[kind]||uiText("为这份成果命名")} value={value.title} onChange={e=>change({title:e.target.value})}/></Field>
        {!!core[kind]&&<div className="adk-field"><span>{uiText("分类")}</span><Filter label={uiText("分类")} value={categoryName(value.category)} onChange={category=>change({category})} items={core[kind].map(c=>[c,categoryName(c)])}/></div>}
        {!row&&!start?.data&&outline&&<div className="adk-outline-preview">
          <label className="adk-check"><input type="checkbox" checked={guided} onChange={e=>guide(e.target.checked)}/>
            {plan?uiText("带入「")+plan.deliverable+uiText("」清单和提纲"):uiText("使用「")+categoryName(value.category)+uiText("」研究框架")}</label>
          {guided?<><small>{outline.join(' · ')}</small>
            {!!plan&&<details><summary>{uiText("预览") + " "}{plan.steps.length}{" " + uiText("个步骤")}</summary><ol>{plan.steps.map(s=><li key={s}>{s}</li>)}</ol></details>}
          </>:<small>{uiText("从空白开始，随时自行添加")}{work?uiText("步骤和章节"):uiText("页面和章节")}。</small>}
        </div>}
        {work&&!row&&initial.sources[0]?.kind==='entry'&&initial.category==='日常跟踪'&&<small>{uiText("复核「")}{initial.sources[0].title}」v{initial.sources[0].version}{uiText("。请核对交付要求和期限，原记录保持不变。")}</small>}
        {lock&&<ForecastFields value={value.forecast!} change={forecast=>change({forecast})}/>}
        {claim&&!row&&initial.sources[0]?.kind==='entry'&&initial.sources[0].locator&&<small>{uiText("依据「")}{initial.sources[0].locator}{uiText("」和当时版本，可修改下方记录。")}{!initial.brief&&uiText("超长或空白章节仅保留引用，请写下要点。")}
        </small>}
        {!folder&&!forecast&&<Field label={work?uiText("交付要求"):claim?uiText("我的记录"):subject?uiText("研究范围"):uiText("摘要")}><Note label={work?uiText("交付要求"):claim?uiText("我的记录"):subject?uiText("研究范围"):uiText("摘要")} value={value.brief} rows={claim?5:3} onChange={brief=>change({brief})} placeholder={work?uiText("要回答什么问题，交付给谁，需要什么格式？"):subject?uiText("最想搞懂的业务、指标和不确定性"):claim?uiText("哪些是证据，哪些是推断，最强的反面解释是什么？"):uiText("可选，便于稍后查找")}/></Field>}
        {claim&&<div className="adk-field"><span>{uiText("立场")}</span><Filter label={uiText("立场")} value={value.position} onChange={v=>change({position:v as Card['position']})} items={[['',uiText("不区分")],['support',uiText("支持")],['oppose',uiText("反对")],['uncertain',uiText("暂不确定")]]}/></div>}
        {(work||claim||forecast)&&<div className="adk-grid2">
          <Field label={work?uiText("交付日期"):forecast?uiText("预计披露日"):uiText("下次核实")}><input className="adk-input" type="date" value={value.due||''} onChange={e=>change({due:e.target.value||null})}/></Field>
          {work?<Field label={uiText("负责人")}><input className="adk-input" maxLength={100} value={value.owner_label} onChange={e=>change({owner_label:e.target.value})} placeholder={uiText("本人")}/></Field>:<Field label={uiText("下次验证条件")}><input className="adk-input" value={value.next_check} maxLength={800} placeholder={uiText("什么会改变判断？")} onChange={e=>change({next_check:e.target.value})}/></Field>}
        </div>}
        {!folder&&<Field label={subject?uiText("别名与代码"):uiText("标签")} small={uiText("用逗号分隔")}><input className="adk-input" value={tags} onChange={e=>tag(e.target.value)} placeholder={subject?uiText("中文名、英文名、证券代码"):uiText("可选，便于检索与对照观点")}/></Field>}
        {((!subject&&!forecast&&!folder&&(claim||work||row))||(!row&&!folder))&&<div className="adk-grid2">
          {!subject&&!forecast&&!folder&&(claim||work||row)&&<Field label={uiText("状态")}><select className="adk-input" value={value.state} onChange={e=>change({state:e.target.value as Card['state']})}>{available.map(k=><option value={k} key={k}>{status[k as Card['state']]}</option>)}</select></Field>}
          {!row&&!folder&&<Field label={uiText("记录性质")}>{['manual','replay'].includes(value.origin)?<select className="adk-input" value={value.origin} onChange={e=>change({origin:e.target.value as Card['origin']})}><option value="manual">{uiText("日常研究")}</option><option value="replay">{uiText("历史回放")}</option></select>:<span>{origins[value.origin]}</span>}</Field>}
        </div>}
        {!folder&&<Connections id={row?.id} value={value} change={change} forecast={!!row&&forecast} editing={markEditingWeb}/>}
        {!!candidate.length&&<div className="adk-auto"><small>{uiText("根据名称自动关联")}</small>{candidate.map(k=><label key={k}><input type="checkbox" checked={!skip.includes(k)} onChange={e=>ignore(e.target.checked?skip.filter(x=>x!==k):[...skip,k])}/>{d.entries.find(r=>r.id===k)?.title}</label>)}</div>}
        {(needsDecision||changed)&&<Field label={uiText("变更理由")}><Note label={uiText("变更理由")} value={reason} onChange={explain} max={900} rows={2}/></Field>}
        {(needsDecision||lock)&&<label className="adk-check"><input type="checkbox" required checked={checked} onChange={e=>check(e.target.checked)}/>{lock?uiText("我已核对期间、单位与依据，锁定后保留这一版预测。"):uiText("我已复核依据，确认此次正式判断或模型变更。")}</label>}
      </div>
      <footer>{editingWeb?<span role="status">{uiText("请先添加「网页来源」或清空输入。")}</span>:error&&<span role="alert">{error}</span>}<button className="adk-btn" type="button" disabled={busy} onClick={close}>{uiText("取消")}</button>
        <button disabled={busy||d.ro||editingWeb} className="adk-btn adk-primary" type="submit">{lock?<><LockKeyhole/>{uiText("锁定预测")}</>:row?uiText("保存变更"):<>{uiText("创建")}<ArrowRight/></>}</button>
      </footer>
    </form>
  </Modal>
}

export function ReviewForecast({row}:{row:Entry}){
  const d=useDesk(),f=row.forecast!,prior=f.actual!=null
  const [actual,change]=useState(f.actual||''),[day,setDay]=useState(f.released_on||'')
  const [finding,note]=useState(f.finding||''),[next,todo]=useState(f.next_check||row.next_check)
  const [proof,pick]=useState<Source|undefined>(f.proof||undefined),[filter,find]=useState('')
  const [url,paste]=useState(f.proof?.url||''),[label,rename]=useState(f.proof?.title||''),[locate,mark]=useState(f.proof?.locator||'')
  const [reason,why]=useState(''),[confirm,agree]=useState(false),[busy,wait]=useState(false),[error,fail]=useState('')
  const [mode,view]=useState(proof&&proof.kind!=='web'?'native':'url')
  const close=()=>d.modal(null)
  async function submit(e:FormEvent){
    e.preventDefault()
    if(!confirm||busy)return
    wait(true);fail('')
    try{
      const evidence=mode==='url'?identifyWebSource({kind:'web',title:label.trim(),url:url.trim(),period:f.period,unit:f.unit,locator:locate},[...projectWebSources(d.entries),...f.proof?[f.proof]:[]]):proof
      if(!evidence||!evidence.title.trim()||evidence.kind==='web'&&!validSourceUrl(evidence.url||''))throw Error(uiText("请提供可核对的披露来源。"))
      if(evidence.period&&evidence.period!==f.period||evidence.unit&&evidence.unit!==f.unit)throw Error(uiText("所选依据与预测的期间或单位不一致，请核实口径并选择匹配的来源。"))
      if(!day||day<=f.as_of||day>today())throw Error(uiText("披露日期应晚于预测截止日并且不晚于今天。"))
      if(!/^-?(0|[1-9]\d{0,23})(\.\d{1,14})?$/.test(actual))throw Error(uiText("实际值请填写不带分位符的十进制数字。"))
      if(!finding.trim()||prior&&!reason.trim())throw Error(uiText("请记录差异与更正原因。"))
      const review={...f,actual,released_on:day,proof:{...refOf(evidence),period:f.period,unit:f.unit,locator:locate},finding,next_check:next}
      const updated=await d.write({id:row.id,base:row.revision,confirm,action:'review',reason:prior?reason:'录入实际值并完成复盘',card:cardOf({...row,forecast:review,state:'checked'})})
      close();d.open(updated);d.notify(uiText("已保存复盘，原预测保持锁定"))
    }catch(e){fail((e as Error).message)}finally{wait(false)}
  }
  return <Modal title={prior?uiText("更正复盘"):uiText("录入实际值与复盘")} onClose={close} block={busy}>
    <form onSubmit={submit} className="adk-form">
      <div className="adk-form-body">
        <div className="adk-basis"><strong>{f.metric} · {f.period}</strong><p>{uiText("原预测") + " "}{formatNumber(f.expected)} {f.unit}{" " + uiText("· 信息截至") + " "}{f.as_of}</p>{f.basis}</div>
        <div className="adk-grid2">
          <Field label={uiText("实际值")} small={f.unit}><input className="adk-input" data-focus required value={actual} inputMode="decimal" onChange={e=>change(e.target.value)}/></Field>
          <Field label={uiText("披露日期")}><input type="date" className="adk-input" required max={today()} value={day} onChange={e=>setDay(e.target.value)}/></Field>
        </div>
        <Filter label={uiText("核对来源")} items={[['url',uiText("披露原文链接")],['native',uiText("从项目选择")]]} value={mode} onChange={v=>{view(v);pick(undefined)}}/>
        {mode==='url'?<><Field label={uiText("来源名称")}><input className="adk-input" required value={label} maxLength={180} onChange={e=>rename(e.target.value)}/></Field>
          <Field label={uiText("原文地址")}><input type="url" required className="adk-input" value={url} placeholder="https://" maxLength={2000} onChange={e=>paste(e.target.value)}/></Field></>:
          <div className="adk-picker"><SearchBox value={filter} onChange={find} label={uiText("筛选项目文件")}/>
            <div className="adk-options">{d.materials.filter(m=>m.kind==='document'&&includes(filter,m.title,m.tags,m.folder)).map(m=>
              <PickButton key={keyOf(m)} title={m.title} active={!!proof&&keyOf(proof)===keyOf(m)} onPick={()=>pick(m)} icon={sourceIcon[m.kind]} hint={'v'+m.sequence}/>)}</div></div>}
        <Field label={uiText("原文位置与口径")}><input className="adk-input" maxLength={600} required value={locate} placeholder={uiText("页码、表格、行名、计量单位及必要的换算")} onChange={e=>mark(e.target.value)}/></Field>
        <Field label={uiText("预期差的原因与判断变化")}><Note label={uiText("预期差的原因与判断变化")} value={finding} onChange={note} max={1800} rows={3}/></Field>
        <Field label={uiText("下一次要验证什么")}><Note value={next} label={uiText("下一次要验证什么")} onChange={todo} max={800} rows={2}/></Field>
        {prior&&<Field label={uiText("更正原因")}><input className="adk-input" maxLength={900} required value={reason} onChange={e=>why(e.target.value)}/></Field>}
        <label className="adk-check"><input type="checkbox" required checked={confirm} onChange={e=>agree(e.target.checked)}/>{uiText("已核对原始披露，实际值与预测的期间、单位及计算范围一致。")}</label>
      </div>
      <footer>{error&&<span role="alert">{error}</span>}<button type="button" className="adk-btn" disabled={busy} onClick={close}>{uiText("取消")}</button><button className="adk-btn adk-primary" type="submit" disabled={d.ro||busy}><FileCheck2/>{uiText("保存复盘")}</button></footer>
    </form>
  </Modal>
}
