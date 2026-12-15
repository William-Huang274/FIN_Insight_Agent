import { uiText } from '../i18n/locale.ts';
import type {Event} from '../api/reportSessions';

const sourceLabels:Record<string,string>={
  find_model_workbooks:uiText("检索项目工作簿"),inspect_model_workbook:uiText("读取假设与公式"),
  diagnose_model_workbook:uiText("分析历史预测偏差"),backtest_model_copy:uiText("在副本上回测"),
  read_statement_rows:uiText("核对财报原表"),search_project_assets:uiText("检索项目资产"),read_project_asset:uiText("读取项目资产"),
  save_research_progress:uiText("保存阶段底稿"),run_isolated_python:uiText("隔离计算"),WriteWorkingNote:uiText("提交底稿修订"),
  save_sources_to_knowledge:uiText("保存研究资料"),read_financial_facts:uiText("核对财务数据"),
  read_filing:uiText("查阅监管原文"),read_filing_table:uiText("读取报表"),read_public_data:uiText("查询公开数据"),
  read_public_source:uiText("查阅公开网页"),
  read_company_library:uiText("查询公司原文与财务数据"),
  read_source_document:uiText("检索和阅读研究资料"),
  RequestSourceAction:uiText("查询研究资料"),
  RequestCalculationAction:uiText("核算指标"),
  submit_report_review:uiText("提交报告复核意见"),
  search_research_sources:uiText("查找报告依据"),
  submit_workpaper:uiText("提交研究底稿"),
  read_current_workpaper:uiText("阅读研究底稿"),
  read_current_source:uiText("核查引用原文"),
  RequestResearchAction:uiText("调整研究任务"),
  SubmitCaseReportAction:uiText("提交研究稿"),
  SubmitReportAction:uiText("提交报告"),
  SubmitWorkpaperAction:uiText("提交研究底稿"),
  find_related_research:uiText("查找相关历史研究"),
  read_research_history:uiText("查阅个人历史研究"),
  read_project_history:uiText("查阅本项目的组织研究"),
  list_saved_knowledge:uiText("查找已收藏来源"),
  read_saved_knowledge:uiText("阅读已收藏原文"),
  list_research_memory:uiText("查找已确认研究"),
  read_research_memory:uiText("阅读已确认研究"),
  list_task_materials:uiText("查看本次资料"),
  read_task_material:uiText("阅读本次资料"),
  query_financial_data:uiText("查询财务快照"),
  calculate_research_metric:uiText("核算研究指标"),
  ReadWorkingNote:uiText("阅读工作底稿"),
  discover_source_tools:uiText("查找可用资料入口"),
  get_research_method:uiText("查阅研究方法"),
  browse_context:uiText("查阅会话记录"),
};
export function sourceLabel(name?:string){
  return name && Object.hasOwn(sourceLabels,name) ? sourceLabels[name] : undefined;
}

export function isHistoryReceipt(e:Event){
  return e.kind==='stage'&&e.actor==='history'&&['discovery','read'].includes(e.event)
    &&['completed','partial'].includes(e.status||'')&&!!e.objective;
}

// Match only identified calls across a streamed update and its persisted receipt.
export const eventKey=(e:Event)=>JSON.stringify(e.run_id&&e.call_id
  ? [e.run_id,e.kind,e.actor,e.call_id,e.event,e.status,e.activity_index]
  : [e.run_id,e.kind,e.actor,e.task_id,e.tool,e.event,e.recorded_at,e.status,e.activity_index,e.objective]);

export function mergeEvents(saved:Event[],stream:Event[]):Event[]{
  const rows:Event[]=snapshots([...saved,...stream]);
  const positions=new Map<string,number>();
  for(const e of saved){
    if(generation(e))continue;
    const key=eventKey(e);
    // The same saved history receipt can appear in multiple projections.
    // Equal character counts at different times are separate reads.
    if(isHistoryReceipt(e)&&e.run_id&&e.recorded_at&&positions.has(key))continue;
    positions.set(key,rows.length);
    rows.push(e);
  }
  for(const e of stream){
    if(generation(e))continue;
    const key=eventKey(e),i=positions.get(key);
    if(i===undefined){positions.set(key,rows.length);rows.push(e);}
    else rows[i]={...e,...rows[i]};
  }
  return rows.sort((a,b)=>(Date.parse(a.recorded_at||'')||0)-(Date.parse(b.recorded_at||'')||0));
}

export type Activity={first:Event;last:Event;pending:boolean};
export function activities(events:Event[]):Activity[]{
  const calls=new Map<string,Activity>();
  const result:Activity[]=[];
  for(const e of events){
    const call=e.kind==='model'||e.kind==='tool';
    // Without an ID two simultaneous calls to the same tool cannot be paired safely.
    const key=call&&e.run_id&&e.call_id?JSON.stringify([e.run_id,e.kind,e.actor,e.call_id]):'';
    const previous=key?calls.get(key):undefined;
    if(previous&&e.event==='outcome'&&previous.pending){
      previous.last=e;
      previous.pending=false;
      calls.delete(key);
    }else{
      const row={first:e,last:e,pending:call&&e.event==='started'};
      if(key&&row.pending)calls.set(key,row);
      result.push(row);
    }
  }
  return result;
}

export const failed=(e:Event)=>!!e.error_type||['error','failed','provider_failed','rejected','invalid','timeout'].includes(e.status||'');
export function activityState(row:Activity,live:boolean){
  const e=row.last;
  if(failed(e))return uiText("失败");
  if(e.event==='tool_activity'&&e.status==='success')return uiText("已完成");
  if(e.status==='planned'||e.status==='pending')return uiText("等待执行");
  if(row.pending)return live&&e.call_id?uiText("等待返回"):uiText("未记录结果");
  if(e.event==='outcome')return ['interrupted','cancelled'].includes(e.status||'')?uiText("已停止"):e.status==='success'?uiText("已完成"):uiText("已返回");
  if(e.event==='started')return uiText("已开始");
  return uiText("有更新");
}


export const generation=(e:Event)=>e.kind==='stage'&&e.event==='generation';
const ended=(e:Event)=>['completed','failed','withdrawn'].includes(e.status||'');
const valid=(e:Event)=>!!e.run_id&&!!e.call_id&&Number.isSafeInteger(e.sequence)&&(e.sequence??0)>0;
const stages:Record<string,string>={
  connecting:uiText("正在连接模型服务"),accepted:uiText("模型服务已接收请求"),generating:uiText("正在等待公开输出"),
  writing:uiText("正在生成回答"),tool:uiText("模型正在准备调用工具"),completed:uiText("本次模型响应已结束"),
  failed:uiText("模型请求失败"),withdrawn:uiText("预览已撤回"),
};
export function stageLabel(e:Event){
  return stages[e.status||'']||uiText("正在同步模型进度");
}

// A snapshot replaces the whole previous one. Never merge text fields, including
// when a higher sequence deliberately has no text. Keep terminal tombstones.
export function snapshots(rows:Event[]){
  const latest=new Map<string,Event>();
  for(const e of rows){
    if(!generation(e)||!valid(e))continue;
    const key=JSON.stringify([e.run_id,e.call_id]);
    const old=latest.get(key);
    if(old&&(old.sequence!>e.sequence!||ended(old)&&!ended(e)))continue;
    const {preview_text,...rest}=e;
    latest.set(key,e.status==='writing'&&publicText(preview_text)?{...rest,preview_text}:rest);
  }
  return [...latest.values()];
}

// Only consume the server's public answer field. Never render deltas as HTML,
// link embeds, tool calls, or reasoning. Reject recognizable protocol leakage.
export function publicText(value:unknown):value is string{
  return typeof value==='string'&&!!value.trim()&&
    !/<\s*\/?\s*(?:[|｜]|think(?:ing)?\b|analysis\b|reasoning\b|tool[_-]?(?:call|use|response)|function[_-]?call)|["'](?:tool_calls|function_call|reasoning_content|arguments)["']\s*:/iu.test(value);
}
export function currentGeneration(rows:Event[],run?:string,saved:Event[]=[]){
  if(!run)return [];
  const scope=rows.filter(e=>e.run_id===run);
  if(scope.some(e=>e.kind==='stage'&&e.event==='failure'))return [];
  const closed=new Set(scope.filter(e=>e.kind==='model'&&e.event==='outcome').map(e=>e.call_id));
  // An authorized detail can deliberately omit a body after permission changes.
  // An older or even higher-sequence stream must not override that decision.
  const hidden=new Set(snapshots(saved.filter(e=>e.run_id===run))
    .filter(e=>ended(e)||e.status==='writing'&&!e.preview_text).map(e=>e.call_id));
  return snapshots(scope).filter(e=>['connecting','accepted','generating','writing','tool'].includes(e.status||'')&&!closed.has(e.call_id))
    .map(e=>hidden.has(e.call_id)?{...e,preview_text:undefined}:e);
}
export function elapsed(e:Event){
  const ms=e.elapsed_ms;
  if(ms==null||!Number.isFinite(ms)||ms<0)return '';
  return ms<1000?uiText("{0} 毫秒",Math.round(ms)):uiText("{0} 秒",(ms/1000).toFixed(1));
}
export function failureInfo(events:Event[]){
  const last=events.filter(e=>e.event==='failure').at(-1);
  const specific=events.filter(e=>e.error_code).at(-1);
  const failed=events.filter(e=>e.status==='provider_failed'||generation(e)&&e.status==='failed').at(-1);
  const detail=last?.error_code?last:specific||failed||last;
  const generic=/原生checkpoint|工具、权限或上下文容量/i.test(last?.objective||'');
  const summary=detail?.objective||last?.objective;
  const message=summary&&!/原生checkpoint|工具、权限或上下文容量/i.test(summary)?summary:
    failed?uiText("模型请求失败，未取得完整回答。旧记录没有更具体的失败原因。"):
    generic?uiText("本轮已停止，记录中没有更具体的失败原因。"):last?.objective;
  const ms=(detail?elapsed(detail):'')|| (failed?elapsed(failed):'');
  return {message,code:detail?.error_code,phase:detail?.error_phase,http:detail?.http_status_code,at:last?.recorded_at||detail?.recorded_at,estimated:(last||detail)?.estimated_time,duration:ms};
}
