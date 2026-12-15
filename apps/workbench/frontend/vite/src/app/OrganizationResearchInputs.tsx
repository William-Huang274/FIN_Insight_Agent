import { uiText } from '../i18n/locale';
import {useEffect,useRef,useState} from 'react';
import {useSearchParams} from 'react-router';
import {businessRequest} from '../api/businessResearch';
import {assetRequest} from '../api/assetWorkspace';
import {browserOwner} from './IdentityBoundary';
import './organization-research-inputs.css';
import {SelectAnswerPassage,type SelectionTarget} from './AnswerChallenge';
import {ResearchTopicList} from './ResearchTopicList';
import {OrganizationPrepareExecution} from './OrganizationPrepareExecution';

type Resource={id:string;title:string;resource_type:string;space_name:string};
type Input={resource_id:string;title:string;resource_type:string;ref:{version_id:string;digest:string}};
type Release={release_id:string;model:string;index_digest:string;published_at:string;resource_ids:string[]};
type Draft={id:string;topic_id?:string;parent_draft_id?:string;revision_note?:string;title:string;question:string;created_at:string;manifest_digest:string;manifest:{research_as_of:string;inputs:Input[];input_selection?:{selected_resource_ids:string[];retrieval_resource_ids:string[]};retrieval_index?:Pick<Release,'release_id'|'model'|'index_digest'>}};
type Body={id:string;parent_draft_id?:string;revision_note?:string;title:string;question:string;research_as_of:string;resource_ids:string[];retrieval_release_id?:string;retrieval_resource_ids?:string[]};
type PriorExecution={draft:string;digest:string;execution:string;checkpoint?:string|null;excerpts:{version:string;text:string}[]};
export function OrganizationResearchInputs({project,prior}:{project:{id:string;role:string;archived:boolean};prior?:PriorExecution}){
  const [params,setParams]=useSearchParams(),id=prior?'':params.get('draft')||'';
  const base=`workspaces/projects/${project.id}/research-drafts`,slot=`finsight.organization-inputs:${browserOwner}:${project.id}`;
  const allowed=['manager','researcher'].includes(project.role)&&!project.archived;
  const [rows,setRows]=useState<Draft[]>([]),[detail,setDetail]=useState<Draft|null>(null),[docs,setDocs]=useState<Resource[]>([]);
  const [offset,setOffset]=useState(0),[next,setNext]=useState<number|null>(null),[docOffset,setDocOffset]=useState(0),[docNext,setDocNext]=useState<number|null>(null);
  const [title,setTitle]=useState(''),[question,setQuestion]=useState(''),[asOf,setAsOf]=useState(''),[selected,setSelected]=useState<string[]>([]);
  const [revisionNote,setRevisionNote]=useState(''),[linkTarget,setLinkTarget]=useState('');
  const [excerptIndex,setExcerptIndex]=useState(0);
  const [quote,setQuote]=useState<SelectionTarget|null>(null);
  const [keepScope,setKeepScope]=useState(true);
  const excerpt=prior?.excerpts[excerptIndex];
  const questionWithSource=prior&&quote ? [
    question.trim(),'','以下是待复核的历史判断。请独立核对本次授权原文，按截止日区分当时可知的信息。',
    '原执行 '+prior.execution+' · 保存版本 '+prior.checkpoint,
    quote.version+' · 从第 '+(quote.offset+1)+' 个字符开始',
    ...quote.quote.split('\n').map(line=>'> '+line)
  ].join('\n') : question.trim();
  const [copiedFrom,setCopiedFrom]=useState<Draft|null>(null);
  const [releases,setReleases]=useState<Release[]>([]),[releaseId,setReleaseId]=useState('');
  const [pending,setPending]=useState<Body|null>(()=>{try{return JSON.parse(sessionStorage.getItem(slot)||'null');}catch{return null;}});
  const [error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true),[revision,refresh]=useState(0);
  const generation=useRef(0),operation=useRef(false);
  useEffect(()=>{let alive=true;++generation.current;setRows([]);setDetail(null);setError('');setNotice('');setLoading(true);
    if(prior){
      if(!allowed){setLoading(false);return;}
      void businessRequest<Draft>(`${base}/${encodeURIComponent(prior.draft)}`).then(source=>{
        if(!alive)return;
        if(source.id!==prior.draft||source.manifest_digest!==prior.digest)throw Error(uiText("原对话的资料版本已变化，请重新打开对话。"));
        setCopiedFrom(source);
        setRevisionNote('从原对话另开研究。原执行编号 '+prior.execution);
        setAsOf(source.manifest.research_as_of);
        setReleaseId(source.manifest.retrieval_index?.release_id||'');
        setSelected(source.manifest.input_selection?.selected_resource_ids||source.manifest.inputs.map(i=>i.resource_id));
      }).catch(e=>{if(alive){setCopiedFrom(null);setError(e.message);}}).finally(()=>alive&&setLoading(false));
      return()=>{alive=false;++generation.current;};
    }
    (async()=>{const list=await businessRequest<{items:Draft[];next_offset:number|null}>(`${base}?offset=${offset}`);const item=id?await businessRequest<Draft>(`${base}/${id}`):null;if(alive){setRows(list.items);setNext(list.next_offset);setDetail(item);if(item){setPending(previous=>{if(previous?.id!==item.id)return previous;sessionStorage.removeItem(slot);return null;});}}})().catch(e=>{if(alive){setRows([]);setDetail(null);setError(e.message);}}).finally(()=>alive&&setLoading(false));return()=>{alive=false;++generation.current;};
  },[base,id,offset,revision,allowed,prior?.draft,prior?.digest,prior?.execution]);
  useEffect(()=>{let alive=true;setDocs([]);setDocNext(null);if(allowed)businessRequest<{items:Resource[];next_offset:number|null}>(`workspaces/projects/${project.id}/resources?offset=${docOffset}`).then(v=>{if(alive){setDocs(v.items);setDocNext(v.next_offset);}}).catch(e=>alive&&setError(e.message));return()=>{alive=false;};},[project.id,allowed,docOffset,revision]);
  useEffect(()=>{let alive=true;setReleases([]);if(allowed)businessRequest<{items:Release[]}>(`workspaces/projects/${project.id}/retrieval-releases`).then(v=>{if(alive)setReleases(v.items);}).catch(e=>alive&&setError(e.message));return()=>{alive=false;};},[project.id,allowed,revision]);
  function choose(value:string){setParams(p=>{if(prior){p.delete('execution');p.set('view','research');}if(value)p.set('draft',value);else p.delete('draft');return p;});}
  function newDraft(){if(!pending){setCopiedFrom(null);setRevisionNote('');setTitle('');setQuestion('');setAsOf('');setSelected([]);setReleaseId('');}choose('');}
  function selectResources(values:string[]){setSelected(values);if(releaseId){setReleaseId('');setNotice(uiText("资料选择已变化，请重新选择匹配的检索版本。"));}}
  async function copyDraft(){
    if(!detail||!allowed||pending||operation.current)return;
    operation.current=true;setBusy(true);setError('');setNotice('');const current=++generation.current,original=detail;
    try{
      // A loaded detail is not a continuing permission grant. Re-read before
      // copying; saving still performs the authoritative transactional checks.
      const source=await businessRequest<Draft>(`${base}/${original.id}`);
      if(current!==generation.current)return;
      if(source.id!==original.id||source.manifest_digest!==original.manifest_digest)throw Error(uiText("原研究输入版本不匹配，请刷新核对"));
      setRevisionNote('');setCopiedFrom(source);setTitle(source.title);setQuestion(source.question);setAsOf(source.manifest.research_as_of);
      setReleaseId(source.manifest.retrieval_index?.release_id||'');
      setSelected(source.manifest.input_selection?.selected_resource_ids||source.manifest.inputs.map(i=>i.resource_id));setDocOffset(0);choose('');
    }catch(e){if(current===generation.current){setDetail(null);setRows([]);setDocs([]);setSelected([]);setCopiedFrom(null);setRevisionNote('');setTitle('');setQuestion('');setAsOf('');setError((e as Error).message);}}
    finally{operation.current=false;setBusy(false);}
  }
  function abandonPending(){if(!window.confirm(uiText("仅清除本浏览器的待核对内容。服务器可能已经保存原研究输入，请先核对；此操作不会删除服务器记录。")))return;sessionStorage.removeItem(slot);setPending(null);setReleaseId('');setTitle('');setQuestion('');setAsOf('');setSelected([]);setError('');setNotice(uiText("本地待核对内容已清除；服务器原记录保留。"));}
  async function save(){if(operation.current)return;operation.current=true;setBusy(true);setError('');const current=++generation.current;
    const retrievalResources=releaseId?(releases.find(r=>r.release_id===releaseId)?.resource_ids||copiedFrom?.manifest.inputs.map(i=>i.resource_id)):keepScope?copiedFrom?.manifest.input_selection?.retrieval_resource_ids:undefined;
    // Keep every parent grant when carrying a quotation. The business service checks
    // all those immutable resources on save and on subsequent reads and dispatches.
    const inherited=quote&&copiedFrom?copiedFrom.manifest.inputs.map(i=>i.resource_id):[];
    const searchable=[...new Set([...(retrievalResources||[]),...inherited,...selected])];
    const body=pending||{id:crypto.randomUUID(),title:title.trim(),question:questionWithSource,research_as_of:asOf,resource_ids:selected,...(copiedFrom?{parent_draft_id:copiedFrom.id,revision_note:revisionNote.trim()}:{}),...(releaseId?{retrieval_release_id:releaseId}:{}),...(retrievalResources||inherited.length?{retrieval_resource_ids:searchable}:{})};
    try{sessionStorage.setItem(slot,JSON.stringify(body));setPending(body);const result=await businessRequest<Draft>(base,'POST',body);sessionStorage.removeItem(slot);if(current===generation.current){setPending(null);choose(result.id);refresh(n=>n+1);}}
    catch(e){if(current===generation.current)setError((e as Error).message+(" " + uiText("原准备内容和凭证已保留；可核对原单，或以原内容重试。")));}
    finally{operation.current=false;setBusy(false);}}
  async function verify(){if(!detail||operation.current)return;operation.current=true;setBusy(true);setNotice('');setError('');const current=++generation.current;
    try{const v=await assetRequest<{manifest_digest:string;notice:string}>(`asset-workspace/organization-projects/${project.id}/research-drafts/${detail.id}/verify`,'POST',{});
      if(current===generation.current){if(v.manifest_digest!==detail.manifest_digest)throw Error(uiText("校验结果与原研究输入不匹配"));setNotice(v.notice);}}
    catch(e){if(current===generation.current){setDetail(null);setRows([]);setDocs([]);setSelected([]);setNotice('');setError((e as Error).message);}}
    finally{operation.current=false;setBusy(false);}}
  async function linkTopic(){if(!detail||!linkTarget||!revisionNote.trim()||busy)return;setBusy(true);setError('');try{await businessRequest(`${base}/${detail.id}/topic`,'PUT',{target_draft_id:linkTarget,expected_topic_id:detail.topic_id||detail.id,revision_note:revisionNote.trim()});setLinkTarget('');setRevisionNote('');refresh(n=>n+1);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  if(prior&&(!allowed||loading||!copiedFrom))return <p role="status">{!allowed?uiText("当前项目不可新建研究。"):loading?uiText("正在核对原对话的资料权限和版本…"):error||uiText("暂时无法读取原对话的研究资料。")}</p>;
  if(prior&&pending&&pending.parent_draft_id!==prior.draft)return <p role="status">{uiText("项目里有另一份待核对的研究输入。")}<button onClick={()=>choose(pending.id)}>{uiText("先核对原记录")}</button></p>;
  return <section className="org-inputs" aria-label={uiText("组织研究输入准备")}>{!prior&&<header className="pw-title"><div><h2>{uiText("研究议题与输入")}</h2><p>{uiText("围绕议题保存问题、截止日与资料。已有研究的追问和修订在同一会话内继续，报告版本自动保留。")}</p></div><button disabled={busy} onClick={()=>refresh(n=>n+1)}>{uiText("刷新议题")}</button></header>}
    {!prior&&params.get('followExecution')&&<section className="pw-card" aria-label={uiText("追踪组织研究")}>
      <strong>{uiText("追踪新一期 · 团队共享研究")}</strong>
      <p>{uiText("请填写本期问题、截止日并选择资料，或打开本项目已有开题。保存后点击「准备研究执行」，再回到我的研究确认关联。收纳仅本人可见，团队资料和执行权限沿用项目规则。")}</p>
      <button disabled={busy} onClick={()=>setParams(p=>{p.delete('followExecution');return p;})}>{uiText("退出本次关联")}</button>
    </section>}
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}{loading&&<p role="status">{uiText("正在读取研究输入…")}</p>}
    {!prior&&params.get('followExecution')&&pending&&<p role="alert">{uiText("本项目还有一份未确认的保存请求。请先核对原请求，避免把它作为本期内容提交。")}</p>}
    {pending&&allowed&&<button disabled={busy} onClick={abandonPending}>{uiText("清除本地待核对内容")}</button>}
    <div className={prior?'org-from-conversation':'org-research-layout'}>{!prior&&<section className="pw-card"><h3>{uiText("研究议题")}</h3><ResearchTopicList rows={rows} selected={id} onChoose={choose} subtitle={r=>`截至 ${r.manifest.research_as_of}`}/>{!loading&&!error&&!rows.length&&<p>{uiText("暂无当前有权读取的研究输入。")}</p>}<div className="pw-toolbar"><button disabled={!offset||busy} onClick={()=>setOffset(Math.max(0,offset-30))}>{uiText("上一页议题")}</button><button disabled={next===null||busy} onClick={()=>next!==null&&setOffset(next)}>{uiText("下一页议题")}</button>{allowed&&<button disabled={busy} onClick={newDraft}>{uiText("新建议题")}</button>}</div></section>}
    <section className="pw-card">{id?(detail?<><h3>{detail.title}</h3><p>{detail.question}</p><p>{uiText("研究截止日期：")}{detail.manifest.research_as_of}</p>{detail.manifest.retrieval_index&&<p>{uiText("检索版本已固定：")}{detail.manifest.retrieval_index.release_id.slice(0,8)}{uiText("。后续发布不会替换本次版本。")}</p>}<p>{detail.revision_note&&uiText("本轮变化：{0}", detail.revision_note)}</p><h4>{uiText("重点资料")}</h4>{detail.manifest.inputs.filter(i=>!detail.manifest.input_selection||detail.manifest.input_selection.selected_resource_ids.includes(i.resource_id)).map(i=><p key={i.resource_id}>{i.title}<small> · {{files:'文件资料',knowledge:'知识库选取',database:'数据库快照'}[i.resource_type]}</small></p>)}{detail.manifest.input_selection&&<p>{uiText("可检索资料范围：")}{detail.manifest.input_selection.retrieval_resource_ids.length}{" " + uiText("份固定版本。检索、引用和成果读取仍检查全部资料的当前权限。")}</p>}<details><summary>{uiText("全部固定版本与核对信息")}</summary><p style={{overflowWrap:'anywhere'}}>{uiText("研究输入摘要：")}{detail.manifest_digest}</p>{detail.manifest.inputs.map(i=><p key={i.resource_id} style={{overflowWrap:'anywhere'}}>{i.title}：{i.ref.version_id} · {i.ref.digest}</p>)}</details>{allowed&&<div className="pw-toolbar"><button disabled={busy} onClick={()=>void verify()}>{uiText("重新校验权限与原件")}</button><button disabled={busy||!!pending} onClick={()=>void copyDraft()}>{uiText("创建同议题实验分支")}</button></div>}{allowed&&<details><summary>{uiText("整理到已有研究议题")}</summary><p>{uiText("只关联议题，不合并运行、覆盖原稿或调用模型。后续普通追问请在已有会话中继续；仅改变输入或做独立实验时创建分支。")}</p><label>{uiText("归入议题")}<select aria-label={uiText("归入议题")} value={linkTarget} onChange={e=>setLinkTarget(e.target.value)}><option value="">{uiText("选择已有研究")}</option>{rows.filter(r=>r.id!==detail.id).map(r=><option value={r.id} key={r.id}>{r.title} · {r.manifest.research_as_of}</option>)}</select></label><label>{uiText("这项研究与其他版本的区别")}<textarea aria-label={uiText("本轮变化说明")} value={revisionNote} maxLength={1000} onChange={e=>setRevisionNote(e.target.value)}/></label><button disabled={busy||!linkTarget||!revisionNote.trim()} onClick={()=>void linkTopic()}>{uiText("保存议题关联")}</button></details>}<p className="pw-muted">{uiText("校验仅反映本次请求时的状态，不是未来启动许可。没有创建研究运行，也没有调用模型。")}</p>{allowed&&<OrganizationPrepareExecution key={detail.id} project={project.id} draft={detail.id} digest={detail.manifest_digest}/>}</>:!loading&&<p>{uiText("研究输入不可读取；请刷新核对当前权限。")}</p>):allowed?<form className="pw-settings" onSubmit={e=>{e.preventDefault();void save();}}><h3>{prior?uiText("从这次对话新建研究"):uiText("准备研究输入")}</h3>{prior&&copiedFrom&&<><p>{uiText("新研究保存在当前组织项目中，具备对应资料权限的项目成员可以查看。请写下新问题，并核对沿用的资料和截止日期。")}</p><details><summary>{uiText("查看原问题")}</summary><p>{copiedFrom.question}</p></details><p>{uiText("原对话和回答保留在原处。你可以选取一段旧判断随新问题提交，助手会依据本次选材重新取证。保存不会调用模型，新研究启动时会单独核对额度。")}</p></>}{copiedFrom&&!pending&&<aside aria-label={uiText("复制的研究输入")}>{!prior&&<p>{uiText("基于「")}{copiedFrom.title}{uiText("」创建新研究输入。请核对问题与截止日期，保存时会重新检查资料权限。")}</p>}<p>{uiText("沿用原单的固定资料版本，不自动替换为最新版本。")}</p>{copiedFrom.manifest.inputs.filter(i=>selected.includes(i.resource_id)).map(i=><p key={i.resource_id}>{i.title} <button type="button" disabled={busy} onClick={()=>selectResources(selected.filter(id=>id!==i.resource_id))}>{uiText("移除") + " "}{i.title}</button></p>)}</aside>}{pending&&<div role="status"><p>{uiText("上次提交待核对：")}{pending.title}</p><button type="button" onClick={()=>choose(pending.id)}>{uiText("核对原研究输入")}</button><p>{uiText("原内容已固定；以相同凭证重试不会创建第二份。")}</p></div>}
      <fieldset disabled={busy||!!pending}>
        {prior?.checkpoint&&excerpt&&<section className="org-quote">
          <label>{uiText("从原对话选取内容（可选）")}<select value={excerptIndex} onChange={e=>setExcerptIndex(Number(e.target.value))}>
            {prior.excerpts.map((item,i)=><option key={i} value={i}>{item.version} · {item.text.slice(0,40)}</option>)}
          </select></label>
          <SelectAnswerPassage key={excerptIndex} text={excerpt.text} version={excerpt.version} forResearch onChoose={setQuote}/>
          {quote&&<><p>{uiText("将随新问题发送以下选段及原版本。为保留原有权限限制，本次检索范围会包含原对话的全部资料。")}</p>
            <blockquote>{quote.quote}</blockquote><button type="button" onClick={()=>setQuote(null)}>{uiText("移除选段")}</button></>}
          {questionWithSource.length>16000&&<p role="alert">{uiText("问题和选段合计超过 16000 字，请缩短后再保存。")}</p>}
        </section>}
        {prior&&copiedFrom?.manifest.input_selection&&!quote&&!releaseId&&<label>
          <input type="checkbox" checked={keepScope} onChange={e=>setKeepScope(e.target.checked)}/>{uiText("沿用原对话的检索范围（")}{copiedFrom.manifest.input_selection.retrieval_resource_ids.length}{" " + uiText("份，包含未勾选为重点的资料）。取消后仅检索本次重点资料。")}</label>}
        {copiedFrom&&<label>{uiText("本轮变化说明")}<textarea required maxLength={1000} value={revisionNote} onChange={e=>setRevisionNote(e.target.value)} placeholder={uiText("例如：延长研究截止日，或检验新的检索配置；原会话与成果保留")}/></label>}<label>{uiText("议题名称")}<input required maxLength={120} value={title} onChange={e=>setTitle(e.target.value)}/></label><label>{uiText("研究问题")}<textarea required minLength={10} maxLength={16000} rows={4} value={question} onChange={e=>setQuestion(e.target.value)}/></label><label>{uiText("研究截止日期")}<input required type="date" value={asOf} onChange={e=>setAsOf(e.target.value)}/></label>{releases.length>0&&<label>{uiText("检索版本")}<select aria-label={uiText("检索版本")} value={releaseId} onChange={e=>setReleaseId(e.target.value)}><option value="">{uiText("暂不绑定检索索引")}</option>{releases.map(r=><option key={r.release_id} value={r.release_id} disabled={selected.some(id=>!r.resource_ids.includes(id))}>{r.published_at.slice(0,16)} · {r.resource_ids.length}{" " + uiText("份可检索资料")}</option>)}</select><small>{uiText("选择覆盖重点资料的已发布检索范围。保存后固定全部候选版本，旧研究不跟随新发布。")}</small></label>}<p>{uiText("从已关联且可读取的项目资料中选择重点资料，已选") + " "}{selected.length}/12。</p>{docs.map(d=><label key={d.id}><input type="checkbox" checked={selected.includes(d.id)} disabled={!selected.includes(d.id)&&selected.length>=12} onChange={e=>selectResources(e.target.checked?[...selected,d.id]:selected.filter(v=>v!==d.id))}/>{d.title} · {d.space_name}</label>)}<div className="pw-toolbar"><button type="button" disabled={!docOffset} onClick={()=>setDocOffset(Math.max(0,docOffset-30))}>{uiText("上一页可选资料")}</button><button type="button" disabled={docNext===null} onClick={()=>docNext!==null&&setDocOffset(docNext)}>{uiText("下一页可选资料")}</button></div></fieldset>
      <p className="pw-muted">{uiText("研究输入归项目管理；阅读它仍需要重点资料及检索范围内全部资料的当前权限。保存不确认原件可用，请在详情中执行校验。")}</p><button className="pw-primary" disabled={busy||!!(pending&&params.get('followExecution'))||(!pending&&(!title.trim()||question.trim().length<10||questionWithSource.length>16000||!asOf||!selected.length))}>{pending?uiText("以原内容重试保存"):prior?uiText("保存新研究，选择运行方式"):uiText("保存研究输入")}</button></form>:<p>{uiText("只读成员可以查看有权读取的研究输入；归档项目不能创建或校验研究输入。")}</p>}</section></div>
  </section>;
}
