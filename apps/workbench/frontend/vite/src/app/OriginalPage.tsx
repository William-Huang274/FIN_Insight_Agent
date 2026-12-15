import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react'
type Loaded={url:string;pdf:boolean;html?:string}
// Rebuild archived markup from document elements. Only layout attributes and inline
// typography reach srcDoc; the frame also denies network access and scripts.
function readingPage(html:string){
 const template=document.createElement('template');template.innerHTML=html
 const keep=new Set('article section main header footer div span p br h1 h2 h3 h4 h5 h6 table thead tbody tfoot tr th td col colgroup caption ol ul li sup sub em strong b i u pre blockquote hr'.split(' '))
 function copy(node:Node,parent:Node){if(node.nodeType===Node.TEXT_NODE){parent.appendChild(document.createTextNode(node.textContent||''));return}
 if(!(node instanceof Element)||['SCRIPT','STYLE','NOSCRIPT','HEAD','TEMPLATE','IFRAME','OBJECT','SVG'].includes(node.tagName))return
 const tag=node.tagName.toLowerCase();let out=parent
 if(keep.has(tag)){const el=document.createElement(tag);for(const k of ['colspan','rowspan','align','style','id','dir'])if(node.hasAttribute(k))el.setAttribute(k,node.getAttribute(k)!);parent.appendChild(el);out=el}
 for(const child of node.childNodes)copy(child,out)}
 const styles=Array.from(template.content.querySelectorAll('style'),el=>'<style>'+el.textContent?.replace(/</g,'')+'</style>').join('')
 const root=document.createElement('div');for(const n of template.content.childNodes)copy(n,root)
 return '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; style-src &#39;unsafe-inline&#39;; base-uri &#39;none&#39;; form-action &#39;none&#39;"><style>body{max-width:1100px;margin:28px auto;padding:0 20px;color:#20293b}table{max-width:100%}</style>'+styles+root.innerHTML
}
export function OriginalPage({url,onMissing}:{url:string;onMissing?:()=>void}){
 const [doc,load]=useState<Loaded>(),[error,fail]=useState(''),[q,find]=useState(()=>new URLSearchParams(location.search).get('originalFind')||''),[status,announce]=useState('')
 const frame=useRef<HTMLIFrameElement>(null),cursor=useRef(0)
 useEffect(()=>{let active=true,object='';const c=new AbortController();load(undefined);fail('')
 async function read(){const r=await fetch(url,{signal:c.signal});if(!r.ok)throw Error();const blob=await r.blob()
 const pdf=(await blob.slice(0,5).text())==='%PDF-'
 if(!pdf&&!/html/i.test(r.headers.get('content-type')+' '+r.headers.get('content-disposition')))throw Error()
 if(!active)return;if(pdf){object=URL.createObjectURL(new Blob([blob],{type:'application/pdf'}));load({url:object,pdf:true})}
 else{const html=readingPage(await blob.text());if(active)load({url:'',pdf:false,html})}}
 read().catch(()=>{if(active){fail(uiText("当前记录没有可预览的 HTML 或 PDF 原件。"));onMissing?.()}});return()=>{active=false;c.abort();if(object)URL.revokeObjectURL(object)}},[url])
 function jump(){const body=frame.current?.contentDocument?.body;if(!body||!q.trim())return
 const w=document.createTreeWalker(body,NodeFilter.SHOW_TEXT),hits:Element[]=[];let n:Node|null
 while(n=w.nextNode())if(n.textContent?.toLowerCase().includes(q.trim().toLowerCase())&&n.parentElement)hits.push(n.parentElement)
 if(!hits.length){announce('没有找到');return}const i=cursor.current++%hits.length;hits[i].scrollIntoView({block:'center'});announce((i+1)+' / '+hits.length)}
 return <section className="native-original">{doc&&!doc.pdf&&<form onSubmit={e=>{e.preventDefault();jump()}}><input aria-label={uiText("查找原件内容")} value={q} onChange={e=>{find(e.target.value);cursor.current=0}}/><button>{uiText("查找下一处")}</button> {status}</form>}{error||(!doc?uiText("正在读取原件…"):doc.pdf?<iframe title={uiText("PDF 原件")} src={doc.url}/>:<iframe ref={frame} sandbox="allow-same-origin" title={uiText("原件版式")} onLoad={()=>{if(q)jump()}} srcDoc={doc.html}/>)}</section>
}
