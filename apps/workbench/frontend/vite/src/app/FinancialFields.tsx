import { uiText, displayLocale } from '../i18n/locale';
import { useEffect, useRef, useState } from 'react';
import {Panel as UsagePanel,Impact} from './ResearchContinuity';
import { useSearchParams } from 'react-router';
import {
  ArrowUpRight,
  BookOpen,
  Calculator,
  Database,
  History,
  Plus,
  RefreshCw,
  Search,
  Maximize,
  Minimize,
  ExternalLink,
} from 'lucide-react';
import { assetRequest } from '../api/assetWorkspace';
import { carry, desk, link, type Fragment, type Named } from '../api/desk';
import { failure } from '../api/projectWork';
import './financial-fields.css';
import {
  Controls,
  PublicList,
  PublicDetail,
  usePublic,
  allowed,
  between,
  names,
  type Card,
  type Filters,
} from './DisclosureCatalog';

type Ref = { id: string; revision: number };
type Kind = 'sec' | 'external' | 'assumption' | 'formula';
type Source = {
  fy?: string;
  fp?: string;
  catalog?: Card;
  same?: boolean;
  ticker?: string;
  cik?: string;
  url: string;
  tag: string;
  raw: string;
  raw_unit: string;
  conversion: string;
  locator: string;
  accn: string;
  filed: string;
  form: string;
  sha256: string;
  version: string;
  quote: string;
  start: string;
  end: string;
};
type Row = Ref & {
  current?: boolean;
  kind: Kind;
  title: string;
  value: string;
  unit: string;
  period: string;
  reason: string;
  change: string;
  updated_at: string;
  comparison?: string;
  expression?: string;
  inputs?: Record<string, Ref>;
  receipt?: { calculation_id: string; operands: Record<string, { value_decimal: string }> };
  source?: Source;
  base?: Ref;
  allowed: boolean;
  pending: boolean;
  flags: string[];
  previous?: string | null;
};
type Note = Ref & { text: string; refs: Ref[]; stale: boolean; updated_at: string };
type List = {
  stamp?: string;
  unchanged?: boolean;
  public_pending?: boolean;
  release?: string;
  public_unavailable?: boolean;
  notes: Note[];
  rows: Row[];
  unavailable: number;
  sources: { version: string; ticker: string; captured_at: string; indexed: boolean }[];
  reads: (Ref & { thread: string; run: string; current: number })[];
};
type Draft = {
  base?: string;
  base_revision?: number;
  kind: Kind;
  id?: string;
  revision: number;
  title: string;
  period: string;
  unit: string;
  reason: string;
  value: string;
  expression: string;
  comparison: string;
  args: Record<string, string>;
  versions: Record<string, number>;
  document?: string;
  document_revision: number;
  occurrence: number;
};
const kinds = { sec: uiText("SEC 披露"), external: uiText("第三方"), assumption: uiText("假设"), formula: uiText("计算与衍生") };
const cls = (r: Row) =>
  r.kind !== 'formula'
    ? kinds[r.kind]
    : r.flags.includes('assumption')
      ? '情景计算'
      : r.flags.includes('external')
        ? '含第三方的计算'
        : '披露值衍生';
const fmt = (s: string) => Number(s).toLocaleString(displayLocale, { maximumFractionDigits: 6 });
const val = (r: Row) => fmt(r.value) + ' ' + r.unit;
const blank = (kind: Kind): Draft => ({
  kind,
  revision: 0,
  title: '',
  value: '',
  period: '',
  unit: '亿美元',
  expression: kind === 'formula' ? 'A-B' : '',
  comparison: '',
  args: {},
  versions: {},
  reason: '',
  document_revision: 0,
  occurrence: 0,
});
const slots = (expr: string) => Array.from(new Set(expr.match(/[A-P]/g) || []));
const vars = (r: Row) =>
  r.expression
    ?.replace(/[A-P]/g, (k) => {
      const x = r.receipt?.operands[k]?.value_decimal;
      return x ? (x.startsWith('-') ? '(' + fmt(x) + ')' : fmt(x)) : k;
    })
    .replace(/([+*/-])/g, ' $1 ');
export async function fieldNames(p: string, day: string, bring?: string | null): Promise<Named[]> {
  const base = desk(p) + '/fields',
    [kind, id, rev] = (bring || '').split(':');
  const { rows } = await assetRequest<List>(
    base + (kind === 'field' ? '/' + encodeURIComponent(id) : '') + (day ? '?as_of=' + day : ''),
  );
  return rows
    .filter((r) => r.allowed && (!rev || +rev === r.revision))
    .map((r) => ({
      kind: 'field',
      id: r.id,
      revision: r.revision,
      title: r.title + ' · ' + r.period + ' · ' + val(r) + (r.pending ? (" " + uiText("· 待复核")) : ''),
    }));
}
export function FinancialFields({ p, ro, managed = false }: { p: string; ro: boolean; managed?: boolean }) {
  const [params, set] = useSearchParams(),
    edition = params.get('edition') || '',
    publicId = params.get('entry') || '',
    id = params.get('field') || '',
    rev = Number(params.get('revision')),
    base = desk(p) + '/fields';
  const [data, load] = useState<List>(),
    [history, hist] = useState<{ id: string; rev: number; rows: Row[]; error?: string }>(),
    [listError, listFail] = useState(''),
    [docs, setDocs] = useState<Fragment[]>([]),
    [docStatus, docMessage] = useState(''),
    [collapsed, collapse] = useState(false),
    [wide, expand] = useState(false),
    [scope, setScope] = useState('all'),
    [filters, setFilters] = useState<Filters>({}),
    [check, recheck] = useState(0),
    [seq, tick] = useState(0),
    [directory, invalidate] = useState(0),
    [error, warn] = useState(''),
    [info, say] = useState(''),
    [busy, wait] = useState(false);
  const [q, find] = useState(''),
    [limit, more] = useState(8),
    [draft, edit] = useState<Draft>(),
    [preview, show] = useState<Row[]>(),
    [importing, sync] = useState(false),
    [acc, accession] = useState(''),
    [version, versionSet] = useState('');
  const [watch, setWatch] = useState<Note>(),
    [memo, write] = useState(''),
    [pins, pin] = useState<string[]>([]);
  const guard = useRef(false),
    stamp = useRef('');
  const known = useRef('');
  function pick(k: string, edition?: string) {
    edit(undefined);
    show(undefined);
    sync(false);
    set({ project: p, view: 'database', section: 'fields', entry: k, ...(edition ? { edition } : {}) });
  }
  function select(r?: Ref) {
    edit(undefined);
    show(undefined);
    sync(false);
    set({
      project: p,
      view: 'database',
      section: 'fields',
      ...(r ? { field: r.id, revision: String(r.revision) } : {}),
    });
  }
  // List and pinned history are independently authorized. Selecting a field
  // should not evict the catalog, restart unrelated reads or reset scroll.
  useEffect(() => {
    let live = true;
    // Keep the editor, selection and scroll mounted during an access check.
    assetRequest<List>(base + '?enrich=true&known=' + known.current).then(
      (x) => {
        if (!live) return;
        listFail('');
        if (x.unchanged) return;
        known.current = x.stamp || '';
        load(x);
        show(undefined);
      },
      (e) => {
        if (live) {
          known.current = '';
          load(undefined);
          show(undefined);
          hist(undefined);
          listFail(failure(e));
        }
      },
    );
    return () => {
      live = false;
    };
  }, [base, seq, directory, check]);
  useEffect(() => {
    let live = true;
    if (id)
      assetRequest<List>(base + '/' + encodeURIComponent(id)).then(
        (x) => {
          if (!live) return;
          const rows = x.rows.filter((r) => r.id === id);
          hist({ id, rev, rows });
          if (!rows.length || x.unavailable) reloadDirectory();
        },
        (e) => {
          if (!live) return;
          hist({ id, rev, rows: [], error: failure(e) });
          reloadDirectory();
        },
      );
    function reloadDirectory() {
      // A missing revision may indicate revocation. Recheck downstream entries too.
      invalidate((n) => n + 1);
    }
    return () => {
      live = false;
    };
  }, [base, id, rev, seq, check]);
  const external = draft?.kind === 'external';
  useEffect(() => {
    let live = true;
    if (!external) setDocs([]);
    docMessage('');
    if (external) {
      docMessage('正在读取可用摘录…');
      assetRequest<{ documents?: Fragment[] }>(desk(p) + '?view=models').then(
        (x) => {
          if (live) {
            setDocs(x.documents || []);
            docMessage(x.documents?.length ? '' : '暂无可用摘录。');
          }
        },
        (e) => {
          if (live) {
            setDocs([]);
            docMessage(failure(e));
          }
        },
      );
    }
    return () => {
      live = false;
    };
  }, [p, external, seq, check]);
  useEffect(() => {
    if (!wide) return;
    const close = (e: KeyboardEvent) => {
      if (e.key === 'Escape') expand(false);
    };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [wide]);
  useEffect(() => {
    edit(undefined);
    show(undefined);
    sync(false);
  }, [id, rev, publicId]);
  useEffect(() => {
    let timer: number;
    const refresh = () => {
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (!guard.current) recheck((x) => x + 1);
      }, 180);
    };
    window.addEventListener('focus', refresh);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('focus', refresh);
    };
  }, []);
  const rows = [...(data?.rows || [])].sort(
      (a, b) => Number(a.kind === 'sec') - Number(b.kind === 'sec'),
    ),
    result = history?.id === id && history.rev === rev ? history : undefined,
    past = result?.rows || [],
    current = past.find((x) => x.current) || rows.find((x) => x.id === id),
    r = id && !listError ? past.find((x) => x.revision === (rev || current?.revision)) : undefined;
  const meta = rows.find((x) => x.id === id)?.source;
  const subjects = new Map(
    rows
      .filter((x) => x.source?.catalog?.issuer && x.source.ticker)
      .map((x) => [x.source!.ticker, x.source!.catalog!]),
  );
  const company = (x: Row) => x.source?.catalog || subjects.get(x.source?.ticker);
  const alias = (x: Row) => company(x)?.issuer || x.source?.ticker || '';
  const topic = (x: Row) => x.source?.catalog?.topic || x.title.split(' · ').at(-1) || x.title;
  const selected =
    scope === 'public'
      ? []
      : rows.filter((x) => {
          const s = x.source,
            c = s?.catalog,
            k = filters.kind;
          return (
            allowed(filters, 'issuer', alias(x)) &&
            allowed(filters, 'fy', s?.fy) &&
            allowed(filters, 'fp', s?.fp) &&
            allowed(filters, 'sector', company(x)?.sector) &&
            allowed(filters, 'form', s?.form) &&
            allowed(filters, 'account', c?.account) &&
            allowed(filters, 'topic', topic(x)) &&
            allowed(filters, 'reuse', x.allowed ? 'yes' : 'no') &&
            (!k?.length ||
              k.includes(x.kind) ||
              (k.includes('pending') && x.pending) ||
              (k.includes('external') && x.flags.includes('external'))) &&
            between(
              filters,
              s?.end || x.period.match(/\d{4}-\d{2}-\d{2}/g)?.pop(),
              'from_date',
              'to_date',
            ) &&
            between(filters, s?.filed, 'published_from', 'published_to') &&
            [alias(x), topic(x), x.title, x.period, s?.ticker, s?.tag, s?.accn, x.reason, x.value]
              .join(' ')
              .toLowerCase()
              .includes(q.toLowerCase())
          );
        });
  const omit = (
    filters.form?.length || filters.published_from?.length || filters.published_to?.length
      ? []
      : selected
  ).flatMap((x) => (x.source?.same && x.source.catalog ? [x.source.catalog.key] : []));
  const pub = usePublic(
    base,
    q,
    filters,
    omit,
    scope,
    seq + '-' + (data?.release || ''),
    !!data && !data.public_pending && !data.public_unavailable,
  );
  useEffect(() => {
    if (data?.public_pending && pub.options?.counts) invalidate((n) => n + 1);
  }, [data?.public_pending, pub.options]);
  const extra: Filters = {
    kind: [...Object.keys(kinds), 'pending'],
    issuer: rows.map(alias).filter(Boolean),
    fy: rows.map((x) => x.source?.fy || '').filter(Boolean),
    fp: rows.map((x) => x.source?.fp || '').filter(Boolean),
    form: rows.map((x) => x.source?.form || '').filter(Boolean),
    topic: rows.map(topic),
    reuse: ['yes', 'no'],
  };
  const decimal = (s: string) =>
    s
      .replace(/(\.\d*?)0+$/, '$1')
      .replace(/\.$/, '')
      .replace(/^-0$/, '0');
  const changes = past.filter((x, i) => !i || decimal(x.value) !== decimal(past[i - 1].value));
  function begin(k: Kind, x?: Row) {
    const d = blank(k);
    if (x) {
      Object.assign(d, {
        title: x.title,
        period: x.period,
        unit: x.unit,
        value: k === 'assumption' ? x.value : '',
        reason: '',
      });
      if (k === x.kind) {
        d.id = x.id;
        d.revision = x.revision;
        d.expression = x.expression || '';
        d.comparison = x.comparison || '';
        for (const [a, b] of Object.entries(x.inputs || {})) {
          d.args[a] = b.id;
          d.versions[a] = b.revision;
        }
      } else {
        d.base = x.id;
        d.base_revision = x.revision;
        d.title += ' · 情景';
        d.reason = '起点取自 ' + x.title + ' v' + x.revision + '（' + x.id + '），请说明情景调整。';
      }
    }
    edit(d);
    sync(false);
    show(undefined);
    warn('');
    say('');
  }
  function patch(x: Partial<Draft>) {
    edit((d) => d && { ...d, ...x });
    show(undefined);
    say('');
  }
  async function act(fn: () => Promise<void>) {
    if (guard.current || ro) return;
    guard.current = true;
    wait(true);
    warn('');
    say('');
    try {
      await fn();
    } catch (e) {
      warn(failure(e));
      show(undefined);
    } finally {
      guard.current = false;
      wait(false);
    }
  }
  const post = <T,>(path: string, body: object) => assetRequest<T>(base + '/' + path, 'POST', body);
  function submit(save: boolean) {
    if (!draft) return;
    void act(async () => {
      const d = { ...draft, args: { ...draft.args }, versions: { ...draft.versions } };
      for (const k of Object.keys(d.args))
        if (!slots(d.expression).includes(k)) {
          delete d.args[k];
          delete d.versions[k];
        }
      const x = await post<{ row: Row; affected: Row[]; preview_key: string }>(
        save ? 'save' : 'preview',
        { ...d, preview_key: save ? stamp.current : '' },
      );
      stamp.current = x.preview_key;
      if (save) {
        select(x.row);
        tick((v) => v + 1);
        say('已保存 v' + x.row.revision + '，同步重算 ' + (x.affected.length - 1) + ' 项。旧版保留。');
      } else show(x.affected);
    });
  }
  function decision(action: string) {
    if (r)
      void act(async () => {
        await post(r.id + '/decision', { action, revision: r.revision });
        tick((v) => v + 1);
        say('已记录本次操作。');
      });
  }
  function field(
    key: 'title' | 'unit' | 'period' | 'value' | 'reason' | 'comparison' | 'expression',
    label: string,
    placeholder = '',
  ) {
    return (
      <label>
        {label}
        <input
          value={draft?.[key] || ''}
          placeholder={placeholder}
          onChange={(e) =>
            patch({
              [key]:
                key === 'expression'
                  ? e.target.value
                      .toUpperCase()
                      .replaceAll('×', '*')
                      .replaceAll('÷', '/')
                      .replaceAll('−', '-')
                  : e.target.value,
            })
          }
        />
      </label>
    );
  }
  const stale = data?.reads.filter((x) => x.current !== x.revision) || [];
  return (
    <div className={'ff' + (wide ? ' ff-wide' : '')}>
      <header>
        <div>
          <h2>{uiText("财务数据库")}</h2>
          <small>
            {data ? (
              <>{uiText("本项目") + " "}{rows.length}{" " + uiText("项 ·") + " "}{rows.filter((x) => x.pending).length}{" " + uiText("项待复核")}{' '}
                {!data.public_unavailable && pub.options?.counts && (
                  <>{uiText("公共库")}{' '}
                    {Object.values(pub.options.counts)
                      .reduce((a, b) => a + b, 0)
                      .toLocaleString()}{' '}{uiText("项（含原表）")}</>
                )}
              </>
            ) : listError ? (
              uiText("目录读取失败")
            ) : (
              uiText("正在核对目录和来源权限…")
            )}
          </small>
        </div>
        {!managed&&<><a
          className="ff-window"
          href={link(
            p,
            'database',
            publicId
              ? { entry: publicId, ...(edition ? { edition } : {}) }
              : id
                ? { field: id, ...(rev ? { revision: String(rev) } : {}) }
                : {},
          )}
          target="_blank"
          rel="noopener noreferrer"
        >
          <ExternalLink />{uiText("独立窗口")}</a>
        <button aria-pressed={wide} onClick={() => expand(!wide)}>
          {wide ? (
            <>
              <Minimize />{uiText("退出全屏")}</>
          ) : (
            <>
              <Maximize />{uiText("全屏")}</>
          )}
        </button></>}
        <button disabled={busy} onClick={() => tick((x) => x + 1)}>
          <RefreshCw />{uiText("刷新")}</button>
        {!ro && (
          <>
            <button
              disabled={busy}
              onClick={() => {
                sync(true);
                edit(undefined);
                show(undefined);
              }}
            >
              <Database />{uiText("同步 SEC")}</button>
            <button disabled={busy} onClick={() => begin('external')}>
              <BookOpen />{uiText("第三方记录")}</button>
            <button disabled={busy} onClick={() => begin('assumption')}>
              <Plus />{uiText("假设")}</button>
            <button disabled={busy} className="ff-primary" onClick={() => begin('formula')}>
              <Calculator />{uiText("新建公式")}</button>
          </>
        )}
      </header>
      {error && <p role="alert">{error}</p>}
      {info && <p role="status">{info}</p>}
      {listError && (
        <p role="alert">
          {listError} <button onClick={() => tick((x) => x + 1)}>{uiText("重新读取")}</button>
        </p>
      )}
      {!!data?.unavailable && (
        <p role="alert">{data.unavailable}{" " + uiText("项来源已撤销或暂时无法核对，相关结果已隐藏。")}</p>
      )}
      {!!stale.length && (
        <details className="ff-alert">
          <summary>{stale.length}{" " + uiText("次研究读取过旧版，建议复核相关判断")}</summary>
          {stale.map((x, i) => (
            <p key={i}>
              <button onClick={() => select(x)}>
                {rows.find((y) => y.id === x.id)?.title} v{x.revision} → v{x.current}
              </button>{uiText("会话") + " "}{x.thread.slice(0, 8)}{" " + uiText("· 运行") + " "}{x.run.slice(0, 8) || uiText("未记录编号")}
            </p>
          ))}
        </details>
      )}
      <details className="ff-watch" hidden={!data}>
        <summary>{uiText("跟踪判断 ·") + " "}{new Set(data?.notes.map((x) => x.id)).size}{" " + uiText("项 ·")}{' '}
          {data?.notes.filter((x, i, a) => x.stale && a.findIndex((y) => y.id === x.id) === i).length ||
            0}{' '}{uiText("项待复核")}</summary>
        <small>{uiText("选择判断实际依赖的字段。字段更新后这里会提醒复核，旧判断仍可查看。记录只供本人核对。")}</small>
        {data?.notes.map((n, i, a) => {
          const old = a.findIndex((y) => y.id === n.id) !== i;
          return (
            <article key={n.id + n.revision}>
              <b>
                {old ? uiText("历史") : n.stale ? uiText("待复核") : uiText("与所选版本同步")} · v{n.revision}
              </b>
              <p>{n.text}</p>
              {n.refs.map((x) => (
                <button key={x.id} onClick={() => select(x)}>
                  {rows.find((y) => y.id === x.id)?.title} v{x.revision}{' '}
                  {rows.find((y) => y.id === x.id)?.revision !== x.revision
                    ? ' → v' + rows.find((y) => y.id === x.id)?.revision
                    : ''}
                </button>
              ))}{' '}
              {!old && !ro && (
                <button
                  onClick={() => {
                    setWatch(n);
                    write(n.text);
                    pin(n.refs.map((x) => x.id));
                  }}
                >{uiText("按最新字段复核")}</button>
              )}
            </article>
          );
        })}
        {!ro && (
          <fieldset disabled={busy || !data}>
            <h3>{watch ? uiText("复核判断并保留旧版") : uiText("新建跟踪判断")}</h3>
            <label>{uiText("判断或待验证条件")}<input value={memo} maxLength={500} onChange={(e) => write(e.target.value)} />
            </label>
            <label>{uiText("添加依据")}<select
                value=""
                onChange={(e) => pin([...new Set([...pins, e.target.value])].filter(Boolean))}
              >
                <option value="">{uiText("选择当前字段")}</option>
                {rows.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.title} · {x.period} · {val(x)}
                  </option>
                ))}
              </select>
            </label>
            {pins.map((k) => {
              const x = rows.find((y) => y.id === k);
              return (
                <button key={k} onClick={() => pin(pins.filter((y) => y !== k))}>
                  {x ? x.title + ' v' + x.revision + ' · ' + val(x) : uiText("来源不可用")} ×
                </button>
              );
            })}
            <button
              disabled={!memo.trim() || !pins.length || pins.some((k) => !rows.find((y) => y.id === k))}
              onClick={() =>
                act(async () => {
                  await post('notes', {
                    id: watch?.id,
                    revision: watch?.revision || 0,
                    text: memo,
                    refs: pins.map((id) => ({ id, revision: rows.find((y) => y.id === id)!.revision })),
                  });
                  setWatch(undefined);
                  write('');
                  pin([]);
                  tick((v) => v + 1);
                  say('已按所列版本保存跟踪判断。');
                })
              }
            >{uiText("保存跟踪判断")}</button>
            {watch && (
              <button
                onClick={() => {
                  setWatch(undefined);
                  write('');
                  pin([]);
                }}
              >{uiText("取消复核")}</button>
            )}
          </fieldset>
        )}
      </details>
      <Controls
        options={pub.options}
        extra={extra}
        q={q}
        find={(v) => {
          find(v);
          more(8);
        }}
        scope={scope}
        setScope={(v) => {
          setScope(v);
          more(8);
        }}
        f={filters}
        change={(v) => {
          setFilters(v);
          more(8);
        }}
      />
      {data?.public_pending && <small role="status">{pub.phase || uiText("正在后台核验公共库")}{uiText("，可先使用项目字段。")}</small>}
      {data?.public_unavailable && (
        <p role="alert">{uiText("公共库暂不可用。当前仅能核对项目字段，请稍后刷新。")}</p>
      )}
      <div className="ff-grid">
        <button className="ff-fold" aria-expanded={!collapsed} onClick={() => collapse(!collapsed)}>
          {collapsed ? uiText("展开字段目录") : uiText("收起字段目录")}
        </button>
        <aside className={collapsed ? 'ff-collapsed' : undefined}>
          {scope !== 'public' && <h3>{uiText("本项目") + " "}{data ? selected.length : ''}</h3>}
          {selected.slice(0, limit).map((x) => (
            <button key={x.id} aria-current={x.id === id} disabled={busy} onClick={() => select(x)}>
              <small>
                {cls(x)}
                {x.kind !== 'sec' && ' · v' + x.revision}
                {x.pending ? (" " + uiText("· 待复核")) : ''}
              </small>
              <b>{x.title}</b>
              <small>
                {x.source?.fy && 'FY ' + x.source.fy + ' · '}
                {x.period}
              </small>
              <strong>{val(x)}</strong>
            </button>
          ))}
          {selected.length > limit && <button onClick={() => more(limit + 40)}>{uiText("再看 40 项")}</button>}
          {!selected.length && data && scope !== 'public' && <small>{uiText("没有匹配的项目字段")}</small>}
          {data && !data.public_unavailable && <PublicList state={pub} pick={pick} active={publicId} />}
        </aside>
        <section key={id || publicId}>
          {importing ? (
            <fieldset disabled={busy}>
              <h3>{uiText("同步公司披露")}</h3>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const form = new FormData(e.currentTarget);
                  void act(async () => {
                    const x = await assetRequest<any>('projects/' + p + '/sec', 'POST', {
                      version: crypto.randomUUID(),
                      ticker: String(form.get('ticker')).toUpperCase(),
                      cik: form.get('cik'),
                    });
                    if (x.status !== 'complete') throw Error((uiText("同步未完成") + " ") + (x.failure_code || ''));
                    versionSet(x.version);
                    say(x.financial_index?.message || '申报快照已保存，映射字段已入库。');
                    tick((v) => v + 1);
                  });
                }}
              >
                <label>{uiText("股票代码")}<input name="ticker" placeholder="GOOG" required />
                </label>
                <label>{uiText("十位 CIK")}<input name="cik" placeholder="0001652044" required pattern="[0-9]{10}" />
                </label>
                <button>{uiText("从 SEC 获取新版本")}</button>
              </form>
              <h3>{uiText("从已保存的申报提取字段")}</h3>
              <label>{uiText("项目快照")}<select value={version} onChange={(e) => versionSet(e.target.value)}>
                  <option value="">{uiText("请选择")}</option>
                  {data?.sources.map((x) => (
                    <option key={x.version} value={x.version}>
                      {x.ticker} · {x.captured_at} · {x.indexed ? uiText("已索引") : uiText("可补录")}
                    </option>
                  ))}
                </select>
              </label>
              <small>{uiText("默认读取营业收入、营业利润、经营现金和现金购建的标准标签。保留原始版本与期间。可另填 Alphabet 申报编号，从原件核对未付购建款扩展字段。")}</small>
              <label>{uiText("扩展字段申报编号（可空）")}<input
                  value={acc}
                  onChange={(e) => accession(e.target.value)}
                  placeholder="0001652044-26-000084"
                />
              </label>
              <button
                disabled={!version}
                onClick={() =>
                  act(async () => {
                    const x = await post<any>('import', { version, accession: acc.trim() });
                    say(
                      '该次索引记录 ' +
                        x.indexed +
                        ' 项，重算 ' +
                        x.recomputed +
                        ' 项。重复读取沿用原回执。',
                    );
                    tick((v) => v + 1);
                  })
                }
              >{uiText("核对并入库")}</button>{' '}
              <button onClick={() => sync(false)}>{uiText("返回")}</button>
            </fieldset>
          ) : draft ? (
            <fieldset disabled={busy || !data}>
              <h3>
                {draft.id ? uiText("修订") : uiText("新建")}
                {kinds[draft.kind]}
              </h3>
              {field('title', uiText("名称"))}
              {field('period', uiText("适用期间"), '例如 2027E')}
              {field('unit', uiText("单位"), '亿美元或倍')}
              {draft.kind === 'assumption' ? (
                field('value', uiText("假设值（十进制）"))
              ) : draft.kind === 'external' ? (
                <>
                  <label>{uiText("项目文件中的固定选段")}<select
                      value={draft.document || ''}
                      onChange={(e) =>
                        patch({
                          document: e.target.value,
                          document_revision: docs.find((x) => x.id === e.target.value)?.revision || 0,
                          occurrence: 0,
                        })
                      }
                    >
                      <option value="">{uiText("请选择已摘录的文件段落")}</option>
                      {docs.map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.title} v{x.revision}
                        </option>
                      ))}
                    </select>
                  </label>
                  {docStatus && <small>{docStatus}</small>}
                  <p>{docs.find((x) => x.id === draft.document)?.preview}</p>
                  <a href={link(p, 'network')} target="_blank" rel="noreferrer">{uiText("去证据网摘录文件 ↗")}</a>
                  <label>{uiText("选段中第几个数字（从 1 开始）")}<input
                      type="number"
                      min={1}
                      value={draft.occurrence + 1}
                      onChange={(e) => patch({ occurrence: +e.target.value - 1 })}
                    />
                  </label>
                  <small>{uiText("请在预览核对原文、单位和正负号。新记录默认禁止 Agent 复用。")}</small>
                </>
              ) : (
                <>
                  {field('expression', uiText("公式 · A 至 P、括号及四则运算"))}
                  {slots(draft.expression).map((k) => (
                    <label key={k}>{uiText("输入") + " "}{k}
                      <select
                        value={draft.args[k] || ''}
                        onChange={(e) => {
                          const x = rows.find((x) => x.id === e.target.value);
                          patch({
                            args: { ...draft.args, [k]: x?.id || '' },
                            versions: { ...draft.versions, [k]: x?.revision || 0 },
                          });
                        }}
                      >
                        <option value="">{uiText("选择固定字段")}</option>
                        {rows
                          .filter((x) => x.id !== draft.id)
                          .map((x) => (
                            <option key={x.id} value={x.id}>
                              {x.title} · {x.period} · {val(x)} · v{x.revision}
                            </option>
                          ))}
                      </select>
                    </label>
                  ))}
                  {field('comparison', uiText("跨期或跨公司时说明比较口径"))}
                </>
              )}
              {field('reason', draft.id ? uiText("本次修改的理由") : uiText("依据、假设或计算用途"))}
              {preview && (
                <div className="ff-result">
                  <b>{uiText("试算 · 尚未写入")}</b>
                  {preview.map((x) => (
                    <p key={x.id}>
                      {x.title}　{x.previous != null ? fmt(x.previous) + ' → ' : ''}
                      <strong>{val(x)}</strong> · {cls(x)} {!x.allowed && uiText("· 限制复用")}
                      {x.source?.quote && <small>{x.source.quote}</small>}
                    </p>
                  ))}
                </div>
              )}
              <button onClick={() => submit(false)}>{uiText("预览结果与影响")}</button>{' '}
              <button className="ff-primary" disabled={!preview} onClick={() => submit(true)}>{uiText("确认保存")}</button>{' '}
              <button onClick={() => edit(undefined)}>{uiText("取消")}</button>
            </fieldset>
          ) : publicId && (!data || data.public_pending || data.public_unavailable) ? (
            <p>{listError || (data?.public_unavailable ? uiText("公共库暂不可用") : uiText("正在核对项目权限…"))}</p>
          ) : publicId ? (
            <PublicDetail
              key={publicId + edition + (data?.release || '')}
              edition={edition}
              base={base}
              id={publicId}
              pick={pick}
              seq={seq}
            />
          ) : r ? (
            <>
              {r.kind === 'sec' ? (
                <header>
                  <small>{uiText("SEC 披露 ·") + " "}{meta?.fy ? 'FY ' + meta.fy : uiText("财年未核定")} · {r.period}
                  </small>
                  {changes.length > 1 && (
                    <label>{uiText("披露数值变化")}<select
                        aria-label={uiText("查看披露变化")}
                        value={r.revision}
                        onChange={(e) => select({ id: r.id, revision: +e.target.value })}
                      >
                        {(changes.includes(r) ? changes : [r, ...changes]).map((x) => (
                          <option key={x.revision} value={x.revision}>
                            {x.source?.filed} · {x.source?.form} · {val(x)}
                          </option>
                        ))}
                      </select>
                      <small>{uiText("数值有变化，是否重述请核对申报。")}</small>
                    </label>
                  )}
                </header>
              ) : (
                <header>
                  <small>
                    {cls(r)} · {r.period} · v{r.revision}
                    {current?.revision !== r.revision ? (" " + uiText("· 历史版")) : ''}
                  </small>
                  <label>
                    <History />{uiText("版本")}<select
                      aria-label={uiText("查看历史版本")}
                      value={r.revision}
                      onChange={(e) => select({ id: r.id, revision: +e.target.value })}
                    >
                      {past.map((x) => (
                        <option key={x.revision} value={x.revision}>
                          v{x.revision} · {val(x)} · {x.updated_at.slice(0, 10)}
                        </option>
                      ))}
                    </select>
                  </label>
                </header>
              )}
              <h2>{r.title}</h2>
              <div className="ff-result">
                {r.comparison && <p>{r.comparison}</p>}
                {r.expression && (
                  <>
                    <code>{r.expression}</code>
                    <p>{vars(r)} =</p>
                  </>
                )}
                <strong title={r.value}>{val(r)}</strong>
                {r.kind !== 'sec' && (
                  <small>
                    <small title={uiText("未按展示精度舍入")}>{uiText("记录值") + " "}{r.value} {r.unit}
                    </small>
                    　{r.allowed ? uiText("允许按指定版本复用") : uiText("限制复用 · 请核对第三方输入")}
                    {r.pending ? (" " + uiText("· 上游有变化，请复核")) : ''}
                  </small>
                )}
              </div>
              {r.base && <button onClick={() => select(r.base)}>{uiText("查看建立情景时的原始版本 ↗")}</button>}
              {r.inputs && (
                <>
                  <h3>{uiText("公式输入")}</h3>
                  {Object.entries(r.inputs).map(([k, x]) => (
                    <button key={k} onClick={() => select(x)}>
                      {k}　{rows.find((y) => y.id === x.id)?.title || uiText("输入")}
                      {rows.find((y) => y.id === x.id)?.kind !== 'sec' && ' · v' + x.revision} ·{' '}
                      {r.receipt?.operands[k]?.value_decimal} ↗
                    </button>
                  ))}
                  <small>{uiText("算术已复算，财务口径需独立审阅。展示最多六位小数。")}</small>
                </>
              )}
              {r.kind === 'sec' && r.source ? (
                <dl className="dc-meta">
                  <dt>{uiText("披露日期")}</dt>
                  <dd>{r.source.filed}</dd>
                  <dt>{uiText("来源文件")}</dt>
                  <dd>
                    <a href={r.source.url} target="_blank" rel="noreferrer">{uiText("查看原始材料 ↗")}</a>{' '}
                    · {r.source.form}
                  </dd>
                  <dt>{uiText("科目")}</dt>
                  <dd>{topic(r)}</dd>
                  {meta?.catalog && (
                    <>
                      <dt>{uiText("公共库")}</dt>
                      <dd>
                        <button onClick={() => pick(meta.catalog!.key)}>{uiText("查阅同口径披露")}</button>
                      </dd>
                    </>
                  )}
                </dl>
              ) : (
                r.source && (
                  <>
                    <h3>{uiText("原始依据")}</h3>
                    <p>
                      {r.source.form} {r.source.accn} {r.source.filed} {r.source.quote}
                    </p>
                    <p>{uiText("原值") + " "}{r.source.raw} {r.source.raw_unit}　
                      {r.source.conversion && (uiText("换算") + " ") + r.source.conversion}
                    </p>
                    <small>{r.source.locator}</small>
                    <a href={r.source.url} target="_blank" rel="noreferrer">{uiText("查看原始材料 ↗")}</a>
                    {r.source.sha256 && (
                      <details>
                        <summary>{uiText("来源版本与摘要")}</summary>
                        <p>{r.source.version}</p>
                        <code>{r.source.sha256}</code>
                      </details>
                    )}
                  </>
                )
              )}
              {r.kind !== 'sec' && (
                <>
                  <h3>{uiText("依据与修订")}</h3>
                  <p>{r.reason}</p>
                  {r.change !== r.reason && <p>{r.change}</p>}
                </>
              )}
              <div className="ff-actions">
                {!ro &&
                  current?.revision === r.revision &&
                  ['formula', 'assumption'].includes(r.kind) && (
                    <button onClick={() => begin(r.kind, r)}>{uiText("修订并保留原版")}</button>
                  )}
                {!ro && <button onClick={() => begin('assumption', r)}>{uiText("另建情景假设")}</button>}
                {!ro && r.kind === 'external' && (
                  <button disabled={busy} onClick={() => decision(r.allowed ? 'deny' : 'allow')}>
                    {r.allowed ? uiText("撤销此版复用") : uiText("允许 Agent 复用此版")}
                  </button>
                )}
                {!ro && r.pending && current?.revision === r.revision && (
                  <button disabled={busy} onClick={() => decision('review')}>{uiText("已复核本项")}</button>
                )}
                {r.allowed && !ro && (
                  <a href={carry(p, { kind: 'field', id: r.id, revision: r.revision })}>
                    {r.kind === 'sec' ? uiText("引用此项提问") : uiText("按此版本提问")} <ArrowUpRight />
                  </a>
                )}
              </div>
              <details>
                <summary>{uiText("查看关联公式与使用记录")}</summary>
                {!data && <small>{uiText("正在核对关联公式和会话…")}</small>}
                {rows
                  .filter((x) =>
                    Object.values(x.inputs || {}).some(
                      (t) => t.id === r.id && t.revision === r.revision,
                    ),
                  )
                  .map((x) => (
                    <button key={x.id} onClick={() => select(x)}>
                      {x.title} · v{x.revision}
                      {x.pending ? (" " + uiText("· 待复核")) : ''}
                    </button>
                  ))}
                <Impact key={r.id+r.revision} p={p} kind="field" ident={r.id} revision={r.revision}/>
                <UsagePanel p={p} kind="field" ident={r.id} title={uiText("哪些会话读取过这个字段 · 含历史版本")}/>
                <small>{uiText("上方列出直接下游公式。历史回答保留发送时的版本。")}</small>
              </details>
            </>
          ) : (
            <div className="ff-empty" aria-live="polite">
              <Database />
              {listError ? (
                <h3>{uiText("请重新读取目录")}</h3>
              ) : id && !result ? (
                <h3>{uiText("正在读取所选字段与历史版本…")}</h3>
              ) : id ? (
                <>
                  <h3>{result?.error ? uiText("未能读取字段") : uiText("该版本暂不可读")}</h3>
                  <p>{result?.error || uiText("请核对来源权限和版本。")}</p>
                  <button onClick={() => tick((x) => x + 1)}>{uiText("重新核对")}</button>
                </>
              ) : !data ? (
                <h3>{uiText("正在读取财务字段与公式…")}</h3>
              ) : (
                <>
                  <h3>{uiText("按来源浏览")}</h3>
                  <small>{uiText("公共库为已发布快照，项目内可另有更新的披露。按文件或披露日查找时分别列出两边的记录。")}</small>
                  <div className="ff-groups">
                    {Object.entries(data.public_unavailable ? {} : pub.options?.counts || {}).map(
                      ([k, n]) => (
                        <button
                          key={k}
                          onClick={() => {
                            setScope('public');
                            setFilters({ kind: [k] });
                            find('');
                          }}
                        >
                          {names[k]}
                          <strong>{n.toLocaleString()}</strong>
                        </button>
                      ),
                    )}
                  </div>
                  <small>{uiText("公共库按科目、期间、单位和口径归并，保留每次披露。全库查询中，与项目同口径同值的公开数字优先显示项目字段，可从详情查看公开披露。原文表格供核对，未逐格确认为财务事实。")}</small>
                  <h3>{uiText("匹配的记录")}</h3>
                  {data &&
                    !data.public_unavailable &&
                    pub.visible &&
                    pub.page?.rows.slice(0, 3).map((x) => (
                      <button key={x.key} className="ff-recent" onClick={() => pick(x.key, x.edition)}>
                        {x.issuer} ·{' '}
                        {x.kind === 'table'
                          ? (x.form || uiText("原文表格")) + (" " + uiText("· 表内节选") + " ") + x.title
                          : x.title}
                        <b>{x.end || x.day}</b>
                      </button>
                    ))}
                  {selected.slice(0, 5).map((x) => (
                    <button key={x.id} className="ff-recent" onClick={() => select(x)}>
                      {x.title} · {x.period}
                      <b>{val(x)}</b>
                    </button>
                  ))}
                </>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
