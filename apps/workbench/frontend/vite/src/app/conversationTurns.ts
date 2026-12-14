import type { Event, Session } from '../api/reportSessions';
import type { EvidencePage, TraceAction } from './evidence';

type Run = NonNullable<Session['runs']>[number];
export type Message = { id: string; role: string; content: string; final_answer?: boolean; workbooks?:import('./WorkbookProof').BookRead[]; judgments?:import('./JudgmentTrail').ReadView[]; deferred?:boolean; turn_index?:number };
export type ActivityBlock = { key: string; run?: Run; events: Event[]; actions: TraceAction[] };
type Turn = { key: string; question: Message; answers: Message[]; blocks: ActivityBlock[] };

// Message order is authoritative for the transcript. Runs are newest first,
// capped by the server. Never zip those arrays or compare prompt strings.
export function conversationTurns(messages: Message[], runs: Run[], events: Event[], page?: EvidencePage) {
  const turns: Turn[] = [],
    intro: Message[] = [],
    unbound: ActivityBlock[] = [];
  const unique = new Map<string, Turn | null>();
  for (const [i, m] of messages.entries()) {
    if (m.role !== 'user') {
      (turns.at(-1)?.answers ?? intro).push(m);
      continue;
    }
    const turn: Turn = {
      key: m.id && !unique.has(m.id) ? 'id:' + m.id : 'position:' + i,
      question: m,
      answers: [],
      blocks: [],
    };
    turns.push(turn);
    if (m.id) unique.set(m.id, unique.has(m.id) ? null : turn);
  }
  const blocks = new Map<string, ActivityBlock>();
  function block(key: string) {
    if (!blocks.has(key)) blocks.set(key, { key, events: [], actions: [] });
    return blocks.get(key)!;
  }
  for (const r of [...runs].reverse()) block('run:' + r.run_id).run = r;
  for (const e of events) block(e.run_id ? 'run:' + e.run_id : 'unknown').events.push(e);
  for (const a of page?.actions ?? [])
    block(a.run_id ? 'run:' + a.run_id : 'receipt:' + (a.request_message_id || '')).actions.push(a);
  for (const b of blocks.values()) {
    const explicit = b.run?.request_message_id;
    const ids = new Set(b.actions.map((a) => a.request_message_id).filter((id): id is string => !!id));
    // An old run can be linked only after all receipt pages agree. A
    // conflicting receipt never overrides an explicit request identity.
    const derived = b.key.startsWith('receipt:') || page?.next_offset === null;
    const id = explicit || (derived && ids.size === 1 ? [...ids][0] : undefined);
    const owner = id ? unique.get(id) : undefined;
    if (!owner) {
      unbound.push(b);
      continue;
    }
    if (explicit) {
      const conflicts = b.actions.filter((a) => a.request_message_id && a.request_message_id !== id);
      if (conflicts.length) {
        unbound.push({ key: 'conflict:' + b.key, events: [], actions: conflicts });
        b.actions = b.actions.filter((a) => !a.request_message_id || a.request_message_id === id);
      }
    }
    owner.blocks.push(b);
  }
  return { turns, intro, unbound };
}
export function blockFailed(b: ActivityBlock) {
  return ['error', 'failed'].includes(b.run?.status || '') || b.events.some((e) => e.event === 'failure');
}
