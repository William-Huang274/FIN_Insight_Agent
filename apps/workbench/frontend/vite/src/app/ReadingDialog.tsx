import { uiText } from '../i18n/locale';
import {useEffect,useId,useRef,type ReactNode} from 'react';
import {X} from 'lucide-react';
import './reading.css';

/** Keep the invoking page, scroll position and keyboard focus intact. */
export function ReadingDialog({title,caption,onClose,children}:{
  title:string;caption:string;onClose:()=>void;children:ReactNode;
}){
  const ref=useRef<HTMLDialogElement>(null);
  const heading=useId();
  useEffect(()=>{
    const dialog=ref.current!;
    const trigger=document.activeElement;
    dialog.showModal();
    return ()=>{
      dialog.close();
      if(trigger instanceof HTMLElement&&trigger.isConnected)trigger.focus({preventScroll:true});
    };
  },[]);
  return <dialog className="read-dialog" ref={ref} aria-labelledby={heading}
    onKeyDown={e=>{if(e.key==='Escape')e.stopPropagation();}}
    onCancel={e=>{e.preventDefault();e.stopPropagation();onClose();}}
    onClick={e=>{if(e.target===ref.current)onClose();}}>
    <div className="read-frame">
      <header className="read-head"><div><small>{caption}</small><h2 id={heading}>{title}</h2></div>
        <button type="button" onClick={onClose} aria-label={uiText("关闭，返回阅读")}><X size={18}/><span>{uiText("返回阅读")}</span></button>
      </header>
      {children}
    </div>
  </dialog>;
}
