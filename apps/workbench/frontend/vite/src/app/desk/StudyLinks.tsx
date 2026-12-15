import { uiText } from '../../i18n/locale';
import {useMemo,useState} from 'react'
import {ArrowDown,ArrowUp,X} from 'lucide-react'
import {connected,type Block} from './organization'
import {WebSourceField} from './WebSourceField'
import {arrange} from './studyOutline'
import {includes,keyOf,matchesSource,projectWebSources,refOf,sourceHint,types,type Entry,type Source} from './records'
import {Empty,Filter,kindIcon,Modal,PickButton,SearchBox,sourceIcon,useDesk} from './workspace'

// An embedded workbook follows the saved head. An original is explicitly
// pinned by version. No permission or reuse setting is changed here.
type Props={item:Entry;block:Block;save:(ids:string[],keys:string[],refs:Source[])=>void;close:()=>void}
export function StudyLinks({item,block,save,close}:Props){
  const d=useDesk()
  const [value,set]=useState(block.links),[keys,choose]=useState(block.sources||[])
  const [scope,select]=useState('all'),[filter,search]=useState(''),[limit,more]=useState(50)
  const [added,keep]=useState<Source[]>([]),[editing,setEditing]=useState(false)
  const lookup=useMemo(()=>new Map(d.entries.map(r=>[r.id,r])),[d.entries])
  const list=useMemo(()=>d.entries.filter(r=>r.id!==item.id&&!['folder','settings'].includes(r.kind))
    .sort((a,b)=>Number(connected(b,item))-Number(connected(a,item))),[d.entries,item])
  const web=useMemo(()=>projectWebSources(d.entries),[d.entries])
  const fixed=useMemo(()=>{
    const map=new Map<string,Source>()
    for(const s of [...item.sources,...added,...web,...d.materials]){
      if(s.kind!=='entry'&&!map.has(keyOf(s)))map.set(keyOf(s),s)
    }
    return map
  },[web,d.materials,item.sources,added])
  const pool=list.filter(r=>includes(filter,r.title,r.category,r.tags,types[r.kind])&&(
    scope==='all'||(scope==='metrics'&&['sheet','figure'].includes(r.kind))||
    (scope==='reason'&&['claim','work','forecast'].includes(r.kind))||
    (scope==='files'&&['document','deck','subject'].includes(r.kind))))
  const docs=scope==='source'?[...fixed].filter(([,s])=>matchesSource(filter,s)):[]
  const total=scope==='source'?docs.length:pool.length
  const sources=keys.flatMap(k=>fixed.get(k)?[refOf(fixed.get(k)!)]:[])
  const full=new Set([...item.links,...value]).size>160||new Set([...item.sources.map(keyOf),...keys]).size>160
  return <Modal title={uiText("选择展示内容")} onClose={close} wide>
    <div className="adk-form">
      <div className="adk-form-body">
        <Filter label={uiText("组件类型")} value={scope} onChange={k=>{select(k);more(50)}} items={[
          ['all',uiText("工作台")],['metrics',uiText("图表和表格")],['reason',uiText("判断、预测和工作")],['files',uiText("文稿和对象")],['source',uiText("原始资料")],['web',uiText("添加网页")],
        ]}/>
        {scope!=='web'&&<SearchBox label={scope==='source'?uiText("查找资料、出处、日期或网址"):uiText("查找成果、预测、判断或工作")} value={filter} onChange={k=>{search(k);more(50)}}/>}
        <div className="adk-link-options">
          <div>
            <div hidden={scope!=='web'}>
              <WebSourceField chapter existing={sources} known={[...fixed.values()]} editing={setEditing} add={ref=>{
                if(!fixed.has(keyOf(ref)))keep([...added,ref])
                choose([...new Set([...keys,keyOf(ref)])])
              }}/>
            </div>
            {pool.slice(0,limit).map(r=><PickButton key={r.id} icon={kindIcon[r.kind]} title={r.title}
              active={value.includes(r.id)} hint={types[r.kind]+' · v'+r.revision}
              onPick={()=>set(value.includes(r.id)?value.filter(k=>k!==r.id):[...value,r.id])}/>)}
            {docs.slice(0,limit).map(([k,s])=><PickButton key={k} icon={sourceIcon[s.kind]} title={s.title}
              active={keys.includes(k)} hint={sourceHint(s)}
              onPick={()=>choose(keys.includes(k)?keys.filter(v=>v!==k):[...keys,k])}/>)}
            {scope!=='web'&&!total&&<Empty>{uiText("没有找到匹配内容")}</Empty>}
            {total>limit&&<button className="adk-btn adk-more" onClick={()=>more(limit+50)}>{uiText("更多（剩") + " "}{total-limit}）</button>}
          </div>
          <div className="adk-chosen">
            <strong>{uiText("章节中的展示顺序")}</strong>
            {value.map((id,i)=>{
              const title=lookup.get(id)?.title||uiText("项目中不可见的内容")
              return <div className="adk-row" key={id}>
                <span className="adk-ellipsis" title={title}>{title}</span>
                <button className="adk-btn adk-icon" title={(uiText("上移") + " ")+title} disabled={!i} onClick={()=>set(arrange(value,i,-1))}><ArrowUp/></button>
                <button className="adk-btn adk-icon" title={(uiText("下移") + " ")+title} disabled={i===value.length-1} onClick={()=>set(arrange(value,i,1))}><ArrowDown/></button>
                <button className="adk-btn adk-icon" title={(uiText("取消展示") + " ")+title} onClick={()=>set(value.filter(v=>v!==id))}><X/></button>
              </div>
            })}
            {keys.length>0&&<strong>{uiText("固定在章节末尾的依据")}</strong>}
            {keys.map((id,i)=><div key={id} className="adk-row"><span className="adk-ellipsis" title={fixed.get(id)?.locator}>{fixed.get(id)?.title||uiText("原资料暂不可用")}</span>
              {keys.length>1&&<>
                <button className="adk-btn adk-icon" title={(uiText("上移依据") + " ")+fixed.get(id)?.title} disabled={!i} onClick={()=>choose(arrange(keys,i,-1))}><ArrowUp/></button>
                <button className="adk-btn adk-icon" title={(uiText("下移依据") + " ")+fixed.get(id)?.title} disabled={i===keys.length-1} onClick={()=>choose(arrange(keys,i,1))}><ArrowDown/></button>
              </>}
              <button className="adk-btn adk-icon" title={uiText("取消展示此依据")} onClick={()=>choose(keys.filter(v=>v!==id))}><X/></button></div>)}
            {!value.length&&!keys.length&&<small>{uiText("选择图表、工作簿、判断或原始依据，在章节正文后展示。")}</small>}
          </div>
        </div>
        <small>{uiText("工作台内容随已保存版本更新。项目资料按版本固定，网页保留链接和说明。移出本节后仍保留研究关联。")}</small>
      </div>
      <footer>{editing?<span role="status">{uiText("请先将网页加入本节，或清空网页输入。")}</span>:full?<span role="alert">{uiText("每项研究最多关联 160 项工作和 160 份依据。")}</span>:<span>{uiText("已选") + " "}{value.length+keys.length}{" " + uiText("项")}</span>}
        <button className="adk-btn" onClick={close}>{uiText("取消")}</button>
        <button className="adk-btn adk-primary" disabled={full||editing} onClick={()=>{save(value,keys,sources);close()}}>{uiText("应用")}</button></footer>
    </div>
  </Modal>
}
