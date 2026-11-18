import { setTimeout as sleep } from 'node:timers/promises';

export interface YtPage {
  items: unknown[];
  nextPageToken: string | null;
}

export class QuotaExceeded extends Error {
  constructor(message = 'YouTube API quota exceeded') {
    super(message);
    this.name = 'QuotaExceeded';
  }
}

/** 400/403/404 other than quota: retrying will not help. */
export class PermanentYtError extends Error {
  constructor(message = 'YouTube API refused the request') {
    super(message);
    this.name = 'PermanentYtError';
  }
}

class TransientYtError extends Error {
  constructor(status: number) {
    super(`YouTube API answered HTTP ${status}`);
    this.name = 'TransientYtError';
  }
}

export type OpenStream = (a: {
  liveChatId: string;
  pageToken: string | null;
  token: string;
  signal: AbortSignal;
}) => AsyncIterable<YtPage>;

export type Wait = (ms: number, signal: AbortSignal) => Promise<void>;

// Docs: https://developers.google.com/youtube/v3/docs/errors
const QUOTA_REASONS = new Set(['quotaExceeded', 'dailyLimitExceeded', 'rateLimitExceeded', 'userRateLimitExceeded']);
const PERMANENT_STATUSES = new Set([400, 403, 404]);
// liveChatMessages.list costs 5 units; never poll faster than this, whatever Google suggests.
const MIN_POLL_MS = 10_000;

const defaultWait: Wait = (ms, signal) => sleep(ms, undefined, { signal });

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** Throws QuotaExceeded, PermanentYtError or a transient error for a non-2xx response. Bodies never reach logs. */
export async function checkYtResponse(res: Response): Promise<void> {
  if (res.ok) return;
  if (PERMANENT_STATUSES.has(res.status)) {
    let reason: unknown = null;
    try {
      const body: unknown = await res.json();
      const errors = isObj(body) && isObj(body.error) ? body.error.errors : null;
      reason = Array.isArray(errors) && isObj(errors[0]) ? errors[0].reason : null;
    } catch {
      // no JSON body: decided by status alone
    }
    if (res.status === 403 && typeof reason === 'string' && QUOTA_REASONS.has(reason)) throw new QuotaExceeded();
    throw new PermanentYtError(`YouTube API answered HTTP ${res.status}`);
  }
  throw new TransientYtError(res.status);
}

/**
 * Live chat over plain HTTP. The streamList docs give no REST endpoint or framing (only gRPC and
 * "web traffic" error tables), so this polls liveChatMessages.list instead, at
 * max(pollingIntervalMillis, 10 s). The iterable runs until the signal aborts or a request fails.
 * Docs: https://developers.google.com/youtube/v3/live/docs/liveChatMessages/list
 */
export function httpOpenStream(fetchFn: typeof fetch, apiUrl: string, wait: Wait = defaultWait): OpenStream {
  return async function* ({ liveChatId, pageToken, token, signal }) {
    let next = pageToken;
    for (;;) {
      const q = new URLSearchParams({ liveChatId, part: 'id,snippet,authorDetails' });
      if (next) q.set('pageToken', next);
      const res = await fetchFn(`${apiUrl}/liveChat/messages?${q.toString()}`, {
        headers: { authorization: `Bearer ${token}` },
        signal,
      });
      await checkYtResponse(res);
      const body: unknown = await res.json();
      const o = isObj(body) ? body : {};
      const items = Array.isArray(o.items) ? o.items : [];
      const nextPageToken = typeof o.nextPageToken === 'string' && o.nextPageToken !== '' ? o.nextPageToken : null;
      yield { items, nextPageToken };
      if (nextPageToken) next = nextPageToken;
      const poll = typeof o.pollingIntervalMillis === 'number' && Number.isFinite(o.pollingIntervalMillis) ? o.pollingIntervalMillis : 0;
      await wait(Math.max(poll, MIN_POLL_MS), signal);
    }
  };
}
