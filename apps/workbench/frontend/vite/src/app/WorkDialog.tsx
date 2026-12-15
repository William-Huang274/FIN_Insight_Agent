import { uiText } from '../i18n/locale';
import {createContext,useContext,useLayoutEffect,useId,useRef,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {BookmarkCheck,Eye,Flag,Star,X} from 'lucide-react';
import {fieldsError,tagsFrom,type WorkFields} from '../api/projectWork';
import './project-work.css';

export const WorkSurfaceVisible=createContext(true);

export function WorkDialog({title,caption,close,locked=false,children}:{
  title:string;caption:string;close:()=>void;locked?:boolean;children:ReactNode;
}){
  const ref=useRef<HTMLDialogElement>(null),label=useId();
  const visible=useContext(WorkSurfaceVisible);
  useLayoutEffect(()=>{
    if(!visible)return;
    const dialog=ref.current!,trigger=document.activeElement;
    dialog.showModal();
    return ()=>{dialog.close();if(trigger instanceof HTMLElement&&trigger.isConnected)trigger.focus({preventScroll:true});};
  },[visible]);
  if(!visible)return null;
  return createPortal(<dialog className="work-dialog wk" data-theme={localStorage.getItem('finsight.theme')||'system'} ref={ref} aria-labelledby={label}
    onKeyDown={e=>{if(e.key==='Escape')e.stopPropagation();}}
    onCancel={e=>{e.preventDefault();e.stopPropagation();if(!locked)close();}}>
    <div className="wk-bar"><div><small>{caption}</small><h2 id={label}>{title}</h2></div>
      <button type="button" disabled={locked} onClick={close} aria-label={uiText("关闭项目窗口")}><X size={18}/></button></div>
    {children}
  </dialog>,document.body);
}
export function Marks({value}:{value:WorkFields}){
  return <div className="wk-marks">
    {value.important&&<span className="wk-star"><Star size={13}/>{uiText("重要")}</span>}
    {value.tracking&&<span className="wk-track"><Flag size={13}/>{uiText("跟踪中")}</span>}
    {value.adopted&&<span className="wk-used"><BookmarkCheck size={13}/>{uiText("我已采用")}</span>}
    <span>{value.recall?uiText("可供本项目查找"):uiText("不主动推荐此条")}</span>
    {value.tags.map(t=><span key={t}>#{t}</span>)}
  </div>;
}
export function WorkFieldsForm({initial,save,disabled,label,children,topics=[]}:{
  initial:WorkFields;save:(fields:WorkFields)=>void;disabled:boolean;label:string;children?:ReactNode;topics?:string[];
}){
  const [value,set]=useState(initial),[input,type]=useState(''),[tried,trySave]=useState(false);
  const tags=[...new Set([...value.tags,...tagsFrom(input)])];
  const fields={...value,tags};
  const error=fieldsError(fields);
  function add(){set({...value,tags});type('');}
  return <form className="wk-form" onSubmit={e=>{e.preventDefault();trySave(true);if(!error&&!disabled)save(fields);}}>
    <fieldset disabled={disabled}>
      <label>{uiText("整理标题")}<input value={value.title} onChange={e=>set({...value,title:e.target.value})} placeholder={uiText("给这项工作起一个好找的名字")}/></label>
      <div>
        <div className="wk-find"><label>{uiText("分类标签")}<input value={input} placeholder={uiText("一次一个标签，按回车添加")} onChange={e=>type(e.target.value)}
          onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();add();}}}/></label><button type="button" disabled={!input.trim()} onClick={add}>{uiText("添加标签")}</button></div>
        <div className="wk-chips">{value.tags.map(t=><button type="button" key={t} aria-label={(uiText("移除标签") + " ")+t} onClick={()=>set({...value,tags:value.tags.filter(x=>x!==t)})}>{t}<X size={13}/></button>)}</div>
        {topics.some(t=>!tags.includes(t))&&<div className="wk-chips"><small>{uiText("项目已有")}</small>{topics.filter(t=>!tags.includes(t)).slice(0,6).map(t=>
          <button type="button" key={t} onClick={()=>set({...value,tags:[...tags,t]})}>＋ {t}</button>)}</div>}
      </div>
      <div className="wk-choices">
        <label><input type="checkbox" checked={value.important} onChange={e=>set({...value,important:e.target.checked})}/><Star size={16}/>{uiText("标为重要")}</label>
        <label><input type="checkbox" checked={value.tracking} onChange={e=>set({...value,tracking:e.target.checked})}/><Flag size={16}/>{uiText("加入跟踪")}</label>
        <label><input type="checkbox" checked={value.adopted} onChange={e=>set({...value,adopted:e.target.checked})}/><BookmarkCheck size={16}/>{uiText("我已采用")}</label>
      </div>
      <small>{uiText("跟踪只加入关注清单，不会定时运行。采用只记录你对当前版本的判断，原报告和复核状态保持不变。")}</small>
      <label>{value.adopted?uiText("采用说明与适用范围（必填）"):uiText("备注与下一步")}
        <textarea rows={3} value={value.note} onChange={e=>set({...value,note:e.target.value})}
          placeholder={value.adopted?uiText("写明采用了哪条判断、适用时间和条件"):uiText("例如，下次披露后复核收入结构和现金流。")}/></label>
      <label className="wk-check"><input type="checkbox" checked={value.recall} onChange={e=>set({...value,recall:e.target.checked})}/>
        <Eye size={16}/>{uiText("允许本项目的助手查找这条整理内容")}</label>
      <small>{uiText("开启后，相关内容可能发给当前模型服务商。普通问答整理过的轮次只推荐获准的选段。关闭后，依赖这条内容的会话可能需要另开。原件仍按原有权限访问。")}</small>
    </fieldset>
    {error&&(tried||value.adopted||tags.length>12)&&<p role="alert">{error}</p>}
    <div className="wk-actions"><button className="wk-primary" disabled={disabled}>{disabled?uiText("正在保存…"):label}</button>{children}</div>
  </form>;
}
