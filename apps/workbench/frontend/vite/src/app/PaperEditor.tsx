import { uiText } from '../i18n/locale';
import React,{useEffect,useRef,useState} from 'react'
type Props={label?:string;value:string;onChange:(v:string)=>void}
let loading:Promise<void>|undefined
function assets(){
 return loading??=(async()=>{
 const sheet=document.createElement('link');sheet.rel='stylesheet';sheet.href='/assets/workspace-ui/vendor/quill.snow.css';document.head.append(sheet)
 for(const name of ['quill','marked','turndown'])await new Promise<void>((resolve,reject)=>{const js=document.createElement('script');js.src='/assets/workspace-ui/vendor/'+name+'.js';js.onload=()=>resolve();js.onerror=()=>reject(Error(uiText("加载排版工具失败")));document.head.append(js)})
 })().catch(e=>{loading=undefined;throw e})
}
// Keep complex Markdown blocks byte-for-byte while editing surrounding prose.
const imagePattern=/^data:image\/(?:jpeg|png|webp);base64,[a-z0-9+/]+=*$/i
async function thumbnail(file:File){
 if(!/^image\/(png|jpeg|webp)$/.test(file.type)||file.size>12000000)throw Error(uiText("请选择 12 MB 以内的 PNG、JPEG 或 WebP。"))
 const bitmap=await createImageBitmap(file)
 try{
  const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d')!
  for(const width of [1280,960,720,540,400]){
   const scale=Math.min(1,width/Math.max(bitmap.width,bitmap.height))
   canvas.width=Math.max(1,Math.round(bitmap.width*scale));canvas.height=Math.max(1,Math.round(bitmap.height*scale))
   ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(bitmap,0,0,canvas.width,canvas.height)
   const url=canvas.toDataURL('image/webp',0.86)
   if(url.length<50000)return url
  }
  throw Error(uiText("图片压缩后仍过大，请裁剪后插入。"))
 }finally{bitmap.close()}
}

export default function PaperEditor({value,onChange,label='编辑底稿正文'}:Props){
 const host=useRef<HTMLDivElement>(null),initial=useRef(value),send=useRef(onChange)
 send.current=onChange
 const [raw,setRaw]=useState(()=>/^\s*`{3}|^\s*<\w|!\[[^\]]*\]\((?!data:image)/m.test(value))
 const [message,notice]=useState('')
 const editor=useRef<any>(null),picker=useRef<HTMLInputElement>(null)
 async function insert(file?:File){
  const q=editor.current
  if(!file||!q)return
  const pos=q.getSelection(true)?.index??q.getLength()-1
  try{const url=await thumbnail(file)
   if(q!==editor.current)return
   if(value.length+url.length>99000)throw Error(uiText("图片超出文档容量，请裁剪后重试。"))
   q.insertEmbed(pos,'image',url,'user');q.setSelection(pos+1,0);notice(uiText("图片已压缩嵌入，保存后随正文保留。"))
  }catch(err){notice((err as Error).message)}
 }
 useEffect(()=>{if(raw)return;let active=true;const node=host.current!
 assets().then(()=>{if(!active)return
 const {Quill,marked,TurndownService}=window as any
 const toolbar=document.createElement('div'),surface=document.createElement('div');node.replaceChildren(toolbar,surface)
 const styles=document.createElement('select')
 styles.className='ql-header'
 styles.setAttribute('aria-label',uiText("段落样式"))
 const body=new Option(uiText("正文"))
 body.defaultSelected=true
 styles.add(body)
 styles.add(new Option(uiText("一级标题"),'1'))
 styles.add(new Option(uiText("二级标题"),'2'))
 toolbar.append(styles)
 for(const [format,name,value] of [
   ['bold',uiText("加粗")],['italic',uiText("斜体")],['list',uiText("编号列表"),'ordered'],
   ['list',uiText("项目符号"),'bullet'],['blockquote',uiText("引用")],['clean',uiText("清除格式")]
 ]){
   const button=document.createElement('button')
   button.type='button'
   button.className='ql-'+format
   button.setAttribute('aria-label',name)
   if(value)button.value=value
   toolbar.append(button)
 }
 const block=Quill.import('blots/block/embed')
 class SourceTable extends block{
  static blotName='sourceTable';static tagName='DIV';static className='source-table'
  static create(raw:string){const node=super.create();node.contentEditable='false';node.textContent=raw;return node}
  static value(node:HTMLElement){return node.textContent}
 }
 Quill.register(SourceTable,true)
 const q=new Quill(surface,{theme:'snow',modules:{toolbar},formats:['header','bold','italic','list','blockquote','link','code','strike','indent','image','sourceTable']})
 editor.current=q
 const renderer=new marked.Renderer()
 renderer.html=({text}:{text:string})=>text.replaceAll('&','&amp;').replaceAll('<','&lt;')
 renderer.image=({href,text}:{href:string;text:string})=>imagePattern.test(href)?'<img src="'+href+'">':text.replaceAll('<','&lt;')
 for(const token of marked.lexer(initial.current)){
  if(token.type==='table')q.insertEmbed(q.getLength()-1,'sourceTable',token.raw,'silent')
  else if(token.type!=='space'){
   const delta=q.clipboard.convert({html:marked.parser([token],{renderer})})
   q.updateContents([{retain:q.getLength()-1},...delta.ops,...(delta.ops.at(-1)?.insert?.endsWith?.('\n')?[]:[{insert:'\n'}])],'silent')
  }
 }
 q.history.clear()
 q.root.setAttribute('aria-label',label);q.root.setAttribute('role','textbox')
 const md=new TurndownService({headingStyle:'atx',bulletListMarker:'-'})
 md.addRule('sourceTable',{filter:(node:HTMLElement)=>node.classList.contains('source-table'),replacement:(_:string,node:HTMLElement)=>'\n\n'+node.textContent+'\n\n'})
 md.addRule('bullet',{filter:(node:HTMLElement)=>node.matches('li[data-list="bullet"]'),replacement:(body:string)=>'- '+body.trim()+'\n'})
 q.on('text-change',()=>send.current(md.turndown(q.root.innerHTML.replaceAll('&nbsp;',' '))))
 }).catch(()=>{if(active)setRaw(true)})
 return ()=>{active=false;editor.current=null;node.replaceChildren()}},[raw])
 return <div className="live-paper"><div className="rf-editbar"><button type="button" onClick={()=>{initial.current=value;setRaw(!raw)}}>{raw?uiText("排版编辑"):uiText("Markdown 源文")}</button>{!raw&&<><button type="button" onClick={()=>editor.current?.history.undo()}>{uiText("撤销")}</button><button type="button" onClick={()=>editor.current?.history.redo()}>{uiText("重做")}</button><button type="button" onMouseDown={e=>e.preventDefault()} onClick={()=>picker.current?.click()}>{uiText("插入图片")}</button><input ref={picker} hidden type="file" accept="image/png,image/jpeg,image/webp" onChange={e=>{void insert(e.target.files?.[0]);e.target.value=''}}/><small>{message||uiText("表格可切换到源文编辑")}</small></>}</div>{raw?<textarea aria-label={label} value={value} onChange={e=>onChange(e.target.value)}/>:<div ref={host}/>}</div>
}
