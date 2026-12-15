import { uiText } from '../i18n/locale';
import {ReadableCopy} from './ResearchMarkdown';
import {ItemReview} from './SupervisorReview';
import {carry,link} from '../api/desk';
import {useEffect,useRef,useState} from 'react';
import {ArrowUpRight,BookOpen,Pencil,Trash2} from 'lucide-react';
import {assetRequest} from '../api/assetWorkspace';
import {checkItem,checkSource,dateLabel,failure,fieldsOf,itemPath,kindName,partName,shortVersion,threadUrl,workPath,
  type WorkFields,type WorkItem,type WorkRead,type WorkSource} from '../api/projectWork';
import {Marks,WorkDialog,WorkFieldsForm} from './WorkDialog';

export function WorkReader({project,id,version,archived,topics,close,changed,invalid}:{
  project:string;id:string;version?:number;archived:boolean;topics:string[];close:()=>void;changed:(removed:boolean)=>void;invalid:()=>void;
}){
  const [page,setPage]=useState<WorkRead>(),[around,setAround]=useState<WorkSource>();
  const [mode,setMode]=useState<'read'|'edit'|'remove'>('read'),[error,setError]=useState('');
  const [busy,setBusy]=useState(false),[revision,reload]=useState(0),[notice,setNotice]=useState('');
  const generation=useRef(0),lock=useRef(false);
  const path=itemPath(project,id),item=page?.item;
  function invalidate(e:unknown){
    setPage(undefined);setAround(undefined);setMode('read');setNotice('');setError(failure(e));invalid();
  }
  async function read(previous?:WorkRead){
    const n=++generation.current,offset=previous?.end_offset||0;
    setBusy(true);setError('');
    try{
      const next=await assetRequest<WorkRead>(path+'?offset='+offset+'&limit=8000'+(version?'&revision='+version:''));
      if(n!==generation.current)return;
      checkItem(next,id,offset,previous);
      if(version&&next.item.revision!==version)throw Error(uiText("原片段版本不一致，已停止读取。"));
      setPage({...next,offset:0,text:(previous?.text||'')+next.text});
    }catch(e){if(n===generation.current)invalidate(e);}
    finally{if(n===generation.current)setBusy(false);}
  }
  useEffect(()=>{void read();return ()=>{++generation.current;};},[path,revision,version]);
  async function context(){
    if(!item||!page)return;
    const n=++generation.current,offset=Math.max(0,item.start-320);
    setBusy(true);setError('');
    try{
      const query=new URLSearchParams({part:item.part,checkpoint_id:item.checkpoint_id,offset:String(offset),limit:'8000'});
      const next=await assetRequest<WorkSource>(workPath(project)+'/source/'+encodeURIComponent(item.thread_id)+'?'+query);
      if(n!==generation.current)return;
      checkSource(next,item,offset);
      const shared=Math.min(item.end,next.end_offset)-item.start;
      if(next.sha256!==item.sha256||item.end>next.characters||shared<=0||
        Array.from(next.text).slice(item.start-offset,item.start-offset+shared).join('')!==Array.from(page.text).slice(0,shared).join(''))
        throw Error(uiText("选段与这个版本的原文不一致，请重新核对。"));
      setAround(next);
    }catch(e){if(n===generation.current)invalidate(e);}
    finally{if(n===generation.current)setBusy(false);}
  }
  async function change(fields?:WorkFields){
    if(!item||archived||lock.current)return;
    lock.current=true;setBusy(true);setError('');setNotice('');
    try{
      if(fields){
        const updated=await assetRequest<WorkItem>(path,'PUT',{revision:item.revision,...fieldsOf(fields)});
        if(updated.id!==id)throw Error(uiText("未能核实保存回执。"));
        setPage(undefined);setAround(undefined);setMode('read');setNotice(uiText("整理设置已更新。"));reload(v=>v+1);changed(false);
      }else{
        const result=await assetRequest<{removed:boolean}>(path+'?revision='+item.revision,'DELETE');
        if(!result.removed)throw Error(uiText("未能核实移除结果。"));
        changed(true);
      }
    }catch(e){invalidate(Error(failure(e)+(" " + uiText("请重新读取并核对结果，未自动重试。"))));}
    finally{lock.current=false;setBusy(false);}
  }
  const mark=useRef<HTMLElement>(null);
  useEffect(()=>{
    const el=mark.current,box=el?.parentElement;
    if(around&&el&&box)box.scrollTop=Math.max(0,el.getBoundingClientRect().top-box.getBoundingClientRect().top-75);
  },[around,mode]);
  const points=around?Array.from(around.text):[];
  return <WorkDialog title={item?.title||uiText("查看整理内容")} caption={item?kindName(item.kind)+' · '+partName(item.part):uiText("项目脉络")} close={close} locked={lock.current}>
    {error&&<p role="alert">{error} <button onClick={()=>reload(n=>n+1)}>{uiText("重新读取")}</button></p>}
    {notice&&<p role="status">{notice}</p>}
    {!item&&!error&&<p role="status">{uiText("正在核对原文版本与当前权限…")}</p>}
    {item&&page&&<>
      <div className="wk-origin">
        <strong>{item.source_title}</strong>
        <small>{item.part==='report'&&item.report_version?uiText("报告 v")+item.report_version+' · ':''}{uiText("固定版本") + " "}<span title={item.checkpoint_id}>{shortVersion(item.checkpoint_id)}</span>{" " + uiText("· 原文第") + " "}{item.start+1}–{item.end}{" " + uiText("个字符 · 整理于") + " "}{dateLabel(item.created_at)}</small>
        {item.research_as_of&&<small>{uiText("本题资料截止") + " "}{item.research_as_of}</small>}
        <a href={threadUrl(item,item.part==='report')}>{uiText("打开当前会话，内容可能已有更新") + " "}<ArrowUpRight size={14}/></a>
      </div>
      {mode==='edit'?<WorkFieldsForm initial={fieldsOf(item)} topics={topics} disabled={busy} label={uiText("保存修改")} save={f=>void change(f)}>
        <button type="button" disabled={busy} onClick={()=>setMode('read')}>{uiText("取消修改")}</button>
      </WorkFieldsForm>:mode==='remove'?<>
        <p>{uiText("确定从本项目移除这条整理记录吗？对应的标记和备注也会移除，原会话和原报告保留。项目不会因此自动推荐整轮问答。依赖这条内容的会话可能需要另开。")}</p>
        <div className="wk-actions"><button disabled={busy} onClick={()=>setMode('read')}>{uiText("保留")}</button>
          <button className="wk-danger" disabled={busy} onClick={()=>void change()}>{uiText("确认移除")}</button></div>
      </>:<>
        <Marks value={item}/>
        <ItemReview project={project} item={item} archived={archived}/>
        {item.note&&<div className="wk-note"><strong>{item.adopted?uiText("我采用的判断与适用范围"):uiText("我的备注")}</strong><p>{item.note}</p></div>}
        <div className="wk-actions">
          <button disabled={busy} aria-expanded={!!around} onClick={()=>around?setAround(undefined):void context()}><BookOpen size={15}/>{around?uiText("收起上下文"):uiText("查看同版原文上下文")}</button>
          {!archived&&<><a href={carry(project,{...item,kind:'item'})}>{uiText("带入会话 ↗")}</a><a href={link(project,'network',{attach:item.id,iv:String(item.revision)})}>{uiText("关联到判断 ↗")}</a></>}
          {!archived&&!version&&<><button disabled={busy} onClick={()=>setMode('edit')}><Pencil size={15}/>{uiText("修改整理")}</button>
            <button disabled={busy} onClick={()=>setMode('remove')}><Trash2 size={15}/>{uiText("移出项目")}</button></>}
        </div>
        {around&&<section className="wk-context"><h3>{uiText("原文中的位置")}</h3>
          <small>{uiText("第") + " "}{around.offset+1}–{around.end_offset}{" " + uiText("个字符 · 高亮为本次选段与该窗口重合的部分")}</small>
          <pre>{points.slice(0,item.start-around.offset).join('')}<mark ref={mark}>{points.slice(item.start-around.offset,item.end-around.offset).join('')}</mark>{points.slice(item.end-around.offset).join('')}</pre>
        </section>}
        <h3>{uiText("保存时的原文")}</h3>
        <ReadableCopy text={page.text}/>
        <div className="wk-actions"><small>{uiText("已读") + " "}{page.end_offset.toLocaleString()} / {page.characters.toLocaleString()}{" " + uiText("字符")}</small>
          {page.end_offset<page.characters&&<button disabled={busy} onClick={()=>void read(page)}>{busy?uiText("读取中…"):uiText("继续阅读选段")}</button>}
        </div>
      </>}
    </>}
  </WorkDialog>;
}
