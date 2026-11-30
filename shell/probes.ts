import type { IdleProbe } from './idle.ts';

type FetchLike = (url: string, init?: { signal?: AbortSignal }) => Promise<Response>;

export const LIVE_STATUS_URL = 'http://127.0.0.1:4790/api/status';
const PROBE_TIMEOUT_MS = 3000;

/**
 * Busy (reason 'live') while the live engine reports an open stream session.
 * Anything else, including an engine that is down, slow or answers garbage, counts as idle:
 * a stopped engine is not "live", and an update must not be blocked forever by it.
 */
export function liveProbe(fetchFn: FetchLike = fetch, timeoutMs: number = PROBE_TIMEOUT_MS, url: string = LIVE_STATUS_URL): IdleProbe {
  return async () => {
    try {
      const res = await fetchFn(url, { signal: AbortSignal.timeout(timeoutMs) });
      if (res.status !== 200) return { busy: false };
      const body = (await res.json()) as { session?: { endedAt?: string | null } | null };
      const s = body?.session;
      return s && !s.endedAt ? { busy: true, reason: 'live' } : { busy: false };
    } catch {
      return { busy: false };
    }
  };
}
