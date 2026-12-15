import { uiText } from '../i18n/locale';
import {PickField} from './FieldPins';
import { useBuffer } from './ResearchDraft';
import { useEffect, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';
import { assetRequest } from '../api/assetWorkspace';
import { failure, dateLabel, workUrl } from '../api/projectWork';
import {
  carry,
  current,
  desk,
  keyOf,
  link,
  versions,
  type Desk,
  type Scenario,
  type Param,
} from '../api/desk';
const labels: Record<string, string> = {
  ocf: uiText("基期经营现金流"),
  capex: uiText("基期购建支出"),
  ocf_growth: uiText("经营现金流增速"),
  capex_growth: uiText("购建支出增速"),
};
function fresh(q?: string | null, v?: string | null): Scenario {
  return {
    id: '',
    revision: 0,
    updated_at: '',
    title: '扩建支出覆盖测算',
    question_id: q || null,
    question_revision: v ? +v : null,
    period: '',
    unit: '',
    reason: '',
    parameters: Object.keys(labels).map((key) => ({
      key,
      period: '',
      unit: key.endsWith('growth') ? '%' : '',
      value: '',
      source: '',
      reason: '',
      condition: '',
    })),
  };
}
const amountFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2})
const coverageFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:3})
function displayResult(raw:string|null|undefined,coverage:boolean){
  if(raw==null||raw.trim()==='')return '无法计算'
  const value=Number(raw)
  if(!Number.isFinite(value)||Math.abs(value)>Number.MAX_SAFE_INTEGER)return raw
  return (coverage?coverageFormat:amountFormat).format(value)
}
function Result({ r }: { r: Scenario['results'] }) {
  return r ? (
    <div className="rd-stats">
      {Object.entries({
        ocf: '预计经营现金流',
        capex: '预计购建支出',
        coverage: '覆盖倍数',
        gap: '剩余现金（负数为缺口）',
      }).map(([k, t]) => (
        <div key={k}>
          <small>{t}</small>
          <b title={r[k]??undefined}>{displayResult(r[k],k==='coverage')}</b>
        </div>
      ))}
    </div>
  ) : null;
}
export function Scenarios({
  project: p,
  loadSources,
  data: d,
  ro,
  save,
  busy,
  error,
}: {
  project: string;
  loadSources?:()=>void;
  data: Omit<Desk,'work'> & {work?:Desk['work']};
  ro: boolean;
  save: (path: string, body: object, done: (row: Scenario) => void) => void;
  busy: boolean;
  error: ReactNode;
}) {
  const [params, set] = useSearchParams(),
    id = params.get('model'),
    rev = params.get('revision'),
    all = versions(d.models),
    latest = current(all);
  const selected = params.has('new')
    ? undefined
    : id
      ? all.find((x) => x.id === id && (!rev ? latest.includes(x) : x.revision === +rev))
      : latest[0];
  const open = (x?: Scenario) =>
    set({
      project: p,
      view: 'scenarios',
      ...(x ? { model: x.id, revision: String(x.revision) } : { new: '1' }),
    });
  if (id && !selected)
    return (
      <p>{uiText("正在核对版本。若该版本已不可用，请")}<a href={link(p, 'scenarios')}>{uiText("返回模型列表")}</a>。
      </p>
    );
  const old = !!selected && !latest.includes(selected);
  return (
    <>
      <div className="rd-row">
        <h2>{uiText("现金流覆盖测算")}</h2>
        {all.length > 0 && (
          <label>{uiText("模型与版本")}<select
              value={selected ? keyOf(selected) : ''}
              onChange={(e) => open(all.find((x) => keyOf(x) === e.target.value))}
            >
              <option disabled value="">{uiText("新模型")}</option>
              {all.map((x) => (
                <option key={keyOf(x)} value={keyOf(x)}>
                  {x.title} · v{x.revision} · {dateLabel(x.updated_at)}
                </option>
              ))}
            </select>
          </label>
        )}
        {!ro && <button onClick={() => open()}>{uiText("＋ 新建模型")}</button>}
        {selected && !ro && (
          <a href={carry(p, { ...selected, kind: 'model' })}>{uiText("带入已保存的 v")}{selected.revision} ↗</a>
        )}
      </div>
      {old && <p>{uiText("正在读历史版本。请在最新版本上修订。")}</p>}
      {!selected && ro ? (
        uiText("暂无可读版本")
      ) : (
        <Editor
          key={selected ? keyOf(selected) : 'new' + params.get('question')}
          {...{ p, d, save, busy, open, error, selected, loadSources }}
          ro={ro || old}
          initial={selected || fresh(params.get('question'), params.get('qv'))}
        />
      )}
    </>
  );
}
function Editor({
  loadSources,
  p,
  d,
  initial,
  selected,
  ro,
  busy,
  save,
  open,
  error,
}: {
  p: string;
  loadSources?:()=>void;
  d: Omit<Desk,'work'> & {work?:Desk['work']};
  initial: Scenario;
  selected?: Scenario;
  ro: boolean;
  busy: boolean;
  save: (path: string, body: object, done: (row: Scenario) => void) => void;
  open: (m: Scenario) => void;
  error: ReactNode;
}) {
  const [draft, edit] = useBuffer<Scenario | undefined>(
      'scenario:' +
        JSON.stringify([p, initial.id, initial.revision, initial.question_id, initial.question_revision]),
      () => undefined,
    ),
    m = ro || !draft ? { ...initial, reason: '' } : draft,
    set = (next: Scenario) => edit(next),
    [preview, show] = useState<{ key: string; result?: Scenario['results']; error?: string }>();
  const { id, revision, title, period, unit, reason, question_id, question_revision, parameters } = m,
    body = {
      revision,
      title,
      period,
      unit,
      reason,
      question_id,
      question_revision,
      parameters,
      ...(id ? { id } : {}),
    },
    json = JSON.stringify(body);
  const choices = [...(d.work?.items||[]),...(d.documents||[])];
  useEffect(() => {
    if (
      ro ||
      (selected && !draft) ||
      !m.period ||
      !m.unit ||
      m.parameters.some((x) => !x.value || !x.source || !x.period || !x.unit)
    )
      return;
    let live = true;
    const t = setTimeout(
      () =>
        assetRequest<Scenario>(desk(p) + '/preview', 'POST', JSON.parse(json)).then(
          (r) => {
            if (live) show({ key: json, result: r.results });
          },
          (e) => {
            if (live) show({ key: json, error: failure(e) });
          },
        ),
      400,
    );
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [json, p, ro, !!selected, !!draft]);
  const change = (a: Param, v: Partial<Param>) =>
    set({ ...m, parameters: m.parameters.map((x) => (x === a ? { ...x, ...v } : x)) });
  const q = d.questions.find((x) => x.id === m.question_id && x.revision === m.question_revision);
  return (
    <form
      className="rd-form"
      onSubmit={(e) => {
        e.preventDefault();
        save('models', body, (row) => {
          edit(undefined);
          open(row);
        });
      }}
    >
      <details className="scenario-method"><summary>{uiText("计算口径与单位")}</summary>
        <p>{uiText("预计经营现金流和预计购建支出均按基期金额 ×（1 ＋ 增速）计算。覆盖倍数为经营现金流 ÷ 购建支出，剩余现金为两者之差。购建支出取正数，两项金额单位须一致。增速填百分数，如 35 表示 35%。")}</p>
      </details>
      {selected && (
        <>
          <b>{uiText("已保存 · v")}{selected.revision} · {selected.period} · {selected.unit}
          </b>
          <Result r={selected.results} />
          <small>{selected.reason}</small>
          {(selected as Scenario & { review_hints?: string[] }).review_hints?.map((h, i) => (
            <p key={i} role="status">{uiText("建议复核 ·") + " "}{h}
            </p>
          ))}
        </>
      )}
      <fieldset disabled={ro || busy}>
        <div className="rd-row">
          <label>{uiText("模型名称")}<input
              required
              maxLength={160}
              value={m.title}
              onChange={(e) => set({ ...m, title: e.target.value })}
            />
          </label>
          <label>{uiText("预测期")}<input
              required
              maxLength={80}
              value={m.period}
              onChange={(e) =>
                set({
                  ...m,
                  period: e.target.value,
                  parameters: m.parameters.map((x) =>
                    !x.field_id && x.key.endsWith('growth') && x.period === m.period ? { ...x, period: e.target.value } : x,
                  ),
                })
              }
            />
          </label>
          <label>{uiText("金额单位")}<input
              required
              maxLength={40}
              placeholder={uiText("如百万美元")}
              value={m.unit}
              onChange={(e) =>
                set({
                  ...m,
                  unit: e.target.value,
                  parameters: m.parameters.map((x) =>
                    !x.field_id && x.unit === m.unit ? { ...x, unit: e.target.value } : x,
                  ),
                })
              }
            />
          </label>
          <label>{uiText("关联判断")}<select
              value={q ? keyOf(q) : ''}
              onChange={(e) => {
                const x = d.questions.find((y) => keyOf(y) === e.target.value);
                set({ ...m, question_id: x?.id || null, question_revision: x?.revision || null });
              }}
            >
              <option value="">{uiText("独立测算")}</option>
              {versions(d.questions).map((x) => (
                <option key={keyOf(x)} value={keyOf(x)}>
                  {x.title} · v{x.revision}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="rd-params">
          {m.parameters.map((a) => (
            <section key={a.key}>
              <h3>{labels[a.key]}</h3>
              <div className="rd-row">
                {(['value', 'period', 'unit'] as const).map((k) => (
                  <label key={k}>
                    {{ value: '值', period: '期间', unit: '单位' }[k]}
                    <input
                      aria-label={labels[a.key] + { value: '值', period: '期间', unit: '单位' }[k]}
                      required
                      readOnly={!!a.field_id}
                      value={a[k]}
                      onChange={(e) => change(a, { [k]: e.target.value })}
                    />
                  </label>
                ))}
              </div>
              <details key={selected?.id||'new'} open={!selected||undefined}><summary>{uiText("来源与改判条件")}</summary>
              {a.field_id&&<p><a target="_blank" rel="noopener" href={link(p,'database',{field:a.field_id,revision:String(a.field_revision)})}>{uiText("固定字段 v")}{a.field_revision} ↗</a> <button type="button" onClick={()=>change(a,{field_id:null,field_revision:null,source:''})}>{uiText("解除绑定后编辑")}</button></p>}
              {!ro&&<PickField p={p} pick={x=>change(a,{field_id:x.id,field_revision:x.revision,value:x.value,period:x.period,unit:x.unit,source:x.title+' · v'+x.revision})}/>}
              <label>{uiText("依据片段")}<select
                  disabled={!d.work}
                  value={a.item_id ? a.item_id + ':' + a.item_revision : ''}
                  onChange={(e) => {
                    const x = choices.find((i) => keyOf(i) === e.target.value);
                    change(a, {
                      item_id: x?.id || null,
                      item_revision: x?.revision || null,
                      source: a.source || x?.title || '',
                    });
                  }}
                >
                  <option value="">{uiText("手填来源")}</option>
                  {a.item_id &&
                    !choices.some((x) => x.id === a.item_id && x.revision === a.item_revision) && (
                      <option value={a.item_id + ':' + a.item_revision}>
                        {d.work?uiText("固定的旧片段"):uiText("已选片段")} · v{a.item_revision}
                      </option>
                    )}
                  {choices.map((x) => (
                    <option key={keyOf(x)} value={keyOf(x)}>
                      {x.title} · v{x.revision}
                    </option>
                  ))}
                </select>
              </label>
              {!ro&&!d.work&&loadSources&&<button type="button" onClick={loadSources}>{uiText("选择项目依据")}</button>}
              {a.item_id && (
                <a
                  target="_blank"
                  rel="noopener"
                  href={
                    d.documents?.some((x) => x.id === a.item_id)
                      ? link(p, 'network', { document: a.item_id })
                      : workUrl(p, a.item_id) + '&revision=' + a.item_revision
                  }
                >{uiText("核对依据 ↗")}</a>
              )}
              {(['source', 'reason', 'condition'] as const).map((k) => (
                <label key={k}>
                  {{ source: '来源或假设依据', reason: '取值或改动理由', condition: '何时需要重新验证' }[k]}
                  <input
                    maxLength={500}
                    required={k === 'source'}
                    value={a[k] || ''}
                    onChange={(e) => change(a, { [k]: e.target.value })}
                  />
                </label>
              ))}
              </details>
            </section>
          ))}
        </div>
        {!ro && (
          <label>{uiText("本版说明")}{selected && uiText("（修订必填）")}
            <input
              required={!!selected}
              maxLength={1000}
              value={m.reason}
              onChange={(e) => set({ ...m, reason: e.target.value })}
            />
          </label>
        )}
      </fieldset>
      {!ro && (!selected || draft) && (
        <div className="rd-preview" aria-live="polite">
          <strong>{uiText("当前试算 · 尚未保存")}</strong>
          {selected && (
            <small>{" " + uiText("修改数值后，请填写对应参数的改动理由和本版说明。带入会话使用已保存的版本。")}</small>
          )}
          {preview?.key === json ? (
            <>
              {preview.error}
              <Result r={preview.result} />
            </>
          ) : (
            uiText("填写期间、单位、数值与来源后自动试算。")
          )}
          {error}
          <button className="pw-primary" disabled={busy}>
            {selected ? uiText("保存新版本") : uiText("保存首版")}
          </button>
        </div>
      )}
    </form>
  );
}
