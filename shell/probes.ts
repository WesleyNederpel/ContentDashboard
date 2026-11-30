import type { IdleProbe } from './idle.ts';
import { IMPLICIT_PROMOTE_MS, STALE_MS } from '../engines/live/src/domain/sessions.ts';

type FetchLike = (url: string, init?: { signal?: AbortSignal }) => Promise<Response>;

export const LIVE_STATUS_URL = 'http://127.0.0.1:4790/api/status';
const PROBE_TIMEOUT_MS = 3000;

interface StatusBody {
  twitch?: string;
  overlayClients?: number;
  session?: { origin?: string; startedAt?: string; endedAt?: string | null } | null;
}

/** One request; null when it failed, timed out or answered something unusable. */
async function readStatus(fetchFn: FetchLike, url: string, timeoutMs: number): Promise<StatusBody | null> {
  try {
    const res = await fetchFn(url, { signal: AbortSignal.timeout(timeoutMs) });
    if (res.status !== 200) return null;
    return (await res.json()) as StatusBody;
  } catch {
    return null;
  }
}

/**
 * Busy (reason 'live') while a stream is probably running:
 * - the engine reports an open session that is not stale (an implicit session, opened by a late donation after the
 *   stream, only counts for IMPLICIT_PROMOTE_MS; every session stops counting after STALE_MS), or
 * - Twitch is not connected but OBS still shows the overlay (the session may be missing while Twitch is down).
 * Known limit: if Twitch is down and OBS is closed we cannot tell, so this is idle.
 * A failed request is retried once; an engine that is down, slow or answering garbage is idle,
 * so it can never block an update forever.
 */
export function liveProbe(
  fetchFn: FetchLike = fetch,
  timeoutMs: number = PROBE_TIMEOUT_MS,
  url: string = LIVE_STATUS_URL,
  now: () => number = Date.now,
): IdleProbe {
  return async () => {
    const body = (await readStatus(fetchFn, url, timeoutMs)) ?? (await readStatus(fetchFn, url, timeoutMs));
    if (!body) return { busy: false };
    const s = body.session;
    if (s && !s.endedAt) {
      const started = Date.parse(s.startedAt ?? '');
      const age = Number.isNaN(started) ? 0 : now() - started;
      if (age < STALE_MS && (s.origin !== 'implicit' || age < IMPLICIT_PROMOTE_MS)) return { busy: true, reason: 'live' };
    }
    if (body.twitch !== undefined && body.twitch !== 'connected' && (body.overlayClients ?? 0) > 0) return { busy: true, reason: 'live' };
    return { busy: false };
  };
}
