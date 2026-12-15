import { uiText } from '../i18n/locale';
import {ReadableCopy} from './ResearchMarkdown';
import {useEffect,useState} from 'react';
import {ArrowUpRight} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {checkSource,failure,kindName,shortVersion,threadUrl,turnPointer,workPath,
  type WorkOrigin,type WorkRecord,type WorkSource} from '../api/projectWork';
import {WorkDialog} from './WorkDialog';

export function WorkTurnReader({project,params,record,waiting,close,invalid,organize}:{
  project:string;params:URLSearchParams;record?:WorkRecord;waiting:boolean;close:()=>void;
  invalid:()=>void;organize?:(origin:WorkOrigin)=>void;
}){
  const ref=turnPointer(params);
  const [page,setPage]=useState<WorkSource>(),[offset,more]=useState(ref?.start||0),[error,warn]=useState('');
  const allowed=!!ref&&record?.thread_id===ref.thread;
  // The parent keys the dialog by the complete reference. Recheck membership
  // before showing any text, even when a previously resolved link is reopened.
  useEffect(()=>{
    if(!ref||!record||!allowed||error)return;
    let active=true;
    const limit=Math.min(8000,ref.end-offset);
    const query=new URLSearchParams({part:'dialogue',checkpoint_id:ref.checkpoint,offset:String(offset),limit:String(limit)});
    void assetRequest<WorkSource>(workPath(project)+'/source/'+ref.thread+'?'+query).then(next=>{
      if(!active)return;
      checkSource(next,{...record,part:'dialogue',checkpoint_id:ref.checkpoint,dialogue_sha256:ref.digest},offset,page);
      const ranges=next.ranges||[];
      if(next.end_offset!==offset+limit||next.characters<ref.end||
        (offset===ref.start&&ranges[0]?.start!==ref.start)||
        ranges.some(r=>r.role==='user'&&r.start!==ref.start)||
        (next.end_offset===ref.end&&ranges.at(-1)?.end!==ref.end))
        throw Error(uiText("这段文字与链接中的问答范围不一致。"));
      setPage({...next,offset:ref.start,text:(page?.text||'')+next.text});
    }).catch(e=>{
      if(active){setPage(undefined);warn(failure(e));invalid();}
    });
    return ()=>{active=false;};
  },[project,offset,allowed,error]);
  return <WorkDialog title={uiText("这一轮的原文")} caption={uiText("项目脉络 · 按保存版本查阅")} close={close}>
    {!ref?<p role="alert">{uiText("原文链接不完整或位置无效，请从项目工作清单重新打开。")}</p>:
      error?<p role="alert">{error}{" " + uiText("未切换到其他版本。请关闭后重新核对。")}</p>:
      waiting?<p role="status">{uiText("正在核对项目归属…")}</p>:
      !allowed||!record?<p role="alert">{uiText("无法确认这段会话仍属于当前项目且可读。")}</p>:
      !page?<p role="status">{uiText("正在读取这轮问答的原文…")}</p>:<>
        <div className="wk-origin">
          <strong>{page.title||kindName(record.kind)}</strong>
          <small>{uiText("固定版本") + " "}<span title={ref.checkpoint}>{shortVersion(ref.checkpoint)}</span>{" " + uiText("· 原文第") + " "}{ref.start+1}–{ref.end}{" " + uiText("个字符")}</small>
          <a href={threadUrl(record)}>{uiText("打开当前会话，内容可能已有更新") + " "}<ArrowUpRight size={14}/></a>
        </div>
        <ReadableCopy text={page.text}/>
        <div className="wk-actions">
          <small>{uiText("已读") + " "}{page.end_offset-ref.start} / {ref.end-ref.start}{" " + uiText("字符")}</small>
          {page.end_offset<ref.end&&<button disabled={offset>=page.end_offset} onClick={()=>more(page.end_offset)}>{uiText("继续阅读这一轮")}</button>}
          {organize&&<button onClick={()=>organize({thread_id:ref.thread,kind:record.kind,part:'dialogue',title:page.title,
            checkpoint_id:ref.checkpoint,dialogue_sha256:ref.digest,turn:{start:ref.start,end:ref.end,question:''}})}>{uiText("整理这一轮或选段")}</button>}
        </div>
      </>}
  </WorkDialog>;
}
