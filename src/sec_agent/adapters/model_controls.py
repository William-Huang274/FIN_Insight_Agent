"""Nested spending ceilings in the existing reservation transaction, in native currency micros."""
from dataclasses import dataclass
from .model_dispatch_store import DispatchBlocked, amount


def controls(db, owner, budget):
    rows = db.execute("""SELECT DISTINCT ON (scope,target) scope,target,revision,limit_micros,model,reasoning_effort
        FROM fin_model_control WHERE owner_id=%s AND budget_id=%s
        ORDER BY scope,target,revision DESC""", (owner, budget))
    return {(r['scope'], r['target']): r for r in rows}


def write(store, owner, budget, *, actor, scope, target, revision, limit=None, model=None, reasoning_effort=None):
    if limit is not None:
        amount(limit)
    amount(revision)
    with store.connection() as db:
        envelope = store._budget(db, owner, budget)
        latest = controls(db, owner, budget).get((scope, target), {})
        if latest.get('revision', 0) != revision:
            raise DispatchBlocked('model_control_revision_conflict')
        if limit is not None and limit > store._authorized(db, owner, budget, envelope)['authorized_micros']:
            raise DispatchBlocked('model_control_exceeds_authorization')
        db.execute("""INSERT INTO fin_model_control
            (owner_id,budget_id,scope,target,revision,limit_micros,model,actor,reasoning_effort)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (owner, budget, scope, target, revision + 1, limit, model, actor, reasoning_effort))


def charges(db, owner, budget):
    return list(db.execute("""SELECT basis->'sponsored_usage'->>'member' AS member,
        basis->'sponsored_usage'->>'thread' AS thread,
        basis->'price'->>'model' AS model,count(*) AS calls,
        coalesce(sum(actual_micros),0)::bigint AS used_micros,
        coalesce(sum(reserved_micros) FILTER (WHERE actual_micros IS NULL),0)::bigint AS held_micros,
        coalesce(sum(reserved_micros) FILTER (WHERE actual_micros IS NULL AND status='dispatched'),0)::bigint AS pending_micros
        FROM fin_model_dispatch WHERE owner_id=%s AND budget_id=%s GROUP BY 1,2,3""", (owner, budget)))


def totals(rows):
    result = {key: sum(r[key] for r in rows) for key in ('calls', 'used_micros', 'held_micros')}
    result['pending_micros'] = sum(r.get('pending_micros', 0) for r in rows)
    result['unknown_micros'] = result['held_micros'] - result['pending_micros']
    return result


def unsettled_calls(budget, member, thread, currency):
    """The caller has already authenticated this specific sponsored thread."""
    with budget.store.connection() as db:
        rows = db.execute("""SELECT call_id, created_at, basis->'price'->>'model' AS model,
                reserved_micros AS held_micros,
                CASE WHEN status='dispatched' THEN 'pending' ELSE 'unknown' END AS status
            FROM fin_model_dispatch WHERE owner_id=%s AND budget_id=%s AND actual_micros IS NULL
              AND basis->'sponsored_usage'->>'member'=%s AND basis->'sponsored_usage'->>'thread'=%s
            ORDER BY created_at DESC, call_id LIMIT 50""", (budget.owner, budget.budget, member, str(thread)))
        return [dict(r, call_id=str(r['call_id']), created_at=r['created_at'].isoformat(), currency=currency)
                for r in rows]


@dataclass
class Snapshot:
    currency: str
    authorized: int
    floor: int
    rules: dict
    rows: list

    def scope(self, member=None, thread=None, *, delivery=False):
        if thread and not member:
            raise ValueError('thread_member_missing')
        rows = self.rows
        remaining = self.authorized - (0 if delivery else self.floor)
        path = [('pool', '*')]
        if member:
            path.append(('member', member))
        if thread:
            path.append(('thread', thread))
        for key in path:
            kind, target = key
            if kind != 'pool':
                rows = [r for r in rows if r[kind] == target]
            rule = self.rules.get(key, {})
            value = rule.get('limit_micros')
            used = totals(rows)
            spent = used['used_micros'] + used['held_micros']
            if kind == 'pool':
                remaining -= spent
            if value is not None:
                remaining = min(remaining, value - spent)
        return dict(scope=kind,
                    limit_micros=value, revision=rule.get('revision', 0),
                    available_micros=max(0, remaining), **used)

    def usage(self, member, thread=None):
        rows = [r for r in self.rows if r['member'] == member and (not thread or r['thread'] == thread)]
        return [dict(model=m, currency=self.currency, **totals([r for r in rows if r['model'] == m]))
                for m in sorted({r['model'] for r in rows if r['model']})]


def locked_snapshot(store, db, owner, budget, envelope):
    return Snapshot(envelope['currency'], store._authorized(db, owner, budget, envelope)['authorized_micros'],
                    envelope['delivery_floor_micros'], controls(db, owner, budget), charges(db, owner, budget))


def snapshot(store, owner, budget):
    with store.connection() as db:
        return locked_snapshot(store, db, owner, budget, store._budget(db, owner, budget))


def admit(store, db, owner, budget, envelope, target, reserved, delivery):
    if not isinstance(target, dict) or not target.get('member') or not target.get('thread'):
        raise DispatchBlocked('sponsored_usage_identity_missing')
    state = locked_snapshot(store, db, owner, budget, envelope)
    for who in ({}, {'member': target['member']}, target):
        scope = state.scope(**who, delivery=delivery)
        if reserved > scope['available_micros']:
            raise DispatchBlocked('model_' + scope['scope'] + '_limit_insufficient')
