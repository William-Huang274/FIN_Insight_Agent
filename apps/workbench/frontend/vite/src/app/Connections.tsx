import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';
import {Activity,ArrowDownUp,Check,Cpu,Database,KeyRound,Plus,RefreshCw,Trash2} from 'lucide-react';
import {useModelAccess} from './ModelAccessContext';
import {PersonalResearchKey} from './PersonalResearchKey';
import {amount} from '../api/modelAccess';

import {EmbeddingCheck,reindex,type ProfileDiagnostics} from './EmbeddingCheck';

const roles=[
  ['chat',uiText("大语言模型"),uiText("对话与分析"),Cpu],
  ['embedding',uiText("向量模型"),uiText("文本相似度"),Database],
  ['rerank',uiText("重排模型"),uiText("候选资料排序"),ArrowDownUp]
] as const;
type Role=typeof roles[number][0];
type Profile=ProfileDiagnostics&{balance_supported?:boolean;role:Role;model:string;url:string;name:string;id?:string;rev?:number;active?:boolean};
type Endpoint={label:string;url:string;models:Partial<Record<Role,string>>};
type Registry={items:Profile[];enabled:boolean;proxy:boolean;personal_key:boolean;endpoints:Endpoint[]};
type Receipt={parameters?:Record<string,number>;operation:string;status:string;note:string;checked:string;route?:string;http?:number;first_ms?:number;elapsed_ms?:number;models?:string[];tokens?:number;answer?:string;scores?:number[];usable?:boolean;balances?:{currency:string;total:string;granted?:string;topped_up?:string}[]};
type Intent='save'|'delete'|'activate'|'probe'|'sample'|'balance'|'personal'|'trial';
const root='/api/v1/model-access/connections';
async function request(op?:Intent,body?:object,signal?:AbortSignal){
  const res=await fetch(op?root+'/'+op:root,{signal,method:op?'POST':'GET',redirect:'error',cache:'no-store',credentials:'same-origin',
    headers:op?{'X-Workbench-Request':'1','Content-Type':'application/json'}:{},body:body&&JSON.stringify(body)});
  const value=await res.json().catch(()=>null);
  if(!res.ok||!value||(!op&&!Array.isArray(value.items)))throw Error(typeof value?.detail==='string'?value.detail:uiText("无法读取连接，请检查工作台版本与登录状态。"));
  return value;
}

function Report({row,role}:{row:Receipt;role:Role}){
  return <div className="cn-result" role="status" data-state={row.status}>
    <div><strong>{row.note}</strong> <small>{new Date(row.checked).toLocaleTimeString()} {row.route==='proxy'?uiText("代理"):row.route?uiText("直连"):''} {row.http?'HTTP '+row.http:''}</small></div>
    {row.elapsed_ms!=null&&<small>{row.first_ms!=null?(uiText("响应头") + " ")+row.first_ms+' ms · ':''}{uiText("请求总时长") + " "}{row.elapsed_ms} ms {row.tokens!=null?' · '+row.tokens+' tokens':''}</small>}
    {row.parameters&&<small>{uiText("目录标称 ·") + " "}{Object.entries(row.parameters).map(([key,value])=>(({dimensions:'向量维度',embedding_dimension:'向量维度',context_length:'上下文长度',max_input_tokens:'输入上限',max_output_tokens:'输出上限'} as Record<string,string>)[key]||key)+' '+value).join(' · ')}</small>}
    {row.usable===false&&<strong>{uiText("发行方当前不可用")}</strong>}
    {row.balances?.map(b=><div key={b.currency}><b>{amount(b.total,b.currency)}</b>
      {b.granted!=null&&<small>{uiText("赠送") + " "}{amount(b.granted,b.currency)}{" " + uiText("· 充值") + " "}{amount(b.topped_up,b.currency)}</small>}</div>)}
    {row.answer&&<p>{row.answer}</p>}
    {row.scores&&<p>{role==='embedding'?uiText("余弦相似度"):uiText("相关性评分")}　A {row.scores[0]}　B {row.scores[1]}</p>}
    {row.models?.length?<details><summary>{uiText("目录中的模型 ·") + " "}{row.models.length}</summary><div className="cn-list">{row.models.map(m=><code key={m}>{m}</code>)}</div></details>:null}
    {row.status==='failed'&&['sample','trial'].includes(row.operation)&&<small>{uiText("请求可能已计费，请先核对发行方账单。系统不会重发。")}</small>}
  </div>
}
export default function Connections({project}:{project?:string}){
  const {invalidate}=useModelAccess();
  const [data,load]=useState<Registry>(),[role,choose]=useState<Role>('chat');
  const [form,edit]=useState<Profile>(),[secret,key]=useState(''),[busy,setBusy]=useState(''),[error,fail]=useState('');
  const [records,record]=useState<Record<string,Receipt>>({}),[message,tell]=useState('');
  const [selected,pick]=useState(''),[proxy,route]=useState(false);
  const [question,ask]=useState(''),[first,a]=useState(''),[second,b]=useState('');
  const [confirm,requireConfirm]=useState<Intent>();
  const locked=useRef(false);
  useEffect(()=>{
    let ready=true;
    request().then(v=>{if(ready)load(v)}).catch(e=>{if(ready)fail(e.message)});
    return ()=>{ready=false};
  },[]);
  const list=data?.items.filter(x=>x.role===role)||[];
  const item=list.find(x=>x.id===selected)||list.find(x=>x.active)||list[0];
  const endpoints=data?.endpoints.filter(e=>role in e.models)||[];
  const receiptKey=item?.id+'/'+item?.rev+'/';
  const background=useRef<AbortController|undefined>(undefined);
  const [balanceRevision,signalCharge]=useState(0);
  const monitor=!!item?.balance_supported&&!form;
  useEffect(()=>{
    if(!monitor||!item?.id)return;
    let alive=true,next=0,failures=0;
    const tick=async()=>{
      if(!alive||locked.current||document.hidden||!navigator.onLine||background.current||Date.now()<next)return;
      const controller=new AbortController();
      background.current=controller;
      const timeout=window.setTimeout(()=>controller.abort(),16000);
      try{
        const res=await request('balance',{id:item.id,rev:item.rev,proxy},controller.signal);
        if(alive&&!controller.signal.aborted){
          failures=res.status==='ok'?0:failures+1;
          record(old=>({...old,[receiptKey+'balance']:res}));
        }
      }catch{
        if(alive&&!locked.current){
          failures++;
          record(old=>({...old,[receiptKey+'balance']:{operation:'balance',status:'failed',note:'余额暂时无法核对，稍后自动重试。',checked:new Date().toISOString()}}));
        }
      }finally{
        clearTimeout(timeout);
        next=Date.now()+Math.min(300000,30000*2**Math.min(4,failures));
        if(background.current===controller)background.current=undefined;
      }
    };
    const timer=window.setInterval(tick,5000);
    const initial=window.setTimeout(tick,0);
    document.addEventListener('visibilitychange',tick);
    window.addEventListener('online',tick);
    return ()=>{alive=false;window.clearInterval(timer);window.clearTimeout(initial);background.current?.abort();background.current=undefined;
      document.removeEventListener('visibilitychange',tick);window.removeEventListener('online',tick)};
  },[monitor,item?.id,item?.rev,receiptKey,proxy,balanceRevision]);
  const catalog=records[receiptKey+'probe']?.models||[];
  const clear=()=>{edit(undefined);key('');fail('');tell('');requireConfirm(undefined);route(false);ask('');a('');b('')};
  const start=(e:Endpoint)=>{key('');edit({id:form?.id,rev:form?.rev,role,url:e.url,name:e.label,model:e.models[role]||''})};
  const action=async(op?:Intent)=>{
    if(locked.current)return;
    if(op==='balance')background.current?.abort();
    locked.current=true;setBusy(op||'loading');fail('');tell('');requireConfirm(undefined);
    try{
      if(op){
        const res=await request(op,op==='save'?{...form,secret:secret||undefined}:{id:item.id,rev:item.rev,proxy,confirm:true,
          ...(op==='trial'?{query:question,documents:role==='chat'?undefined:[first,second]}:{})});
        if(['sample','probe','balance','trial'].includes(op)){
          const resultKey=res.rev?item.id+'/'+res.rev+'/':receiptKey;
          record(old=>({...old,[resultKey+(op==='balance'||op==='probe'?op:'run')]:res}));
          if(res.rev)load(await request());
          if(op==='sample'||op==='trial')signalCharge(v=>v+1);
          return;
        }
        clear();pick(op==='save'?res.id:op==='personal'?item.id:'');
        if(op==='personal')invalidate();
        tell(op==='personal'?'已更新个人研究密钥。新建对话时请选择个人账户。':op==='save'?'已保存。可用「检测直连」查看模型目录。':op==='delete'?'已移除连接。':'已设为该用途的首选连接。');
      }else clear();
      load(await request());
    }catch(e){
      fail(e instanceof TypeError?uiText("未收到确认，请重新载入核对。计费请求不会自动重发。"):(e as Error).message);
    }finally{key('');locked.current=false;setBusy('')}
  };
  const personal=item?.url==='https://api.deepseek.com'&&role==='chat'&&['deepseek-v4-flash','deepseek-v4-pro','deepseek-flash'].includes(item.model);
  return <section className="cn-center" aria-label={uiText("个人 API 连接")}>
    <fieldset disabled={!!busy}>
      <div className="ma-line"><h2><KeyRound size={17}/>{uiText("个人 API 连接")}</h2><button type="button" onClick={()=>action()}><RefreshCw size={14}/>{uiText("重新载入")}</button></div>
      {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
      {!data&&!error&&<p>{uiText("读取个人配置中…")}</p>}
      {data&&!data.enabled&&<p role="alert">{uiText("当前部署未启用个人密钥存储。请先设置 FINSIGHT_PERSONAL_KEY_STORE 和 FINSIGHT_PERSONAL_KEY_FILE。")}</p>}
      {data?.enabled&&<>
        <div className="cn-roles">{roles.map(([id,name,desc,Icon])=><button key={id} type="button" aria-pressed={role===id} onClick={()=>{clear();choose(id);pick('')}}>
          <Icon size={19}/><span>{name}<small>{desc} · {data.items.filter(x=>x.role===id).length}{" " + uiText("个连接")}</small></span></button>)}</div>
        <p>{role==='chat'?uiText("个人对话和研究可绑定 DeepSeek 官方密钥。其他服务可独立问答，组织资助仍使用项目指定模型。"):uiText("可用自己的两段文本比对结果。个人连接不会上传项目内容或改写组织检索索引。")}</p>
        <div className="cn-main"><nav aria-label={uiText("已保存的连接")}>
          {list.map(r=><button type="button" key={r.id} aria-pressed={!form&&item===r} onClick={()=>{clear();pick(r.id!)}}><span>{r.name}{r.active?(" " + uiText("· 首选")):''}<small>{r.model}</small></span></button>)}
          <button type="button" className="cn-add" onClick={()=>{clear();start(endpoints[0]);edit(prev=>({...prev!,id:undefined,rev:undefined}))}}><Plus size={15}/>{uiText("添加连接")}</button>
        </nav><div className="cn-detail">
        {form?<form onSubmit={ev=>{ev.preventDefault();void action('save')}}>
          <h3>{form.id?uiText("编辑连接"):uiText("添加")+roles.find(r=>r[0]===role)![1]}</h3>
          <label>{uiText("服务地址")}<select value={form.url} onChange={ev=>start(endpoints.find(v=>v.url===ev.target.value)!)}>
            {endpoints.map(v=><option key={v.url} value={v.url}>{v.label} · {v.url}</option>)}</select></label>
          {role==='embedding'&&<p className="cn-change">{form.id?uiText("修改模型或服务地址可能使旧向量无法复用。"):uiText("向量模型即使维度一样也可能不兼容。")}{reindex}</p>}
          {role==='rerank'&&<small>{uiText("只换重排模型通常无需重建向量索引。请对照测试排序效果。")}</small>}
          <div className="cn-fields"><label>{uiText("连接名称")}<input required maxLength={48} value={form.name} onChange={ev=>edit({...form,name:ev.target.value})}/></label>
          <label>{uiText("模型 ID")}<input required list="cn-models" maxLength={160} value={form.model} onChange={ev=>edit({...form,model:ev.target.value})}/></label></div>
          <datalist id="cn-models">{form.url===item?.url&&catalog.map(m=><option key={m} value={m}/>)}</datalist>
          <label>API Key<input type="password" required={!form.id||form.url!==item?.url} maxLength={512} spellCheck={false} autoComplete="off" placeholder={form.id&&form.url===item?.url?uiText("留空保留原密钥"):uiText("仅发送到工作台加密保存")} value={secret} onChange={ev=>key(ev.target.value)}/></label>
          <small>{uiText("更换地址需重新填密钥。自部署可通过 FINSIGHT_PROVIDER_ENDPOINTS 添加受信任的 HTTPS 地址。")}</small>
          <div className="cn-actions"><button className="cn-primary" type="submit">{uiText("保存连接")}</button><button type="button" onClick={clear}>{uiText("取消")}</button></div>
        </form>:item?<>
          <div className="ma-line"><h3>{item.name}</h3><div className="cn-actions">
            {!item.active&&<button type="button" onClick={()=>role==='embedding'?requireConfirm('activate'):action('activate')}>{uiText("设为首选")}</button>}
            <button type="button" onClick={()=>{clear();edit(item)}}>{uiText("编辑")}</button>
            <button type="button" aria-label={uiText("移除连接")} onClick={()=>requireConfirm('delete')}><Trash2 size={14}/></button>
          </div></div>
          <strong>{item.model}</strong><small>{item.url}</small>
          {data.proxy&&<label className="cn-route"><input type="checkbox" checked={proxy} onChange={ev=>{route(ev.target.checked);requireConfirm(undefined)}}/>{uiText("本页请求经服务器代理")}</label>}
          <div className="cn-actions"><button type="button" className="cn-primary" onClick={()=>action('probe')}><Activity size={15}/>{proxy?uiText("检测代理"):uiText("检测直连")}</button>
          {item.balance_supported!==false&&<button type="button" onClick={()=>action('balance')}>{uiText("同步发行方余额")}</button>}
          <button type="button" onClick={()=>requireConfirm('sample')}>{role==='embedding'?uiText("实测维度与延迟"):uiText("模型测速")}</button></div>
          <small>{uiText("连接检测仅读取目录。")}{role==='embedding'?uiText("目录参数仅供参考，实测需确认一次固定短句请求。"):''}{item.balance_supported?uiText("页面可见时约每 30 秒自动同步发行方余额，独立于工作台预算。"):uiText("此服务暂未接入余额查询，请查看发行方后台。")}</small>
          {role==='embedding'&&<EmbeddingCheck project={project} item={item}/>}
          {['probe','balance'].map(k=>records[receiptKey+k]&&<Report key={k} row={records[receiptKey+k]} role={role}/>)}
          {personal&&<button type="button" onClick={()=>requireConfirm('personal')}>{uiText("用于个人研究")}</button>}
          <details className="cn-trial"><summary>{role==='chat'?uiText("独立问答"):uiText("对比两段文本")}</summary>
            <label>{uiText("问题")}<input maxLength={350} value={question} onChange={ev=>{ask(ev.target.value);requireConfirm(undefined)}}/></label>
            {role!=='chat'&&<div className="cn-fields">{[first,second].map((v,i)=><label key={i}>{uiText("文本") + " "}{i?'B':'A'}<input maxLength={300} value={v} onChange={ev=>{(i?b:a)(ev.target.value);requireConfirm(undefined)}}/></label>)}</div>}
            <button type="button" disabled={!question.trim()||(role!=='chat'&&(!first.trim()||!second.trim()))} onClick={()=>requireConfirm('trial')}>{uiText("试用此连接")}</button>
          </details>
          {confirm&&<div className="cn-confirm" role="group" aria-label={uiText("确认连接操作")}>
            <p>{confirm==='activate'?uiText("仅切换个人首选，旧索引不会自动迁移。")+reindex:confirm==='delete'?uiText("移除这条连接？已复制到个人研究的密钥需在下方单独移除。"):confirm==='personal'?uiText("将这条密钥复制到个人研究并替换原密钥。个人研究将使用该账户付费，模型仍由会话选择。"):
              (confirm==='trial'?uiText("仅把刚填写的内容"):uiText("仅把固定测试短句"))+uiText("通过")+(proxy?uiText("服务器代理"):uiText("直连"))+(uiText("发给") + " ")+item.url+(" " + uiText("的") + " ")+item.model+uiText("，请求一次，可能产生个人 API 费用，不受项目限额约束。")}</p>
            <div className="cn-actions"><button type="button" className="cn-primary" onClick={()=>action(confirm)}><Check size={15}/>{uiText("确认")}{confirm==='delete'?uiText("移除"):confirm==='personal'?uiText("绑定"):confirm==='activate'?uiText("切换"):uiText("发送")}</button>
            <button type="button" onClick={()=>requireConfirm(undefined)}>{uiText("取消")}</button></div>
          </div>}
          {busy&&<small role="status">{uiText("正在处理，请稍候…")}</small>}
          {records[receiptKey+'run']&&<Report row={records[receiptKey+'run']} role={role}/>}
        </>:<div className="cn-empty"><h3>{uiText("还没有")}{roles.find(r=>r[0]===role)![1]}{uiText("连接")}</h3><p>{uiText("选择「添加连接」，填写服务地址、模型 ID 和密钥。可先检测直连，再决定是否发送计费请求。")}</p><small>{uiText("可选服务 ·") + " "}{endpoints.map(e=>e.label).join('、')}</small></div>}
        </div></div>
      </>}
    </fieldset>
    {data?.enabled&&role==='chat'&&<details className="cn-binding"><summary>{uiText("个人研究密钥 ·") + " "}{data.personal_key?uiText("已绑定"):uiText("未绑定")}</summary>
      <PersonalResearchKey configuration={{personal_keys_enabled:true,personal_key_required:false,personal_key_configured:data.personal_key}} onChange={flag=>load(old=>old&&({...old,personal_key:flag}))}/>
    </details>}
  </section>
}
