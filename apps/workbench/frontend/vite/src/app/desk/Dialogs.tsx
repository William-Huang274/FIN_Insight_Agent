import { uiText } from '../../i18n/locale';
import {useEffect,useMemo,useState,type FormEvent} from 'react'
import {Archive,ArrowRight,ArrowUpRight,Check,FileClock,History,Layers3,Link2,LockKeyhole,PanelTop,Plus,Search,Sparkles} from 'lucide-react'
import {diffLines} from 'diff'
import {asSource,cardOf,dateLabel,history,includes,inProject,keyOf,matchesSource,origins,positions,projectWebSources,readEntry,roleNames,share,sourceNames,sourceHint,status,tagsOf,textOf,types,type Entry,type FileData,type Kind,type Option,type Source} from './records'
import {asText} from './extract'
import {matches,subjectEvidence} from './organization'
import {EntryRow,MaterialRow,Panel,Status} from './Overview'
import {Field,Filter,kindIcon,labels,Modal,Note,SearchBox,sourceIcon,SourceButton,useDesk,type ModalState} from './workspace'
import {RecordForm,ReviewForecast} from './RecordForm'

function SubjectSources({row}:{row:Entry}){
  const d=useDesk(),[q,search]=useState(''),[group,choose]=useState('all'),[limit,more]=useState(30)
  const entry=d.index.items.find(e=>e.id===row.id&&e.kind==='subject')
  const evidence=useMemo(()=>{
    if(!entry)return []
    const {fixed,related}=subjectEvidence(entry,matches(entry,d.materials,d.prefs))
    return [
      ...fixed.map(s=>({s,fixed:true,hint:s.locator||s.url||s.unit||'',keywords:''})),
      ...related.map(s=>({s,fixed:false,hint:[roleNames[s.role],s.folder].filter(Boolean).join(' · ')||s.preview,keywords:tagsOf(s)})),
    ]
  },[entry,d.materials,d.prefs])
  const list=evidence.filter(({s,hint,keywords})=>matchesSource(q,s)||includes(q,hint,keywords))
  const n=list.filter(x=>x.fixed).length
  const results=list.filter(x=>group==='all'||x.fixed===(group==='fixed'))
  const close=()=>d.modal(null)
  const pick=(s:Source)=>{close();d.source(s)}
  return <Modal title={row.title+(" " + uiText("· 研究资料"))} onClose={close}>
    <div className="adk-form-body">
      <label className="adk-search"><Search/><input data-focus type="search" aria-label={uiText("搜索对象资料")} placeholder={uiText("查找标题、期间、出处或用途")} value={q} onChange={e=>{search(e.currentTarget.value);more(30)}}/></label>
      <Filter label={uiText("资料范围")} items={[['all',uiText("全部"),list.length],['fixed',uiText("固定依据"),n],['related',uiText("相关项目资料"),list.length-n]]} value={group} onChange={v=>{choose(v);more(30)}}/>
      {!d.sourcesReady&&<small role="status">{d.problem?uiText("项目目录未读全，仅列出已经取得的资料。"):uiText("正在读取项目资料…")}</small>}
      <div className="adk-tree">{results.slice(0,limit).map(({s,fixed,hint})=>{
        const Glyph=sourceIcon[s.kind]
        return <button key={keyOf(s)} type="button" className="adk-line" title={[s.title,hint,s.url].filter(Boolean).join(' · ')} onClick={()=>pick(s)}>
          <Glyph/><span className="adk-maintext"><span className="adk-label">{s.title}</span>
            <small>{[fixed?'固定依据':'相关资料',sourceHint(s),hint].filter(Boolean).join(' · ')}</small>
          </span><ArrowUpRight/>
        </button>
      })}
      {!results.length&&d.sourcesReady&&<p>{!entry?uiText("这个对象已不在当前项目中。"):q||group!=='all'?uiText("没有匹配项，试试其他关键词或范围。"):uiText("尚无资料，可以在研究对象页添加依据。")}</p>}
      {results.length>limit&&<button className="adk-btn adk-border" type="button" onClick={()=>more(limit+30)}>{uiText("显示更多（剩") + " "}{results.length-limit}）</button>}
      </div>
    </div>
    {entry&&<footer><button className="adk-btn adk-border" onClick={()=>{close();d.open(entry)}}>{uiText("打开研究对象")}<ArrowRight/></button></footer>}
  </Modal>
}

function Find(){
  const d=useDesk()
  const [q,search]=useState(''),[group,choose]=useState(''),[limit,more]=useState(30)
  const web=useMemo(()=>projectWebSources(d.entries),[d.entries])
  const list=useMemo(()=>[
    ...d.entries.filter(e=>includes(q,tagsOf(e),types[e.kind],e.category,e.next_check)).map(row=>({row,kind:'entry',title:row.title,group:types[row.kind],id:row.id,icon:kindIcon[row.kind],click:()=>d.open(row)})),
    ...web.filter(s=>matchesSource(q,s)).map(row=>({kind:'source',title:row.title,group:sourceHint(row),id:keyOf(row),icon:sourceIcon[row.kind],click:()=>d.source(row)})),
    ...d.materials.filter(m=>includes(q,tagsOf(m),m.folder,sourceNames[m.kind])).map(row=>({kind:'source',title:row.title,group:sourceNames[row.kind],id:keyOf(row),icon:sourceIcon[row.kind],click:()=>d.source(row)})),
    ...Object.entries(labels).filter(([,v])=>includes(q,v[0])).map(([key,[title,icon]])=>({kind:'tool',title,group:'功能',id:key,icon,click:()=>d.go(key)})),
  ],[d.entries,d.materials,web,q])
  const rows=list.filter(x=>!group||x.kind===group)
  function pick(r:typeof list[number]){d.modal(null);r.click()}
  return <Modal title={uiText("查找项目内容")} onClose={()=>d.modal(null)}>
    <form className="adk-form" onSubmit={e=>{e.preventDefault();if(rows[0])pick(rows[0])}}>
      <div className="adk-form-body">
        <label className="adk-search"><Search/><input type="search" value={q} onChange={e=>{search(e.currentTarget.value);more(30)}} data-focus placeholder={uiText("按标题、摘要、标签或工具名称查找")}/></label>
        <Filter label={uiText("查找范围")} items={[['',uiText("全部"),list.length],['entry',uiText("工作区")],['source',uiText("原件与会话")],['tool',uiText("功能")]]} value={group} onChange={choose}/>
        <div className="adk-tree">{rows.slice(0,limit).map(r=><button type="button" key={r.id} className="adk-line" onClick={()=>pick(r)}>
          <r.icon/><span className="adk-ellipsis">{r.title}</span><small>{r.group}</small><ArrowUpRight/>
        </button>)}{!rows.length&&<p>{uiText("没有匹配项，试试简称或切换范围。")}</p>}
        {rows.length>limit&&<button className="adk-btn adk-border" type="button" onClick={()=>more(limit+40)}>{uiText("显示更多")}</button>}</div>
      </div>
    </form>
  </Modal>
}
const prefs=[
  ['auto',uiText("自动关联相关资料"),uiText("按名称、别名和标签匹配，手动指定的关联始终保留。")],
  ['suggestions',uiText("建议新增研究对象"),uiText("从项目资料提取候选公司、行业与技术，放入待整理列表。")],
  ['conversations',uiText("纳入个人项目会话"),uiText("整理建议会参考会话标题与问题。停用后仍保留原会话。")],
] as const
function Preferences(){
  const d=useDesk(),[value,change]=useState(d.prefs),[busy,wait]=useState(false)
  return <Modal title={uiText("项目整理偏好")} onClose={()=>d.modal(null)} block={busy}>
    <form className="adk-form" onSubmit={async e=>{e.preventDefault();wait(true);await d.configure(value);wait(false);d.modal(null)}}>
      <div className="adk-form-body">
        {prefs.map(([key,title,description])=><label key={key} className="adk-checkbox">
          <input disabled={d.ro} type="checkbox" checked={value[key]} onChange={e=>change({...value,[key]:e.target.checked})}/>
          <span><b>{title}</b><small>{description}</small></span></label>)}
        {(value.hidden.length+value.excluded.length>0)&&<button type="button" className="adk-btn adk-border" disabled={d.ro} onClick={()=>change({...value,hidden:[],excluded:[]})}>{uiText("恢复已忽略的") + " "}{value.hidden.length+value.excluded.length}{" " + uiText("项匹配")}</button>}
        <p>{uiText("这些偏好只影响本项目的整理建议。单份成果可在“AI 复用”中管理摘要与版本。已有片段的回忆权限仍在研究记忆中管理。")}</p>
      </div>
      <footer><button type="button" className="adk-btn" onClick={()=>{d.modal(null);d.go('memory')}}>{uiText("研究记忆")}<ArrowUpRight/></button>
        {!d.ro&&<button disabled={busy} className="adk-btn adk-primary">{uiText("保存偏好")}</button>}</footer>
    </form>
  </Modal>
}
function New(){
  const d=useDesk()
  const items:Kind[]=['work','subject','claim','forecast','document','sheet','deck','folder']
  return <Modal title={uiText("新建")} onClose={()=>d.modal(null)}><div className="adk-create">
    {items.map(kind=>{
      const Glyph=kindIcon[kind]
      return <button type="button" className="adk-line" key={kind} onClick={()=>d.show({kind})}><Glyph className={'kind-'+kind}/>{types[kind]}<ArrowRight/></button>
    })}
    <button type="button" className="adk-line" onClick={()=>{d.modal(null);d.go('templates')}}><PanelTop/>{uiText("从模板创建")}</button>
    <button type="button" className="adk-line" onClick={()=>{d.modal(null);d.go('database')}}><Layers3/>{uiText("从实体数据建表")}</button>
  </div></Modal>
}
function About({row:r}:{row:Entry}){
  const d=useDesk(),linked=d.index.items.filter(x=>r.links.includes(x.id))
  const used=d.index.items.filter(x=>x.links.includes(r.id)||x.sources.some(s=>s.kind==='entry'&&s.id===r.id))
  const proof=r.forecast?.proof
  const sources=[...r.sources,...proof?[proof]:[]]
  const compared=sources.some((s,i)=>s.kind==='entry'&&sources.some((t,j)=>j<i&&t.kind==='entry'&&s.id===t.id&&s.version!==t.version))
  const close=()=>d.modal(null)
  return <Modal title={uiText("来源与关联")} onClose={close}><div className="adk-form-body">
    <h2>{r.title}</h2><div className="adk-row"><Status e={r}/><span>{origins[r.origin]} · v{r.revision} · {dateLabel(r.updated_at,true)}</span></div>
    {r.brief&&<p>{r.brief}</p>}
    <div className="adk-stack">
      {!!sources.length&&<Panel title={uiText("固定依据")} count={sources.length}>
        {compared&&<p className="adk-subtle">{uiText("保留了同一来源的多个版本。可按版本分别查阅，插入的图表和数据仍以正文标注为准。")}</p>}
        {sources.map((s,i)=><div key={i} onClick={close}><SourceButton s={s}/></div>)}</Panel>}
      {!!linked.length&&<Panel title={uiText("属于")} count={linked.length}>{linked.map(e=><div onClick={close} key={e.id}><EntryRow e={e}/></div>)}</Panel>}
      {!!used.length&&<Panel title={uiText("哪些研究关联了它")} count={used.length}>{used.map(e=><div onClick={close} key={e.id}><EntryRow e={e}/></div>)}</Panel>}
      {!(sources.length+linked.length+used.length)&&<p>{uiText("尚未关联资料。可以添加研究对象、工作任务或锁定版本的原始依据。")}</p>}
    </div>
    {!d.ro&&!r.archived&&<button className="adk-btn adk-primary" onClick={()=>d.modal({mode:'edit',row:r})}><Link2/>{uiText("编辑关联")}</button>}
  </div></Modal>
}
export function TextDiff({before,after}:{before:string;after:string}){
  const parts=useMemo(()=>before.length+after.length<90000?diffLines(before,after,{maxEditLength:1600,timeout:100}):null,[before,after])
  if(before===after)return <p>{uiText("正文文字相同。格式、图片、图表或文件信息仍可能发生变化。")}</p>
  return parts?<pre className="adk-diff">{parts.map((part,i)=>part.added?<ins key={i}>{part.value}</ins>:part.removed?<del key={i}>{part.value}</del>:<span key={i}>{part.value}</span>)}</pre>:
    <div className="adk-columns"><pre className="adk-diff">{before}</pre><pre className="adk-diff">{after}</pre></div>
}
function Revisions({row}:{row:Entry}){
  const d=useDesk(),latest=d.index.items.find(e=>e.id===row.id)||row
  const [rows,set]=useState<Entry[]>([]),[before,next]=useState<number|null>(null),[busy,wait]=useState(false),[problem,fail]=useState('')
  const [detail,inspect]=useState<{file:FileData;old:string;now:string}>(),[reason,why]=useState('')
  const load=async(n?:number)=>{
    wait(true);fail('')
    try{
      const value=await history(d.p,row.id,n)
      set(items=>n?[...items,...value.items]:value.items);next(value.before)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  useEffect(()=>{let live=true;queueMicrotask(()=>{if(live)void load()});return ()=>{live=false}},[row.id])
  const close=()=>d.modal(null)
  async function compare(e:Entry){
    wait(true);fail('');why('')
    try{
      const cached=d.pool.cached(row.id)
      const [old,now]=await Promise.all([readEntry(d.p,row.id,e.revision),(!cached?.dirty&&cached?.file?.revision===latest.revision)?cached.file:readEntry(d.p,row.id,latest.revision)])
      const text=async(f:FileData)=>[f.title,f.category,status[f.state],f.kind==='claim'&&positions[f.position],
        f.reason&&(uiText("本版说明") + " ")+f.reason,await asText(f),...f.sources.map(s=>[s.title,s.version,s.period,s.unit,s.locator,s.url].filter(Boolean).join(' · '))
      ].filter(Boolean).join('\n')
      inspect({file:old,old:await text(old),now:await text(now)})
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  const restore=async()=>{
    if(!detail||!reason.trim())return
    wait(true);fail('')
    try{
      const old=detail.file
      await d.write({id:row.id,base:latest.revision,card:cardOf({...old,archived:latest.archived,starred:latest.starred}),
        data:old.data,action:'restore',confirm:true,reason:('恢复自 v'+old.revision+' · '+reason).slice(0,900)})
      d.notify(uiText("已另存为新版本，原版本可追溯"));close()
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  return <Modal title={row.title+(" " + uiText("· 版本历史"))} onClose={close} wide block={busy}>
    <div className="adk-form-body">
      <div className="adk-revisions">
        <div>{rows.map(e=><button key={e.revision} className="adk-line" disabled={busy} aria-pressed={detail?.file.revision===e.revision} onClick={()=>void compare(e)}>
          <History/><span className="adk-maintext"><b>v{e.revision} · {dateLabel(e.updated_at,true)}</b><small>{e.reason||({edit:'正文修订',save:'创建',organize:'信息整理',review:'复核',restore:'恢复',assistant:'AI 修订'} as Record<string,string>)[e.action]}</small></span>
        </button>)}{before!=null&&<button className="adk-btn adk-border" disabled={busy} onClick={()=>void load(before)}>{uiText("更早版本")}</button>}</div>
        <div className="adk-revision">
          {detail?<><h3>v{detail.file.revision}{" " + uiText("与 v")}{latest.revision}{" " + uiText("的文字差异")}</h3>
            <small>{uiText("红色为旧版，绿色为当前版。图像、样式和公式请核对对应原件。")}</small>
            <TextDiff before={detail.old} after={detail.now}/>
            <button className="adk-btn adk-border" onClick={()=>{close();d.source(asSource(detail.file))}}>{uiText("单独查阅此版")}<ArrowUpRight/></button>
            {detail.file.revision!==latest.revision&&!d.ro&&!latest.archived&&row.kind!=='forecast'&&<>
              <Field label={uiText("恢复理由")}><Note label={uiText("恢复理由")} rows={2} value={reason} onChange={why} max={820}/></Field>
              <button type="button" disabled={!reason.trim()||busy} className="adk-btn adk-primary" onClick={()=>void restore()}>{uiText("确认恢复 v")}{detail.file.revision}{uiText("，另存为 v")}{latest.revision+1}</button>
            </>}
          </>:<p>{busy?uiText("正在读取…"):uiText("选择左侧版本，核对与当前版本的差异。")}</p>}
        </div>
      </div>
      {problem&&<div role="alert" className="adk-problem">{problem}</div>}
    </div>
  </Modal>
}
function Publish({row:r}:{row:Entry}){
  const d=useDesk(),prev=d.index.shared[r.id]
  const [title,rename]=useState(r.title.slice(0,135)),[body,edit]=useState(r.brief)
  const [error,fail]=useState(''),[checked,check]=useState(false),[busy,wait]=useState(false)
  const close=()=>d.modal(null)
  const copy=async()=>{
    wait(true);fail('')
    try{
      const file=await readEntry(d.p,r.id,r.revision),text=await asText(file)
      if(text.length>14000)throw Error(uiText("正文超过 14,000 字。请手动选取可独立理解的摘要，保留日期、口径与分歧。"))
      edit(text);check(false)
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  const update=async(stop=false)=>{
    wait(true);fail('')
    try{
      if(!stop&&!checked)throw Error(uiText("请确认开放的内容。"))
      const result=await share(d.p,r.id,{revision:r.revision,previous:prev?.revision||0,confirm:true,...stop?{stop}:{text:body,title}})
      d.published(r.id,result);close()
      d.notify(stop?'已停止复用，已保存的研究版本仍保留':'已加入项目资料，后续会话可以按问题查找此摘要。')
    }catch(e){fail(textOf(e))}finally{wait(false)}
  }
  return <Modal title={uiText("AI 复用范围")} onClose={close} block={busy}>
    <form className="adk-form" onSubmit={e=>{e.preventDefault();void update()}}>
      <div className="adk-form-body">
        <div className="adk-info"><Sparkles/><div><b>{prev?.active?uiText("已开放 v")+prev.version+' · '+prev.title:uiText("未开放此文件")}</b>
          <p>{uiText("本项目助手可查找你确认的固定摘要。后续修改正文不会自动替换它。复用会标明来源、采用状态与版本。")}</p></div></div>
        {!r.archived&&<>
          <Field label={uiText("摘要标题")}><input className="adk-input" required value={title} maxLength={135} onChange={e=>{rename(e.target.value);check(false)}}/></Field>
          <div className="adk-row"><b>{uiText("准备开放的摘要 · v")}{r.revision}</b><div className="adk-grow"/><button type="button" disabled={busy} className="adk-btn adk-border" onClick={()=>void copy()}>{uiText("从当前版提取文字")}</button></div>
          <Note label={uiText("准备开放的摘要")} rows={8} value={body} max={14000} onChange={v=>{edit(v);check(false)}}/>
          <label className="adk-checkbox"><input type="checkbox" checked={checked} onChange={e=>check(e.target.checked)}/>{uiText("我已核对，允许项目会话查找并读取以上内容")}</label>
        </>}
        {error&&<div role="alert" className="adk-problem">{error}</div>}
      </div>
      <footer>
        {prev?.active&&<button type="button" disabled={busy} className="adk-btn adk-border" onClick={()=>void update(true)}>{uiText("停止复用")}</button>}
        {!r.archived&&<button className="adk-btn adk-primary" disabled={busy||!body.trim()||!title.trim()||!checked}>{prev?.active?uiText("更新开放摘要"):uiText("允许复用")}</button>}
      </footer>
    </form>
  </Modal>
}
export default function Dialogs({state:s}:{state:ModalState}){
  switch(s.mode){
    case 'new':return <RecordForm start={s.start}/>
    case 'edit':return <RecordForm row={s.row}/>
    case 'subjectSources':return <SubjectSources row={s.row}/>
    case 'about':return <About row={s.row}/>
    case 'review':return <ReviewForecast row={s.row}/>
    case 'versions':return <Revisions row={s.row}/>
    case 'publish':return <Publish row={s.row}/>
    case 'preferences':return <Preferences/>
    case 'create':return <New/>
    case 'find':return <Find/>
    default:return null
  }
}
