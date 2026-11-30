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

export const CLIP_BASE_URL = 'http://127.0.0.1:8765';

/** One request retried once; the parsed JSON, or undefined when it failed, timed out or was not 200 JSON. */
async function readJson(fetchFn: FetchLike, url: string, timeoutMs: number): Promise<unknown> {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const res = await fetchFn(url, { signal: AbortSignal.timeout(timeoutMs) });
      if (res.status === 200) return await res.json();
    } catch {
      // try once more
    }
  }
  return undefined;
}

const rowsOf = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.filter((r): r is Record<string, unknown> => typeof r === 'object' && r !== null) : []);

/**
 * Busy (reason 'clip job') while the clip engine is doing work an update would cut off:
 * - GET /api/jobs (JobQueue.recent): a job (preview/dry/render/prep) that is queued or running, or
 * - GET /api/activity (dashboard.activity_row per stream): a stream row of kind 'stream' with no error whose step is
 *   'intake' (new / downloading / transcribing / signals) or 'fetch' (moments / picked / fetching). Those run as detached
 *   vod.py / fetch.py workers, which are not in /api/jobs. A row with an error has stopped (Retry is offered).
 * Rows that wait for Claude or for the user in Review (moments, edit, preview, done) are not busy. Known limit: a worker
 * killed without updating its state leaves its row at intake/fetch until Retry. An engine that is down, slow or
 * answering garbage is idle, so it can never block an update forever.
 */
export function clipProbe(fetchFn: FetchLike = fetch, timeoutMs: number = PROBE_TIMEOUT_MS, base: string = CLIP_BASE_URL): IdleProbe {
  return async () => {
    const [activity, jobs] = await Promise.all([readJson(fetchFn, `${base}/api/activity`, timeoutMs), readJson(fetchFn, `${base}/api/jobs`, timeoutMs)]);
    const jobBusy = rowsOf(jobs).some((j) => j.state === 'queued' || j.state === 'running');
    const workerBusy = rowsOf(activity).some((r) => r.kind === 'stream' && !r.error && (r.step === 'intake' || r.step === 'fetch'));
    return jobBusy || workerBusy ? { busy: true, reason: 'clip job' } : { busy: false };
  };
}
