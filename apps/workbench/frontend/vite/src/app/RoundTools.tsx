import { uiText } from '../i18n/locale';
import {fieldNames} from './FinancialFields';
import { VersionText } from './VersionText';
import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import {
  Paperclip,
  Plus,
  Files,
  SlidersHorizontal,
  MessagesSquare,
  Target,
  BookOpen,
  Database,
  Settings,
  X,
  CalendarDays,
} from 'lucide-react';
import {
  getDesk,
  link,
  names,
  refKey,
  refOnly,
  resolveRefs,
  type Named,
  type Ref,
  type Resolved,
} from '../api/desk';
import { failure } from '../api/projectWork';
import { useBuffer } from './ResearchDraft';
import { WorkDialog } from './WorkDialog';
import './round-tools.css';

type Options = {
  project: string;
  slot: string;
  disabled?: boolean;
  day?: string;
  locked?: string;
  initial?: Ref[];
  acceptLink?: boolean;
};
const titles = { field:uiText("财务字段与公式"),item: uiText("会话与原件片段"), question: uiText("跟踪问题"), model: uiText("研究模型与假设") };
export function useRound(opts: Options) {
  const { project: p, day, locked, initial, acceptLink } = opts;
  const [params, set] = useSearchParams(),
    bring = acceptLink ? params.get('bring') : null;
  const [manual, change] = useBuffer<Ref[] | undefined>('round:' + opts.slot, () => undefined);
  const refs = manual ?? initial ?? [],
    signature = JSON.stringify(refs.map(refOnly)),
    stamp = JSON.stringify([p, day, locked, signature]);
  const [checked, update] = useState<{ stamp: string; rows: Resolved[]; error?: string }>(),
    [rev, reload] = useState(0);
  useEffect(() => {
    let live = true;
    update(undefined);
    if (p && !locked && refs.length)
      resolveRefs(p, refs, day).then(
        (rows) => {
          if (live) update({ stamp, rows });
        },
        (e) => {
          if (live) update({ stamp, rows: [], error: failure(e) });
        },
      );
    return () => {
      live = false;
    };
  }, [stamp, rev]);
  const match = checked?.stamp === stamp ? checked : undefined;
  const block = bring
    ? '请确认或取消从工作台带入的版本。'
    : refs.length
      ? locked || (!p ? '请选择原项目或移除选段。' : match?.error || (!match ? '正在核对选定版本…' : ''))
      : '';
  function dismiss() {
    if (bring) {
      const q = new URLSearchParams(params);
      q.delete('bring');
      set(q, { replace: true });
    }
  }
  return {
    ...opts,
    bring,
    dismiss,
    refs,
    change,
    rows: match?.rows || [],
    block,
    retry: () => reload((v) => v + 1),
    wire: manual !== undefined || refs.length ? { desk_refs: refs.map(refOnly) } : {},
    clear: () => change(initial?.length ? [] : undefined),
  };
}
export type Round = ReturnType<typeof useRound>;
export function RoundTools({
  round: r,
  upload,
  materials,
  settings,
  date,
  notes,
}: {
  round: Round;
  upload?: () => void;
  materials?: () => void;
  settings?: () => void;
  date?: () => void;
  notes?: () => void;
}) {
  const menu = useRef<HTMLDialogElement>(null),
    button = useRef<HTMLButtonElement>(null);
  const [mode, open] = useState<Ref['kind'] | 'bring' | 'preview'>(),
    [options, set] = useState<Named[]>(),
    [error, warn] = useState(''),
    [query, search] = useState(''),
    [preview, show] = useState<Resolved[]>(),
    [pending, wait] = useState(false);
  const signature = JSON.stringify([r.project, r.day, r.locked, r.bring, r.slot]);
  const generation = useRef(0);
  useEffect(() => {
    open(r.bring ? 'bring' : undefined);
    menu.current?.close();
    return () => {
      generation.current++;
    };
  }, [signature]);
  useEffect(() => {
    let live = true;
    set(undefined);
    warn('');
    show(undefined);
    search('');
    wait(false);
    if (mode && mode !== 'preview' && r.project && !r.locked)
      (mode==='field'||(mode==='bring'&&r.bring?.startsWith('field:'))?fieldNames(r.project,r.day||"",r.bring):getDesk(r.project,r.day).then(names)).then(
        (d) => {
          if (live) set(d);
        },
        (e) => {
          if (live) warn(failure(e));
        },
      );
    return () => {
      live = false;
      generation.current++;
    };
  }, [mode, signature]);
  const close = () => {
    open(undefined);
    r.dismiss();
  };
  const run = (fn: () => void) => () => {
    menu.current?.close();
    fn();
  };
  const pick = async (x: Named) => {
    const i = ++generation.current;
    wait(true);
    warn('');
    show(undefined);
    try {
      const rows = await resolveRefs(r.project, [...r.refs, x], r.day);
      if (i === generation.current) show(rows);
    } catch (e) {
      if (i === generation.current) warn(failure(e));
    } finally {
      if (i === generation.current) wait(false);
    }
  };
  const allowed = !!r.project && !r.locked,
    filtered = options?.filter((x) =>
      mode === 'bring'
        ? refKey(x) === r.bring
        : x.kind === mode && x.title.toLowerCase().includes(query.toLowerCase()),
    );
  return (
    <>
      <button
        type="button"
        className="rt-plus"
        aria-label={uiText("添加资料或复用研究")}
        title={uiText("添加资料或复用研究")}
        disabled={r.disabled}
        ref={button}
        onClick={() => {
          const el = menu.current!,
            a = button.current!.getBoundingClientRect();
          el.showModal();
          el.style.left = Math.max(10, Math.min(a.left, innerWidth - el.offsetWidth - 12)) + 'px';
          el.style.top =
            Math.max(10, Math.min(innerHeight - el.offsetHeight - 10, a.top - el.offsetHeight - 6)) + 'px';
        }}
      >
        <Plus size={20} />
      </button>
      <dialog
        className="rt-menu"
        ref={menu}
        aria-label={uiText("添加与研究设置")}
        onClick={(e) => {
          const a = e.currentTarget.getBoundingClientRect();
          if (e.clientX < a.left || e.clientY < a.top || e.clientX > a.right || e.clientY > a.bottom)
            menu.current?.close();
        }}
      >
        {(upload || materials) && <small>{uiText("添加到本轮")}</small>}
        {upload && (
          <button type="button" onClick={run(upload)}>
            <Paperclip />{uiText("本地文件") + " "}<span>{uiText("选择附件")}</span>
          </button>
        )}
        {materials && (
          <button type="button" onClick={run(materials)}>
            <Files />{uiText("项目资料") + " "}<span>{uiText("选择已有文件")}</span>
          </button>
        )}
        <small>{uiText("复用研究")}</small>
        {(
          [
            ['item', MessagesSquare],
            ['question', Target],
            ['model', SlidersHorizontal],['field',Database],
          ] as const
        ).map(([k, Icon]) => (
          <button key={k} type="button" disabled={!allowed} onClick={run(() => open(k))}>
            <Icon />
            {titles[k]} <span>{uiText("选择版本")}</span>
          </button>
        ))}
        {!allowed && <small>{r.locked || uiText("先选择个人项目，即可带入已整理内容。")}</small>}
        <small>{uiText("查阅与设置")}</small>
        <a href="/workspace/assets?view=library" target="_blank" rel="noopener">
          <BookOpen />{uiText("原始披露") + " "}<span>{uiText("另页查阅")}</span>
        </a>
        <a href="/workspace/assets?view=financial-data" target="_blank" rel="noopener">
          <Database />{uiText("财务数据") + " "}<span>{uiText("另页查阅")}</span>
        </a>
        {r.project && (
          <a href={link(r.project, 'work')} target="_blank" rel="noopener">
            <Target />{uiText("项目目标与整理") + " "}<span>{uiText("另页管理")}</span>
          </a>
        )}
        {date && (
          <button type="button" onClick={run(date)}>
            <CalendarDays />{uiText("资料范围与截止日")}</button>
        )}
        {notes && (
          <button type="button" onClick={run(notes)}>
            <Files />{uiText("工作底稿与记忆")}</button>
        )}
        {settings && (
          <button type="button" onClick={run(settings)}>
            <Settings />{uiText("会话设置与费用")}</button>
        )}
      </dialog>
      {!!r.refs.length && (
        <div className="rt-chips">
          {r.refs.map((x, i) => (
            <button
              type="button"
              disabled={r.disabled}
              key={refKey(x)}
              onClick={() => r.change(r.refs.filter((_, j) => j !== i))}
              title={uiText("移除此版本")}
            >
              {r.rows.find((y) => refKey(y) === refKey(x))?.title || titles[x.kind]} · v{x.revision}
              <X size={13} />
            </button>
          ))}
          {!!r.rows.length && (
            <button type="button" onClick={() => open('preview')}>{uiText("查看带入原文")}</button>
          )}
        </div>
      )}
      {r.block && (
        <small role="status">
          {r.block}{' '}
          <button type="button" onClick={() => (r.bring ? open('bring') : r.retry())}>
            {r.bring ? uiText("核对版本") : uiText("重新核对")}
          </button>
        </small>
      )}
      {mode && (
        <WorkDialog
          title={mode === 'bring' ? uiText("从研究工作台带入") : mode === 'preview' ? uiText("本轮选定内容") : titles[mode]}
          caption={uiText("仅带入确认的版本 · 最多 8 项 · 发送时再次核权")}
          close={close}
        >
          <div className="rd rt-picker">
            {!allowed ? (
              <p>{r.locked || uiText("请先选择项目。")}</p>
            ) : mode === 'preview' ? (
              r.rows.map((x) => (
                <details open key={refKey(x)}>
                  <summary>
                    {x.title} · v{x.revision}
                  </summary>
                  <VersionText project={r.project} row={x} />
                </details>
              ))
            ) : (
              <>
                {mode !== 'bring' && (
                  <input
                    type="search"
                    aria-label={uiText("查找工作台记录")}
                    placeholder={uiText("按标题查找")}
                    value={query}
                    onChange={(e) => search(e.target.value)}
                  />
                )}
                {filtered?.map((x) => (
                  <button
                    type="button"
                    key={refKey(x)}
                    disabled={pending || r.refs.length >= 8 || r.refs.some((y) => refKey(y) === refKey(x))}
                    onClick={() => pick(x)}
                  >
                    {x.title} · v{x.revision}{" " + uiText("查看内容")}</button>
                ))}
                {!filtered?.length && <p>{options ? uiText("没有符合条件的可选记录。") : uiText("正在核对版本…")}</p>}
                {preview && (
                  <>
                    <h3>{uiText("确认本轮将带入的内容")}</h3>
                    {preview.map((x) => (
                      <details open key={refKey(x)}>
                        <summary>
                          {x.title} · v{x.revision}
                        </summary>
                        <VersionText project={r.project} row={x} />
                      </details>
                    ))}
                    <button
                      type="button"
                      disabled={r.disabled || pending}
                      onClick={() => {
                        r.change(preview.map(refOnly));
                        close();
                      }}
                    >{uiText("确认带入本轮")}</button>
                  </>
                )}
                {error && <p role="alert">{error}</p>}
                <a
                  href={link(
                    r.project,
                    mode === 'model'||mode==='field' ? 'scenarios' : mode === 'item' ? 'work' : 'network',mode==='field'?{register:'1'}:{},
                  )}
                  target="_blank"
                  rel="noopener"
                >{uiText("打开工作台整理 ↗")}</a>
              </>
            )}
            <button type="button" onClick={close}>
              {mode === 'bring' ? uiText("取消带入") : uiText("返回会话")}
            </button>
          </div>
        </WorkDialog>
      )}
    </>
  );
}
