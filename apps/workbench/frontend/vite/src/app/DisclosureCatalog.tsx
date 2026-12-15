import { uiText } from '../i18n/locale';
import { useState, useEffect, useRef } from 'react';
import { assetRequest } from '../api/assetWorkspace';
import { failure } from '../api/projectWork';
import { Search, SlidersHorizontal } from 'lucide-react';
import './disclosure-catalog.css';

export type Card = {
  key: string;
  edition?: string;
  title: string;
  issuer: string;
  sector: string;
  fy: string;
  fp: string;
  kind: string;
  start: string;
  end: string;
  day: string;
  form: string;
  account: string;
  topic: string;
  value: string;
  unit: string;
};
type Edition = Card & {
  scope?: string;
  document?: string;
  url?: string;
  original?: string;
  quote?: string;
  expression?: string;
  qualifier?: string;
  table?: string;
  grid?: [string, number, number, string][][];
  ordinal?: number;
  inputs?: { key?: string; title: string; value: string; unit: string; url: string }[];
  other?: { day: string; document: string; url: string; original?: string }[];
};
export type Filters = Record<string, string[]>;
type Options = Filters & { counts?: Record<string, number> };
type Page = { rows: Card[]; total: number };
export const names: Record<string, string> = {
  sec: uiText("SEC 披露"),
  reported: uiText("其他披露"),
  industry: uiText("行业指标"),
  external: uiText("第三方财务"),
  market: uiText("第三方行情"),
  fx: uiText("第三方汇率"),
  holding: uiText("机构持仓"),
  counterparty: uiText("交易对手指标"),
  macro: uiText("宏观指标"),
  review: uiText("待核观察"),
  table: uiText("原文表格"),
  derived: uiText("公开库计算"),
  formula: uiText("项目公式"),
  assumption: uiText("项目假设"),
  pending: uiText("待复核"),
  instant: uiText("时点"),
  M9: uiText("前三季累计"),
  H1: uiText("上半年累计"),
  FY: uiText("全年"),
  other: uiText("其他期间"),
  unknown: uiText("未核定"),
  '?': uiText("未核定"),
  yes: uiText("允许按项目字段复用"),
  no: uiText("限制复用"),
};
export const period = (x: Partial<Card>) =>
  [
    x.fy ? 'FY ' + x.fy : '',
    x.fp ? names[x.fp] || x.fp : '',
    [x.start, x.end].filter(Boolean).join(' 至 '),
  ]
    .filter(Boolean)
    .join(' · ');
export const amount = (x: { value: string; unit: string }) =>
  x.value == null || x.value === ''
    ? ''
    : String(x.value).replace(
        /^(-?\d+)(\.\d+)?$/,
        (_, a, b) =>
          a.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (b?.replace(/0+$/, '').replace(/\.$/, '') || ''),
      ) +
      ' ' +
      (({ USD: '美元', shares: '股' } as Record<string, string>)[x.unit] || x.unit || '');
export function allowed(f: Filters, k: string, v?: string) {
  return !f[k]?.length || f[k].includes(v || '?');
}
export function between(f: Filters, v: string | undefined, a: string, b: string) {
  return (!f[a]?.length || (!!v && v >= f[a][0])) && (!f[b]?.length || (!!v && v <= f[b][0]));
}
const titles: Record<string, string> = {
  issuer: uiText("公司或主体"),
  sector: uiText("行业"),
  kind: uiText("来源与类型"),
  fy: uiText("归属财年"),
  fp: uiText("财务期间"),
  account: uiText("科目分类"),
  topic: uiText("具体科目"),
  form: uiText("文件类型"),
  reuse: uiText("项目复用权限"),
};
function Facet({
  label,
  values,
  picked,
  change,
}: {
  label: string;
  values: string[];
  picked: string[];
  change: (a: string[]) => void;
}) {
  const [term, set] = useState(''),
    [limit, more] = useState(80);
  const list = Array.from(new Set([...picked, ...values])).filter((v) =>
    (names[v] || v).toLowerCase().includes(term.toLowerCase()),
  );
  return (
    <details
      className="dc-menu"
      onToggle={(e) => {
        const el = e.currentTarget;
        if (el.open)
          el.parentElement?.querySelectorAll('details').forEach((d) => {
            if (d !== el) d.open = false;
          });
      }}
      onBlur={(e) => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node))
          e.currentTarget.open = false;
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.currentTarget.open = false;
      }}
    >
      <summary>
        {label}
        {picked.length ? ' · ' + picked.length : ''}
      </summary>
      <div>
        {values.length > 10 && (
          <input
            aria-label={uiText("查找") + label}
            placeholder={uiText("查找") + label}
            value={term}
            onChange={(e) => set(e.target.value)}
          />
        )}
        {list.slice(0, limit).map((v) => (
          <label key={v}>
            <input
              type="checkbox"
              checked={picked.includes(v)}
              onChange={(e) => change(e.target.checked ? [...picked, v] : picked.filter((x) => x !== v))}
            />
            {names[v] || v}
          </label>
        ))}
        {list.length > limit && <button onClick={() => more(limit + 100)}>{uiText("更多")}</button>}
        <button onClick={() => change([])}>{uiText("清除此项")}</button>
        <button onClick={(e) => (e.currentTarget.closest('details')!.open = false)}>{uiText("完成")}</button>
      </div>
    </details>
  );
}
export function usePublic(
  base: string,
  query: string,
  f: Filters,
  omit: string[],
  scope: string,
  seq: number | string,
  enabled: boolean,
) {
  const [phase,setPhase]=useState(""),[options, opt] = useState<Options>(),
    [error, fail] = useState(''),
    [page, save] = useState<Page>(),
    [offset, move] = useState(0),
    [loading, wait] = useState(false);
  const body = JSON.stringify({
    term: query,
    filters: Object.fromEntries(Object.entries(f).filter(([k, v]) => k !== 'reuse' && v.length)),
    omit: scope === 'all' ? omit : [],
  });
  const lastQuery = useRef(query);
  const visible = scope !== 'project' && !f.reuse?.length;
  useEffect(() => move(0), [body, scope]);
  useEffect(() => {
    let live = true;
    let timer: number;
    const read = () =>
      assetRequest<Options & { pending?: boolean;phase?:string }>(base + '/library/options').then(
        (x) => {
          if (!live) return;
          if (x.pending) {
            setPhase(x.phase||"正在核验公共库");opt(undefined);
            timer = window.setTimeout(read, 1500);
            return;
          }
          setPhase("");opt(x);
        },
        (e) => {
          if (live) {
            opt(undefined);
            wait(false);
            fail(failure(e));
          }
        },
      );
    void read();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [base, seq]);
  useEffect(() => {
    let live = true;
    if (options) fail('');
    save(undefined);
    wait(visible && enabled && !options);
    if (!visible || !enabled || !options?.counts) return;
    wait(true);
    const delay = lastQuery.current === query ? 0 : 160;
    lastQuery.current = query;
    const timer = setTimeout(
      () =>
        assetRequest<Page>(base + '/library/search', 'POST', { ...JSON.parse(body), offset })
          .then(
            (x) => {
              if (live && Array.isArray(x?.rows) && typeof x.total === 'number') save(x);
            },
            (e) => {
              if (live) fail(failure(e));
            },
          )
          .finally(() => {
            if (live) wait(false);
          }),
      delay,
    );
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [base, body, offset, visible, enabled, seq, options]);
  return { phase,options, error, page, offset, move, loading, visible };
}
export function Controls({
  options,
  extra,
  q,
  find,
  scope,
  setScope,
  f,
  change,
}: {
  options?: Options;
  extra: Filters;
  q: string;
  find: (v: string) => void;
  scope: string;
  setScope: (v: string) => void;
  f: Filters;
  change: (v: Filters) => void;
}) {
  const [open, show] = useState(() => !window.matchMedia('(max-width:640px)').matches);
  useEffect(() => {
    const outside = (e: PointerEvent) =>
      document.querySelectorAll<HTMLDetailsElement>('.dc-menu[open]').forEach((m) => {
        if (!m.contains(e.target as Node)) m.open = false;
      });
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, []);
  const update = (k: string, v: string[]) => change({ ...f, [k]: v });
  return (
    <div className="dc-tools">
      <div className="dc-bar">
        <select aria-label={uiText("查询范围")} value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="all">{uiText("全库与本项目")}</option>
          <option value="public">{uiText("仅公共库")}</option>
          <option value="project">{uiText("仅本项目")}</option>
        </select>
        <label>
          <Search />
          <input
            type="search"
            maxLength={160}
            aria-label={uiText("搜索全库")}
            placeholder={uiText("搜索公司、科目、指标或表格内容")}
            value={q}
            onChange={(e) => find(e.target.value)}
          />
        </label>
        <button aria-expanded={open} onClick={() => show(!open)}>
          <SlidersHorizontal />
          {open ? uiText("收起筛选") : uiText("展开筛选")}
        </button>
        <button
          onClick={() => {
            change({});
            find('');
            setScope('all');
          }}
        >{uiText("重置")}</button>
      </div>
      {open && (
        <>
          <div className="dc-facets">
            {Object.entries(titles).map(([k, label]) => (
              <Facet
                key={k}
                label={label}
                values={Array.from(
                  new Set([
                    ...(extra[k] || []),
                    ...(options?.[k] || []),
                    ...(['fy', 'fp'].includes(k) ? ['?'] : []),
                  ]),
                )}
                picked={f[k] || []}
                change={(v) => update(k, v)}
              />
            ))}
          </div>
          <div className="dc-dates">
            {Object.entries({
              from_date: uiText("期末起"),
              to_date: uiText("期末止"),
              published_from: uiText("披露或可用日起"),
              published_to: uiText("披露或可用日止"),
            }).map(([k, label]) => (
              <label key={k}>
                {label}
                <input
                  type="date"
                  value={f[k]?.[0] || ''}
                  onChange={(e) => update(k, e.target.value ? [e.target.value] : [])}
                />
              </label>
            ))}
          </div>
        </>
      )}
      <div className="dc-chips">
        {Object.entries(f).flatMap(([k, vs]) =>
          vs.map((v) => (
            <button
              key={k + v}
              onClick={() =>
                update(
                  k,
                  vs.filter((y) => y !== v),
                )
              }
            >
              {titles[k] ||
                (
                  {
                    from_date: uiText("期末起"),
                    to_date: uiText("期末止"),
                    published_from: uiText("披露起"),
                    published_to: uiText("披露止"),
                  } as Record<string, string>
                )[k]}{' '}
              · {names[v] || v} ×
            </button>
          )),
        )}
      </div>
      {f.reuse?.length > 0 && <small>{uiText("复用权限仅适用于本项目已登记的字段。")}</small>}
    </div>
  );
}
export function PublicList({
  state: s,
  pick,
  active,
}: {
  state: ReturnType<typeof usePublic>;
  pick: (k: string, edition?: string) => void;
  active: string;
}) {
  if (!s.visible) return null;
  return (
    <>
      <h3>{uiText("公共库") + " "}{s.page?.total.toLocaleString()}</h3>
      {s.loading && <small>{uiText("正在查询公开记录…")}</small>}
      {s.error && <p role="alert">{s.error}{" " + uiText("可继续查看项目字段。")}</p>}
      {s.page && (
        <>
          <small>
            {s.page.total
              ? String(s.offset + 1) + '–' + (s.offset + s.page.rows.length)
              : uiText("没有匹配的公开记录")}
          </small>
          {s.page.total > 40 && (
            <div className="dc-bar">
              <button aria-label={uiText("向前翻页")} disabled={!s.offset} onClick={() => s.move(s.offset - 40)}>
                ←
              </button>
              <button
                aria-label={uiText("向后翻页")}
                disabled={s.offset + 40 >= s.page.total}
                onClick={() => s.move(s.offset + 40)}
              >
                →
              </button>
            </div>
          )}
          {s.page.rows.map((x) => (
            <button key={x.key} aria-current={x.key === active} onClick={() => pick(x.key, x.edition)}>
              <small>
                {x.issuer} · {names[x.kind]}
              </small>
              {x.kind === 'table' ? (
                <span className="dc-excerpt" title={x.title}>{uiText("表内节选") + " "}{x.title}
                </span>
              ) : (
                <b>{x.title}</b>
              )}
              <small>{[period(x), x.form, x.day].filter(Boolean).join(' · ')}</small>
              <strong>{amount(x)}</strong>
            </button>
          ))}
          <div className="dc-bar">
            <button
              disabled={!s.offset}
              onClick={(e) => {
                e.currentTarget.closest('aside')?.scrollTo(0, 0);
                s.move(s.offset - 40);
              }}
            >{uiText("上一页")}</button>
            <button
              disabled={s.offset + 40 >= s.page.total}
              onClick={(e) => {
                e.currentTarget.closest('aside')?.scrollTo(0, 0);
                s.move(s.offset + 40);
              }}
            >{uiText("下一页")}</button>
          </div>
        </>
      )}
    </>
  );
}
function Grid({ row }: { row: Edition }) {
  const cells =
    row.grid ||
    row.table
      ?.split('\n')
      .filter((_, i) => i !== 1)
      .map((line) =>
        line
          .trim()
          .replace(/^\||\|$/g, '')
          .split('|')
          .map((v) => [v, 1, 1, 'td'] as [string, number, number, string]),
      ) ||
    [];
  return (
    <>
      <p>{uiText("表内数字待核。请对照表头、单位、脚注和各列期间。")}</p>
      <div className="dc-table">
        <table>
          <tbody>
            {cells.map((r, i) => (
              <tr key={i}>
                {r.map(([v, h, w, t], j) => (
                  <td
                    key={j}
                    rowSpan={Math.min(h || 1, 1000)}
                    colSpan={Math.min(w || 1, 1000)}
                    className={!v.trim() ? 'dc-space' : t === 'th' ? 'dc-heading' : ''}
                  >
                    {v}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
export function PublicDetail({
  base,
  id,
  pick,
  edition,
  seq,
}: {
  base: string;
  id: string;
  pick: (k: string) => void;
  edition: string;
  seq: number;
}) {
  const [data, save] = useState<{ versions: Edition[]; summary: Card }>(),
    [error, fail] = useState(''),
    [index, set] = useState(0);
  useEffect(() => {
    let live = true;
    fail('');
    save(undefined);
    set(0);
    assetRequest<{ versions: Edition[]; summary: Card; selected: number }>(
      base + '/library/entry/' + encodeURIComponent(id) + '?edition=' + encodeURIComponent(edition),
    ).then(
      (x) => {
        if (live) {
          save(x);
          set(x.selected || 0);
        }
      },
      (e) => {
        if (live) fail(failure(e));
      },
    );
    return () => {
      live = false;
    };
  }, [base, id, seq, edition]);
  const r = data?.versions[index];
  if (!r || !data) return <p>{error || uiText("正在读取公开记录…")}</p>;
  return (
    <>
      <small>
        {names[r.kind]} · {r.issuer}
      </small>
      <h2>{r.kind === 'table' ? r.document || r.form || uiText("披露原表") : r.title}</h2>
      {r.value && (
        <div className="ff-result">
          <strong>{amount(r)}</strong>
          {r.qualifier && <p>{r.qualifier}</p>}
        </div>
      )}
      <dl className="dc-meta">
        <dt>
          {['derived', 'market', 'fx', 'macro'].includes(r.kind)
            ? uiText("可用日期")
            : ['counterparty', 'review'].includes(r.kind)
              ? uiText("披露或可用日")
              : uiText("披露日期")}
        </dt>
        <dd>{r.day || uiText("未核定")}</dd>
        <dt>{['market', 'fx'].includes(r.kind) ? uiText("交易日") : uiText("归属期间")}</dt>
        <dd>
          {period({ ...r, fy: r.fy || data.summary.fy, fp: r.fp || data.summary.fp }) ||
            (r.kind === 'table' ? uiText("请查原表各列") : uiText("未核定"))}
          {!data.summary.fy && ['sec', 'reported', 'derived', 'external'].includes(r.kind)
            ? (" " + uiText("· 财年未核定"))
            : ''}
        </dd>
        <dt>{uiText("来源文件")}</dt>
        <dd>
          {r.url ? (
            <a href={r.url} target="_blank" rel="noreferrer">
              {r.kind === 'table' ? uiText("查看原件") : r.document} ↗
            </a>
          ) : (
            r.document
          )}{' '}
          {r.original && (
            <a href={r.original} target="_blank" rel="noreferrer">{uiText("查看存档正文 ↗")}</a>
          )}
        </dd>
        {r.scope && (
          <>
            <dt>{uiText("口径")}</dt>
            <dd>{r.scope}</dd>
          </>
        )}
      </dl>
      {data.versions.length > 1 && (
        <label>{uiText("披露数值变化")}<select value={index} onChange={(e) => set(+e.target.value)}>
            {data.versions.map((v, i) => (
              <option key={i} value={i}>
                {v.day} · {v.form} · {amount(v)}
              </option>
            ))}
          </select>
          <small>{uiText("同口径数值发生变化。是否属于正式重述，请核对披露文件。")}</small>
        </label>
      )}
      {!!r.other?.length && (
        <details>
          <summary>{uiText("其他同值披露 ·") + " "}{r.other.length}</summary>
          {r.other.map((v, i) => (
            <p key={i}>
              {v.day}{' '}
              {v.url ? (
                <a href={v.url} target="_blank" rel="noreferrer">
                  {v.document} ↗
                </a>
              ) : (
                v.document
              )}
            </p>
          ))}
        </details>
      )}
      {r.quote && <blockquote>{r.quote}</blockquote>}
      {r.expression && (
        <p>{uiText("公式") + " "}<code>{r.expression}</code>
        </p>
      )}
      {r.inputs?.map((a, i) => (
        <p key={i}>
          {a.key ? (
            <button onClick={() => pick(a.key!)}>
              {a.title} · {amount(a)}
            </button>
          ) : (
            a.title + ' ' + amount(a)
          )}{' '}
          {a.url && (
            <a href={a.url} target="_blank" rel="noreferrer">{uiText("来源 ↗")}</a>
          )}
        </p>
      ))}
      {r.kind === 'table' && <Grid row={r} />}
    </>
  );
}
