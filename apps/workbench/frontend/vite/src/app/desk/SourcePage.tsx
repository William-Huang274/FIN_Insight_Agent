import { uiText } from '../../i18n/locale';
import {lazy,Suspense,useEffect,useMemo,useState} from 'react'
import {ArrowUpRight,Columns2,Link2,BookmarkPlus,Copy,FileSpreadsheet,Sparkles} from 'lucide-react'
import {assetRequest,type AssetVersion,type SourceCapture} from '../../api/assetWorkspace'
import {resolveRefs,type Ref,type Question,type Scenario} from '../../api/desk'
import {reviewScenario,scenarioWorkbook,type CashReview} from './cashScenario'
import ResearchMarkdown from '../ResearchMarkdown'
import {asText,readCsv} from './extract'
import {Empty,kindIcon,SourceButton,useDesk} from './workspace'
import {asSource,assetRef,editionUrl,fileKinds,dateLabel,keyOf,origins,positions,status,readEntry,refOf,roleNames,sourceNames,sourceUrl,textOf,titleFor,type FileData,type Source} from './records'
import type {TableSeed} from './EditorBridge'
import {Title,Panel,EntryRow} from './Overview'
import {imageData} from './PublishingContent'
import type {Figure} from './EditorBridge'

const Edition=lazy(()=>import('./Office').then(m=>({default:m.Edition})))
type Reading={capture?:SourceCapture;version:AssetVersion;text:string;truncated:boolean;needs_vision?:boolean}
type Preview={text:string;warning?:string;table?:TableSeed;file?:FileData;review?:CashReview;raw?:string}
function tableLink(p:string,s:Source){
  const path=sourceUrl(p,s)
  return {title:s.title,ref:[s.id,s.version,s.digest].filter(Boolean).join(' · '),period:s.period,unit:s.unit,
    url:path?new URL(path,location.origin).href:undefined}
}
function numberOrText(raw:string){
  if(!raw)return null
  if(/^-?(0|[1-9]\d*)(\.\d+)?$/.test(raw)&&raw.replace(/\D/g,'').length<=15)return Number(raw)
  return /^\s*[=+@-]/.test(raw)?"'"+raw:raw
}
function displaySummary(s:Source,raw:string,p:string):Preview{
  if(s.kind==='item')return {text:raw}
  const value=JSON.parse(raw)
  if(s.kind==='model'){
    const model=value as Scenario
    if(model.id!==s.id||model.revision!==Number(s.version))throw Error(uiText("模型与目标版本不一致。"))
    const review=reviewScenario(model,tableLink(p,s))
    return {text:review.text,table:review.grid,review,raw}
  }
  if(s.kind==='question'){
    const q=value as Question
    const text=[q.hypothesis,q.conditions?.length&&uiText("### 核实条件"),
      ...q.conditions.map(c=>'- '+c),q.review_on&&(uiText("复核日") + " ")+q.review_on,q.reason].filter(Boolean).join('\n\n')
    return {text:text||q.title,raw}
  }
  const fields:Array<{id:string;title:string;period:string;unit:string;value:string;reason:string;revision:number;kind:string;expression?:string}>=value.records||[]
  const text=fields.map(r=>[
    '### '+r.title+' · v'+r.revision,
    [r.kind==='assumption'?uiText("试算假设"):r.kind==='formula'?uiText("计算结果"):uiText("来源字段"),r.period,r.value+' '+r.unit].join('　'),
    r.expression&&(uiText("计算式") + " ")+r.expression,r.reason
  ].filter(Boolean).join('\n\n')).join('\n\n')
  return {text:[text,value.notice].filter(Boolean).join('\n\n'),raw}
}
async function load(p:string,s:Source):Promise<Preview>{
  if(s.kind==='document'||s.kind==='sec'){
    const value=await assetRequest<Reading>('asset-workspace/read','POST',assetRef(p,s))
    if(value.version.ref.digest!==s.digest||value.version.ref.version_id!==s.version)throw Error(uiText("资料版本与所选依据不符，请重新选择。"))
    const warning=value.truncated?uiText("这里只能读取部分原文，请前往项目资料下载完整文件。"):value.needs_vision?uiText("含图片或扫描页，当前文字未覆盖全部页面。"):''
    let table:TableSeed|undefined
    if(/\.csv$/i.test(s.title)&&!warning){
      const rows=readCsv(value.text)
      if(rows.length&&rows.some(r=>r.length>1))table={rows,title:s.title,sources:[tableLink(p,s)]}
    }
    const capture=value.capture||value.version.capture
    if(capture?.rows?.length){
      const rows:TableSeed['rows']=[['公司','科目','期间','数值','单位','披露日期','来源']]
      for(const r of capture.rows){
        if('selection_id' in r)rows.push([r.ticker,r.metric_id,r.period_end,numberOrText(r.value_decimal),r.unit,r.filed_at,r.citation_url])
        else rows.push([r.company_name,r.label,r.period_label,r.value!=null?numberOrText(r.value):r.text_value||null,r.unit,r.available_at,r.evidence_locator||r.id])
      }
      table={title:s.title,rows,sources:[tableLink(p,s)]}
    }
    return {text:value.text,warning,table}
  }
  if(s.kind==='entry'){
    if(!/^[1-9]\d{0,14}$/.test(s.version||''))throw Error(uiText("该引用缺少有效的固定版本。"))
    const file=await readEntry(p,s.id,Number(s.version))
    if(file.id!==s.id||String(file.revision)!==s.version)throw Error(uiText("返回的文件和固定版本不符。"))
    if(s.digest&&s.digest!==file.digest)throw Error(uiText("该版本与所选依据的校验值不一致。"))
    return {text:fileKinds.includes(file.kind)?'':await asText(file),file}
  }
  if(['model','question','field','item'].includes(s.kind)){
    const [r]=await resolveRefs(p,[{kind:s.kind as Ref['kind'],id:s.id,revision:Number(s.version)}])
    return displaySummary(s,r.text,p)
  }
  return {text:''}
}
export default function SourcePage({source:s}:{source:Source}){
  const d=useDesk(),m=d.materials.find(m=>keyOf(s)===keyOf(m))
  const [view,show]=useState<Preview>(),[error,fail]=useState(''),[attempt,retry]=useState(0)
  const [copying,wait]=useState(false),[details,more]=useState(false)
  const [copyLink,setCopyLink]=useState('')
  const url=sourceUrl(d.p,s)
  const source=view?.file?asSource(view.file):refOf(s)
  useEffect(()=>{
    let live=true
    queueMicrotask(()=>{
      if(!live)return
      fail('')
      show(undefined)
      void load(d.p,s).then(result=>{if(live)show(result)},e=>{if(live)fail(textOf(e))})
    })
    return ()=>{live=false}
  },[d.p,s.kind,s.id,s.version,attempt])
  const refs=d.entries.filter(r=>r.sources.some(v=>keyOf(v)===keyOf(s))||r.forecast?.proof&&keyOf(r.forecast.proof)===keyOf(s))
  const image=imageData((view?.file?.data.figure as Figure)?.png)
  async function copy(kind:'sheet'|'document'){
    if(!view||copying)return
    wait(true)
    try{
      const model=kind==='sheet'&&view.review
      const data=kind==='sheet'?(model?await scenarioWorkbook(model):{seed:view.table}):{markdown:view.text}
      d.show({kind,values:{title:(s.title+' · 工作副本').slice(0,180),sources:[source],
        brief:model?uiText("蓝底为原版基期与增速假设。调整后重新计算现金余量、覆盖率和相对基期变化。原模型保持不变。"):''},data})
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  const file=view?.file
  const native=file&&fileKinds.includes(file.kind)
  const current=file&&d.index.items.find(e=>e.id===file.id&&!e.archived)
  if(file&&native&&!details){
    const Glyph=kindIcon[file.kind]
    const address=new URL(editionUrl(d.p,file.id,file.revision),location.origin).href
    return <div className="adk-open adk-editor">
      <header className="adk-filebar">
        <Glyph className={'kind-'+file.kind}/>
        <h1 title={file.title}>{file.title}</h1>
        <span className="adk-tag">{uiText("只读 · v")}{file.revision}</span>
        <div className="adk-grow"/>
        <button type="button" className="adk-btn adk-border" onClick={async()=>{
          if(!view.text)try{show({...view,text:await asText(file)})}catch(e){d.notify(textOf(e))}
          more(true)
        }}>{uiText("内容与引用")}</button>
        <button type="button" className="adk-btn adk-border" onClick={async()=>{
          try{await navigator.clipboard.writeText(address);d.notify(uiText("已复制固定版本链接，需项目访问权限。"))}
          catch{setCopyLink(address)}
        }}><Link2/>{uiText("复制版本链接")}</button>
        {current&&<button type="button" className="adk-btn adk-primary" onClick={()=>d.compare(current,source)}>
          <Columns2/>{uiText("对照当前版")}</button>}
      </header>
      {copyLink&&<div className="adk-row"><input className="adk-input" aria-label={uiText("固定版本链接")} value={copyLink} readOnly
        onFocus={e=>e.currentTarget.select()}/><button className="adk-btn" onClick={()=>setCopyLink('')}>{uiText("收起")}</button></div>}
      <Suspense fallback={<Empty>{uiText("正在还原文件版式…")}</Empty>}><Edition file={file}/></Suspense>
    </div>
  }
  const web=s.kind==='web'
  const heading=sourceNames[s.kind]+(m?' · '+(roleNames[m.role]||m.role):'')
  return <div className="adk-page adk-source">
    <Title title={file?.title||s.title} crumb={file?heading+' · v'+file.revision+' · 只读':heading}>
      {current&&<button type="button" className="adk-btn adk-primary" onClick={()=>d.compare(current,source)}><Columns2/>{uiText("对照当前版")}</button>}
      {native&&<button className="adk-btn adk-primary" onClick={()=>more(false)}>{uiText("按原版式查阅")}</button>}{url&&<a className="adk-btn adk-border" href={url} target="_blank" rel="noreferrer">
      {s.kind==='thread'?uiText("打开原会话"):s.kind==='model'?uiText("打开原模型试算"):s.kind==='entry'?uiText("打开当前版"):web?uiText("前往发布方"):uiText("打开原件")}<ArrowUpRight/></a>}
    </Title>
    <div className="adk-dashboard">
      <div className="adk-stack">
        <div className="adk-row">
          {!d.ro&&<><button className="adk-btn adk-primary" onClick={()=>d.show({kind:'claim',values:{sources:[source]}})}><BookmarkPlus/>{uiText("记录判断")}</button>
          {view?.table&&<button className="adk-btn adk-border" disabled={copying} onClick={()=>void copy('sheet')}><FileSpreadsheet/>{s.kind==='model'?uiText("新建可重算的工作簿"):uiText("建立工作簿")}</button>}
          {view?.text&&!view.warning&&<button className="adk-btn adk-border" disabled={copying} onClick={()=>void copy('document')}><Copy/>{uiText("新建文稿副本")}</button>}</>}
          {view?.text&&<button className="adk-btn adk-border" onClick={()=>{
            const selection=window.getSelection()?.toString()
            d.ask(undefined,{label:titleFor(s),text:selection&&view.text.includes(selection)?selection:view.text})
          }}><Sparkles/>{uiText("就此提问")}</button>}
        </div>
        {error?<Empty action={<button className="adk-btn adk-border" onClick={()=>retry(attempt+1)}>{uiText("重新核对")}</button>}>{error}</Empty>:!view?<Empty>{uiText("正在读取固定版本…")}</Empty>:
          <article className="adk-paper">
            {file&&<p className="adk-subtle">{[file.category,file.kind==='claim'&&positions[file.position],status[file.state],origins[file.origin],dateLabel(file.updated_at,true)].filter(Boolean).join(' · ')}</p>}
            {file?.reason&&<p><b>{uiText("本版说明")}</b>　{file.reason}</p>}
            {web&&<>
              <h2>{s.period||uiText("未记录期间")}{url&&' · '+new URL(url).hostname}</h2>
              <p className="adk-subtle">{uiText("这里保存了网址和使用说明。网页可能更新，引用前请对照发布方的原文。")}</p>
            </>}
            {view.warning&&<div className="adk-warning">{view.warning}</div>}
            {image&&<img src={image} alt={s.title}/>}
            {view.review&&<><h2>{view.review.summary}</h2><p className="adk-subtle">{view.review.note}</p></>}
            {view.table&&<div className="adk-minitable"><table><tbody>{view.table.rows.slice(0,100).map((line,i)=><tr key={i}>{line.map((v,j)=><td key={j}>{v??'—'}</td>)}</tr>)}</tbody></table>
              {view.table.rows.length>100&&<small>{uiText("显示前 100 行 · 共") + " "}{view.table.rows.length}{" " + uiText("行")}</small>}</div>}
            {view.review?<ResearchMarkdown>{view.review.details}</ResearchMarkdown>:view.text&&!view.table?<ResearchMarkdown>{view.text}</ResearchMarkdown>:
              !view.table&&!image&&<p>{m?.preview||s.locator||(web?uiText("未填写使用说明。"):uiText("可在原件中核对这项依据。"))}</p>}
            {view.raw&&<details className="adk-raw"><summary>{uiText("核对原始记录与来源标识")}</summary><pre>{JSON.stringify(JSON.parse(view.raw),null,2)}</pre></details>}
          </article>}
      </div>
      <aside className="adk-stack">
        <Panel title={uiText("资料信息")}><dl className="adk-meta">
          {([['资料类型',heading],['期间',s.period],['单位',s.unit],['版本',s.version],web?['网页地址',url]:['来源标识',s.id],['定位',!web&&s.locator],['校验值',source.digest],
            ['目录更新',m&&dateLabel(m.updated_at,true)]] as const).filter(([,v])=>v).map(([name,v])=><div key={name}><dt>{name}</dt><dd>{v}</dd></div>)}
        </dl></Panel>
        <Panel title={web?uiText("引用此网页"):uiText("引用此版")} count={refs.length}>{refs.map(e=><EntryRow key={e.id} e={e}/>)}{!refs.length&&<small>{uiText("尚无直接引用。")}</small>}</Panel>
        {!!view?.file?.sources.length&&<Panel title={uiText("当时的依据")}>{view.file.sources.map(r=><SourceButton key={keyOf(r)} s={r}/>)}</Panel>}
      </aside>
    </div>
  </div>
}
