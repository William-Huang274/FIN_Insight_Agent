import { uiText } from '../i18n/locale';
import {useId} from 'react';
import {ShieldCheck} from 'lucide-react';
import './history-scope.css';

const title=uiText("本会话不查历史研究、收藏和研究记忆");
const scope='不调用项目整理内容、个人或组织旧研究、收藏和研究记忆。仍可使用公开库、主动提供的普通资料、本会话内容和个人偏好。';

export function FixedHistoryScope(){
  return <details className="history-scope fixed">
    <summary><ShieldCheck size={15} aria-hidden="true"/> {title}{" " + uiText("· 已固定")}</summary>
    <p>{scope}{" " + uiText("要更改范围，请新建空白会话。")}</p>
  </details>;
}

export function HistoryScope({checked,change,disabled,conflict}:{
  checked:boolean;change:(next:boolean)=>void;disabled:boolean;conflict?:string;
}){
  const note=useId();
  return <div className="history-scope">
    <label><input type="checkbox" checked={checked} disabled={disabled||!!conflict&&!checked}
      aria-describedby={note} onChange={e=>change(e.target.checked)}/>{title}</label>
    <p id={note}>{conflict&&conflict+' '}{checked
      ? scope+(" " + uiText("保存草稿或发送后固定。"))
      : uiText("默认可查相关旧稿和有权使用的项目内容。候选信息和正文片段可能发给模型服务商。")}</p>
  </div>;
}
