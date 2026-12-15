import { uiText, displayLocale, english } from '../i18n/locale';
import { VersionText } from './VersionText';
import ResearchMarkdown from './ResearchMarkdown';
import { useState } from 'react';
import {
  BookOpen,
  Calculator,
  ChevronDown,
  Database,
  Search,
  Activity as Pulse,
  AlertTriangle,
  FileText,
} from 'lucide-react';
import type { Event, Session } from '../api/reportSessions';
import {
  activities,
  activityState,
  elapsed,
  failed,
  generation,
  sourceLabel,
  stageLabel,
  type Activity,
} from './researchActivity';
import { itemLabel, type EvidenceItem, type TraceAction, type Trail } from './evidence';
import { EvidenceBrowser, actionSummary } from './EvidencePanel';
import { link, refKey, resolveRefs, type Ref, type Resolved } from '../api/desk';
import { failure } from '../api/projectWork';
import { WorkDialog } from './WorkDialog';
import './round-stream.css';

type Run = NonNullable<Session['runs']>[number];
type Line = {
  row?: Activity;
  a?: TraceAction;
  items: EvidenceItem[];
  bad: boolean;
  task: string;
  note?: string;
  receipts?: Event[];
};
function readableUpdate(text: string) {
  return text.replace(/^([A-Za-z][\w]*)(?=，)/, (name) => sourceLabel(name) || name);
}
type Group = { key: string; title: string; lines: Line[]; note?: string };
function linesFor(events: Event[], actions: TraceAction[], items: EvidenceItem[]) {
  const seen = new Set<string>(),
    out: Line[] = [];
  const sorted = events.every((e) => Number.isInteger(e.display_order))
    ? [...events].sort((a, b) => a.display_order! - b.display_order!)
    : events;
  const rows = activities(sorted.filter((e) => !generation(e)));
  // A stage receipt can describe the very same tool call. Keep its public
  // text with that action only when the recorded identifiers agree.
  const receipts = new Map<Activity, Event[]>(),
    attached = new Set<Activity>();
  for (const row of rows) {
    const e = row.last;
    if (
      e.kind !== 'stage' ||
      e.event !== 'tool_result' ||
      !e.call_id ||
      !e.run_id ||
      !['completed','failed','error'].includes(e.status||'') ||
      !e.objective
    )
      continue;
    const matches = rows.filter(
      (x) =>
        x.first.kind === 'tool' &&
        x.first.run_id === e.run_id &&
        x.first.call_id === e.call_id &&
        (!e.task_id || !x.first.task_id || e.task_id === x.first.task_id),
    );
    if (matches.length !== 1) continue;
    const target = matches[0];
    receipts.set(target, [...(receipts.get(target) || []), e]);
    attached.add(row);
  }
  for (const row of rows) {
    if (attached.has(row)) continue;
    const e = row.last,
      task = e.task_id || row.first.task_id || '';
    const matches =
      e.kind === 'tool' && e.run_id && e.call_id
        ? actions.filter(
            (x) =>
              x.run_id === e.run_id && x.call_id === e.call_id && (!x.task_id || !task || x.task_id === task),
          )
        : [];
    const a = matches.length === 1 && !seen.has(matches[0].id) ? matches[0] : undefined;
    if (a) seen.add(a.id);
    const note = ['task', 'stage'].includes(e.kind) ? e.objective : undefined;
    out.push({
      row,
      receipts: receipts.get(row),
      a,
      items: a ? items.filter((x) => x.action_id === a.id) : [],
      bad: failed(e) || e.event === 'failure' || a?.status === 'failed',
      task: task || a?.task_id || '',
      note,
    });
  }
  const other = actions
    .filter((a) => !seen.has(a.id))
    .map((a) => ({
      a,
      items: items.filter((x) => x.action_id === a.id),
      bad: a.status === 'failed',
      task: a.task_id || '',
    }));
  return { out, other };
}
function label(l: Line, live: boolean) {
  const { row, a, items } = l,
    e = row?.last;
  const subject = items.find((i) => i.read_url) || items[0];
  const object =
    subject &&
    [
      itemLabel(subject),
      ['calculated', 'data'].includes(subject.stage) && subject.value != null
        ? [subject.value, subject.unit].filter((x) => x != null).join(' ')
        : null,
      subject.period_end,
    ]
      .filter(Boolean)
      .join(' · ');
  const action = a
    ? actionSummary(a, items)
    : e && ['task', 'stage'].includes(e.kind)
      ? uiText("阶段更新")
      : e?.kind === 'model'
        ? e.model || uiText("研究模型")
        : sourceLabel(e?.tool) || e?.tool || uiText("执行任务");
  const state = row ? activityState(row, live) : a?.status === 'completed' ? uiText("已完成") : uiText("待核对");
  const prefix = l.bad
    ? uiText("失败") + " · "
    : row?.pending && !a
      ? state + ' · '
      : a?.status === 'completed'
        ? (english ? uiText("已完成")+' · ' : '已')
        : state + ' · ';
  return [prefix + action, object].filter(Boolean).join(' · ');
}
// Only describe a wall-clock span when every action has a recorded start and
// duration. Adding call lengths would double count parallel research.
function span(lines: Line[]) {
  const intervals = lines.map(({ row }) => {
    if (!row || row.pending || row.first.event !== 'started' || row.last.elapsed_ms == null) return;
    const start = Date.parse(row.first.recorded_at || ''),
      length = Number(row.last.elapsed_ms);
    if (Number.isFinite(start) && Number.isFinite(length) && length >= 0) return [start, start + length];
  });
  if (!intervals.length || intervals.some((x) => !x)) return '';
  const seconds = Math.round(
    (Math.max(...intervals.map((x) => x![1])) - Math.min(...intervals.map((x) => x![0]))) / 1000,
  );
  return ' · ' + formatDuration(seconds);
}

function formatDuration(seconds: number) {
  if (seconds < 1) return uiText("不足 1 秒");
  if (seconds < 60) return uiText("{0} 秒", seconds);
  return uiText("{0} 分 {1} 秒", Math.floor(seconds / 60), seconds % 60);
}

function groupsFor(lines: Line[], tasks: Session['research_tasks']) {
  const groups: Group[] = [];
  let previous = '';
  for (const [i, l] of lines.entries()) {
    const title =
      (l.task &&
        tasks?.filter((t) => t.task_id === l.task).length === 1 &&
        tasks.find((t) => t.task_id === l.task)?.objective) ||
      uiText("模型与工具活动");
    const key = [l.row?.first.call_id || l.a?.id || l.row?.first.recorded_at, i].join('/');
    if (l.note) {
      groups.push({ key, title, lines: [l], note: l.note });
      previous = '';
      continue;
    }
    if (previous !== l.task || !groups.length || groups.at(-1)?.note) groups.push({ key, title, lines: [] });
    groups.at(-1)!.lines.push(l);
    previous = l.task;
  }
  return groups;
}
export function UsedVersions({ project, refs }: { project?: string; refs?: Ref[] }) {
  const [result, set] = useState<Resolved[]>(),
    [error, warn] = useState('');
  if (!refs?.length) return null;
  return (
    <>
      <button
        className="flow-version"
        type="button"
        disabled={!project}
        onClick={() => {
          warn('');
          resolveRefs(project!, refs).then(set, (e) => warn(failure(e)));
        }}
      >{uiText("本轮指定了") + " "}{refs.length}{" " + uiText("项工作台内容 · 核对版本")}</button>
      {error && <small role="alert">{error}</small>}
      {result && (
        <WorkDialog
          title={uiText("本轮指定的版本")}
          caption={uiText("带入记录不能单独证明回答采纳了这些内容")}
          close={() => set(undefined)}
        >
          {result.map((x) => (
            <section key={refKey(x)}>
              <b>
                {x.title} · v{x.revision}
              </b>
              <VersionText project={project!} row={x} />
            </section>
          ))}
        </WorkDialog>
      )}
    </>
  );
}
function clock(iso?:string) {
  return iso&&Number.isFinite(Date.parse(iso))?new Date(iso).toLocaleTimeString(displayLocale,{hour:'2-digit',minute:'2-digit',hour12:false}):''
}
function toolOf(l:Line){return l.a?.tool||l.row?.first.tool||l.row?.last.tool||''}
function description(l:Line){
  return sourceLabel(toolOf(l))||(l.a?actionSummary(l.a,l.items):uiText("调用研究工具"))
}
function displayField(key:string, value:string){
  if(!/ (MAE|RMSE)$/.test(key)||!value.trim()||!Number.isFinite(Number(value)))return value
  return Number(value).toLocaleString(displayLocale,{maximumFractionDigits:2})
}
function fieldList(fields?:Record<string,string>){
  return fields&&Object.keys(fields).length?<dl>{Object.entries(fields).map(([key,v])=><div key={key}><dt>{key==='期间'&&fields['首格']?uiText("期间标签首格"):key}</dt><dd title={v}>{displayField(key,v)}</dd></div>)}</dl>:null
}
function ChatFlow({run,rows,extra,trail,live,project,inspect,heading}:{
  run?:Run;rows:Line[];extra:Line[];trail:Trail;live:boolean;project?:string;inspect?:()=>void;heading?:string
}){
  const [focus,choose]=useState<{a:TraceAction;item:EvidenceItem}>()
  const [expanded,set]=useState<Record<string,boolean>>({})
  const steps:{key:string;task:string;lines:Line[];note?:string}[]=[],audit:Line[]=[]
  let note=''
  for(const [i,l] of [...rows,...extra].entries()){
    const e=l.row?.last
    if(e?.kind==='stage'&&e.event==='progress'&&l.note&&(e.actor==='history'||e.actor==='conversation'&&!l.note.startsWith('正在请求保存阶段底稿')&&!l.note.startsWith('已保存阶段底稿'))){
      note=l.note!;continue
    }
    if(e&&e.kind!=='tool'){
      if(e.event!=='failure')audit.push(l)
      continue
    }
    const task=description(l),prev=steps.at(-1)
    if(!prev||prev.task!==task||toolOf(prev.lines[0])!==toolOf(l)||note&&note!==prev.note||i===rows.length)
      steps.push({key:[toolOf(l),l.row?.first.call_id||l.a?.id||i].join('/'),task,lines:[],note})
    steps.at(-1)!.lines.push(l)
    note=''
  }
  const started=run?.created_at||rows[0]?.row?.first.recorded_at
  const end=rows.at(-1)?.row?.last.recorded_at
  const derived=started&&end?Date.parse(end)-Date.parse(started):NaN
  const ms=run?.elapsed_ms??run?.usage?.elapsed_ms??derived
  const seconds=Number.isFinite(ms)&&ms>=0?Math.round(ms/1000):null
  const time=seconds===null?'':formatDuration(seconds)
  const open=(k:string)=>!!expanded[k]
  const all=steps.length>0&&steps.every(g=>open(g.key))
  if(!rows.length&&!extra.length&&!run?.desk_refs?.length&&!live&&!time)return null
  const retained=['failed','error','interrupted'].includes(run?.status||'')?
    [...rows,...extra].flatMap(line=>line.a?line.items.filter(x=>x.read_url&&x.stage!=='candidate').map(item=>({a:line.a!,item})):[]):[]
  return <section className="round-flow human-flow" aria-label={uiText("本轮研究过程")}>
    <div className="flow-meta">{heading&&<strong>{heading}</strong>}
      {clock(started)&&<time title={started}>{clock(started)}</time>}
      {live?<span role="status">{uiText("研究中")}</span>:time&&<span>{uiText("用时") + " "}{time}</span>}
      {!!steps.length&&<button type="button" aria-expanded={all} onClick={()=>{
        if(!all)inspect?.()
        set(Object.fromEntries(steps.map(g=>[g.key,!all])))
      }}>{all?uiText("收起全部动作"):uiText("展开全部动作")}</button>}
      {!!audit.length&&<details className="human-log"><summary>{uiText("运行详情")}</summary>
        {audit.map(({row,note},i)=>row&&<div key={i}><time>{clock(row.first.recorded_at)}</time>
          <span>{note?readableUpdate(note):[row.last.model||uiText("模型响应"),activityState(row,live),elapsed(row.last)].filter(Boolean).join(' · ')}</span></div>)}
      </details>}
    </div>
    <UsedVersions project={project} refs={run?.desk_refs}/>
    {!!retained.length&&<section aria-label={uiText("本轮阶段记录")} className="flow-meta">
      <span>{uiText("保留") + " "}{retained.length}{" " + uiText("项可回读材料")}</span>
      {retained.slice(-3).map(x=><button key={x.item.id} type="button" className="flow-source" onClick={()=>choose(x)}>{itemLabel(x.item)} ↗</button>)}
    </section>}
    {steps.map(g=>{
      const last=g.lines.at(-1)!,tool=toolOf(last)
      const pending=live&&g.lines.some(l=>l.row?.pending&&!l.a)
      const bad=g.lines.filter(l=>l.bad).length
      const done=last.a?.status==='completed'||!last.bad&&!last.row?.pending&&['success','completed'].includes(last.row?.last.status||'')
      const result=last.a?.result_fields
      const metric=(value:string)=>displayField('方案 MAE',value)
      const note=g.note
      const Icon=tool.includes('workbook')||tool.includes('model_copy')||tool.includes('calculat')?Calculator:
        tool.includes('search')||tool.includes('find')?Search:BookOpen
      return <section key={g.key} className="flow-group">
        {note&&<p className="human-plan">{note}</p>}
        <button type="button" className="flow-title" aria-expanded={open(g.key)} onClick={()=>{
          if(!open(g.key))inspect?.()
          set(old=>({...old,[g.key]:!old[g.key]}))
        }}>
          <Icon size={15}/><span>{g.task}</span>
          <small>{pending?uiText("进行中"):done?(bad?uiText("后续已完成"):uiText("已完成")):last.bad?uiText("未通过"):uiText("待核对")}
            {g.lines.length>1?' · '+g.lines.length+(" " + uiText("次")):''}{span(g.lines)}</small>
          {!!bad&&<small data-bad={!done}>{bad}{" " + uiText("次未通过")}</small>}<ChevronDown size={14}/>
        </button>
        {done&&result?.['回测期数']&&<small className="human-result">{uiText("已回测") + " "}{result['回测期数']}{" " + uiText("期")}{result['候选 MAE']&&result['原方案 MAE']?(" " + uiText("· 平均绝对误差") + " ")+metric(result['原方案 MAE'])+' → '+metric(result['候选 MAE']):''}</small>}
        {open(g.key)&&<ol>{g.lines.map((line,i)=>{
          const {a,row,items}=line,evt=row?.last
          const when=row?.first.recorded_at||a?.recorded_at||undefined
          const outputs=fieldList(a?.result_fields)
          const receipts=line.receipts?.map(x=>x.objective).filter(x=>x&&x!==tool)
          return <li key={i}><details className="human-call">
            <summary><span>{g.lines.length>1?(uiText("第") + " ")+(i+1)+(" " + uiText("次 ·") + " "):''}{description(line)}</span>
              <small data-bad={line.bad}>{line.bad?uiText("未通过"):a?.status==='completed'?uiText("已完成"):row?activityState(row,live):uiText("待核对")}</small>
              <time title={when}>{clock(when)} {evt&&elapsed(evt)}</time></summary>
            <div className="human-record"><b>{uiText("传入参数")}</b>
              {fieldList(a?.parameters)||<p>{trail.loading?uiText("正在核对回执…"):trail.error?uiText("回执暂不可用"):trail.more&&!a?uiText("该次回执尚未加载"):uiText("未记录可展示的参数")}</p>}
              <b>{uiText("返回结果")}</b>{outputs}
              {receipts?.map((x,k)=><p key={k}>{readableUpdate(x!)}</p>)}
              {a?.project_reads?.map((x,k)=><p key={k}>{x.title} · v{x.revision}</p>)}
              {a&&items.map(item=><button type="button" className="flow-source" key={item.id} onClick={()=>choose({a,item})}>
                {itemLabel(item)} {[item.period_end,item.value,item.unit].filter(x=>x!=null).join(' ')} ↗</button>)}
              {!outputs&&!receipts?.length&&!items.length&&!a?.project_reads?.length&&<p>{trail.loading?uiText("正在核对回执…"):line.bad?uiText("操作未通过，未记录可展示的错误说明。"):!a&&row?.pending?uiText("尚未收到结果。"):uiText("没有可展示的返回字段。")}</p>}
              <small>{uiText("工具标识") + " "}{tool||uiText("未记录")}</small>
            </div>
          </details></li>
        })}</ol>}
      </section>
    })}
    {note&&<p className="human-plan">{note}</p>}

    {steps.some(g=>open(g.key))&&trail.error&&<button type="button" className="flow-version" disabled={trail.loading} onClick={()=>trail.refresh()}>{uiText("重新读取回执")}</button>}
    {note&&<p className="human-plan">{note}</p>}
    {steps.some(g=>open(g.key))&&trail.more&&<button type="button" className="flow-version" disabled={trail.loading} onClick={()=>trail.more?.()}>{uiText("读取较早的工具回执")}</button>}
    {focus&&<EvidenceBrowser trail={trail} action={focus.a} initial={{item:focus.item}} close={()=>choose(undefined)}/>}
  </section>
}


export function RoundStream({
  conversation,inspect,
  run,
  events,
  trail,
  live = false,
  tasks,
  project,
  actions,
  heading,
  detailedFailure,
}: {
  run?: Run;
  events: Event[];
  trail: Trail;
  live?: boolean;
  tasks?: Session['research_tasks'];
  project?: string;
  actions?: TraceAction[];
  heading?: string;
  conversation?:boolean;inspect?:()=>void;
  detailedFailure?: boolean;
}) {
  const [expanded, set] = useState<Record<string, boolean>>({}),
    [focus, choose] = useState<{ a: TraceAction; item?: EvidenceItem }>();
  const items = trail.data?.items || [],
    list = actions ?? (trail.data?.actions || []).filter((a) => !!run && a.run_id === run.run_id);
  const { out, other } = linesFor(events, list, items);
  if(conversation)return <ChatFlow run={run} rows={out} extra={other} trail={trail} live={live} project={project} inspect={inspect} heading={heading}/>
  const groups = groupsFor(out, tasks);
  if (other.length)
    groups.push({
      key: 'receipts',
      title: out.length ? uiText("另有资料回执，未与具体动作配对") : uiText("资料查阅"),
      lines: other,
    });
  const activeGroup = groups.filter((g) => !g.note).at(-1);
  const open = (g: Group) => expanded[g.key] ?? (live && g === activeGroup);
  const phase = (g: Group) => {
    if (g.title !== uiText("模型与工具活动")) return g.title;
    const rows = g.lines,
      docs = rows.flatMap((l) => l.items),
      parts: string[] = [];
    for (const [stage, noun] of [
      ['candidate', uiText("项候选")],
      ['read', uiText("段原文")],
      ['data', uiText("条数据")],
      ['calculated', uiText("项计算")],
    ]) {
      const count = docs.filter((x) => x.stage === stage).length;
      if (count) parts.push(count + ' ' + noun);
    }
    return parts.length ? uiText("查阅记录") + ' · ' + parts.join(english ? ', ' : '、') : g.title;
  };
  const all = groups.filter((g) => !g.note).every(open);
  if (!groups.length && !run?.desk_refs?.length && !['failed', 'error'].includes(run?.status || ''))
    return null;
  const recordedDuration = run?.elapsed_ms;
  const saved = list.flatMap(a => items.filter(i => i.action_id === a.id && i.read_url && i.stage !== 'candidate').map(item => ({a,item})));
  const failed = list.filter(a => a.status === 'failed').length;
  const duration = recordedDuration != null ? Math.round(recordedDuration / 1000) : null;
  return (
    <section className="round-flow" aria-label={uiText("本轮研究过程")}>
      {!detailedFailure && ['failed', 'error'].includes(run?.status || '') && (
        <p data-bad>{uiText("本轮未完成，已保留可核对的记录。")}</p>
      )}
      <UsedVersions project={project} refs={run?.desk_refs} />
      {['failed','error','interrupted'].includes(run?.status || '') && list.length > 0 && (
        <section className="flow-note" aria-label={uiText("本轮阶段记录")}>
          <strong>{uiText("本轮阶段记录")}</strong>
          <p>{uiText("已载入") + " "}{list.length}{" " + uiText("项工具动作，失败") + " "}{failed}{" " + uiText("项，保留") + " "}{saved.length}{" " + uiText("项可回读材料。以下由工作台按回执整理，不能据此认定模型已收到或采纳。")}</p>
          {saved.slice(-3).map(({a,item}) => <p key={item.id}><button type="button" className="flow-source"
            onClick={() => choose({a,item})}>{itemLabel(item)}</button></p>)}
          <p>{uiText("展开本轮动作可检查其他材料和失败位置。继续前请核对尚缺的原文、计算和结论。系统不会自动重发。")}</p>
        </section>
      )}
      {!!groups.length && (
        <div className="flow-meta">
          {heading && <strong>{heading}</strong>}
          {duration !== null && (
            <span>{uiText("用时") + " "}{duration >= 60 ? Math.floor(duration / 60) + (" " + uiText("分") + " ") : ''}
              {duration % 60}{" " + uiText("秒")}</span>
          )}
          {groups.some((g) => !g.note) && (
            <button type="button" onClick={() => set(Object.fromEntries(groups.map((g) => [g.key, !all])))}>
              {all ? uiText("收起全部动作") : uiText("展开全部动作")}
            </button>
          )}
        </div>
      )}
      {groups.map((g) => {
        const problems = g.lines.filter((x) => x.bad);
        if (g.note)
          return (
            <div className="flow-note" data-bad={!!problems.length} key={g.key}>
              {problems.length ? (uiText("未完成 ·") + " ") : ''}
              <ResearchMarkdown>{readableUpdate(g.note)}</ResearchMarkdown>
            </div>
          );
        return (
          <section className="flow-group" key={g.key}>
            <button
              className="flow-title"
              type="button"
              aria-expanded={open(g)}
              onClick={() => set((old) => ({ ...old, [g.key]: !open(g) }))}
            >
              <ChevronDown size={15} />
              <span>
                {phase(g)} · {g.lines.length}{" " + uiText("项动作")}{span(g.lines)}
              </span>
              {!!problems.length && <strong>{problems.length}{" " + uiText("项失败")}</strong>}
            </button>
            {!open(g) &&
              problems.map((l, i) => (
                <p className="flow-note" data-bad key={i}>
                  {label(l, live)} {l.row?.last.objective}
                </p>
              ))}
            {open(g) && (
              <ol>
                {g.lines.map((l, i) => {
                  const { row, a, items: pieces } = l,
                    e = row?.last,
                    readable = pieces.filter((x) => x.read_url);
                  const Icon = l.bad
                    ? AlertTriangle
                    : a?.operation === 'search'
                      ? Search
                      : pieces.some((x) => x.kind === 'calculation')
                        ? Calculator
                        : pieces.some((x) => x.kind === 'financial')
                          ? Database
                          : readable.length
                            ? BookOpen
                            : e?.kind === 'model'
                              ? Pulse
                              : FileText;
                  const title = label(l, live),
                    time = e?.recorded_at || a?.recorded_at;
                  return (
                    <li key={i} data-bad={l.bad}>
                      <Icon size={15} />
                      <div>
                        {a && pieces.length ? (
                          <button
                            type="button"
                            className="flow-source"
                            title={title}
                            onClick={() => choose({ a, item: readable[0] || pieces[0] })}
                          >
                            {title} ↗
                          </button>
                        ) : (
                          <span>{title}</span>
                        )}
                        {e?.objective && <ResearchMarkdown>{readableUpdate(e.objective)}</ResearchMarkdown>}
                        {l.receipts?.map((receipt, j) => (
                          <ResearchMarkdown key={j}>{readableUpdate(receipt.objective!)}</ResearchMarkdown>
                        ))}
                        {pieces.length > 1 && (
                          <details>
                            <summary>{uiText("查看这次返回的") + " "}{pieces.length}{" " + uiText("项")}</summary>
                            {pieces.map((x) => (
                              <button type="button" key={x.id} onClick={() => choose({ a: a!, item: x })}>
                                {itemLabel(x)} · {x.read_url ? uiText("查看记录") : uiText("仅目录")}
                              </button>
                            ))}
                          </details>
                        )}
                        {a && !pieces.length && <small>{uiText("本次未取得可回读材料")}</small>}
                      </div>
                      <time title={time || ''}>
                        {(e && elapsed(e)) || (time && new Date(time).toLocaleTimeString(displayLocale))}
                      </time>
                    </li>
                  );
                })}
              </ol>
            )}
          </section>
        );
      })}
      {focus && (
        <EvidenceBrowser
          trail={trail}
          action={focus.a}
          initial={focus.item ? { item: focus.item } : undefined}
          close={() => choose(undefined)}
        />
      )}
    </section>
  );
}
