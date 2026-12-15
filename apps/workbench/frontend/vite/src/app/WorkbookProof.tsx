import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react'
import {FileSpreadsheet,ExternalLink,X} from 'lucide-react'
import {readEntry} from './desk/records'
import {parseAddress,address,valid} from './desk/sheets/addresses'
import './workbook-proof.css'

type Pair={original:string;revised:string;index:number;actual:string;vertical:boolean}
type Segment={comparison?:Pair;start:string;end:string;label:string;metrics:Record<string,string>;count?:number;vertical?:boolean;period?:string}
export type BookRead={project:string;id:string;revision:number;digest:string;sheet:string;title:string;segments:Segment[]}
export type Match={book:BookRead;parts:Segment[];reason:string}
const names:Record<string,string>={mae:uiText("平均绝对误差"),rmse:uiText("均方根误差"),bias:uiText("平均偏差"),increase:uiText("最差期绝对误差增量"),worst_error:uiText("最差期误差"),worst_forecast:uiText("最差期预测"),value:uiText("读取值")}
function keys(part:Segment){
  const a=parseAddress(part.start),b=parseAddress(part.end)
  if(!a||!b||!valid(a)||!valid(b)||(a.r!==b.r&&a.c!==b.c))return []
  const n=part.count??(1+Math.max(b.c-a.c,b.r-a.r))
  const down=part.vertical??(a.r!==b.r)
  if(n<1||n>96)return []
  return Array.from({length:n},(_,i)=>({r:a.r+(down?i:0),c:a.c+(down?0:i)})).filter(valid).map(address)
}

// Matching is a navigation aid. It does not turn a number in prose into a verified citation.
export function locate(books:BookRead[]){
 const cells=new Map<string,Map<BookRead,Set<Segment>>>()
 const amounts=new Map<string,Map<BookRead,Set<Segment>>>()
 function add(store:typeof cells,key:string,b:BookRead,s:Segment){
   const byBook=store.get(key)??new Map<BookRead,Set<Segment>>()
   const parts=byBook.get(b)??new Set<Segment>()
   parts.add(s);byBook.set(b,parts);store.set(key,byBook)
 }
 for(const b of books)for(const s of b.segments){
   for(const cell of keys(s))add(cells,cell,b,s)
   for(const raw of Object.values(s.metrics)){
     const x=Number(raw)
     if(!Number.isFinite(x)||Math.abs(x)>1e15)continue
     for(let d=0;d<=4;d++)add(amounts,x.toFixed(d),b,s)
   }
 }
 return (paragraph:string):Match[]=>{
   const matches=new Map<BookRead,Set<Segment>>()
   function merge(rows:Map<BookRead,Set<Segment>>|undefined){
     if(!rows||rows.size!==1)return
     for(const [b,parts] of rows){
       const prior=matches.get(b)??new Set<Segment>()
       for(const s of parts)prior.add(s)
       matches.set(b,prior)
     }
   }
   for(const m of paragraph.matchAll(/(?<![a-zA-Z0-9_])\$?([A-Z]{1,3})\$?([1-9]\d{0,3})(?![a-zA-Z0-9_])/g))merge(cells.get(m[1]+m[2]))
   const explicit=matches.size>0
   if(!explicit)for(const m of paragraph.matchAll(/(?<![a-zA-Z0-9_.\-−])([−-]?\d+(?:,\d{3})*(?:\.\d{1,4})?)(?![a-zA-Z0-9_.%％])/g)){
     const raw=m[1].replaceAll(',','').replace('−','-'),n=Number(raw)
     if(Math.abs(n)<1||(!raw.includes('.')&&Math.abs(n)<100))continue
     if(n>=1900&&n<=2100&&!raw.includes('.'))continue
     merge(amounts.get(n.toFixed(raw.split('.')[1]?.length??0)))
   }
   return [...matches].map(([book,parts])=>({book,parts:[...parts],reason:explicit?'单元格':'同值线索'}))
 }
}
export function ProofButton({item,open}:{item:Match;open:(m:Match)=>void}){
 const b=item.book
 return <button type="button" className="wb-trace" title={b.title+' · '+b.sheet+' · '+item.reason} onClick={()=>open(item)}>
   <FileSpreadsheet size={13}/>{item.reason} · {b.sheet} v{b.revision}</button>
}
type Cell={key:string;value:string;formula:string;source?:string}
export function ProofDialog({item,close}:{item:Match;close:()=>void}){
 const {book:b,parts,reason}=item
 const [rows,setRows]=useState<Map<string,Cell>>()
 const [failed,fail]=useState(false)
 const pair=parts.find(part=>part.comparison)
 const comp=pair?.comparison
 function at(cell:string){
   if(!comp)return ''
   const a=parseAddress(cell.split('–')[0])
   if(!a)return ''
   const point={r:a.r+(comp.vertical?comp.index:0),c:a.c+(comp.vertical?0:comp.index)}
   return valid(point)?address(point):''
 }
 const focus=comp?[at(comp.actual),at(comp.original),at(comp.revised)]:[]
 const ref=useRef<HTMLDialogElement>(null)
 useEffect(()=>{
   const d=ref.current!;d.showModal()
   let alive=true
   Promise.all([readEntry(b.project,b.id,b.revision),import('./desk/sheets/workbook'),import('./desk/sheets/calculation')])
    .then(([file,wb,fx])=>{
      if(!alive)return
      if(file.id!==b.id||file.revision!==b.revision||file.digest!==b.digest||file.kind!=='sheet')throw Error()
      const book=wb.loadBook(file.data)
      const sheets=book.sheets.filter(s=>s.name===b.sheet)
      if(sheets.length!==1)throw Error()
      const sheet=sheets[0],calc=fx.calculate(book),out=new Map<string,Cell>()
      for(const key of [...focus,...parts.flatMap(keys)]){
        if(out.has(key))continue
        const c=sheet.cells[key]
        if(!c)continue
        const source=c.source
        out.set(key,{key,value:String(fx.plain(calc.get(sheet,key))),formula:c.raw.startsWith('=')?c.raw:'',
         source:source?[source.title,source.period,source.unit,source.ref].filter(Boolean).join(' · '):undefined})
      }
      setRows(out)
    }).catch(()=>{if(alive)fail(true)})
   return ()=>{alive=false;d.close()}
 },[b,parts])
 const href='/workspace/projects?'+new URLSearchParams({project:b.project,view:'studio',section:'source',id:'entry/'+b.id+'/'+b.revision})
 return <dialog ref={ref} className="wb-proof" aria-label={uiText("工作簿依据")} onCancel={close}>
   <header><div><strong>{b.title}</strong><small>{b.sheet}{" " + uiText("· 固定版本 v")}{b.revision}</small></div><button type="button" onClick={close} aria-label={uiText("关闭工作簿依据")}><X size={18}/></button></header>
   {failed?<p role="alert">{uiText("无法核对原版本。请检查项目权限、文件状态和版本，未使用新版替代。")}</p>:!rows?<p role="status">{uiText("正在核对版本和公式…")}</p>:<>
    <p>{reason==='同值线索'?uiText("按段落中的数字与本轮计算回执匹配，存在同值的可能，请核对口径。"):reason==='单元格'?uiText("段落提到了本轮读取的单元格。"):uiText("本轮工具读取的工作簿。")}{" " + uiText("数值来自所选版本，不能据此确认整段判断。")}</p>
    {pair&&comp&&focus.every(k=>rows.has(k))&&<section className="wb-compare">
      <strong>{pair.period}{" " + uiText("· 修改版偏差最大的期间")}</strong>
      <div>{focus.map((k,i)=><div key={k}><small>{['实际值','原版预测','修改版预测'][i]} · {k}</small><b>{rows.get(k)?.value}</b></div>)}</div>
      <p>{uiText("绝对误差变化") + " "}<b>{pair.metrics.increase}</b>{" " + uiText("按工作表原单位，正值表示误差扩大。")}</p>
    </section>}
    <a href={href} target="_blank" rel="noreferrer">{uiText("打开只读原版") + " "}<ExternalLink size={13}/></a>
    {parts.map((part,i)=>{
      const addresses=keys(part),first=addresses[0]
      return <details key={i} open={i===0}>
       <summary>{part.label} · {first}{addresses.length>1?' – '+addresses.at(-1):''} {part.period}</summary>
       <div>{Object.entries(part.metrics).filter(([k])=>k!=='increase').map(([k,v])=><span key={k}>{names[k]||k} <b>{v}</b></span>)}</div>
       <table><thead><tr><th>{uiText("位置")}</th><th>{uiText("值")}</th><th>{uiText("公式或来源")}</th></tr></thead>
        <tbody>{addresses.map(key=>{const c=rows.get(key);return <tr className={focus.includes(key)?'wb-focus':''} key={key}><th>{key}</th><td>{c?.value??'—'}</td><td><code>{c?.formula||c?.source||'—'}</code></td></tr>})}</tbody></table>
      </details>
    })}
   </>}
 </dialog>
}
