import { uiText } from '../i18n/locale';
import {useEffect,useState,useRef} from 'react'
import {ReactFlow,Background,Controls,MarkerType,type ReactFlowInstance} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {Building2,BriefcaseBusiness,Box,Lightbulb,Search,Trash2,Network} from 'lucide-react'
import {desk,refKey,type Ref} from '../api/desk'
import {assetRequest} from '../api/assetWorkspace'
import {useDeskDirectory} from './projectReads'
import {PickField} from './FieldPins'
import './personal-canvas.css'

type Shape={id:string;x:number;y:number;category:string;label:string;material?:Ref|null}
type Wire={id:string;source:string;target:string;label:string}
type Graph={revision:number;pool:Ref[];nodes:Shape[];edges:Wire[]}
type Source={expression?:string;inputs?:Record<string,{id:string;revision:number}>;title:string;url:string;status?:string;value?:string;unit?:string;period?:string}
type Page=Graph&{sources:Record<string,Source|null>}
const shapes=[['公司',Building2],['业务',BriefcaseBusiness],['产品',Box],['判断',Lightbulb],['待验证',Search]] as const
const uid=()=>crypto.randomUUID()
export function PersonalCanvas({p,ro}:{p:string;ro:boolean}){
 return <section className="pc pc-workspace" aria-label={uiText("个人关系网与素材池")}><Editor key={p} p={p} ro={ro}/></section>
}
function Editor({p,ro}:{p:string;ro:boolean}){
 const url=desk(p)+'/canvas'
 const [data,set]=useState<Graph>(),[sources,show]=useState<Page['sources']>({}),[sel,select]=useState(''),[dirty,mark]=useState(false),[msg,tell]=useState(''),[busy,wait]=useState(false),[picking,pickMaterials]=useState(false),[link,start]=useState('')
 const [readFailed,setReadFailed]=useState(false),edited=useRef(false)
 edited.current=dirty
 const flow=useRef<ReactFlowInstance<any,any>|null>(null),serial=useRef(0)
 async function load(keep=false){
  const seq=++serial.current
  try{const {sources,...g}=await assetRequest<Page>(url);if(seq!==serial.current)return
   setReadFailed(false);show(sources)
   if(!keep||!edited.current){set(g);mark(false);select('');start('');if(!keep)tell('')}
  }catch(e){if(seq===serial.current){setReadFailed(true);show({});if([401,403,404].includes((e as {status?:number}).status||0)){set(undefined);mark(false);select('')}tell('暂时无法读取关系网，请核对权限。')}}
 }
 useEffect(()=>{
   void load()
   const check=()=>{if(!document.hidden)void load(true)}
   window.addEventListener('finsight-identity-restored',check)
   return()=>{serial.current++;window.removeEventListener('finsight-identity-restored',check)}
 },[url])
 useEffect(()=>{if(!dirty)return;const protect=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true}
 window.addEventListener('beforeunload',protect);return()=>window.removeEventListener('beforeunload',protect)},[dirty])
 if(!data||readFailed)return <p role={readFailed?'alert':'status'}>{msg||uiText("正在打开个人关系网…")} {readFailed&&<button onClick={()=>void load(true)}>{uiText("重新读取")}</button>}</p>
 const g=data,locked=ro||busy,node=g.nodes.find(x=>x.id===sel),edge=g.edges.find(x=>x.id===sel)
 function edit(v:Partial<Graph>){if(locked)return;set({...g,...v});mark(true);tell('')}
 async function save(){wait(true);try{const x=await assetRequest<{revision:number}>(url,'PUT',g);set({...g,revision:x.revision});mark(false);tell('已保存');await load(true)}catch(e){tell((e as Error).message)}finally{wait(false)}}

 const name=(r:Ref)=>{const s=sources[refKey(r)];return s?[s.title,s.value,s.unit,s.period,s.expression,s.status==='changed'?uiText("已有新版"):''].filter(Boolean).join(' ')+' · v'+r.revision:uiText("来源待核对")}
 function pool(r:Ref,s:Source){if(g.pool.some(x=>refKey(x)===refKey(r)))return;edit({pool:[...g.pool,r]});show({...sources,[refKey(r)]:s})}
 function add(category:string,material?:Ref,point?:{x:number;y:number}){
  const id=uid(),k=g.nodes.length
  edit({nodes:[...g.nodes,{id,category,material,label:material?'':uiText("新")+category,...(point||{x:50+k%3*245,y:70+Math.floor(k/3)*135})}]});select(id);start('')
 }
 function wire(source:string,target:string){if(source===target)return;const id=uid();edit({edges:[...g.edges,{id,source,target,label:uiText("关联")}]});select(id);start('')}
 function branch(r:Ref){
  const source=sources[refKey(r)],nodes=[...g.nodes],edges=[...g.edges]
  function ensure(material:Ref,x:number,y:number){
   const old=nodes.find(n=>n.material&&refKey(n.material)===refKey(material))
   if(old)return old.id
   const id=uid();nodes.push({id,x,y,category:'材料',label:'',material});return id
  }
  const y=nodes.length*110,target=ensure(r,320,y)
  Object.entries(source?.inputs||{}).forEach(([key,pin],i)=>{
    const from=ensure({kind:'field',id:pin.id,revision:pin.revision},45,y+i*110)
    if(!edges.some(e=>e.source===from&&e.target===target&&e.label===key))edges.push({id:uid(),source:from,target,label:key})
  })
  edit({nodes,edges});select(target);requestAnimationFrame(()=>void flow.current?.fitView())
 }
 function remove(){edit({nodes:g.nodes.filter(x=>x.id!==sel),edges:g.edges.filter(x=>![x.id,x.source,x.target].includes(sel))});select('');start('')}
 return <div><div className="pc-bar"><b>{uiText("我的关系网 ·") + " "}{g.revision?'v'+g.revision:uiText("尚未保存")}</b>
 <button disabled={locked||!dirty} onClick={()=>void save()}>{uiText("保存关系网")}</button>
 <button disabled={busy} onClick={()=>{if(!dirty||confirm(uiText("放弃当前未保存的关系网修改并重新载入？")))void load()}}>{uiText("重新载入")}</button>
 <small role="status">{msg|| (dirty?uiText("离开页面前请保存"):'')}</small></div>
 <div className="pc-layout"><aside><b>{uiText("添加节点")}</b>{shapes.map(([k,I])=><button key={k} disabled={locked} draggable={!locked} onDragStart={e=>e.dataTransfer.setData('application/shape',k)} onClick={()=>add(k)}><I size={17}/>{k}</button>)}
 <details open><summary>{uiText("素材池 ·") + " "}{g.pool.length}</summary>{g.pool.map(r=><div key={refKey(r)}><button disabled={locked} onClick={()=>add('材料',r)}>＋ {name(r)}</button>{sources[refKey(r)]?.expression&&<button disabled={locked} onClick={()=>branch(r)}>{uiText("连同公式输入放入画布")}</button>}<button disabled={locked} onClick={()=>edit({pool:g.pool.filter(x=>x!==r)})}>{uiText("移出池")}</button></div>)}</details>
 <details onToggle={e=>pickMaterials(e.currentTarget.open)}><summary>{uiText("挑选回答片段与研究资产")}</summary>{picking&&<><MaterialChoices p={p} blocked={r=>locked||g.pool.some(x=>refKey(x)===refKey(r))} add={(r,title)=>pool(r,{title,url:''})}/>

 <small>{uiText("先保存素材池，即可核对固定来源。公式可以连同输入一起放到画布。")}</small><PickField p={p} pick={x=>pool({kind:'field',id:x.id,revision:x.revision},{...x,url:''})}/></>}</details></aside>
 <div><div className="pc-stage" tabIndex={0} aria-label={uiText("个人关系网画布")} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();const k=e.dataTransfer.getData('application/shape');if(shapes.some(([s])=>s===k))add(k,undefined,flow.current?.screenToFlowPosition({x:e.clientX,y:e.clientY}))}}
 onKeyDown={e=>{if(locked||e.ctrlKey||e.metaKey||e.altKey||e.nativeEvent.isComposing)return
 if(e.key==='Delete'&&sel)remove();else if(e.key==='n')add('判断');else if(e.key==='l'&&node)start(node.id);else if(e.key==='Escape')start('');else return;e.preventDefault()}}>
 <ReactFlow fitView onInit={x=>{flow.current=x}} nodes={g.nodes.map(x=>({id:x.id,position:{x:x.x,y:x.y},selected:x.id===sel,data:{label:<><small>{x.category}</small><div>{x.material?name(x.material):x.label}</div></>}}))}
 edges={g.edges.map(x=>({...x,selected:x.id===sel,markerEnd:{type:MarkerType.ArrowClosed}}))} nodesDraggable={!locked} nodesConnectable={!locked} deleteKeyCode={null}
 onNodesChange={changes=>{const moves=changes.filter(c=>c.type==="position");if(moves.length)edit({nodes:g.nodes.map(n=>{const m=moves.find(c=>c.id===n.id);return m&&m.type==="position"?{...n,...m.position}:n})})}} onNodeDragStop={(_,x)=>edit({nodes:g.nodes.map(n=>n.id===x.id?{...n,...x.position}:n)})} onConnect={c=>wire(c.source,c.target)}
 onPaneClick={()=>{select('');start('')}} onNodeClick={(_,x)=>link?wire(link,x.id):select(x.id)} onEdgeClick={(_,x)=>select(x.id)}>
 <Background/><Controls showInteractive={false}/></ReactFlow>
 {!g.nodes.length&&<div className="pc-empty">{uiText("从左侧拖入公司、业务，或从素材池选择一项")}</div>}</div>
 <small>{link?uiText("点击目标节点，Esc 取消"):uiText("拖动圆点连线 · N 新判断 · L 从所选节点连线 · Delete 删除")}</small>
 {node?.material&&<p>{name(node.material)} {sources[refKey(node.material)]?.url&&<a href={sources[refKey(node.material)]!.url} target="_blank" rel="noopener">{uiText("核对固定来源 ↗")}</a>}</p>}
 {(node||edge)&&<div className="pc-bar">{!node?.material&&<label>{node?uiText("节点名称"):uiText("关系说明")}<input disabled={locked} maxLength={node?240:120} value={(node||edge)!.label} onChange={e=>edit(node?{nodes:g.nodes.map(x=>x===node?{...x,label:e.target.value}:x)}:{edges:g.edges.map(x=>x===edge?{...x,label:e.target.value}:x)})}/></label>}
 {node&&<button disabled={locked} onClick={()=>start(node.id)}>{uiText("从这里连线")}</button>}<button disabled={locked} onClick={remove}><Trash2 size={16}/>{uiText("删除所选")}</button></div>}</div></div></div>
}

function MaterialChoices({p,blocked,add}:{p:string;blocked:(r:Ref)=>boolean;add:(r:Ref,title:string)=>void}){
 const {data:d,error,refresh}=useDeskDirectory(p,false,true)
 const [q,search]=useState('')
 if(error)return <p role="alert">{error} <button onClick={()=>refresh()}>{uiText("重新读取")}</button></p>
 if(!d)return <p role="status">{uiText("正在读取可选材料…")}</p>
 const options=[...(d.work?.items||[]).map(x=>({...x,kind:'item' as const})),...d.questions.map(x=>({...x,kind:'question' as const})),...d.models.map(x=>({...x,kind:'model' as const}))]
 return <><input placeholder={uiText("查找已整理片段、判断、模型")} value={q} onChange={e=>search(e.target.value)}/>
 {options.filter(x=>x.title.toLowerCase().includes(q.toLowerCase())).map(x=><button key={refKey(x)} disabled={blocked(x)} onClick={()=>add({kind:x.kind,id:x.id,revision:x.revision},x.title)}>{uiText("入池 ·") + " "}{x.title} v{x.revision}</button>)}</>
}
