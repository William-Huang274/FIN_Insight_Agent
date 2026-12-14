import { assetRequest } from './assetWorkspace';
import { workPath, type ProjectWork } from './projectWork';
export type Version = { id: string; revision: number; updated_at: string };
export type Ref = { kind: 'item' | 'model' | 'question' | 'field'; id: string; revision: number };
export type Named = Ref & { title: string };
export type Question = Version & {
  title: string;
  hypothesis: string;
  conditions: string[];
  review_on: string | null;
  status: string;
  reason: string;
};
export type Relation = Omit<Version, 'id'> & {
  id: string | null;
  question_id: string;
  question_revision: number;
  item_id: string;
  item_revision: number;
  relation: string;
  status: string;
  reason: string;
};
export type Param = {
  key: string;
  period: string;
  unit: string;
  value: string;
  source: string;
  reason: string;
  condition: string;
  item_id?: string | null;
  item_revision?: number | null;
  field_id?:string|null;field_revision?:number|null;
};
export type Scenario = Version & {
  title: string;
  period: string;
  unit: string;
  reason: string;
  question_id?: string | null;
  question_revision?: number | null;
  parameters: Param[];
  results?: Record<string, string | null>;
};
export type Fragment = Version & {
  title: string;
  preview?: string;
  source_title?: string;
  start?: number;
  end?: number;
};
export type Desk = {
  corrections?: import('../app/SupervisorReview').Review[];
  questions: Question[];
  models: Scenario[];
  relations: Relation[];
  suggestions: Relation[];
  documents?: Fragment[];
  unavailable: number;
  archived: boolean;
  work: ProjectWork;
};
export const keyOf = (r: { id: string; revision: number }) => r.id + ':' + r.revision;
export const refKey = (r: Ref) => r.kind + ':' + keyOf(r);
export const refOnly = ({ kind, id, revision }: Ref) => ({ kind, id, revision });
export const desk = (p: string) => workPath(p) + '/desk';
export const link = (p: string, view: string, more: Record<string, string> = {}) =>
  '/workspace/projects?' + new URLSearchParams({ project: p, view, ...more });
export const carry = (p: string, r: Ref) => link(p, 'research', { bring: refKey(r) });
export const versions = <T extends Version>(rows: T[]) =>
  [...rows].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.revision - a.revision);
export const current = <T extends Version>(rows: T[]) => {
  const latest = new Map<string, number>();
  for (const row of rows) latest.set(row.id, Math.max(latest.get(row.id) ?? -Infinity, row.revision));
  return versions(rows.filter(row => row.revision === latest.get(row.id)));
};
export const fragments = (d: Desk): Fragment[] => [...d.work.items, ...(d.documents || [])];
export const names = (d: Desk): Named[] =>
  [
    ...fragments(d).map((x) => ({ ...x, kind: 'item' as const })),
    ...d.questions.map((x) => ({ ...x, kind: 'question' as const })),
    ...d.models.map((x) => ({ ...x, kind: 'model' as const })),
  ].map((x) => ({ ...refOnly(x), title: x.title }));
export async function getDesk(p: string, day = '') {
  const [data, work] = await Promise.all([
    assetRequest<Omit<Desk, 'work'>>(desk(p) + (day ? '?as_of=' + encodeURIComponent(day) : '')),
    assetRequest<ProjectWork>(workPath(p)+'?view=nodes'),
  ]);
  if (work.project.id !== p || !Array.isArray(data.questions) || !Array.isArray(data.models))
    throw Error('项目内容暂时无法核对。');
  return { ...data, work };
}
export type Resolved = Named & { text: string; url: string };
export async function resolveRefs(p: string, refs: Ref[], day = '') {
  if (!p || !refs.length || refs.length > 8) throw Error('请在当前项目中选择 1 至 8 项。');
  const result = await assetRequest<{ items: Resolved[] }>(desk(p) + '/resolve', 'POST', {
    desk_refs: refs.map(refOnly),
    as_of: day || null,
  });
  if (
    result.items.length !== refs.length ||
    refs.some((r) => !result.items.some((x) => refKey(x) === refKey(r) && x.text))
  )
    throw Error('有版本无法核对，请重新选择。');
  return result.items;
}
