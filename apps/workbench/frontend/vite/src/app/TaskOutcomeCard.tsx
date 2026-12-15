import { uiText } from '../i18n/locale';
import type { TaskOutcome } from "../api/reportSessions";

const status = { submitted: uiText("底稿已提交"), needs_attention: uiText("任务待处理"), error: uiText("执行失败"), cancelled: uiText("已取消"), incomplete: uiText("未完成") };
const coverage = { completed: "作者认为已完成", partial: "部分完成", not_completed: "未完成", not_applicable: "作者认为不适用" };
const owner: Record<string,string> = {author:"原作者",lead:"研究负责人",data_tool:"资料或工具",reviewer:"复核者",user:"用户"};
const field: Record<string,string> = {thesis:"核心判断",mechanism:"机制分析",narrative_markdown:"底稿正文",claims:"主张",counterevidence:"反证",what_would_change:"判断改变条件",open_gaps:"未解决缺口"};
const locate = (row: {claim_ids: string[]; fields: string[]}) => [...row.claim_ids, ...row.fields.map(f=>field[f] || f)].join("、") || "未提供具体位置";

export function TaskOutcomeCard({note}: {note: TaskOutcome}) {
  return <section aria-label={uiText("任务结果说明")}>
    <strong>{status[note.execution_status]}</strong>
    <p>{note.author_note?.summary || (note.author_note_status === "invalid" ? uiText("作者说明格式无效，以下保留实际执行记录。") : uiText("未提供作者任务说明，以下仅展示已有记录。"))}</p>
    <small>{uiText("本次交接记录 · 作者完成度不代表独立复核通过。后续修改与复核请查看相应阶段。")}</small>
    {note.stop_reason && <p>{uiText("停止原因：")}{note.stop_reason}</p>}
    {!!note.author_note?.issues.length && <ul>{note.author_note.issues.map((issue,i)=><li key={i}>{issue.description}<p>{uiText("建议：")}{issue.next_action} · {owner[issue.suggested_owner] || issue.suggested_owner}</p></li>)}</ul>}
    <details><summary>{uiText("查看目标覆盖与修改定位")}</summary>
      {note.success_criteria.map((criterion,i) => <div key={i}><strong>{criterion}</strong>{note.author_note?.coverage.filter(c=>c.criterion===criterion).length ? note.author_note.coverage.filter(c=>c.criterion===criterion).map((row,j)=><p key={j}>{coverage[row.status]}：{row.explanation}<br/>{uiText("定位：")}{locate(row)}</p>) : <p>{uiText("尚未提供此项完成情况。")}</p>}</div>)}
      {note.author_note?.changes && <p>{uiText("本次修改：")}{note.author_note.changes}</p>}
      {!!note.runtime_changes?.length && <div><strong>{uiText("系统记录的实际修改")}</strong>
        {note.runtime_changes.map((change,i)=><p key={i}>{[...change.changed_claim_ids,
          ...change.locations.map(row=>field[row.path.slice(1)] || (row.path === "/task_note" ? "任务说明" : row.path))].join("、") || uiText("研究内容未变化")}</p>)}
        <small>{uiText("位置变化已记录；是否解决研究问题，以后续独立复核为准。")}</small></div>}
      {note.author_note?.issues.map((issue,i)=><p key={i}>{uiText("问题") + " "}{issue.issue_id} · {locate(issue)}</p>)}
      {note.open_gaps.map((gap,i)=><p key={i}>{uiText("研究缺口：")}{gap}</p>)}
      {!!note.navigation_issues.length && <p>{uiText("任务说明存在未匹配目标或定位，需核对：")}{note.navigation_issues.join("；")}</p>}
      {note.validation_locations.map((location,i)=><p key={i}>{uiText("提交校验位置：")}{location.join(" / ")}</p>)}
      <p>{uiText("记录绑定任务：")}{note.task_id}{" " + uiText("· 尝试：")}{note.attempt_id || uiText("未记录")}</p>
      <p style={{overflowWrap:"anywhere"}}>{uiText("本次")}{note.artifact_status === "candidate" ? uiText("候选") : uiText("提交")}{uiText("版本：")}{note.artifact_digest || uiText("没有产物")}</p>
      <small>{uiText("费用以本次用量记录为准；此说明不代表费用已全部确认。")}</small>
    </details>
  </section>;
}
