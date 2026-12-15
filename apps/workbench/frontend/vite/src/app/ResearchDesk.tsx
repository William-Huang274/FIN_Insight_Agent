import { uiText } from '../i18n/locale';

import { EvidenceMap } from './EvidenceMap';
import { SupervisorReview } from './SupervisorReview';
import { DeskDocuments } from './DeskDocuments';
import {useDeskDirectory} from './projectReads';
import { useState, useRef } from 'react';
import { useSearchParams } from 'react-router';
import {
  ArrowUpRight,
  Plus,
  Database,
  GitBranch,
  SlidersHorizontal,
  Files,
  BookOpen,
  History,
  FolderOpen,
} from 'lucide-react';
import { assetRequest } from '../api/assetWorkspace';
import { dateLabel, failure, workUrl } from '../api/projectWork';
import {
  desk,
  carry,
  current,
  versions,
  keyOf,
  link,
  fragments,
  type Desk,
  type Question,
  type Relation,
} from '../api/desk';
import { WorkDialog } from './WorkDialog';
import { Scenarios } from './Scenarios';
import './desk.css';

export function DeskTabs({ project: p, view }: { project: string; view: string }) {
  const tabs = [
    ['library', uiText("知识库"), BookOpen],
    ['database', uiText("数据库"), Database],
    ['work', uiText("底稿"), Files],
    ['scenarios', uiText("模型"), SlidersHorizontal],
    ['memory', uiText("记忆"), History],
    ['network', uiText("证据网"), GitBranch],
  ] as const;
  const params = new URLSearchParams(location.search);
  const active = view==='work' && params.get('mark')==='recall' ? 'memory' : view==='ongoing'?'scenarios':view;
  const target=(v:string)=>v==='memory'?link(p,'work',{section:'items',mark:'recall'}):
    v==='work'?link(p,'work',{section:'items'}):link(p,v);
  return (
    <>
      <nav className="rd-tabs" aria-label={uiText("研究工作台")}>
        {tabs.map(([v, t, Icon]) => (
          <a key={v} aria-current={active === v ? 'page' : undefined} href={target(v)}>
            <Icon size={16} />
            {t}
          </a>
        ))}
        <details className="desk-more"><summary><FolderOpen size={16}/>{uiText("项目")}</summary><div>
          {Object.entries({overview:uiText("概览与主管纠偏"),work:uiText("会话整理"),files:uiText("项目资料"),results:uiText("报告与成果"),ongoing:uiText("持续研究"),settings:uiText("项目管理")}).map(([v,name])=><a key={v} href={link(p,v)}>{name}</a>)}
        </div></details>
      </nav>
      {active==='work'&&<nav className="rd-sub"><a href={link(p,'work',{section:'items'})}>{uiText("已整理片段")}</a><a href={link(p,'work')}>{uiText("会话整理")}</a><a href={link(p,'results')}>{uiText("报告与成果")}</a></nav>}
      {active==='memory'&&<div className="desk-caption">{uiText("项目记忆 · 当前显示允许本项目查找的片段。各次对话的摘要请在会话工作区查看。")}</div>}
      {active==='library'&&<nav className="rd-sub"><a href={link(p,'library')}>{uiText("公共知识库")}</a><a href={link(p,'files')}>{uiText("项目资料")}</a></nav>}
      {active === 'files' && (
        <nav className="rd-sub">
          <a href={link(p, 'files')}>{uiText("项目资料")}</a>
          <a href={link(p, 'results')}>{uiText("报告与成果")}</a>
          <a href="/workspace/assets?view=library">{uiText("知识库")}</a>
          <a href="/workspace/assets?view=financial-data">{uiText("财务数据库")}</a>
          <a href="/workspace/markets">{uiText("行情")}</a>
          <a href="/workspace/session?view=all">{uiText("全部研究")}</a>
        </nav>
      )}
      {active === 'scenarios' && (
        <nav className="rd-sub">
          <a href={link(p,'studio',{section:'models'})}>{uiText("模型库")}</a>
          <a href={link(p, 'scenarios',{section:'assumptions'})}>{uiText("假设与试算")}</a>
          <a href={link(p, 'database')}>{uiText("财务字段与公式")}</a>
          <a href={link(p, 'ongoing')}>{uiText("持续研究与已有模型")}</a>
        </nav>
      )}
    </>
  );
}
function rowsForAttach(d: Desk, params: URLSearchParams) {
  return fragments(d).find((x) => x.id === params.get('attach') && x.revision === Number(params.get('iv')));
}
const states: Record<string, string> = {
  open: uiText("待验证"),
  watching: uiText("跟踪中"),
  verified: uiText("已验证"),
  rejected: uiText("已否定"),
  closed: uiText("已结束"),
};
const types: Record<string, string> = {
  support: uiText("支持"),
  challenge: uiText("质疑"),
  qualify: uiText("限定"),
  verify: uiText("待验证"),
};
const blank: Question = {
  id: '',
  revision: 0,
  updated_at: '',
  title: '',
  hypothesis: '',
  conditions: [],
  review_on: null,
  status: 'open',
  reason: '',
};
type Save = (path: string, body: object, done: (row: any) => void) => void;
export function ResearchDesk({
  project: p,
  view,
  archived,
}: {
  project: string;
  view: string;
  archived: boolean;
}) {
  const [params, setParams] = useSearchParams(),
    [message, warn] = useState(''),
    [busy, wait] = useState(false);
  const [editing, edit] = useState<Question>(),
    [edge, connect] = useState<Partial<Relation>>(),
    [history, show] = useState<Relation[]>();
  const lock = useRef(false);
  const [sources,chooseSources]=useState(false);
  const {data,summary,work,indexed,error:readError,refresh}=useDeskDirectory(p,view==='scenarios',sources);
  const error=readError||message;
  const reload=()=>{warn('');refresh();};
  const save: Save = async (path, body, done) => {
    if (lock.current || archived || summary?.archived) return;
    lock.current = true;
    wait(true);
    warn('');
    try {
      const row = await assetRequest<any>(desk(p) + '/' + path, 'POST', body);
      done(row);
      reload();
    } catch (e) {
      warn(failure(e) + (" " + uiText("请核对版本，必要时刷新工作台。")));
    } finally {
      lock.current = false;
      wait(false);
    }
  };
  const alert = error && (
    <p role="alert">
      {error}{' '}
      <button type="button" onClick={() => reload()}>{uiText("重新读取")}</button>
    </p>
  );
  // Model versions are independently authorized. Only choosing a saved
  // excerpt needs the project directory, which can be much slower to assemble.
  if (view === 'scenarios' && summary) return <><section className="rd">
    {!!summary.unavailable && <p role="status">{summary.unavailable}{" " + uiText("项依据暂时无法核对，未列出相关内容。")}</p>}
    {readError&&alert}
    {!work&&!readError&&(indexed&&!sources?
      <button type="button" onClick={()=>chooseSources(true)}>{uiText("载入可选片段，关联模型依据")}</button>:
      <small role="status">{uiText("正在读取项目目录…")}</small>)}
    <Scenarios project={p} loadSources={indexed&&!sources?()=>chooseSources(true):undefined} data={{...summary,work}} ro={archived||summary.archived} save={save} busy={busy} error={readError?null:alert}/>
  </section></>;
  if (!data) return alert || <p role="status">{uiText("正在读取工作台…")}</p>;
  const d = data,
    ro = archived || d.archived,
    qs = current(d.questions),
    qId = params.get('question'),
    rev = params.get('revision');
  const q = qId
    ? d.questions.find((x) => x.id === qId && (!rev ? qs.includes(x) : String(x.revision) === rev))
    : qs[0];
  const attach = rowsForAttach(d, params);
  const choose = (x: Question) =>
    setParams({
      ...(attach ? { attach: attach.id, iv: String(attach.revision) } : {}),
      project: p,
      view: 'network',
      question: x.id,
      revision: String(x.revision),
    });
  const rows = fragments(d),
    attached = (r: Relation) => q && r.question_id === q.id && r.question_revision === q.revision;
  const confirmed = d.relations.filter((r) => attached(r) && r.status === 'confirmed'),
    suggested = d.suggestions.filter(attached);
  const item = (r: Partial<Relation>) =>
    rows.find((x) => x.id === r.item_id && x.revision === r.item_revision) ||
    (r.item_id && r.item_revision && r.id
      ? {
          id: r.item_id,
          revision: r.item_revision,
          title: '查看当时的片段 · v' + r.item_revision,
          preview: '',
        }
      : undefined);
  const origin = (id: string, version: number) =>
    d.documents?.some((x) => x.id === id)
      ? link(p, 'network', { document: id })
      : workUrl(p, id) + '&revision=' + version;
  const edgeSave = (r: Partial<Relation>, status: string) => {
    if (!q || !item(r)) return;
    save(
      'relations',
      {
        ...(r.id ? { id: r.id } : {}),
        revision: r.revision || 0,
        question_id: q.id,
        question_revision: q.revision,
        item_id: r.item_id,
        item_revision: r.item_revision,
        relation: r.relation || 'verify',
        status,
        reason: r.reason || '',
      },
      () => {
        connect(undefined);
        if (params.has('attach'))
          setParams(
            { project: p, view: 'network', question: q.id, revision: String(q.revision) },
            { replace: true },
          );
      },
    );
  };
  const draw = (r: Relation) => {
    const x = item(r),
      suggest = r.status === 'suggested';
    return (
      <button
        key={r.item_id + ':' + r.item_revision}
        className="rd-edge"
        data-relation={r.relation}
        data-suggest={suggest}
        onClick={() => {
          warn('');
          connect(r);
        }}
      >
        <small>
          {suggest ? (uiText("系统建议 ·") + " ") : ''}
          {types[r.relation]}
        </small>
        <strong>{x?.title || uiText("该版本不可用")}</strong>
        <span>{r.reason || x?.preview}</span>
      </button>
    );
  };
  return (
    <section className="rd">
      {!editing && !edge && alert}
      {view === 'overview' && <SupervisorReview project={p} data={d} archived={ro} refresh={()=>reload()}/>}
      {!!d.unavailable && <p role="status">{d.unavailable}{" " + uiText("项依据暂时无法核对，未列出相关内容。")}</p>}
      {view !== 'scenarios' && (
        <>
          <div className="rd-row">
            <h2>{view === 'overview' ? uiText("跟踪问题") : uiText("问题与依据")}</h2>
            {!ro && (
              <button onClick={() => edit(blank)}>
                <Plus size={15} />{uiText("跟踪问题")}</button>
            )}
            <a href={link(p, 'ongoing')}>{uiText("持续研究 →")}</a>
          </div>
          {view === 'overview' && (
            <div className="rd-overview">
              <section>
                <small>{uiText("当前目标")}</small>
                <p>{d.work.current_goal || d.work.project.description || uiText("还没有记录目标")}</p>
                <a href={workUrl(p)}>{uiText("查看脉络与目标变更 →")}</a>
              </section>
              <section>
                <small>{uiText("待核对")}</small>
                <p>
                  {d.suggestions.length}{" " + uiText("条证据建议 ·") + " "}{d.work.items.filter((x) => x.tracking).length}{' '}{uiText("个跟踪片段")}</p>
                <a href={link(p, 'network')}>{uiText("打开证据网 →")}</a>
              </section>
            </div>
          )}
          {view === 'overview' ? (
            qs.slice(0, 6).map((x) => (
              <a className="rd-list" key={x.id} href={link(p, 'network', { question: x.id })}>
                <b>{x.title}</b>
                <span>
                  {states[x.status]} · v{x.revision} {x.review_on && ' · ' + x.review_on + (" " + uiText("复查"))}
                  {d.suggestions.some((r) => r.question_id === x.id) && (" " + uiText("· 有新建议"))}
                </span>
              </a>
            ))
          ) : (
            <>
              {!!qs.length && (
                <div className="rd-row">
                  <label>{uiText("跟踪问题")}<select
                      value={q?.id || ''}
                      onChange={(e) => choose(qs.find((x) => x.id === e.target.value)!)}
                    >
                      {!q && (
                        <option disabled value="">{uiText("选择问题")}</option>
                      )}
                      {qs.map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.title}
                        </option>
                      ))}
                    </select>
                  </label>
                  {q && (
                    <label>{uiText("判断版本")}<select
                        value={q.revision}
                        onChange={(e) =>
                          choose(d.questions.find((x) => x.id === q.id && x.revision === +e.target.value)!)
                        }
                      >
                        {versions(d.questions)
                          .filter((x) => x.id === q.id)
                          .map((x) => (
                            <option value={x.revision} key={x.revision}>
                              v{x.revision} · {dateLabel(x.updated_at)}
                            </option>
                          ))}
                      </select>
                    </label>
                  )}
                </div>
              )}
              {params.has('attach') && (
                <div className="rd-row">
                  {attach ? (uiText("要关联的片段 ·") + " ") + attach.title : uiText("此片段已更新或不可用，请重新选择。")}
                  {q && attach && !ro && (
                    <button
                      className="pw-primary"
                      onClick={() =>
                        connect(
                          d.relations.find(
                            (r) =>
                              attached(r) && r.item_id === attach.id && r.item_revision === attach.revision,
                          ) || { item_id: attach.id, item_revision: attach.revision, relation: 'verify' },
                        )
                      }
                    >{uiText("关联到当前判断")}</button>
                  )}
                </div>
              )}
              {qId && !q && <p role="alert">{uiText("这个问题版本暂不可读。")}</p>}
              {q && (
                <>
                  <EvidenceMap>
                    <section>
                      <h3>{uiText("已确认的关系 ·") + " "}{confirmed.length}</h3>
                      {confirmed.map(draw)}
                      {!ro && <button onClick={() => connect({ relation: 'verify' })}>{uiText("＋ 关联片段")}</button>}
                      <a href={workUrl(p)}>{uiText("整理会话片段 →")}</a>
                    </section>
                    <article>
                      <small>
                        {states[q.status]}{" " + uiText("· 判断 v")}{q.revision}
                      </small>
                      <h2>{q.title}</h2>
                      <p>{q.hypothesis}</p>
                      {!!q.conditions.length && (
                        <>
                          <b>{uiText("验证条件")}</b>
                          <ul>
                            {q.conditions.map((x, i) => (
                              <li key={i}>{x}</li>
                            ))}
                          </ul>
                        </>
                      )}
                      {q.review_on && <p>{uiText("复查日") + " "}{q.review_on}</p>}
                      {q.reason && <small>{q.reason}</small>}
                      {!ro && (
                        <div className="rd-row">
                          {qs.includes(q) && (
                            <button onClick={() => edit({ ...q, reason: '' })}>{uiText("修订判断")}</button>
                          )}
                          <a href={carry(p, { ...q, kind: 'question' })}>{uiText("带入会话 ↗")}</a>
                        </div>
                      )}
                    </article>
                    <section>
                      <h3>{uiText("待确认的建议 ·") + " "}{suggested.length}</h3>
                      {suggested.map(draw)}
                      <small>{uiText("虚线表示系统建议。确认关系只整理这一版的依据。")}</small>
                    </section>
                  </EvidenceMap>
                  <h3>{uiText("相关模型与假设")}</h3>
                  {d.models
                    .filter((m) => m.question_id === q.id && m.question_revision === q.revision)
                    .map((m) => (
                      <a
                        className="rd-list"
                        key={keyOf(m)}
                        href={link(p, 'scenarios', { model: m.id, revision: String(m.revision) })}
                      >
                        {m.title} · v{m.revision} ↗
                      </a>
                    ))}
                  <a href={link(p, 'scenarios', { question: q.id, qv: String(q.revision), new: '1' })}>{uiText("打开研究模型 →")}</a>
                  <details>
                    <summary>{uiText("已忽略或解除")}</summary>
                    {d.relations
                      .filter((r) => attached(r) && r.status !== 'confirmed')
                      .map((r) => (
                        <button key={r.id} onClick={() => connect(r)}>
                          {r.status === 'ignored' ? uiText("已忽略") : uiText("已解除")} · {item(r)?.title || uiText("来源不可用")}
                        </button>
                      ))}
                  </details>
                </>
              )}
            </>
          )}
          {!qs.length && (
            <p>{uiText("写下一个想持续验证的判断，再把会话片段和资料连到它。复查日只作记录，不会自动运行。")}</p>
          )}
          {view === 'network' && (
            <DeskDocuments
              project={p}
              items={d.documents || []}
              id={params.get('document')}
              ro={ro}
              reload={() => reload()}
              close={() => {
                const next = new URLSearchParams(params);
                next.delete('document');
                setParams(next);
              }}
            />
          )}
          {editing && (
            <WorkDialog
              title={editing.id ? uiText("保存为下一版判断") : uiText("新增跟踪问题")}
              caption={uiText("旧版本及关系保留，新的判断需重新核对依据")}
              locked={busy}
              close={() => edit(undefined)}
            >
              <form
                className="rd rd-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  const { id, revision, title, hypothesis, review_on, status, reason } = editing;
                  save(
                    'questions',
                    {
                      revision,
                      title,
                      hypothesis,
                      review_on,
                      status,
                      reason,
                      ...(id ? { id } : {}),
                      conditions: editing.conditions.map((x) => x.trim()).filter(Boolean),
                    },
                    (x) => {
                      edit(undefined);
                      choose(x);
                    },
                  );
                }}
              >
                <label>{uiText("问题")}<input
                    required
                    maxLength={160}
                    value={editing.title}
                    onChange={(e) => edit({ ...editing, title: e.target.value })}
                  />
                </label>
                <label>{uiText("当前假设")}<textarea
                    maxLength={3000}
                    value={editing.hypothesis}
                    onChange={(e) => edit({ ...editing, hypothesis: e.target.value })}
                  />
                </label>
                <label>{uiText("验证条件，每行一条")}<textarea
                    value={editing.conditions.join('\n')}
                    onChange={(e) => edit({ ...editing, conditions: e.target.value.split('\n') })}
                  />
                </label>
                <div className="rd-row">
                  <label>{uiText("复查日")}<input
                      type="date"
                      value={editing.review_on || ''}
                      onChange={(e) => edit({ ...editing, review_on: e.target.value || null })}
                    />
                  </label>
                  <label>{uiText("判断状态")}<select
                      value={editing.status}
                      onChange={(e) => edit({ ...editing, status: e.target.value })}
                    >
                      {Object.entries(states).map(([k, t]) => (
                        <option key={k} value={k}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label>{uiText("判断依据或修订理由")}<textarea
                    maxLength={1000}
                    value={editing.reason}
                    onChange={(e) => edit({ ...editing, reason: e.target.value })}
                  />
                </label>
                {alert}
                <button className="pw-primary" disabled={busy}>{uiText("保存问题")}</button>
              </form>
            </WorkDialog>
          )}
          {edge && q && (
            <WorkDialog
              title={uiText("核对证据关系")}
              caption={q.title + ' · v' + q.revision}
              locked={busy}
              close={() => connect(undefined)}
            >
              <div className="rd rd-form">
                {!edge.id && edge.status !== 'suggested' && (
                  <label>{uiText("固定版本的片段")}<select
                      value={item(edge) ? keyOf(item(edge)!) : ''}
                      onChange={(e) => {
                        const x = rows.find((i) => keyOf(i) === e.target.value);
                        const old = d.relations.find(
                          (r) => attached(r) && r.item_id === x?.id && r.item_revision === x?.revision,
                        );
                        connect(old || { ...edge, item_id: x?.id, item_revision: x?.revision });
                      }}
                    >
                      <option value="">{uiText("选择已整理片段")}</option>
                      {rows.map((x) => (
                        <option key={keyOf(x)} value={keyOf(x)}>
                          {x.title} · v{x.revision}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {item(edge) && (
                  <>
                    <strong>{item(edge)?.title}</strong>
                    <p>{item(edge)?.preview}</p>
                    <a href={origin(edge.item_id!, edge.item_revision!)} target="_blank" rel="noopener">{uiText("核对固定原文 ↗")}</a>
                  </>
                )}
                {edge.status === 'suggested' && <small>{uiText("系统建议，尚未确认")}</small>}
                <label>{uiText("它与假设的关系")}<select
                    disabled={ro}
                    value={edge.relation}
                    onChange={(e) => connect({ ...edge, relation: e.target.value })}
                  >
                    {Object.entries(types).map(([k, t]) => (
                      <option key={k} value={k}>
                        {t}
                      </option>
                    ))}
                  </select>
                </label>
                <label>{uiText("依据与适用条件")}<textarea
                    readOnly={ro}
                    maxLength={1000}
                    value={edge.reason || ''}
                    onChange={(e) => connect({ ...edge, reason: e.target.value })}
                  />
                </label>
                {alert}
                <div className="rd-row">
                  {!ro && item(edge) && (
                    <>
                      <button
                        className="pw-primary"
                        disabled={busy}
                        onClick={() => edgeSave(edge, 'confirmed')}
                      >{uiText("确认关系")}</button>
                      {edge.status === 'suggested' && (
                        <button disabled={busy} onClick={() => edgeSave(edge, 'ignored')}>{uiText("忽略建议")}</button>
                      )}
                      {edge.status === 'confirmed' && (
                        <button disabled={busy} onClick={() => edgeSave(edge, 'removed')}>{uiText("解除关系")}</button>
                      )}
                    </>
                  )}
                  {edge.id && (
                    <button
                      onClick={() =>
                        assetRequest<{ items: Relation[] }>(desk(p) + '/history/' + edge.id).then(
                          (x) => show(x.items),
                          (e) => warn(failure(e)),
                        )
                      }
                    >{uiText("变更记录")}</button>
                  )}
                </div>
              </div>
            </WorkDialog>
          )}
          {history && (
            <WorkDialog title={uiText("关系变更")} caption={uiText("由新至旧")} close={() => show(undefined)}>
              {history.map((x) => (
                <p key={x.revision}>
                  {dateLabel(x.updated_at)} ·{' '}
                  {
                    ({ confirmed: '确认', ignored: '忽略', removed: '解除' } as Record<string, string>)[
                      x.status
                    ]
                  }{' '}
                  · {types[x.relation]}　{x.reason}
                </p>
              ))}
            </WorkDialog>
          )}
        </>
      )}
    </section>
  );
}
