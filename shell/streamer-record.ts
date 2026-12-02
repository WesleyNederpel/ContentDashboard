import { CLIP_BASE_URL } from './probes.ts';

export type StreamerFetch = (
  url: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string; signal?: AbortSignal },
) => Promise<{ status: number; json(): Promise<unknown> }>;

export type StreamerFill = { result: 'posted' | 'kept' | 'off' } | { result: 'failed'; error: string };

const TIMEOUT_MS = 5000;

/**
 * Fills an empty `streamer` record (the synced hint the other PC's Live screen reads) once the clip engine runs on a PC
 * whose streams role is on. Only an empty or missing record is filled: a PC name already there is never overwritten.
 * Never throws: a failure is `{ result: 'failed' }` (the record is only a hint).
 */
export async function fillStreamerRecord(streamsOn: boolean, fetchFn: StreamerFetch, base: string = CLIP_BASE_URL): Promise<StreamerFill> {
  if (!streamsOn) return { result: 'off' };
  try {
    const res = await fetchFn(`${base}/api/settings`, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (res.status !== 200) return { result: 'failed', error: `GET /api/settings answered ${res.status}` };
    const body: unknown = await res.json();
    const streams = typeof body === 'object' && body !== null ? (body as { streams?: unknown }).streams : undefined;
    if (typeof streams !== 'object' || streams === null) return { result: 'failed', error: 'no stream settings in /api/settings' };
    const streamer = (streams as { streamer?: unknown }).streamer;
    if (typeof streamer === 'string' && streamer.trim() !== '') return { result: 'kept' };
  } catch (err) {
    return { result: 'failed', error: (err as Error).message };
  }
  return postStreamer(true, fetchFn, base);
}

/** POST {"streamer": on} (the engine names this PC, or clears the record only when it names this PC). Never throws. */
export async function postStreamer(on: boolean, fetchFn: StreamerFetch, base: string = CLIP_BASE_URL): Promise<StreamerFill> {
  try {
    const post = await fetchFn(`${base}/api/streams/settings`, {
      method: 'POST',
      headers: { 'X-ClipEditor': '1', 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ streamer: on }),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (post.status < 200 || post.status >= 300) return { result: 'failed', error: `POST /api/streams/settings answered ${post.status}` };
    return { result: 'posted' };
  } catch (err) {
    return { result: 'failed', error: (err as Error).message };
  }
}
