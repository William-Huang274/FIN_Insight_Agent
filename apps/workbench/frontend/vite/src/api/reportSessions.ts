import { uiText } from '../i18n/locale';
import { Client } from "@langchain/langgraph-sdk";
import { submissionFetch } from './submissionFetch';

export type TaskOutcome = {
  runtime_changes?: { changed_claim_ids: string[]; locations: {path: string}[]; semantic_status: string }[];
  task_id: string; run_id: string | null; attempt_id: string | null;
  execution_status: "submitted" | "needs_attention" | "error" | "cancelled" | "incomplete";
  phase: string; stop_reason: string | null; artifact_digest: string | null;
  artifact_status: "submitted" | "candidate" | "none";
  review_status: "not_assessed_in_this_record";
  success_criteria: string[]; author_note_status: "reported_not_verified" | "missing" | "invalid";
  author_note: { summary: string; changes: string;
    coverage: { criterion: string; status: "completed" | "partial" | "not_completed" | "not_applicable"; explanation: string; claim_ids: string[]; fields: string[] }[];
    issues: { issue_id: string; description: string; next_action: string; suggested_owner: string; claim_ids: string[]; fields: string[] }[];
  } | null;
  navigation_issues: string[]; open_gaps: string[]; validation_locations: (string | number)[][];
};

export type Event = {
  display_order?:number;
  sequence?:number;
  estimated_time?:boolean;
  preview_text?:string|null;
  error_code?:string;
  error_phase?:string;
  http_status_code?:number|null;
  kind: "stage" | "model" | "tool" | "task";
  actor: string;
  event: string;
  call_id?: string;
  activity_index?:number;
  summary_truncated?:boolean;
  status?: string;
  error_type?: string;
  tool?: string;
  model?: string;
  total_tokens?: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_hit_tokens?: number;
  reasoning_tokens?: number;
  elapsed_ms?: number;
  recorded_at?: string;
  run_id?: string;
  task_id?: string;
  objective?: string;
  dependency_ids?: string[];
  correction_round?: number;
  paper_id?: string;
  responsible_paper_ids?: string[];
  task_outcome?: TaskOutcome;
};
export type Source = {
  source_id: string;
  title?: string;
  source_url?: string;
  citation_urls?: string[];
  ticker?: string;
  metric_id?: string;
  period_end?: string;
  numeric_fact_authority?: boolean;
  result_state?: string;
  authority_note?: string;
  text?: string;
  value_decimal?: string;
  unit?: string;
  next_offset?: number;
  available_characters?: number;
  partial?: boolean;
  notice?: string;
  arithmetic_verified?: boolean;
  financial_semantics_verified?: boolean;
  calculation?: {
    expression: string;
    value_decimal?: string;
    result_unit?: string;
    rationale?: string;
    arithmetic_verified?: boolean;
    financial_semantics_verified?: boolean;
    operand_source_aliases?: Record<string, string>;
    table?: {label?:string;period?:string;scope?:string;basis?:string;kind?:string;check?:string|null};
    operands: Record<string, { source_id?: string; value_decimal?: string; unit?: string;
      ticker?: string; metric_id?: string; period_start?: string; period_end?: string; authority?: string;
      assumption_note?: string; period?:string;
      quote?: string; literal?: string; source_provenance?: { ticker?: string; fiscal_period?: string; unit?: string } }>;
  };
};
export type Sponsorship = {project_id:string;preferred_execution_id?:string;reasoning_effort?:string|null;model?:string|null;session_limit_micros?:number|null};
export type ExecutionOptions = { mode: "standard" | "auto" | "selected" | "single" | "normal"; model: "default" | "deepseek-flash" | "deepseek-v4-flash" | "deepseek-v4-pro"; branch_ids: string[]; continuation_scope?: "original_question" | "original_plan"; require_all_branches?: boolean };
export const defaultExecution: ExecutionOptions = { mode: "normal", model: "deepseek-v4-flash", branch_ids: [] };
// The sponsored model is bound by sponsorship.model. Keep the outer field
// compatible with older DeepSeek projects and neutral for GPT.
export const sponsoredExecution=(sponsor:Sponsorship):ExecutionOptions=>({
  ...defaultExecution,model:sponsor.model?.startsWith('gpt-')?'default':'deepseek-flash',
});
export type Citation = {
  claim: {
    statement: string;
    kind: string;
    citation_quotes?: Record<string, string | string[]>;
  };
  sources: Source[];
};
export type Finding = {
  finding_id: string;
  severity: string;
  report_quote: string;
  diagnosis: string;
  requested_change: string;
  responsibility?: "writer" | "research" | "data_tool" | "human";
  paper_ids?: string[];
};
export type GroupFields = {
  question_group_id?: string | null;
  question_scope_id?: string | null;
  question_edition_id?: string | null;
  question_opening_id?: string | null;
  question_relation?: 'auto' | 'linked' | 'separate';
  is_reference?: boolean;
  execution_closed?: boolean;
  research_as_of?: string | null;
  activity_at?: string | null;
  record_state?: 'submitted_report'|'submitted_answer'|'closed'|'running'|'draft'|'failed'|'interrupted'|'unknown'|'saved';
};
export type Session = GroupFields & {
  desk_refs?:import("./desk").Ref[];
  personal_project_id?:string|null;
  checkpoint_id?:string;
  sponsorship?: Sponsorship;
  reasoning_effort?: string|null;
  exclude_research_history?: boolean;
  has_report?: boolean | null;
  artifact_kind?:string|null;
  artifact_status?:string|null;
  summary_available?:boolean;
  activity_events?:Event[];
  business_task_id?: string | null;
  asset_input_revision?: number;
  asset_context?: import('./assetWorkspace').AssetContext;
  studio_assistant_id?: string;
  can_manual_complete?: boolean;
  archive_notice?: string;
  human_edit_count?: number;
  human_edits?: {number:number;owner:string;recorded_at:string;reason:string;base_version:number;report_before:string;report_after:string;charts?:{chart_index:number;title:string;before:string;after:string}[];papers:{paper_id:string;actor:string;title:string;before:string;after:string}[]}[];
  execution?: ExecutionOptions;
  can_upload?: boolean;
  project_access_error?: string|null;
  project_materials_ready?: boolean;
  project_financial_data?: {project_origin:{ticker:string;project_id:string;sec_version:string};counts:{observations:number};mart_sha256:string};
  report_digest?: string;
  cumulative_usage?: { native_runs: number; known_cny: number; recorded_requests: number; reported_requests: number;
    unknown_or_pending_requests: number; unpriced_requests: number; input_tokens: number; output_tokens: number;
    total_tokens: number; cache_hit_tokens: number; cache_miss_tokens: number; unknown_cache_requests: number; unknown_elapsed_requests: number;
    elapsed_ms: number; missing_audit_runs: number; partial_audit: boolean; notice: string };
  is_draft?: boolean;
  attachments?: { digest?:string; sha256?:string; access_status?: string; document_id: string; name: string; kind: string; bytes: number; sections: number; needs_vision: boolean; project_origin?:{project_id:string;document_id:string;raw_body_sha256:string} }[];
  thread_id: string;
  title: string;
  status: string;
  updated_at?: string;
  phase?: string;
  question?: string;
  case_profile?: string;
  research_as_of?: string;
  snapshot_id?: string;
  research_stop_reason?: string;
  research_failures?: { run_id: string; task_id: string; reason?: string; model_explanation?: string | null; accepted: false;
    candidate: { thesis?: string; mechanism?: string; narrative_markdown?: string; summary?: string };
    feedback_codes: string[]; validation_issues: { location: (string | number)[]; type: string; message: string }[];
    model_turns?: number; tool_actions?: number; saved_observations: number }[];
  research_synthesis?: { title?: string; narrative_markdown?: string };
  synthesis_review?: { summary: string; findings: Finding[]; unresolved_data_requests: string[] };
  workpaper_reviews?: { actor: string; summary: string; findings: {
    finding_id: string; paper_id: string; severity: string; problematic_quote: string;
    diagnosis: string; requested_change: string;
  }[] }[];
  responsibility_history?: { actor: string; correction_round: number }[];
  research_tasks?: { task_id: string; owner_role?: string; objective: string; dependency_ids: string[]; status: string }[];
  task_outcome_history?: {run_id: string | null; task_outcome: TaskOutcome}[];
  report_version?: number;
  can_respond?: boolean;
  can_accept?: boolean;
  can_abandon_question?: boolean;
  can_continue_remaining?: boolean;
  research_attempt_history?: { run_id: string | null; phase: string; outcomes: { task_id: string; status: string }[] }[];
  research_guidance?: { message: string; created_at: string }[];
  report?: {
    charts?: { title: string; interpretation: string; unit: string; scale_divisor?: number; points: { label: string; series: string; value: number; source_id: string; provenance: unknown }[] }[];
    title: string;
    narrative_markdown: string;
    citations: Record<string, Citation>;
  };
  report_review?: {
    summary: string;
    findings: Finding[];
    unresolved_data_requests: string[];
  };
  conversation?: {
    request_message_id?:string;
    role: string;
    content: string;
    citations?: Record<string, Citation>;
  }[];
  model_events?: Event[];
  runs?: { request_turn?:number;request_message_id?:string;desk_refs?:import("./desk").Ref[];run_id: string; status: string; created_at: string; human_action?: string; request_message?: string; answer_mode?: string; execution?: ExecutionOptions; elapsed_ms?: number; model_calls_requested?: number; revision_target?: RevisionTarget;
    context_usage?: { notice: string; nodes: { actor: string; call_id: string; model?: string; input_tokens: number | null; input_characters?: number; max_input_characters?:number; near_character_limit?:boolean; capacity_tokens: number | null; capacity_source?: string; basis: string; near_capacity: boolean }[] };
    cost_estimate?: { known_cny: number; priced_requests: number; unknown_or_pending_requests: number; price_as_of: string; notice: string };
    usage?: { recorded_requests: number; reported_requests: number; unknown_or_pending_requests: number;
      input_tokens: number; output_tokens: number; total_tokens: number; cache_hit_tokens?: number; cache_miss_tokens?: number;
      unknown_cache_requests?: number; elapsed_ms?: number; partial_audit: boolean } | null }[];
};
export type PersonalBudget = {
  status: 'unmetered' | 'available' | 'unbound' | 'insufficient' | 'unavailable';
  message: string;
};

export type ResearchConfiguration = {
  supports_research_as_of?: boolean;
  research_today?: string;
  personal_budget?: Partial<Record<'conversation' | 'research', PersonalBudget>>;
  review_copy?: boolean;
  branch_topics?: { branch_id: string; objective: string }[];
  fresh_research_enabled: boolean;
  personal_keys_enabled?: boolean;
  personal_key_configured?: boolean;
  personal_key_required?: boolean;
  legacy_review_enabled?: boolean;
  title?: string;
  default_question?: string;
  research_as_of?: string;
  notice?: string;
  cost_expectation_cny?: { rough_low: number | null; rough_high: number | null };
};

const base = "/api/v1/research-sessions";
export type ReportVersion = { version: number; checkpoint_id: string; created_at?: string; title: string; reason: string };
export type RevisionTarget = { request_id: string; citation_id: string; base_version: number; base_digest: string; base_checkpoint: string };
export type ReportSnapshot = { report: NonNullable<Session["report"]>; report_version: number; checkpoint_id: string; reason?: string; report_digest?: string };
export type ReportDiff = { before_version: number; after_version: number; reason: string; diff: string; charts_changed: boolean; citations_changed: boolean; before_citation_ids?:string[]; after_citation_ids?:string[] };
async function request<T>(url: string, body?: unknown): Promise<T> {
  const response = await submissionFetch(url, {
    headers: { "Content-Type": "application/json", "X-Workbench-Request": "1" },
    method: body === undefined ? "GET" : "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const result = await response.json();
  if (!response.ok)
    throw new Error(
      typeof result.detail === "string"
        ? result.detail
        : uiText("请求未完成 ({0})", response.status),
    );
  return result as T;
}
export const sessionsApi = {
  config: () => request<ResearchConfiguration>("/api/v1/research-session-config"),
  list: async (onPage?:(items:Session[])=>void) => {
    const byId=new Map<string,Session>();
    for(let offset=0;;offset+=50){
      const page=await request<Session[]>(base+'?offset='+offset+'&limit=50');
      const previous=byId.size;
      for(const row of page)byId.set(row.thread_id,row);
      const items=[...byId.values()];
      onPage?.(items);
      if(page.length<50)return items;
      if(byId.size===previous)throw Error(uiText("研究接口重复返回同一页，较早记录尚未读取。请刷新重试。"));
    }
  },
  create: (body: { desk_refs?:import("./desk").Ref[]; research_as_of?:string; reasoning_effort?:string; personal_project_id?:string; exclude_research_history?:boolean; sponsorship?: Sponsorship; mode?: "review" | "research"; title?: string; question?: string; defer_start?: boolean; studio_assistant_id?:string; execution?: ExecutionOptions; project_materials?:{project_id:string;document_ids:string[];sec_version?:string} } = {}) =>
    request<{ thread_id: string; run_id: string | null }>(base, body),
  start: (id: string) => request<{ run_id: string }>(`${base}/${id}/start`, {}),
  guidance: (id: string, message: string) => request(`${base}/${id}/guidance`, { message }),
  acknowledgeIncomplete: (id: string) => request(`${base}/${id}/acknowledge-incomplete`, {}),
  continueRemaining: (id: string) => request(`${base}/${id}/continue-remaining`, {}),
  upload: async (id: string, file: File) => {
    const response = await fetch(`${base}/${id}/attachments`, { method: "POST", body: file,
      headers: { "X-Workbench-Request": "1", "X-Filename": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" } });
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : uiText("资料上传失败，研究尚未开始"));
    return value;
  },
  state: (id: string) => request<Session>(`${base}/${id}`),
  versions: (id: string, before?: string) => request<{ versions: ReportVersion[]; next_cursor: string | null }>(`${base}/${id}/report-versions${before ? `?before=${encodeURIComponent(before)}` : ""}`),
  version: (id: string, checkpoint: string) => request<ReportSnapshot>(`${base}/${id}/report-versions/${encodeURIComponent(checkpoint)}`),
  diff: (id: string, before: string) => request<ReportDiff>(`${base}/${id}/report-diff?before=${encodeURIComponent(before)}`),
  action: (id: string, action: string, message: string, answerMode: "quick" | "deep" = "deep", target?: RevisionTarget, execution?: ExecutionOptions, desk_refs?:import("./desk").Ref[]) =>
    request<{ run_id: string }>(`${base}/${id}/actions`, { action, message, answer_mode: answerMode,...(desk_refs?{desk_refs}:{}), ...(target ? { target } : {}), ...(execution ? { execution } : {}) }),
  cancel: (id: string, run: string) =>
    request(`${base}/${id}/runs/${run}/cancel`, {}),
  abandonQuestion: (id: string) =>
    request<{ run_id: string }>(`${base}/${id}/abandon-question`, {}),
  source: (id: string, source: string, offset = 0, checkpoint?: string) =>
    request<Source>(
      `${base}/${id}/source?source_id=${encodeURIComponent(source)}&offset=${offset}${checkpoint ? `&checkpoint_id=${encodeURIComponent(checkpoint)}` : ""}`,
    ),
};
// Official stream client; mutations use the narrow BFF, never arbitrary native inputs.
export const streamClient = new Client({
  apiUrl: `${window.location.origin}/api/v1/agent`,
});
