import { uiText } from '../i18n/locale';
import type { Resolved } from '../api/desk';
import {ReadableCopy} from './ResearchMarkdown';
const labels: Record<string, string> = {
  ocf: uiText("经营现金流"),
  capex: uiText("购建支出"),
  ocf_growth: uiText("经营现金流增速"),
  capex_growth: uiText("购建支出增速"),
  coverage: uiText("覆盖倍数"),
  gap: uiText("剩余现金"),
  open: uiText("待核对"),
  watching: uiText("跟踪中"),
  verified: uiText("已验证"),
  rejected: uiText("已否定"),
  closed: uiText("已关闭"),
};
function origin(project: string, url: string) {
  try {
    const u = new URL(url, location.origin);
    return u.origin === location.origin &&
      !u.username &&
      !u.password &&
      u.pathname === '/workspace/projects' &&
      u.searchParams.get('project') === project
      ? u.pathname + u.search
      : undefined;
  } catch {
    return undefined;
  }
}
const str = (x: unknown) => (typeof x === 'string' ? x : '');
export function VersionText({ row, project }: { row: Resolved; project: string }) {
  const url = origin(project, row.url),
    original = <p style={{ whiteSpace: 'pre-wrap' }}>{row.text}</p>;
  function body() {
    if (row.kind === 'item') return <ReadableCopy text={row.text}/>;
    if(row.kind==='field'){try{const v=JSON.parse(row.text);return <>{v.records.map((x:any)=><p key={x.id+x.revision}><b>{x.title} · v{x.revision}</b>　{x.period}　{x.value} {x.unit}<br/>{x.expression} {x.reason}</p>)}<small>{v.notice}</small><details><summary>{uiText("完整输入与来源")}</summary>{original}</details></>}catch{return original}}
    try {
      const v = JSON.parse(row.text),
        q = row.kind === 'question' ? v : v.question;
      if (v.id !== row.id || v.revision !== row.revision) return original;
      return (
        <>
          {q && (
            <>
              <strong>
                {str(q.title)} · {labels[q.status] || str(q.status)}
              </strong>
              <p>{str(q.hypothesis)}</p>
              {Array.isArray(q.conditions) &&
                q.conditions.map((x: unknown, i: number) => <p key={i}>{uiText("核对条件 ·") + " "}{str(x)}</p>)}
              {q.review_on && <small>{uiText("复查日 ·") + " "}{str(q.review_on)}</small>}
            </>
          )}
          {row.kind === 'model' && (
            <>
              <strong>
                {str(v.period)}{" " + uiText("情景假设 ·") + " "}{str(v.unit)}
              </strong>
              {v.parameters.map((a: Record<string, unknown>) => (
                <p key={str(a.key)}>
                  {labels[str(a.key)]} · {str(a.period)} · {str(a.value)} {str(a.unit)}
                  <small>{[a.source, a.reason, a.condition].map(str).filter(Boolean).join(' · ')}</small>
                </p>
              ))}
              {Object.entries(v.results || {}).map(([k, value]) => (
                <p key={k}>{uiText("测算 ·") + " "}{labels[k] || k} {value == null ? uiText("无法计算") : str(value)}{' '}
                  {k === 'coverage' ? uiText("倍") : str(v.unit)}
                </p>
              ))}
              {(v.source_excerpts || []).map((a: Record<string, unknown>, i: number) => (
                <details key={i}>
                  <summary>{uiText("依据 ·") + " "}{str(a.title)} · v{String(a.item_revision)}
                  </summary>
                  <ReadableCopy text={str(a.text)}/>
                </details>
              ))}
            </>
          )}
          {v.reason && <p>{uiText("版本说明 ·") + " "}{str(v.reason)}</p>}
          <details>
            <summary>{uiText("查看带入的完整记录")}</summary>
            {original}
          </details>
        </>
      );
    } catch {
      return original;
    }
  }
  return (
    <div className="version-body">
      {body()}
      {url && (
        <a href={url} target="_blank" rel="noopener noreferrer">{uiText("在工作台查看 ↗")}</a>
      )}
    </div>
  );
}
