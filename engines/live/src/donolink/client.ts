const DEFAULT_MAX_PAGES = 20;
const PAGE_LIMIT = 100;
const DEFAULT_RETRY_AFTER_MS = 60_000;

export interface DonoLinkMe {
  username: string;
  displayName: string;
  scopes: string[];
  keyPrefix: string;
  expiresAt: Date | null;
}

export interface DonoLinkDonation {
  id: string;
  occurredAt: Date;
  recordedAt: Date;
  name: string | null;
  cents: number;
  refundedCents: number;
  currency: string | null;
  raw: Record<string, unknown>;
}

export type DonoLinkErrorKind = 'auth' | 'scope' | 'rate_limit' | 'unavailable' | 'http' | 'network' | 'bad_response';

/** Messages never contain the API key or response bodies. */
export class DonoLinkError extends Error {
  readonly kind: DonoLinkErrorKind;
  readonly retryAfterMs: number | null;
  constructor(kind: DonoLinkErrorKind, message: string, retryAfterMs: number | null = null) {
    super(message);
    this.name = 'DonoLinkError';
    this.kind = kind;
    this.retryAfterMs = retryAfterMs;
  }
}

export interface ClientDeps {
  fetch: typeof fetch;
  apiUrl: string;
  signal?: AbortSignal;
}

function retryAfterMs(res: Response): number {
  const raw = res.headers.get('retry-after')?.trim();
  if (raw && /^\d+$/.test(raw)) return Number(raw) * 1000;
  return DEFAULT_RETRY_AFTER_MS;
}

async function errorCode(res: Response): Promise<string | null> {
  try {
    const body = (await res.json()) as { error?: { code?: unknown } } | null;
    const code = body?.error?.code;
    return typeof code === 'string' ? code : null;
  } catch {
    return null;
  }
}

async function request(deps: ClientDeps, key: string, path: string): Promise<unknown> {
  let res: Response;
  try {
    res = await deps.fetch(`${deps.apiUrl}${path}`, {
      headers: { authorization: `Bearer ${key}`, accept: 'application/json' },
      signal: deps.signal,
    });
  } catch {
    throw new DonoLinkError('network', 'donolink request failed');
  }
  if (!res.ok) {
    const status = res.status;
    if (status === 401) throw new DonoLinkError('auth', 'donolink http 401');
    if (status === 403) {
      const code = await errorCode(res);
      if (code === 'insufficient_scope') throw new DonoLinkError('scope', 'donolink http 403');
      // The account is (temporarily) unavailable, not the key: an error state with backoff, not invalid_key.
      if (code === 'account_unavailable') throw new DonoLinkError('unavailable', 'donolink http 403');
      throw new DonoLinkError('auth', 'donolink http 403');
    }
    if (status === 429) throw new DonoLinkError('rate_limit', 'donolink http 429', retryAfterMs(res));
    if (status === 503) throw new DonoLinkError('unavailable', 'donolink http 503', retryAfterMs(res));
    throw new DonoLinkError('http', `donolink http ${status}`);
  }
  try {
    return await res.json();
  } catch {
    throw new DonoLinkError('bad_response', 'donolink response is not json');
  }
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

export async function getMe(deps: ClientDeps, key: string): Promise<DonoLinkMe> {
  const body = await request(deps, key, '/me');
  const data = isObject(body) ? body.data : null;
  if (!isObject(data)) throw new DonoLinkError('bad_response', 'donolink /me has no data');
  const k = isObject(data.key) ? data.key : {};
  let expiresAt: Date | null = null;
  if (typeof k.expires_at === 'string') {
    const d = new Date(k.expires_at.replace(' ', 'T'));
    if (!Number.isNaN(d.getTime())) expiresAt = d;
  }
  return {
    username: typeof data.username === 'string' ? data.username : '',
    displayName: typeof data.display_name === 'string' ? data.display_name : '',
    scopes: Array.isArray(data.scopes) ? data.scopes.filter((s): s is string => typeof s === 'string') : [],
    keyPrefix: typeof k.prefix === 'string' ? k.prefix : '',
    expiresAt,
  };
}

function parseDonation(item: unknown): DonoLinkDonation | null {
  if (!isObject(item)) return null;
  if (item.type !== 'donation') return null;
  if (typeof item.id !== 'string' || item.id === '') return null;
  if (typeof item.occurred_at !== 'string' || typeof item.recorded_at !== 'string') return null;
  const occurredAt = new Date(item.occurred_at);
  const recordedAt = new Date(item.recorded_at);
  if (Number.isNaN(occurredAt.getTime()) || Number.isNaN(recordedAt.getTime())) return null;
  const cents = item.value;
  if (typeof cents !== 'number' || !Number.isInteger(cents) || cents < 0) return null;
  const refunded = item.refunded_amount_cents;
  const refundedCents = typeof refunded === 'number' && Number.isInteger(refunded) && refunded >= 0 ? refunded : 0;
  const actorName = isObject(item.actor) ? item.actor.name : null;
  const name = typeof actorName === 'string' && actorName.trim() !== '' ? actorName.trim() : null;
  // DonoLink sends euro as "eur"; ISO codes are compared without case.
  const currency = typeof item.currency === 'string' ? item.currency.toUpperCase() : null;
  const { message: _message, ...raw } = item;
  return { id: item.id, occurredAt, recordedAt, name, cents, refundedCents, currency, raw };
}

/** All donations with recorded_at >= since, oldest first, following next_cursor. At most maxPages (default 20) pages of 100. */
export async function listDonations(
  deps: ClientDeps,
  key: string,
  since: Date,
  maxPages: number = DEFAULT_MAX_PAGES,
): Promise<DonoLinkDonation[]> {
  const base = `/activity?type=donation&order=asc&limit=${PAGE_LIMIT}&since=${since.toISOString()}`;
  const out: DonoLinkDonation[] = [];
  let cursor: string | null = null;
  for (let pageNo = 0; pageNo < maxPages; pageNo++) {
    const path: string = cursor ? `${base}&cursor=${encodeURIComponent(cursor)}` : base;
    const body = await request(deps, key, path);
    const data = isObject(body) ? body.data : null;
    if (!Array.isArray(data)) throw new DonoLinkError('bad_response', 'donolink /activity has no data array');
    for (const raw of data) {
      const d = parseDonation(raw);
      if (d) out.push(d);
    }
    const pagination = isObject((body as Record<string, unknown>).pagination)
      ? ((body as Record<string, unknown>).pagination as Record<string, unknown>)
      : {};
    const next = pagination.next_cursor;
    if (pagination.has_more !== true || typeof next !== 'string' || next === '') break;
    cursor = next;
  }
  return out;
}
