import { uiText } from '../../i18n/locale';
import {useState} from 'react'
import {Plus} from 'lucide-react'
import {identifyWebSource,validSourceUrl,type Source} from './records'
import './web-source.css'

export function WebSourceField({existing,known=[],add,chapter=false,editing}:{
  existing:Source[];known?:Source[];add:(ref:Source)=>void;chapter?:boolean;editing?:(dirty:boolean)=>void
}){
  const [input,change]=useState({label:'',address:'',period:'',locator:''})
  const label=input.label.trim(),url=input.address.trim(),ok=validSourceUrl(url)
  const present=existing.some(e=>e.kind==='web'&&e.url===url)
  const set=(next:typeof input)=>{
    change(next)
    editing?.(Object.values(next).some(v=>!!v.trim()))
  }
  const submit=()=>{
    if(!ok||present||!label)return
    add(identifyWebSource({kind:'web',title:label,url,period:input.period.trim(),locator:input.locator.trim()},[...existing,...known]))
    set({label:'',address:'',period:'',locator:''})
  }
  return <div className="adk-webref" onKeyDown={event=>{
    if(event.key!=='Enter'||event.nativeEvent.isComposing||!(event.target instanceof HTMLInputElement))return
    event.preventDefault()
    submit()
  }}>
    <div>
      <input className="adk-input" aria-label={uiText("来源名称")} value={input.label} maxLength={160} placeholder={uiText("来源名称，如公司季报或发布稿")} onChange={e=>set({...input,label:e.target.value})}/>
      <input className="adk-input" aria-label={uiText("来源期间")} value={input.period} maxLength={100} placeholder={uiText("披露日或期间（可选）")} onChange={e=>set({...input,period:e.target.value})}/>
    </div>
    <input className="adk-input" aria-label={uiText("来源链接")} value={input.address} maxLength={2000} placeholder="https://" onChange={e=>set({...input,address:e.target.value})}/>
    <input className="adk-input" aria-label={uiText("原文位置或依据")} value={input.locator} maxLength={600} placeholder={uiText("原文位置或它能支持什么（可选）")} onChange={e=>set({...input,locator:e.target.value})}/>
    <div>
      <small role="status">{present?uiText("该网址已在当前依据中。"):url&&!ok?uiText("请粘贴不含登录信息的完整 http 或 https 地址。"):uiText("仅保存链接和说明。网页内容可能变化。")}</small>
      <button type="button" className="adk-btn adk-border" disabled={!ok||!label||present} onClick={submit}><Plus/>{chapter?uiText("加入本节"):uiText("添加")}</button>
    </div>
  </div>
}
