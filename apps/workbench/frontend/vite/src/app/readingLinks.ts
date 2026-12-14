import { sourceUrl } from './sourceUrl';

const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const key = /^[a-z0-9][a-z0-9_.:-]{0,179}$/i;
const number = /^(?:0|[1-9]\d{0,14})$/;

// Only allow routes that select saved material. Never treat a model-provided
// URL as a redirect, login action, new prompt or arbitrary private API call.
function saved(u: URL) {
  const p = u.searchParams;
  if (u.href.includes('#') || Array.from(p.keys()).some((k) => p.getAll(k).length !== 1)) return false;
  const get = (k: string) => p.get(k) || '';
  const only = (...keys: string[]) => Array.from(p.keys()).every((k) => keys.includes(k));
  const view = get('view');
  if (u.pathname === '/workspace/assistant') return only('thread') && uuid.test(get('thread'));
  if (u.pathname === '/workspace/session')
    return (
      only('thread', 'view', 'checkpoint_id', 'version') &&
      uuid.test(get('thread')) &&
      ['report', 'conversation', 'graph'].includes(view) &&
      (!p.has('checkpoint_id') || uuid.test(get('checkpoint_id'))) &&
      (!p.has('version') || number.test(get('version')))
    );
  if (!uuid.test(get('project'))) return false;
  if (u.pathname === '/workspace/assets')
    return only('view', 'project', 'asset') && ['files', 'project'].includes(view) && key.test(get('asset'));
  if (u.pathname !== '/workspace/projects') return false;
  if (view === 'studio') {
    // Office links may open exactly one saved edition, never commands,
    // an arbitrary workspace tab or the editable, moving head of a file.
    const [kind, id, rev, ...tail] = get('id').split('/');
    return only('project','view','section','id') && get('section') === 'source' &&
      kind === 'entry' && uuid.test(id) && /^[1-9]\d{0,14}$/.test(rev) && !tail.length;
  }
  if (view === 'overview')
    return only('project', 'view', 'asset') && /^UPLOAD::[0-9a-fA-F]{32}$/.test(get('asset'));
  if (view === 'ongoing')
    return only('project', 'view', 'track') && uuid.test(get('track'));
  if (view === 'results')
    return (
      only('project', 'view', 'scope', 'execution') &&
      get('scope') === 'organization' &&
      key.test(get('execution'))
    );
  if (view === 'work' && p.has('turn'))
    return (
      only('project', 'view', 'turn', 'checkpoint', 'start', 'end', 'digest') &&
      uuid.test(get('turn')) &&
      uuid.test(get('checkpoint')) &&
      number.test(get('start')) &&
      number.test(get('end')) &&
      +get('end') > +get('start') &&
      /^[a-f0-9]{64}$/.test(get('digest'))
    );
  if(view==='database'&&p.has('entry'))return only('project','view','entry','edition')&&/^[a-f0-9]{64}$/.test(get('entry'))&&(!p.has('edition')||/^[a-f0-9]{64}$/.test(get('edition')));
  if ((view === 'database' || view === 'scenarios') && p.has('field'))
    return only('project', 'view', 'field', 'revision', 'register') && uuid.test(get('field')) &&
      (!p.has('register') || get('register') === '1') &&
      (!p.has('revision') || /^[1-9]\d{0,14}$/.test(get('revision')));
  if (!['work', 'network', 'scenarios'].includes(view)) return false;
  const target = ['item', 'model', 'question', 'document'].filter((k) => p.has(k));
  return (
    target.length === 1 &&
    only('project', 'view', target[0], 'revision') &&
    key.test(get(target[0])) &&
    (!p.has('revision') || (number.test(get('revision')) && +get('revision') > 0))
  );
}

export function readingHref(value?: string, origin = location.origin): string | undefined {
  if (!value || /[\s\\\u0000-\u001f\u007f]/.test(value) || /%(?:0[0-9a-f]|1[0-9a-f]|7f|5c)/i.test(value))
    return;
  // Some answers prepend an empty scheme/authority to a local edition path.
  // Accept only that exact malformed prefix and a validated read-only edition.
  if (value.startsWith('https:///workspace/projects?')) {
    const edition = new URL(value.slice('https://'.length), origin);
    return edition.origin === origin && edition.searchParams.get('view') === 'studio' && saved(edition)
      ? edition.pathname + edition.search
      : undefined;
  }
  if (!/^(?:\/(?!\/)|https?:\/\/[^/?#@]+(?:[/?#]|$))/i.test(value)) return;
  try {
    const u = new URL(value, origin);
    if (u.username || u.password) return;
    // An assistant can turn a relative passage URL into an absolute URL with
    // a made-up host. Never send project identifiers or source digests there.
    if (/^\/api\/v1\/projects(?:\/|$)/i.test(decodeURIComponent(u.pathname))) {
      const parts = u.pathname.split('/');
      const doc = decodeURIComponent(parts[6] || '');
      if (parts.length !== 8 || parts.slice(0,4).join('/') !== '/api/v1/projects' ||
          !uuid.test(parts[4]) || parts[5] !== 'passages' ||
          !/^UPLOAD::[0-9a-f]{32}$/.test(doc) || !number.test(parts[7]) ||
          !/^\?digest=[a-f0-9]{64}$/.test(u.search) || u.href.includes('#')) return;
      return '/api/v1/projects/' + parts[4] + '/passages/' + encodeURIComponent(doc) + '/' + parts[7] + u.search;
    }
    if (u.origin === origin) {
      if (saved(u)) return u.pathname + u.search;
      const attachment = sourceUrl(u.pathname);
      return !u.search && !u.hash && attachment?.startsWith('/api/v1/research-sessions/')
        ? attachment
        : undefined;
    }
    // A foreign host must not receive a link that looks like a private project.
    if (/^\/workspace\/projects(?:\/|$)/i.test(decodeURIComponent(u.pathname))) return;
    const target = sourceUrl(value);
    if (target?.startsWith('/')) return target;
    if (/^(?:localhost\.?|127\.|0\.0\.0\.0|\[::1\])/i.test(u.hostname)) return;
    return target;
  } catch {
    return;
  }
}
