import { uiText } from '../../i18n/locale';
import {lazy,Suspense,useState} from 'react'
import {ArrowUpRight,ChartNoAxesCombined,Database,FileSpreadsheet,FolderPlus,History,Plus,Search,SlidersHorizontal,Target,Workflow} from 'lucide-react'
import {dateLabel,readEntry,status,type Entry,type Material} from './records'
import {useDesk} from './workspace'
import './model-studio.css'

const ModelTrials=lazy(()=>import('./ModelTrials'))
const reports=['现金预测复盘','年度资金复核','披露复核','跨公司模型回测','历史模型','跨期复盘']
const kinds=[uiText("全部"),uiText("工作簿"),uiText("假设模型"),uiText("预测"),uiText("复核报告"),uiText("研究稿")]
const marks=[Workflow,FileSpreadsheet,SlidersHorizontal,Target,ChartNoAxesCombined,Workflow]
const paths=[['cash',uiText("扩建现金预测")],['budget',uiText("年度资金复核")],['update',uiText("新披露复核")],['periods',uiText("跨期复盘")],['history-model',uiText("历史模型验证")]]
type Row={e?:Entry;m?:Material;kind:number;title:string;desc:string;at:string;version:string}
export default function ModelStudio({review=false}:{review?:boolean}){
  const d=useDesk()
  const [filter,set]=useState(0),[query,search]=useState(''),[folder,pick]=useState(''),[busy,wait]=useState(false)
  if(review)return <Suspense fallback={<p>{uiText("正在打开模型复验…")}</p>}><ModelTrials close={()=>d.go('models')}/></Suspense>
  const count=d.entries.filter(e=>e.kind==='sheet'&&e.category==='模型候选'&&e.sources.some(s=>s.kind==='entry'&&s.version&&s.digest&&e.links.includes(s.id))).length
  const dirs=d.entries.filter(e=>e.kind==='folder'),locked=d.ro||d.locked||busy
  const rows:Row[]=[]
  for(const e of d.entries){
    const kind=e.kind==='sheet'?1:e.kind==='forecast'?3:e.kind==='document'&&e.category==='深度研究'?5:e.kind==='document'&&(reports.includes(e.category)||/模型|回测|试算|预测|资金复核|情景/.test(e.category))?4:0
    if(!kind)continue
    const f=e.forecast
    rows.push({e,kind,title:e.title,version:String(e.revision),at:e.updated_at,desc:f?[e.origin==='replay'?'历史回放':'预测记录',f.period,f.metric,'预测 '+f.expected,f.actual!=null?'实际 '+f.actual:'待披露',f.unit].join(' · '):[e.category,e.brief||e.tags.join(' / ')].filter(Boolean).join(' · ')})
  }
  for(const m of d.materials)if(m.kind==='model')rows.push({m,kind:2,title:m.title,version:m.version||'',at:m.updated_at,desc:[m.period,m.unit,m.preview].filter(Boolean).join(' · ')})
  const filtered=rows.filter(r=>(!folder||r.e?.links.includes(folder)||dirs.find(e=>e.id===folder)?.links.includes(r.e?.id||''))&&
    [r.title,r.desc,...(r.e?.tags||[])].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  const list=filtered.filter(r=>!filter||r.kind===filter).sort((a,b)=>b.at.localeCompare(a.at))
  const create=async(e?:Entry)=>{
    wait(true)
    try{
      const {capacity,convertReport}=await import('./modelBooks')
      const file=e?await readEntry(d.p,e.id,1):undefined
      if(file&&(file.id!==e?.id||file.category!==e.category))throw Error(uiText("报告与所选版本不符。"))
      const draft=file?await convertReport(d.p,file):capacity()
      if(folder)draft.values={...draft.values,links:[...draft.values?.links||[],folder]}
      await d.create(draft)
    }catch(err){d.notify(err instanceof Error?err.message:'创建失败，请核对模型原件。')}finally{wait(false)}
  }
  return <div className="adk-page ms-page">
    <header><h1>{uiText("模型库")}</h1><div className="ms-actions">
      <button className="adk-btn adk-border" onClick={()=>d.go('models','trials')}><ChartNoAxesCombined/>{uiText("模型复验")}{count?' · '+count:''}</button>
      <button className="adk-btn adk-border" onClick={()=>d.go('database')}><Database/>{uiText("实体数据")}</button>
      <button className="adk-btn adk-border" disabled={locked} onClick={()=>create()}><Workflow/>{uiText("算力模型示例")}</button>
      <button className="adk-btn adk-primary" disabled={locked} onClick={()=>d.show({kind:'sheet',values:{links:folder?[folder]:[]}})}><Plus/>{uiText("新建工作簿")}</button>
    </div></header>
    <div className="ms-grid"><aside>
      <strong>{uiText("建模与试算")}</strong>
      <button onClick={()=>d.go('scenarios')}><SlidersHorizontal/>{uiText("假设与试算")}<ArrowUpRight/></button>
      <button onClick={()=>d.go('ongoing')}><Target/>{uiText("持续跟踪")}<ArrowUpRight/></button>
      <strong>{uiText("预测与验证")}</strong>
      {paths.map(([id,t])=><button key={id} onClick={()=>d.go('track',id)}><ChartNoAxesCombined/>{t}<ArrowUpRight/></button>)}
      <div className="ms-note"><b>{uiText("第一次建模")}</b><p>{uiText("新建工作簿后，从「项目数据」取数或通过 Excel 导入。选中输入格做敏感性分析，在「模型检验」对照预测与实际。")}</p><small>{uiText("算力示例含八季模拟数据，创建后可编辑。")}</small></div>
    </aside><section>
      <div className="ms-filters"><label><Search/><input placeholder={uiText("搜索模型、指标或标签")} value={query} onChange={e=>search(e.target.value)}/></label>
        <select aria-label={uiText("按文件夹筛选模型")} value={folder} onChange={e=>pick(e.target.value)}><option value="">{uiText("全部文件夹")}</option>{dirs.map(e=><option key={e.id} value={e.id}>{e.title}</option>)}</select>
        <button className="adk-btn adk-icon" disabled={locked} title={uiText("新建文件夹")} onClick={()=>d.show({kind:'folder'})}><FolderPlus/></button>
      </div>
      <nav>{kinds.map((k,i)=><button key={i} aria-pressed={filter===i} onClick={()=>set(i)}>{k}<small>{filtered.filter(r=>!i||r.kind===i).length}</small></button>)}</nav>
      {!list.length&&<p className="ms-empty">{d.pending?uiText("正在读取项目模型…"):query||folder?uiText("没有匹配的模型，请调整筛选。"):uiText("此分类暂无记录。可以新建工作簿，也可以从项目的假设与试算开始。")}</p>}
      {list.map(({e,m,kind,title,desc,at,version})=>{
        const Icon=marks[kind]
        return <div className="ms-row" key={e?.id||'model/'+m!.id}>
          <button className="ms-open" onClick={()=>e?d.open(e):d.source(m!)}><span data-kind={kind}><Icon/></span>
            <div><b>{title}</b><small title={desc}>{desc||kinds[kind]}</small></div></button>
          <div className="ms-meta"><span>{e?status[e.state]:kinds[kind]} · v{version}</span><small>{dateLabel(at)}</small></div>
          <div className="ms-actions">
            {e?.kind==='document'&&['跨公司模型回测','年度资金复核','现金预测复盘'].includes(e.category)&&<button className="adk-btn adk-border" disabled={locked} title={uiText("按初版记录创建独立副本")} onClick={()=>create(e)}>{uiText("转为工作簿")}</button>}
            {e?.forecast&&<button className="adk-btn" onClick={()=>d.go('track',e.id)}>{uiText("跨期复盘")}</button>}
            {e&&<button className="adk-btn adk-icon" title={uiText("版本历史")} onClick={()=>d.modal({mode:'versions',row:e})}><History/></button>}
            {e&&!d.ro&&<button className="adk-btn" disabled={locked} onClick={()=>d.modal({mode:'edit',row:e})}>{uiText("整理")}</button>}
            {m&&<button className="adk-btn" onClick={()=>d.source(m)}>{uiText("查看试算")}</button>}
          </div>
        </div>
      })}
    </section></div>
  </div>
}
