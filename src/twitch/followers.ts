import type { Follower } from '../domain/types.ts';
import type { Logger } from '../log.ts';
import { OPTIONAL_SCOPES, type TwitchAuth } from './auth.ts';

const DEFAULT_TIMEOUT_MS = 1500;
const DEFAULT_MAX_PAGES = 10;

export interface FollowersDeps {
  auth: Pick<TwitchAuth, 'accessToken' | 'clientId' | 'userId' | 'hasScope'>;
  fetch: typeof fetch;
  log: Logger;
  helixUrl: string;
  timeoutMs?: number;
  maxPages?: number;
}

class HttpStatusError extends Error {
  readonly status: number;
  constructor(status: number) {
    super(`http ${status}`);
    this.name = 'HttpStatusError';
    this.status = status;
  }
}

function parseItem(raw: unknown): Follower | null {
  const o = raw as Record<string, unknown> | null;
  if (!o || typeof o !== 'object') return null;
  const { user_id: userId, user_login: login, user_name: name, followed_at: at } = o;
  if (typeof userId !== 'string' || typeof login !== 'string' || typeof name !== 'string' || typeof at !== 'string') {
    return null;
  }
  const followedAt = new Date(at);
  if (Number.isNaN(followedAt.getTime())) return null;
  return { userId, login, name, followedAt };
}

/** Followers with since <= followed_at (<= until when given), newest first. Never throws; [] on any failure. */
export async function fetchFollowers(deps: FollowersDeps, since: Date, until: Date | null): Promise<Follower[]> {
  const { auth, log, helixUrl } = deps;
  const timeoutMs = deps.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const maxPages = deps.maxPages ?? DEFAULT_MAX_PAGES;
  const controller = new AbortController();
  const { signal } = controller;
  let timer: ReturnType<typeof setTimeout> | undefined;

  // Rejects when the budget runs out, even if a dependency ignores the signal.
  const budget = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      const err = new Error('followers budget exceeded');
      err.name = 'TimeoutError';
      reject(err);
      controller.abort();
    }, timeoutMs);
  });
  budget.catch(() => {});

  const collect = async (): Promise<Follower[]> => {
    const { clientId, userId } = auth;
    if (!clientId || !userId) {
      log.warn('followers: twitch not configured');
      return [];
    }
    let token: string;
    try {
      token = await auth.accessToken();
    } catch (e) {
      // The budget already logged its own warning; do not add a second one.
      if (signal.aborted) return [];
      log.warn('followers: no access token', { error: e instanceof Error ? e.name : 'unknown' });
      return [];
    }
    // Checked after accessToken(): recovering from an error state revalidates and refreshes the scopes.
    if (!auth.hasScope(OPTIONAL_SCOPES[0])) return [];
    const headers = { authorization: `Bearer ${token}`, 'client-id': clientId };
    const base = `${helixUrl}/channels/followers?broadcaster_id=${encodeURIComponent(userId)}&first=100`;
    const seen = new Set<string>();
    const out: Follower[] = [];
    let cursor: string | undefined;

    for (let pageNo = 0; pageNo < maxPages; pageNo++) {
      signal.throwIfAborted();
      const url = cursor ? `${base}&after=${encodeURIComponent(cursor)}` : base;
      const res = await deps.fetch(url, { headers, signal });
      if (!res.ok) throw new HttpStatusError(res.status);
      const body = (await res.json()) as { data?: unknown; pagination?: { cursor?: unknown } } | null;
      const data = Array.isArray(body?.data) ? body.data : [];

      let oldest: number | null = null;
      for (const raw of data) {
        const f = parseItem(raw);
        if (!f) continue;
        const t = f.followedAt.getTime();
        if (oldest === null || t < oldest) oldest = t;
        if (t < since.getTime()) continue;
        if (until && t > until.getTime()) continue;
        if (seen.has(f.userId)) continue;
        seen.add(f.userId);
        out.push(f);
      }

      const next = body?.pagination?.cursor;
      if (typeof next !== 'string' || next === '') break;
      if (oldest !== null && oldest < since.getTime()) break;
      cursor = next;
    }
    return out;
  };

  try {
    return await Promise.race([collect(), budget]);
  } catch (e) {
    if (e instanceof HttpStatusError) log.warn('followers: fetch failed', { status: e.status });
    else log.warn('followers: fetch failed', { error: e instanceof Error ? e.name : 'unknown' });
    return [];
  } finally {
    clearTimeout(timer);
  }
}
