import { uiText, displayLocale } from '../i18n/locale';
import { useEffect, useRef, useState } from 'react';
import { assetRequest } from '../api/assetWorkspace';
import {
  desk,
  fragments,
  getDesk,
  keyOf,
  link,
  refOnly,
  type Desk,
  type Ref,
  type Version,
} from '../api/desk';
import { failure, type WorkItem } from '../api/projectWork';
import { ReadingLink } from './ResearchMarkdown';
import './supervisor-review.css';

const labels = { method: uiText("方法指导"), evidence: uiText("证据纠错"), objection: uiText("提出异议"), other: uiText("其他意见") };
type Category = keyof typeof labels;
export type Review = Version & {
  category: Category;
  status: 'active' | 'withdrawn';
  comment: string;
  reason: string;
  item_id: string;
  item_revision: number;
  original_title: string;
  original_url: string;
  evidence: (Ref & { title: string; url: string })[];
};
type Edit = {
  mode: 'add' | 'change' | 'withdraw';
  row?: Review;
  target: string;
  category: Category;
  comment: string;
  reason: string;
  evidence: Ref[];
};

function Opinion({ row }: { row: Review }) {
  return (
    <div className="sv-opinion">
      <small>
        {labels[row.category]}{" " + uiText("· 第") + " "}{row.revision}{" " + uiText("版 ·") + " "}{row.status === 'withdrawn' ? uiText("已撤销") : uiText("记录时有效")}{' '}
        · {new Date(row.updated_at).toLocaleString(displayLocale)}
      </small>
      <strong>
        <ReadingLink href={row.original_url}>
          {row.original_title}{" " + uiText("· 原判断 v")}{row.item_revision}
        </ReadingLink>
      </strong>
      <p>{row.comment}</p>
      <p>
        <b>{row.status === 'withdrawn' ? uiText("撤销理由") : uiText("理由")}</b>　{row.reason}
      </p>
      {row.evidence.map((e) => (
        <div key={keyOf(e)}>{uiText("附证")}<ReadingLink href={e.url}>
            {e.title} · v{e.revision}
          </ReadingLink>
        </div>
      ))}
    </div>
  );
}

export function ItemReview({
  project,
  item,
  archived,
}: {
  project: string;
  item: WorkItem;
  archived: boolean;
}) {
  const [open, set] = useState(() => new URLSearchParams(location.search).get('review') === '1'),
    [data, show] = useState<Desk>(),
    [error, warn] = useState(''),
    [tick, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    if (open)
      getDesk(project).then(
        (x) => {
          if (live) {
            show(x);
            warn('');
          }
        },
        (e) => {
          if (live) {
            show(undefined);
            warn(failure(e));
          }
        },
      );
    return () => {
      live = false;
    };
  }, [open, project, tick]);
  return (
    <>
      <button type="button" aria-expanded={open} onClick={() => set(!open)}>
        {open ? uiText("收起主管纠偏") : uiText("主管纠偏与修订记录")}
      </button>
      {open &&
        (error ? (
          <p role="alert">
            {error}
            <button onClick={() => refresh((x) => x + 1)}>{uiText("重查")}</button>
          </p>
        ) : data ? (
          <SupervisorReview
            project={project}
            data={data}
            fixed={item}
            archived={archived}
            refresh={() => refresh((x) => x + 1)}
          />
        ) : (
          <p>{uiText("正在核对原判断…")}</p>
        ))}
    </>
  );
}

export function SupervisorReview({
  project: p,
  data: d,
  archived,
  refresh,
  fixed,
}: {
  project: string;
  data: Desk;
  archived: boolean;
  refresh: () => void;
  fixed?: WorkItem;
}) {
  const rows = (d.corrections || []).filter((r) => !fixed || r.item_id === fixed.id);
  const [open, set] = useState(!!fixed),
    [form, edit] = useState<Edit>(),
    [history, show] = useState<Review[]>(),
    [busy, wait] = useState(false),
    [error, warn] = useState(''),
    [notice, tell] = useState('');
  const lock = useRef(false);
  const ro = archived || d.archived;
  const originals = fixed ? [fixed] : d.work.items;
  const active = rows.filter((r) => r.status === 'active').length;
  function start(mode: Edit['mode'], row?: Review) {
    warn('');
    tell('');
    show(undefined);
    set(true);
    edit({
      mode,
      row,
      target: row ? row.item_id + ':' + row.item_revision : fixed ? keyOf(fixed) : '',
      category: row?.category || 'method',
      comment: row?.comment || '',
      reason: '',
      evidence: row?.evidence.map(refOnly) || [],
    });
  }
  async function versions(row: Review) {
    show(undefined);
    warn('');
    wait(true);
    try {
      const result = await assetRequest<{ items: Review[] }>(
        desk(p) + '/history/' + encodeURIComponent(row.id),
      );
      if (!result.items.length || result.items.some((r) => r.id !== row.id))
        throw Error(uiText("无法核对该条意见的历史。"));
      show(result.items);
    } catch (e) {
      warn(failure(e));
      refresh();
    } finally {
      wait(false);
    }
  }
  async function save() {
    if (!form || ro || lock.current) return;
    const { row, category, reason, comment, evidence, mode } = form;
    const source = originals.find((x) => keyOf(x) === form.target);
    if (!row && !source) {
      warn(uiText("请先选择原判断。"));
      return;
    }
    lock.current = true;
    wait(true);
    warn('');
    tell('');
    try {
      const saved = await assetRequest<Version>(desk(p) + '/corrections', 'POST', {
        id: row?.id,
        revision: row?.revision || 0,
        item_id: row?.item_id || source!.id,
        item_revision: row?.item_revision || source!.revision,
        category,
        reason,
        comment,
        evidence: evidence.map(refOnly),
        status: mode === 'withdraw' ? 'withdrawn' : 'active',
      });
      if (!saved.id || (row && saved.id !== row.id) || saved.revision !== (row?.revision || 0) + 1)
        throw Error(uiText("未能核对保存回执，请刷新查看记录。"));
      edit(undefined);
      show(undefined);
      tell(
        mode === 'withdraw'
          ? '已撤销，原判断和历版意见保留。'
          : '已记录第 ' + saved.revision + ' 版意见，原判断保持不变。',
      );
      refresh();
    } catch (e) {
      warn(failure(e) + (" " + uiText("请核对最新记录。未自动重试。")));
      refresh();
    } finally {
      wait(false);
      lock.current = false;
    }
  }
  const choices = fragments(d).filter((x) => x.id !== form?.target.split(':')[0]);
  const older = form?.row?.evidence.filter((e) => !choices.some((x) => keyOf(x) === keyOf(e))) || [];
  const withdrawing = form?.mode === 'withdraw';
  return (
    <section className="sv-review" aria-label={uiText("研究主管纠偏")}>
      <header>
        <button type="button" aria-expanded={open} onClick={() => set(!open)}>{uiText("主管纠偏 ·") + " "}{active}{" " + uiText("条现行意见") + " "}{open ? '⌃' : '⌄'}
        </button>
        {!ro && !form && (
          <button type="button" onClick={() => start('add')}>{uiText("＋ 记录纠偏")}</button>
        )}
      </header>
      {open && (
        <>
          <p>{uiText("先将回答中需要复核的判断整理成项目片段。每项意见单独留版，原答不变，也不会自动采纳。后续研究仅在权限、历史设置和资料截止日允许时参考。")}</p>
          {!fixed && <a href={link(p, 'work')}>{uiText("从会话整理原判断或证据 →")}</a>}
          {notice && <p role="status">{notice}</p>}
          {error && <p role="alert">{error}</p>}
          {form && !ro && (
            <div className="sv-editor">
              <h3>{withdrawing ? uiText("撤销这条意见") : form.row ? uiText("修订主管意见") : uiText("记录一条主管意见")}</h3>
              {form.row ? (
                <Opinion row={form.row} />
              ) : fixed ? (
                <strong>{uiText("原判断 ·") + " "}{fixed.title} · v{fixed.revision}
                </strong>
              ) : (
                <label>{uiText("原判断")}<select
                    value={form.target}
                    disabled={busy}
                    onChange={(e) =>
                      edit({
                        ...form,
                        target: e.target.value,
                        evidence: form.evidence.filter((x) => x.id !== e.target.value.split(':')[0]),
                      })
                    }
                  >
                    <option value="">{uiText("选择已整理的原答片段")}</option>
                    {originals.map((x) => (
                      <option key={keyOf(x)} value={keyOf(x)}>
                        {x.title} · v{x.revision} · {x.preview?.slice(0, 60)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {!form.row && form.target && (
                <p>
                  {originals.find((x) => keyOf(x) === form.target)?.preview}{' '}
                  <ReadingLink
                    href={link(p, 'work', {
                      item: form.target.split(':')[0],
                      revision: form.target.split(':')[1],
                    })}
                  >{uiText("核对完整原判断")}</ReadingLink>
                </p>
              )}
              {!withdrawing && (
                <>
                  <label>{uiText("意见类型")}<select
                      disabled={busy}
                      value={form.category}
                      onChange={(e) => edit({ ...form, category: e.target.value as Category })}
                    >
                      {Object.entries(labels).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>{uiText("主管意见")}<textarea
                      aria-label={uiText("主管意见")}
                      disabled={busy}
                      maxLength={2000}
                      value={form.comment}
                      onChange={(e) => edit({ ...form, comment: e.target.value })}
                      placeholder={uiText("指出哪一项判断需要复核，以及建议怎样改进")}
                    />
                  </label>
                  <details>
                    <summary>{uiText("附上证据（可选，已选") + " "}{form.evidence.length}/8）</summary>
                    {!choices.length && !older.length && <p>{uiText("可先整理会话片段或在证据网摘录项目文件。")}</p>}
                    {[...older, ...choices].map((x) => {
                      const on = form.evidence.some((r) => keyOf(r) === keyOf(x));
                      return (
                        <label key={keyOf(x)} className="sv-check">
                          <input
                            type="checkbox"
                            checked={on}
                            disabled={busy || (!on && form.evidence.length >= 8)}
                            onChange={() =>
                              edit({
                                ...form,
                                evidence: on
                                  ? form.evidence.filter((r) => keyOf(r) !== keyOf(x))
                                  : [...form.evidence, { kind: 'item', id: x.id, revision: x.revision }],
                              })
                            }
                          />
                          {x.title} · v{x.revision}{' '}
                          <ReadingLink
                            href={
                              'url' in x
                                ? x.url
                                : d.documents?.some((a) => a.id === x.id)
                                  ? link(p, 'network', { document: x.id })
                                  : link(p, 'work', { item: x.id, revision: String(x.revision) })
                            }
                          >{uiText("核对")}</ReadingLink>
                        </label>
                      );
                    })}
                  </details>
                </>
              )}
              <label>
                {withdrawing ? uiText("撤销理由") : form.row ? uiText("修订理由") : uiText("理由")}
                <textarea
                  aria-label={withdrawing ? uiText("撤销理由") : form.row ? uiText("修订理由") : uiText("理由")}
                  maxLength={1000}
                  disabled={busy}
                  value={form.reason}
                  onChange={(e) => edit({ ...form, reason: e.target.value })}
                />
              </label>
              <div>
                <button
                  type="button"
                  disabled={busy || !form.target || !form.reason.trim() || !form.comment.trim()}
                  onClick={() => void save()}
                >
                  {withdrawing ? uiText("确认撤销") : form.row ? uiText("保存修订") : uiText("保存纠偏")}
                </button>{' '}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    edit(undefined);
                    warn('');
                  }}
                >{uiText("取消")}</button>
              </div>
            </div>
          )}
          {rows.map((row) => (
            <article key={keyOf(row)}>
              <Opinion row={row} />
              <div>
                {!ro && !form && row.status === 'active' && (
                  <>
                    <button onClick={() => start('change', row)}>{uiText("修订意见")}</button>{' '}
                    <button onClick={() => start('withdraw', row)}>{uiText("撤销意见")}</button>{' '}
                  </>
                )}
                <button
                  disabled={busy}
                  onClick={() => (history?.[0]?.id === row.id ? show(undefined) : void versions(row))}
                >
                  {history?.[0]?.id === row.id ? uiText("收起历版") : uiText("查看历版")}
                </button>
              </div>
              {history?.[0]?.id === row.id && (
                <div className="sv-history">
                  {history.map((r) => (
                    <Opinion key={keyOf(r)} row={r} />
                  ))}
                </div>
              )}
            </article>
          ))}
          {!rows.length && !form && <p>{uiText("暂无可查看的主管意见。")}</p>}
        </>
      )}
    </section>
  );
}
