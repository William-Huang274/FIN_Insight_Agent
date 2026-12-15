import { uiText } from '../i18n/locale';
import { useRef } from 'react';
import type { TraceAction, EvidenceItem } from './evidence';
const labels = {
  matched: uiText("本批已对平"),
  mismatch: uiText("本批存在差额"),
  incomplete: uiText("本批对账不完整"),
  not_checked: uiText("本批未对账"),
};
export function checkLabel(action: TraceAction) {
  return action.reconciliation ? labels[action.reconciliation] : '';
}
export function CheckSummary({
  action,
  items,
  choose,
}: {
  action: TraceAction;
  items: EvidenceItem[];
  choose: (item: EvidenceItem) => void;
}) {
  const status = checkLabel(action);
  const breakdown = useRef<HTMLDetailsElement>(null);
  function showFormula(item: EvidenceItem) {
    if (breakdown.current?.open) {
      breakdown.current.open = false;
      breakdown.current.querySelector('summary')?.focus({ preventScroll: true });
    }
    choose(item);
  }
  if (!status && !action.signals?.length && !action.warnings?.length) return null;
  const rows = items.filter((i) => i.action_id === action.id && i.kind === 'calculation');
  return (
    <section className="calc-period" aria-label={uiText("本批对账")}>
      <strong>{status || uiText("未记录对账状态")}</strong>
      <small>{" " + uiText("对账差额为分项合计减对照值。算术结果仍需核对期间和财务口径。")}</small>
      {action.warnings?.map((w, i) => (
        <p key={i} className="read-warning">
          {w}
        </p>
      ))}
      {action.signals?.map((s, i) => (
        <p key={i}>
          {s.label} · {s.period} · {s.signal}
          {s.rows.map((id, j) => {
            const found = rows.filter((r) => r.source_id === id);
            return found.length === 1 ? (
              <button key={j} className="trace-button" onClick={() => showFormula(found[0])}>
                {found[0].title}
              </button>
            ) : (
              <small key={j}>{" " + uiText("未定位到该行")}</small>
            );
          })}
        </p>
      ))}
      <details ref={breakdown}>
        <summary>{uiText("查看本批计算明细（")}{rows.length}{" " + uiText("行）")}</summary>
        <div style={{ overflowX: 'auto' }}>
          <table>
            <thead>
              <tr>
                <th>{uiText("项目与期间")}</th>
                <th>{uiText("结果")}</th>
                <th>{uiText("单位")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    <button className="trace-button" onClick={() => showFormula(r)}>
                      {r.title}
                    </button>
                  </td>
                  <td>{r.value ?? uiText("未取得")}</td>
                  <td>{r.unit || uiText("未注明")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
